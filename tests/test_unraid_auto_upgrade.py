import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_unraid_auto_upgrade.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import SOURCE, TARGET, UnraidUpgradeFixture  # noqa: E402
from container_fixtures import BUNDLED, BUNDLED_IMAGE, ContainerFixture, OLD_RELEASE, TUNNEL_TOKEN  # noqa: E402


AUTO_DOCKER = '''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
if args == ['compose', 'config', '--services'] or (
    args[:2] == ['compose', 'ps'] and '--services' in args and 'running' in args
):
    log_path = Path(os.environ['FAKE_DOCKER_LOG'])
    pulled = log_path.exists() and any('"pull"' in line for line in log_path.read_text().splitlines())
    with log_path.open('a') as log:
        log.write(json.dumps(args) + '\\n')
    variable = 'FAKE_EXPECTED_SERVICES' if args[1] == 'config' else 'FAKE_RUNNING_SERVICES'
    if variable == 'FAKE_RUNNING_SERVICES' and pulled and 'FAKE_RUNNING_AFTER_PULL' in os.environ:
        variable = 'FAKE_RUNNING_AFTER_PULL'
    print(os.environ[variable])
    sys.exit(0)
mock = Path(__file__).with_name('docker-base')
os.execv(mock, [str(mock), *args])
'''


DATED = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} Scheduled upgrade: "


