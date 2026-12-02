import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_unraid_retention.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import REPLACED_FILES, SOURCE, TARGET, UnraidUpgradeFixture  # noqa: E402


class UnraidRetentionTests(UnraidUpgradeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        control = self.project / "data/postgres-data/global/pg_control"
        control.parent.mkdir()
        control.write_bytes(b"test database control data")

    def success(self, *args):
        result = self.call(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def marked_backup(self):
        self.success("upgrade", TARGET)
        path = Path(json.loads(self.success("upgrade_info"))["backup"])
        self.assertTrue((path.parent / ".fluxer-retention.json").is_file())
        return path

    def next_marked_backup(self):
        """Return the project to the source release and upgrade it again."""
        for name in REPLACED_FILES:
            (self.project / name).write_bytes(self.original[name])
        return self.marked_backup()

    @staticmethod
    def marker(backup):
        return json.loads((backup.parent / ".fluxer-retention.json").read_text())

    @staticmethod
    def set_created(backup, when):
        """Date a marked backup as if the clock showed this time when it was made."""
        marker = backup.parent / ".fluxer-retention.json"
        record = json.loads(marker.read_text())
        record["created_at"] = when
        marker.write_text(json.dumps(record))
        os.utime(backup.parent, (when, when))

    def legacy_backup(self, backup, name):
        wrapper = self.backups / name
        wrapper.mkdir(mode=0o700)
        project = wrapper / "project"
        shutil.copytree(backup, project)
        newer = backup.parent.stat().st_mtime + 1
        os.utime(wrapper, (newer, newer))
        return project

    def advance_clock(self):
        future = int(time.time()) + 40 * 86400
        self.write_executable(self.base / "bin/date", f"#!/bin/sh\necho {future}\n")

    def test_retention_defaults_to_30_days_and_rejects_invalid_days(self):
        self.assertEqual(json.loads(self.success("retention_info")), {"days": 30})
        for value in ("-1", "01", "1e2", "3651"):
            with self.subTest(value=value):
                self.assertNotEqual(self.call("retention_set", value).returncode, 0)
        self.assertEqual(json.loads(self.success("retention_info")), {"days": 30})
        self.assertFalse((self.backups / "retention-days").exists())
        self.assertEqual(json.loads(self.success("retention_set", "0")), {"days": 0})
        self.assertEqual(json.loads(self.success("retention_info")), {"days": 0})

    def test_cleanup_without_a_saved_setting_removes_backups_older_than_30_days(self):
        marked = self.marked_backup()
        legacy = self.legacy_backup(marked, "backup-Leg123")
        self.success("retention_cleanup")
        self.assertTrue(marked.is_dir(), "A backup from today is newer than 30 days.")
        self.advance_clock()
        output = self.success("retention_cleanup")
        self.assertFalse(marked.exists())
        self.assertIn(f"Backup retention: Removed {marked.parent.name} (Fluxer {SOURCE}, created 20", output)
        self.assertTrue(legacy.is_dir(), "The newest complete backup should survive expiry.")
        self.assertFalse((self.backups / "retention-days").exists(), "Cleanup does not save the default.")

    def test_unsafe_retention_setting_keeps_every_backup(self):
        # Cleanup cannot trust a setting that other users can change. It could have been 0.
        marked = self.marked_backup()
        self.legacy_backup(marked, "backup-Leg123")
        self.advance_clock()
        setting = self.backups / "retention-days"
        for contents, mode in (("30\n", 0o644), ("thirty\n", 0o600)):
            with self.subTest(contents=contents, mode=oct(mode)):
                setting.write_text(contents)
                setting.chmod(mode)
                self.assertEqual(json.loads(self.success("retention_info")), {"days": 0})
                self.success("retention_cleanup")
                self.assertTrue(marked.is_dir())
        setting.write_text("30\n")
        self.assertEqual(json.loads(self.success("retention_info")), {"days": 30})
        self.success("retention_cleanup")
        self.assertFalse(marked.exists())

    def test_cleanup_keeps_latest_and_never_prunes_unmarked_or_preserved_data(self):
        marked = self.marked_backup()
        displaced = self.backups / "displaced-AbC123"
        displaced.mkdir(mode=0o700)
        (displaced / "data").write_bytes(b"data from before restore")
        incomplete = self.backups / ".backup-AbC123"
        incomplete.mkdir(mode=0o700)
        self.advance_clock()
        self.success("retention_set", "30")
        self.success("retention_cleanup")
        self.assertTrue(marked.is_dir(), "The newest complete backup should survive expiry.")

        legacy = self.legacy_backup(marked, "backup-Leg123")
        self.assertTrue(marked.is_dir(), "Saving a policy must leave backups in place.")
        output = self.success("retention_cleanup")
        self.assertFalse(marked.exists())
        self.assertIn(f"Backup retention: Removed {marked.parent.name} (Fluxer {SOURCE}, created 20", output)
        self.assertTrue(legacy.is_dir())
        self.assertTrue(incomplete.is_dir())
        self.assertEqual((displaced / "data").read_bytes(), b"data from before restore")

    def test_cleanup_skips_recovery_and_disabled_policy(self):
        marked = self.marked_backup()
        self.legacy_backup(marked, "backup-Leg123")
        self.advance_clock()
        # A saved 0 keeps every backup.
        self.success("retention_set", "0")
        self.success("retention_cleanup")
        self.assertTrue(marked.is_dir())
        self.success("retention_set", "30")
        pending = self.backups / "pending"
        pending.touch()
        self.assertIn("Backup retention: Skipped. An upgrade or restore needs recovery.", self.success("retention_cleanup"))
        self.assertTrue(marked.is_dir())
        pending.unlink()
        self.success("retention_cleanup")
        self.assertFalse(marked.exists())

    def test_cleanup_preserves_a_changed_managed_backup(self):
        marked = self.marked_backup()
        self.legacy_backup(marked, "backup-Leg123")
        (marked / "data/postgres-data/PG_VERSION").write_bytes(b"changed copy\n")
        self.advance_clock()
        self.success("retention_set", "30")
        self.success("retention_cleanup")
        self.assertEqual((marked / "data/postgres-data/PG_VERSION").read_bytes(), b"changed copy\n")

    def test_cleanup_reports_why_it_skipped(self):
        marked = self.marked_backup()
        self.legacy_backup(marked, "backup-Leg123")
        self.advance_clock()
        self.success("retention_set", "30")
        self.backups.chmod(0o755)
        output = self.success("retention_cleanup")
        self.assertIn("Skipped. The backup folder must belong to root and use mode 700.", output)
        self.assertTrue(marked.is_dir())
        self.backups.chmod(0o700)
        with open(self.env["FLUXER_LOCK_FILE"], "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            output = self.success("retention_cleanup")
        self.assertIn("Skipped. Another Fluxer operation is in progress.", output)
        self.assertTrue(marked.is_dir())

    def test_cleanup_skips_when_a_backup_is_future_dated(self):
        marked = self.marked_backup()
        legacy = self.legacy_backup(marked, "backup-Leg123")
        future = int(time.time()) + 60 * 86400
        os.utime(legacy.parent, (future, future))
        self.advance_clock()
        self.success("retention_set", "30")
        output = self.success("retention_cleanup")
        self.assertIn("Skipped. backup-Leg123 has a creation time in the future. Check the NAS clock.", output)
        self.assertTrue(marked.is_dir())

        recent = int(time.time()) + 10 * 86400
        os.utime(legacy.parent, (recent, recent))
        self.success("retention_cleanup")
        self.assertFalse(marked.exists())
        self.assertTrue(legacy.is_dir())

    def test_cleanup_keeps_the_most_recent_backup_when_the_clock_was_behind(self):
        first = self.marked_backup()
        second = self.next_marked_backup()
        self.assertEqual([self.marker(first)["sequence"], self.marker(second)["sequence"]], [1, 2])
        now = int(time.time())
        self.set_created(first, now - 35 * 86400)
        self.set_created(second, now - 400 * 86400)
        self.success("retention_set", "30")
        output = self.success("retention_cleanup")
        self.assertTrue(second.is_dir(), "A clock that was behind must not remove the most recent backup.")
        self.assertTrue(first.is_dir())
        self.assertIn(f"Kept {second.parent.name}, the most recent backup", output)

        third = self.next_marked_backup()
        self.assertEqual(self.marker(third)["sequence"], 3)
        self.success("retention_cleanup")
        self.assertTrue(third.is_dir())
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())

    def test_failed_cleanup_sends_an_alert(self):
        marked = self.marked_backup()
        self.legacy_backup(marked, "backup-Leg123")
        alerts = self.base / "notify.log"
        self.write_executable(
            Path(self.env["FLUXER_NOTIFY_SCRIPT"]),
            "#!/usr/bin/env python3\nimport json, sys\n"
            f"open({str(alerts)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n",
        )
        real_mktemp = shutil.which("mktemp")
        self.write_executable(
            self.base / "bin/mktemp",
            f'#!/bin/sh\ncase "$*" in *.retention-delete-*) exit 1 ;; esac\nexec {real_mktemp} "$@"\n',
        )
        self.advance_clock()
        self.success("retention_set", "30")
        result = self.call("retention_cleanup")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot detach an expired Fluxer backup.", result.stderr)
        self.assertIn(f"Backup retention: Cannot remove {marked.parent.name}.", result.stdout)
        sent = [json.loads(line) for line in alerts.read_text().splitlines()]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][sent[0].index("-s") + 1], "Fluxer backup cleanup failed")
        self.assertEqual(sent[0][sent[0].index("-i") + 1], "alert")
        self.assertTrue(marked.is_dir())

    def test_cleanup_finishes_a_removal_that_an_earlier_run_started(self):
        # A removal moves the backup into .retention-delete-* first. A power loss can leave that folder behind.
        marked = self.marked_backup()
        self.success("retention_set", "30")

        def detached(name, created_at):
            folder = self.backups / name
            (folder / "backup/project").mkdir(parents=True)
            (folder / "backup/project/messages.test").write_bytes(b"expired backup data")
            folder.chmod(0o700)
            (folder / "backup").chmod(0o700)
            selection = folder / ".selection.json"
            selection.write_text(json.dumps({"schema": 1, "id": "backup-Old123", "created_at": created_at}))
            selection.chmod(0o600)
            return folder

        expired = detached(".retention-delete-Exp123", int(time.time()) - 400 * 86400)
        recent = detached(".retention-delete-New123", int(time.time()))
        self.success("retention_cleanup")
        self.assertFalse(expired.exists())
        self.assertEqual((recent / "backup/project/messages.test").read_bytes(), b"expired backup data")
        self.assertTrue(marked.is_dir(), "Keep the newest backup")

    def test_mount_check_fails_where_it_cannot_read_the_mounts(self):
        # Only Linux lists mounts in /proc. Elsewhere the check must not report a folder as safe to delete.
        script = 'source "$1"; retention_unmounted "$2" || exit 1; OSTYPE=darwin24; retention_unmounted "$2" || exit 2'
        result = subprocess.run(
            ["bash", "-c", script, "bash", str(self.plugin / "scripts/retention.sh"), str(self.project)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
