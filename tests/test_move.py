import fcntl
import json
from pathlib import Path
import re
import sys
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_move.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from container_fixtures import (  # noqa: E402
    BUNDLED, BUNDLED_CLOUDFLARED, BUNDLED_IMAGE, CHECK_COPIED, CHECK_LEFT_OUT, CLASSIC_COMPOSE_FILES, CLASSIC_COOKIE,
    CLASSIC_DNS_TOKEN, CLASSIC_INFRA, CLASSIC_POSTGRES_PASSWORD, CLASSIC_RELEASE, CLASSIC_SERVICES,
    CLASSIC_SETUP_TOKEN, CLASSIC_SUDO_SECRET, CLASSIC_TUNNEL_TOKEN, DOMAIN, MOVE_COPIED, MOVE_LEFT_OUT, MoveFixture,
    REQUEST_ID, SMTP_PASSWORD, stat_mode,
)


DATED = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
BUSY = "Another Fluxer operation is in progress. Wait for it to finish."
INTERRUPTED = "The move stopped before it finished. Select Undo the move in Settings > Fluxer."
MOVED_MESSAGE = ("Fluxer runs in the single container. Change the Cloudflare Tunnel route to HTTP fluxer:8080, sign in "
                 "and check your messages, reindex search in the admin panel, then select Finish the move.")
UNDONE_MESSAGE = ("Fluxer runs in the old containers again. Change the Cloudflare Tunnel route back to HTTPS traefik:443 "
                  f"with the origin server name {DOMAIN}. Anything posted after the move is gone.")
ARCHIVE = f"fluxer-{DOMAIN}-20261202-083000.tar.zst"
# Setting values of the classic .env. JSON and logs name settings, never their values.
SETTING_VALUES = ("smtp.example.com", "203.0.113.1", "Chat at Example", "costs $5", "Hello $USER", "It's ours",
                  "mine", SMTP_PASSWORD, CLASSIC_SUDO_SECRET, CLASSIC_POSTGRES_PASSWORD, CLASSIC_SETUP_TOKEN,
                  CLASSIC_COOKIE, CLASSIC_TUNNEL_TOKEN, CLASSIC_DNS_TOKEN)


