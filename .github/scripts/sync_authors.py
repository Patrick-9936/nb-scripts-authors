#!/usr/bin/env python3
"""Keeps list.txt in step with the authors who actually have scripting access.

Runs on a schedule from the "Sync authors" workflow:

1. Signs in with a service account (NULLS_USERNAME / NULLS_PASSWORD secrets)
   and reads every page of ``GET /api/scripts``.
2. Collects the authors of those scripts plus everyone already in list.txt.
3. Decides each author's access. When a script item carries an explicit
   verification flag it is used; otherwise the author is probed the same way
   the apps do it: ``POST /scripts/{id}/share`` on one of their published
   scripts succeeds only for verified authors (400/403/404 means "not
   verified"). Any other answer is "unknown" and changes nothing.
4. Adds verified authors that are missing, removes listed authors whose access
   was revoked, and applies authors-overrides.json (manual include/exclude).

Safety: nothing is written when the API listing fails, and a run that would
remove more than MAX_REMOVALS authors (or over a third of the list) stops
unless --force is given, so an API outage cannot empty the catalog.

Usage:
    sync_authors.py [--dry-run] [--force] [--report report.md]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authors as registry  # noqa: E402

API = registry.API
OVERRIDES = registry.ROOT / "authors-overrides.json"
MAX_REMOVALS = 5
MAX_PAGES = 200
VERIFIED_FLAGS = ("author_verified", "is_author_verified", "author_is_verified", "verified", "is_verified")
NOT_VERIFIED = (400, 403, 404)


class Session:
    """Minimal authenticated client: cookie jar plus optional bearer token."""

    def __init__(self) -> None:
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.bearer = ""

    def call(self, method: str, path: str, body: dict | None = None, attempts: int = 4):
        wait = 1.0
        for attempt in range(1, attempts + 1):
            data = None if body is None else json.dumps(body).encode()
            headers = {"accept": "application/json", "user-agent": registry.USER_AGENT}
            if data is not None or method in ("POST", "PUT", "DELETE"):
                headers["content-type"] = "application/json"
            if self.bearer:
                headers["authorization"] = f"Bearer {self.bearer}"
            request = urllib.request.Request(API + path, data=data if data is not None else (b"{}" if method == "POST" else None), method=method, headers=headers)
            try:
                with self.opener.open(request, timeout=30) as response:
                    text = response.read().decode("utf-8", "replace")
                    return response.status, (json.loads(text) if text.strip() else {})
            except urllib.error.HTTPError as error:
                text = error.read().decode("utf-8", "replace")
                try:
                    payload = json.loads(text) if text.strip() else {}
                except json.JSONDecodeError:
                    payload = {"error": text[:200]}
                if error.code not in (429, 500, 502, 503, 504) or attempt == attempts:
                    return error.code, payload
                retry = error.headers.get("retry-after")
                time.sleep(min(30.0, float(retry)) if retry and retry.isdigit() else wait)
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt == attempts:
                    raise registry.RegistryError(f"Сервис недоступен: {error}") from error
                time.sleep(wait)
            wait = min(wait * 2, 15)
        return 503, {}

    def login(self, username: str, password: str) -> dict:
        status, payload = self.call("POST", "/auth/login", {"username": username, "password": password})
        if status != 200:
            raise registry.RegistryError(f"Вход сервисного аккаунта не удался ({status})")
        self.bearer = str(payload.get("token") or payload.get("access_token") or "")
        status, me = self.call("GET", "/users/me")
        if status != 200:
            raise registry.RegistryError(f"Сессия сервисного аккаунта не подтверждена ({status})")
        return me


def items_of(payload) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("scripts", "items", "data", "results"):
            if isinstance(payload.get(key), list):
                return [item for item in payload[key] if isinstance(item, dict)]
    return []


def next_page(payload, path: str, page: int, size: int) -> str | None:
    """Follows whatever pagination the listing exposes; None when finished."""
    if not isinstance(payload, dict):
        return None
    for key in ("next", "next_page_url", "next_url"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            parsed = urllib.parse.urlparse(value)
            return (parsed.path.removeprefix("/api") or "/scripts") + ("?" + parsed.query if parsed.query else "")
    for key in ("next_cursor", "cursor", "next_token"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return f"/scripts?{urllib.parse.urlencode({key.replace('next_', ''): value})}"
    total_pages = payload.get("total_pages") or payload.get("pages")
    if isinstance(total_pages, int) and page < total_pages:
        return f"/scripts?page={page + 1}"
    total = payload.get("total") or payload.get("count")
    if isinstance(total, int) and page * size < total:
        return f"/scripts?page={page + 1}"
    return None


def list_scripts(session: Session) -> tuple[list[dict], list[str]]:
    """Every item of GET /scripts across pages, plus the keys seen on items (for the report)."""
    path, page, seen, items, keys = "/scripts", 1, set(), [], set()
    while path and page <= MAX_PAGES:
        status, payload = session.call("GET", path)
        if status != 200:
            raise registry.RegistryError(f"GET {path} ответил {status}: {str(payload)[:200]}")
        batch = items_of(payload)
        fresh = []
        for item in batch:
            keys.update(item.keys())
            script_id = str(item.get("script_id") or item.get("uuid") or item.get("id") or "")
            if script_id and script_id not in seen:
                seen.add(script_id)
                fresh.append(item)
        items.extend(fresh)
        if not fresh:
            break
        path = next_page(payload, path, page, len(batch))
        page += 1
    return items, sorted(keys)


def author_of(item: dict) -> str:
    value = item.get("author_uuid") or item.get("user_id") or item.get("owner_id")
    if not value and isinstance(item.get("author"), dict):
        value = item["author"].get("user_id") or item["author"].get("uuid")
    value = str(value or "").lower()
    return value if registry.UUID.match(value) else ""


def flag_of(item: dict):
    for key in VERIFIED_FLAGS:
        if isinstance(item.get(key), bool):
            return item[key]
    if isinstance(item.get("author"), dict):
        for key in VERIFIED_FLAGS:
            if isinstance(item["author"].get(key), bool):
                return item["author"][key]
    return None


def probe(session: Session, script_ids: list[str]):
    """True/False from the share endpoint, None when the service gave no clear answer."""
    answers = []
    for script_id in script_ids[:3]:
        status, _ = session.call("POST", f"/scripts/{script_id}/share")
        if status == 200:
            return True
        answers.append(status)
        if status in NOT_VERIFIED:
            # One clear "no" is enough when the script exists and is published.
            return False
    return None


def published_scripts(session: Session, uuid: str) -> list[str] | None:
    status, payload = session.call("GET", f"/users/{uuid}/scripts")
    if status != 200 or not isinstance(payload.get("scripts"), list):
        return None
    return [str(item.get("script_id") or item.get("uuid")) for item in payload["scripts"] if item.get("published_at")]


def load_overrides() -> dict:
    try:
        value = json.loads(OVERRIDES.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        value = {}
    clean = lambda items: {str(item).strip().lower() for item in items or [] if str(item).strip()}
    return {"include": clean(value.get("include")), "exclude": clean(value.get("exclude"))}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv[1:])

    username, password = os.environ.get("NULLS_USERNAME", ""), os.environ.get("NULLS_PASSWORD", "")
    if not username or not password:
        print("::error::Нет секретов NULLS_USERNAME / NULLS_PASSWORD — синхронизация невозможна.", file=sys.stderr)
        return 1

    lines: list[str] = []
    say = lambda text: (print(text), lines.append(text))
    try:
        session = Session()
        session.login(username, password)
        listing, keys = list_scripts(session)
    except registry.RegistryError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    if not listing:
        print("::error::GET /scripts вернул пустой список — реестр не изменён.", file=sys.stderr)
        return 1

    overrides = load_overrides()
    entries = registry.read_registry()

    # uuid -> {"names": {handle,...}, "scripts": [...], "flag": bool|None}
    found: dict[str, dict] = {}
    for item in listing:
        uuid = author_of(item)
        if not uuid:
            continue
        record = found.setdefault(uuid, {"scripts": [], "flag": None, "name": str(item.get("author_name") or "")})
        script_id = str(item.get("script_id") or item.get("uuid") or item.get("id") or "")
        if item.get("published_at", True) and registry.UUID.match(script_id):
            record["scripts"].append(script_id)
        flag = flag_of(item)
        if flag is not None:
            record["flag"] = flag if record["flag"] is None else (record["flag"] or flag)

    # Resolve listed entries so they can be matched by uuid.
    listed: list[tuple[str, dict | None]] = []
    for url in entries:
        try:
            kind, value = registry.normalize(url)
            listed.append((url, registry.resolve(kind, value)))
        except registry.RegistryError:
            listed.append((url, None))
    listed_uuids = {profile["uuid"] for _, profile in listed if profile}
    listed_keys = set()
    for url in entries:
        try:
            kind, value = registry.normalize(url)
            listed_keys.add((kind, value.lower()))
        except registry.RegistryError:
            pass

    def excluded(uuid: str, username: str) -> bool:
        return uuid in overrides["exclude"] or username.lower() in overrides["exclude"]

    def included(uuid: str, username: str) -> bool:
        return uuid in overrides["include"] or username.lower() in overrides["include"]

    access: dict[str, bool | None] = {}
    for uuid in sorted(set(found) | listed_uuids):
        record = found.get(uuid)
        if record and record["flag"] is not None:
            access[uuid] = record["flag"]
            continue
        scripts = record["scripts"] if record and record["scripts"] else published_scripts(session, uuid)
        access[uuid] = probe(session, scripts) if scripts else None
        time.sleep(0.2)

    keep: list[str] = []
    removed: list[str] = []
    for url, profile in listed:
        if not profile:
            keep.append(url)  # unresolved entries are left for a human to look at
            continue
        uuid, name = profile["uuid"], profile["username"]
        if excluded(uuid, name):
            removed.append(f"{url} (исключён вручную)")
        elif access.get(uuid) is False and not included(uuid, name):
            removed.append(f"{url} (доступ отозван)")
        else:
            keep.append(url)

    added: list[str] = []
    candidates = []
    for uuid, ok in access.items():
        if ok is not True or uuid in listed_uuids:
            continue
        try:
            profile = registry.resolve("uuid", uuid)
        except registry.RegistryError:
            continue
        if excluded(uuid, profile["username"]):
            continue
        candidates.append(profile)
    for profile in sorted(candidates, key=lambda p: p["username"].lower()):
        handle = registry.HANDLE.match(profile["username"])
        key = ("handle", profile["username"].lower()) if handle else ("uuid", profile["uuid"].lower())
        if key in listed_keys:
            continue
        listed_keys.add(key)
        url = registry.canonical("handle", profile["username"]) if handle else registry.canonical("uuid", profile["uuid"])
        keep.append(url)
        added.append(f"{url} ({profile['name'] or profile['username']})")

    unknown = sorted(uuid for uuid, ok in access.items() if ok is None)
    say(f"Скриптов в /scripts: {len(listing)}, авторов в выдаче: {len(found)}, в list.txt: {len(entries)}")
    say(f"Поля элементов выдачи: {', '.join(keys) or '—'}")
    say(f"Подтверждены: {sum(1 for ok in access.values() if ok is True)}, без доступа: {sum(1 for ok in access.values() if ok is False)}, неизвестно: {len(unknown)}")
    for line in added:
        say(f"+ {line}")
    for line in removed:
        say(f"- {line}")
    if unknown:
        say("Не удалось проверить (без изменений): " + ", ".join(unknown))

    limit = max(MAX_REMOVALS, len(entries) // 3)
    if len(removed) > limit and not args.force:
        say(f"Удалений больше порога ({len(removed)} > {limit}). Реестр не изменён; запустите вручную с force, если это ожидаемо.")
        write_report(args.report, lines)
        print("::error::Слишком много удалений за один запуск", file=sys.stderr)
        return 1

    if not added and not removed:
        say("Изменений нет.")
    elif args.dry_run:
        say("Пробный запуск: list.txt не изменён.")
    else:
        registry.write_registry(keep)
        say(f"list.txt обновлён: {len(keep)} записей.")
    write_report(args.report, lines)
    return 0


def write_report(path: str, lines: list[str]) -> None:
    if path:
        Path(path).write_text("\n".join(f"- {line}" if not line.startswith(("+", "-")) else line for line in lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