class UnraidAutomaticUpgradeTests(UnraidUpgradeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        mock = self.base / "bin" / "docker"
        mock.rename(mock.with_name("docker-base"))
        self.write_executable(mock, AUTO_DOCKER)
        self.env["FAKE_EXPECTED_SERVICES"] = "api\nseaweedfs-init"
        self.env["FAKE_RUNNING_SERVICES"] = "api"

    def success(self, *args):
        result = self.call(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def auto_info(self):
        return json.loads(self.success("auto_upgrade_info"))

    def enable(self):
        self.success("auto_upgrade_set", "on")
        config = self.auto_info()
        self.assertTrue(config["enabled"])
        self.assertIsNone(config["last_attempt"])

    def assert_no_upgrade(self):
        commands = self.upgrade_commands()
        for operation in ("pull", "stop", "up"):
            self.assertNotIn(operation, commands)
        self.assertIsNone(self.auto_info()["last_attempt"])
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_defaults_to_off_and_rejects_invalid_setting(self):
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": None})
        self.assertNotEqual(self.call("auto_upgrade_set", "yes").returncode, 0)
        self.success("auto_upgrade_run")
        self.assertEqual(self.docker_commands(), [])
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": None})
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_opt_in_applies_supported_release_when_required_services_are_running(self):
        self.enable()
        self.assert_no_upgrade()
        output = self.success("auto_upgrade_run")
        # The log gets a dated result line, not only the upgrade's own output.
        self.assertRegex(output, rf"^{DATED}Starting the upgrade to {TARGET}\.\n")
        self.assertRegex(output, rf"\n{DATED}Completed the upgrade to {TARGET}\.\n$")
        self.assertEqual(self.info()["installed"], TARGET)
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": TARGET})
        self.assert_files(self.backup(), {**self.original, **self.preserved})
        self.assert_files(self.project, {**self.target, **self.preserved})
        runs = self.upgrade_commands().count("up")
        self.success("auto_upgrade_run")
        self.assertEqual(self.upgrade_commands().count("up"), runs)

    def test_scheduled_upgrade_uses_the_block_for_the_installed_release(self):
        other = "2026.1114.195738"
        other_files = {name: self.versioned_contents(name, other) for name in self.original}
        self.write_manifest([*self.manifest_rows(other, other_files), "", *self.manifest_rows()])
        self.enable()
        output = self.success("auto_upgrade_run")
        self.assertRegex(output, rf"\n{DATED}Completed the upgrade to {TARGET}\.\n$")
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": TARGET})
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_no_upgrade_when_plugin_has_stopped_fluxer(self):
        self.enable()
        (self.project / ".unraid-autostart").unlink()
        self.success("auto_upgrade_run")
        self.assert_no_upgrade()

    def test_no_upgrade_when_docker_is_stopped_or_a_required_service_is_missing(self):
        self.enable()
        self.env["FAKE_EXPECTED_SERVICES"] = "api\ngateway\nseaweedfs-init"
        for running in ("", "api"):
            with self.subTest(running=running):
                self.env["FAKE_RUNNING_SERVICES"] = running
                self.success("auto_upgrade_run")
                self.assert_no_upgrade()

    def test_no_upgrade_during_other_maintenance_or_recovery(self):
        with Path(self.env["FLUXER_LOCK_FILE"]).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # With automatic upgrades off, the daily job stays silent.
            self.assertEqual(self.success("auto_upgrade_run"), "")
        self.enable()
        with Path(self.env["FLUXER_LOCK_FILE"]).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            output = self.success("auto_upgrade_run")
        self.assertRegex(output, rf"^{DATED}Skipped\. Another Fluxer operation is in progress\.\n$")
        self.assert_no_upgrade()
        (self.backups / "pending").touch()
        self.success("auto_upgrade_run")
        self.assert_no_upgrade()

    def test_failed_automatic_attempt_is_not_retried_and_manual_upgrade_still_works(self):
        self.enable()
        self.env["FAKE_PULL_FAIL"] = "1"
        result = self.call("auto_upgrade_run")
        self.assertRegex(result.stdout, rf"\n{DATED}Failed\. Cannot download all images for the bundled release\.\n$")
        self.assertEqual(self.info()["state"], "failed")
        self.assertEqual(self.auto_info()["last_attempt"], TARGET)
        self.assertEqual(self.upgrade_commands().count("pull"), 1)
        self.assert_files(self.project, {**self.original, **self.preserved})

        del self.env["FAKE_PULL_FAIL"]
        self.success("auto_upgrade_run")
        self.assertEqual(self.upgrade_commands().count("pull"), 1)
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.success("upgrade", TARGET)
        self.assertEqual(self.info()["installed"], TARGET)

    def test_older_managed_ingress_waits_for_start_without_using_the_attempt(self):
        # A plugin update can bring an ingress file with a new layout. Start installs it.
        older = self.original["compose.ingress.yml"]
        (self.plugin / "managed-ingress.txt").write_text(hashlib.sha256(older).hexdigest() + "\n")
        self.set_target_file("compose.ingress.yml", b"# compose.ingress.yml from the plugin update\n")
        self.enable()
        output = self.success("auto_upgrade_run")
        self.assertIn(f"Scheduled upgrade: Skipped {TARGET}. Select Start Fluxer to update the managed ingress file.\n", output)
        self.assert_no_upgrade()

        self.success("start")
        self.success("auto_upgrade_run")
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": TARGET})
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_restore_turns_off_automatic_upgrades_and_keeps_attempt_history(self):
        control = self.project / "data/postgres-data/global/pg_control"
        control.parent.mkdir()
        control.write_bytes(b"test database control data")
        self.enable()
        self.success("auto_upgrade_run")
        self.assertEqual(self.info()["installed"], TARGET)
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": TARGET})

        self.success("restore", self.backup().parent.name)
        self.assertEqual(self.info()["installed"], SOURCE)
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": TARGET})
        runs = self.upgrade_commands().count("up")
        self.success("auto_upgrade_run")
        self.assertEqual(self.upgrade_commands().count("up"), runs)

    def notifications(self):
        path = self.base / "notify.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def install_notify(self):
        self.write_executable(
            Path(self.env["FLUXER_NOTIFY_SCRIPT"]),
            "#!/usr/bin/env python3\nimport json, os, sys\n"
            f"open({str(self.base / 'notify.log')!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n",
        )

    def test_scheduled_failure_sends_an_alert_and_success_sends_none(self):
        self.install_notify()
        self.enable()
        self.env["FAKE_PULL_FAIL"] = "1"
        self.assertNotEqual(self.call("auto_upgrade_run").returncode, 0)
        alerts = self.notifications()
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        self.assertEqual(alert[alert.index("-i") + 1], "alert")
        self.assertEqual(alert[alert.index("-s") + 1], "Fluxer scheduled upgrade failed")
        self.assertIn("Cannot download all images", alert[alert.index("-d") + 1])

        del self.env["FAKE_PULL_FAIL"]
        self.success("upgrade", TARGET)
        self.assertEqual(len(self.notifications()), 1)
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        self.assertEqual(len(self.notifications()), 1, "Only scheduled failures send an alert")

    def test_pending_token_change_skips_without_using_the_attempt(self):
        self.enable()
        marker = self.project / ".cloudflare-tokens-changed"
        marker.touch()
        output = self.success("auto_upgrade_run")
        self.assertIn(f"Skipped {TARGET}. Select Start Fluxer to apply the saved Cloudflare tokens.", output)
        self.assert_no_upgrade()

        marker.unlink()
        token = self.project / "secrets/cloudflare-dns-token"
        token.write_bytes(b"")
        self.assertIn("Save both Cloudflare tokens.", self.success("auto_upgrade_run"))
        token.write_bytes(b"private-test-dns-token")
        self.assert_no_upgrade()

        self.success("auto_upgrade_run")
        self.assertEqual(self.info()["installed"], TARGET)

    def test_release_that_adds_env_settings_is_skipped(self):
        self.set_target_file(".env.example", b"FLUXER_NEW_SECRET=\n")
        self.enable()
        output = self.success("auto_upgrade_run")
        self.assertIn("FLUXER_NEW_SECRET", output)
        self.assert_no_upgrade()

    def test_project_open_to_other_users_is_skipped_without_using_the_attempt(self):
        self.enable()
        env = self.project / ".env"
        env.chmod(0o644)
        output = self.success("auto_upgrade_run")
        self.assertIn(f"Skipped {TARGET}. Other users can read or change files in the Fluxer project folder.", output)
        self.assert_no_upgrade()

        env.chmod(0o600)
        self.success("auto_upgrade_run")
        self.assertEqual(self.info()["installed"], TARGET)

    def test_stale_recovery_status_without_marker_does_not_block_the_schedule(self):
        self.enable()
        self.backups.mkdir(mode=0o700, exist_ok=True)
        stale = {"state": "failed", "phase": "recovery", "message": "Old restore failure."}
        (self.backups / "restore-status.json").write_text(json.dumps(stale))
        self.success("auto_upgrade_run")
        self.assertEqual(self.info()["installed"], TARGET)

    def test_failed_manual_upgrade_is_not_retried_after_manual_recovery(self):
        self.enable()
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": TARGET})
        del self.env["FAKE_HEALTH_FAIL"]

        self.recover_manually()
        runs = self.upgrade_commands().count("up")
        self.success("auto_upgrade_run")
        self.assertEqual(self.upgrade_commands().count("up"), runs)
        self.assertEqual(self.info()["installed"], SOURCE)
        self.success("upgrade", TARGET)
        self.assertEqual(self.info()["installed"], TARGET)

    def test_scheduled_upgrade_stops_when_fluxer_stops_during_the_download(self):
        # Only the scheduled upgrade checks the services again. A manual upgrade can start a stopped project.
        self.enable()
        self.env["FAKE_RUNNING_AFTER_PULL"] = ""
        result = self.call("auto_upgrade_run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The project stopped while the scheduled upgrade downloaded images.", result.stderr)
        self.assertIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertEqual(self.auto_info()["last_attempt"], TARGET)
        self.assertFalse((self.backups / "pending").exists())
        self.assert_files(self.project, {**self.original, **self.preserved})

        self.success("upgrade", TARGET)
        self.assertEqual(self.info()["installed"], TARGET)


class ContainerAutomaticUpgradeTests(ContainerFixture, unittest.TestCase):
    """The single container keeps its own setting and upgrades to the bundled release once."""

    def setUp(self):
        super().setUp()
        # Fluxer runs an earlier release, as after a plugin update.
        self.setup_instance()
        self.write_compose_env()
        self.success("start")
        self.clear_docker_log()

    def auto_info(self):
        return json.loads(self.success("auto_upgrade_info").stdout)

    def enable(self):
        self.assertEqual(json.loads(self.success("auto_upgrade_set", "on").stdout), {"enabled": True, "last_attempt": None})

    def installed(self):
        return self.info()["release"]["installed"]

    def assert_skipped(self, reason):
        result = self.success("auto_upgrade_run")
        self.assertRegex(result.stdout, rf"^{DATED}Skipped {re.escape(BUNDLED)}. {re.escape(reason)}[^\n]*\n$")
        self.assertEqual(self.events("pull"), [])
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": None}, "A skipped run keeps the attempt")
        self.assertEqual(self.installed(), OLD_RELEASE)

    def test_defaults_to_off_and_keeps_the_setting_in_the_container_folder(self):
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": None})
        self.assertEqual(self.success("auto_upgrade_run").stdout, "")
        self.assertEqual(self.events("pull"), [])
        self.enable()
        path = self.container / ".unraid/auto-upgrade.json"
        self.assertEqual(json.loads(path.read_text()), {"enabled": True, "last_attempt": None})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.project.with_name("fluxer-upgrades").exists(), "The classic setting stays untouched")
        self.assertEqual(self.info()["auto_upgrade"], {"enabled": True, "last_attempt": None})
        self.failure("auto_upgrade_set", "sometimes", message="Use on or off to set automatic upgrades.")
        self.success("auto_upgrade_set", "off")
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": None})
        path.write_text("not json")
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": None})

    def test_enabled_run_upgrades_once_to_the_bundled_release(self):
        self.enable()
        result = self.success("auto_upgrade_run")
        self.assertRegex(result.stdout, rf"^{DATED}Starting the upgrade to {re.escape(BUNDLED)}.\n")
        self.assertRegex(result.stdout, rf"\n{DATED}Completed. Fluxer upgraded to {re.escape(BUNDLED)}.\n$")
        self.assertEqual([event["image"] for event in self.events("pull")][:1], [BUNDLED_IMAGE])
        self.assertEqual(self.installed(), BUNDLED)
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": BUNDLED})
        operation = self.operation_file()
        self.assertEqual((operation["operation"], operation["state"], operation["request_id"]), ("upgrade", "completed", None))
        self.assertEqual(self.notifications(), [])
        self.clear_docker_log()
        self.assertEqual(self.success("auto_upgrade_run").stdout, "", "The installed release is current")
        self.assertEqual(self.events("pull"), [])

    def test_failed_scheduled_upgrade_alerts_once_and_is_not_retried(self):
        self.enable()
        self.scenario(health={BUNDLED_IMAGE: "unhealthy"})
        result = self.call("auto_upgrade_run")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, rf"\n{DATED}Failed. Fluxer {re.escape(BUNDLED)} did not become healthy.")
        self.assertEqual(self.installed(), OLD_RELEASE)
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": BUNDLED})
        alerts = self.notifications()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][alerts[0].index("-s") + 1], "Fluxer scheduled upgrade failed")
        self.clear_docker_log()
        self.assertEqual(self.success("auto_upgrade_run").stdout, "")
        self.assertEqual(self.events("pull"), [])
        self.scenario(health={})
        self.success("release_upgrade", BUNDLED)
        self.assertEqual(self.installed(), BUNDLED, "A manual upgrade still works")

    def test_runs_that_cannot_upgrade_are_skipped_without_using_the_attempt(self):
        self.enable()
        self.success("stop")
        self.clear_docker_log()
        self.assert_skipped("Fluxer is stopped.")
        self.success("start")
        self.clear_docker_log()
        token = self.container / "secrets/cloudflare-tunnel-token"
        token.write_text("")
        self.assert_skipped("Save the Cloudflare Tunnel token before you start Fluxer.")
        token.write_text(TUNNEL_TOKEN)
        (self.container / "fluxer.env").chmod(0o644)
        self.assert_skipped("Other users can read or change files in the Fluxer folder. Fix the permissions in the "
                            "Unraid terminal with this command, then retry: " + self.fix_command())
        (self.container / "fluxer.env").chmod(0o600)
        self.scenario(config_patch={"services": {"fluxer": {"container_name": "chat"}}})
        self.assert_skipped(f"Docker Compose must mount the data folder {self.data} at /var/lib/fluxer")
        self.scenario(config_patch={})
        self.set_container("fluxer", status="exited")
        self.assert_skipped("Fluxer is not running.")

    def fix_command(self):
        result = self.failure("check")
        return result.stderr.split("then retry: ", 1)[1].strip()

    def test_lock_conflict_logs_one_line(self):
        self.enable()
        lock = open(self.env["FLUXER_LOCK_FILE"], "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = self.success("auto_upgrade_run")
        self.assertRegex(result.stdout, rf"^{DATED}Skipped. Another Fluxer operation is in progress.\n$")
        fcntl.flock(lock, fcntl.LOCK_UN)
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": None})

    def test_scheduled_upgrade_stops_when_fluxer_stops_during_the_download(self):
        self.enable()
        self.scenario(stop_after_pull=True)
        result = self.call("auto_upgrade_run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Fluxer stopped while the scheduled upgrade downloaded the images.", result.stderr)
        self.assertEqual(self.events("start"), [])
        self.assertEqual(self.installed(), OLD_RELEASE)
        self.assertFalse((self.container / ".env.previous").exists())
        self.assertEqual(self.auto_info(), {"enabled": True, "last_attempt": BUNDLED})

    def test_moved_layout_uses_the_container_setting_and_a_move_blocks_changes(self):
        self.project.mkdir(parents=True, mode=0o700)
        (self.project / ".env").write_text("FLUXER_DOMAIN=chat.example.com\n")
        self.write_state_file("move.json", {"state": "moved", "moved_at": "2026-12-02T08:00:00Z"})
        self.enable()
        self.assertTrue(json.loads((self.container / ".unraid/auto-upgrade.json").read_text())["enabled"])
        self.success("auto_upgrade_run")
        self.assertEqual(self.installed(), BUNDLED)
        self.write_state_file("move.json", {"state": "running"})
        for args in (("auto_upgrade_info",), ("auto_upgrade_set", "off"), ("auto_upgrade_run",)):
            with self.subTest(action=args[0]):
                self.failure(*args, message="The move stopped before it finished.")
        self.write_state_file("move.json", {"state": "undone"})
        self.assertEqual(self.auto_info(), {"enabled": False, "last_attempt": None}, "Classic reads its own setting")


if __name__ == "__main__":
    unittest.main()
