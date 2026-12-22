#!/usr/bin/env python3
"""Builds the public catalog that every client reads first.

The output matches the proxy's ``/data/catalog`` response (authors, scripts,
listed, refreshed_at) so the site, the desktop app, the Android app and the CLI
can use it as a drop-in. It also carries the public battle parameters of each
script, which lets battle setup work while the proxy is unreachable.

Everything here uses public, unauthenticated endpoints. The workflow publishes
the file to the ``catalog`` branch, served from raw.githubusercontent.com.

Usage:
    catalog.py <output-dir>

Writes catalog.json (authors and scripts) and parameters.json (battle
parameters by script id). The parameters file is large and only needed when
the API itself cannot be reached, so clients fetch it on demand.
"""

from __future__ import annotations

import json
import urllib.request
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authors as registry  # noqa: E402

SCHEMA = 2
PUBLISHED = "https://raw.githubusercontent.com/Patrick-9936/nb-scripts-authors/catalog/"
WORKERS = 3
failures: dict[str, int] = {}
SCRIPT_FIELDS = ("name", "description", "user_map_id", "user_map_internal_id", "created_at", "updated_at", "published_at")


def get(path: str, attempts: int = 5):
    """GET with retries on 403/429/5xx (the API throttles runner IPs). Returns (status, payload)."""
    wait = 2.0
    for attempt in range(1, attempts + 1):
        try:
            status, payload = registry.fetch(path)
        except registry.RegistryError:
            status, payload = 503, {}
        if status not in (403, 429, 500, 502, 503, 504) or attempt == attempts:
            if status != 200:
                failures[str(status)] = failures.get(str(status), 0) + 1
            return status, payload
        time.sleep(wait)
        wait = min(wait * 2, 20)
    return 503, {}


def load_author(url: str):
    try:
        kind, value = registry.normalize(url)
    except registry.RegistryError:
        return None
    target = value if kind == "uuid" else "@" + value
    status, user = get(f"/users/{target}")
    if status != 200:
        return None
    uuid = str(user.get("user_id") or user.get("uuid") or "").lower()
    if not registry.UUID.match(uuid):
        return None
    status, data = get(f"/users/{uuid}/scripts")
    if status != 200 or not isinstance(data.get("scripts"), list):
        return None
    author = {"uuid": uuid, "name": str(user.get("name") or value), "username": str(user.get("username") or value)}
    scripts = []
    for item in data["scripts"]:
        script_id = str(item.get("script_id") or item.get("uuid") or "").lower()
        if not item.get("published_at") or not registry.UUID.match(script_id):
            continue
        script = {"uuid": script_id}
        for field in SCRIPT_FIELDS:
            script[field] = item.get(field) if field.startswith("user_map") else str(item.get(field) or "")
        script["author_uuid"] = uuid
        script["author_name"] = str(item.get("author_name") or author["name"])
        script["author_username"] = author["username"]
        scripts.append(script)
    return author, scripts


def load_parameters(script_id: str):
    status, data = get(f"/scripts/{script_id}/parameters")
    if status != 200 or not isinstance(data.get("parameters"), list):
        return script_id, None
    return script_id, data["parameters"]


def previous(name: str) -> dict:
    """The currently published file, used for authors the API refused this run."""
    try:
        with urllib.request.urlopen(PUBLISHED + name, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return {}


def keys_of(url: str) -> set[str]:
    try:
        return {registry.normalize(url)[1].lower()}
    except registry.RegistryError:
        return set()


def build(entries: list[str]) -> dict:
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        loaded = list(pool.map(load_author, entries))
    # Second, slower pass for whatever the API throttled.
    for index, result in enumerate(loaded):
        if result is None:
            time.sleep(3)
            loaded[index] = load_author(entries[index])
    old = previous("catalog.json")
    old_authors = {a.get("uuid"): a for a in old.get("authors", []) if isinstance(a, dict)}
    by_key = {}
    for author in old_authors.values():
        for key in (author.get("uuid"), str(author.get("username", "")).lower()):
            if key:
                by_key[key] = author
    reused = 0
    for index, result in enumerate(loaded):
        if result is not None:
            continue
        author = next((by_key[key] for key in keys_of(entries[index]) if key in by_key), None)
        if author:
            loaded[index] = (author, [s for s in old.get("scripts", []) if s.get("author_uuid") == author.get("uuid")])
            reused += 1
    missing = sum(1 for result in loaded if result is None)
    print(f"Авторы: загружено {len(entries) - reused - missing}, из прошлого каталога {reused}, недоступно {missing}; ошибки API: {failures or 'нет'}")
    authors, scripts, seen = [], [], set()
    for result in loaded:
        if not result:
            continue
        author, items = result
        if author["uuid"] in seen:
            continue
        seen.add(author["uuid"])
        authors.append(author)
        scripts.extend(items)
    if entries and not authors:
        raise SystemExit("Не удалось загрузить ни одного автора — каталог не опубликован.")
    # Parameters change only with the script, so unchanged scripts keep the
    # published ones; this keeps each run to a handful of requests.
    old_parameters = previous("parameters.json").get("parameters", {})
    old_versions = {item.get("uuid"): item.get("updated_at") for item in old.get("scripts", []) if isinstance(item, dict)}
    parameters, stale = {}, []
    for script in scripts:
        cached = old_parameters.get(script["uuid"])
        if isinstance(cached, list) and old_versions.get(script["uuid"]) == script["updated_at"]:
            parameters[script["uuid"]] = cached
        else:
            stale.append(script["uuid"])
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for script_id, value in pool.map(load_parameters, stale):
            if value is not None:
                parameters[script_id] = value
            elif isinstance(old_parameters.get(script_id), list):
                parameters[script_id] = old_parameters[script_id]
    print(f"Параметры: из прошлого каталога {len(scripts) - len(stale)}, запрошено {len(stale)}")
    return {
        "schema": SCHEMA,
        "authors": authors,
        "scripts": scripts,
        "parameters": parameters,
        "listed": len(entries),
        "refreshed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    catalog = build(registry.read_registry())
    output = Path(argv[1])
    output.mkdir(parents=True, exist_ok=True)
    parameters = catalog.pop("parameters")
    compact = {"ensure_ascii": False, "separators": (",", ":")}
    (output / "catalog.json").write_text(json.dumps(catalog, **compact), encoding="utf-8")
    (output / "parameters.json").write_text(json.dumps({"schema": SCHEMA, "refreshed_at": catalog["refreshed_at"], "parameters": parameters}, **compact), encoding="utf-8")
    catalog["parameters"] = parameters
    print(f"Каталог: {len(catalog['authors'])} авторов из {catalog['listed']}, {len(catalog['scripts'])} скриптов, параметры для {len(catalog['parameters'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
