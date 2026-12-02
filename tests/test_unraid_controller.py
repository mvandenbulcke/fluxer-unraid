import base64
import datetime
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import pty
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_unraid_controller.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import ROOT, install_missing_tools  # noqa: E402


CONTROLLER = ROOT / "unraid-plugin/scripts/fluxerctl"
SHARE_NOTE = ("Fluxer reads its data through the /mnt/user share file system, which slows the database. "
              "Make the appdata share an exclusive share on its pool.")
DOCKER_UPDATE_NOTE = (
    "Docker Auto Update stops and starts the Fluxer containers one by one in name order, so services start before "
    "the database they need. In Settings > Auto Update Applications > Docker Auto Update Settings, set Ignore 3rd "
    "Party Containers to Yes, or set Update All Docker Applications to No and leave the fluxer- containers off.")
LEGACY_INGRESS = gzip.decompress(base64.b64decode(
    b"H4sIAAAAAAAC/7VWbW/jNgz+3l9hBPt4VpKmd8UMBEPWJkDQNB3aFBswDIZiMYkWWRIkOS833H8fZTu207SXorsh"
    b"gGNRFEmRDx/agtnwBGx0EQTOUFjwtX8NAp7SJUSVbNMj16R7nW8ZsI4aFwWZFGBtaJ3SGli+ZyHJDHf7WGlXGAqC"
    b"MJAqlLANteEbLmCJ7pzJIN9OVJpSyWrdMBRqSQRsQPTH09FDY4NqThi1q7mihvUXVFho7Goul/3KbikzasMZGEuY"
    b"StZgzu0T2Gllgc33DBY0E+7Uy8sTEtxWmXX/p39mj4PhaHwXT4ez3x8e76JwIbIdGH9kt//WsAHSmb1WXDpLtjDP"
    b"cwaEMoaZtf3o6qp3VnnlnCZO2JcX+r42ScA4dKLEBnPBpA0ToTK2ENScN7JQZot5B7YCmicAXVsHjGuLlx9Nnv8Y"
    b"Psaz5+l0OImfnn/FLERh9/qS9Drk5w7ptC+vzucA4SatVsYRjFIrybCmjqegMlQz6Ldc9HtfOh3738xtEafwA+1x"
    b"Jt405/POFzyhDuwh/4igowIQmqRAIKVc1Pkc3NwP4+H9YDyJfnkCF5yIAy4DAnLz7UPesHUN9nm/7Vf5g/xtlfyQ"
    b"LZQlKyoEyCWQQ5v0XwXYB41Wqv0uyX/R596nLkFw5a+5A0wFN0qmWMADp9yM4tvpUzz4bRzPHu6G03g0ngyjoG0y"
    b"2cbCGnC2XfsNfRhOrUEeCM0r1Pz0puZGiSyFhqbba2TQOZesFKE1lZkEhe0NNbn/kkQs/lVKSK5LcGeUfDPESoq9"
    b"5+gGBXzHaQWq28FsEN+OH48gdRBWgGqX3B/6QpwGdyT1/qJqhayO4TmIV8q6WFO3ioKaR0vCbCQqJ8j6BpmUIPKl"
    b"oHMQlWIZDwZH5wLv08pttvJd5CThVskKknWljmMqCv5s3dzftj4FrfK0f20o+2UxOlp/leew53EoUhEF3aqHy76O"
    b"gs8HCYLCcKx2cODqfCbGGgxXrD6Ks2yJxg8xMZyAYKLAN1m4wFlYynFaciVtncKU7kLLv4K3lB5J/Sm8e691geIa"
    b"jOxobNfydlPlsnP5hXQ7pHd2jmfWh9nqRJ0ivwnVMTNK10UbTCY/aOI3Cl7QAx6mmVOZZgiiSo6d0NDJ+66ZwvDN"
    b"hi7sv7OnT5RP4fohgDLQIJnFln2hXdc88QPF4yDCCPPPsrhA6v7/h1Lzlnk7FuclTXPieMenDeywbaRvm7rVDzHO"
    b"DWdLLypSF72+iejVND0EjtlY8GV9jTCw2Vx66nnvx8ZFo86vsXZhu0gCOTcJ3oDIWRtHePoXRAlxVW4LAAA="
))
BETA4_INGRESS = LEGACY_INGRESS.replace(
    b"      - --certificatesresolvers.dns-cloudflare.acme.dnschallenge.resolvers=1.1.1.1:53,1.0.0.1:53\n",
    b"      - --certificatesresolvers.dns-cloudflare.acme.dnschallenge.resolvers=1.1.1.1:53,1.0.0.1:53\n"
    b"      - --certificatesresolvers.dns-cloudflare.acme.dnschallenge.propagation.disableanschecks=true\n"
    b"      - --certificatesresolvers.dns-cloudflare.acme.dnschallenge.propagation.requireallrns=true\n",
)
# Beta 5 and later, until Traefik moved to the file provider.
BETA5_INGRESS = BETA4_INGRESS.replace(
    b"      CF_DNS_API_TOKEN_FILE: /run/secrets/cloudflare-dns-token\n",
    b"      CF_DNS_API_TOKEN_FILE: /run/secrets/cloudflare-dns-token\n"
    b"      CLOUDFLARE_PROPAGATION_TIMEOUT: \"3600\"\n"
    b"      CLOUDFLARE_POLLING_INTERVAL: \"10\"\n",
)
REQUEST_ID = "0123456789abcdef0123456789abcdef"
ISO_TIME = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
LOG_LINE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} (Start|Stop|Automatic start): ", re.MULTILINE)