class MoveTestCase(MoveFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.classic_setup()

    def hold_lock(self):
        lock = open(self.env["FLUXER_LOCK_FILE"], "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def move(self, data=None, ok=True):
        result = self.call("move", str(self.data if data is None else data), REQUEST_ID)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def finish(self, ok=True):
        result = self.call("move_finish", REQUEST_ID)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def undo(self, ok=True):
        result = self.call("move_undo", REQUEST_ID)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def problems(self, data=None):
        check = self.move_check(data)
        self.assertEqual(check["ready"], not check["problems"])
        return check["problems"]

    def assert_no_values(self, text):
        for value in SETTING_VALUES:
            self.assertNotIn(value, text)

    def set_classic_env(self, key, value):
        env = self.project / ".env"
        lines = [line for line in env.read_text().splitlines() if not line.startswith(key + "=")]
        if value is not None:
            lines.append(f"{key}={value}")
        env.write_text("\n".join(lines) + "\n")

    def aside(self, suffix):
        return sorted(self.data.parent.glob(f"{self.data.name}.{suffix}-*"))

    def classic_marker(self):
        return self.project / ".unraid-autostart"

    def significant_calls(self):
        """The docker calls of the move that change something, in order, with the folder they ran in."""
        steps = []
        for where, args in self.located_calls():
            if args[:1] == ["pull"]:
                steps.append((where, "pull " + args[1]))
            elif args[:1] == ["exec"]:
                steps.append((where, " ".join(args)))
            elif args[:1] == ["compose"] and args[1:2] not in (["version"], ["ps"], ["config"]):
                steps.append((where, " ".join(args[1:])))
        return steps


class MoveCheckTests(MoveTestCase):
    def test_ready_check_lists_space_settings_and_notes_without_changes(self):
        check = self.move_check()
        self.assertEqual(check["problems"], [])
        self.assertTrue(check["ready"])
        self.assertEqual((check["release"], check["target"], check["data_folder"]), (CLASSIC_RELEASE, BUNDLED, str(self.data)))
        self.assertIsInstance(check["space_needed"], int)
        # Two copies of the old data, the classic backup and two margins of 2 GiB, in bytes.
        self.assertGreater(check["space_needed"], 4 * 1024 ** 3)
        self.assertEqual(check["space_free"], 512 * 1024 ** 3)
        self.assertEqual(check["copied_settings"], CHECK_COPIED)
        self.assertEqual(check["left_out_settings"], CHECK_LEFT_OUT)
        notes = " ".join(check["notes"])
        for text in ("Service type HTTP and URL fluxer:8080", f"Cloudflare Tunnel for {DOMAIN}", "Reindex everything",
                     "offline while the move runs", "until you select Finish the move", "Some settings are not copied."):
            self.assertIn(text, notes)
        self.assert_no_values(json.dumps(check))
        self.assertFalse(self.container.exists())
        self.assertFalse(self.data.exists())
        self.assertFalse((self.container / ".unraid/move.json").exists())
        for where, args in self.located_calls():
            self.assertIn(args[0], ("version", "ps", "compose"), args)
            if args[0] == "compose":
                self.assertEqual(args[1], "version")
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))

    def test_settings_skip_the_old_infrastructure_and_unchanged_defaults(self):
        check = self.move_check()
        listed = check["copied_settings"] + check["left_out_settings"]
        for key in ("FLUXER_DOMAIN", "FLUXER_SETUP_TOKEN", "POSTGRES_PASSWORD", "FLUXER_SUDO_MODE_SECRET",
                    "FLUXER_ERLANG_COOKIE", "FLUXER_VAPID_PUBLIC_KEY", "COMPOSE_FILE", "FLUXER_DATA_DIR",
                    "FLUXER_ACME_EMAIL", "FLUXER_NAS_IP", "TRAEFIK_NETWORK", "FLUXER_TUNNEL_SUBNET",
                    "FLUXER_LIVEKIT_USE_EXTERNAL_IP", "FLUXER_LIVEKIT_TURN_SERVERS", "FLUXER_POSTGRES_SHARED_BUFFERS",
                    "FLUXER_API_MEMORY_LIMIT", "FLUXER_EDGE_IMAGE", "FLUXER_LOG_MAX_SIZE", "FLUXER_S3_ACCESS_KEY",
                    "LIVEKIT_API_KEY", "FLUXER_SETTINGS_LOADED", "FLUXER_EMAIL_PROVIDER"):
            self.assertNotIn(key, listed)
        for key, value in (("FLUXER_LIVEKIT_TURN_SERVERS", "'[{\"urls\": \"turn:turn.example.com\"}]'"),
                           ("FLUXER_KV_URL", "redis://other:6379"), ("FLUXER_NATS_URL", "nats://other:4222"),
                           ("MEILI_ENV", "production"), ("FLUXER_SVC_GIFS_URL", "http://gifs"),
                           ("FLUXER_RESTART_POLICY", "always"), ("FLUXER_API_IMAGE_TAG", "latest"),
                           ("FLUXER_WORKER_MEMORY_LIMIT", "2gb"), ("FLUXER_MEILI_URL", "http://search"),
                           ("FLUXER_VALKEY_URL", "redis://x"), ("FLUXER_S3_ENDPOINT", "http://s3"),
                           ("FLUXER_IMAGE_PROXY", "x"), ("FLUXER_EDGE_BIND", "0.0.0.0"), ("lowercase_key", "1")):
            self.set_classic_env(key, value)
        check = self.move_check()
        self.assertEqual(check["copied_settings"], CHECK_COPIED + ["FLUXER_LIVEKIT_TURN_SERVERS"])
        self.assertEqual(check["left_out_settings"], CHECK_LEFT_OUT + ["lowercase_key"])
        self.assertNotIn("turn.example.com", json.dumps(check))

    def test_without_changed_settings_the_lists_are_empty(self):
        for key in CHECK_COPIED + CHECK_LEFT_OUT:
            self.set_classic_env(key, None)
        check = self.move_check()
        self.assertTrue(check["ready"])
        self.assertEqual((check["copied_settings"], check["left_out_settings"]), ([], []))
        self.assertNotIn("Some settings are not copied.", " ".join(check["notes"]))

    def test_other_voice_ports_are_left_out_with_a_note(self):
        # compose.yaml publishes 7881 and 7882, so LiveKit must listen there.
        self.set_classic_env("FLUXER_LIVEKIT_TCP_PORT", "7891")
        self.set_classic_env("FLUXER_LIVEKIT_UDP_PORT", "7892")
        check = self.move_check()
        self.assertTrue(check["ready"], check["problems"])
        self.assertEqual(check["copied_settings"], CHECK_COPIED)
        self.assertEqual(check["left_out_settings"], CHECK_LEFT_OUT + ["FLUXER_LIVEKIT_TCP_PORT", "FLUXER_LIVEKIT_UDP_PORT"])
        notes = " ".join(check["notes"])
        self.assertIn("The old containers use other voice ports than 7881 and 7882.", notes)
        self.assertIn("publish the same port numbers on both sides in compose.override.yaml", notes)
        self.assertNotIn("789", json.dumps(check))
        self.move()
        settings = (self.container / "fluxer.env").read_text()
        self.assertNotIn("FLUXER_LIVEKIT_TCP_PORT", settings)
        self.assertNotIn("FLUXER_LIVEKIT_UDP_PORT", settings)
        self.assertEqual(self.move_record()["left_out_settings"],
                         CHECK_LEFT_OUT + ["FLUXER_LIVEKIT_TCP_PORT", "FLUXER_LIVEKIT_UDP_PORT", "FLUXER_RETIRED_SETTING"])
        # The usual ports need nothing.
        self.undo()
        self.set_classic_env("FLUXER_LIVEKIT_TCP_PORT", "7881")
        self.set_classic_env("FLUXER_LIVEKIT_UDP_PORT", "'7882'")
        check = self.move_check()
        self.assertEqual((check["copied_settings"], check["left_out_settings"]), (CHECK_COPIED, CHECK_LEFT_OUT))
        self.assertNotIn("voice ports", " ".join(check["notes"]))

    def test_array_disk_gets_a_note(self):
        data = self.mnt / "disk1/appdata/fluxer-data"
        check = self.move_check(data)
        self.assertTrue(check["ready"], check["problems"])
        self.assertIn("The data folder is on the array disk disk1. The array is slower", " ".join(check["notes"]))

    def test_other_layouts_cannot_move(self):
        self.container.mkdir(mode=0o700)
        (self.container / "fluxer.env").write_text(f"FLUXER_DOMAIN={DOMAIN}\n")
        (self.container / "fluxer.env").chmod(0o600)
        self.assertEqual(self.problems(), ["Fluxer already runs in the single container."])
        self.write_state_file("move.json", {"state": "moved"})
        self.assertEqual(self.problems(), ["Fluxer already runs in the single container."])
        self.write_state_file("move.json", {"state": "running"})
        self.assertEqual(self.problems(), [INTERRUPTED])
        self.write_state_file("move.json", {"state": "failed"})
        self.assertEqual(self.problems(), [])
        (self.container / ".unraid/move.json").unlink()
        (self.container / "fluxer.env").unlink()
        (self.project / ".env").unlink()
        self.assertEqual(self.problems(), ["Fluxer has no old containers to move."])

    def test_wrong_release_and_pending_recovery_are_refused(self):
        (self.project / "UPSTREAM.json").write_text(json.dumps({"release": "2026.1114.195738"}))
        self.assertEqual(self.problems(), ["Upgrade to 2026.1124.80040 first."])
        (self.project / "UPSTREAM.json").write_text(json.dumps({"release": CLASSIC_RELEASE}))
        (self.upgrades / "pending").write_text("{}")
        self.assertEqual(self.problems(), ["An upgrade or restore needs recovery. Recover Fluxer before you move it."])

    def test_custom_compose_file_list_and_outside_data_are_refused(self):
        self.set_classic_env("COMPOSE_FILE", ":".join(CLASSIC_COMPOSE_FILES) + ":my-own.compose.yml")
        self.assertEqual(self.problems(), ["The old containers use a custom Compose file list in .env. Move Fluxer by "
                                           "hand with the upstream guide."])
        self.set_classic_env("COMPOSE_FILE", ":".join(CLASSIC_COMPOSE_FILES))
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        self.set_classic_env("FLUXER_DATA_DIR", f"'{elsewhere}'")
        self.assertEqual(self.problems(), [f"The old containers must keep their data in {self.project}/data. Move "
                                           "Fluxer by hand with the upstream guide."])

    def test_data_folder_rules_apply(self):
        cases = (
            (self.mnt / "user/appdata/fluxer-data", "Fluxer cannot keep its data in"),
            (self.mnt / "nand", "Choose a folder inside a pool or an array disk"),
            (self.mnt / "cache/appdata/fluxer-data", "is not a pool or an array disk"),
            (self.project / "data/new", "Choose a folder inside a pool or an array disk"),
        )
        for path, message in cases:
            with self.subTest(path=path):
                problems = self.problems(path)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(message, problems[0])
        (self.data / "old").mkdir(parents=True)
        self.assertEqual(self.problems(), [f"The folder {self.data} already has files. Choose a new or empty folder."])
        self.env["FLUXER_TEST_FS_TYPE"] = "vfat"
        self.assertIn("uses the file system vfat", self.problems(self.mnt / "nand/other")[0])

    def test_taken_names_missing_token_and_old_docker_are_refused(self):
        self.scenario(foreign=[{"name": "fluxer", "project": "", "working_dir": ""}])
        self.assertEqual(self.problems(), ["A container named fluxer exists that the Fluxer plugin did not make. Rename "
                                           "or remove it in the Docker tab, then retry."])
        self.scenario(foreign=[])
        (self.project / "secrets/cloudflare-tunnel-token").write_text("")
        self.assertEqual(self.problems(), ["Save the Cloudflare Tunnel token in Settings > Fluxer before you move Fluxer."])
        (self.project / "secrets/cloudflare-tunnel-token").write_text(CLASSIC_TUNNEL_TOKEN + "\n")
        self.scenario(compose_version="2.20.3")
        self.assertEqual(self.problems(), ["Update Docker Compose to version 2.24.4 or newer."])

    def test_not_enough_space_is_refused(self):
        self.env.update(FAKE_LOW_PATH=str(self.mnt / "nand"), FAKE_LOW_KIB=str(3 * 1024 * 1024))
        check = self.move_check()
        self.assertFalse(check["ready"])
        self.assertEqual(check["space_free"], 3 * 1024 ** 3)
        self.assertEqual(len(check["problems"]), 1, check["problems"])
        self.assertRegex(check["problems"][0], r"^The move needs about \d+ GiB of free space for the data folder\. "
                                               r"Only 3 GiB is free\. Free up space or choose another pool\.$")
        self.env.update(FAKE_LOW_PATH="fluxer-upgrades", FAKE_LOW_KIB=str(1024 * 1024))
        self.assertEqual(self.problems(), [f"The backup of the old containers needs about 3 GiB of free space in "
                                           f"{self.upgrades}. Only 1 GiB is free. Free up space before you retry."])

    def test_check_refuses_while_another_operation_runs(self):
        self.hold_lock()
        self.failure("move_check", str(self.data), message=BUSY)
        self.failure("move", str(self.data), REQUEST_ID, message=BUSY)


