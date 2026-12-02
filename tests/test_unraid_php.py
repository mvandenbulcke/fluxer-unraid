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
            ["Enter the Cloudflare Tunnel token before you save setup.", None],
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
            ((idle, {}, {}, {"layout": "container", "operation": {"state": "completed"}}), False),
            ((idle, {}, {}, {"layout": "container", "operation": {"state": "running"}}), True),
            ((idle, {}, {}, {"layout": "moving", "operation": {"state": "idle"}}), True),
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


    def test_action_lists(self):
        actions, background = self.run_php([("fluxerActions",), ("backgroundActions",)])
        self.assertEqual(actions, ACTIONS)
        self.assertNotIn("prepare", actions)
        self.assertLessEqual(set(background), set(actions))
        self.assertEqual(set(background), {
            "start", "stop", "upgrade", "restore", "release_upgrade", "backup_now", "backup_restore", "move", "move_finish", "move_undo",
        })

    def test_each_action_runs_only_in_its_layouts(self):
        allowed = {
            "status": LAYOUTS + ["unavailable"],
            "configure": ["none"],
            "save_tokens": ["classic", "container", "moved"],
            "start": ["classic", "container", "moved"],
            "stop": ["classic", "container", "moved"],
            "setup_token": ["classic", "container", "moved"],
            "auto_upgrade_set": ["classic", "container", "moved"],
            "upgrade": ["classic"],
            "restore": ["classic", "none"],
            "retention_set": ["classic", "none"],
            "release_upgrade": ["container", "moved"],
            "backup_now": ["container", "moved"],
            "backup_settings": ["container", "moved"],
            "backup_restore": ["container", "moved"],
            "move_check": ["classic"],
            "move": ["classic"],
            "move_finish": ["moved"],
            "move_undo": ["moved", "move_interrupted"],
        }
        self.assertEqual(sorted(allowed), sorted(ACTIONS))
        cases = [(action, layout) for action in ACTIONS for layout in LAYOUTS + ["unavailable", "bogus"]]
        results = self.run_php([("layoutRefusal", action, layout) for action, layout in cases])
        for (action, layout), refusal in zip(cases, results):
            with self.subTest(action=action, layout=layout):
                if layout in allowed[action]:
                    self.assertIsNone(refusal)
                    continue
                self.assertIsInstance(refusal, str)
                self.assertNotIn("—", refusal)
                if layout == "moving":
                    self.assertEqual(refusal, "Another Fluxer operation is in progress. Wait for it to finish.")
                elif layout == "move_interrupted":
                    self.assertEqual(refusal, "The move stopped before it finished. Select Undo the move in Settings > Fluxer.")
        self.assertEqual(
            self.run_php([
                ("layoutRefusal", "prepare", "none"), ("layoutRefusal", "configure", "classic"),
                ("layoutRefusal", "start", "none"), ("layoutRefusal", "backup_now", "classic"),
                ("layoutRefusal", "upgrade", "container"), ("layoutRefusal", "move", "moved"),
            ]),
            ["The requested action is not available.",
             "Fluxer already has settings. Use the token form to change the Cloudflare Tunnel token.",
             "Save setup before you start Fluxer.",
             "Move Fluxer to the single container before you use this action.",
             "This action is only for the old containers. Fluxer now runs in the single container.",
             "Fluxer already runs in the single container."],
        )

    def test_data_folder_validation(self):
        valid = [
            "/mnt/nand/fluxer", "/mnt/nand/appdata/fluxer-data", "/mnt/cache/appdata/fluxer-data", "/mnt/disk1/fluxer/data",
            "/mnt/zfs-capacity/a_b/c.d", "/mnt/nand/" + "a" * 245,
        ]
        invalid = [
            "", "relative/path", "/mnt/nand", "/mnt/nand/", "/mnt/nand/fluxer/", "/mnt//nand/fluxer", "/mnt/nand//fluxer",
            "/mnt/nand/./fluxer", "/mnt/nand/../fluxer", "/mnt/nand/fluxer/..", "/mnt/nand/fluxer/.",
            "/mnt/user/appdata/fluxer", "/mnt/user0/appdata/fluxer", "/mnt/rootshare/a/b", "/mnt/remotes/a/b",
            "/mnt/addons/a/b", "/mnt/disks/usb/fluxer", "/srv/nand/fluxer", "/mnt/nand/flux er", "/mnt/nand/fluxer\n",
            "/mnt/nand/fluxer$(id)", "/mnt/nand/" + "a" * 246, "/mnt/nand/café",
        ]
        results = self.run_php([("dataFolderError", value) for value in valid + invalid])
        for value, error in zip(valid + invalid, results):
            with self.subTest(value=value):
                if value in valid:
                    self.assertIsNone(error)
                else:
                    self.assertIsInstance(error, str)
        self.assertEqual(
            self.run_php([("dataFolderError", "/mnt/user/appdata/fluxer"), ("dataFolderError", "/mnt/nand")]),
            ["Fluxer cannot keep its data in /mnt/user. Use a pool, such as /mnt/cache, or an array disk.",
             "Use a folder inside a pool or array disk, such as /mnt/cache/appdata/fluxer-data."],
        )

    def test_copy_folder_validation(self):
        cases = [
            ("", None), ("/mnt/user/backups", None), ("/mnt/user/backups/fluxer", None), ("/mnt/disk3/backups/fluxer", None),
            ("/mnt/nand/backups", None),
        ]
        results = self.run_php([("copyFolderError", value) for value, _ in cases])
        self.assertEqual(results, [expected for _, expected in cases])
        for value in ["/mnt/user", "/mnt/user0/backups", "/mnt/disks/usb/backups", "/mnt/remotes/nas/backups", "/backups/fluxer",
                      "/mnt/user/backups/", "/mnt/user/../etc", "backups", "/mnt/user/back ups"]:
            with self.subTest(value=value):
                self.assertIsInstance(self.run_php([("copyFolderError", value)])[0], str)

    def test_backup_ids_name_a_folder_and_an_archive(self):
        name = "fluxer-chat.example.com-20261202-030000.tar.zst"
        cases = [
            (f"data/{name}", f"data/{name}"), (f"copy/{name}", f"copy/{name}"),
            ("copy/fluxer-chat.example.com-20261202-030000-2.tar.zst", "copy/fluxer-chat.example.com-20261202-030000-2.tar.zst"),
            (name, None), (f"other/{name}", None), (f"data/../{name}", None), (f"data/{name}.partial", None),
            ("data/fluxer-Chat.example.com-20261202-030000.tar.zst", None), ("data/fluxer-chat.example.com-2026120-030000.tar.zst", None),
            (f"data/{name}\n", None), (None, None), (12, None),
        ]
        self.check_table("containerBackupId", cases)

    def test_backup_settings_validation(self):
        cases = [
            (("daily", "7", "7", ""), None), (("weekly", "1", "365", "/mnt/user/backups/fluxer"), None), (("off", "365", "1", ""), None),
            (("hourly", "7", "7", ""), "Select daily, weekly, or off for scheduled backups."),
            (("daily", "0", "7", ""), "Keep from 1 to 365 scheduled backups."),
            (("daily", "366", "7", ""), "Keep from 1 to 365 scheduled backups."),
            (("daily", "07", "7", ""), "Keep from 1 to 365 scheduled backups."),
            (("daily", "7", "x", ""), "Keep from 1 to 365 backup copies."),
            (("daily", "7", "7", "/mnt/user0/backups"), "Use a copy folder in a share, pool, or array disk, such as /mnt/user/backups/fluxer."),
        ]
        results = self.run_php([("backupSettingsError", *arguments) for arguments, _ in cases])
        for (arguments, expected), actual in zip(cases, results):
            with self.subTest(arguments=arguments):
                self.assertEqual(actual, expected)

    def test_container_info_keeps_only_expected_fields(self):
        info = container_info()
        info["secret"] = FAKE_SECRET
        info["backups"]["list"].append({"id": "data/../../etc/passwd", "created_at": "2026-12-02T03:00:00Z", "size": 1, "token": FAKE_SECRET})
        info["backups"]["list"].append({"id": "data/fluxer-chat.example.com-20261201-030000.tar.zst", "created_at": "yesterday", "size": 1})
        info["backups"]["list"].append({"id": "copy/fluxer-chat.example.com-20261203-030000.tar.zst", "created_at": "2026-12-03T03:00:00Z",
                                        "size": -5, "made_by_plugin": "yes"})
        info["move"]["left_out_settings"] = ["MY_OWN_KEY", f"MY_KEY={FAKE_SECRET}", "MY_OWN_KEY", 7]
        info["setup"]["pools"] = ["nand", "zfs-capacity", "user", "../x", "nand"]
        info["operation"] = {"operation": "backup", "state": "completed", "phase": None, "message": "Backup saved: x.",
                             "request_id": REQUEST_ID, "started_at": "2026-12-02T03:00:00Z", "finished_at": "2026-12-02T03:01:00Z",
                             "password": FAKE_SECRET}
        info["refused"] = {"action": "move", "request_id": REQUEST_ID, "message": "Another Fluxer operation is in progress.",
                           "finished_at": "2026-12-02T04:00:02Z", "token": FAKE_SECRET}
        result = self.run_php([("normaliseContainerInfo", info)])[0]
        self.assertNotIn(FAKE_SECRET, json.dumps(result))
        self.assertEqual(sorted(result), sorted(CONTAINER_KEYS))
        self.assertEqual(result["layout"], "container")
        self.assertEqual(result["setup"], {"pools": ["nand", "zfs-capacity"], "suggested": "/mnt/nand/appdata/fluxer-data"})
        self.assertEqual(result["data_folder"], "/mnt/nand/appdata/fluxer-data")
        self.assertEqual(result["domain"], "chat.example.com")
        self.assertEqual(result["release"], {"installed": "2026.1124.80040", "bundled": "2026.1201.184727", "available": True, "message": ""})
        self.assertEqual(result["operation"], {k: v for k, v in info["operation"].items() if k != "password"})
        self.assertEqual([item["id"] for item in result["backups"]["list"]], [
            "copy/fluxer-chat.example.com-20261203-030000.tar.zst", "data/fluxer-chat.example.com-20261202-030000.tar.zst",
        ])
        self.assertEqual(result["backups"]["list"][0], {
            "id": "copy/fluxer-chat.example.com-20261203-030000.tar.zst", "created_at": "2026-12-03T03:00:00Z",
            "size": None, "made_by_plugin": False,
        })
        self.assertEqual(result["backups"]["list"][1]["size"], 12345)
        self.assertEqual((result["backups"]["schedule"], result["backups"]["keep"], result["backups"]["copy_keep"]), ("daily", 7, 7))
        self.assertEqual(result["move"]["left_out_settings"], ["MY_OWN_KEY"])
        self.assertFalse(result["move"]["available"])
        self.assertEqual(result["tunnel_route"], {"service": "HTTP", "url": "fluxer:8080"})
        self.assertEqual(result["auto_upgrade"], {"enabled": False, "last_attempt": None})
        self.assertEqual(result["refused"], {"action": "move", "request_id": REQUEST_ID,
                                             "message": "Another Fluxer operation is in progress.",
                                             "finished_at": "2026-12-02T04:00:02Z"})

    def test_container_info_falls_back_to_safe_values(self):
        broken = {
            "layout": "exploded", "setup": "x", "data_folder": "/mnt/user/appdata/fluxer", "domain": "https://chat.example.com",
            "release": {"installed": "bad release", "bundled": "2026.1201.184727", "available": True, "message": 5},
            "operation": {"operation": "format_disk", "state": "running", "message": "No."},
            "backups": {"schedule": "hourly", "keep": 0, "copy_folder": "/etc", "copy_keep": "7", "list": {"a": 1}},
            "move": {"state": "teleported", "available": "true"},
            "tunnel_route": {"service": "FTP", "url": "fluxer:8080"},
            "auto_upgrade": {"enabled": "false"},
            "refused": {"action": "format_disk", "request_id": REQUEST_ID, "message": "No."},
        }
        empty, junk = self.run_php([("normaliseContainerInfo", None), ("normaliseContainerInfo", broken)])
        for result in (empty, junk):
            with self.subTest(result=result):
                self.assertEqual(result["layout"], "unavailable")
                self.assertEqual(result["setup"], {"pools": [], "suggested": None})
                self.assertIsNone(result["data_folder"])
                self.assertIsNone(result["domain"])
                self.assertFalse(result["release"]["available"])
                self.assertEqual(result["operation"], IDLE_OPERATION)
                self.assertEqual(result["backups"], {"schedule": None, "keep": None, "copy_folder": "", "copy_keep": None, "list": []})
                self.assertEqual(result["move"], {"state": "none", "available": False, "message": "", "data_folder": None,
                                                  "moved_at": None, "left_out_settings": []})
                self.assertIsNone(result["tunnel_route"])
                self.assertIsNone(result["auto_upgrade"])
                self.assertIsNone(result["refused"])
        # An upgrade is not available while another operation runs.
        info = container_info()
        info["operation"] = {"operation": "backup", "state": "running", "request_id": REQUEST_ID}
        classic = {**container_info(), "layout": "classic", "move": {**container_info()["move"], "available": True}}
        running, moved = self.run_php([("normaliseContainerInfo", info), ("normaliseContainerInfo", classic)])
        self.assertFalse(running["release"]["available"])
        self.assertEqual(running["operation"]["state"], "running")
        self.assertTrue(moved["move"]["available"])

    def test_move_check_keeps_only_expected_fields(self):
        check = {
            "ready": True, "problems": [], "notes": ["Change the Cloudflare Tunnel route.", "", 4], "release": "2026.1124.80040",
            "target": "2026.1201.184727", "data_folder": "/mnt/nand/appdata/fluxer-data", "space_needed": 123, "space_free": 456,
            "copied_settings": ["FLUXER_EMAIL_SMTP_HOST", f"FLUXER_EMAIL_SMTP_PASSWORD={FAKE_SECRET}"], "left_out_settings": ["MY_OWN_KEY"],
            "values": {"FLUXER_EMAIL_SMTP_HOST": FAKE_SECRET},
        }
        ready, failed_exit, problems, missing, garbage = self.run_php([
            ("normaliseMoveCheck", check, 0),
            ("normaliseMoveCheck", check, 1),
            ("normaliseMoveCheck", {**check, "ready": True, "problems": ["Upgrade to 2026.1124.80040 first."]}, 0),
            ("normaliseMoveCheck", {**check, "data_folder": "/mnt/user/appdata/fluxer"}, 0),
            ("normaliseMoveCheck", "not json", 0),
        ])
        self.assertNotIn(FAKE_SECRET, json.dumps([ready, failed_exit, problems, missing, garbage]))
        self.assertEqual(ready, {
            "ready": True, "problems": [], "notes": ["Change the Cloudflare Tunnel route."], "release": "2026.1124.80040",
            "target": "2026.1201.184727", "data_folder": "/mnt/nand/appdata/fluxer-data", "space_needed": 123, "space_free": 456,
            "copied_settings": ["FLUXER_EMAIL_SMTP_HOST"], "left_out_settings": ["MY_OWN_KEY"],
        })
        unfinished = "The move check did not finish. Check /var/log/fluxer-unraid.log, then try again."
        self.assertEqual((failed_exit["ready"], failed_exit["problems"]), (False, [unfinished]))
        self.assertEqual((problems["ready"], problems["problems"]), (False, ["Upgrade to 2026.1124.80040 first."]))
        self.assertEqual((missing["ready"], missing["data_folder"]), (False, None))
        self.assertEqual((garbage["ready"], garbage["problems"], garbage["copied_settings"]), (False, [unfinished], []))

    def test_release_upgrade_needs_the_bundled_release(self):
        container = self.run_php([("normaliseContainerInfo", container_info())])[0]
        same = {**container, "release": {**container["release"], "installed": "2026.1201.184727", "available": False}}
        blocked = {**container, "release": {**container["release"], "available": False, "message": "Fluxer must run first."}}
        running = {**container, "operation": {**container["operation"], "state": "running"}}
        results = self.run_php([
            ("releaseUpgradeError", container, "2026.1201.184727"),
            ("releaseUpgradeError", container, "2026.1124.80040"),
            ("releaseUpgradeError", container, None),
            ("releaseUpgradeError", same, "2026.1201.184727"),
            ("releaseUpgradeError", blocked, "2026.1201.184727"),
            ("releaseUpgradeError", running, "2026.1201.184727"),
        ])
        changed = "The bundled release changed. Refresh the status before you try again."
        self.assertEqual(results, [
            None, changed, changed, "Fluxer already runs the bundled release.", "Fluxer must run first.",
            "Another Fluxer operation is in progress. Wait for it to finish.",
        ])

    def test_instance_url_follows_the_active_layout(self):
        container = {"domain": "new.example.com"}
        cases = [
            (("classic", "old.example.com", container), "https://old.example.com"),
            (("classic", None, container), None),
            (("container", "old.example.com", container), "https://new.example.com"),
            (("moved", None, container), "https://new.example.com"),
            (("moving", "old.example.com", container), None),
            (("none", None, container), None),
            (("container", None, {"domain": "https://bad"}), None),
        ]
        results = self.run_php([("instanceUrl", *arguments) for arguments, _ in cases])
        self.assertEqual(results, [expected for _, expected in cases])