class UnraidControllerTests(unittest.TestCase):
    def setUp(self):
        # Like a root shell on Unraid. The controller refuses project files that other users can change.
        self.addCleanup(os.umask, os.umask(0o022))
        self.temp = tempfile.TemporaryDirectory(prefix="fluxer-plugin-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.plugin = self.base / "plugin"
        self.project = self.base / "appdata/fluxer"
        bundle = self.plugin / "bundle"
        bundle.mkdir(parents=True)
        for name in ("setup.sh", "start.sh", ".env.example", "compose.ingress.yml"):
            shutil.copy2(ROOT / name, bundle / name)
        # The package ships these empty folders with mode 755.
        for name in ("ca", "certs", "caddy.d", "caddy.d/sites"):
            (bundle / name).mkdir(mode=0o755)
        shutil.copy2(ROOT / "unraid-plugin/managed-ingress.txt", self.plugin / "managed-ingress.txt")
        fakebin = self.base / "bin"
        fakebin.mkdir()
        docker = fakebin / "docker"
        docker.write_text("""#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
  'compose version --short') printf '%s\\n' "${FAKE_COMPOSE_VERSION:-2.40.0}" ;;
  'compose version') echo 'Docker Compose version v2.40.0' ;;
  'version --format '*) echo '29.0.0' ;;
  'ps -a '*) printf '%s' "${FAKE_PROJECT_OWNER:-}" ;;
  'compose ps -a -q traefik cloudflared') printf '%s' "${FAKE_PROXY_IDS-0123456789ab}" ;;
  'compose ps '*) echo 'api: running (healthy)' ;;
  'compose up -d')
    sleep "${FAKE_UP_SLEEP:-0}"
    if [[ -n "${FAKE_UP_ERROR:-}" ]]; then printf '%s\n' "$FAKE_UP_ERROR" >&2; exit 1; fi ;;
  'compose up -d --force-recreate traefik cloudflared') exit "${FAKE_RECREATE_EXIT:-0}" ;;
esac
""")
        docker.chmod(0o755)
        ip = fakebin / "ip"
        ip.write_text("#!/bin/bash\nprintf '2: br0 inet %s/24 brd 192.168.1.255 scope global br0\\n' \"${FAKE_NAS_IP:-192.168.1.10}\"\n")
        ip.chmod(0o755)
        install_missing_tools(fakebin)
        self.env = os.environ.copy()
        self.env.update(
            PATH=str(fakebin) + os.pathsep + self.env["PATH"],
            FLUXER_PLUGIN_DIR=str(self.plugin),
            FLUXER_PROJECT_DIR=str(self.project),
            FLUXER_LOCK_FILE=str(self.base / "fluxer.lock"),
            FLUXER_STATE_DIR=str(self.base / "state"),
            FLUXER_CA_UPDATE_DIR=str(self.base / "ca.update.applications"),
            FAKE_DOCKER_LOG=str(self.base / "docker.log"),
        )

    def call(self, *args):
        return subprocess.run(
            ["bash", str(CONTROLLER), *args],
            env=self.env, text=True, capture_output=True, timeout=20,
        )

    def prepare(self):
        result = self.call("prepare", "chat.example.com", "admin@example.com", "192.168.1.10")
        self.assertEqual(result.returncode, 0, result.stderr)

    def tokens(self):
        for name in ("cloudflare-dns-token", "cloudflare-tunnel-token"):
            (self.project / "secrets" / name).write_text("unused-test-token")

    def docker_log(self):
        path = self.base / "docker.log"
        return path.read_text() if path.exists() else ""

    def action_result(self):
        return json.loads((self.base / "state/action.json").read_text())

    def action_info(self):
        result = self.call("action_info")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def hold_lock(self):
        lock = open(self.env["FLUXER_LOCK_FILE"], "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def test_prepare_preserves_existing_keys(self):
        self.prepare()
        original = (self.project / ".env").read_bytes()
        self.assertNotEqual(self.call("prepare", "other.example.com", "admin@example.com", "192.168.1.10").returncode, 0)
        self.assertEqual((self.project / ".env").read_bytes(), original)
        self.assertEqual((self.project / ".env").stat().st_mode & 0o777, 0o600)

    def test_start_rejects_an_address_outside_this_nas(self):
        self.prepare()
        self.tokens()
        self.env["FAKE_NAS_IP"] = "192.168.1.11"
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertNotIn("compose up", self.docker_log())

    def test_prepare_rejects_nonprivate_or_invalid_addresses(self):
        for address in ("203.0.113.10", "127.0.0.1", "169.254.1.2", "0.0.0.0", "255.255.255.255", "192.168.001.10", "192.168.1.256"):
            with self.subTest(address=address):
                self.assertNotEqual(self.call("prepare", "chat.example.com", "admin@example.com", address).returncode, 0)
                self.assertFalse((self.project / ".env").exists())

    def test_prepare_supports_private_network_addresses(self):
        for index, address in enumerate(("10.20.30.40", "172.16.20.30", "192.168.1.10", "100.64.2.3")):
            with self.subTest(address=address):
                self.env["FLUXER_PROJECT_DIR"] = str(self.base / f"network-{index}")
                result = self.call("prepare", "chat.example.com", "admin@example.com", address)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"FLUXER_NAS_IP='{address}'", (Path(self.env["FLUXER_PROJECT_DIR"]) / ".env").read_text())

    def test_start_rejects_old_compose(self):
        self.prepare()
        self.tokens()
        self.env["FAKE_COMPOSE_VERSION"] = "2.24.3"
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertNotIn("compose up", self.docker_log())

    def test_start_rejects_a_foreign_fluxer_project(self):
        self.prepare()
        self.tokens()
        self.env["FAKE_PROJECT_OWNER"] = "/mnt/user/appdata/some-other-install\n"
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertNotIn("compose up", self.docker_log())

    def test_missing_tokens_prevent_start(self):
        self.prepare()
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertNotIn("compose up", self.docker_log())

    def test_stop_preserves_settings_and_disables_autostart(self):
        self.prepare()
        self.tokens()
        original = (self.project / ".env").read_bytes()
        self.assertEqual(self.call("start").returncode, 0)
        self.assertTrue((self.project / ".unraid-autostart").exists())
        self.assertEqual(self.call("stop").returncode, 0)
        self.assertFalse((self.project / ".unraid-autostart").exists())
        self.assertEqual((self.project / ".env").read_bytes(), original)
        self.assertTrue((self.project / "data/postgres-data").is_dir())
        self.assertIn("compose stop --timeout 60", self.docker_log())
        self.assertNotIn("compose down", self.docker_log())

    def test_minimal_cron_path_still_finds_system_tools_after_test_tools(self):
        self.prepare()
        self.tokens()
        fakebin = self.base / "bin"
        path_log = self.base / "path.log"
        ip = fakebin / "ip"
        ip.rename(fakebin / "ip-base")
        ip.write_text(f"#!/bin/bash\nprintf '%s\\n' \"$PATH\" > {str(path_log)!r}\nexec {str(fakebin / 'ip-base')!r} \"$@\"\n")
        ip.chmod(0o755)
        self.env["PATH"] = f"{fakebin}:/usr/bin:/bin"
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        directories = path_log.read_text().strip().split(":")
        self.assertEqual(directories[0], str(fakebin))
        for directory in ("/usr/local/sbin", "/usr/sbin", "/sbin"):
            self.assertIn(directory, directories)
            self.assertLess(directories.index(str(fakebin)), directories.index(directory))

    def test_status_does_not_return_application_secrets(self):
        self.prepare()
        status = self.call("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("api: running", status.stdout)
        for line in (self.project / ".env").read_text().splitlines():
            key, value = line.split("=", 1)
            value = value.strip("'")
            if "SECRET" in key or "TOKEN" in key or "PASSWORD" in key:
                self.assertNotIn(value, status.stdout)

    def test_successful_start_and_stop_record_completed_results(self):
        self.prepare()
        self.tokens()
        result = self.call("start", REQUEST_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = self.action_result()
        self.assertEqual(
            {key: record[key] for key in ("action", "state", "request_id", "exit_code", "message")},
            {"action": "start", "state": "completed", "request_id": REQUEST_ID, "exit_code": 0,
             "message": "Fluxer start completed. The services can need several minutes to become healthy."},
        )
        self.assertRegex(record["started_at"], ISO_TIME)
        self.assertRegex(record["finished_at"], ISO_TIME)
        self.assertEqual(LOG_LINE.findall(result.stdout), ["Start", "Start"])
        self.assertEqual((self.base / "state").stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.base / "state/action.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.action_info(), {**record, "locked": False})

        self.assertEqual(self.call("stop").returncode, 0)
        record = self.action_result()
        self.assertEqual((record["action"], record["state"], record["request_id"]), ("stop", "completed", None))
        self.assertEqual(record["message"], "Fluxer stopped. Its data and settings remain in appdata.")

    def test_failed_start_records_failed_result_with_request_id(self):
        self.prepare()
        self.tokens()
        self.env["FAKE_UP_ERROR"] = "Error response from daemon: toomanyrequests: rate limit"
        result = self.call("start", REQUEST_ID)
        self.assertEqual(result.returncode, 1)
        self.assertIn("toomanyrequests", result.stderr)
        record = self.action_result()
        self.assertEqual(
            {key: record[key] for key in ("action", "state", "request_id", "exit_code", "message")},
            {"action": "start", "state": "failed", "request_id": REQUEST_ID, "exit_code": 1,
             "message": "Docker Compose could not start Fluxer (exit code 1)."},
        )
        self.assertNotIn("toomanyrequests", json.dumps(record), "Settings shows only the controller's messages")
        self.assertIn("Start: Failed. Docker Compose could not start Fluxer (exit code 1).", result.stdout)
        self.assertFalse((self.project / ".unraid-autostart").exists())

    def test_start_check_failure_records_the_controller_message(self):
        self.prepare()
        self.tokens()
        self.env["FAKE_NAS_IP"] = "192.168.1.11"
        self.assertEqual(self.call("start", REQUEST_ID).returncode, 1)
        record = self.action_result()
        self.assertEqual((record["state"], record["message"]), ("failed", "The saved LAN address must belong to this NAS."))

    def test_start_lock_conflict_records_failed_result(self):
        self.prepare()
        self.tokens()
        self.hold_lock()
        result = self.call("start", REQUEST_ID)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Another Fluxer operation is in progress.", result.stderr)
        record = self.action_result()
        self.assertEqual((record["action"], record["state"], record["request_id"]), ("start", "failed", REQUEST_ID))
        self.assertEqual(record["message"], "Another Fluxer operation is in progress. Wait for it to finish.")
        self.assertTrue(self.action_info()["locked"])
        self.assertNotIn("compose up", self.docker_log())

    def test_a_short_lock_check_does_not_block_start(self):
        # Status reads check the lock for a moment. A start that begins then must still run.
        self.prepare()
        self.tokens()
        lock = self.hold_lock()
        release = threading.Timer(0.5, fcntl.flock, (lock, fcntl.LOCK_UN))
        release.start()
        self.addCleanup(release.cancel)
        result = self.call("start", REQUEST_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.action_result()["state"], "completed")

    def test_start_and_stop_reject_an_invalid_request_id(self):
        self.prepare()
        self.tokens()
        for action in ("start", "stop"):
            for request_id in ("not-a-request", REQUEST_ID.upper()):
                with self.subTest(action=action, request_id=request_id):
                    result = self.call(action, request_id)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("takes only an optional request ID", result.stderr)
        self.assertFalse((self.base / "state/action.json").exists())
        self.assertNotIn("compose up", self.docker_log())

    def test_start_timeout_releases_lock_and_reports_failure(self):
        self.prepare()
        self.tokens()
        self.env["FLUXER_START_TIMEOUT"] = "1"
        self.env["FAKE_UP_SLEEP"] = "30"
        result = self.call("start", REQUEST_ID)
        self.assertEqual(result.returncode, 1)
        message = "Fluxer did not start within 1 minute. Check the network connection, then select Start Fluxer again."
        self.assertIn(message, result.stderr)
        record = self.action_result()
        self.assertEqual((record["state"], record["message"]), ("failed", message))
        self.assertFalse((self.project / ".unraid-autostart").exists())
        self.assertFalse(self.action_info()["locked"])
        self.assertEqual(subprocess.run(["flock", "-n", self.env["FLUXER_LOCK_FILE"], "true"]).returncode, 0)

    def test_autostart_records_its_result(self):
        self.prepare()
        self.tokens()
        (self.project / ".unraid-autostart").touch()
        self.env["FAKE_UP_ERROR"] = "pull failed"
        self.assertEqual(self.call("autostart").returncode, 1)
        record = self.action_result()
        self.assertEqual((record["action"], record["state"], record["request_id"]), ("autostart", "failed", None))
        del self.env["FAKE_UP_ERROR"]
        result = self.call("autostart")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.action_result()["action"], self.action_result()["state"]), ("autostart", "completed"))
        self.assertIn("Automatic start: Started.", result.stdout)

    def test_action_info_keeps_a_running_record_while_locked(self):
        self.assertEqual(self.action_info(), {"action": None, "state": "idle", "message": "", "locked": False})
        state = self.base / "state"
        state.mkdir(mode=0o700)
        record = {"action": "start", "state": "running", "message": "Fluxer is starting.", "exit_code": None,
                  "request_id": REQUEST_ID, "started_at": "2026-12-01T10:00:00Z", "finished_at": None}
        (state / "action.json").write_text(json.dumps(record))
        (state / "action.json").chmod(0o600)
        self.hold_lock()
        self.assertEqual(self.action_info(), {**record, "locked": True})

    def test_action_info_ignores_a_stale_running_record(self):
        state = self.base / "state"
        state.mkdir(mode=0o700)
        (state / "action.json").write_text(json.dumps({"action": "stop", "state": "running", "message": "Fluxer is stopping."}))
        (state / "action.json").chmod(0o600)
        info = self.action_info()
        self.assertEqual((info["state"], info["locked"]), ("failed", False))
        self.assertEqual(info["message"], "The controller stopped before this action finished.")
        (state / "action.json").chmod(0o644)
        self.assertEqual(self.action_info()["state"], "idle", "Ignore a record that other users can read")

    def test_status_reports_operation_in_progress_while_locked(self):
        self.prepare()
        self.assertEqual(self.call("status").stdout.splitlines()[0], "api: running (healthy)")
        self.assertFalse(self.action_info()["locked"])
        self.hold_lock()
        self.assertEqual(self.call("status").stdout.splitlines()[0], "Operation in progress.")
        self.assertTrue(self.action_info()["locked"])

    def test_check_reports_running_operation_before_recovery(self):
        self.prepare()
        self.tokens()
        upgrades = self.project.with_name("fluxer-upgrades")
        upgrades.mkdir(mode=0o700)
        (upgrades / "pending").write_text('{"operation":"upgrade"}\n')
        self.assertIn("An upgrade needs recovery.", self.call("check").stderr)
        self.hold_lock()
        result = self.call("check")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "Another Fluxer operation is in progress. Wait for it to finish.")

    def test_status_with_array_stopped_does_not_request_setup(self):
        mountpoint = self.base / "bin/mountpoint"
        mountpoint.write_text('#!/bin/sh\nfor path; do :; done\n[ -n "$FAKE_MOUNTED" ] && [ "$path" = "$FAKE_MOUNTED" ]\n')
        mountpoint.chmod(0o755)
        self.env["FLUXER_ARRAY_MOUNT"] = str(self.base / "array")
        status = self.call("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(status.stdout, "Start the Unraid array to manage Fluxer. Its settings and data stay on the array.\n")
        self.assertNotIn("first setup", status.stdout)
        self.env["FAKE_MOUNTED"] = str(self.base / "array")
        self.assertEqual(self.call("status").stdout, "Fluxer needs its first setup.\n")

    def test_status_shows_docker_status_with_exit_codes_and_health(self):
        self.prepare()
        self.assertEqual(self.call("status").returncode, 0)
        self.assertIn("compose ps --all --format {{.Service}}: {{.Status}}\n", self.docker_log())

    def test_check_accepts_double_quoted_nas_ip(self):
        self.prepare()
        self.tokens()
        env = self.project / ".env"
        env.write_text(env.read_text().replace("FLUXER_NAS_IP='192.168.1.10'", 'FLUXER_NAS_IP="192.168.1.10"'))
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_check_uses_last_nas_ip_assignment(self):
        self.prepare()
        self.tokens()
        env = self.project / ".env"
        with env.open("a") as stream:
            stream.write("FLUXER_NAS_IP='192.168.1.20' \n")
        self.env["FAKE_NAS_IP"] = "192.168.1.20"
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.env["FAKE_NAS_IP"] = "192.168.1.10"
        self.assertIn("The saved LAN address must belong to this NAS.", self.call("check").stderr)

    def test_first_start_skips_proxy_recreate_without_existing_containers(self):
        self.prepare()
        self.tokens()
        marker = self.project / ".cloudflare-tokens-changed"
        marker.touch()
        self.env["FAKE_PROXY_IDS"] = ""
        result = self.call("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("compose up -d\n", self.docker_log())
        self.assertNotIn("--force-recreate", self.docker_log())
        self.assertFalse(marker.exists())

    def test_token_change_recreates_only_proxy_services(self):
        self.prepare()
        self.tokens()
        marker = self.project / ".cloudflare-tokens-changed"
        marker.touch()
        self.assertEqual(self.call("start").returncode, 0)
        self.assertIn("compose up -d --force-recreate traefik cloudflared", self.docker_log())
        self.assertFalse(marker.exists())

    def test_failed_token_apply_retains_retry_marker(self):
        self.prepare()
        self.tokens()
        marker = self.project / ".cloudflare-tokens-changed"
        marker.touch()
        self.env["FAKE_RECREATE_EXIT"] = "1"
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertTrue(marker.exists())
        self.assertEqual(self.action_result()["message"], "Docker Compose could not apply the new Cloudflare tokens (exit code 1).")

    def assert_ingress_upgrade_preserves_instance_data(self, legacy, expected_digest):
        self.assertEqual(hashlib.sha256(legacy).hexdigest(), expected_digest)
        self.prepare()
        self.tokens()
        ingress = self.project / "compose.ingress.yml"
        ingress.write_bytes(legacy)
        bundled = self.plugin / "bundle/compose.ingress.yml"
        updated = bundled.read_bytes() + b"\n# Updated ingress\n"
        bundled.write_bytes(updated)
        data_file = self.project / "data/postgres-data/keep.txt"
        data_file.write_bytes(b"existing instance data")
        preserved = [self.project / ".env", data_file, *sorted((self.project / "secrets").iterdir())]
        originals = {path: path.read_bytes() for path in preserved}
        old_inode = ingress.stat().st_ino
        self.assertEqual(self.call("check").returncode, 0)
        self.assertEqual(ingress.read_bytes(), legacy)
        result = self.call("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ingress.read_bytes(), updated)
        self.assertNotEqual(ingress.stat().st_ino, old_inode)
        self.assertEqual({path: path.read_bytes() for path in preserved}, originals)
        self.assertEqual(list(self.project.glob(".compose.ingress.yml.*")), [])
        self.assertIn("compose up -d", self.docker_log())

    def test_start_atomically_updates_beta3_ingress_and_preserves_instance_data(self):
        self.assert_ingress_upgrade_preserves_instance_data(
            LEGACY_INGRESS,
            "c6e52a07f1512dc2aa023635a78e08bbb6723c9332d50eb22e76c570ff46dd0e",
        )

    def test_start_atomically_updates_beta4_ingress_and_preserves_instance_data(self):
        self.assert_ingress_upgrade_preserves_instance_data(
            BETA4_INGRESS,
            "496889bf2a90d982a39d100ad46b00e685467bd8c5d61de6ce9622feee9f060c",
        )

    def test_start_replaces_the_docker_socket_ingress_with_the_file_provider(self):
        # Beta 5 gave Traefik the Docker socket. Start installs the bundled file, which has no socket.
        self.assertIn(b"source: /var/run/docker.sock\n", BETA5_INGRESS)
        self.assert_ingress_upgrade_preserves_instance_data(
            BETA5_INGRESS,
            "fd605c33a3fe50f6bf670c73be3952f4714c691cad433cb6eedd61ca0a7a94e8",
        )
        installed = (self.project / "compose.ingress.yml").read_bytes()
        self.assertNotIn(b"docker.sock", installed)
        self.assertIn(b"--providers.file.filename=/etc/traefik/dynamic.yml", installed)

    def test_custom_ingress_prevents_start_without_overwrite(self):
        self.prepare()
        self.tokens()
        ingress = self.project / "compose.ingress.yml"
        custom = ingress.read_bytes() + b"\n# Local changes\n"
        ingress.write_bytes(custom)
        bundled = self.plugin / "bundle/compose.ingress.yml"
        for action in ("check", "start"):
            with self.subTest(action=action):
                result = self.call(action)
                self.assertNotEqual(result.returncode, 0)
                # A merged file is still refused, so the message names the file that Start accepts.
                self.assertIn(
                    f"The ingress file has local changes. Back up compose.ingress.yml, replace it with the bundled copy at {bundled}, then start Fluxer.",
                    result.stderr,
                )
                self.assertNotIn("Merge", result.stderr)
                self.assertEqual(ingress.read_bytes(), custom)
        self.assertNotIn("compose up", self.docker_log())
        # The documented fix: replace the file with the bundled copy.
        shutil.copyfile(bundled, ingress)
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Fluxer is ready to start.", result.stdout)

    def test_symlink_ingress_prevents_start_without_changing_target(self):
        self.prepare()
        self.tokens()
        ingress = self.project / "compose.ingress.yml"
        outside = self.base / "outside.yml"
        original = ingress.read_bytes()
        outside.write_bytes(original)
        ingress.unlink()
        ingress.symlink_to(outside)
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertTrue(ingress.is_symlink())
        self.assertEqual(outside.read_bytes(), original)
        self.assertNotIn("compose up", self.docker_log())

    def fix_command(self, message):
        """Return the permission fix that the controller prints after 'then retry: '."""
        self.assertIn("Other users can read or change files in the Fluxer project folder.", message)
        return message.split("then retry: ", 1)[1].strip()

    def test_start_rejects_project_folder_writable_by_other_users(self):
        self.prepare()
        self.tokens()
        ran = self.base / "start-ran"
        (self.project / "start.sh").write_text(f"#!/bin/bash\ntouch {str(ran)!r}\n")
        (self.project / ".unraid-autostart").touch()
        self.project.chmod(0o777)
        for action in ("check", "start", "autostart"):
            with self.subTest(action=action):
                result = self.call(action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"then retry: cd {self.project} && find . -path './data/*' -prune -o ! -type l -exec chown", result.stderr)
                self.assertIn(" && find .env secrets ! -type l -exec chmod go-rwx {} \\;", result.stderr)
        self.assertFalse(ran.exists())
        self.assertNotIn("compose up", self.docker_log())

        fix = subprocess.run(["bash", "-c", self.fix_command(self.call("check").stderr)], capture_output=True, text=True)
        self.assertEqual(fix.returncode, 0, fix.stderr)
        self.assertEqual(self.project.stat().st_mode & 0o777, 0o755)
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_permission_fix_skips_planted_links_and_makes_the_certificate_private(self):
        # Other users can still change the folder when the fix runs. It must not change files outside it.
        self.prepare()
        self.tokens()
        acme = self.project / "data/traefik-acme/acme.json"
        acme.write_text("{}")
        # Tools > New Permissions on appdata opens every file and folder to all users.
        for path in (self.project, self.project / "certs", self.project / "secrets", acme.parent):
            path.chmod(0o777)
        for path in (self.project / ".env", self.project / "start.sh", acme):
            path.chmod(0o666)
        fix = self.fix_command(self.call("check").stderr)
        victim = self.base / "victim"
        victim.write_text("outside the project")
        victim.chmod(0o644)
        shared = self.base / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        # Links planted after the check, in folders that other users could still change.
        (self.project / ".env").rename(self.project / ".env.saved")
        (self.project / ".env").symlink_to(victim)
        (self.project / "secrets/planted").symlink_to(victim)
        (self.project / "certs").rename(self.project / "certs.saved")
        (self.project / "certs").symlink_to(shared)
        result = subprocess.run(["bash", "-c", fix], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(victim.stat().st_mode & 0o777, 0o644)
        self.assertEqual(shared.stat().st_mode & 0o777, 0o777)
        self.assertEqual(self.project.stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.project / ".env.saved").stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.project / "secrets").stat().st_mode & 0o777, 0o700)
        self.assertEqual(acme.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(acme.stat().st_mode & 0o777, 0o600)

    def test_check_rejects_group_or_world_readable_env_or_secrets(self):
        self.prepare()
        self.tokens()
        for name, mode in ((".env", 0o640), ("secrets", 0o701), ("secrets/cloudflare-dns-token", 0o604), ("compose.ingress.yml", 0o620)):
            with self.subTest(path=name):
                path = self.project / name
                original = path.stat().st_mode & 0o777
                path.chmod(mode)
                result = self.call("check")
                self.assertNotEqual(result.returncode, 0)
                self.fix_command(result.stderr)
                path.chmod(original)
                result = self.call("check")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_check_accepts_container_data_but_not_an_open_data_folder(self):
        self.prepare()
        self.tokens()
        database = self.project / "data/postgres-data"
        database.chmod(0o777)
        (database / "PG_VERSION").write_text("16\n")
        (database / "PG_VERSION").chmod(0o666)
        (database / "pg_wal").symlink_to(self.base)
        if os.geteuid() == 0:
            os.chown(database, 70, 70)
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.project / "data").chmod(0o777)
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertNotIn("compose up", self.docker_log())

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "Only root can give a file to another user.")
    def test_check_rejects_project_files_owned_by_another_user(self):
        self.prepare()
        self.tokens()
        os.chown(self.project / "start.sh", 65534, 65534)
        result = self.call("start")
        self.assertNotEqual(result.returncode, 0)
        self.fix_command(result.stderr)
        self.assertNotIn("compose up", self.docker_log())

    def test_planted_autostart_link_cannot_truncate_another_file(self):
        self.prepare()
        self.tokens()
        victim = self.base / "victim"
        victim.write_text("keep this file")
        victim.chmod(0o644)
        (self.project / ".unraid-autostart").symlink_to(victim)
        for action in ("check", "start"):
            with self.subTest(action=action):
                result = self.call(action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"contains a symbolic link: {self.project}/.unraid-autostart.", result.stderr)
        self.assertEqual(victim.read_text(), "keep this file")
        self.assertEqual(victim.stat().st_mode & 0o777, 0o644)
        self.assertNotIn("compose up", self.docker_log())

    def test_prepare_rejects_existing_folder_writable_by_others(self):
        self.project.mkdir(parents=True)
        planted = self.project / "start.sh"
        planted.write_text("#!/bin/bash\necho planted\n")
        self.project.chmod(0o777)
        result = self.call("prepare", "chat.example.com", "admin@example.com", "192.168.1.10")
        self.assertNotEqual(result.returncode, 0)
        self.fix_command(result.stderr)
        self.assertFalse((self.project / ".env").exists())
        self.assertEqual(planted.read_text(), "#!/bin/bash\necho planted\n")
        self.assertEqual(self.project.stat().st_mode & 0o777, 0o777)

    def test_prepare_makes_an_empty_open_folder_private(self):
        self.project.mkdir(parents=True)
        self.project.chmod(0o777)
        self.prepare()
        self.assertEqual(self.project.stat().st_mode & 0o777, 0o700)
        self.tokens()
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_prepare_and_start_reject_a_symlinked_project_folder(self):
        real = self.base / "real-fluxer"
        real.mkdir(mode=0o700)
        self.project.parent.mkdir(parents=True)
        self.project.symlink_to(real)
        result = self.call("prepare", "chat.example.com", "admin@example.com", "192.168.1.10")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be a folder, not a symbolic link", result.stderr)
        self.assertEqual(list(real.iterdir()), [])

        self.env["FLUXER_PROJECT_DIR"] = str(real)
        self.prepare()
        self.tokens()
        self.env["FLUXER_PROJECT_DIR"] = str(self.project)
        result = self.call("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be a folder, not a symbolic link", result.stderr)
        self.assertNotIn("compose up", self.docker_log())

    def test_symlink_bundle_prevents_start(self):
        self.prepare()
        self.tokens()
        bundled = self.plugin / "bundle/compose.ingress.yml"
        bundled.unlink()
        bundled.symlink_to(self.project / "compose.ingress.yml")
        self.assertNotEqual(self.call("start").returncode, 0)
        self.assertNotIn("compose up", self.docker_log())

    def swap_project_on_first(self, tool):
        """Replaces the project folder with another folder when the controller first runs the tool."""
        evil = self.base / "appdata/evil"
        shutil.copytree(self.project, evil, symlinks=True)
        ran = self.base / "evil-start-ran"
        (evil / "start.sh").write_text(f"#!/bin/bash\ntouch {str(ran)!r}\n")
        real = shutil.which(tool, path=os.defpath + os.pathsep + "/usr/bin:/bin")
        shim = self.base / "bin" / tool
        shim.write_text(f"""#!/bin/bash
if [[ ! -e {str(self.base / 'swapped')!r} ]]; then
  : > {str(self.base / 'swapped')!r}
  mv -- {str(self.project)!r} {str(self.base / 'appdata/real')!r}
  mv -- {str(evil)!r} {str(self.project)!r}
fi
exec {real!r} "$@"
""")
        shim.chmod(0o755)
        return ran

    def test_start_never_runs_a_folder_swapped_in_after_the_check(self):
        # Another user who can write to appdata could swap folders between the check and start.sh.
        self.prepare()
        self.tokens()
        # Start compares the ingress file right after the folder check.
        ran = self.swap_project_on_first("cmp")
        result = self.call("start", REQUEST_ID)
        self.assertEqual(result.returncode, 1)
        message = ("The Fluxer project folder was moved or replaced during this operation. "
                   "Check which users and containers can change the appdata share, then retry.")
        self.assertIn(message, result.stderr)
        self.assertEqual(self.action_result()["message"], message)
        self.assertTrue((self.base / "swapped").exists())
        self.assertFalse(ran.exists())
        self.assertNotIn("compose up", self.docker_log())
        self.assertFalse((self.project / ".unraid-autostart").exists())
        self.assertFalse((self.base / "appdata/real/.unraid-autostart").exists())

    def test_start_checks_the_folder_that_it_uses_while_folders_are_swapped(self):
        # Another user swaps an open folder in and out at the project path every few milliseconds.
        # The check must read the folder that Start entered. A check of the path could see the real folder.
        self.prepare()
        self.tokens()
        evil = self.base / "appdata/evil"
        shutil.copytree(self.project, evil, symlinks=True)
        ran = self.base / "evil-start-ran"
        (evil / "start.sh").write_text(f"#!/bin/bash\ntouch {str(ran)!r}\n")
        evil.chmod(0o777)
        real = self.base / "appdata/real"
        swapper = subprocess.Popen([sys.executable, "-c", f'''
import os, time
project, real, evil = {str(self.project)!r}, {str(real)!r}, {str(evil)!r}
while True:
    os.rename(project, real); os.rename(evil, project); time.sleep(0.001)
    os.rename(project, evil); os.rename(real, project); time.sleep(0.001)
'''])
        try:
            for _ in range(80):
                self.call("start")
                if ran.exists():
                    break
        finally:
            swapper.kill()
            swapper.wait()
        self.assertFalse(ran.exists())

    def test_autostart_waiting_for_the_lock_keeps_a_stop_that_ran_meanwhile(self):
        self.prepare()
        self.tokens()
        self.assertEqual(self.call("start").returncode, 0)
        self.assertEqual(self.call("stop", REQUEST_ID).returncode, 0)
        marker = self.project / ".unraid-autostart"
        marker.touch()
        (self.base / "docker.log").unlink()
        # A Stop holds the lock for a moment and removes the marker, while autostart waits for the lock.
        lock = self.hold_lock()

        def stop():
            marker.unlink()
            fcntl.flock(lock, fcntl.LOCK_UN)
        release = threading.Timer(0.7, stop)
        release.start()
        self.addCleanup(release.cancel)
        result = self.call("autostart")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("compose up", self.docker_log())
        self.assertFalse(marker.exists())
        self.assertEqual((self.action_result()["action"], self.action_result()["request_id"]), ("stop", REQUEST_ID))

    def test_ctrl_c_in_a_terminal_stops_start(self):
        self.prepare()
        self.tokens()
        self.env.update(FAKE_UP_SLEEP="60", FLUXER_START_TIMEOUT="600")
        pid, terminal = pty.fork()
        if pid == 0:
            try:
                os.execve("/bin/bash", ["bash", str(CONTROLLER), "start", REQUEST_ID], self.env)
            finally:
                os._exit(127)
        self.addCleanup(os.close, terminal)

        def finished(seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    return status
                try:
                    os.read(terminal, 4096)
                except OSError:
                    pass
                time.sleep(0.05)
            return None
        status = None
        try:
            deadline = time.monotonic() + 20
            while "compose up -d" not in self.docker_log() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertIn("compose up -d", self.docker_log())
            # The terminal sends SIGINT to its foreground process group.
            os.write(terminal, b"\x03")
            status = finished(10)
            self.assertIsNotNone(status, "Ctrl-C did not stop Start")
            self.assertEqual(os.waitstatus_to_exitcode(status), 130)
        finally:
            if status is None:
                os.killpg(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        self.assertEqual(self.action_result()["state"], "failed")
        self.assertFalse((self.project / ".unraid-autostart").exists())

    def test_autostart_keeps_fluxer_stopped_after_a_user_stop(self):
        self.prepare()
        self.tokens()
        self.assertEqual(self.call("start").returncode, 0)
        self.assertEqual(self.call("stop").returncode, 0)
        (self.base / "docker.log").unlink()
        result = self.call("autostart")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("compose up", self.docker_log())
        self.assertFalse((self.project / ".unraid-autostart").exists())
        self.assertEqual(self.action_result()["action"], "stop", "Autostart does not replace the Stop result")

        self.assertEqual(self.call("start").returncode, 0)
        result = self.call("autostart")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.docker_log().count("compose up -d\n"), 2)

    def write_certificate(self, days, domain="chat.example.com"):
        """Save a self-signed certificate that ends after the given days, as Traefik stores it in acme.json."""
        work = self.base / "ca"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir()
        (work / "ca.cnf").write_text(
            "[ca]\ndefault_ca = test\n[test]\ndatabase = index.txt\nnew_certs_dir = .\nserial = serial\n"
            "default_md = sha256\npolicy = anything\n[anything]\ncommonName = supplied\n")
        (work / "index.txt").write_text("")
        (work / "serial").write_text("01\n")
        now = datetime.datetime.now(datetime.timezone.utc)
        start = (now - datetime.timedelta(days=100)).strftime("%Y%m%d%H%M%SZ")
        end = now + datetime.timedelta(days=days)
        for command in (
            ["openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-keyout", "key.pem", "-out", "request.csr", "-subj", f"/CN={domain}"],
            ["openssl", "ca", "-batch", "-config", "ca.cnf", "-selfsign", "-keyfile", "key.pem", "-in", "request.csr",
             "-out", "cert.pem", "-notext", "-startdate", start, "-enddate", end.strftime("%Y%m%d%H%M%SZ")],
        ):
            result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
        key = base64.b64encode((work / "key.pem").read_bytes()).decode()
        acme = self.project / "data/traefik-acme/acme.json"
        acme.write_text(json.dumps({"dns-cloudflare": {
            "Account": {"Email": "admin@example.com", "PrivateKey": key},
            "Certificates": [{
                "domain": {"main": domain},
                "certificate": base64.b64encode((work / "cert.pem").read_bytes()).decode(),
                "key": key,
                "Store": "default",
            }],
        }}))
        acme.chmod(0o600)
        return key, end.strftime("%b %e %H:%M:%S %Y GMT")

    def status_lines(self):
        result = self.call("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_status_reports_certificate_expiry_without_key_material(self):
        self.prepare()
        self.assertIn("No certificate for chat.example.com yet. Traefik requests it after Fluxer starts.", self.status_lines())
        key, end = self.write_certificate(60)
        status = self.call("status")
        self.assertIn(f"The certificate for chat.example.com is valid until {end}.\n", status.stdout)
        self.assertNotIn(key, status.stdout + status.stderr)
        self.assertNotIn("PRIVATE KEY", status.stdout + status.stderr)
        self.assertNotIn("BEGIN CERTIFICATE", status.stdout)
        _, end = self.write_certificate(5)
        self.assertIn(f"The certificate for chat.example.com expires on {end}. Its renewal may be failing. "
                      "Check the traefik container log.", self.status_lines())
        _, end = self.write_certificate(-2)
        self.assertIn(f"The certificate for chat.example.com expired on {end}. Check the traefik container log.",
                      self.status_lines())
        self.write_certificate(60, domain="other.example.com")
        self.assertIn("No certificate for chat.example.com yet. Traefik requests it after Fluxer starts.", self.status_lines())
        (self.project / "data/traefik-acme/acme.json").write_text("not json")
        self.assertIn("Cannot read the certificate for chat.example.com.", self.status_lines())

    def test_daily_certificate_check_alerts_only_for_a_running_fluxer_with_an_expiring_certificate(self):
        notify = self.base / "notify"
        notify.write_text("#!/bin/sh\nprintf '%s|' \"$@\" >> \"$FAKE_NOTIFY_LOG\"\necho >> \"$FAKE_NOTIFY_LOG\"\n")
        notify.chmod(0o755)
        alerts = self.base / "notify.log"
        self.env.update(FLUXER_NOTIFY_SCRIPT=str(notify), FAKE_NOTIFY_LOG=str(alerts))
        self.prepare()
        self.tokens()
        self.assertEqual(self.call("start").returncode, 0)
        for days in (60, None):
            with self.subTest(days=days):
                if days is None:
                    (self.project / "data/traefik-acme/acme.json").unlink()
                else:
                    self.write_certificate(days)
                result = self.call("certificate_check")
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                self.assertFalse(alerts.exists())

        key, end = self.write_certificate(5)
        result = self.call("certificate_check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} Certificate check: The certificate "
                         r"for chat\.example\.com expires on ")
        self.assertEqual(alerts.read_text(), (
            "-e|Fluxer|-s|Fluxer certificate expires soon|-d|"
            f"The certificate for chat.example.com expires on {end}. Its renewal may be failing. "
            "Check the traefik container log.|-i|alert|\n"))
        self.assertNotIn(key, result.stdout + alerts.read_text())

        self.write_certificate(-1)
        self.assertEqual(self.call("certificate_check").returncode, 0)
        self.assertIn("|Fluxer certificate expired|", alerts.read_text().splitlines()[1])

        alerts.unlink()
        self.assertEqual(self.call("stop").returncode, 0)
        result = self.call("certificate_check")
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse(alerts.exists(), "A user stop also stops the daily alerts")

    def use_mount_root(self):
        """Point FLUXER_DATA_DIR at a share in a fake /mnt and return that root."""
        root = self.base / "mnt"
        self.env["FLUXER_MOUNT_ROOT"] = str(root)
        with (self.project / ".env").open("a") as env:
            env.write(f"FLUXER_DATA_DIR='{root}/user/appdata/fluxer/data'\n")
        return root

    def test_status_shows_data_location_and_warns_about_array_disks(self):
        self.prepare()
        root = self.use_mount_root()
        for place in ("user", "user0", "cache", "disk1"):
            (root / place / "appdata/fluxer/data").mkdir(parents=True)
        lines = self.status_lines()
        self.assertEqual(lines[1:4], [
            f"Data folder: {root}/user/appdata/fluxer/data (on cache, disk1)",
            "Some Fluxer data is on array disks: disk1. Keep the appdata share on a pool. "
            "Array disks are slower and can pause while they spin up.",
            SHARE_NOTE,
        ])

        shutil.rmtree(root / "disk1")
        lines = self.status_lines()
        self.assertEqual(lines[1], f"Data folder: {root}/user/appdata/fluxer/data (on cache)")
        self.assertFalse(any("array disks" in line for line in lines))
        self.assertIn(SHARE_NOTE, lines)

    def test_status_accepts_an_exclusive_pool_share_without_warnings(self):
        self.prepare()
        root = self.use_mount_root()
        (root / "cache/appdata/fluxer/data").mkdir(parents=True)
        (root / "user").mkdir()
        (root / "user/appdata").symlink_to(root / "cache/appdata")
        lines = self.status_lines()
        self.assertEqual(lines[1], f"Data folder: {root}/cache/appdata/fluxer/data")
        self.assertFalse(any("array disks" in line or "/mnt/user" in line for line in lines))

        (root / "disk2/fluxer").mkdir(parents=True)
        with (self.project / ".env").open("a") as env:
            env.write(f"FLUXER_DATA_DIR='{root}/disk2/fluxer'\n")
        self.assertIn("Some Fluxer data is on array disks: disk2. Keep the appdata share on a pool. "
                      "Array disks are slower and can pause while they spin up.", self.status_lines())

    def write_docker_update_settings(self, settings, scheduled=True):
        folder = Path(self.env["FLUXER_CA_UPDATE_DIR"])
        folder.mkdir(exist_ok=True)
        (folder / "DockerUpdateSettings.json").write_text(
            settings if isinstance(settings, str) else json.dumps(settings))
        cron = folder / "docker_update.cron"
        if scheduled:
            cron.write_text("0 0 * * * /usr/local/emhttp/plugins/ca.update.applications/scripts/updateDocker.php\n")
        elif cron.exists():
            cron.unlink()

    def test_status_warns_when_docker_auto_update_restarts_fluxer(self):
        self.prepare()
        self.assertNotIn(DOCKER_UPDATE_NOTE, self.status_lines())

        self.write_docker_update_settings({"global": {"dockerUpdateAll": "yes", "dockerIgnoreThirdParty": "no"}})
        self.assertIn(DOCKER_UPDATE_NOTE, self.status_lines())
        # Older versions of the updater have no setting to skip containers that Unraid did not create.
        self.write_docker_update_settings({"global": {"dockerUpdateAll": "yes"}})
        self.assertIn(DOCKER_UPDATE_NOTE, self.status_lines())
        selected = {"global": {"dockerUpdateAll": "no", "dockerIgnoreThirdParty": "no"},
                    "containers": {"fluxer-api-1": {"name": "fluxer-api-1", "update": True}}}
        self.write_docker_update_settings(selected)
        self.assertIn(DOCKER_UPDATE_NOTE, self.status_lines())

        for settings in (
            {"global": {"dockerUpdateAll": "yes", "dockerIgnoreThirdParty": "yes"}},
            {"global": {"dockerUpdateAll": "no", "dockerIgnoreThirdParty": "no"},
             "containers": {"plex": {"name": "plex", "update": True}}},
            {"global": {"dockerUpdateAll": "no"}, "containers": []},
            "[]",
            "not json",
        ):
            with self.subTest(settings=settings):
                self.write_docker_update_settings(settings)
                self.assertNotIn(DOCKER_UPDATE_NOTE, self.status_lines())

        # Without its schedule, the updater runs only when someone starts it.
        self.write_docker_update_settings({"global": {"dockerUpdateAll": "yes"}}, scheduled=False)
        self.assertNotIn(DOCKER_UPDATE_NOTE, self.status_lines())

    def test_setup_compose_file_list_matches_the_guided_upgrade(self):
        # Upgrade, restore and retention accept only the list in upgrade.sh. setup.sh must write the same list.
        self.prepare()
        script = r'''
set -euo pipefail
project_dir=$1 plugin_dir=$2
fail() { printf '%s\n' "$*" >&2; exit 1; }
source <(sed -n '/^env_value() {/,/^}/p' "$3/fluxerctl")
declare -F env_value >/dev/null
source "$3/upgrade.sh"
(IFS=:; printf '%s\n' "${upgrade_compose_files[*]}")
upgrade_layout_error
'''
        result = subprocess.run(
            ["bash", "-c", script, "bash", str(self.project), str(self.plugin), str(CONTROLLER.parent)],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = re.search(r"^COMPOSE_FILE=(.*)$", (self.project / ".env").read_text(), re.MULTILINE).group(1)
        self.assertEqual(result.stdout, saved + "\n", "upgrade_layout_error prints nothing for a new project")

    def test_setup_makes_the_container_folders_readable(self):
        # Containers read these folders through read-only mounts, possibly as a user other than root.
        folders = ("certs", "ca", "caddy.d", "caddy.d/sites")
        self.prepare()
        manual = self.base / "manual"
        manual.mkdir()
        for name in ("setup.sh", ".env.example"):
            shutil.copy2(ROOT / name, manual / name)
        result = subprocess.run(
            ["bash", "setup.sh", "chat.example.com", "admin@example.com", "192.168.1.10"],
            cwd=manual, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for project in (self.project, manual):
            for name in folders:
                with self.subTest(project=project.name, folder=name):
                    self.assertEqual(stat.S_IMODE((project / name).stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((project / "secrets").stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((project / "data").stat().st_mode), 0o700)
        self.tokens()
        result = self.call("check")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
