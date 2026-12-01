import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "unraid-plugin/include/lib.php"
CONTROL = ROOT / "unraid-plugin/include/control.php"
RUNNER = ROOT / "tests/php_lib_runner.php"
PHP = shutil.which("php")
REQUEST_ID = "0123456789abcdef0123456789abcdef"


@unittest.skipUnless(PHP, "These tests need the PHP command line.")
class UnraidPhpLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fluxer-php-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def run_php(self, calls):
        payload = json.dumps([{"function": function, "args": list(args)} for function, *args in calls])
        result = subprocess.run(
            [PHP, "-d", "display_errors=stderr", "-d", "error_reporting=-1", str(RUNNER)],
            input=payload, text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def check_table(self, function, cases, *extra):
        results = self.run_php([(function, value, *extra) for value, _ in cases])
        for (value, expected), actual in zip(cases, results):
            with self.subTest(function=function, value=value):
                self.assertEqual(actual, expected)

    def test_library_loads_without_output_and_control_uses_it(self):
        self.assertEqual(self.run_php([]), [])
        control = CONTROL.read_text()
        self.assertIn("require __DIR__ . '/lib.php';", control)
        for name in re.findall(r"^function (\w+)\(", LIB.read_text(), re.MULTILINE):
            with self.subTest(function=name):
                self.assertNotIn(f"function {name}(", control)
        self.assertIsNone(
            re.search(r"\b(?:header|echo|print|printf|exit|die|reply|http_response_code)\s*[(;'\"]", LIB.read_text()),
            "lib.php must not send output or end the request",
        )

    def setup_accepts(self, domain, nas_ip):
        """Runs setup.sh validation only. An existing .env stops setup right after validation."""
        folder = Path(tempfile.mkdtemp(dir=self.base))
        shutil.copy2(ROOT / "setup.sh", folder / "setup.sh")
        (folder / ".env").write_text("FLUXER_DOMAIN='kept'\n")
        result = subprocess.run(
            ["bash", str(folder / "setup.sh"), domain, "admin@example.com", nas_ip],
            text=True, capture_output=True, timeout=20,
        )
        return "The .env file exists." in result.stderr

    def test_domain_validation_matches_setup(self):
        cases = [
            ("chat.example.com", True), ("a.b", True), ("xn--bcher-kva.example", True),
            ("a" * 63 + ".example.com", True), ("example", False), ("chat.example.com.", False),
            ("-chat.example.com", False), ("chat-.example.com", False), ("chat..example.com", False),
            ("https://chat.example.com", False), ("chat.example.com:443", False), ("chat.example.com/path", False),
            ("a" * 64 + ".example.com", False), ("chat_example.com", False), ("Chat.Example.com", False),
            ("chat.example.com\n", False),
        ]
        self.check_table("validDomain", cases)
        for domain, expected in cases:
            if "\n" in domain:
                continue
            with self.subTest(setup=domain):
                self.assertEqual(self.setup_accepts(domain, "192.168.1.10"), expected)

    def test_nas_address_validation_matches_setup(self):
        cases = [
            ("10.0.0.1", True), ("172.16.0.1", True), ("172.31.255.254", True), ("192.168.1.10", True),
            ("100.64.0.1", True), ("100.127.255.254", True), ("172.15.0.1", False), ("172.32.0.1", False),
            ("100.63.0.1", False), ("100.128.0.1", False), ("192.169.1.1", False), ("203.0.113.10", False),
            ("127.0.0.1", False), ("192.168.001.10", False), ("192.168.1.256", False), ("192.168.1", False),
        ]
        self.check_table("validNasAddress", cases)
        for address, expected in cases:
            with self.subTest(setup=address):
                self.assertEqual(self.setup_accepts("chat.example.com", address), expected)

    def test_email_validation(self):
        self.check_table("validEmail", [
            ("admin@example.com", True), ("first.last+fluxer@mail.example.com", True),
            ("admin@ex_ample.com", False), ("admin@-example.com", False), ("a..b@example.com", False),
            ("admin example@example.com", False), ("admin@example", False), ("", False),
        ])

    def test_saved_value_reads_like_compose_and_fluxerctl(self):
        env = self.base / ".env"
        env.write_text(
            "FLUXER_DOMAIN='first.example.com'\n"
            "FLUXER_SETUP_TOKEN=\"abc\"\n"
            "POSTGRES_PASSWORD='private'\n"
            "FLUXER_DOMAIN=\"last.example.com\" \r\n"
        )
        results = self.run_php([
            ("savedValue", "FLUXER_DOMAIN", str(env)),
            ("savedValue", "FLUXER_SETUP_TOKEN", str(env)),
            ("savedValue", "POSTGRES_PASSWORD", str(env)),
            ("savedValue", "FLUXER_DOMAIN", str(self.base / "missing")),
        ])
        self.assertEqual(results, ["last.example.com", "abc", None, None])
        env.write_text("FLUXER_DOMAIN='unmatched.example.com\"\nFLUXER_SETUP_TOKEN=plain\n")
        self.assertEqual(
            self.run_php([("savedValue", "FLUXER_DOMAIN", str(env)), ("savedValue", "FLUXER_SETUP_TOKEN", str(env))]),
            ["'unmatched.example.com\"", "plain"],
        )

    def test_token_errors_name_the_field(self):
        token = "A1b2_C3d4-E5f6.G7h8+/="
        label = "Cloudflare Tunnel token"
        cases = [
            (token[:20], None), ("x" * 8192, None),
            (token[:19], "The Cloudflare Tunnel token is too short. Paste the whole token value."),
            ("x" * 8193, "The Cloudflare Tunnel token is too long. Paste only the token value."),
            (token + " " + token, "The Cloudflare Tunnel token contains spaces. Paste only the token value."),
            (token + "#", "The Cloudflare Tunnel token contains characters that Cloudflare tokens do not use. Paste only the token value."),
        ]
        results = self.run_php([("tokenError", label, value, True) for value, _ in cases])
        for (value, expected), actual in zip(cases, results):
            with self.subTest(length=len(value)):
                self.assertEqual(actual, expected)
        self.assertEqual(
            self.run_php([("tokenError", label, "", True), ("tokenError", label, "", False)]),
            ["Enter both Cloudflare tokens before you save setup.", None],
        )

    def test_tunnel_token_is_taken_from_a_pasted_install_command(self):
        token = "eyJhIjoiMTIzNDU2Nzg5MCIsInQiOiJhYmMifQ=="
        cases = [
            (f"cloudflared.exe service install {token}", token),
            (f"sudo cloudflared service install {token}", token),
            (f"docker run cloudflare/cloudflared:latest tunnel --no-autoupdate run --token {token}", token),
            (f"cloudflared tunnel run --token={token}", token),
            (token, token),
            (f"my token is {token}", f"my token is {token}"),
        ]
        self.check_table("tunnelTokenFromCommand", cases)

    def test_compose_status_separates_missing_and_outdated(self):
        cases = [
            ((0, "2.24.4"), "ok"), ((0, "v2.40.0\n"), "ok"), ((0, "2.40.0-desktop.1"), "ok"), ((0, "5.0.0"), "ok"),
            ((0, "2.24.3"), "outdated"), ((0, "1.29.2"), "outdated"), ((0, "unknown"), "outdated"),
            ((1, ""), "missing"), ((124, "The controller did not respond within 5 seconds."), "missing"), ((None, ""), "missing"),
        ]
        results = self.run_php([("composeStatus", *arguments) for arguments, _ in cases])
        for (arguments, expected), actual in zip(cases, results):
            with self.subTest(arguments=arguments):
                self.assertEqual(actual, expected)

    def test_operation_info_keeps_only_expected_fields(self):
        backup = {"id": "backup-Abc123", "release": "2026.1102.205049", "created_at": "2026-11-15T03:05:00Z", "available": True}
        info = {
            "state": "ready", "available": True, "message": "Ready.", "phase": None, "request_id": "NOT-A-REQUEST",
            "backups": [backup, {**backup, "id": "../escape"}, {**backup, "id": "backup-Def456", "created_at": "yesterday"},
                        {**backup, "id": "backup-Ghi789", "available": False, "reason": "Another address."}, "junk"],
            "preserved_projects": [
                {"path": "/mnt/user/appdata/fluxer-upgrades/displaced-Abc123/project", "origin": "failed_upgrade",
                 "restore_id": "backup-Abc123", "replaced_id": "bad", "created_at": "2026-11-15T03:05:00Z"},
                {"path": "/etc/passwd", "origin": "restore", "created_at": "2026-11-15T03:05:00Z"},
            ],
            "preserved": None,
        }
        restore, unusable, upgrade, broken = self.run_php([
            ("normaliseOperationInfo", "restore", info),
            ("normaliseOperationInfo", "restore", {**info, "backups": [{**backup, "available": False}]}),
            ("normaliseOperationInfo", "upgrade", {"state": "ready", "available": True, "installed": "2026.1102.205049",
                                                   "target": "bad target", "request_id": REQUEST_ID}),
            ("normaliseOperationInfo", "upgrade", {"state": "exploded"}),
        ])
        self.assertTrue(restore["available"])
        self.assertIsNone(restore["request_id"])
        self.assertEqual([item["id"] for item in restore["backups"]], ["backup-Abc123", "backup-Ghi789"])
        self.assertEqual(restore["backups"][1]["reason"], "Another address.")
        self.assertEqual(len(restore["preserved_projects"]), 1)
        self.assertIsNone(restore["preserved_projects"][0]["replaced_id"])
        self.assertFalse(unusable["available"])
        self.assertEqual((upgrade["available"], upgrade["target"], upgrade["request_id"]), (False, None, REQUEST_ID))
        self.assertEqual((broken["state"], broken["message"]), ("unavailable", "The upgrade status is not available."))

    def test_action_info_keeps_only_expected_fields(self):
        record = {
            "locked": False, "action": "start", "state": "failed", "message": "Docker Compose could not start Fluxer (exit code 1).",
            "request_id": REQUEST_ID, "started_at": "2026-12-01T10:00:00Z", "finished_at": "2026-12-01T10:01:00Z", "exit_code": 1,
        }
        idle = {"locked": False, "action": None, "state": "idle", "message": "", "request_id": None,
                "started_at": None, "finished_at": None, "exit_code": None}
        results = self.run_php([
            ("normaliseActionInfo", record),
            ("normaliseActionInfo", {**record, "action": "upgrade"}),
            ("normaliseActionInfo", {**record, "state": "exploded", "locked": True}),
            ("normaliseActionInfo", {**record, "request_id": REQUEST_ID.upper(), "started_at": "today", "exit_code": 300}),
            ("normaliseActionInfo", {**record, "locked": "true"}),
            ("normaliseActionInfo", None),
        ])
        self.assertEqual(results[0], record)
        self.assertEqual(results[1], idle)
        self.assertEqual(results[2], {**idle, "locked": True})
        self.assertEqual((results[3]["request_id"], results[3]["started_at"], results[3]["exit_code"]), (None, None, None))
        self.assertFalse(results[4]["locked"])
        self.assertEqual(results[5], idle)

    def test_pending_uses_structured_fields(self):
        idle = {"locked": False, "state": "idle"}
        cases = [
            ((idle, {"state": "ready"}, {"state": "idle"}), False),
            (({"locked": True, "state": "completed"}, {"state": "ready"}, {"state": "idle"}), True),
            (({"locked": False, "state": "running"}, {"state": "ready"}, {"state": "idle"}), True),
            ((idle, {"state": "running"}, {"state": "idle"}), True),
            ((idle, {"state": "failed"}, {"state": "running"}), True),
        ]
        results = self.run_php([("statusPending", *arguments) for arguments, _ in cases])
        self.assertEqual(results, [expected for _, expected in cases])

    def test_controller_lock_reaches_the_page_as_pending(self):
        project = self.base / "fluxer"
        project.mkdir()
        env = {
            **os.environ,
            "FLUXER_PLUGIN_DIR": str(self.base / "plugin"),
            "FLUXER_PROJECT_DIR": str(project),
            "FLUXER_LOCK_FILE": str(self.base / "fluxer.lock"),
            "FLUXER_STATE_DIR": str(self.base / "state"),
        }

        def pending():
            info = subprocess.run(
                ["bash", str(ROOT / "unraid-plugin/scripts/fluxerctl"), "action_info"],
                env=env, text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            action = self.run_php([("normaliseActionInfo", json.loads(info.stdout))])[0]
            return self.run_php([("statusPending", action, {"state": "ready"}, {"state": "idle"})])[0]

        self.assertFalse(pending())
        with open(env["FLUXER_LOCK_FILE"], "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertTrue(pending())
        self.assertFalse(pending())


if __name__ == "__main__":
    unittest.main()
