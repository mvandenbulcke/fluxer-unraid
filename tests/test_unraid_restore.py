from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_unraid_restore.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import DATED, MANAGED_FILES, SECRETS, SOURCE, TARGET, UnraidUpgradeFixture  # noqa: E402


OLDER = "backup-Abc123"
NEWER = "backup-Xyz789"
OLD_TIME = 1793721600
NEW_TIME = 1794672000
REQUEST_ID = "72a1c1e6db2445d593926980b5228386"
USER_DATA = "data/postgres-data/messages.test"
POST_BACKUP_UPLOAD = "data/seaweedfs-data/new-upload.test"
POSTGRES_CONTROL = "data/postgres-data/global/pg_control"

RESTORE_DOCKER = '''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import signal
import sys

args = sys.argv[1:]
online = Path(os.environ['FAKE_PROJECT_ONLINE'])
log_path = Path(os.environ['FAKE_DOCKER_LOG'])
running_check = args and args[0] == 'ps' and '-a' not in args
stop = args and 'stop' in args
start = args and 'up' in args
stop_fails = stop and os.environ.get('FAKE_STOP_FAIL_AFTER_UP') == '1' and log_path.exists() and any(
    '"up"' in line for line in log_path.read_text().splitlines())
if stop and not stop_fails:
    online.unlink(missing_ok=True)
if start:
    online.touch()
    if '--force-recreate' in args and os.environ.get('FAKE_RESTORE_WRITE') == '1':
        messages = Path(os.environ['FLUXER_PROJECT_DIR']) / 'data/postgres-data/messages.test'
        with messages.open('ab') as active_data:
            active_data.write(b'\\nrestored DB boot record')
if running_check or (stop and args[0] == 'stop') or (
    start and '--wait' in args and os.environ.get('FAKE_KILL_RESTORE') == '1'
) or ('config' in args and os.environ.get('FAKE_RESTORE_CONFIG_FAIL') == '1'):
    with Path(os.environ['FAKE_DOCKER_LOG']).open('a') as log:
        log.write(json.dumps(args) + '\\n')
    if running_check:
        if online.exists():
            identity = '0123456789ab'
            if 'com.docker.compose.project.working_dir' in args[-1]:
                owner = os.environ.get('FAKE_RUNNING_OWNER', os.environ['FLUXER_PROJECT_DIR'])
                identity += '|' + owner
            print(identity)
        sys.exit(0)
    if stop and os.environ.get('FAKE_KILL_AT_STOP') == '1':
        os.closerange(3, 256)
        os.kill(int(os.environ['FAKE_KILL_PID']), signal.SIGKILL)
        sys.exit(1)
    if stop_fails:
        sys.exit(1)
    if stop:
        sys.exit(0)
    if start:
        os.kill(int(os.environ['FAKE_KILL_PID']), signal.SIGKILL)
        sys.exit(1)
    print('configuration diagnostic includes private-test-database-key', file=sys.stderr)
    sys.exit(1)
mock = Path(__file__).with_name('docker-base')
os.execv(mock, [str(mock), *args])
'''

RESTORE_MV = '''#!/usr/bin/env python3
import os
from pathlib import Path
import signal
import sys

args = sys.argv[1:]
real_mv = os.environ['REAL_MV']
fault = os.environ.get('FAKE_RENAME_FAULT')
if args == ['--help'] and os.environ.get('FAKE_NO_NOCOPY') == '1':
    # Older coreutils have no --no-copy. The restore then renames folders with PHP.
    print('Usage: mv [OPTION]... SOURCE DEST')
    sys.exit(0)
if fault:
    if args == ['--help']:
        print('--no-copy')
        sys.exit(0)
    if len(args) >= 2 and Path(args[-2]).is_dir():
        source, destination = map(Path, args[-2:])
        live = Path(os.environ['FLUXER_PROJECT_DIR'])
        if fault == 'failed_staged_move' and destination == live and source.parent.name.startswith('.restore-stage-'):
            sys.exit(1)
        os.rename(source, destination)
        if fault == 'interrupted_after_displace' and source == live:
            os.kill(int(os.environ['FAKE_KILL_PID']), signal.SIGKILL)
            sys.exit(1)
        sys.exit(0)
os.execv(real_mv, [real_mv, *args])
'''

RESTORE_PHP = '''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
with Path(os.environ['FAKE_PHP_LOG']).open('a') as log:
    log.write(' '.join(args[-2:]) + '\\n')
if os.environ.get('FAKE_RENAME_FAULT') == 'failed_staged_move' and len(args) >= 2:
    source, destination = map(Path, args[-2:])
    if destination == Path(os.environ['FLUXER_PROJECT_DIR']) and source.parent.name.startswith('.restore-stage-'):
        sys.exit(1)
os.execv(os.environ['REAL_PHP'], [os.environ['REAL_PHP'], *args])
'''