class MoveTests(MoveTestCase):
    def test_move_runs_every_step_in_order(self):
        (self.upgrades / "auto-upgrade.json").write_text('{"enabled": true, "last_attempt": null}')
        (self.upgrades / "auto-upgrade.json").chmod(0o600)
        result = self.move()
        container_steps = [
            ("container", f"pull {BUNDLED_IMAGE}"),
            ("container", f"pull {BUNDLED_CLOUDFLARED}"),
            ("container", "run --rm -T fluxer print-env --catalog"),
            ("container", "run --rm -T fluxer check-config"),
            ("classic", "stop --timeout 60"),
            ("classic", "up -d --wait --wait-timeout 600 postgres valkey nats seaweedfs"),
            ("container", "-f compose.yaml -f compose.move.yaml run --rm -T fluxer import -"),
            ("container", f"run --rm -T fluxer restore /var/lib/fluxer/backups/{ARCHIVE}"),
            ("classic", "stop --timeout 60"),
            ("container", "up -d"),
            ("container", "exec fluxer fluxerd health"),
        ]
        self.assertEqual(self.significant_calls(), container_steps)
        # Both sides of the pipe run at once, so the inspect call is checked on its own.
        classic = self.classic_containers()
        self.assertEqual([args for where, args in self.located_calls() if args[:3] == ["inspect", "--type", "container"]
                          and args[-1] != "fluxer"],
                         [["inspect", "--type", "container", classic["api"]["id"][:12], classic["unfurl"]["id"][:12]]])
        events = {event["kind"]: event for event in self.events()}
        everything = len(CLASSIC_SERVICES)
        self.assertEqual([event["classic_running"] for event in self.events("pull")], [everything, everything])
        self.assertEqual(events["run_check_config"]["classic_running"], everything)
        self.assertEqual(events["run_catalog"]["classic_running"], everything)
        self.assertEqual(self.events("classic_up")[0]["services"], list(CLASSIC_INFRA))
        importing = events["run_import"]
        self.assertEqual(importing["files"], ["compose.yaml", "compose.move.yaml"])
        self.assertEqual(importing["containers"], ["fluxer-api-1", "fluxer-unfurl-1"])
        self.assertEqual(importing["infra_running"], sorted(CLASSIC_INFRA))
        self.assertIn("FLUXER_SUDO_MODE_SECRET", importing["env_keys"])
        self.assertGreater(importing["bytes"], 0)
        self.assertEqual(events["up"]["classic_running"], 0, "The old containers stop before the single container starts")
        # docker inspect goes straight into the import. Its settings never reach a file of the plugin.
        for folder in (self.container, self.data, self.base / "state"):
            for path in folder.rglob("*"):
                if path.is_file():
                    self.assertNotIn(CLASSIC_SUDO_SECRET.encode(), path.read_bytes(), path)
        self.assertFalse((self.container / "compose.move.yaml").exists())

        record = self.move_record()
        backup_id = record["classic_backup_id"]
        self.assertRegex(backup_id, r"^backup-[A-Za-z0-9]{6}$")
        self.assertEqual(self.backup_ids(), [backup_id])
        self.assertEqual({key: record[key] for key in ("state", "data_folder", "archive", "left_out_settings",
                                                        "copied_settings", "classic_autostart", "request_id")},
                         {"state": "moved", "data_folder": str(self.data), "archive": ARCHIVE,
                          "left_out_settings": MOVE_LEFT_OUT, "copied_settings": MOVE_COPIED,
                          "classic_autostart": True, "request_id": REQUEST_ID})
        self.assertRegex(record["moved_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        operation = self.operation_file()
        self.assertEqual((operation["operation"], operation["state"], operation["message"], operation["request_id"]),
                         ("move", "completed", MOVED_MESSAGE, REQUEST_ID))
        self.assertTrue((self.container / ".unraid/autostart").exists())
        self.assertTrue((self.container / ".unraid/initialized").exists())
        self.assertFalse(self.classic_marker().exists())
        self.assertEqual(self.classic_running(), [])
        self.assertEqual((self.container_state()["status"], self.container_state()["health"]), ("running", "healthy"))

        # The classic Restore lists the backup from before the move.
        restore = json.loads(self.success("restore_info").stdout)
        self.assertEqual([backup["id"] for backup in restore["backups"]], [backup_id])
        self.assertTrue((self.upgrades / backup_id / "project/data/postgres-data/PG_VERSION").is_file())

        # The project of the single container has the old domain, address, token and settings.
        env = (self.container / ".env").read_text()
        self.assertIn(f"FLUXER_DATA_FOLDER={self.data}\n", env)
        self.assertIn("FLUXER_NAS_IP=192.168.1.10\n", env)
        token = self.container / "secrets/cloudflare-tunnel-token"
        self.assertEqual(token.read_text(), CLASSIC_TUNNEL_TOKEN + "\n")
        self.assertEqual(stat_mode(token), 0o600)
        settings = (self.container / "fluxer.env").read_text()
        self.assertEqual(stat_mode(self.container / "fluxer.env"), 0o600)
        for line in (f"FLUXER_DOMAIN={DOMAIN}", "FLUXER_EDGE_MODE=tunnel", "FLUXER_EMAIL_ENABLED=true",
                     "FLUXER_EMAIL_SMTP_HOST=smtp.example.com", f"FLUXER_EMAIL_SMTP_PASSWORD={SMTP_PASSWORD}",
                     "FLUXER_EMAIL_FROM_NAME='Chat at Example'", "FLUXER_LIVEKIT_NODE_IP=203.0.113.1",
                     "FLUXER_LITERAL_PRICE='costs $5'"):
            self.assertIn(line + "\n", settings)
        for key in MOVE_LEFT_OUT + ["FLUXER_POSTGRES_SHARED_BUFFERS", "POSTGRES_PASSWORD", "FLUXER_SUDO_MODE_SECRET"]:
            self.assertNotIn(key + "=", settings)
        auto = json.loads((self.container / ".unraid/auto-upgrade.json").read_text())
        self.assertEqual(auto, {"enabled": True, "last_attempt": None})

        # The certificates, account and authority of the old edge move to the new data folder.
        caddy = self.data / "edge/caddy"
        self.assertEqual((caddy / "pki/authorities/local/root.crt").read_text(), "root certificate\n")
        self.assertTrue((caddy / f"certificates/acme-v02/{DOMAIN}/{DOMAIN}.crt").is_file())
        self.assertTrue((caddy / "acme/acme-v02/users/default/default.json").is_file())
        self.assertFalse((caddy / "locks").exists())
        self.assertEqual((stat_mode(self.data / "edge"), stat_mode(caddy)), (0o700, 0o700))

        log = result.stdout
        self.assertRegex(log, rf"^{DATED} Move: Started\.\n")
        for text in ("Move: Downloading Fluxer", "Move: Stopping the old containers.", "Move: Backing up the old containers",
                     f"Move: Saved the backup {backup_id} of the old containers.", "Move: Copying the database",
                     "Move: Left out the setting FLUXER_RETIRED_SETTING, which Fluxer", f"Move: Saved the import archive {ARCHIVE}.",
                     "Move: Restoring the copied data", "Move: Copied the certificates", "Move: Starting Fluxer in the single container."):
            self.assertRegex(log, rf"{DATED} {re.escape(text)}")
        self.assertRegex(log, rf"{DATED} Move: Completed\. {re.escape(MOVED_MESSAGE)}\n$")
        self.assertIn("[hidden]", log, "The fake commands print secret values that the log hides")
        self.assertEqual(self.notifications(), [])

        info = self.info()
        self.assertEqual(info["layout"], "moved")
        self.assertEqual(info["move"], {"state": "moved", "available": False, "message": MOVED_MESSAGE,
                                        "data_folder": str(self.data), "moved_at": record["moved_at"],
                                        "left_out_settings": MOVE_LEFT_OUT})
        self.assertEqual(info["tunnel_route"], {"service": "HTTP", "url": "fluxer:8080"})
        self.assertEqual(info["auto_upgrade"], {"enabled": True, "last_attempt": None})
        # The moved data has its admin account, so fluxerd no longer gives a setup token.
        self.assertEqual(self.failure("setup_token").stderr, "The admin account exists, so the setup token no longer works. "
                                                             "Sign in with that account.\n")
        status = self.success("status").stdout
        self.assertIn("Finish the move in Settings > Fluxer when you have checked your instance.", status)
        self.assert_no_values(json.dumps(info) + status + json.dumps(record) + json.dumps(operation))

    def test_running_move_reads_as_moving(self):
        # While the move holds the lock, other calls see the moving layout and its phase.
        self.container.mkdir(mode=0o700)
        self.write_state_file("move.json", {"state": "running", "data_folder": str(self.data)})
        self.write_state_file("operation.json", {"operation": "move", "state": "running", "phase": "importing",
                                                 "message": "Copying.", "request_id": REQUEST_ID})
        self.hold_lock()
        info = self.info()
        self.assertEqual((info["layout"], info["move"]["state"], info["operation"]["phase"]), ("moving", "running", "importing"))
        self.failure("move_undo", REQUEST_ID, message=BUSY)

    def test_failed_download_leaves_the_old_containers_running(self):
        self.scenario(pull_fail=[BUNDLED_CLOUDFLARED])
        result = self.move(ok=False)
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))
        self.assertEqual(self.events("classic_stop"), [])
        self.assertEqual(self.events("classic_up"), [])
        self.assertEqual(self.events("down"), [{"kind": "down", "volumes": False, "classic_running": len(CLASSIC_SERVICES)}])
        self.assertFalse(self.data.exists(), "An empty data folder that the move made is removed")
        self.assertEqual(self.aside("failed"), [])
        self.assertTrue(self.classic_marker().exists())
        self.assertEqual(self.backup_ids(), [])
        expected = ("The move failed while downloading Fluxer 2026.1201.184727. Cannot download the cloudflared image. "
                    "Check the network connection, then retry. Fluxer still runs in the old containers.")
        self.assert_failed(result, expected)
        self.assertEqual(self.move_record()["failed_phase"], "pulling")

    def assert_failed(self, result, message):
        record = self.move_record()
        self.assertEqual((record["state"], record["message"]), ("failed", message))
        operation = self.operation_file()
        self.assertEqual((operation["operation"], operation["state"], operation["message"]), ("move", "failed", message))
        self.assertRegex(result.stdout, rf"{DATED} Move: Failed\. {re.escape(message)}\n$")
        self.assertEqual(len(self.notifications()), 1)
        self.assertIn("Fluxer move failed", self.notifications()[0])
        self.assertIn(message, self.notifications()[0])
        info = self.info()
        self.assertEqual(info["layout"], "classic")
        self.assertEqual((info["move"]["state"], info["move"]["available"], info["move"]["message"]),
                         ("failed", True, message))
        self.assertFalse((self.container / ".unraid/autostart").exists())
        self.assertFalse((self.container / "compose.move.yaml").exists())
        return record

    def test_failed_import_starts_the_old_containers_again(self):
        self.scenario(import_fail=True)
        result = self.move(ok=False)
        self.assertEqual([event["kind"] for event in self.events() if event["kind"].startswith(("classic_", "down", "up"))],
                         ["classic_stop", "classic_up", "down", "classic_up"])
        self.assertEqual(self.events("down")[0]["volumes"], False)
        self.assertEqual(self.events("classic_up")[-1]["services"], [], "The rollback starts every old container")
        self.assertIn("--wait", self.events("classic_up")[-1]["args"])
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))
        self.assertTrue(self.classic_marker().exists())
        self.assertFalse(self.data.exists())
        self.assertEqual(self.aside("failed"), [])
        expected = ("The move failed while copying the data from the old containers. fluxerd import could not copy the "
                    "data from the old containers. See /var/log/fluxer-unraid.log. Fluxer runs in the old containers again.")
        record = self.assert_failed(result, expected)
        self.assertEqual(record["classic_backup_id"], self.backup_ids()[0])
        self.assertIn("import: keeping FLUXER_SUDO_MODE_SECRET=[hidden]", result.stdout)

    def test_failed_restore_puts_the_new_data_aside_and_a_new_move_works(self):
        self.scenario(restore_fail=[ARCHIVE])
        result = self.move(ok=False)
        failed = self.aside("failed")
        self.assertEqual(len(failed), 1)
        self.assertRegex(failed[0].name, r"^fluxer-data\.failed-\d{8}-\d{6}$")
        self.assertTrue((failed[0] / "backups" / ARCHIVE).is_file())
        self.assertFalse(self.data.exists())
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))
        self.assertTrue(self.classic_marker().exists())
        expected = (f"The move failed while restoring the data in the single container. fluxerd restore could not restore "
                    f"the import archive {ARCHIVE}. See /var/log/fluxer-unraid.log. Fluxer runs in the old containers "
                    f"again. The new data is now in {failed[0]}. Delete that folder when you no longer need it.")
        record = self.assert_failed(result, expected)
        self.assertEqual(record["failed_data_folder"], str(failed[0]))

        self.assertTrue(self.move_check()["ready"])
        self.scenario(restore_fail=[])
        self.clear_docker_log()
        self.move()
        self.assertEqual(self.move_record()["state"], "moved")
        self.assertEqual(len(self.backup_ids()), 2)

    def test_unhealthy_fluxer_rolls_back(self):
        self.scenario(health={BUNDLED_IMAGE: "unhealthy"},
                      image_logs={BUNDLED_IMAGE: "[error] api: the database migration 2026_11_30 failed\n"})
        result = self.move(ok=False)
        # docker compose down deletes the container and its log, so the plugin log keeps the end of it first.
        self.assertRegex(result.stdout, rf"{DATED} Move: The last lines of the log of Fluxer {BUNDLED} in the single "
                                        r"container follow\.\n\[error\] api: the database migration 2026_11_30 failed\n")
        self.assertLess(result.stdout.index("migration 2026_11_30"), result.stdout.index("Move: Removing the new containers."))
        self.assertNotIn("fluxer", self.docker_state()["containers"], "The rollback removes the new containers")
        self.assertEqual(self.events("down"), [{"kind": "down", "volumes": False, "classic_running": 0}])
        self.assertEqual(len(self.aside("failed")), 1)
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))
        self.assertTrue(self.classic_marker().exists())
        self.assert_failed(result, "The move failed while starting Fluxer in the single container. Fluxer did not become "
                                   "healthy in the single container. Fluxer runs in the old containers again. The new data "
                                   f"is now in {self.aside('failed')[0]}. Delete that folder when you no longer need it.")

    def test_rollback_reports_old_containers_that_do_not_start(self):
        self.scenario(restore_fail=[ARCHIVE], classic_up_fail="all")
        result = self.move(ok=False)
        message = self.move_record()["message"]
        self.assertIn("The old containers did not start again. Check them in the Docker tab, then select Start Fluxer.", message)
        self.assertTrue(self.classic_marker().exists(), "The marker comes back, so a reboot tries again")
        self.assert_failed(result, message)

    def test_stopped_old_containers_stay_stopped_after_a_failure(self):
        self.update_docker(lambda state: [container.update(status="exited") for container in state["containers"].values()])
        self.classic_marker().unlink()
        self.scenario(import_fail=True)
        result = self.move(ok=False)
        self.assertEqual([event["services"] for event in self.events("classic_up")], [list(CLASSIC_INFRA)])
        self.assertEqual(self.classic_running(), [])
        self.assertFalse(self.classic_marker().exists())
        self.assertTrue(self.move_record()["message"].endswith("The old containers stay stopped, as before the move."))
        self.assertEqual(self.move_record()["classic_autostart"], False)
        self.assert_failed(result, self.move_record()["message"])

    def test_invalid_settings_stop_the_move_before_the_old_containers_stop(self):
        self.scenario(check_config_invalid=True)
        result = self.move(ok=False)
        self.assertEqual(self.events("classic_stop"), [])
        self.assertIn("configuration has 1 error", result.stdout)
        self.assert_failed(result, "The move failed while downloading Fluxer 2026.1201.184727. Fluxer 2026.1201.184727 "
                                   "does not accept the settings. See /var/log/fluxer-unraid.log. Fluxer still runs in "
                                   "the old containers.")
        self.scenario(check_config_invalid=False, catalog_fail=True)
        self.move(ok=False)
        self.assertIn("could not list its settings", self.move_record()["message"])

    def test_refused_move_changes_nothing(self):
        (self.project / "UPSTREAM.json").write_text(json.dumps({"release": "2026.1114.195738"}))
        result = self.move(ok=False)
        self.assertIn("The move did not start. Upgrade to 2026.1124.80040 first.", result.stderr)
        self.assertFalse((self.container / ".unraid/move.json").exists())
        operation = self.operation_file()
        self.assertEqual((operation["state"], operation["message"]),
                         ("failed", "The move did not start. Upgrade to 2026.1124.80040 first."))
        self.assertFalse(self.data.exists())
        self.assertEqual(self.significant_calls(), [])
        self.assertEqual(self.info()["layout"], "classic")


