import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_unraid_upgrade.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import DATED, LIVE_FILES, REPLACED_FILES, SECRETS, SOURCE, TARGET, UnraidUpgradeFixture  # noqa: E402


# The scheduled upgrade runs only while every service runs. Report the one service of the fake project.
SERVICES_DOCKER = """#!/bin/sh
case "$*" in
  'compose config --services'|'compose ps --status running --services') echo api; exit 0 ;;
esac
exec "$(dirname "$0")/docker-base" "$@"
"""


class UnraidUpgradeTests(UnraidUpgradeFixture, unittest.TestCase):
    def test_upgrade_pulls_before_downtime_and_preserves_project_data(self):
        before = self.info()
        self.assertEqual((before["installed"], before["target"]), (SOURCE, TARGET))
        self.assertTrue(before["available"], before)

        request_id = "60a1c1e6db2445d593926980b5228386"
        result = self.call("upgrade", TARGET, request_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = self.upgrade_commands()
        self.assertIn("config", observed)
        self.assertLess(observed.index("config"), observed.index("pull"))
        self.assertLess(observed.index("pull"), observed.index("stop"))
        self.assertLess(observed.index("stop"), observed.index("up"))
        pull = next(command for command in self.docker_commands() if "pull" in command)
        self.assertEqual(pull[pull.index("--policy") + 1], "missing")
        up = next(command for command in self.docker_commands() if "up" in command)
        self.assertEqual(up[up.index("--pull") + 1], "never")
        self.assertIn("--wait", up)

        self.assert_files(self.project, {**self.target, **self.preserved})
        self.assertTrue((self.project / ".unraid-autostart").is_file())
        backup = self.backup()
        self.assert_files(backup, {**self.original, **self.preserved})
        self.assertEqual(stat.S_IMODE(self.backups.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((backup / ".env").stat().st_mode), 0o600)
        self.assertFalse((self.backups / "pending").exists())
        after = self.info()
        self.assertEqual(after["installed"], TARGET)
        self.assertEqual(after["state"], "completed")
        self.assertEqual(after["request_id"], request_id)
        self.assertEqual(Path(after["backup"]), backup)
        self.assertFalse(after["available"])

    def test_edited_compose_or_stale_target_never_stops_the_stack(self):
        candidate = self.project / "docker-compose.yml"
        custom = candidate.read_bytes() + b"# local edits\n"
        candidate.write_bytes(custom)
        status = self.info()
        self.assertFalse(status["available"])
        self.assertIn("docker-compose.yml", status["message"])
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(candidate.read_bytes(), custom)

        candidate.write_bytes(self.original[candidate.name])
        result = self.call("upgrade", SOURCE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bundled release changed", result.stderr)
        self.assert_files(self.project, self.original)
        self.assertEqual(self.upgrade_commands(), [])

    def test_failed_pull_leaves_running_project_intact_and_allows_retry(self):
        self.env["FAKE_PULL_FAIL"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        # The log shows the Docker diagnostic without the token that it repeats.
        self.assertIn("pull diagnostic includes [hidden]\n", result.stdout)
        self.assertRegex(result.stdout, rf"\n{DATED}Upgrade: Failed\. Cannot download all images for the bundled release\.\n$")
        self.assertIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assert_files(self.project, {**self.original, **self.preserved})
        self.assertFalse((self.backups / "pending").exists())
        after = self.info()
        self.assertEqual(after["installed"], SOURCE)
        self.assertEqual(after["state"], "failed")
        self.assertTrue(after["available"], after)

    def test_staged_volume_drift_fails_before_pull_or_stop(self):
        self.env["FAKE_STAGE_VOLUME_DRIFT"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported storage settings", result.stderr)
        self.assertEqual(self.upgrade_commands(), ["config", "config"])
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_external_data_path_requires_manual_upgrade(self):
        env = self.project / ".env"
        external = self.base / "external-data"
        external.mkdir()
        env.write_bytes(env.read_bytes().replace(os.fsencode(self.project / "data"), os.fsencode(external)))
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project data folder", result.stderr)
        self.assert_files(self.project, self.original)
        self.assertNotIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())

    def test_external_symlink_cannot_make_the_backup_incomplete(self):
        external = self.base / "external-tunnel-token"
        external.write_bytes(LIVE_FILES["secrets/cloudflare-tunnel-token"])
        token = self.project / "secrets" / "cloudflare-tunnel-token"
        token.unlink()
        token.symlink_to(external)
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symbolic link", result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assertTrue(token.is_symlink())
        self.assertEqual(external.read_bytes(), LIVE_FILES["secrets/cloudflare-tunnel-token"])

    def test_existing_container_custom_compose_list_requires_manual_upgrade(self):
        self.env["FAKE_COMPOSE_FILES"] += ":compose.custom.yml"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_failed_backup_allows_manual_start_of_original_release(self):
        self.env["FAKE_BACKUP_FAIL"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assert_files(self.project, {**self.original, **self.preserved})
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(self.info()["installed"], SOURCE)
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertIn("up", self.upgrade_commands())

    def test_failed_target_health_keeps_the_backup_and_blocks_start(self):
        self.env["FAKE_HEALTH_FAIL"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assert_files(self.backup(), {**self.original, **self.preserved})
        self.assertEqual((self.project / "UPSTREAM.json").read_bytes(), self.original["UPSTREAM.json"])
        self.assertTrue((self.backups / "pending").exists())
        status = self.info()
        self.assertFalse(status["available"])
        self.assertEqual(status["phase"], "recovery")
        self.assertNotIn("may still run", status["message"])
        marker = json.loads((self.backups / "pending").read_text())
        self.assertEqual(marker["operation"], "upgrade")
        self.assertEqual(self.upgrade_commands()[-3:], ["stop", "up", "stop"])
        start = self.call("start")
        self.assertNotEqual(start.returncode, 0)
        self.assertIn("An upgrade needs recovery.", start.stderr)
        self.call("autostart")
        self.assertEqual(self.upgrade_commands().count("up"), 1)

    def test_manual_upgrade_writes_dated_start_and_end_lines_to_the_log(self):
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        source, target = re.escape(SOURCE), re.escape(TARGET)
        self.assertRegex(result.stdout, rf"^{DATED}Upgrade: Started\. Upgrading Fluxer {source} to {target}\.\n")
        self.assertRegex(result.stdout, rf"\n{DATED}Upgrade: Completed\. Upgraded Fluxer {source} to {target}\.\n$")
        self.assertNotIn("Scheduled upgrade", result.stdout)

        # A refused upgrade also gets a dated result line.
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, rf"^{DATED}Upgrade: Started\. Upgrading Fluxer {target} to {target}\.\n")
        self.assertRegex(
            result.stdout, rf"\n{DATED}Upgrade: Failed\. The installed release is outside this upgrade path\. Use the manual upgrade guide\.\n$")

    def test_upgrade_refused_before_it_saves_a_status_writes_a_failure_line(self):
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        status = (self.backups / "status.json").read_bytes()
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, rf"^{DATED}Upgrade: Started\. Upgrading Fluxer {re.escape(SOURCE)} to {re.escape(TARGET)}\.\n")
        self.assertRegex(
            result.stdout, rf"\n{DATED}Upgrade: Failed\. An upgrade needs recovery\. See the upgrade status before you start Fluxer\.\n$")
        self.assertEqual((self.backups / "status.json").read_bytes(), status, "The recovery status stays as it was")

    def test_docker_output_reaches_the_log_without_secret_values(self):
        self.env["FAKE_COMPOSE_ECHO"] = "compose echoed " + " ".join(SECRETS)
        hidden = "compose echoed [hidden] [hidden] [hidden]\n"
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Config writes only its errors, and pull, stop and up write both outputs.
        self.assertEqual(result.stdout.count(hidden), 8, result.stdout)
        self.assertNotIn("compose echoed", result.stderr)
        self.assert_no_secrets(result.stdout, self.backups / "status.json", json.dumps(self.info()))

        # A failed start keeps the Docker output in the log and the controller messages in the status.
        for name in REPLACED_FILES:
            (self.project / name).write_bytes(self.original[name])
        self.env["FAKE_HEALTH_FAIL"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(hidden, result.stdout)
        self.assertIn("service failed its health check\n", result.stdout)
        status = json.loads((self.backups / "status.json").read_text())
        self.assertEqual(status["phase"], "recovery")
        self.assertNotIn("compose echoed", status["message"])
        self.assert_no_secrets(result.stdout, self.backups / "status.json", json.dumps(self.info()))

    def test_scheduled_upgrade_logs_docker_output_without_secret_values(self):
        docker = self.base / "bin" / "docker"
        docker.rename(docker.with_name("docker-base"))
        self.write_executable(docker, SERVICES_DOCKER)
        self.assertEqual(self.call("auto_upgrade_set", "on").returncode, 0)
        self.env["FAKE_COMPOSE_ECHO"] = "compose echoed " + " ".join(SECRETS)
        self.env["FAKE_HEALTH_FAIL"] = "1"
        result = self.call("auto_upgrade_run")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, rf"^{DATED}Scheduled upgrade: Starting the upgrade to {re.escape(TARGET)}\.\n")
        self.assertIn("compose echoed [hidden] [hidden] [hidden]\n", result.stdout)
        self.assertIn("service failed its health check\n", result.stdout)
        self.assertRegex(result.stdout, rf"\n{DATED}Scheduled upgrade: Failed\. The new release did not start [^\n]+\n$")
        self.assertNotRegex(result.stdout, r" Upgrade: ")
        self.assert_no_secrets(result.stdout, self.backups / "status.json", json.dumps(self.info()))

    def image_removals(self):
        return [command[3:] for command in self.docker_commands() if command[:3] == ["image", "rm", "--"]]

    def test_successful_upgrade_removes_only_the_previous_release_images(self):
        self.env["FAKE_STAGE_IMAGE"] = "fluxer/mock:next"
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = self.docker_commands()
        self.assertEqual(self.image_removals(), [["fluxer/mock"]])
        removal = commands.index(["image", "rm", "--", "fluxer/mock"])
        self.assertLess(max(index for index, command in enumerate(commands) if "up" in command), removal)
        self.assertEqual(self.info()["state"], "completed")
        self.assertFalse((self.backups / "pending").exists())

    def test_image_removal_errors_do_not_fail_the_upgrade(self):
        self.env["FAKE_STAGE_IMAGE"] = "fluxer/mock:next"
        self.env["FAKE_IMAGE_RM_FAIL"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.image_removals(), [["fluxer/mock"]])
        self.assertEqual(self.info()["state"], "completed")
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_failed_or_unchanged_upgrade_keeps_the_images(self):
        self.env["FAKE_STAGE_IMAGE"] = "fluxer/mock:next"
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        self.assertEqual(self.image_removals(), [])

        self.recover_manually()
        del self.env["FAKE_HEALTH_FAIL"], self.env["FAKE_STAGE_IMAGE"]
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.image_removals(), [], "The new release still uses the same images")

    def test_containers_left_running_after_a_health_failure_are_reported(self):
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.env["FAKE_RUNNING_AFTER_UP"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        status = self.info()
        self.assertEqual(status["phase"], "recovery")
        self.assertTrue(status["message"].startswith("The new release did not start"), status["message"])
        self.assertIn("Some Fluxer containers may still run. Stop them in the Docker tab.", status["message"])

    def test_check_failure_reason_is_saved_in_the_upgrade_status(self):
        ip = self.base / "bin" / "ip"
        original_ip = ip.read_text()
        self.write_executable(ip, "#!/bin/sh\necho '2: br0 inet 192.168.1.20/24 scope global br0'\n")
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The saved LAN address must belong to this NAS.", result.stderr)
        status = self.info()
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["message"], "The saved LAN address must belong to this NAS.")

        self.write_executable(ip, original_ip)
        self.env["FAKE_PROJECT_OWNER"] = str(self.base / "unrelated-project")
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        self.assertIn("Another Fluxer Compose project exists.", self.info()["message"])
        self.assertNotIn("stop", self.upgrade_commands())
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_stale_running_status_with_pending_marker_requires_recovery(self):
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        status_file = self.backups / "status.json"
        interrupted = json.loads(status_file.read_text())
        interrupted["state"] = "running"
        status_file.write_text(json.dumps(interrupted))

        status = self.info()
        self.assertEqual(status["state"], "interrupted")
        self.assertFalse(status["available"])
        self.assertNotEqual(self.call("start").returncode, 0)

    def test_upgrade_uses_long_timeouts_and_flushes_all_file_systems(self):
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        stop = next(command for command in self.docker_commands() if "stop" in command)
        self.assertEqual(stop[stop.index("--timeout") + 1], "60")
        up = next(command for command in self.docker_commands() if "up" in command)
        self.assertEqual(up[up.index("--wait-timeout") + 1], "600")
        calls = self.sync_calls()
        self.assertGreaterEqual(len(calls), 4)
        self.assertEqual(set(calls), {"0"}, "sync -f does not reach the disks behind /mnt/user")

    def test_kill_during_backup_copy_allows_start_of_original_release(self):
        self.env["FAKE_BACKUP_KILL"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, -9)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assert_files(self.project, {**self.original, **self.preserved})
        self.assertEqual(len(list(self.backups.glob(".backup-*"))), 1)
        status = self.info()
        self.assertEqual(status["state"], "failed")
        self.assertNotEqual(status["phase"], "recovery")
        self.assertTrue(status["available"], status)
        self.assertIn("Select Start Fluxer", status["message"])

        autostart = self.call("autostart")
        self.assertEqual(autostart.returncode, 0, autostart.stderr)
        self.assertIn("up", self.upgrade_commands())
        del self.env["FAKE_BACKUP_KILL"]
        retry = self.call("upgrade", TARGET)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(list(self.backups.glob(".backup-*")), [], "The partial copy should be removed")
        self.assert_files(self.backup(), {**self.original, **self.preserved})

    def test_container_still_running_after_stop_blocks_backup_and_allows_start(self):
        self.env["FAKE_STILL_RUNNING"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Some Fluxer containers still run.", result.stderr)
        self.assertNotIn("up", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(list(self.backups.glob("*backup-*")), [])
        status = self.info()
        self.assertNotEqual(status["phase"], "recovery")
        self.assertIn("Select Start Fluxer", status["message"])
        del self.env["FAKE_STILL_RUNNING"]
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)

    def test_manual_recovery_clears_upgrade_recovery_status(self):
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        self.assertEqual(self.info()["phase"], "recovery")
        del self.env["FAKE_HEALTH_FAIL"]

        self.recover_manually()
        status = self.info()
        self.assertIsNone(status["phase"])
        self.assertEqual(status["state"], "failed")
        self.assertTrue(status["available"], status)
        self.assertNotIn("Restore the matching backup", status["message"])
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)

    def test_insufficient_space_fails_before_downtime(self):
        self.env["FAKE_FREE_KIB"] = str(2 * 1024 * 1024)
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The local backup needs about 3 GiB of free space. Only 2 GiB is free.", result.stderr)
        self.assertIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(list(self.backups.glob(".backup-*")), [])
        self.assert_files(self.project, {**self.original, **self.preserved})
        status = self.info()
        self.assertEqual(status["state"], "failed")
        self.assertIn("free space", status["message"])

    def test_free_space_check_uses_the_pool_behind_a_user_share(self):
        mount = self.base / "mnt"
        self.relocate_appdata(mount / "user" / "appdata")
        (mount / "cache" / "appdata" / "fluxer-upgrades").mkdir(parents=True)
        (mount / "disks" / "appdata" / "fluxer-upgrades").mkdir(parents=True)
        self.env["FLUXER_MOUNT_ROOT"] = str(mount)
        self.env["FAKE_FREE_PATH"] = "/mnt/cache/"
        self.env["FAKE_FREE_KIB"] = "1024"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Only 0 GiB is free.", result.stderr)
        self.assertNotIn("stop", self.upgrade_commands())

        self.env["FAKE_FREE_PATH"] = "/mnt/disks/"
        retry = self.call("upgrade", TARGET)
        self.assertEqual(retry.returncode, 0, retry.stderr)

    def test_upgrade_refuses_release_that_adds_env_settings(self):
        self.set_target_file(".env.example", b"FLUXER_DOMAIN=\nFLUXER_NEW_SECRET=\n# FLUXER_OPTIONAL=\n")
        status = self.info()
        self.assertFalse(status["available"])
        self.assertEqual(status["state"], "unavailable")
        self.assertIn("FLUXER_NEW_SECRET", status["message"])
        self.assertNotIn("FLUXER_DOMAIN", status["message"])
        self.assertNotIn("FLUXER_OPTIONAL", status["message"])
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manual upgrade guide", result.stderr)
        self.assertNotIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assert_files(self.project, {**self.original, **self.preserved})

        env = self.project / ".env"
        env.write_bytes(env.read_bytes() + b"FLUXER_NEW_SECRET='private-test-database-key'\n")
        self.assertTrue(self.info()["available"])

    def test_upgrade_refuses_unsafe_project_permissions_before_stopping(self):
        caddyfile = self.project / "Caddyfile"
        caddyfile.chmod(0o666)
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Other users can read or change files in the Fluxer project folder.", result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(list(self.backups.glob("*backup-*")), [])
        # Settings does not offer the upgrade until the permissions are fixed.
        status = self.info()
        self.assertFalse(status["available"])
        self.assertEqual(status["state"], "unavailable")
        self.assertIn("find .env secrets ! -type l -exec chmod go-rwx {} \\;", status["message"])
        self.assert_files(self.project, {**self.original, **self.preserved})

        caddyfile.chmod(0o600)
        self.assertTrue(self.info()["available"])
        token = self.project / "secrets/cloudflare-dns-token"
        self.env["FAKE_STOP_CHMOD"] = str(token)
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Other users can read or change files in the Fluxer project folder.", result.stderr)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(list(self.backups.glob("*backup-*")), [], "No backup copies a project that other users can read")
        self.assertFalse(self.info()["available"])
        token.chmod(0o600)
        status = self.info()
        self.assertEqual(status["state"], "failed")
        self.assertNotEqual(status["phase"], "recovery")
        self.assertIn("Select Start Fluxer", status["message"])
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_upgrade_accepts_symlinked_appdata_parent(self):
        self.relocate_appdata(self.base / "pool" / "appdata", self.base / "user" / "appdata")
        self.assertTrue(self.info()["available"])
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.canonical, {**self.target, **self.preserved})
        self.assert_files(self.backup(), {**self.original, **self.preserved})

        config = json.loads(self.config_file.read_text())
        config["volumes"]["postgres-data"]["driver_opts"]["device"] = str(self.base / "other" / "postgres-data")
        self.config_file.write_text(json.dumps(config))
        (self.project / "UPSTREAM.json").write_bytes(self.original["UPSTREAM.json"])
        for name in REPLACED_FILES:
            (self.project / name).write_bytes(self.original[name])
        self.docker_log.unlink()
        rejected = self.call("upgrade", TARGET)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("unsupported storage settings", rejected.stderr)
        self.assertNotIn("stop", self.upgrade_commands())

    def test_start_updates_the_managed_ingress_before_the_upgrade(self):
        # A plugin update can change compose.ingress.yml. Start then replaces the source release's file.
        source_ingress = self.original["compose.ingress.yml"]
        (self.plugin / "managed-ingress.txt").write_text(hashlib.sha256(source_ingress).hexdigest() + "\n")
        self.set_target_file("compose.ingress.yml", b"# compose.ingress.yml from the plugin update\n")
        # The new file can change the Compose layout, so Settings asks for Start first.
        status = self.info()
        self.assertFalse(status["available"])
        self.assertEqual(status["state"], "unavailable")
        self.assertEqual(status["message"], "Select Start Fluxer to update the managed ingress file before you upgrade.")
        result = self.call("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.project / "compose.ingress.yml").read_bytes(), self.target["compose.ingress.yml"])
        status = self.info()
        self.assertTrue(status["available"], status)
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_older_managed_ingress_file_waits_for_start_before_the_upgrade(self):
        # A project that has not started since a plugin update can keep an older managed ingress file.
        ingress = self.project / "compose.ingress.yml"
        older = b"# compose.ingress.yml from an earlier plugin release\n"
        ingress.write_bytes(older)
        status = self.info()
        self.assertFalse(status["available"])
        self.assertIn("compose.ingress.yml differs from the supported source release", status["message"])
        (self.plugin / "managed-ingress.txt").write_text(f"# Earlier releases\n{hashlib.sha256(older).hexdigest()}\n")
        status = self.info()
        self.assertFalse(status["available"])
        self.assertEqual(status["state"], "unavailable")
        self.assertEqual(status["message"], "Select Start Fluxer to update the managed ingress file before you upgrade.")
        self.assertEqual(json.loads(self.call("auto_upgrade_info").stdout)["last_attempt"], None)
        result = self.call("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ingress.read_bytes(), self.target["compose.ingress.yml"])
        status = self.info()
        self.assertEqual((status["available"], status["state"]), (True, "ready"), status)
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_new_ingress_layout_asks_for_start_before_the_upgrade(self):
        older = b"# compose.ingress.yml from an earlier plugin release\n"
        (self.project / "compose.ingress.yml").write_bytes(older)
        (self.plugin / "managed-ingress.txt").write_text(hashlib.sha256(older).hexdigest() + "\n")
        self.env["FAKE_STAGE_LAYOUT_DRIFT"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Select Start Fluxer to update the managed ingress file before you upgrade.", result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assert_files(self.project, {**self.original, **self.preserved, "compose.ingress.yml": older})

        (self.project / "compose.ingress.yml").write_bytes(self.target["compose.ingress.yml"])
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changes the Compose layout", result.stderr)
        self.assertNotIn("stop", self.upgrade_commands())

    def assert_original_release_can_start(self):
        """The upgrade stopped before it changed the project, so Start resumes the original release."""
        self.assertFalse((self.backups / "pending").exists())
        status = self.info()
        self.assertEqual(status["state"], "failed")
        self.assertNotEqual(status["phase"], "recovery")
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)

    def test_settings_changed_during_the_download_stop_the_upgrade(self):
        # The backup must hold the settings that the checks approved.
        self.env["FAKE_PULL_TOUCH_ENV"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The instance settings changed during preflight. Retry the upgrade.", result.stderr)
        self.assertIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertEqual(list(self.backups.glob("*backup-*")), [])
        self.assert_files(self.project, {**self.original, **LIVE_FILES})
        self.assert_original_release_can_start()

    def test_upgrade_never_uses_a_folder_swapped_in_after_the_checks(self):
        # Another user who can write to appdata swaps in a copy while the images download.
        evil = self.base / "appdata" / "evil"
        shutil.copytree(self.project, evil, symlinks=True)
        self.env["FAKE_PULL_SWAP"] = str(evil)
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The Fluxer project folder was moved or replaced during this operation.", result.stderr)
        self.assertIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(list(self.backups.glob("*backup-*")), [])
        self.assert_files(self.base / "appdata" / "fluxer-real", {**self.original, **self.preserved})
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_upgrade_asks_to_apply_saved_cloudflare_tokens_first(self):
        # The proxy containers must use the saved tokens before the backup records them.
        marker = self.project / ".cloudflare-tokens-changed"
        marker.touch()
        message = "Select Start Fluxer to apply the saved Cloudflare tokens before you upgrade."
        status = self.info()
        self.assertEqual((status["available"], status["state"], status["message"]), (False, "unavailable", message))
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assertTrue(marker.exists())
        self.assert_files(self.project, {**self.original, **self.preserved})

        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertFalse(marker.exists())
        self.assertTrue(self.info()["available"])
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_incomplete_or_duplicate_manifest_rows_disable_the_upgrade(self):
        rows = self.manifest_rows()
        for name, broken in (("missing row", rows[:-1]), ("duplicate row", [*rows[:-1], rows[1]])):
            with self.subTest(manifest=name):
                self.write_manifest(broken)
                status = self.info()
                self.assertFalse(status["available"])
                self.assertEqual(status["state"], "unavailable")
                self.assertIn("There is no supported automatic upgrade for this project.", status["message"])
                result = self.call("upgrade", TARGET)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("The plugin does not have a valid upgrade manifest.", result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assert_files(self.project, {**self.original, **self.preserved})
        self.write_manifest()
        self.assertTrue(self.info()["available"])

    def test_upgrade_uses_the_manifest_block_for_the_installed_release(self):
        other = "2026.1114.195738"
        other_files = {name: self.versioned_contents(name, other) for name in self.original}
        rows = [*self.manifest_rows(other, other_files), "", *self.manifest_rows()]
        self.write_manifest(rows)
        status = self.info()
        self.assertEqual((status["installed"], status["state"], status["available"]), (SOURCE, "ready", True), status)
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.project, {**self.target, **self.preserved})
        self.assert_files(self.backup(), {**self.original, **self.preserved})

    def test_release_without_a_manifest_block_cannot_upgrade(self):
        other = "2026.1114.195738"
        other_files = {name: self.versioned_contents(name, other) for name in self.original}
        self.write_manifest(self.manifest_rows(other, other_files))
        status = self.info()
        self.assertEqual((status["state"], status["available"]), ("unavailable", False), status)
        self.assertIn("There is no supported automatic upgrade for this project.", status["message"])
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The installed release is outside this upgrade path.", result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assert_files(self.project, {**self.original, **self.preserved})

    def test_manifest_compares_release_times_as_numbers(self):
        rows = self.manifest_rows()
        # As text, 2026.1124.195738 sorts before the target 2026.1124.80040, but its time is later.
        for name, broken in (
            ("later time", [f"2026.1124.195738\t{TARGET}", *rows[1:]]),
            ("second block with another target", [*rows, "", f"2026.1114.195738\t2026.1201.184727", *rows[1:]]),
            ("second block missing a row", [*rows, "", f"2026.1114.195738\t{TARGET}", *rows[1:-1]]),
            ("same source twice", [*rows, "", *rows]),
        ):
            with self.subTest(manifest=name):
                self.write_manifest(broken)
                status = self.info()
                self.assertEqual((status["state"], status["available"]), ("unavailable", False), status)
        self.write_manifest()
        self.assertTrue(self.info()["available"])

    def test_selinux_relabel_option_is_not_a_layout_change(self):
        config = self.compose_config()
        config["services"]["api"]["volumes"] = [
            {"type": "bind", "source": str(self.canonical / "data/traefik-acme"), "target": "/acme", "bind": {}},
            {"type": "bind", "source": str(self.project / "Caddyfile"), "target": "/etc/caddy/Caddyfile"},
        ]
        self.config_file.write_text(json.dumps(config))
        self.env["FAKE_STAGE_SELINUX"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_power_loss_while_the_new_release_starts_requires_recovery(self):
        self.env["FAKE_KILL_AT_UP"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, -9)
        del self.env["FAKE_KILL_AT_UP"]
        self.assertEqual(json.loads((self.backups / "pending").read_text())["operation"], "upgrade")
        self.assert_files(self.backup(), {**self.original, **self.preserved})
        self.assertEqual((self.project / "docker-compose.yml").read_bytes(), self.target["docker-compose.yml"])
        self.assertEqual((self.project / "UPSTREAM.json").read_bytes(), self.original["UPSTREAM.json"])
        status = self.info()
        self.assertEqual((status["state"], status["phase"]), ("interrupted", "recovery"))
        self.assertFalse(status["available"])
        self.assertIn("follow the recovery guide", status["message"])

        start = self.call("start")
        self.assertNotEqual(start.returncode, 0)
        self.assertIn("An upgrade needs recovery.", start.stderr)
        self.assertNotEqual(self.call("autostart").returncode, 0)
        self.assertEqual(self.upgrade_commands().count("up"), 1)

        self.recover_manually()
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)


if __name__ == "__main__":
    unittest.main()