class UnraidRestoreTests(UnraidUpgradeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.preserved[POSTGRES_CONTROL] = b"synthetic database control data"
        control_path = self.project / POSTGRES_CONTROL
        control_path.parent.mkdir(mode=0o700)
        control_path.write_bytes(self.preserved[POSTGRES_CONTROL])
        control_path.chmod(0o600)
        mock = self.base / "bin" / "docker"
        mock.rename(mock.with_name("docker-base"))
        self.write_executable(mock, RESTORE_DOCKER)
        real_mv = shutil.which("mv")
        self.assertIsNotNone(real_mv)
        self.env["REAL_MV"] = real_mv
        self.write_executable(mock.with_name("mv"), RESTORE_MV)
        real_php = shutil.which("php")
        if real_php is not None:
            self.env["REAL_PHP"] = real_php
            self.env["FAKE_PHP_LOG"] = str(self.base / "php.log")
            self.write_executable(mock.with_name("php"), RESTORE_PHP)
        self.write_executable(
            mock.with_name("mountpoint"),
            '#!/bin/sh\nfor path; do :; done\n[ -n "$FAKE_MOUNTPOINT" ] && [ "$path" = "$FAKE_MOUNTPOINT" ]\n',
        )
        online = self.base / "online"
        online.touch()
        self.env["FAKE_PROJECT_ONLINE"] = str(online)

    def install_fixture(self, release, messages):
        for name in MANAGED_FILES:
            (self.project / name).write_bytes(self.versioned_contents(name, release))
        (self.project / USER_DATA).write_bytes(messages)

    def make_backup(self, backup_id, timestamp):
        self.backups.mkdir(mode=0o700, exist_ok=True)
        folder = self.backups / backup_id
        folder.mkdir(mode=0o700)
        project_copy = folder / "project"
        shutil.copytree(self.project, project_copy)
        os.utime(project_copy, (timestamp, timestamp))
        os.utime(folder, (timestamp, timestamp))
        return project_copy

    def active_and_old_backup(self):
        self.install_fixture(SOURCE, b"two old messages")
        backup = self.make_backup(OLDER, OLD_TIME)
        self.install_fixture(TARGET, b"two old messages and a new message")
        (self.project / POST_BACKUP_UPLOAD).write_bytes(b"upload after the backup")
        return backup

    @staticmethod
    def files_under(directory):
        return {
            path.relative_to(directory).as_posix(): path.read_bytes()
            for path in directory.rglob("*") if path.is_file()
        }

    def restore_info(self):
        result = self.call("restore_info")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def restore(self, backup_id=OLDER):
        return self.call("restore", backup_id, REQUEST_ID)

    def marker(self):
        return json.loads((self.backups / "pending").read_text())

    def preserved_projects(self):
        return {Path(project["path"]): project for project in self.restore_info()["preserved_projects"]}

    def use_nas_address(self, address):
        """Give the live project and the NAS a new LAN address. Returns the previous address."""
        env = self.project / ".env"
        previous = re.search(rb"^FLUXER_NAS_IP='([^']+)'$", env.read_bytes(), re.M).group(1)
        env.write_bytes(env.read_bytes().replace(previous, address.encode()))
        self.write_executable(self.base / "bin" / "ip", f"#!/bin/sh\necho '2: br0 inet {address}/24 scope global br0'\n")
        return previous.decode()

    def test_list_legacy_backups_newest_first_with_release_and_time(self):
        self.install_fixture(SOURCE, b"old messages")
        self.make_backup(OLDER, OLD_TIME)
        self.install_fixture(TARGET, b"newer messages")
        self.make_backup(NEWER, NEW_TIME)
        incomplete = self.make_backup("backup-Bad123", NEW_TIME)
        (incomplete / POSTGRES_CONTROL).unlink()

        entries = self.restore_info()["backups"]
        self.assertEqual([entry["id"] for entry in entries], [NEWER, OLDER])
        self.assertEqual([entry["release"] for entry in entries], [TARGET, SOURCE])
        times = [datetime.fromisoformat(entry["created_at"]).astimezone(timezone.utc) for entry in entries]
        self.assertEqual(times, [datetime.fromtimestamp(value, timezone.utc) for value in (NEW_TIME, OLD_TIME)])
        self.assertEqual(self.docker_commands(), [])

    def test_restores_old_selection_and_preserves_current_project(self):
        old_backup = self.active_and_old_backup()
        new_backup = self.make_backup(NEWER, NEW_TIME)
        current_env = self.project / ".env"
        current_env.write_bytes(current_env.read_bytes().replace(b"203.0.113.1", b"203.0.113.2"))
        (self.project / "secrets/cloudflare-dns-token").write_bytes(b"rotated test token")
        old_files = self.files_under(old_backup)
        newer_files = self.files_under(new_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_RESTORE_WRITE"] = "1"

        result = self.restore(OLDER)
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = self.upgrade_commands()
        self.assertLess(observed.index("config"), observed.index("pull"))
        self.assertLess(observed.index("pull"), observed.index("stop"))
        self.assertLess(observed.index("stop"), observed.index("up"))
        pull = next(command for command in self.docker_commands() if "pull" in command)
        self.assertEqual(pull[pull.index("--project-directory") + 1], str(self.project))
        self.assertNotEqual(Path(pull[pull.index("--env-file") + 1]), current_env)
        self.assertEqual(pull[pull.index("--policy") + 1], "missing")
        up = next(command for command in self.docker_commands() if "up" in command)
        self.assertEqual(up[up.index("--pull") + 1], "never")
        self.assertEqual(up[up.index("--wait-timeout") + 1], "600")
        self.assertIn("--force-recreate", up)
        stop = next(command for command in self.docker_commands() if command[0] == "stop")
        self.assertEqual(stop[:3], ["stop", "--time", "60"])
        self.assertEqual(set(self.sync_calls()), {"0"})

        expected_active = {**old_files, USER_DATA: b"two old messages\nrestored DB boot record"}
        self.assert_files(self.project, expected_active)
        self.assertFalse((self.project / POST_BACKUP_UPLOAD).exists())
        self.assertEqual(self.files_under(old_backup), old_files)
        self.assertEqual(self.files_under(new_backup), newer_files)
        state = self.restore_info()
        self.assertEqual(self.info()["installed"], SOURCE)
        self.assertEqual(state["state"], "completed")
        self.assertEqual(state["request_id"], REQUEST_ID)
        self.assertEqual(state["selected_id"], OLDER)
        saved_current = Path(state["preserved"])
        self.assertEqual(self.files_under(saved_current), current_files)
        self.assertEqual(stat.S_IMODE(saved_current.parent.stat().st_mode), 0o700)
        self.assertFalse((self.backups / "pending").exists())

    def test_restore_writes_dated_start_and_end_lines_to_the_log(self):
        self.active_and_old_backup()
        source = re.escape(SOURCE)
        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, rf"^{DATED}Restore: Started\. Restoring the backup {OLDER} with Fluxer {source}\.\n")
        self.assertRegex(result.stdout, rf"\n{DATED}Restore: Completed\. Restored the backup {OLDER} with Fluxer {source}\.\n$")

        self.env["FAKE_HEALTH_FAIL"] = "1"
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, rf"^{DATED}Restore: Started\. Restoring the backup {OLDER} with Fluxer {source}\.\n")
        self.assertRegex(result.stdout, rf"\n{DATED}Restore: Failed\. The restored release did not start and pass its container health "
                         r"checks\. Check the preserved project and retry with a complete backup\.\n$")
        # The status holds the same message without the date.
        self.assertTrue(self.restore_info()["message"].startswith("The restored release did not start"))

    def test_restore_refused_before_it_saves_a_status_writes_a_failure_line(self):
        self.active_and_old_backup()
        self.backups.chmod(0o755)
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, rf"^{DATED}Restore: Started\. Restoring the backup {OLDER} with Fluxer {re.escape(SOURCE)}\.\n")
        self.assertRegex(result.stdout, rf"\n{DATED}Restore: Failed\. The backup directory must belong to the administrator and use mode 700\.\n$")
        self.assertFalse((self.backups / "restore-status.json").exists())
        self.assertEqual(self.upgrade_commands(), [])

    def test_docker_output_hides_the_secrets_of_the_backup_and_the_replaced_project(self):
        self.active_and_old_backup()
        # The live project uses newer secrets than the backup. The log hides both.
        (self.project / "secrets/cloudflare-dns-token").write_bytes(b"rotated-test-dns-token")
        env = self.project / ".env"
        env.write_bytes(env.read_bytes().replace(b"private-test-database-key", b"rotated-test-database-key"))
        secrets = (*SECRETS, "rotated-test-dns-token", "rotated-test-database-key")
        self.env["FAKE_COMPOSE_ECHO"] = "compose echoed " + " ".join(secrets)
        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        hidden = "compose echoed" + " [hidden]" * len(secrets) + "\n"
        # Both config runs write only their errors. Pull and up, before and after the swap, write both outputs.
        self.assertEqual(result.stdout.count(hidden), 6, result.stdout)
        status = self.backups / "restore-status.json"
        self.assert_no_secrets(result.stdout, result.stderr, status, json.dumps(self.restore_info()), secrets=secrets)
        self.assertNotIn("compose echoed", status.read_text())

    def set_restore_finished(self, finished):
        status_file = self.backups / "restore-status.json"
        status = json.loads(status_file.read_text())
        if finished is None:
            del status["finished_at"]
        else:
            status["finished_at"] = finished.strftime("%Y-%m-%dT%H:%M:%SZ")
        status_file.write_text(json.dumps(status))

    def test_completed_restore_result_clears_after_a_later_start_or_stop(self):
        self.active_and_old_backup()
        self.assertEqual(self.restore().returncode, 0)
        status = json.loads((self.backups / "restore-status.json").read_text())
        finished = datetime.strptime(status["finished_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        self.assertLess(abs(finished.timestamp() - time.time()), 60)
        # Both results record whole seconds. Date the restore a minute earlier so the Stop is later.
        self.set_restore_finished(finished - timedelta(minutes=1))
        self.assertEqual(self.restore_info()["state"], "completed")

        stop = self.call("stop")
        self.assertEqual(stop.returncode, 0, stop.stderr)
        state = self.restore_info()
        self.assertEqual((state["state"], state["phase"]), ("ready", None))
        self.assertEqual(state["message"], "Select a backup to restore its Fluxer release and data.")
        self.assertTrue(state["available"])
        # Settings still matches the result to its request.
        self.assertEqual((state["request_id"], state["selected_id"]), (REQUEST_ID, OLDER))

    def test_start_or_stop_before_the_restore_keeps_its_result(self):
        self.active_and_old_backup()
        for action in ("stop", "start"):
            result = self.call(action)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.restore().returncode, 0)
        self.assertEqual(self.restore_info()["state"], "completed")
        # A Start that is still running has not finished yet.
        action_file = Path(self.env["FLUXER_STATE_DIR"]) / "action.json"
        action = json.loads(action_file.read_text())
        later = (datetime.now(timezone.utc) + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        action.update(state="running", finished_at=later)
        action_file.write_text(json.dumps(action))
        self.assertEqual(self.restore_info()["state"], "completed")
        action.update(state="completed")
        action_file.write_text(json.dumps(action))
        self.assertEqual(self.restore_info()["state"], "ready")

    def test_restore_result_from_an_earlier_plugin_version_uses_the_file_time(self):
        self.active_and_old_backup()
        self.assertEqual(self.restore().returncode, 0)
        self.set_restore_finished(None)
        status_file = self.backups / "restore-status.json"
        earlier = time.time() - 60
        os.utime(status_file, (earlier, earlier))
        self.assertEqual(self.restore_info()["state"], "completed")
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertEqual(self.restore_info()["state"], "ready")

    def test_outside_incomplete_and_missing_backups_cannot_restore(self):
        old_backup = self.active_and_old_backup()
        linked = self.backups / "backup-Link00"
        linked.symlink_to(old_backup.parent)
        incomplete = self.backups / "backup-Miss00" / "project"
        incomplete.mkdir(parents=True)
        for backup_id in ("../" + OLDER, str(old_backup), linked.name, incomplete.parent.name, "backup-NoBack"):
            with self.subTest(backup_id=backup_id):
                result = self.restore(backup_id)
                self.assertNotEqual(result.returncode, 0)

        self.assertEqual(self.upgrade_commands(), [])
        self.assert_files(self.project, {**self.target, **self.preserved})
        self.assertTrue((self.project / POST_BACKUP_UPLOAD).is_file())

    def test_config_and_pull_failures_leave_current_project_intact(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        for failed_stage, flag, diagnostic in (
            ("config", "FAKE_RESTORE_CONFIG_FAIL", "configuration diagnostic includes [hidden]\n"),
            ("pull", "FAKE_PULL_FAIL", "pull diagnostic includes [hidden]\n"),
        ):
            with self.subTest(stage=failed_stage):
                self.docker_log.unlink(missing_ok=True)
                self.env[flag] = "1"
                try:
                    result = self.restore()
                    self.assertNotEqual(result.returncode, 0)
                finally:
                    del self.env[flag]
                # The log shows the Docker diagnostic without the secret that it repeats.
                self.assertIn(diagnostic, result.stdout)
                self.assertRegex(result.stdout, rf"\n{DATED}Restore: Failed\. [^\n]+\n$")
                observed = self.upgrade_commands()
                self.assertIn(failed_stage, observed)
                self.assertNotIn("stop", observed)
                self.assertNotIn("up", observed)
                self.assertEqual(self.files_under(self.project), current_files)
                self.assertEqual(self.files_under(old_backup), old_files)
                self.assertFalse((self.backups / "pending").exists())

    def test_conflicting_project_owner_during_restore_never_gets_stopped(self):
        self.active_and_old_backup()
        current_files = self.files_under(self.project)
        self.env["FAKE_RUNNING_OWNER"] = str(self.base / "unrelated-project")

        self.assertNotEqual(self.restore().returncode, 0)
        self.assertIn("pull", self.upgrade_commands())
        self.assertNotIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertFalse((self.backups / "pending").exists())

    def test_can_restore_a_backup_during_failed_upgrade_recovery(self):
        self.install_fixture(SOURCE, b"two old messages")
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        self.assertTrue((self.backups / "pending").exists())
        old_backup = self.backup()
        (self.project / USER_DATA).write_bytes(b"unsuccessful migration data")
        del self.env["FAKE_HEALTH_FAIL"]

        result = self.restore(old_backup.parent.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.project / USER_DATA).read_bytes(), b"two old messages")
        self.assertEqual(self.info()["installed"], SOURCE)
        self.assertFalse((self.backups / "pending").exists())

    def test_health_failure_keeps_both_copies_and_blocks_start(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_HEALTH_FAIL"] = "1"

        self.assertNotEqual(self.restore().returncode, 0)
        self.assertEqual(self.upgrade_commands()[-4:], ["stop", "config", "up", "stop"])
        self.assertFalse(Path(self.env["FAKE_PROJECT_ONLINE"]).exists())
        self.assertEqual(self.files_under(old_backup), old_files)
        state = self.restore_info()
        self.assertEqual(state["phase"], "recovery")
        self.assertNotIn("may still run", state["message"])
        self.assertEqual(self.files_under(Path(state["preserved"])), current_files)
        self.assertTrue((self.backups / "pending").exists())
        self.assertNotEqual(self.call("start").returncode, 0)
        self.call("autostart")
        self.assertEqual(self.upgrade_commands().count("up"), 1)

    def test_interruption_after_swapping_folders_keeps_recovery_guard(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_KILL_RESTORE"] = "1"

        self.assertNotEqual(self.restore().returncode, 0)
        self.assertIn("up", self.upgrade_commands())
        self.assertEqual(self.files_under(old_backup), old_files)
        state = self.restore_info()
        self.assertEqual(state["state"], "interrupted")
        self.assertEqual(self.files_under(Path(state["preserved"])), current_files)
        self.assertTrue((self.backups / "pending").exists())
        self.assertNotEqual(self.call("start").returncode, 0)

    def test_failed_swap_moves_current_project_back_before_return(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_RENAME_FAULT"] = "failed_staged_move"

        self.assertNotEqual(self.restore().returncode, 0)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertEqual(self.files_under(old_backup), old_files)
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(self.restore_info()["state"], "failed")
        self.assertEqual(self.call("start").returncode, 0)

    def use_php_rename(self):
        """Hide mv --no-copy, as on older coreutils, so the restore renames folders with PHP."""
        if "REAL_PHP" not in self.env:
            self.skipTest("The rename fallback needs PHP.")
        self.env["FAKE_NO_NOCOPY"] = "1"

    def php_renames(self):
        log = self.base / "php.log"
        return log.read_text().splitlines() if log.exists() else []

    def test_php_rename_restores_old_selection_and_preserves_current_project(self):
        self.use_php_rename()
        self.test_restores_old_selection_and_preserves_current_project()
        self.assertTrue(any(line.endswith(" " + str(self.project)) for line in self.php_renames()), self.php_renames())

    def test_php_rename_moves_current_project_back_after_a_failed_swap(self):
        self.use_php_rename()
        self.test_failed_swap_moves_current_project_back_before_return()
        self.assertTrue(any(line.endswith(" " + str(self.project)) for line in self.php_renames()), self.php_renames())

    def test_retries_restore_when_interrupted_swap_leaves_live_folder_missing(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_RENAME_FAULT"] = "interrupted_after_displace"

        self.assertNotEqual(self.restore().returncode, 0)
        self.assertFalse(self.project.exists())
        self.assertNotIn("up", self.upgrade_commands())
        state = self.restore_info()
        self.assertEqual(state["state"], "interrupted")
        self.assertTrue(state["available"])
        preserved = Path(state["preserved"])
        self.assertEqual(self.files_under(preserved), current_files)
        self.assertTrue((self.backups / "pending").exists())
        self.assertNotEqual(self.call("start").returncode, 0)

        del self.env["FAKE_RENAME_FAULT"]
        retry = self.restore()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.files_under(self.project), old_files)
        self.assertEqual(self.files_under(old_backup), old_files)
        self.assertEqual(self.files_under(preserved), current_files)
        self.assertFalse((self.backups / "pending").exists())
        projects = self.preserved_projects()
        self.assertEqual(list(projects), [preserved])
        self.assertEqual(projects[preserved]["origin"], "restore")
        self.assertEqual(projects[preserved]["restore_id"], OLDER)

    def test_kill_while_stopping_containers_allows_start_of_original_project(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_KILL_AT_STOP"] = "1"

        self.assertEqual(self.restore().returncode, -9)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertEqual(self.files_under(old_backup), old_files)
        state = self.restore_info()
        self.assertEqual(state["state"], "failed")
        self.assertNotEqual(state["phase"], "recovery")
        self.assertIn("Select Start Fluxer", state["message"])
        del self.env["FAKE_KILL_AT_STOP"]
        start = self.call("start")
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertIn("up", self.upgrade_commands())

    def test_autostart_stops_containers_docker_restarted_during_recovery(self):
        self.active_and_old_backup()
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.restore().returncode, 0)
        self.assertTrue((self.backups / "pending").exists())
        online = Path(self.env["FAKE_PROJECT_ONLINE"])

        online.touch()
        self.env["FAKE_RUNNING_OWNER"] = str(self.base / "unrelated-project")
        self.docker_log.unlink()
        self.assertNotEqual(self.call("autostart").returncode, 0)
        self.assertTrue(online.exists())
        self.assertNotIn("stop", self.upgrade_commands())

        del self.env["FAKE_RUNNING_OWNER"]
        result = self.call("autostart")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Stopped the Fluxer containers", result.stdout)
        self.assertFalse(online.exists())
        self.assertIn(["stop", "--time", "60", "0123456789ab"], self.docker_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertTrue((self.backups / "pending").exists())

    def test_insufficient_space_fails_before_staging_the_backup(self):
        old_backup = self.active_and_old_backup()
        current_files = self.files_under(self.project)
        self.env["FAKE_FREE_KIB"] = str(1024 * 1024)
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The restore copy needs about 3 GiB of free space. Only 1 GiB is free.", result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assertEqual(list(self.backups.glob(".restore-stage-*")), [])
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertTrue(old_backup.is_dir())
        self.assertEqual(self.restore_info()["state"], "failed")

    def test_restore_accepts_symlinked_appdata_parent(self):
        self.relocate_appdata(self.base / "pool" / "appdata", self.base / "user" / "appdata")
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.files_under(self.project), old_files)
        self.assertFalse((self.backups / "pending").exists())


    def test_retry_after_health_failure_lists_every_preserved_project_with_its_origin(self):
        old_backup = self.active_and_old_backup()
        old_files = self.files_under(old_backup)
        current_files = self.files_under(self.project)
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.restore().returncode, 0)
        self.assertEqual(self.marker(), {"operation": "restore", "request_id": REQUEST_ID, "selected_id": OLDER})
        first = Path(self.restore_info()["preserved"])
        projects = self.preserved_projects()
        self.assertEqual(list(projects), [first])
        self.assertEqual(projects[first]["origin"], "restore")

        upgrade = self.info()
        self.assertEqual(upgrade["phase"], "recovery")
        self.assertFalse(upgrade["available"])
        self.assertEqual(upgrade["message"], "A restore needs recovery. See Restore from backup.")
        start = self.call("start")
        self.assertNotEqual(start.returncode, 0)
        self.assertIn("A restore needs recovery.", start.stderr)

        del self.env["FAKE_HEALTH_FAIL"]
        retry = self.restore()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertFalse((self.backups / "pending").exists())
        projects = self.preserved_projects()
        self.assertEqual(len(projects), 2)
        self.assertEqual(projects[first]["origin"], "restore")
        self.assertEqual(projects[first]["restore_id"], OLDER)
        self.assertEqual(self.files_under(first), current_files, "The newest data stays listed as in use before the restore")
        second = next(path for path in projects if path != first)
        self.assertEqual(projects[second]["origin"], "failed_restore")
        self.assertEqual(projects[second]["replaced_id"], OLDER)
        self.assertEqual(projects[second]["restore_id"], OLDER)
        self.assertEqual(self.files_under(second), old_files)
        self.assertEqual(self.restore_info()["state"], "completed")

    def test_completed_restore_is_not_reported_as_finishing_during_another_operation(self):
        self.active_and_old_backup()
        self.assertEqual(self.restore().returncode, 0)
        pending = self.backups / "pending"
        with open(self.env["FLUXER_LOCK_FILE"], "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            pending.write_text(json.dumps({"operation": "upgrade", "request_id": None, "selected_id": None}))
            self.assertEqual(self.restore_info()["state"], "completed")
            self.assertEqual(self.info()["phase"], "recovery")
            pending.write_text(json.dumps({"operation": "restore", "request_id": REQUEST_ID, "selected_id": OLDER}))
            state = self.restore_info()
            self.assertEqual((state["state"], state["phase"]), ("running", "finishing"))
            self.assertEqual(self.info()["message"], "A restore is in progress. See Restore from backup.")
        pending.unlink()

    def test_restore_during_upgrade_recovery_returns_the_marker_when_the_project_did_not_change(self):
        self.install_fixture(SOURCE, b"two old messages")
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.call("upgrade", TARGET).returncode, 0)
        del self.env["FAKE_HEALTH_FAIL"]
        upgrade_marker = self.marker()
        self.assertEqual(upgrade_marker["operation"], "upgrade")
        backup_id = self.backup().parent.name
        failed_files = self.files_under(self.project)
        stale_copy = self.backups / ".backup-Old123"
        stale_copy.mkdir(mode=0o700)

        Path(self.env["FAKE_PROJECT_ONLINE"]).touch()
        self.env["FAKE_KILL_AT_STOP"] = "1"
        self.assertEqual(self.restore(backup_id).returncode, -9)
        del self.env["FAKE_KILL_AT_STOP"]
        self.assertEqual(self.marker(), upgrade_marker)
        state = self.restore_info()
        self.assertEqual(state["state"], "failed")
        self.assertIsNone(state["phase"])
        self.assertEqual(state["message"], "The restore was interrupted before it changed the project. Retry the restore.")
        self.assertTrue(stale_copy.is_dir(), "Keep partial copies while recovery is pending")

        self.env["FAKE_RENAME_FAULT"] = "failed_staged_move"
        self.assertNotEqual(self.restore(backup_id).returncode, 0)
        del self.env["FAKE_RENAME_FAULT"]
        self.assertEqual(self.marker(), upgrade_marker)
        self.assertEqual(self.files_under(self.project), failed_files)
        self.assertEqual(list(self.backups.glob("displaced-*")), [])
        self.assertEqual(self.info()["phase"], "recovery")
        self.assertNotIn("A restore", self.info()["message"])

        result = self.restore(backup_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        projects = list(self.preserved_projects().values())
        self.assertEqual([project["origin"] for project in projects], ["failed_upgrade"])
        self.assertEqual(self.files_under(Path(projects[0]["path"])), failed_files)

    def test_retry_that_fails_before_the_swap_keeps_restore_recovery(self):
        self.active_and_old_backup()
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.assertNotEqual(self.restore().returncode, 0)
        del self.env["FAKE_HEALTH_FAIL"]
        self.env["FAKE_PULL_FAIL"] = "1"
        self.assertNotEqual(self.restore().returncode, 0)
        state = self.restore_info()
        self.assertEqual(state["phase"], "recovery")
        self.assertIn("Cannot download the images for the selected backup.", state["message"])
        self.assertIn("The project still needs recovery.", state["message"])
        self.assertEqual(len(self.preserved_projects()), 1)
        self.assertEqual(self.marker()["operation"], "restore")

    def test_containers_left_running_after_a_health_failure_are_reported(self):
        self.active_and_old_backup()
        self.env["FAKE_HEALTH_FAIL"] = "1"
        self.env["FAKE_STOP_FAIL_AFTER_UP"] = "1"
        self.assertNotEqual(self.restore().returncode, 0)
        self.assertTrue(Path(self.env["FAKE_PROJECT_ONLINE"]).exists())
        state = self.restore_info()
        self.assertEqual(state["phase"], "recovery")
        self.assertIn("Some Fluxer containers may still run. Stop them in the Docker tab.", state["message"])

    def test_backup_from_another_nas_address_is_listed_as_unavailable_and_refused(self):
        old_backup = self.active_and_old_backup()
        previous = self.use_nas_address("192.168.1.20")
        current_files = self.files_under(self.project)
        reason = (f"This backup uses the LAN address {previous}. This NAS does not have that address. "
                  "Use the manual restore guide.")
        state = self.restore_info()
        self.assertEqual(state["backups"][0]["available"], False)
        self.assertEqual(state["backups"][0]["reason"], reason)
        self.assertFalse(state["available"])
        self.assertEqual(state["state"], "unavailable")

        self.make_backup(NEWER, NEW_TIME)
        state = self.restore_info()
        entries = {entry["id"]: entry for entry in state["backups"]}
        self.assertTrue(entries[NEWER]["available"])
        self.assertIsNone(entries[NEWER]["reason"])
        self.assertFalse(entries[OLDER]["available"])
        self.assertTrue(state["available"])
        self.assertEqual(state["state"], "ready")

        result = self.restore(OLDER)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        state = self.restore_info()
        self.assertEqual(state["state"], "failed")
        self.assertEqual(state["message"], reason)
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertTrue(old_backup.is_dir())
        self.assertFalse((self.backups / "pending").exists())

    def test_check_failure_reason_is_saved_in_the_restore_status(self):
        self.active_and_old_backup()
        self.env["FAKE_PROJECT_OWNER"] = str(self.base / "unrelated-project")
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("stop", self.upgrade_commands())
        state = self.restore_info()
        self.assertEqual(state["state"], "failed")
        self.assertIn("Another Fluxer Compose project exists.", state["message"])

    def test_restore_refuses_a_mounted_project_folder_before_stopping(self):
        old_backup = self.active_and_old_backup()
        current_files = self.files_under(self.project)
        self.assertEqual(json.loads(self.call("auto_upgrade_set", "on").stdout)["enabled"], True)
        self.env["FAKE_MOUNTPOINT"] = str(self.project)
        message = "The project or backup folder is a separate file system, such as a ZFS dataset."
        state = self.restore_info()
        self.assertEqual(state["state"], "unavailable")
        self.assertFalse(state["available"])
        self.assertIn(message, state["message"])

        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.upgrade_commands(), [])
        self.assertTrue(json.loads(self.call("auto_upgrade_info").stdout)["enabled"])
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertTrue(old_backup.is_dir())

    def test_restore_refuses_a_backup_folder_dataset_on_the_pool_behind_a_user_share(self):
        mount = self.base / "mnt"
        self.relocate_appdata(mount / "user" / "appdata")
        self.active_and_old_backup()
        pool = mount / "cache" / "appdata" / "fluxer-upgrades"
        pool.mkdir(parents=True)
        self.env["FLUXER_MOUNT_ROOT"] = str(mount)
        self.env["FAKE_MOUNTPOINT"] = str(pool)
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("separate file system", result.stderr)
        self.assertNotIn("stop", self.upgrade_commands())

        del self.env["FAKE_MOUNTPOINT"]
        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsafe_backup_folder_permissions_are_reported(self):
        self.active_and_old_backup()
        self.backups.chmod(0o755)
        state = self.restore_info()
        self.assertEqual(state["state"], "unavailable")
        self.assertFalse(state["available"])
        self.assertEqual(state["backups"], [])
        self.assertIn(f"The backup folder {self.backups} must belong to root and use mode 700.", state["message"])

    def test_unusable_backup_folders_are_reported_instead_of_no_backups(self):
        # A permission change can hide every backup. The card must not say that none exist.
        old_backup = self.active_and_old_backup()
        old_backup.parent.chmod(0o777)
        state = self.restore_info()
        self.assertEqual(state["state"], "unavailable")
        self.assertFalse(state["available"])
        self.assertEqual(state["backups"], [])
        self.assertEqual(
            state["message"],
            f"The backups in {self.backups} cannot be used. Each backup folder must belong to root, "
            "use mode 700, and hold a complete copy of the project.",
        )

        old_backup.parent.chmod(0o700)
        state = self.restore_info()
        self.assertEqual([entry["id"] for entry in state["backups"]], [OLDER])
        self.assertTrue(state["available"])

        shutil.rmtree(old_backup.parent)
        self.assertEqual(self.restore_info()["message"], "No local Fluxer deployment backups are available.")

    def test_next_restore_removes_stale_copies_but_keeps_preserved_projects(self):
        old_backup = self.active_and_old_backup()
        stale = self.backups / ".restore-stage-AbC123"
        (stale / "project").mkdir(parents=True)
        stale.chmod(0o700)
        empty = self.backups / "displaced-Emp123"
        empty.mkdir(mode=0o700)
        (empty / ".fluxer-preserved.json").write_text("{}")
        kept = self.backups / "displaced-Kep123"
        (kept / "project").mkdir(parents=True)
        kept.chmod(0o700)
        (kept / "project/messages.test").write_bytes(b"data from an older restore")

        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(stale.exists())
        self.assertFalse(empty.exists())
        self.assertEqual((kept / "project/messages.test").read_bytes(), b"data from an older restore")
        projects = self.preserved_projects()
        self.assertEqual(projects[kept / "project"]["origin"], "unknown")
        self.assertEqual(len(projects), 2)
        self.assertTrue(old_backup.is_dir())

    def assert_backup_hidden_and_refused(self):
        self.assertEqual(self.restore_info()["backups"], [])
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The selected backup is missing or does not have safe permissions.", result.stderr)

    def test_backups_that_other_users_can_change_are_hidden_and_refused(self):
        old_backup = self.active_and_old_backup()
        current_files = self.files_under(self.project)
        for path, mode in ((old_backup, 0o770), (old_backup, 0o702), (old_backup.parent, 0o750)):
            with self.subTest(path=path.name, mode=oct(mode)):
                original = stat.S_IMODE(path.stat().st_mode)
                path.chmod(mode)
                try:
                    self.assert_backup_hidden_and_refused()
                finally:
                    path.chmod(original)
        self.assertEqual(self.upgrade_commands(), [])
        self.assertEqual(self.files_under(self.project), current_files)
        self.assertEqual([entry["id"] for entry in self.restore_info()["backups"]], [OLDER])

    def test_backup_is_hidden_while_an_older_upgrade_may_still_copy_it(self):
        # Older plugin versions copied straight into backup-*/project and named the backup only at the end.
        self.active_and_old_backup()
        status = self.backups / "status.json"
        status.write_text(json.dumps({"state": "running", "phase": "backing_up", "message": "", "backup": None}))
        os.utime(status, (OLD_TIME, OLD_TIME))
        self.assert_backup_hidden_and_refused()
        self.assertEqual(self.upgrade_commands(), [])

        # A backup folder from before the interrupted copy is complete.
        os.utime(status, (OLD_TIME + 60, OLD_TIME + 60))
        self.assertEqual([entry["id"] for entry in self.restore_info()["backups"]], [OLDER])

    def test_restore_stops_before_startup_when_the_live_configuration_differs(self):
        self.active_and_old_backup()
        current_files = self.files_under(self.project)
        self.env["FAKE_LIVE_CONFIG_DRIFT"] = "1"
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The live Compose configuration differs from the checked backup configuration.", result.stderr)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertEqual(self.marker()["operation"], "restore")
        state = self.restore_info()
        self.assertEqual((state["state"], state["phase"]), ("failed", "recovery"))
        self.assertEqual(self.files_under(Path(state["preserved"])), current_files)
        self.assertNotEqual(self.call("start").returncode, 0)


if __name__ == "__main__":
    unittest.main()
