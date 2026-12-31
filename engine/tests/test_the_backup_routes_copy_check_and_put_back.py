# SPDX-License-Identifier: GPL-3.0-or-later
"""/v1/backup: the route a person presses, and the restore it has to be able to prove.

The engine's own module is tested where it lives; what is tested here is the surface the shell
talks to - the copy is created, listed, verified and put back through HTTP, a restore without an
explicit confirm is refused, and a folder name that could reach outside the backups folder is
refused before it is opened.

The data folder carries real files from this repository, and the file that is destroyed between
the backup and the restore is one of them.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import http.client

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.http_api import ApiApp, ApiServer
from continuum_mcp.security import PermissionGate, RunLog
from continuum_mcp.security.keystore import ProviderKeyStore
from continuum_mcp.orchestration import Panel

ENGINE = Path(__file__).resolve().parents[1]
REAL_DXF = ENGINE / "continuum_mcp/reader/tests/data/glued-cells.dxf"
REAL_RECORD = ENGINE / "continuum_mcp/data/providers.json"
PROVIDERS = ENGINE / "continuum_mcp/data/providers.json"


class _Caller:
    def call(self, **kwargs):  # never reached by these routes
        raise AssertionError("the backup routes must not call a model")


class BackupRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "Continuum/data"
        (self.data / "attachments").mkdir(parents=True)
        (self.data / "secrets").mkdir()
        shutil.copy2(REAL_DXF, self.data / "attachments" / "glued-cells.dxf")
        shutil.copy2(REAL_RECORD, self.data / "providers.json")
        (self.data / "settings.json").write_text(json.dumps({"language": "ar"}), encoding="utf-8")
        (self.data / "secrets" / "providers.json").write_text(
            json.dumps({"providers": {"openai": "sk-" + "0" * 40}}), encoding="utf-8")

        log = RunLog(root / "runlog")
        gate = PermissionGate(root / "grants.json", runlog=log)
        caller = _Caller()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=ProviderKeyStore(root / "keys", allow_plaintext=True),
                          run_log=log, permissions=gate, panel=Panel(caller, log, root / "runs", gate),
                          model_caller=caller)
        self.app.data_dir = self.data
        self.server = ApiServer(self.app, session_path=root / "session.json")
        self.info = self.server.start()
        self.token = self.info["token"]

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=30)
        conn.request(method, path, body=json.dumps(body) if body is not None else None,
                     headers={"Authorization": f"Bearer {self.token}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response.status, (json.loads(raw) if raw else {})

    def _fingerprints(self):
        return {p.relative_to(self.data).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(self.data.rglob("*")) if p.is_file()}

    def test_a_backup_is_created_listed_verified_and_put_back(self):
        status, empty = self.req("GET", "/v1/backup")
        self.assertEqual(status, 200)
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["root"], str(self.data.parent / "backups"))

        status, made = self.req("POST", "/v1/backup", {"note": "before an update"})
        self.assertEqual(status, 200, made)
        self.assertTrue(made["folder"].startswith("continuum-backup-"))
        self.assertGreaterEqual(made["file_count"], 3)
        self.assertGreater(made["file_bytes"], 50_000)  # the real drawing, not a stub
        self.assertEqual(made["secrets"], 1)

        status, listed = self.req("GET", "/v1/backup")
        self.assertEqual([row["folder"] for row in listed["backups"]], [made["folder"]])
        self.assertTrue(listed["backups"][0]["readable"])
        self.assertEqual(listed["backups"][0]["note"], "before an update")

        status, checked = self.req("POST", "/v1/backup/verify", {"folder": made["folder"]})
        self.assertEqual(status, 200, checked)
        self.assertTrue(checked["ok"])

        before = self._fingerprints()
        (self.data / "attachments" / "glued-cells.dxf").write_bytes(b"")

        status, refused = self.req("POST", "/v1/backup/restore", {"folder": made["folder"]})
        self.assertEqual(status, 409, refused)
        self.assertIn("confirm", refused["error"]["message"])

        status, done = self.req("POST", "/v1/backup/restore",
                                {"folder": made["folder"], "confirm": True})
        self.assertEqual(status, 200, done)
        self.assertEqual(done["restored"], made["file_count"])
        self.assertEqual(self._fingerprints(), before)

    def test_a_name_that_could_reach_outside_the_backups_folder_is_refused(self):
        for name in ("../../etc", "continuum-backup-../../x", "/etc", ""):
            status, refused = self.req("POST", "/v1/backup/verify", {"folder": name})
            self.assertEqual(status, 409, (name, refused))

    def test_a_backup_that_is_not_there_is_a_refusal_not_an_empty_answer(self):
        status, refused = self.req("POST", "/v1/backup/verify",
                                   {"folder": "continuum-backup-20260101-000000"})
        self.assertEqual(status, 409)
        self.assertIn("no backup", refused["error"]["message"])


if __name__ == "__main__":
    unittest.main()
