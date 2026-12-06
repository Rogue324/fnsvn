import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import commit_rules
import server


class NewFeaturesUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_store_normalizes_state_missing_admin_key(self):
        data = self.root / "data"
        (data / "config").mkdir(parents=True)
        (data / "config" / "state.json").write_text(
            json.dumps({"users": {}, "repositories": {}, "disabled_repositories": []}),
            encoding="utf-8",
        )
        store = server.Store(data)
        self.assertIn("admin", store.state)
        self.assertIsNone(store.state["admin"])

    def test_directory_size_sums_nested_files(self):
        repo = self.root / "repo"
        (repo / "db" / "revs").mkdir(parents=True)
        (repo / "format").write_bytes(b"5\n")
        (repo / "db" / "revs" / "0").write_bytes(b"x" * 1024)
        self.assertEqual(server.directory_size(repo), 1026)

    def test_parse_lslocks_handles_multiple_and_multiline_comments(self):
        sample = (
            "Path: /trunk/art/英雄.psd\n"
            "UUID Token: opaquelocktoken:1111\n"
            "Owner: alice\n"
            "Created: 2026-12-04 12:00:00 +0800 (Fri, 04 Dec 2026)\n"
            "Expires: \n"
            "Comment (2 lines):\n"
            "修改首页大图\n"
            "预计今晚解锁\n"
            "\n"
            "Path: /trunk/doc/spec.docx\n"
            "UUID Token: opaquelocktoken:2222\n"
            "Owner: bob\n"
            "Created: 2026-12-04 13:00:00 +0800 (Fri, 04 Dec 2026)\n"
            "Expires: \n"
            "Comment (0 lines):\n"
            "\n"
        )
        locks = server.parse_lslocks(sample)
        self.assertEqual(len(locks), 2)
        self.assertEqual(locks[0]["path"], "/trunk/art/英雄.psd")
        self.assertEqual(locks[0]["owner"], "alice")
        self.assertEqual(locks[0]["comment"], "修改首页大图\n预计今晚解锁")
        self.assertEqual(locks[1]["path"], "/trunk/doc/spec.docx")
        self.assertEqual(locks[1]["owner"], "bob")
        self.assertEqual(locks[1]["comment"], "")
        self.assertEqual(server.parse_lslocks(""), [])

    def test_verify_returns_ok_and_failure_results(self):
        store = server.Store(self.root / "data")
        repo_dir = store.repos / "demo"
        repo_dir.mkdir(parents=True)
        store.state["repositories"]["demo"] = {}

        with mock.patch.object(server, "run", return_value="3\n"), \
             mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                 ["svnadmin", "verify"], 0, b"", b"* Verified revision 0.\n* Verified revision 3.\n")):
            res = store.verify("demo")
        self.assertTrue(res["ok"])
        self.assertEqual(res["revision"], 3)
        self.assertIn("Verified revision 3", res["output"])

        with mock.patch.object(server, "run", return_value="3\n"), \
             mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                 ["svnadmin", "verify"], 1, b"", b"svnadmin: E160004: Corrupt revision 2\n")):
            res = store.verify("demo")
        self.assertFalse(res["ok"])
        self.assertIn("Corrupt revision 2", res["output"])

    def test_remove_locks_validates_paths_and_invokes_rmlocks(self):
        store = server.Store(self.root / "data")
        (store.repos / "demo").mkdir(parents=True)
        store.state["repositories"]["demo"] = {}

        with self.assertRaises(server.Error):
            store.remove_locks("demo", [])
        with self.assertRaises(server.Error):
            store.remove_locks("demo", ["relative/path.txt"])

        calls = []
        def fake_run(*args, **kwargs):
            calls.append(args)
            return ""

        with mock.patch.object(server, "run", side_effect=fake_run):
            res = store.remove_locks("demo", ["/trunk/a.psd", "/trunk/a.psd", "/trunk/b.psd"])
        self.assertEqual(res["removed"], ["/trunk/a.psd", "/trunk/b.psd"])
        self.assertEqual(calls[0][:2], ("svnadmin", "rmlocks"))
        self.assertEqual(calls[0][3:], ("/trunk/a.psd", "/trunk/b.psd"))
        self.assertEqual(calls[1][:2], ("svnadmin", "lslocks"))

    def test_create_repo_with_init_layout_creates_standard_dirs(self):
        store = server.Store(self.root / "data")
        calls = []

        def fake_run(*args, **kwargs):
            calls.append(args)
            if args[:2] == ("svnadmin", "create"):
                (Path(args[2]) / "conf").mkdir(parents=True, exist_ok=True)
                return ""
            if args[:2] == ("svnlook", "youngest"):
                return "1\n"
            if args[:2] == ("svnlook", "uuid"):
                return "uuid-123\n"
            return ""

        with mock.patch.object(server, "run", side_effect=fake_run):
            summary = store.create_repo("proj", init_layout=True)

        self.assertEqual(summary["name"], "proj")
        self.assertEqual(summary["revision"], 1)
        self.assertIn("size", summary)
        mkdir_calls = [c for c in calls if c[:2] == ("svn", "mkdir")]
        self.assertEqual(len(mkdir_calls), 1)
        self.assertTrue(mkdir_calls[0][-3].endswith("/trunk"))
        self.assertTrue(mkdir_calls[0][-2].endswith("/branches"))
        self.assertTrue(mkdir_calls[0][-1].endswith("/tags"))

    def test_commit_rules_save_validation_and_backward_compat(self):
        repo = self.root / "repo"
        (repo / "hooks").mkdir(parents=True)
        # Backward compatibility with old rules JSON
        (repo / "hooks" / "fnsvn-rules.json").write_text(
            json.dumps({"minMessageLength": 5, "notificationUrl": ""}), encoding="utf-8"
        )
        loaded = commit_rules.load(repo)
        self.assertEqual(loaded["minMessageLength"], 5)
        self.assertEqual(loaded["messageRegex"], "")
        self.assertEqual(loaded["maxFileSizeMB"], 0)
        self.assertEqual(loaded["blockedExtensions"], [])

        # Invalid regex rejected
        with self.assertRaises(ValueError):
            commit_rules.save(repo, {"minMessageLength": 0, "messageRegex": "[unclosed"})
        # Invalid maxFileSizeMB rejected
        with self.assertRaises(ValueError):
            commit_rules.save(repo, {"minMessageLength": 0, "maxFileSizeMB": -1})
        # Valid extended rules saved & normalized
        saved = commit_rules.save(repo, {
            "minMessageLength": 4,
            "messageRegex": r"^(feat|fix):",
            "maxFileSizeMB": 10,
            "blockedExtensions": [".TMP", "node_modules", ".tmp", ".DS_Store"],
            "notificationUrl": "",
        })
        self.assertEqual(saved["messageRegex"], r"^(feat|fix):")
        self.assertEqual(saved["maxFileSizeMB"], 10)
        self.assertEqual(saved["blockedExtensions"], [".tmp", "node_modules", ".ds_store"])

    def test_commit_rules_pre_commit_checks_regex_blocked_and_filesize(self):
        repo = self.root / "repo"
        (repo / "hooks").mkdir(parents=True)
        commit_rules.save(repo, {
            "minMessageLength": 4,
            "messageRegex": r"^(feat|fix):",
            "maxFileSizeMB": 2,
            "blockedExtensions": [".tmp", "node_modules", ".DS_Store"],
            "notificationUrl": "",
        })

        def run_with(log_text, changed_text="", sizes=None):
            sizes = sizes or {}
            def fake_check_output(cmd, **kwargs):
                field = cmd[1]
                if field == "log":
                    return log_text.encode("utf-8")
                if field == "changed":
                    return changed_text.encode("utf-8")
                if field == "filesize":
                    return str(sizes[cmd[5]]).encode("utf-8")
                raise AssertionError(f"Unexpected svnlook field: {field}")
            stderr = io.StringIO()
            with mock.patch.object(subprocess, "check_output", side_effect=fake_check_output), \
                 mock.patch.object(sys, "stderr", stderr):
                rc = commit_rules.run_hook("pre-commit", str(repo), "1-1")
            return rc, stderr.getvalue()

        # Regex mismatch
        rc, err = run_with("update readme")
        self.assertEqual(rc, 1)
        self.assertIn("不符合格式要求", err)

        # Blocked extension
        rc, err = run_with("fix: clean", "A   trunk/cache.TMP\n")
        self.assertEqual(rc, 1)
        self.assertIn(".tmp", err)

        # Blocked directory segment
        rc, err = run_with("feat: web", "A   web/node_modules/pkg/index.js\n")
        self.assertEqual(rc, 1)
        self.assertIn("node_modules", err)

        # Blocked dotfile
        rc, err = run_with("feat: mac", "A   trunk/.DS_Store\n")
        self.assertEqual(rc, 1)
        self.assertIn(".ds_store", err)

        # Oversized file (> 2 MB)
        rc, err = run_with("feat: asset", "A   trunk/big.psd\n", {"trunk/big.psd": 3 * 1024 * 1024})
        self.assertEqual(rc, 1)
        self.assertIn("超过上限 2 MB", err)

        # Deleted file is not blocked or size-checked; normal file passes
        rc, err = run_with("fix: ok", "D   trunk/old.tmp\nU   trunk/app.py\n", {"trunk/app.py": 1024})
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")

    def test_global_groups_api_and_paths_only_access_rules(self):
        import threading
        import urllib.error
        import urllib.request

        store = server.Store(self.root / "data")
        store.state["users"]["alice"] = "secret123"
        (store.repos / "demo").mkdir(parents=True)
        store.state["repositories"]["demo"] = {}
        store.sync()

        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        srv.store = store
        srv.svn_port = 3690
        srv.svn_host = ""
        srv.auth_required = False
        srv.maintenance = False
        srv.base_path = ""
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        def call(method, path, payload=None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"X-FnSVN-Request": "1"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read().decode("utf-8"))

        try:
            # Create global group via PUT /api/groups
            status, body = call("PUT", "/api/groups", {"groups": {"devs": ["alice"]}})
            self.assertEqual(status, 200)
            self.assertEqual(body["groups"], {"devs": ["alice"]})

            # Overview exposes groups
            with mock.patch.object(server, "run", side_effect=["0\n", "uuid-1\n"]):
                status, overview = call("GET", "/api/overview")
            self.assertEqual(status, 200)
            self.assertEqual(overview["groups"], {"devs": ["alice"]})

            # Paths-only access-rules preserves global groups
            status, body = call("PUT", "/api/repositories/demo/access-rules", {"paths": {"/trunk": {"@devs": "rw"}}})
            self.assertEqual(status, 200)
            self.assertEqual(store.state["groups"], {"devs": ["alice"]})

            # Deleting referenced group is rejected
            status, body = call("PUT", "/api/groups", {"groups": {}})
            self.assertEqual(status, 400)
            self.assertIn("使用被删除的用户组", body["error"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_backups_list_includes_created_at_and_restore_creates_repo(self):
        store = server.Store(self.root / "data")
        dump = store.root / "backups" / "FT-20261206T030000Z-abc123.svndump"
        dump.write_bytes(b"SVN-fs-dump-format-version: 2\n")

        calls = []
        def fake_run(*args, **kwargs):
            calls.append(args)
            if args[:2] == ("svnadmin", "create"):
                (Path(args[2]) / "conf").mkdir(parents=True, exist_ok=True)
                (Path(args[2]) / "format").write_text("5\n", encoding="utf-8")
                return ""
            if args[:2] == ("svnlook", "youngest"):
                return "7\n"
            if args[:2] == ("svnlook", "uuid"):
                return "uuid-restored\n"
            return ""

        with mock.patch.object(server, "run", side_effect=fake_run), \
             mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(["svnadmin", "load"], 0, b"", b"")):
            summary = store.restore_backup(dump.name, "FT-restored")

        self.assertEqual(summary["name"], "FT-restored")
        self.assertEqual(summary["revision"], 7)
        self.assertIn("FT-restored", store.state["repositories"])
        self.assertTrue((store.repos / "FT-restored" / "conf" / "svnserve.conf").is_file())
        self.assertTrue(any(c[:2] == ("svnadmin", "verify") for c in calls))

        # Restoring into an existing repo name fails with 409
        with self.assertRaises(server.Error) as ctx:
            store.restore_backup(dump.name, "FT-restored")
        self.assertEqual(ctx.exception.status, 409)

        # Invalid backup filename rejected
        with self.assertRaises(server.Error):
            store.restore_backup("../evil.svndump", "other")

    def test_delete_backup_and_permanent_delete_repository_and_admin_password_and_test_notify(self):
        import hashlib
        import secrets
        import threading
        import urllib.error
        import urllib.request

        store = server.Store(self.root / "data")
        # Seed admin account
        salt = secrets.token_hex(16)
        digest = hashlib.scrypt(b"old-password-1234", salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
        store.state["admin"] = {"username": "admin", "salt": salt, "hash": digest}
        # Seed a repository directory and backup file
        repo_dir = store.repos / "temp-repo"
        repo_dir.mkdir(parents=True)
        (repo_dir / "format").write_text("5\n", encoding="utf-8")
        store.state["repositories"]["temp-repo"] = {}
        store.sync()
        dump = store.root / "backups" / "temp-repo-20261206T030000Z-abc123.svndump"
        dump.write_bytes(b"dumpdata")

        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        srv.store = store
        srv.svn_port = 3690
        srv.svn_host = ""
        srv.auth_required = False
        srv.maintenance = False
        srv.web_only = True
        srv.base_path = ""
        srv.settings_lock = threading.Lock()
        srv.stop_event = threading.Event()
        srv.svn_process = None
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        def call(method, path, payload=None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"X-FnSVN-Request": "1"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read().decode("utf-8"))

        try:
            # 1. Delete backup
            status, body = call("DELETE", f"/api/backups/{dump.name}")
            self.assertEqual(status, 200)
            self.assertFalse(dump.exists())
            status, _ = call("DELETE", f"/api/backups/{dump.name}")
            self.assertEqual(status, 404)

            # 2. Test notification webhook
            fake_resp = mock.MagicMock()
            fake_resp.status = 204
            fake_resp.read.return_value = b""
            fake_resp.__enter__.return_value = fake_resp
            orig_urlopen = urllib.request.urlopen
            def selective_urlopen(req, *args, **kwargs):
                if getattr(req, "full_url", "").startswith("https://example.com/"):
                    return fake_resp
                return orig_urlopen(req, *args, **kwargs)
            with mock.patch.object(urllib.request, "urlopen", side_effect=selective_urlopen):
                status, body = call("POST", "/api/repositories/temp-repo/commit-rules/test-notify",
                                    {"notificationUrl": "https://example.com/hook"})
            self.assertEqual(status, 200)
            self.assertEqual(body["status"], 204)

            # 3. Permanent delete repository (no data/deleted quarantine)
            status, body = call("DELETE", "/api/repositories/temp-repo", {"confirmName": "temp-repo"})
            self.assertEqual(status, 200)
            self.assertFalse(repo_dir.exists())
            self.assertFalse((store.root / "deleted").exists())

            # 4. Change Web admin password
            status, _ = call("POST", "/api/admin/password",
                             {"currentPassword": "wrong-password", "newPassword": "new-password-5678"})
            self.assertEqual(status, 401)
            status, body = call("POST", "/api/admin/password",
                                {"currentPassword": "old-password-1234", "newPassword": "new-password-5678"})
            self.assertEqual(status, 200)
            new_admin = store.state["admin"]
            expected = hashlib.scrypt(b"new-password-5678", salt=bytes.fromhex(new_admin["salt"]), n=16384, r=8, p=1).hex()
            self.assertEqual(new_admin["hash"], expected)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