class ControlEndpointTests(unittest.TestCase):
    """control.php ends a request outside Unraid, so these tests read its source."""

    def setUp(self):
        self.control = CONTROL.read_text()

    def test_status_reply_has_the_documented_fields(self):
        status = re.search(r"if \(\$action === 'status'\) \{(.*?)\n\}\n", self.control, re.DOTALL).group(1)
        reply = re.search(r"reply\(\[(.*?)\]\);", status, re.DOTALL).group(1)
        self.assertEqual(re.findall(r"^\s*'(\w+)' =>", reply, re.MULTILINE), [
            "ok", "layout", "configured", "prerequisites", "exit_code", "status", "pending", "action", "upgrade", "restore",
            "retention", "auto_upgrade", "container", "url",
        ])
        self.assertIn("'container' => $container,", reply)
        self.assertIn("'auto_upgrade' => $container['auto_upgrade'],", reply)
        self.assertIn("'pending' => statusPending($actionInfo, $upgrade ?? [], $restore ?? [], $container),", reply)
        self.assertIn("$upgrade = $classic ? operationInfo('upgrade') : null;", status)
        self.assertIn("$restore = $classic ? operationInfo('restore') : null;", status)

    def test_actions_come_from_the_library_and_check_the_layout(self):
        self.assertIn("if (!in_array($action, fluxerActions(), true)) {", self.control)
        self.assertIn("$refusal = layoutRefusal($action, $layout);", self.control)
        self.assertNotIn("'prepare'", self.control)
        self.assertIn("const FLUXER_CONTAINER = '/mnt/user/appdata/fluxer-container';", self.control)
        # The list lives in lib.php, so every action that control.php names has a handler here.
        for action in ACTIONS:
            with self.subTest(action=action):
                self.assertIn(f"'{action}'", self.control)

    def test_security_model_is_kept(self):
        for line in (
            "if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {",
            "if (PHP_SAPI === 'cli' || !is_file('/etc/unraid-version') || $prepend === false || !in_array($prepend, $included, true)) {",
            "if ((int) ($_SERVER['CONTENT_LENGTH'] ?? 0) > 32768) {",
            "$process = proc_open($arguments, $descriptors, $pipes, FLUXER_PLUGIN, null, ['bypass_shell' => true]);",
            "$lock = @fopen('/var/lock/fluxer-unraid.lock', 'c');",
            "if ($lock === false || !flock($lock, LOCK_EX | LOCK_NB)) {",
        ):
            with self.subTest(line=line):
                self.assertIn(line, self.control)
        self.assertNotRegex(self.control, r"\$_(?:GET|REQUEST|COOKIE)\b")
        self.assertNotRegex(self.control, r"\b(?:shell_exec|passthru|system|popen)\s*\(")
        # The only shell command starts a background action. Every argument is quoted, and the request ID comes last.
        self.assertEqual(len(re.findall(r"\bexec\(", self.control)), 1)
        self.assertIn("$background = 'nohup ' . implode(' ', array_map('escapeshellarg', [$helper, $action, ...$arguments, $requestId]))", self.control)
        self.assertIn(". ' </dev/null >>' . escapeshellarg(FLUXER_LOG) . ' 2>&1 &';", self.control)
        self.assertIn("if (in_array($action, backgroundActions(), true)) {", self.control)
        # Every field comes through field() or the fixed on/off check.
        self.assertEqual(re.findall(r"\$_POST\[([^\]]+)\]", self.control), ["$name", "'enabled'"])

    def test_move_check_waits_three_minutes_and_gates_the_move(self):
        self.assertIn("helper(['move_check', $folder], 180);", self.control)
        move = re.search(r"if \(\$action === 'move'\) \{(.*?)\n\}\n", self.control, re.DOTALL).group(1)
        self.assertIn("$check = moveCheck($folder);", move)
        self.assertIn("if (!$check['ready'] || $check['data_folder'] !== $folder) {", move)
        self.assertLess(move.index("requireIdle($container);"), move.index("moveCheck($folder)"))

    def test_container_tokens_go_to_the_container_project(self):
        self.assertIn(
            "saveTokens(FLUXER_CONTAINER, ['cloudflare-tunnel-token' => $tunnel], FLUXER_CONTAINER . '/.unraid/tunnel-token-changed');",
            self.control,
        )
        self.assertIn(
            "saveTokens(FLUXER_PROJECT, ['cloudflare-dns-token' => $dns, 'cloudflare-tunnel-token' => $tunnel], "
            "FLUXER_PROJECT . '/.cloudflare-tokens-changed');",
            self.control,
        )
        configure = re.search(r"if \(\$action === 'configure'\) \{(.*?)\n\}\n", self.control, re.DOTALL).group(1)
        self.assertIn("helper(['setup', $domain, $folder, $nas], 60);", configure)
        self.assertNotIn("email", configure)
        self.assertNotIn("dns_token", configure)
        self.assertLess(configure.index("helper(['setup'"), configure.index("saveTokens(FLUXER_CONTAINER"))

    def test_user_messages_use_no_em_dashes(self):
        for path in (CONTROL, LIB):
            with self.subTest(path=path.name):
                self.assertNotIn("—", path.read_text())