class FinishTests(MoveTestCase):
    def setUp(self):
        super().setUp()
        self.move()
        self.notify_log.unlink(missing_ok=True)
        self.clear_docker_log()

    def test_finish_removes_the_old_containers_and_keeps_their_data(self):
        classic_images = {container["image"] for container in self.classic_containers().values()}
        result = self.finish()
        self.assertEqual(self.events("classic_down"), [{"kind": "classic_down", "volumes": True, "args": ["-v"],
                                                         "classic_running": 0}])
        self.assertEqual(self.classic_containers(), {})
        self.assertEqual({event["image"] for event in self.events("image_rm")}, classic_images)
        self.assertNotIn(BUNDLED_IMAGE, [event["image"] for event in self.events("image_rm")])
        self.assertTrue((self.project / "data/postgres-data/PG_VERSION").is_file(), "The old data stays")
        self.assertFalse((self.project / ".env").exists())
        self.assertTrue((self.project / ".env.moved").is_file())
        self.assertFalse((self.data / "backups" / ARCHIVE).exists())
        saved = self.events("backup")
        self.assertEqual([event["reason"] for event in saved], ["unraid"],
                         "Finish saves a backup before it deletes the import archive")
        self.assertTrue((self.data / "backups" / saved[0]["name"]).is_file())
        self.assertIn(f"Finish move: Saved the backup {saved[0]['name']}.", result.stdout)
        self.assertLess(result.stdout.index("Saved the backup"), result.stdout.index("Removed the old containers"))
        self.assertEqual(self.info()["backups"]["list"][0]["id"], f"data/{saved[0]['name']}")
        self.assertEqual(len(self.backup_ids()), 1, "The backup from before the move stays")
        message = (f"The move is finished. The old files stay in {self.project} and {self.upgrades}. Delete them when "
                   "you no longer need them, and delete the Cloudflare DNS token you made for Traefik.")
        record = self.move_record()
        self.assertEqual((record["state"], record["message"]), ("finished", message))
        operation = self.operation_file()
        self.assertEqual((operation["operation"], operation["state"], operation["message"]),
                         ("move_finish", "completed", message))
        self.assertRegex(result.stdout, rf"^{DATED} Finish move: Started\.\n")
        self.assertIn(f"Finish move: Removed the old containers and their Docker volumes. The old data stays in "
                      f"{self.project}/data.", result.stdout)
        self.assertIn(f"Finish move: Deleted the import archive {ARCHIVE}.", result.stdout)
        self.assertRegex(result.stdout, rf"{DATED} Finish move: Completed\. {re.escape(message)}\n$")
        info = self.info()
        self.assertEqual((info["layout"], info["move"]["state"], info["move"]["available"]), ("container", "finished", False))
        self.assertEqual(info["tunnel_route"], {"service": "HTTP", "url": "fluxer:8080"})
        # The classic actions are no longer offered.
        self.failure("upgrade", CLASSIC_RELEASE, message="Fluxer runs in the single container.")
        self.failure("restore", self.backup_ids()[0], message="Fluxer runs in the single container.")
        self.assertNotIn("Finish the move", self.success("status").stdout)
        self.failure("move_undo", message="The move is finished, so it cannot be undone.")
        self.assertEqual(self.notifications()[-1][3], "Fluxer undo move failed")

    def test_finish_keeps_volumes_that_are_not_bind_volumes(self):
        self.update_docker(lambda state: state["volumes"]["fluxer_meilisearch-data"].update(options={}))
        result = self.finish()
        self.assertEqual(self.events("classic_down")[0]["volumes"], False)
        self.assertIn("Finish move: Removed the old containers. These Docker volumes stay, because they are not bind "
                      "volumes: fluxer_meilisearch-data.", result.stdout)
        self.assertIn("fluxer_meilisearch-data", self.docker_state()["volumes"])

    def test_finish_keeps_the_old_containers_when_the_backup_fails(self):
        self.scenario(backup_fail="error")
        self.finish(ok=False)
        self.assertEqual(self.operation_file()["message"],
                         "The backup failed, so the old containers stay and you can still undo the move. "
                         "Fluxer could not make the backup. See /var/log/fluxer-unraid.log.")
        self.assertEqual(self.events("classic_down"), [])
        self.assertTrue(self.classic_containers(), "The old containers stay")
        self.assertTrue((self.project / ".env").exists())
        self.assertTrue((self.data / "backups" / ARCHIVE).exists(), "The import archive stays")
        self.assertEqual(self.move_record()["state"], "moved")
        self.assertEqual(self.notifications()[-1][3], "Fluxer finish move failed")

    def test_finish_needs_a_healthy_fluxer(self):
        self.set_container("fluxer", health="unhealthy")
        self.finish(ok=False)
        self.assertEqual(self.operation_file()["message"],
                         "Start Fluxer in the single container and wait until it is healthy, then finish the move.")
        self.assertEqual(self.events("classic_down"), [])
        self.assertTrue((self.project / ".env").exists())
        self.assertEqual(self.move_record()["state"], "moved")
        self.assertEqual(len(self.notifications()), 1)


