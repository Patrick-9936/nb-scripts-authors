#!/usr/bin/env python3
"""Warms the Supabase code cache so client indexing does not hit the API rate limit.

The public scripting API throttles /scripts/{id}/content aggressively per IP; the
SupabaseEdge egress IP gets ~24 requests per window. Catalog runs on a GitHub runner
and happily fetches a few hundred scripts, so after building the catalog we fetch the
code of new or changed scripts and upsert it into public.library_code_cache. The
library-proxy code-batch endpoint reads that table first.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://scripting.nulls.gg/api"
DEFAULT_SUPABASE = "https://esmqzozbwufdixcxgtts.supabase.co"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    catalog = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    scripts = [s for s in catalog.get("scripts", []) if s.get("uuid")]
    sb = os.environ.get("SUPABASE_URL", DEFAULT_SUPABASE).rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not key:
        print("::warning::SUPABASE_SERVICE_ROLE_KEY не задан — кэш кода пропущен.")
        return 0
    db_headers = {"apikey": key, "authorization": "Bearer " + key, "content-type": "application/json", "accept": "application/json"}

    cached: dict[str, str] = {}
    try:
        request = urllib.request.Request(sb + "/rest/v1/library_code_cache?select=script_id,source_updated_at", headers=db_headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            for row in json.load(response):
                cached[str(row.get("script_id", "")).lower()] = str(row.get("source_updated_at") or "")
    except Exception as error:  # noqa: BLE001
        print(f"code cache: таблица ещё недоступна ({str(error)[:120]})")

    stale: list[tuple[str, str]] = []
    for script in scripts:
        sid = str(script["uuid"]).lower()
        updated = str(script.get("updated_at") or script.get("created_at") or "")
        if cached.get(sid) != updated:
            stale.append((sid, updated))
    print(f"Кэш кода: {len(scripts)} скриптов, обновить {len(stale)}")
    if not stale:
        return 0

    user, password = os.environ.get("NULLS_USERNAME", ""), os.environ.get("NULLS_PASSWORD", "")
    if not user or not password:
        print("::warning::NULLS_USERNAME / NULLS_PASSWORD не заданы — кэш кода пропущен.")
        return 0
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    login = urllib.request.Request(
        API + "/auth/login",
        data=json.dumps({"username": user, "password": password}).encode(),
        method="POST",
        headers={"accept": "application/json", "content-type": "application/json", "user-agent": "Script-Library/2.0.2"},
    )
    try:
        with opener.open(login, timeout=30) as response:
            if response.status != 200:
                print(f"code cache: вход {response.status}")
                return 1
    except Exception as error:  # noqa: BLE001
        print(f"code cache: вход не удался ({str(error)[:120]})")
        return 1
    cookie = "; ".join(f"{item.name}={item.value}" for item in jar)

    def fetch(item: tuple[str, str]):
        sid, updated = item
        for attempt in range(4):
            request = urllib.request.Request(
                API + f"/scripts/{sid}/content",
                headers={"accept": "application/json", "user-agent": "Script-Library/2.0.2", "cookie": cookie},
            )
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    data = json.loads(response.read().decode("utf-8", "replace") or "{}")
                    if response.status == 200 and isinstance(data.get("content"), str):
                        return sid, updated, data["content"], None
                    return sid, updated, None, response.status
            except urllib.error.HTTPError as error:
                if error.code == 429 and attempt < 3:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                return sid, updated, None, error.code
            except Exception as error:  # noqa: BLE001
                if attempt < 3:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                return sid, updated, None, str(error)[:60]
        return sid, updated, None, 429

    ok = failed = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        for done, (sid, updated, content, error) in enumerate(pool.map(fetch, stale), start=1):
            if content is None:
                failed += 1
            else:
                try:
                    request = urllib.request.Request(
                        sb + "/rest/v1/library_code_cache?on_conflict=script_id",
                        data=json.dumps([{"script_id": sid, "content": content, "source_updated_at": updated}]).encode(),
                        method="POST",
                        headers={**db_headers, "prefer": "resolution=merge-duplicates,return=minimal"},
                    )
                    with urllib.request.urlopen(request, timeout=20):
                        ok += 1
                except Exception as error:  # noqa: BLE001
                    failed += 1
                    if done % 25 == 0:
                        print(f"  upsert error: {str(error)[:100]}")
            if done % 25 == 0 or done == len(stale):
                print(f"  {done}/{len(stale)}: сохранено {ok}, ошибок {failed}")
    print(f"Кэш кода обновлён: {ok}/{len(stale)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