FAKE_SECRET = "fake-secret-value-4f1c9e"
LAYOUTS = ["none", "classic", "container", "moving", "moved", "move_interrupted"]
ACTIONS = [
    "configure", "save_tokens", "start", "stop", "status", "setup_token", "upgrade", "restore", "retention_set",
    "auto_upgrade_set", "release_upgrade", "backup_now", "backup_settings", "backup_restore", "move_check", "move",
    "move_finish", "move_undo",
]
CONTAINER_KEYS = ["layout", "setup", "data_folder", "domain", "release", "operation", "backups", "move", "tunnel_route", "auto_upgrade",
                  "refused"]
IDLE_OPERATION = {"operation": None, "state": "idle", "phase": None, "message": "", "request_id": None,
                  "started_at": None, "finished_at": None}


def container_info():
    """A container_info reply as the spec describes it."""
    return {
        "layout": "container",
        "setup": {"pools": ["nand", "zfs-capacity"], "suggested": "/mnt/nand/appdata/fluxer-data"},
        "data_folder": "/mnt/nand/appdata/fluxer-data",
        "domain": "chat.example.com",
        "release": {"installed": "2026.1124.80040", "bundled": "2026.1201.184727", "available": True, "message": ""},
        "operation": dict(IDLE_OPERATION),
        "backups": {"schedule": "daily", "keep": 7, "copy_folder": "", "copy_keep": 7, "list": [
            {"id": "data/fluxer-chat.example.com-20261202-030000.tar.zst", "created_at": "2026-12-02T03:00:00Z", "size": 12345,
             "made_by_plugin": False},
        ]},
        "move": {"state": "none", "available": True, "message": "", "data_folder": None, "moved_at": None, "left_out_settings": []},
        "tunnel_route": {"service": "HTTP", "url": "fluxer:8080"},
        "auto_upgrade": {"enabled": False, "last_attempt": None},
        "refused": None,
    }


if __name__ == "__main__":
    unittest.main()
