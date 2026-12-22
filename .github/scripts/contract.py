#!/usr/bin/env python3
"""Live API contract check for the Null's scripting service.

The app and the web catalog depend on the shape of the public scripting API.
When the service renames a field (``uuid`` -> ``user_id``/``script_id`` happened
once already) every client breaks silently. This script probes the endpoints the
clients actually use, compares the observed field names with a committed
baseline and writes a short report.

Exit code 0 - everything matches the baseline.
Exit code 1 - an endpoint failed or its shape changed; the workflow opens an issue.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "list.txt"
BASELINE = ROOT / ".github" / "api-contract.json"
REPORT = ROOT / "contract-report.md"
API = "https://scripting.nulls.gg/api"
# The VPS is gone: the proxy now runs as a Supabase Edge Function, and the
# public catalog is a static file the "Catalog" workflow publishes.
PROXY = "https://esmqzozbwufdixcxgtts.supabase.co/functions/v1/library-proxy"
CATALOG = "https://raw.githubusercontent.com/Patrick-9936/nb-scripts-authors/catalog/catalog.json"
PARAMETERS = "https://raw.githubusercontent.com/Patrick-9936/nb-scripts-authors/catalog/parameters.json"
CATALOG_MAX_AGE_HOURS = 6
CATALOG_NOTE_AGE_HOURS = 3
USER_AGENT = "Script-Library/1.7.23 (+https://github.com/Patrick-9936/nb-scripts-authors)"
UUID = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
ENTRY = re.compile(r"^\s*\d+\.\s*(\S+)\s*$")
TIMEOUT = 25
# The public API throttles bursts. Space every request and retry 429 with a short
# backoff instead of treating the rate limit as a broken contract.
REQUEST_GAP = 0.75
RETRY_BACKOFF = 2.0
RETRY_ATTEMPTS = 4


class Probe:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.unreachable: list[str] = []
        self.observed: dict[str, list[str]] = {}
        self.notes: list[str] = []
        self.rate_limited = False

    def fail(self, message: str) -> None:
        self.problems.append(message)

    def note(self, message: str) -> None:
        self.notes.append(message)

    def request_url(self, url: str):
        """Same as request() but for an absolute URL outside the scripting API."""
        time.sleep(REQUEST_GAP)
        request = urllib.request.Request(url, method="GET", headers={"accept": "application/json", "user-agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                payload = response.read().decode("utf-8", "replace")
                return response.status, (json.loads(payload) if payload.strip() else {})
        except urllib.error.HTTPError as error:
            payload = error.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(payload) if payload.strip() else {}
            except json.JSONDecodeError:
                parsed = {"error": payload[:200]}
            return error.code, parsed
        except (urllib.error.URLError, TimeoutError) as error:
            return 0, {"error": str(error)}

    def request(self, path: str, method: str = "GET", body: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            API + path,
            data=data,
            method=method,
            headers={
            "accept": "application/json",
            "content-type": "application/json",
            "user-agent": USER_AGENT,
        },
        )
        status, payload = 0, {}
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            time.sleep(REQUEST_GAP)
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                    text = response.read().decode("utf-8", "replace")
                    return response.status, (json.loads(text) if text.strip() else {})
            except urllib.error.HTTPError as error:
                text = error.read().decode("utf-8", "replace")
                try:
                    payload = json.loads(text) if text.strip() else {}
                except json.JSONDecodeError:
                    payload = {"error": text[:200]}
                status = error.code
                if status == 429:
                    self.rate_limited = True
                if status not in {429, 500, 502, 503, 504} or attempt == RETRY_ATTEMPTS:
                    return status, payload
                retry_after = error.headers.get("retry-after") if error.headers else None
                try:
                    wait = float(retry_after) if retry_after else 0.0
                except (TypeError, ValueError):
                    wait = 0.0
                time.sleep(min(max(wait, RETRY_BACKOFF * attempt), 15.0))
            except (urllib.error.URLError, TimeoutError) as error:
                payload = {"error": str(error)}
                status = 0
                if attempt == RETRY_ATTEMPTS:
                    return status, payload
                time.sleep(RETRY_BACKOFF * attempt)
        return status, payload

    def shape(self, label: str, payload, sample=None) -> None:
        """Record the top-level field names of a response."""
        if not isinstance(payload, dict):
            self.fail(f"{label}: ожидался объект, получено {type(payload).__name__}")
            return
        keys = sorted(payload.keys())
        self.observed[label] = keys
        if sample is not None:
            self.observed[label + " []"] = sample


def registry_entries() -> list[str]:
    entries = []
    for line in REGISTRY.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        match = ENTRY.match(line)
        if not match:
            raise SystemExit(f"Некорректная строка в list.txt: {line!r}")
        entries.append(match.group(1))
    return entries


def author_path(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    segments = [segment for segment in parsed.path.split("/") if segment]
    if not segments:
        raise ValueError(f"нет профиля в {url}")
    last = segments[-1]
    if UUID.match(last):
        return f"/users/{last.lower()}"
    return f"/users/@{urllib.parse.quote(last.lstrip('@'))}"


def main() -> int:
    probe = Probe()
    entries = registry_entries()
    probe.note(f"Записей в list.txt: {len(entries)}")

    resolved: list[tuple[str, str]] = []
    for url in entries:
        try:
            path = author_path(url)
        except ValueError as error:
            probe.fail(f"{url}: {error}")
            continue
        status, payload = probe.request(path)
        if status != 200:
            # A single slow author must not raise an alert; a systematic failure must.
            probe.unreachable.append(f"GET {path} -> {status} {payload.get('error', '')}")
            continue
        uuid = str(payload.get("user_id") or payload.get("uuid") or "")
        if not UUID.match(uuid):
            probe.fail(f"GET {path}: нет корректного user_id/uuid в ответе {sorted(payload.keys())}")
            continue
        resolved.append((url, uuid.lower()))
        probe.shape("GET /users/{handle|uuid}", payload)

    if probe.unreachable:
        probe.note(f"Не ответили авторов: {len(probe.unreachable)} из {len(entries)}")
        for item in probe.unreachable[:5]:
            probe.note(item)
        if len(resolved) >= len(entries) * 0.8:
            probe.note("Недоступные авторы не считаются сбоем контракта.")
    if not resolved:
        probe.fail("Ни один автор из list.txt не разрешился")
    elif len(resolved) < len(entries) * 0.8:
        probe.fail(f"Ответили только {len(resolved)} из {len(entries)} авторов")

    # A script without published_at is irrelevant, and a utility script may legitimately
    # have no battle parameters, so collect a few candidates and probe them in order.
    candidates: list[str] = []
    for url, uuid in resolved:
        status, payload = probe.request(f"/users/{uuid}/scripts")
        if status == 429:
            # Throttling is not a schema change; the retry already paced the burst.
            continue
        if status != 200 or not isinstance(payload.get("scripts"), list):
            probe.fail(f"GET /users/{{id}}/scripts -> {status}")
            continue
        probe.shape("GET /users/{id}/scripts", payload)
        scripts = payload["scripts"]
        if scripts and isinstance(scripts[0], dict):
            probe.observed["GET /users/{id}/scripts []"] = sorted(scripts[0].keys())
        for item in scripts:
            if isinstance(item, dict) and item.get("published_at"):
                candidate = str(item.get("script_id") or item.get("uuid") or "")
                if UUID.match(candidate) and candidate not in candidates:
                    candidates.append(candidate)
        if len(candidates) >= 8:
            break

    # parameters.json is built from scripts that actually have battle parameters, so it
    # reliably points at a script where the endpoint returns a non-empty schema.
    mapped: list[str] = []
    status, payload = probe.request_url(PARAMETERS)
    if status == 200 and isinstance(payload, dict):
        rows = payload.get("parameters")
        if isinstance(rows, dict):
            mapped = [sid for sid, items in rows.items() if isinstance(items, list) and items and UUID.match(sid)][:5]
        else:
            probe.fail("parameters.json без карты параметров")
    elif status != 200:
        probe.note(f"GET {PARAMETERS} -> {status}")

    ordered: list[str] = []
    for candidate in mapped + candidates:
        if candidate not in ordered:
            ordered.append(candidate)

    script_id = None
    for candidate in ordered:
        status, payload = probe.request(f"/scripts/{candidate}/parameters")
        if status == 429:
            probe.note("GET /scripts/{id}/parameters: пропущено из-за лимита запросов (429).")
            continue
        if status != 200 or not isinstance(payload.get("parameters"), list):
            probe.fail(f"GET /scripts/{{id}}/parameters -> {status}")
            continue
        parameters = payload["parameters"]
        if not parameters or not isinstance(parameters[0], dict):
            continue  # no battle parameters: check the next published script
        probe.shape("GET /scripts/{id}/parameters", payload)
        probe.observed["GET /scripts/{id}/parameters []"] = sorted(parameters[0].keys())
        if len(parameters) < 32:
            probe.fail(f"Параметров боя меньше 32: {len(parameters)}")
        script_id = candidate
        break

    if not script_id:
        if probe.rate_limited:
            probe.note("Не удалось выбрать опубликованный скрипт: API ограничил запросы (429).")
        elif not ordered:
            probe.fail("Не найден ни один опубликованный скрипт для проверки")
        else:
            probe.fail("GET /scripts/{id}/parameters: ни у одного скрипта нет параметров боя")
    else:
        status, payload = probe.request(f"/scripts/{script_id}")
        if status == 429:
            probe.note("GET /scripts/{id}: пропущено из-за лимита запросов (429).")
        elif status != 200:
            probe.fail(f"GET /scripts/{{id}} -> {status} {payload.get('error', '')}")
        else:
            probe.shape("GET /scripts/{id}", payload)
            if not (payload.get("script_id") or payload.get("uuid")):
                probe.fail("GET /scripts/{id}: в ответе нет script_id/uuid")

        status, payload = probe.request(f"/scripts/{script_id}/share", "POST", {})
        if status == 429:
            probe.note("POST /scripts/{id}/share: пропущено из-за лимита запросов (429).")
        elif status != 200:
            probe.fail(f"POST /scripts/{{id}}/share -> {status} {payload.get('error', '')}")
        else:
            probe.shape("POST /scripts/{id}/share", payload)
            if not payload.get("token"):
                probe.fail("POST /scripts/{id}/share: нет token в ответе")

    # Every client reads the static catalog first, so a stale or broken file is
    # as breaking as a schema change. Check it before comparing the baseline.
    status, payload = probe.request_url(CATALOG)
    if status != 200:
        probe.fail(f"GET {CATALOG} -> {status}")
    else:
        authors = payload.get("authors") if isinstance(payload, dict) else None
        scripts = payload.get("scripts") if isinstance(payload, dict) else None
        if not isinstance(authors, list) or not isinstance(scripts, list):
            probe.fail("Статический каталог без авторов или скриптов")
        else:
            probe.note(f"Каталог: {len(authors)} авторов, {len(scripts)} скриптов, обновлён {payload.get('refreshed_at')}")
            if len(authors) * 2 < len(entries):
                probe.fail(f"Каталог содержит {len(authors)} авторов, в list.txt {len(entries)}")
            try:
                built = datetime.strptime(str(payload.get("refreshed_at")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - built).total_seconds() / 3600
                if age > CATALOG_MAX_AGE_HOURS:
                    probe.fail(f"Каталог не обновлялся {age:.1f} ч — проверьте workflow Catalog")
                elif age > CATALOG_NOTE_AGE_HOURS:
                    probe.note(f"Каталог обновлялся {age:.1f} ч назад: планировщик GitHub задерживает запуск Catalog.")
            except ValueError:
                probe.fail("В каталоге нет корректного refreshed_at")

    status, payload = probe.request_url(PROXY + "/health")
    if status != 200 or not isinstance(payload, dict) or payload.get("ok") is not True:
        probe.fail(f"GET {PROXY}/health -> {status}: прокси для входа недоступен")

    status, payload = probe.request_url(PROXY + "/library/authors")
    if status != 401:
        probe.fail(f"GET {PROXY}/library/authors без сессии -> {status}, ожидался 401")

    baseline = {}
    if BASELINE.exists():
        try:
            baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            probe.fail("Базовый файл .github/api-contract.json повреждён")

    if "--write-baseline" in sys.argv:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(
            json.dumps(
                {
                    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "endpoints": probe.observed,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"Базовый файл обновлён: {BASELINE}")
        return 0

    previous = baseline.get("endpoints", {})
    changes: list[str] = []
    for label, keys in sorted(probe.observed.items()):
        if label not in previous:
            changes.append(f"новый эндпоинт/поля: {label} -> {keys}")
            continue
        added = sorted(set(keys) - set(previous[label]))
        removed = sorted(set(previous[label]) - set(keys))
        if added:
            changes.append(f"{label}: появились поля {added}")
        if removed:
            changes.append(f"{label}: пропали поля {removed}")

    lines = [
        "# Проверка контракта API",
        "",
        f"Время: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"Проверено авторов: {len(resolved)} из {len(entries)}",
        "",
    ]
    if probe.notes:
        lines += ["## Заметки", ""] + [f"- {note}" for note in probe.notes] + [""]
    if changes:
        lines += ["## Изменения схемы", ""] + [f"- {change}" for change in changes] + [""]
    if probe.problems:
        lines += ["## Ошибки", ""] + [f"- {problem}" for problem in probe.problems] + [""]
    if not changes and not probe.problems:
        lines += ["Схема совпадает с базовой, ошибок нет.", ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")

    print("\n".join(lines))
    if probe.problems:
        print(f"\nОшибок: {len(probe.problems)}", file=sys.stderr)
        return 1
    if changes:
        print(f"\nИзменений схемы: {len(changes)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
