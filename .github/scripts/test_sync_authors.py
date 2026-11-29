"""Offline tests for sync_authors.py. Run: python3 -m unittest discover .github/scripts"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import authors as registry  # noqa: E402
import sync_authors  # noqa: E402

A = "11111111-1111-1111-1111-111111111111"  # listed, still verified
B = "22222222-2222-2222-2222-222222222222"  # listed, access revoked
C = "33333333-3333-3333-3333-333333333333"  # new, verified
D = "44444444-4444-4444-4444-444444444444"  # new, not verified
E = "55555555-5555-5555-5555-555555555555"  # new, verified but excluded
PROFILES = {A: "alpha", B: "bravo", C: "charlie", D: "delta", E: "echo"}
SCRIPT = {uuid: uuid[:8] + "-0000-0000-0000-000000000000" for uuid in PROFILES}
VERIFIED = {A, C, E}


def fake_call(listing):
    def call(self, method, path, body=None, attempts=4):
        if path == "/auth/login":
            return 200, {"token": "t"}
        if path == "/users/me":
            return 200, {"user_id": "99999999-9999-9999-9999-999999999999", "username": "bot"}
        if path == "/scripts":
            return 200, listing
        if path.startswith("/users/") and path.endswith("/scripts"):
            uuid = path.split("/")[2]
            return 200, {"scripts": [{"script_id": SCRIPT[uuid], "published_at": "2026-01-01"}]}
        if method == "POST" and path.endswith("/share"):
            owner = next(uuid for uuid, script in SCRIPT.items() if script in path)
            return (200, {"token": "x"}) if owner in VERIFIED else (400, {"error": "author is not verified"})
        raise AssertionError(path)
    return call


def fake_resolve(kind, value):
    for uuid, name in PROFILES.items():
        if value in (uuid, name):
            return {"uuid": uuid, "username": name, "name": name.title()}
    raise registry.RegistryError("not found")


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.list = root / "list.txt"
        self.overrides = root / "authors-overrides.json"
        self.list.write_text(registry.format_registry(["https://scripting.nulls.gg/@alpha", "https://scripting.nulls.gg/@bravo"]), encoding="utf-8")
        self.overrides.write_text(json.dumps({"include": [], "exclude": ["echo"]}), encoding="utf-8")
        self.patches = [
            mock.patch.object(registry, "REGISTRY", self.list),
            mock.patch.object(sync_authors, "OVERRIDES", self.overrides),
            mock.patch.object(registry, "resolve", fake_resolve),
            mock.patch.object(sync_authors.time, "sleep", lambda _: None),
            mock.patch.dict(os.environ, {"NULLS_USERNAME": "bot", "NULLS_PASSWORD": "pw"}),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.dir.cleanup()

    def run_sync(self, listing, *args):
        with mock.patch.object(sync_authors.Session, "call", fake_call(listing)):
            return sync_authors.main(["sync", *args])

    def listing(self, *uuids):
        return {"scripts": [{"script_id": SCRIPT[u], "author_uuid": u, "author_name": PROFILES[u], "published_at": "2026-01-01"} for u in uuids]}

    def test_adds_verified_and_removes_revoked(self):
        self.assertEqual(self.run_sync(self.listing(A, B, C, D, E)), 0)
        self.assertEqual(registry.read_registry(), ["https://scripting.nulls.gg/@alpha", "https://scripting.nulls.gg/@charlie"])

    def test_include_keeps_unverified_author(self):
        self.overrides.write_text(json.dumps({"include": ["bravo"], "exclude": []}), encoding="utf-8")
        self.assertEqual(self.run_sync(self.listing(A, B)), 0)
        self.assertIn("https://scripting.nulls.gg/@bravo", registry.read_registry())

    def test_explicit_flag_skips_probe(self):
        listing = {"scripts": [{"script_id": SCRIPT[D], "author_uuid": D, "author_verified": True, "published_at": "x"}]}
        self.assertEqual(self.run_sync(listing), 0)
        self.assertIn("https://scripting.nulls.gg/@delta", registry.read_registry())

    def test_empty_listing_changes_nothing(self):
        before = self.list.read_text(encoding="utf-8")
        self.assertEqual(self.run_sync({"scripts": []}), 1)
        self.assertEqual(self.list.read_text(encoding="utf-8"), before)

    def test_dry_run_does_not_write(self):
        before = self.list.read_text(encoding="utf-8")
        self.assertEqual(self.run_sync(self.listing(A, B, C), "--dry-run"), 0)
        self.assertEqual(self.list.read_text(encoding="utf-8"), before)

    def test_mass_removal_is_refused(self):
        global VERIFIED
        many = [f"https://scripting.nulls.gg/@user{i}" for i in range(9)]
        self.list.write_text(registry.format_registry(many), encoding="utf-8")
        extra = {f"{i:08d}-0000-0000-0000-00000000000{i}": f"user{i}" for i in range(9)}
        PROFILES.update(extra)
        SCRIPT.update({uuid: uuid[:8] + "-1111-1111-1111-111111111111" for uuid in extra})
        try:
            before = self.list.read_text(encoding="utf-8")
            self.assertEqual(self.run_sync(self.listing(*extra)), 1)
            self.assertEqual(self.list.read_text(encoding="utf-8"), before)
            self.assertEqual(self.run_sync(self.listing(*extra), "--force"), 0)
            self.assertEqual(registry.read_registry(), [])
        finally:
            for uuid in extra:
                PROFILES.pop(uuid)
                SCRIPT.pop(uuid)


if __name__ == "__main__":
    unittest.main()