class DockerStopTests(MoveTestCase):
    """The stopping_docker hook also stops the old containers of a classic install, and both projects during a move."""

    def test_stops_the_old_containers_and_keeps_their_automatic_start(self):
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertRegex(result.stdout, rf"\n{DATED} Docker stop: Stopped the old Fluxer containers before Unraid "
                                        r"stopped Docker, in \d+ seconds?\.\n\Z")
        self.assert_no_values(result.stdout)
        # Traefik and cloudflared stop first, with 5 seconds. Without var.ini, the whole stop gets 50 seconds.
        tunnel = self.events("docker_stop")
        self.assertEqual([(sorted(event["containers"]), event["time"]) for event in tunnel],
                         [(["fluxer-cloudflared-1", "fluxer-traefik-1"], "5")])
        kinds = [event["kind"] for event in self.events() if event["kind"] in ("docker_stop", "classic_stop")]
        self.assertEqual(kinds, ["docker_stop", "classic_stop"], "The tunnel stops before Compose stops Fluxer")
        stops = self.events("classic_stop")
        self.assertEqual(len(stops), 1)
        self.assertEqual((stops[0]["services"], stops[0]["args"][0]), ([], "--timeout"))
        self.assertTrue(45 <= int(stops[0]["args"][1]) <= 50, stops[0]["args"])
        self.assertEqual([where for where, args in self.located_calls() if args[:2] == ["compose", "stop"]],
                         ["classic"])
        states = {container["status"] for container in self.docker_state()["containers"].values()}
        self.assertEqual(states, {"exited"})
        self.assertTrue(self.classic_marker().exists(), "The old containers start again with Docker")

    def test_stops_what_still_runs_when_compose_cannot(self):
        self.scenario(classic_stop_fail=True)
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Docker Compose could not stop the old Fluxer containers. Stopping them directly.\n",
                      result.stdout)
        self.assert_no_values(result.stdout)
        stopped = self.events("docker_stop")
        self.assertEqual(len(stopped), 2)
        self.assertEqual(sorted(stopped[1]["containers"]), sorted(f"fluxer-{service}-1" for service in CLASSIC_SERVICES
                                                                  if service not in ("traefik", "cloudflared")))
        self.assertTrue(45 <= int(stopped[1]["time"]) <= 50, stopped[1]["time"])
        self.assertEqual({container["status"] for container in self.docker_state()["containers"].values()}, {"exited"})

    def test_turns_on_automatic_start_when_the_old_containers_ran_without_it(self):
        # As after bash start.sh. Docker used to start them again after a reboot. Now automatic start does.
        self.classic_marker().unlink()
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Turned on automatic start, because the old Fluxer containers ran.", result.stdout)
        self.assertEqual(stat_mode(self.classic_marker()), 0o600)
        self.assertEqual({container["status"] for container in self.docker_state()["containers"].values()}, {"exited"})

    def test_both_projects_share_one_stop_time(self):
        self.move()
        self.update_docker(lambda state: [container.update(status="running")
                                          for container in state["containers"].values()])
        self.clear_docker_log()
        # The single container uses up the stop time. The old containers get what is left, 1 second.
        script = ('eval "first_$(declare -f docker_stop_project)"; '
                  'docker_stop_project() { first_docker_stop_project "$@"; local status=$?; '
                  'SECONDS=$((SECONDS + 1000)); return $status; }; docker_stop_fluxer')
        result = self.run_function("eval", script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Docker stop: Stopping the old Fluxer containers within 1 second.\n", result.stdout)
        self.assertEqual(self.events("classic_stop")[0]["args"][:2], ["--timeout", "1"])
        # Automatic start starts the single container after the move, so the old containers get no marker.
        self.assertFalse(self.classic_marker().exists())
        self.assertNotIn("Turned on automatic start", result.stdout)

    def test_stops_both_projects_after_the_move(self):
        self.move()
        # After the move the single container runs. Start the old containers too, as by hand.
        self.update_docker(lambda state: [container.update(status="running")
                                          for container in state["containers"].values()])
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Stopped the Fluxer containers before Unraid stopped Docker", result.stdout)
        self.assertIn("Docker stop: Stopped the old Fluxer containers before Unraid stopped Docker", result.stdout)
        self.assertEqual({container["status"] for container in self.docker_state()["containers"].values()}, {"exited"})
        self.assertTrue((self.container / ".unraid/autostart").exists())


class UndoTests(MoveTestCase):
    def test_undo_after_the_move_starts_the_old_containers(self):
        self.move()
        self.clear_docker_log()
        result = self.undo()
        self.assertEqual(self.significant_calls(), [
            ("container", "stop --timeout 130"),
            ("classic", "up -d --wait --wait-timeout 600"),
        ])
        undone = self.aside("undone")
        self.assertEqual(len(undone), 1)
        self.assertRegex(undone[0].name, r"^fluxer-data\.undone-\d{8}-\d{6}$")
        self.assertFalse(self.data.exists())
        self.assertFalse((self.container / ".unraid/autostart").exists())
        self.assertEqual(self.container_state()["status"], "exited")
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))
        self.assertTrue(self.classic_marker().exists())
        self.assertEqual(stat_mode(self.classic_marker()), 0o600)
        record = self.move_record()
        self.assertEqual((record["state"], record["message"], record["undone_data_folder"]),
                         ("undone", UNDONE_MESSAGE, str(undone[0])))
        operation = self.operation_file()
        self.assertEqual((operation["operation"], operation["state"], operation["message"]),
                         ("move_undo", "completed", UNDONE_MESSAGE))
        self.assertRegex(result.stdout, rf"^{DATED} Undo move: Started\.\n")
        self.assertRegex(result.stdout, rf"{DATED} Undo move: Completed\. {re.escape(UNDONE_MESSAGE)}\n$")
        info = self.info()
        self.assertEqual((info["layout"], info["move"]["state"], info["move"]["available"]), ("classic", "undone", True))
        self.assertEqual(info["tunnel_route"], {"service": "HTTPS", "url": "traefik:443"})
        # The old containers are active again, and the move can run once more.
        self.assertTrue(self.move_check()["ready"])
        self.move()
        self.assertEqual(self.move_record()["state"], "moved")

    def test_interrupted_move_can_be_undone(self):
        self.scenario(kill_at="import")
        result = self.call_killable("move", str(self.data), REQUEST_ID)
        self.assertEqual(result.returncode, -9, result.stdout + result.stderr)
        self.assertEqual(self.move_record()["state"], "running")
        info = self.info()
        self.assertEqual((info["layout"], info["move"]["state"]), ("move_interrupted", "interrupted"))
        self.assertEqual((info["operation"]["operation"], info["operation"]["state"], info["operation"]["phase"]),
                         ("move", "interrupted", "importing"))
        self.assertEqual(self.success("status").stdout, INTERRUPTED + "\n")
        self.failure("start", message=INTERRUPTED)
        self.failure("move_finish", message=INTERRUPTED)
        self.assertEqual(self.move_check()["problems"], [INTERRUPTED])
        self.assertEqual(self.classic_running(), sorted(CLASSIC_INFRA))
        self.assertFalse(self.classic_marker().exists())

        self.scenario(kill_at=None)
        self.clear_docker_log()
        result = self.undo()
        self.assertEqual(self.significant_calls(), [
            ("classic", "stop --timeout 60"),
            ("container", "stop --timeout 130"),
            ("classic", "up -d --wait --wait-timeout 600"),
        ])
        undone = self.aside("undone")
        self.assertEqual(len(undone), 1)
        self.assertTrue((undone[0] / "backups" / ARCHIVE).is_file())
        self.assertFalse((self.container / "compose.move.yaml").exists())
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))
        self.assertTrue(self.classic_marker().exists())
        self.assertEqual((self.move_record()["state"], self.operation_file()["state"]), ("undone", "completed"))
        self.assertEqual(self.info()["layout"], "classic")

    def test_undo_checks_the_old_project_folder_like_start(self):
        self.move()
        self.clear_docker_log()
        (self.project / "docker-compose.yml").chmod(0o666)
        result = self.undo(ok=False)
        self.assertIn("Other users can read or change files in the Fluxer project folder.", result.stderr)
        self.assertIn("Other users can read or change files", self.operation_file()["message"])
        self.assertEqual(self.significant_calls(), [], "Undo changes nothing")
        self.assertEqual(self.move_record()["state"], "moved")
        self.assertEqual(self.container_state()["status"], "running")
        self.assertTrue(self.data.exists())
        (self.project / "docker-compose.yml").chmod(0o644)
        self.undo()
        self.assertEqual(self.classic_running(), sorted(CLASSIC_SERVICES))

    def test_rollback_does_not_start_an_old_project_that_others_can_change(self):
        self.scenario(import_fail=True, open_classic_file="docker-compose.yml")
        result = self.move(ok=False)
        self.assertEqual([event["services"] for event in self.events("classic_up")], [list(CLASSIC_INFRA)],
                         "The rollback does not start the old containers")
        self.assertRegex(result.stdout, rf"{DATED} Move: Other users can read or change files in the Fluxer project folder\.")
        self.assertIn("The old containers did not start again.", self.move_record()["message"])

    def test_undo_reports_old_containers_that_do_not_start(self):
        self.move()
        self.scenario(classic_up_fail="all")
        result = self.undo(ok=False)
        message = ("The old containers did not start within 10 minutes. Check them in the Docker tab, then select "
                   "Start Fluxer.")
        self.assertRegex(result.stdout, rf"{DATED} Undo move: Failed\. {re.escape(message)}\n$")
        record = self.move_record()
        self.assertEqual((record["state"], record["message"]), ("undone", message))
        self.assertEqual(self.info()["layout"], "classic", "The single container no longer has its data")
        self.assertTrue(self.classic_marker().exists())
        self.assertEqual(self.notifications()[-1][3], "Fluxer undo move failed")

    def test_finish_and_undo_need_a_move(self):
        self.failure("move_finish", REQUEST_ID, message="Fluxer runs in the old containers. There is no move to finish.")
        self.failure("move_undo", REQUEST_ID, message="Fluxer runs in the old containers. There is no move to undo.")
        self.assertEqual(self.significant_calls(), [])


if __name__ == "__main__":
    unittest.main()
