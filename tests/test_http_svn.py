"""Real Apache mod_dav_svn HTTP Subversion unit and integration tests."""
import http.cookiejar
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import http_svn


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class HttpSvnUnitTests(unittest.TestCase):
    def test_apr1_hash_format_and_determinism(self):
        hashed = http_svn.apr1_hash("secret123", "AbCdEfGh")
        self.assertTrue(hashed.startswith("$apr1$AbCdEfGh$"))
        self.assertEqual(hashed, http_svn.apr1_hash("secret123", "AbCdEfGh"))
        self.assertNotEqual(hashed, http_svn.apr1_hash("other123", "AbCdEfGh"))

    def test_format_htpasswd_contains_all_users(self):
        rendered = http_svn.format_htpasswd({"alice": "pass1", "bob": "pass2"})
        lines = rendered.strip().splitlines()
        self.assertEqual(2, len(lines))
        self.assertTrue(lines[0].startswith("alice:$apr1$"))
        self.assertTrue(lines[1].startswith("bob:$apr1$"))


@unittest.skipUnless(
    all(shutil.which(s) for s in ("svn", "svnadmin", "svnlook", "svnserve")) and http_svn.available(),
    "Subversion and Apache mod_dav_svn required",
)
class HttpSvnIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="fnsvn-http-int-")
        cls.data = Path(cls.tmp.name) / "data"
        cls.port = free_port()
        cls.svn_port = free_port()
        cls.http_port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        cls.log = (Path(cls.tmp.name) / "server.log").open("w+")
        cls.proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "server.py"),
                "--host", "127.0.0.1",
                "--port", str(cls.port),
                "--data", str(cls.data),
                "--svn-port", str(cls.svn_port),
                "--http-port", str(cls.http_port),
            ],
            stdout=cls.log,
            stderr=cls.log,
        )
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1).close()
                return
            except (OSError, urllib.error.URLError):
                if cls.proc.poll() is not None:
                    cls.log.seek(0)
                    error = cls.log.read()
                    cls.log.close()
                    cls.tmp.cleanup()
                    raise RuntimeError(error)
                time.sleep(0.1)
        raise RuntimeError("Server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=15)
        cls.log.close()
        cls.tmp.cleanup()

    def api(self, path, data=None, method="GET", expected=200):
        request = urllib.request.Request(
            self.base + path,
            method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json", "X-FnSVN-Request": "1"},
        )
        try:
            result = self.opener.open(request, timeout=20)
        except urllib.error.HTTPError as exc:
            result = exc
        with result:
            body = result.read()
            self.assertEqual(expected, result.status, body.decode("utf-8", "replace"))
            return json.loads(body) if body else None

    def svn(self, *args, success=True):
        result = subprocess.run(["svn", *args, "--non-interactive", "--no-auth-cache"], capture_output=True, timeout=20)
        self.assertEqual(success, result.returncode == 0, result.stderr.decode("utf-8", "replace"))
        return result.stdout.decode("utf-8", "replace")

    def test_http_svn_full_lifecycle_and_permissions(self):
        self.api("/api/setup", {"username": "admin", "password": "secure-admin-password"}, "POST")
        settings = self.api("/api/settings")
        self.assertFalse(settings["httpEnabled"])
        self.assertTrue(settings["httpAvailable"])

        # Same port as svn:// must be rejected.
        self.api(
            "/api/settings",
            {
                "repositoriesPath": settings["repositoriesPath"],
                "svnHost": "",
                "webAuthRequired": True,
                "httpEnabled": True,
                "httpPort": self.svn_port,
            },
            "PUT",
            expected=400,
        )

        # Enable HTTP SVN live.
        updated = self.api(
            "/api/settings",
            {
                "repositoriesPath": settings["repositoriesPath"],
                "svnHost": "",
                "webAuthRequired": True,
                "httpEnabled": True,
                "httpPort": self.http_port,
            },
            "PUT",
        )
        self.assertTrue(updated["httpEnabled"])
        self.assertEqual(self.http_port, updated["httpPort"])
        overview = self.api("/api/overview")
        self.assertTrue(overview["httpEnabled"])
        self.assertEqual(self.http_port, overview["httpPort"])

        # Create repo, users, group, and permissions.
        self.api("/api/repositories", {"name": "webproj", "initLayout": True}, "POST", expected=201)
        self.api("/api/users", {"username": "alice", "password": "alice-http-password"}, "POST")
        self.api("/api/users", {"username": "bob", "password": "bob-http-password"}, "POST")
        self.api("/api/repositories/webproj/permissions", {"permissions": {"alice": "rw", "bob": "r"}}, "PUT")

        http_url = f"http://127.0.0.1:{self.http_port}/svn/webproj"
        alice_creds = ["--username", "alice", "--password", "alice-http-password"]
        bob_creds = ["--username", "bob", "--password", "bob-http-password"]

        # Anonymous and wrong password must be rejected.
        self.svn("list", http_url, success=False)
        self.svn("list", http_url, "--username", "alice", "--password", "wrong", success=False)

        # rw user can checkout, commit, and branch (COPY).
        work = str(Path(self.tmp.name) / "http-wc")
        self.svn("checkout", http_url + "/trunk", work, *alice_creds)
        (Path(work) / "readme.txt").write_text("hello http svn\n", encoding="utf-8")
        self.svn("add", str(Path(work) / "readme.txt"))
        self.svn("commit", work, "-m", "Add readme over HTTP", *alice_creds)
        self.svn("copy", http_url + "/trunk", http_url + "/branches/v1", "-m", "Branch v1 over HTTP", *alice_creds)

        # r user can read, cannot write.
        self.assertIn("readme.txt", self.svn("list", http_url + "/trunk", *bob_creds))
        self.svn("mkdir", http_url + "/trunk/denied", "-m", "should fail", *bob_creds, success=False)

        # Commit rules hook is enforced over HTTP as well.
        self.api("/api/repositories/webproj/commit-rules", {"minMessageLength": 8, "notificationUrl": ""}, "PUT")
        self.svn("mkdir", http_url + "/trunk/short", "-m", "bad", *alice_creds, success=False)
        self.svn("mkdir", http_url + "/trunk/valid", "-m", "Long enough HTTP commit message", *alice_creds)

        # Subdirectory group permissions enforced over HTTP.
        self.api("/api/groups", {"groups": {"devs": ["bob"]}}, "PUT")
        self.api("/api/repositories/webproj/access-rules", {"paths": {"/trunk/valid": {"@devs": "rw"}}}, "PUT")
        self.svn("mkdir", http_url + "/trunk/valid/bobdir", "-m", "Bob allowed in subdir", *bob_creds)

        # Disabling repo blocks HTTP access; re-enabling restores it.
        self.api("/api/repositories/webproj/status", {"enabled": False}, "PUT")
        self.svn("list", http_url, *alice_creds, success=False)
        self.api("/api/repositories/webproj/status", {"enabled": True}, "PUT")
        self.assertIn("trunk/", self.svn("list", http_url, *alice_creds))

        # Port conflict during live port change rolls back cleanly.
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("0.0.0.0", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        try:
            self.api(
                "/api/settings",
                {
                    "repositoriesPath": settings["repositoriesPath"],
                    "svnHost": "",
                    "webAuthRequired": True,
                    "httpEnabled": True,
                    "httpPort": busy_port,
                },
                "PUT",
                expected=400,
            )
        finally:
            blocker.close()
        # Original HTTP port must still be serving after rollback!
        self.assertIn("trunk/", self.svn("list", http_url, *alice_creds))

        # Disable HTTP live and verify port is closed.
        disabled = self.api(
            "/api/settings",
            {
                "repositoriesPath": settings["repositoriesPath"],
                "svnHost": "",
                "webAuthRequired": True,
                "httpEnabled": False,
                "httpPort": self.http_port,
            },
            "PUT",
        )
        self.assertFalse(disabled["httpEnabled"])
        self.svn("list", http_url, *alice_creds, success=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
