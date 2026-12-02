import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import unittest

# Lets this module run alone by path, as in python3 -m unittest tests/test_container.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from container_fixtures import (  # noqa: E402
    BUNDLE, BUNDLED, BUNDLED_CLOUDFLARED, BUNDLED_IMAGE, ContainerFixture, DOMAIN, NAS_IP, OLD_CLOUDFLARED,
    OLD_IMAGE, OLD_RELEASE, OTHER_REQUEST_ID, REQUEST_ID, SETUP_TOKEN, SMTP_PASSWORD, TUNNEL_TOKEN, locked_state,
    stat_mode,
)


DATED = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
BUSY = "Another Fluxer operation is in progress. Wait for it to finish."
INTERRUPTED = "The move stopped before it finished. Select Undo the move in Settings > Fluxer."
FLUXER_ENV = (
    "# Fluxer settings. Settings > Fluxer writes the lines it manages. Restart Fluxer after you edit this file.\n"
    f"FLUXER_DOMAIN={DOMAIN}\n"
    "FLUXER_EDGE_MODE=tunnel\n"
    "FLUXER_LIVEKIT_USE_EXTERNAL_IP=true\n"
    "FLUXER_BACKUP_SCHEDULE=daily\n"
    "FLUXER_BACKUP_KEEP=7\n"
    "FLUXER_BACKUP_HOUR=3\n"
    "FLUXER_UPGRADE_COMMAND='Update the Fluxer plugin in Unraid to a version that includes Fluxer {version}, "
    "then select Upgrade Fluxer in Settings > Fluxer'\n"
)
INFO_KEYS = {"layout", "setup", "data_folder", "domain", "release", "operation", "backups", "move",
             "tunnel_route", "auto_upgrade", "refused"}
OPERATION_KEYS = {"operation", "state", "phase", "message", "request_id", "started_at", "finished_at"}
MOVE_KEYS = {"state", "available", "message", "data_folder", "moved_at", "left_out_settings"}
ISO_TIME = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def backup_name(stamp, number=None):
    suffix = f"-{number}" if number else ""
    return f"fluxer-{DOMAIN}-{stamp}{suffix}.tar.zst"


def local_time(name):
    match = re.search(r"-(\d{8})-(\d{6})", name)
    moment = datetime.datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S").replace(
        tzinfo=datetime.timezone.utc)
    return subprocess.run(["date", "-d", f"@{int(moment.timestamp())}", "+%Y-%m-%d %H:%M %Z"],
                          capture_output=True, text=True, check=True).stdout.strip()


class ContainerTestCase(ContainerFixture, unittest.TestCase):
    def hold_lock(self):
        lock = open(self.env["FLUXER_LOCK_FILE"], "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def classic_project(self, release="2026.1124.80040"):
        """A configured classic project, as the old plugin set it up."""
        self.project.mkdir(parents=True, mode=0o700, exist_ok=True)
        env = self.project / ".env"
        env.write_text(f"FLUXER_DOMAIN='classic.example.com'\nFLUXER_DATA_DIR='{self.project}/data'\n"
                       "FLUXER_SETUP_TOKEN='classic-setup-token-value'\n")
        env.chmod(0o600)
        (self.project / "UPSTREAM.json").write_text(json.dumps({"release": release}))

    def move_record(self, state, **values):
        return self.write_state_file("move.json", {"state": state, **values})

    def action_record(self):
        return json.loads((self.base / "state/action.json").read_text())


class LayoutTests(ContainerTestCase):
    def test_layout_without_move_record(self):
        self.assertEqual(self.info()["layout"], "none")
        self.assertEqual(self.success("status").stdout, "Fluxer needs its first setup.\n")
        self.classic_project()
        self.assertEqual(self.info()["layout"], "classic")
        self.container.mkdir(mode=0o700)
        (self.container / "fluxer.env").write_text("FLUXER_DOMAIN=chat.example.com\n")
        self.assertEqual(self.info()["layout"], "container", "fluxer.env decides over the classic .env")

    def test_layout_follows_the_move_record(self):
        self.classic_project()
        self.setup_layout_files()
        for state, layout in (("moved", "moved"), ("finished", "container"), ("failed", "classic"),
                              ("undone", "classic"), ("running", "move_interrupted"), ("other", "move_interrupted")):
            with self.subTest(state=state):
                self.move_record(state)
                self.assertEqual(self.info()["layout"], layout)
        self.write_state_file("move.json", "not json")
        self.assertEqual(self.info()["layout"], "move_interrupted")

    def setup_layout_files(self):
        self.container.mkdir(mode=0o700, exist_ok=True)
        (self.container / "fluxer.env").write_text("FLUXER_DOMAIN=chat.example.com\n")

    def test_running_move_with_the_lock_is_moving(self):
        self.classic_project()
        self.setup_layout_files()
        self.move_record("running", data_folder=str(self.data))
        self.hold_lock()
        info = self.info()
        self.assertEqual(info["layout"], "moving")
        self.assertEqual(info["move"]["state"], "running")
        status = self.success("status").stdout
        self.assertEqual(status, "Operation in progress.\nFluxer is moving to the single container. "
                                 "Wait for the move to finish.\n")
        for args in (("check",), ("setup_token",), ("auto_upgrade_info",)):
            with self.subTest(action=args[0]):
                self.failure(*args, message=BUSY)
        for args in (("start", REQUEST_ID), ("stop",), ("auto_upgrade_set", "on")):
            with self.subTest(action=args[0]):
                self.failure(*args, message=BUSY)
        result = self.success("autostart")
        self.assertRegex(result.stdout, rf"^{DATED} Automatic start: Skipped. The move to the single container is in progress.\n$")
        self.assertEqual(self.docker_calls(), [])

    def test_interrupted_move_refuses_actions_and_alerts_at_boot(self):
        self.classic_project()
        self.setup_layout_files()
        self.move_record("running", data_folder=str(self.data))
        info = self.info()
        self.assertEqual((info["layout"], info["move"]["state"]), ("move_interrupted", "interrupted"))
        self.assertEqual(self.success("status").stdout, INTERRUPTED + "\n")
        for args in (("check",), ("start",), ("stop",), ("setup_token",), ("auto_upgrade_info",),
                     ("auto_upgrade_set", "on"), ("auto_upgrade_run",), ("upgrade", "2026.1124.80040"),
                     ("restore", "backup-abcdef")):
            with self.subTest(action=args[0]):
                self.failure(*args, message=INTERRUPTED)
        result = self.success("autostart")
        self.assertRegex(result.stdout, rf"^{DATED} Automatic start: Skipped. {re.escape(INTERRUPTED)}\n$")
        self.assertEqual(len(self.notifications()), 1)
        self.assertIn(INTERRUPTED, self.notifications()[0])
        self.assertEqual(self.docker_calls(), [])

    def test_autostart_without_settings_logs_one_line(self):
        result = self.success("autostart")
        self.assertRegex(result.stdout, rf"^{DATED} Automatic start: Skipped. Fluxer is not set up.\n$")
        self.assertEqual(self.notifications(), [])

    def test_classic_upgrade_and_restore_refuse_the_single_container(self):
        self.setup_instance()
        self.failure("upgrade", "2026.1124.80040", message="Fluxer runs in the single container.")
        self.failure("restore", "backup-abcdef", message="Fluxer runs in the single container.")

    def test_prepare_is_gone_and_the_move_actions_check_their_arguments(self):
        result = self.failure("prepare", DOMAIN, "admin@example.com", NAS_IP)
        self.assertIn("Use setup, check, start", result.stderr)
        self.assertNotIn("prepare", result.stderr)
        self.classic_project()
        # test_move.py covers the move itself.
        self.failure("move", str(self.data), "not-a-request", message="needs one selection and an optional request ID")
        self.failure("move_undo", "NOT", message="takes only an optional request ID")

    def test_move_check_refuses_while_locked(self):
        self.classic_project()
        self.hold_lock()
        self.failure("move_check", str(self.data), message=BUSY)


class DataFolderTests(ContainerTestCase):
    def setup_error(self, path):
        result = self.call("setup", DOMAIN, str(path), NAS_IP)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertFalse(self.container.exists(), "A refused setup leaves nothing behind")
        return result.stderr.strip()

    def test_paths_must_be_plain_full_paths(self):
        mnt = str(self.mnt)
        message = "Enter the data folder as a full path"
        for path in ("relative/fluxer", f"{mnt}/nand/fluxer data", f"{mnt}/nand/flux$er", f"{mnt}/nand//fluxer",
                     f"{mnt}/nand/./fluxer", f"{mnt}/nand/../nand/fluxer", f"{mnt}/nand/fluxer/",
                     f"{mnt}/nand/fluxer/.", f"{mnt}/nand/" + "a" * 260, f"{mnt}/nand/flüxer"):
            with self.subTest(path=path):
                self.assertIn(message, self.setup_error(path))

    def test_folder_must_be_below_a_pool_or_array_disk(self):
        mnt = self.mnt
        self.assertIn("Choose a folder inside a pool or an array disk", self.setup_error(mnt / "nand"))
        self.assertIn("Choose a folder inside a pool or an array disk", self.setup_error(self.base / "elsewhere/x"))
        for name in ("user", "user0"):
            with self.subTest(name=name):
                error = self.setup_error(mnt / name / "appdata/fluxer-data")
                self.assertEqual(error, f"Fluxer cannot keep its data in {mnt}/{name}, because its database can "
                                        f"lose data there. Choose the same folder on its pool, such as "
                                        f"{mnt}/cache/appdata/fluxer-data.")
        for name in ("rootshare", "remotes", "addons", "disks"):
            with self.subTest(name=name):
                self.assertEqual(self.setup_error(mnt / name / "usb/fluxer"),
                                 f"Fluxer cannot keep its data in {mnt}/{name}. Choose a folder on a pool or an array disk.")
        self.assertEqual(self.setup_error(mnt / "cache/fluxer"),
                         f"{mnt}/cache is not a pool or an array disk. Choose a folder on a pool or an array disk.")
        self.env["FAKE_MOUNTS"] = str(mnt / "nand")
        self.assertEqual(self.setup_error(mnt / "zfs-capacity/fluxer"),
                         f"{mnt}/zfs-capacity is not mounted. Start the array, then retry.")
        self.assertEqual(self.setup_error(mnt / "disk1/fluxer"), f"{mnt}/disk1 is not mounted. Start the array, then retry.")

    def test_links_are_refused(self):
        real = self.mnt / "nand/real"
        real.mkdir()
        (self.mnt / "nand/link").symlink_to(real)
        self.assertEqual(self.setup_error(self.mnt / "nand/link/fluxer"),
                         f"The path {self.mnt}/nand/link is a symbolic link. Choose a path without links.")
        (self.mnt / "nand/file").write_text("not a folder")
        self.assertEqual(self.setup_error(self.mnt / "nand/file/fluxer"), f"{self.mnt}/nand/file is a file, not a folder.")
        # A mount root that is a link leads every path elsewhere.
        (self.base / "linked-mnt").symlink_to(self.mnt)
        root = self.base / "linked-mnt"
        self.env["FLUXER_MOUNT_ROOT"] = str(root)
        self.env["FAKE_MOUNTS"] = str(root / "nand")
        self.assertEqual(self.setup_error(root / "nand/appdata/fluxer-data"),
                         f"The path {root}/nand leads to another folder. Choose a path without links.")

    def test_file_system_must_hold_a_database(self):
        for fs in ("fuseblk", "vfat", "nfs", "tmpfs"):
            with self.subTest(fs=fs):
                self.env["FLUXER_TEST_FS_TYPE"] = fs
                self.assertEqual(self.setup_error(self.data), f"The folder {self.mnt}/nand uses the file system {fs}. "
                                 "Choose a pool or an array disk with XFS, Btrfs, ZFS or ext4.")
        for index, fs in enumerate(("btrfs", "zfs", "ext2/ext3", "xfs")):
            with self.subTest(fs=fs):
                self.env["FLUXER_TEST_FS_TYPE"] = fs
                container = self.base / f"container-{index}"
                self.env["FLUXER_CONTAINER_DIR"] = str(container)
                self.success("setup", DOMAIN, str(self.mnt / f"nand/fs-{index}"), NAS_IP)

    def test_shares_that_the_mover_empties_are_refused(self):
        (self.shares / "media.cfg").write_text('shareUseCache="yes"\nshareCachePool="nand"\nshareCachePool2=""\n')
        self.assertEqual(self.setup_error(self.mnt / "nand/media/fluxer"),
                         "The mover moves the files of the share media off nand. Choose a share that stays on that "
                         "device, such as appdata.")
        (self.shares / "system.cfg").write_text('shareUseCache="prefer"\nshareCachePool="nand"\n')
        self.assertEqual(self.setup_error(self.mnt / "disk1/system/fluxer"),
                         "The mover moves the files of the share system off disk1. Choose a share that stays on that "
                         "device, such as appdata.")
        # prefer moves files from the secondary pool back to the primary pool.
        (self.shares / "games.cfg").write_text('shareUseCache="prefer"\nshareCachePool="nand"\nshareCachePool2="zfs-capacity"\n')
        self.assertEqual(self.setup_error(self.mnt / "zfs-capacity/games/fluxer"),
                         "The mover moves the files of the share games off zfs-capacity. Choose a share that stays on "
                         "that device, such as appdata.")
        # A share whose primary pool is another device, or one that only fills the array, stays put.
        self.success("setup", DOMAIN, str(self.mnt / "zfs-capacity/media/fluxer"), NAS_IP)
        self.env["FLUXER_CONTAINER_DIR"] = str(self.base / "second")
        self.success("setup", DOMAIN, str(self.mnt / "disk1/media/fluxer"), NAS_IP)

    def test_new_folder_must_be_empty_and_outside_the_fluxer_folders(self):
        self.data.mkdir(parents=True)
        (self.data / "old.txt").write_text("data")
        self.assertEqual(self.setup_error(self.data), f"The folder {self.data} already has files. Choose a new or empty folder.")
        (self.data / "old.txt").unlink()
        for name in ("lost+found", ".zfs", ".snapshots"):
            (self.data / name).mkdir()
        user_container = self.mnt / "user/appdata/fluxer-container"
        self.env["FLUXER_CONTAINER_DIR"] = str(user_container)
        self.env["FLUXER_PROJECT_DIR"] = str(self.mnt / "user/appdata/fluxer")
        expected = (f"The data folder cannot be inside the Fluxer folders {user_container} or "
                    f"{self.mnt}/user/appdata/fluxer. Choose another folder.")
        for path in (self.mnt / "nand/appdata/fluxer-container/data", self.mnt / "nand/appdata/fluxer/fluxer-data",
                     user_container / "data"):
            with self.subTest(path=path):
                result = self.call("setup", DOMAIN, str(path), NAS_IP)
                self.assertEqual(result.returncode, 1)
                if path.is_relative_to(self.mnt / "user"):
                    self.assertIn("Fluxer cannot keep its data in", result.stderr)
                else:
                    self.assertEqual(result.stderr.strip(), expected)
        self.success("setup", DOMAIN, str(self.data), NAS_IP)
        self.assertEqual(sorted(path.name for path in self.data.iterdir()), [".snapshots", ".zfs", "lost+found"])

    def test_classic_data_folder_is_refused_for_the_move(self):
        # Setup runs only without a classic project, so check the rule as the move calls it.
        classic_data = self.mnt / "nand/classic-data"
        self.classic_project()
        (self.project / ".env").write_text(f"FLUXER_DATA_DIR='{classic_data}'\n")
        expected = (f"The data folder cannot be inside the data folder of the old containers, {classic_data}. "
                    "Choose another folder.")
        for path in (classic_data, classic_data / "fluxer", self.mnt / "user/classic-data/fluxer"):
            with self.subTest(path=path):
                result = self.run_function("data_folder_error", str(path), "new")
                self.assertEqual(result.returncode, 0, result.stderr)
                if path.is_relative_to(self.mnt / "user"):
                    self.assertIn("Fluxer cannot keep its data in", result.stdout)
                else:
                    self.assertEqual(result.stdout, expected)
        self.assertEqual(self.run_function("data_folder_error", str(classic_data / "fluxer")).stdout, "",
                         "Without new, only the location rules apply")
        self.assertEqual(self.run_function("data_folder_error", str(self.data), "new").stdout, "")
        (self.project / ".env").write_text(f"FLUXER_DATA_DIR='{self.mnt}/user/appdata/fluxer/data'\n")
        self.assertEqual(self.run_function("data_folder_error", str(self.mnt / "nand/appdata/fluxer/data/new"), "new").stdout,
                         f"The data folder cannot be inside the data folder of the old containers, "
                         f"{self.mnt}/user/appdata/fluxer/data. Choose another folder.",
                         "A classic data folder on /mnt/user also covers the same folder on its pool")

    def test_location_note_names_only_array_disks(self):
        for path, note in ((self.mnt / "disk1/appdata/fluxer-data", "The data folder is on the array disk disk1."),
                           (self.mnt / "nand/appdata/fluxer-data", ""), (self.base / "disk1/fluxer", "")):
            with self.subTest(path=path):
                result = self.run_function("data_location_note", str(path))
                self.assertEqual(result.returncode, 0)
                self.assertTrue(result.stdout.startswith(note) and (bool(note) == bool(result.stdout)), result.stdout)

    def test_array_disk_works_with_a_status_note(self):
        data = self.mnt / "disk2/appdata/fluxer-data"
        self.setup_instance(data=data, start=True)
        self.assertIn("The data folder is on the array disk disk2. The array is slower, and Fluxer waits while the "
                      "disk spins up. A pool, such as an SSD, keeps chat fast.\n", self.success("status").stdout)


class SetupTests(ContainerTestCase):
    def test_setup_writes_private_project_files_and_the_data_folder(self):
        result = self.success("setup", DOMAIN, str(self.data), NAS_IP)
        self.assertEqual(result.stdout, "Settings saved. Fluxer stays stopped until you select Start Fluxer.\n")
        self.assertEqual(mode(self.container), 0o700)
        for name in (".unraid", "secrets"):
            self.assertEqual(mode(self.container / name), 0o700, name)
        token = self.container / "secrets/cloudflare-tunnel-token"
        self.assertEqual((token.read_bytes(), mode(token)), (b"", 0o600))
        self.assertEqual((self.container / "compose.yaml").read_bytes(), (BUNDLE / "compose.yaml").read_bytes())
        self.assertEqual((self.container / ".env").read_text(), (
            "# Managed by the Fluxer plugin for Unraid. Setup, the move and upgrades write this file.\n"
            "# Start sets CLOUDFLARED_IMAGE to the bundled image. Change only FLUXER_NAS_IP and FLUXER_DATA_FOLDER.\n"
            f"FLUXER_RELEASE={BUNDLED}\nFLUXER_IMAGE={BUNDLED_IMAGE}\nCLOUDFLARED_IMAGE={BUNDLED_CLOUDFLARED}\n"
            f"FLUXER_DATA_FOLDER={self.data}\nFLUXER_NAS_IP={NAS_IP}\n"))
        self.assertEqual((self.container / "fluxer.env").read_text(), FLUXER_ENV)
        for name in (".env", "fluxer.env", "compose.yaml"):
            self.assertEqual(mode(self.container / name), 0o600, name)
        self.assertTrue(self.data.is_dir())
        self.assertEqual(mode(self.data), 0o700)
        self.assertEqual((self.data.stat().st_uid, self.data.stat().st_gid), (os.getuid(), os.getgid()))
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertEqual(self.info()["layout"], "container")
        self.assertEqual([call for call in self.docker_calls() if call[0] != "ps"], [], "Setup starts nothing")
        self.assertFalse((self.container / ".unraid/autostart").exists())

    @unittest.skipUnless(os.geteuid() == 0, "Only root can give a folder to the Fluxer user.")
    def test_setup_gives_the_data_folder_to_the_fluxer_user(self):
        del self.env["FLUXER_TEST_DATA_OWNER"]
        self.success("setup", DOMAIN, str(self.data), NAS_IP)
        self.assertEqual((self.data.stat().st_uid, self.data.stat().st_gid, mode(self.data)), (65532, 65532, 0o700))

    def test_setup_refuses_existing_settings(self):
        self.setup_instance()
        before = (self.container / "fluxer.env").read_bytes()
        self.failure("setup", "other.example.com", str(self.mnt / "nand/other"), NAS_IP, message="Fluxer already has settings.")
        self.assertEqual((self.container / "fluxer.env").read_bytes(), before)
        self.assertFalse((self.mnt / "nand/other").exists())
        shutil.rmtree(self.container)
        self.classic_project()
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message="Fluxer already has settings.")

    def test_setup_validates_the_domain_and_the_nas_address(self):
        for domain, message in (("Chat.Example.com", "Enter a lowercase domain"), ("https://chat.example.com", "Enter a lowercase domain"),
                                ("chat..example.com", "The domain contains an empty label."),
                                ("-chat.example.com", "The domain contains an invalid label."), ("localhost", "Enter a lowercase domain")):
            with self.subTest(domain=domain):
                self.failure("setup", domain, str(self.data), NAS_IP, message=message)
        for address, message in (("203.0.113.10", "Use the private LAN address of the NAS."),
                                 ("192.168.001.10", "Enter the NAS address without leading zeros."),
                                 ("192.168.1.256", "The NAS address contains an invalid IPv4 octet."),
                                 ("nas.local", "Enter the private LAN IPv4 address of the NAS."),
                                 ("192.168.1.11", "The LAN address 192.168.1.11 does not belong to this NAS.")):
            with self.subTest(address=address):
                self.failure("setup", DOMAIN, str(self.data), address, message=message)
        self.assertFalse(self.container.exists())
        self.assertFalse(self.data.exists())
        for index, address in enumerate(("10.20.30.40", "172.16.20.30", "100.64.2.3")):
            with self.subTest(address=address):
                self.env.update(FAKE_NAS_IP=address, FLUXER_CONTAINER_DIR=str(self.base / f"c{index}"))
                self.success("setup", DOMAIN, str(self.mnt / f"nand/d{index}"), address)

    def test_setup_refuses_taken_container_names(self):
        for name in ("fluxer", "fluxer-cloudflared"):
            with self.subTest(name=name):
                self.scenario(foreign=[{"name": name, "project": "other", "working_dir": "/somewhere"}])
                self.failure("setup", DOMAIN, str(self.data), NAS_IP,
                             message=f"A container named {name} exists that the Fluxer plugin did not make.")
                self.assertFalse(self.container.exists())
        # The containers of this project, or of another project with other names, are fine.
        self.scenario(foreign=[{"name": "fluxer", "project": "fluxer-container", "working_dir": str(self.container)},
                               {"name": "fluxer-api-1", "project": "fluxer", "working_dir": str(self.project)}])
        self.success("setup", DOMAIN, str(self.data), NAS_IP)

    def test_setup_needs_docker(self):
        self.scenario(docker_stopped=True)
        self.update_docker(lambda state: state.update(containers={}))
        (self.fakebin / "docker").write_text("#!/bin/sh\nexit 1\n")
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message="Cannot list the Docker containers.")
        self.assertFalse(self.container.exists())

    def test_setup_uses_an_empty_folder_and_refuses_one_with_files(self):
        self.container.mkdir(parents=True)
        self.container.chmod(0o777)
        self.success("setup", DOMAIN, str(self.data), NAS_IP)
        self.assertEqual(mode(self.container), 0o700)
        other = self.base / "appdata/other"
        other.mkdir()
        (other / "keep.txt").write_text("keep")
        self.env["FLUXER_CONTAINER_DIR"] = str(other)
        self.failure("setup", DOMAIN, str(self.mnt / "nand/second"), NAS_IP,
                     message=f"The folder {other} already has files. Move them away, then retry.")
        self.assertEqual(sorted(path.name for path in other.iterdir()), ["keep.txt"])
        link = self.base / "appdata/link"
        link.symlink_to(self.base / "appdata/elsewhere")
        self.env["FLUXER_CONTAINER_DIR"] = str(link)
        self.failure("setup", DOMAIN, str(self.mnt / "nand/third"), NAS_IP)
        self.assertFalse((self.base / "appdata/elsewhere").exists())

    def test_failed_setup_removes_what_it_created(self):
        (self.plugin / "container/compose.yaml").unlink()
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message="The bundled compose.yaml is missing.")
        self.assertFalse(self.container.exists())
        self.assertFalse(self.data.exists())
        self.assertEqual(self.info()["layout"], "none")
        shutil.copy2(BUNDLE / "compose.yaml", self.plugin / "container/compose.yaml")
        (self.plugin / "container/release.json").write_text('{"release": "bad"}')
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message="The bundled release file is missing or invalid.")
        self.assertFalse(self.container.exists())

    def test_failed_setup_leaves_an_empty_folder_empty(self):
        self.container.mkdir(parents=True)
        self.container.chmod(0o777)
        (self.plugin / "container/compose.yaml").unlink()
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message="The bundled compose.yaml is missing.")
        self.assertEqual(list(self.container.iterdir()), [])
        self.assertFalse(self.data.exists())
        self.assertEqual(self.info()["layout"], "none")
        shutil.copy2(BUNDLE / "compose.yaml", self.plugin / "container/compose.yaml")
        self.success("setup", DOMAIN, str(self.data), NAS_IP)
        self.assertEqual(self.info()["layout"], "container")

    def test_failed_setup_empties_only_the_folder_that_it_used(self):
        # Another user puts another folder at the path of the Fluxer folder while the setup runs.
        self.container.mkdir(parents=True)
        moved = self.base / "appdata/moved-away"
        chown = self.fakebin / "chown"
        chown.write_text(
            "#!/bin/bash\n"
            f'if [ "$3" = "{self.data}" ]; then\n'
            f'  mv -- "{self.container}" "{moved}" && mkdir -- "{self.container}" && echo keep > "{self.container}/keep.txt"\n'
            "  exit 1\n"
            "fi\n"
            f'exec {shutil.which("chown")} "$@"\n')
        chown.chmod(0o755)
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message=f"Cannot give the data folder {self.data} to the Fluxer user.")
        self.assertEqual(sorted(path.name for path in self.container.iterdir()), ["keep.txt"], "The other folder stays as it is")
        self.assertEqual(list(moved.iterdir()), [], "The folder that the setup used is empty again")
        self.assertFalse(self.data.exists())

    def test_setup_waits_for_the_lock(self):
        self.hold_lock()
        self.failure("setup", DOMAIN, str(self.data), NAS_IP, message=BUSY)
        self.assertFalse(self.container.exists())


class CheckStartStopTests(ContainerTestCase):
    def test_check_reports_each_problem(self):
        self.success("setup", DOMAIN, str(self.data), NAS_IP)
        self.failure("check", message="Save the Cloudflare Tunnel token before you start Fluxer.")
        self.failure("start", message="Save the Cloudflare Tunnel token before you start Fluxer.")
        token = self.container / "secrets/cloudflare-tunnel-token"
        token.write_text(TUNNEL_TOKEN)
        token.chmod(0o600)
        self.assertEqual(self.success("check").stdout, "Fluxer is ready to start.\n")
        self.data.rmdir()
        self.failure("check", message=f"The data folder {self.data} is missing. Check that its pool or disk is mounted.")
        self.data.mkdir(mode=0o700)
        self.touch_private(self.container / ".unraid/initialized")
        self.failure("check", message=f"The data folder {self.data} is empty. Check that its pool or disk is mounted, "
                                      "or restore a backup.")
        (self.data / "lost+found").mkdir()
        self.failure("check", message="is empty")
        (self.data / "postgres").mkdir()
        self.success("check")
        self.env["FAKE_MOUNTS"] = ""
        self.failure("check", message=f"{self.mnt}/nand is not mounted.")
        self.assertEqual(self.compose_calls(), [["config", "--format", "json"]] * 2)

    def test_check_refuses_a_moved_data_mount_and_other_names(self):
        self.setup_instance()
        for patch in ({"services": {"fluxer": {"volumes": [{"type": "bind", "source": "/mnt/user/other",
                                                             "target": "/var/lib/fluxer"}]}}},
                      {"services": {"fluxer": {"volumes": [{"type": "volume", "source": "fluxer-data",
                                                             "target": "/var/lib/fluxer"}]}}},
                      {"services": {"fluxer": {"container_name": "chat"}}}, {"name": "other"}):
            with self.subTest(patch=patch):
                self.scenario(config_patch=patch)
                self.failure("check", message=f"Docker Compose must mount the data folder {self.data} at /var/lib/fluxer")
                self.failure("start")
        self.scenario(config_patch={}, config_fail=True)
        result = self.failure("check", message="Docker Compose cannot read the Fluxer settings.")
        self.assertIn("[hidden]", result.stdout, "The Compose error reaches the log without secrets")
        self.assertNotIn(["up", "-d"], self.compose_calls())

    def test_check_refuses_open_files_links_and_foreign_containers(self):
        self.setup_instance()
        for name, file_mode in ((".env", 0o640), ("fluxer.env", 0o604), ("secrets", 0o750), (".unraid", 0o701),
                                ("compose.yaml", 0o620), (".", 0o757)):
            with self.subTest(path=name):
                path = self.container / name
                original = mode(path)
                path.chmod(file_mode)
                result = self.failure("check", message="Other users can read or change files in the Fluxer folder.")
                fix = result.stderr.split("then retry: ", 1)[1].strip()
                self.assertTrue(fix.startswith(f"cd {self.container} && find . ! -type l -exec chown"), fix)
                fixed = subprocess.run(["bash", "-c", fix], capture_output=True, text=True)
                self.assertEqual(fixed.returncode, 0, fixed.stderr)
                self.success("check")
                path.chmod(original)
        (self.container / "linked").symlink_to(self.base)
        self.failure("check", message=f"The Fluxer folder contains a symbolic link: {self.container}/linked.")
        (self.container / "linked").unlink()
        self.scenario(foreign=[{"name": "fluxer-cloudflared", "project": "fluxer-container", "working_dir": "/elsewhere"}])
        self.failure("start", message="A container named fluxer-cloudflared exists that the Fluxer plugin did not make.")
        self.assertNotIn(["up", "-d"], self.compose_calls())

    def test_start_runs_compose_and_records_the_result(self):
        self.setup_instance()
        result = self.success("start", REQUEST_ID)
        self.assertRegex(result.stdout, rf"^{DATED} Start: Started.\n")
        self.assertRegex(result.stdout, rf"\n{DATED} Start: Fluxer start completed. Fluxer can need up to 5 minutes to "
                                        r"become healthy.\n$")
        self.assertIn("diagnostic: tunnel token [hidden]", result.stdout, "Docker output reaches the log, redacted")
        self.assertIn(f"diagnostic: FLUXER_EMAIL_SMTP_PASSWORD=[hidden]", result.stdout)
        self.assertIn(f"diagnostic: FLUXER_SECRET_KEY_BASE=[hidden]", result.stdout)
        self.assertEqual(self.compose_calls(), [["config", "--format", "json"], ["ps", "-a", "-q", "cloudflared"], ["up", "-d"]])
        record = self.action_record()
        self.assertEqual({key: record[key] for key in ("action", "state", "request_id", "exit_code", "message")},
                         {"action": "start", "state": "completed", "request_id": REQUEST_ID, "exit_code": 0,
                          "message": "Fluxer start completed. Fluxer can need up to 5 minutes to become healthy."})
        self.assertTrue((self.container / ".unraid/autostart").exists())
        self.assertEqual(mode(self.container / ".unraid/autostart"), 0o600)
        self.assertEqual(self.container_state("fluxer")["status"], "running")
        self.assertEqual(self.container_state("fluxer-cloudflared")["image"], BUNDLED_CLOUDFLARED)

    def test_start_replaces_a_changed_compose_file_and_keeps_the_old_one(self):
        self.setup_instance()
        compose = self.container / "compose.yaml"
        compose.write_text(compose.read_text() + "# local edit\n")
        result = self.success("start")
        self.assertRegex(result.stdout, rf"\n{DATED} Start: Replaced compose.yaml with the bundled copy. The old file is now "
                                        r"compose.yaml.replaced. Put your own changes in compose.override.yaml.\n")
        self.assertEqual(compose.read_bytes(), (BUNDLE / "compose.yaml").read_bytes())
        self.assertTrue((self.container / "compose.yaml.replaced").read_text().endswith("# local edit\n"))
        result = self.success("start")
        self.assertNotIn("Replaced compose.yaml", result.stdout)

    def update_bundled_compose(self, change):
        """Change the bundled compose.yaml, as a plugin update does."""
        bundled = self.plugin / "container/compose.yaml"
        bundled.write_text(bundled.read_text() + change)
        return bundled

    def test_start_quietly_updates_a_compose_file_that_the_plugin_wrote(self):
        self.setup_instance()
        compose = self.container / "compose.yaml"
        record = self.container / ".unraid/compose.yaml.sha256"
        self.assertEqual(record.read_text(), hashlib.sha256(compose.read_bytes()).hexdigest() + "\n")
        self.assertEqual(mode(record), 0o600)
        self.success("start")
        bundled = self.update_bundled_compose("# a change in the plugin update\n")
        result = self.success("start")
        self.assertEqual(compose.read_bytes(), bundled.read_bytes())
        self.assertFalse((self.container / "compose.yaml.replaced").exists())
        self.assertNotIn("Replaced compose.yaml", result.stdout)
        self.assertEqual(len(re.findall(rf"^{DATED} Start: Updated compose.yaml to the bundled copy of this plugin "
                                        r"version.\n", result.stdout, re.MULTILINE)), 1)
        self.assertEqual(record.read_text(), hashlib.sha256(bundled.read_bytes()).hexdigest() + "\n")
        self.assertNotIn("Updated compose.yaml", self.success("start").stdout)
        # A file that the owner changed stays as compose.yaml.replaced.
        compose.write_text(compose.read_text() + "# local edit\n")
        bundled = self.update_bundled_compose("# another plugin update\n")
        result = self.success("start")
        self.assertIn("Replaced compose.yaml with the bundled copy. The old file is now compose.yaml.replaced.", result.stdout)
        self.assertNotIn("Updated compose.yaml", result.stdout)
        self.assertTrue((self.container / "compose.yaml.replaced").read_text().endswith("# local edit\n"))
        self.assertEqual(compose.read_bytes(), bundled.read_bytes())
        (self.container / "compose.yaml.replaced").unlink()
        # An install from before the record keeps the file of an earlier plugin as compose.yaml.replaced.
        record.unlink()
        bundled = self.update_bundled_compose("# a third plugin update\n")
        result = self.success("start")
        self.assertIn("Replaced compose.yaml with the bundled copy.", result.stdout)
        self.assertTrue((self.container / "compose.yaml.replaced").exists())
        self.assertEqual(record.read_text(), hashlib.sha256(bundled.read_bytes()).hexdigest() + "\n")

    def test_start_updates_the_cloudflared_image_of_an_existing_install(self):
        self.start_with_an_earlier_plugin()
        env = self.container / ".env"
        before = env.read_text()
        self.assertIn(f"CLOUDFLARED_IMAGE={OLD_CLOUDFLARED}\n", before)
        self.assertEqual(self.container_state("fluxer-cloudflared")["image"], OLD_CLOUDFLARED)
        self.clear_docker_log()
        result = self.success("start")
        self.assertEqual(len(re.findall(rf"^{DATED} Start: Updated cloudflared to "
                                        rf"{re.escape(BUNDLED_CLOUDFLARED.split('@')[0])}.\n", result.stdout, re.MULTILINE)), 1)
        after = before.replace(f"CLOUDFLARED_IMAGE={OLD_CLOUDFLARED}\n", f"CLOUDFLARED_IMAGE={BUNDLED_CLOUDFLARED}\n")
        self.assertEqual(env.read_text(), after, "Start changes only the cloudflared image and keeps the release")
        self.assertEqual(mode(env), 0o600)
        self.assertEqual(self.container_state("fluxer-cloudflared")["image"], BUNDLED_CLOUDFLARED)
        self.assertEqual(self.container_state("fluxer")["image"], OLD_IMAGE)
        self.assertEqual([event["image"] for event in self.events("image_rm")], [OLD_CLOUDFLARED])
        self.assertEqual(self.info()["release"]["installed"], OLD_RELEASE)
        self.assertEqual([event["image"] for event in self.events("pull")], [BUNDLED_CLOUDFLARED])
        result = self.success("start")
        self.assertNotIn("Updated cloudflared", result.stdout)
        self.assertEqual(env.read_text(), after)
        self.assertEqual([event["image"] for event in self.events("pull")], [BUNDLED_CLOUDFLARED])

    def test_start_keeps_the_old_cloudflared_image_when_the_new_one_cannot_be_downloaded(self):
        # Compose starts nothing when it cannot download an image, as at an automatic start without internet access.
        self.start_with_an_earlier_plugin()
        env = self.container / ".env"
        before = env.read_text()
        self.success("stop")
        self.scenario(pull_fail=[BUNDLED_CLOUDFLARED])
        result = self.success("start")
        self.assertEqual(len(re.findall(rf"^{DATED} Start: Cannot download the new cloudflared image. Fluxer starts "
                                        r"with the old one. The next Start tries again.\n", result.stdout, re.MULTILINE)), 1)
        self.assertNotIn("Updated cloudflared", result.stdout)
        self.assert_no_secrets(result.stdout + result.stderr)
        self.assertEqual(env.read_text(), before)
        self.assertEqual(self.container_state()["status"], "running")
        self.assertEqual(self.container_state("fluxer-cloudflared")["image"], OLD_CLOUDFLARED)
        self.assertEqual(self.events("image_rm"), [])
        # The next Start with internet access brings the new image.
        self.scenario(pull_fail=[])
        result = self.success("start")
        self.assertRegex(result.stdout, rf"\n{DATED} Start: Updated cloudflared to {re.escape(BUNDLED_CLOUDFLARED.split('@')[0])}.\n")
        self.assertEqual(self.container_state("fluxer-cloudflared")["image"], BUNDLED_CLOUDFLARED)
        self.assertEqual([event["image"] for event in self.events("image_rm")], [OLD_CLOUDFLARED])

    def test_new_tunnel_token_recreates_only_an_existing_cloudflared(self):
        self.setup_instance()
        marker = self.container / ".unraid/tunnel-token-changed"
        self.touch_private(marker)
        self.success("start")
        self.assertFalse(marker.exists())
        self.assertNotIn(["up", "-d", "--force-recreate", "cloudflared"], self.compose_calls())
        self.touch_private(marker)
        self.clear_docker_log()
        self.success("start")
        self.assertEqual(self.compose_calls()[-1], ["up", "-d", "--force-recreate", "cloudflared"])
        self.assertFalse(marker.exists())

    def test_failed_start_keeps_fluxer_stopped_and_reports_compose(self):
        self.setup_instance()
        self.touch_private(self.container / ".unraid/tunnel-token-changed")
        self.scenario(up_fail=True)
        result = self.failure("start", REQUEST_ID)
        self.assertIn("failed to set up container networking", result.stdout)
        record = self.action_record()
        self.assertEqual((record["state"], record["message"]), ("failed", "Docker Compose could not start Fluxer (exit code 1)."))
        self.assertIn("Start: Failed. Docker Compose could not start Fluxer (exit code 1).", result.stdout)
        self.assertFalse((self.container / ".unraid/autostart").exists())
        self.assertTrue((self.container / ".unraid/tunnel-token-changed").exists())

    def test_start_gives_an_empty_data_folder_to_fluxer(self):
        self.setup_instance()
        (self.data / "secrets.env").unlink()
        self.data.chmod(0o755)
        self.success("start")
        self.assertEqual(mode(self.data), 0o700)
        (self.data / "postgres").mkdir()
        self.data.chmod(0o750)
        self.success("start")
        self.assertEqual(mode(self.data), 0o750, "Start changes only an empty data folder")

    def test_stop_keeps_data_and_turns_off_autostart(self):
        self.setup_instance(start=True)
        result = self.success("stop", REQUEST_ID)
        self.assertIn(f"Fluxer stopped. Its data stays in {self.data}.", result.stdout)
        self.assertEqual(self.compose_calls()[-1], ["stop", "--timeout", "130"])
        self.assertFalse((self.container / ".unraid/autostart").exists())
        self.assertEqual(self.container_state("fluxer")["status"], "exited")
        record = self.action_record()
        self.assertEqual((record["action"], record["state"], record["message"]),
                         ("stop", "completed", f"Fluxer stopped. Its data stays in {self.data}."))

    def test_autostart_starts_only_after_a_start(self):
        self.setup_instance()
        result = self.success("autostart")
        self.assertEqual(result.stdout, "")
        self.assertNotIn(["up", "-d"], self.compose_calls())
        self.success("start")
        self.success("stop")
        self.assertEqual(self.success("autostart").stdout, "")
        self.success("start")
        self.clear_docker_log()
        result = self.success("autostart")
        self.assertRegex(result.stdout, rf"^{DATED} Automatic start: Started.\n")
        self.assertEqual(self.compose_calls()[-1], ["up", "-d"])
        self.assertEqual((self.action_record()["action"], self.action_record()["state"]), ("autostart", "completed"))

    def test_moved_layout_runs_the_single_container(self):
        self.classic_project()
        self.setup_instance_for_move()
        self.move_record("moved", moved_at="2026-12-02T08:00:00Z")
        self.success("start")
        self.assertEqual(self.compose_calls()[-1], ["up", "-d"])
        self.assertIn("Finish the move in Settings > Fluxer when you have checked your instance.\n",
                      self.success("status").stdout)
        self.success("stop")

    def setup_instance_for_move(self):
        """Write the container project as the move does, next to a classic project."""
        project, self.project = self.project, self.base / "missing-classic"
        self.env["FLUXER_PROJECT_DIR"] = str(self.project)
        self.setup_instance()
        self.project = project
        self.env["FLUXER_PROJECT_DIR"] = str(project)

    def test_setup_token_needs_a_running_fluxer(self):
        self.setup_instance()
        self.failure("setup_token", message="Start Fluxer before you show the setup token.")
        self.success("start")
        self.assertEqual(self.success("setup_token").stdout, SETUP_TOKEN + "\n")
        self.scenario(setup_token="")
        self.failure("setup_token", message="Fluxer did not return a setup token.")

    def test_setup_token_after_the_first_admin_says_to_sign_in(self):
        self.setup_instance(start=True)
        admin = "The admin account exists, so the setup token no longer works. Sign in with that account."
        for progress in ("admin", "done"):
            with self.subTest(progress=progress):
                self.scenario(setup_progress=progress)
                result = self.failure("setup_token")
                self.assertEqual(result.stderr, admin + "\n")
        self.scenario(setup_progress=None)
        # A restored backup has its admin account.
        chosen = self.write_backup(backup_name("20261201-030000"))
        self.success("backup_restore", f"data/{chosen.name}")
        self.assertEqual(self.failure("setup_token").stderr, admin + "\n")
        self.success("stop")
        self.failure("setup_token", message="Start Fluxer before you show the setup token.")

    def test_classic_setup_token_comes_from_the_classic_settings(self):
        self.classic_project()
        self.assertEqual(self.success("setup_token").stdout, "classic-setup-token-value\n")
        self.assertEqual(self.docker_calls(), [])


class DockerStopTests(ContainerTestCase):
    """The stopping_docker hook. Unraid stops only its template containers, so the plugin stops Fluxer."""

    def shutdown_timeout(self, value):
        (self.base / "var.ini").write_text(f'shutdownTimeout="{value}"\nfsState="Started"\n')

    def array_stop_began(self, seconds_ago):
        (self.base / "array-stopping").write_text(f"{int(time.time()) - seconds_ago}\n")

    def docker_stop_calls(self):
        return [call for call in self.docker_calls() if call[:1] == ["stop"]]

    def assert_time_left(self, value, budget):
        # The time limit counts down from the budget while the hook runs.
        self.assertTrue(value.isdigit() and budget - 5 <= int(value) <= budget, value)

    def test_stops_the_tunnel_then_fluxer_and_keeps_automatic_start(self):
        self.setup_instance(start=True)
        self.shutdown_timeout(90)
        self.clear_docker_log()
        result = self.success("docker_stopping")
        # The default shutdown time-out of 90 seconds leaves 50 for the whole stop. A second can pass meanwhile.
        started = r"Docker stop: Stopping the Fluxer containers within (?:49|50) seconds\."
        message = "Docker stop: Stopped the Fluxer containers before Unraid stopped Docker, in "
        self.assertRegex(result.stdout, rf"^{DATED} {started}\n")
        self.assertRegex(result.stdout, rf"\n{DATED} {message}\d+ seconds?\.\n\Z")
        self.assertIn("[hidden]", result.stdout, "Compose output reaches the log without secret values")
        # A reboot clears the log. A copy of the syslog can keep these lines.
        self.assertRegex(self.syslog.read_text(),
                         rf"^-t fluxer-unraid -- {started}\n-t fluxer-unraid -- {message}\d+ seconds?\.\n\Z")
        # cloudflared waits up to 30 seconds for open connections, so it gets 5 seconds first.
        tunnel = self.events("docker_stop")
        self.assertEqual([(event["containers"], event["time"]) for event in tunnel], [(["fluxer-cloudflared"], "5")])
        self.assertEqual(self.docker_stop_calls()[0][:2], ["stop", "-t"])
        kinds = [event["kind"] for event in self.events() if event["kind"] in ("docker_stop", "stop")]
        self.assertEqual(kinds, ["docker_stop", "stop"], "The tunnel stops before Compose stops Fluxer")
        compose = self.compose_calls()
        self.assertEqual([call[:2] for call in compose], [["stop", "--timeout"]])
        self.assert_time_left(compose[0][2], 50)
        stop = [json.loads(line) for line in self.docker_log.read_text().splitlines()
                if json.loads(line).get("args", [])[:2] == ["compose", "stop"]]
        self.assertEqual(stop[0]["cwd"], str(self.container))
        for name in ("fluxer", "fluxer-cloudflared"):
            self.assertEqual(self.container_state(name)["status"], "exited")
        self.assertTrue((self.container / ".unraid/autostart").exists(), "Fluxer starts again with Docker")
        self.clear_docker_log()
        self.assertRegex(self.success("autostart").stdout, rf"^{DATED} Automatic start: Started.\n")
        self.assertEqual(self.container_state()["status"], "running")

    def test_the_stop_time_fits_in_the_unraid_shutdown_timeout(self):
        # Unraid forces a shutdown after its time-out. The stop gets that time less 40 seconds for the rest of the
        # array stop, between 15 and 140 seconds. 0 means no time-out.
        for value, expected in (("90", "50"), ("300", "140"), ("180", "140"), ("170", "130"), ("120", "80"),
                                ("60", "20"), ("40", "15"), ("1", "15"), ("0", "140"), ("", "50"), ("ninety", "50"),
                                ("090", "50"), ("-5", "50"), ("1234567", "50")):
            with self.subTest(value=value):
                self.shutdown_timeout(value)
                result = self.run_function("docker_stop_budget")
                self.assertEqual((result.returncode, result.stdout), (0, expected), result.stderr)
        (self.base / "var.ini").unlink()
        self.assertEqual(self.run_function("docker_stop_budget").stdout, "50")

    def test_the_stop_time_leaves_out_what_the_array_stop_used_before(self):
        # Unraid stops VMs first, within the same time-out. event/stopping notes when the array stop began.
        self.shutdown_timeout(90)
        for seconds_ago, low, high in ((0, 49, 50), (20, 29, 30), (45, 15, 15), (89, 15, 15)):
            with self.subTest(seconds_ago=seconds_ago):
                self.array_stop_began(seconds_ago)
                value = int(self.run_function("docker_stop_budget").stdout)
                self.assertTrue(low <= value <= high, value)
        # A time from an earlier array stop, from the future, or that Unraid could not have written does not count.
        for began in (str(int(time.time()) - 600), str(int(time.time()) + 600), "soon", "", "1e9"):
            with self.subTest(began=began):
                (self.base / "array-stopping").write_text(began)
                self.assertEqual(self.run_function("docker_stop_budget").stdout, "50")
        self.shutdown_timeout(0)
        self.array_stop_began(300)
        self.assertEqual(self.run_function("docker_stop_budget").stdout, "140")

    def test_other_array_stops_give_fluxer_its_full_stop_time(self):
        # Only a reboot or a shutdown limits the array stop. Then rc.6 runs rc.local_shutdown, and the runlevel is
        # 0 or 6. A stop from the Main page has no limit.
        self.shutdown_timeout(90)
        self.array_stop_began(60)
        for runlevel, process, expected in (
                ("3 6", "", "15"), ("3 0", "", "15"), ("N 3", "", "140"), ("", "", "140"),
                ("N 3", "/bin/bash /etc/rc.d/rc.local_shutdown stop", "15"), ("N 3", "/bin/bash /etc/rc.d/rc.6", "15"),
                ("N 3", "/bin/bash /etc/rc.d/rc.0", "15"), ("N 3", "/bin/bash /etc/rc.d/rc.docker stop", "140"),
                ("N 3", "/bin/bash /etc/rc.d/rc.60", "140")):
            with self.subTest(runlevel=runlevel, process=process):
                self.env.update(FAKE_RUNLEVEL=runlevel, FAKE_PROCESS=process)
                self.assertEqual(self.run_function("docker_stop_budget").stdout, expected)

    def test_uses_the_time_of_the_array_stop_once(self):
        self.setup_instance(start=True)
        self.shutdown_timeout(90)
        self.array_stop_began(20)
        self.clear_docker_log()
        self.success("docker_stopping")
        self.assert_time_left(self.compose_calls()[0][2], 30)
        self.assertFalse((self.base / "array-stopping").exists(), "The next array stop writes a new time")

    def test_the_time_outs_count_down_to_the_end_of_the_stop(self):
        # The container time-outs end with the stop, and each Docker command ends soon after its time-out, so the
        # hook stays within Unraid's shutdown time-out.
        result = self.run_function("eval", "docker_stop_deadline=$((SECONDS + 30)); docker_stop_left 5; echo; "
                                           "docker_stop_left 130; echo; docker_stop_left 10")
        lines = result.stdout.splitlines()
        self.assertEqual((lines[0], lines[2]), ("5", "10"))
        self.assertIn(lines[1], ("29", "30"))
        result = self.run_function("eval", "docker_stop_deadline=$((SECONDS - 20)); docker_stop_left 130")
        self.assertEqual(result.stdout, "1")
        result = self.run_function("eval", "docker_stop_deadline=$((SECONDS - 3)); docker_stop_left 10 5")
        self.assertIn(result.stdout, ("1", "2"))

    def test_stops_fluxer_directly_when_compose_hangs(self):
        self.setup_instance(start=True)
        self.scenario(stop_hang=True)
        self.clear_docker_log()
        started = time.monotonic()
        # The stop time has passed, as after slow VMs. Compose gets 1 second.
        result = self.run_function("eval", f"docker_stop_deadline=$((SECONDS - 9)); move_redact_classic; "
                                           f"docker_stop_project fluxer-container {self.container} "
                                           f"'the Fluxer containers' '' cloudflared")
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Docker stop: Stopping the Fluxer containers within 1 second.\n", result.stdout)
        self.assertIn("Docker stop: Docker Compose could not stop the Fluxer containers. Stopping them directly.\n",
                      result.stdout)
        self.assertIn("Docker stop: Stopped the Fluxer containers before Unraid stopped Docker", result.stdout)
        events = self.events("docker_stop")
        # The tunnel gets what is left, 1 second. Containers that Compose did not stop still get 10 seconds.
        self.assertEqual([(event["containers"], event["time"]) for event in events],
                         [(["fluxer-cloudflared"], "1"), (["fluxer"], "10")])
        self.assertEqual(self.container_state()["status"], "exited")

    def test_does_nothing_when_fluxer_is_not_running(self):
        self.success("docker_stopping")
        self.setup_instance()
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertEqual(result.stdout + result.stderr, "")
        self.assertEqual((self.compose_calls(), self.docker_stop_calls()), ([], []))
        self.success("start")
        self.success("stop")
        self.clear_docker_log()
        self.assertEqual(self.success("docker_stopping").stdout, "")
        self.assertEqual(self.compose_calls(), [])
        self.assertFalse(self.syslog.exists())

    def test_keeps_fluxer_stopped_while_another_action_runs(self):
        # The stop does not wait for the lock. A failed upgrade or restore can start Fluxer again in its cleanup,
        # so the stop repeats until the action ends.
        self.setup_instance(start=True)
        self.clear_docker_log()
        lock = self.hold_lock()

        def wait_for(check, limit=30):
            end = time.monotonic() + limit
            while time.monotonic() < end and not check():
                time.sleep(0.05)

        def action():
            # After the first pass has listed both projects, the action starts Fluxer again.
            wait_for(lambda: sum(call[:1] == ["ps"] for call in self.docker_calls()) >= 3)
            with locked_state(self.state_file) as state:
                state["containers"]["fluxer"]["status"] = "running"
            # It ends after the stop has stopped Fluxer a second time.
            wait_for(lambda: len(self.compose_calls()) >= 2)
            fcntl.flock(lock, fcntl.LOCK_UN)

        worker = threading.Thread(target=action, daemon=True)
        worker.start()
        result = self.success("docker_stopping")
        worker.join(5)
        match = re.search(rf"\n{DATED} Docker stop: Another Fluxer action still runs\. Fluxer stays stopped until it "
                          r"ends, for up to (\d+) seconds\.\n", result.stdout)
        self.assertIsNotNone(match, result.stdout)
        self.assert_time_left(match.group(1), 50)
        self.assertGreaterEqual(result.stdout.count("Docker stop: Stopped the Fluxer containers"), 2)
        self.assertEqual(self.container_state()["status"], "exited")
        self.assertTrue((self.container / ".unraid/autostart").exists())

    def test_the_stop_ends_with_the_stop_time_while_another_action_runs(self):
        self.setup_instance(start=True)
        self.hold_lock()
        started = time.monotonic()
        result = self.run_function("eval", "docker_stop_budget() { printf 3; }; docker_stop_fluxer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(time.monotonic() - started, 15)
        self.assertRegex(result.stdout, r"Fluxer stays stopped until it ends, for up to [123] seconds?\.\n")
        self.assertEqual(self.container_state()["status"], "exited")

    def test_stops_fluxer_again_after_the_other_action_ends(self):
        # The cleanup of the other action can start Fluxer during the last repeat, just before it ends.
        self.setup_instance(start=True)
        # The lock is held for the marker check, the first check, and one repeat.
        script = ('held=0; lock_held() { held=$((held + 1)); (( held <= 3 )); }; '
                  'eval "first_$(declare -f docker_stop_projects)"; calls=0; '
                  'docker_stop_projects() { calls=$((calls + 1)); first_docker_stop_projects "$@"; '
                  'if (( calls == 2 )); then (cd -- "$container_dir" && docker compose up -d >/dev/null 2>&1) || true; fi; '
                  'return 0; }; docker_stop_fluxer; echo "passes $calls"')
        result = self.run_function("eval", script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passes 3\n", result.stdout)
        self.assertEqual(self.container_state()["status"], "exited")

    def test_a_full_log_does_not_end_the_stop(self):
        # Unraid keeps /var/log in a small memory disk, which can fill up.
        self.setup_instance(start=True)
        self.hold_lock()
        result = self.run_function("eval", "exec 8>/dev/full; docker_stop_budget() { printf 4; }; docker_stop_fluxer; "
                                           "echo finished")
        self.assertEqual((result.returncode, result.stdout), (0, "finished\n"), result.stderr)
        self.assertGreater(sum(call[:1] == ["ps"] for call in self.docker_calls()), 6, "The stop repeats")
        self.assertEqual(self.container_state()["status"], "exited")

    def test_turns_on_automatic_start_when_fluxer_ran_without_it(self):
        # Docker used to start running containers again after a reboot. After this stop, only automatic start does.
        self.setup_instance(start=True)
        (self.container / ".unraid/autostart").unlink()
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Turned on automatic start, because the Fluxer containers ran. They start again "
                      "when Docker starts.\n", result.stdout)
        self.assertEqual(stat_mode(self.container / ".unraid/autostart"), 0o600)
        self.assertEqual(self.container_state()["status"], "exited")
        self.success("autostart")
        self.assertEqual(self.container_state()["status"], "running")
        # A stopped Fluxer stays off.
        self.success("stop")
        self.assertEqual(self.success("docker_stopping").stdout, "")
        self.assertFalse((self.container / ".unraid/autostart").exists())

    def test_leaves_automatic_start_to_another_action_that_runs(self):
        # Stop Fluxer removes the marker first, then waits for the containers to stop. A reboot meanwhile must not
        # turn automatic start on again.
        self.setup_instance(start=True)
        (self.container / ".unraid/autostart").unlink()
        self.hold_lock()
        result = self.run_function("eval", "docker_stop_budget() { printf 3; }; docker_stop_fluxer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Turned on automatic start", result.stdout)
        self.assertFalse((self.container / ".unraid/autostart").exists())
        self.assertEqual(self.container_state()["status"], "exited")
        # A Start writes the marker only at its end. A Start that the stop cuts short counts as on.
        state = self.base / "state"
        state.mkdir(mode=0o700, exist_ok=True)
        record = state / "action.json"
        record.write_text(json.dumps({"action": "start", "state": "running", "message": "Fluxer is starting."}))
        record.chmod(0o600)
        self.set_container("fluxer", status="running")
        result = self.run_function("eval", "docker_stop_budget() { printf 3; }; docker_stop_fluxer")
        self.assertIn("Docker stop: Turned on automatic start, because the Fluxer containers ran.", result.stdout)
        self.assertTrue((self.container / ".unraid/autostart").exists())

    def test_a_one_off_container_does_not_turn_on_automatic_start(self):
        # docker compose run makes one-off containers, such as for a restore of a stopped Fluxer.
        self.setup_instance(start=True)
        self.success("stop")
        self.update_docker(lambda state: state["containers"].update({"fluxer-container-fluxer-run-1": {
            **state["containers"]["fluxer"], "name": "fluxer-container-fluxer-run-1", "id": "a" * 64,
            "status": "running", "oneoff": True}}))
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Stopped the Fluxer containers before Unraid stopped Docker", result.stdout)
        self.assertNotIn("Turned on automatic start", result.stdout)
        self.assertFalse((self.container / ".unraid/autostart").exists())
        self.assertEqual(self.container_state("fluxer-container-fluxer-run-1")["status"], "exited")

    def test_stops_the_containers_directly_when_compose_fails(self):
        self.setup_instance(start=True)
        self.scenario(stop_fail=True)
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Docker Compose could not stop the Fluxer containers. Stopping them directly.\n",
                      result.stdout)
        self.assertIn("Docker stop: Stopped the Fluxer containers before Unraid stopped Docker", result.stdout)
        events = self.events("docker_stop")
        self.assertEqual([event["containers"] for event in events], [["fluxer-cloudflared"], ["fluxer"]])
        self.assert_time_left(events[1]["time"], 50)
        self.assertEqual([call[:2] for call in self.docker_stop_calls()], [["stop", "-t"], ["stop", "-t"]])
        for name in ("fluxer", "fluxer-cloudflared"):
            self.assertEqual(self.container_state(name)["status"], "exited")
        self.assertTrue((self.container / ".unraid/autostart").exists())

    def test_reports_containers_that_still_run(self):
        self.setup_instance(start=True)
        self.scenario(stop_fail=True, docker_stop_fail=True)
        result = self.success("docker_stopping")
        message = "Docker stop: The Fluxer containers still run. Docker stops them itself."
        self.assertIn(message + "\n", result.stdout)
        self.assertNotIn("Stopped the Fluxer containers", result.stdout)
        self.assertIn(f"-t fluxer-unraid -- {message}\n", self.syslog.read_text())

    def test_logs_when_docker_does_not_answer(self):
        self.setup_instance(start=True)
        self.scenario(ps_fail=True)
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertIn("Docker stop: Docker did not list the containers. Docker stops the Fluxer containers itself.\n",
                      result.stdout)
        self.assertEqual((self.compose_calls(), self.docker_stop_calls()), ([], []))

    def test_leaves_projects_of_other_folders_running(self):
        # A Compose Manager stack or a copy in another folder can use the same project names.
        self.setup_instance()
        other = self.base / "elsewhere"
        self.update_docker(lambda state: state["containers"].update({
            name: {"id": letter * 64, "name": name, "project": project, "service": service, "working_dir": str(folder),
                   "image": BUNDLED_IMAGE, "status": "running"}
            for name, letter, project, service, folder in (
                ("fluxer-other", "f", "fluxer-container", "fluxer", other),
                ("tunnel-other", "d", "fluxer-container", "cloudflared", other),
                ("fluxer-stack", "e", "fluxer", "fluxer", other / "stack"),
                ("tunnel-stack", "c", "fluxer", "cloudflared", other / "stack"),
            )
        }))
        self.clear_docker_log()
        result = self.success("docker_stopping")
        self.assertEqual(result.stdout, "")
        self.assertEqual((self.compose_calls(), self.docker_stop_calls()), ([], []))
        for name in ("fluxer-other", "tunnel-other", "fluxer-stack", "tunnel-stack"):
            self.assertEqual(self.container_state(name)["status"], "running")

    def test_takes_no_arguments(self):
        self.failure("docker_stopping", "now", message="The Docker stop takes no arguments.")


class StatusTests(ContainerTestCase):
    def status(self):
        result = self.success("status")
        return result.stdout.splitlines()

    def test_status_lists_containers_release_data_and_backups(self):
        self.setup_instance(start=True)
        lines = self.status()
        self.assertEqual(lines[:5], ["fluxer: Up 2 minutes (healthy)", "cloudflared: Up 2 minutes",
                                     f"Fluxer release: {BUNDLED}", f"Data folder: {self.data}",
                                     "No backups in the data folder yet."])
        self.assertEqual(self.compose_calls()[-1], ["ps", "--all", "--format", "{{.Service}}: {{.Status}}"])
        self.write_backup(backup_name("20261201-030000"))
        newest = backup_name("20261202-030000")
        self.write_backup(newest)
        self.assertIn(f"Backups in the data folder: 2. The newest is from {local_time(newest)}.", self.status())
        self.write_compose_env()
        self.assertIn(f"Fluxer release: {OLD_RELEASE}, bundled: {BUNDLED}", self.status())

    def test_status_notes(self):
        self.setup_instance(start=True)
        self.assertEqual(len(self.status()), 5)
        (self.container / "compose.override.yaml").write_text("services: {}\n")
        self.assertIn("A local compose.override.yaml changes the containers.", self.status())
        self.set_container("fluxer", started_at="2020-01-01T00:00:00.000000000Z")
        self.assertIn("Restart Fluxer to apply the changed settings.", self.status())
        self.set_container("fluxer", status="exited")
        self.assertNotIn("Restart Fluxer to apply the changed settings.", self.status())
        settings = self.base / "ca.update.applications"
        settings.mkdir()
        (settings / "docker_update.cron").write_text("0 0 * * * update\n")
        note = ("Docker Auto Update restarts Fluxer on its schedule, which takes Fluxer offline for a few minutes. In "
                "Settings > Auto Update Applications > Docker Auto Update Settings, set Ignore 3rd Party Containers to "
                "Yes, or set Update All Docker Applications to No and leave fluxer and fluxer-cloudflared off.")
        for value, shown in (({"global": {"dockerUpdateAll": "yes"}}, True),
                             ({"global": {"dockerUpdateAll": "yes", "dockerIgnoreThirdParty": "yes"}}, False),
                             ({"global": {"dockerUpdateAll": "no"}, "containers": {"fluxer": {"name": "fluxer"}}}, True),
                             ({"global": {"dockerUpdateAll": "no"},
                               "containers": {"x": {"name": "fluxer-cloudflared"}}}, True),
                             ({"global": {"dockerUpdateAll": "no"}, "containers": {"x": {"name": "fluxer-api-1"}}}, False)):
            with self.subTest(settings=value):
                (settings / "DockerUpdateSettings.json").write_text(json.dumps(value))
                self.assertEqual(note in self.status(), shown)
        self.success("backup_settings", "daily", "7", "7", str(self.mnt / "user/backups/fluxer"))
        self.assertIn(f"Backup copies in {self.mnt}/user/backups/fluxer: 0.", self.status())

    def test_status_marks_a_healthy_fluxer_as_initialized(self):
        self.setup_instance(start=True)
        marker = self.container / ".unraid/initialized"
        self.assertFalse(marker.exists())
        self.set_container("fluxer", health="starting")
        self.status()
        self.assertFalse(marker.exists())
        self.set_container("fluxer", health="healthy")
        self.status()
        self.assertTrue(marker.exists())

    def test_status_while_locked(self):
        self.setup_instance()
        self.hold_lock()
        self.assertEqual(self.status()[0], "Operation in progress.")


class InfoTests(ContainerTestCase):
    def assert_shape(self, info):
        self.assertEqual(set(info), INFO_KEYS)
        self.assertEqual(set(info["setup"]), {"pools", "suggested"})
        self.assertEqual(set(info["release"]), {"installed", "bundled", "available", "message"})
        self.assertEqual(set(info["operation"]), OPERATION_KEYS)
        self.assertEqual(set(info["backups"]), {"schedule", "keep", "copy_folder", "copy_keep", "list"})
        self.assertEqual(set(info["move"]), MOVE_KEYS)
        self.assertEqual(set(info["auto_upgrade"]), {"enabled", "last_attempt"})

    def test_info_shape_in_every_layout(self):
        info = self.info()
        self.assert_shape(info)
        self.assertEqual((info["layout"], info["data_folder"], info["domain"]), ("none", None, None))
        self.assertEqual(info["setup"], {"pools": ["nand", "zfs-capacity"], "suggested": f"{self.mnt}/nand/appdata/fluxer-data"})
        self.assertEqual(info["release"], {"installed": None, "bundled": BUNDLED, "available": False, "message": ""})
        self.assertEqual(info["tunnel_route"], {"service": "HTTP", "url": "fluxer:8080"})
        self.assertEqual(info["move"], {"state": "none", "available": False, "message": "", "data_folder": None,
                                        "moved_at": None, "left_out_settings": []})
        self.classic_project()
        info = self.info()
        self.assert_shape(info)
        self.assertEqual((info["layout"], info["domain"]), ("classic", "classic.example.com"))
        self.assertEqual(info["tunnel_route"], {"service": "HTTPS", "url": "traefik:443"})
        self.assertEqual(info["backups"], {"schedule": None, "keep": None, "copy_folder": "", "copy_keep": None, "list": []})
        self.assertTrue(info["move"]["available"])
        shutil.rmtree(self.project)
        self.setup_instance()
        info = self.info()
        self.assert_shape(info)
        self.assertEqual((info["layout"], info["domain"], info["data_folder"]), ("container", DOMAIN, str(self.data)))
        self.assertEqual(info["release"], {"installed": BUNDLED, "bundled": BUNDLED, "available": False, "message": ""})
        self.assertEqual(info["backups"], {"schedule": "daily", "keep": 7, "copy_folder": "", "copy_keep": 7, "list": []})
        self.classic_project()
        for state, layout in (("moved", "moved"), ("running", "move_interrupted")):
            with self.subTest(state=state):
                self.move_record(state)
                info = self.info()
                self.assert_shape(info)
                self.assertEqual(info["layout"], layout)

    def test_suggested_folder_uses_the_appdata_pool(self):
        (self.shares / "appdata.cfg").write_text('shareUseCache="prefer"\nshareCachePool="zfs-capacity"\n')
        self.assertEqual(self.info()["setup"]["suggested"], f"{self.mnt}/zfs-capacity/appdata/fluxer-data")
        (self.shares / "appdata.cfg").unlink()
        self.assertEqual(self.info()["setup"]["suggested"], f"{self.mnt}/nand/appdata/fluxer-data")
        # Unraid keeps a configuration for pools that are not mounted, such as the boot pool.
        (self.pools / "boot.cfg").write_text('diskShareEnabled="no"\n')
        (self.shares / "appdata.cfg").write_text('shareUseCache="only"\nshareCachePool="boot"\n')
        self.assertEqual(self.info()["setup"], {"pools": ["nand", "zfs-capacity"],
                                                "suggested": f"{self.mnt}/nand/appdata/fluxer-data"})
        result = self.call("setup", DOMAIN, str(self.mnt / "boot/appdata/fluxer-data"), NAS_IP)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(result.stderr.strip(), f"{self.mnt}/boot is not mounted. Start the array, then retry.")
        for path in self.pools.iterdir():
            path.unlink()
        self.assertEqual(self.info()["setup"], {"pools": [], "suggested": None})

    def test_release_is_available_for_an_older_release_without_a_running_operation(self):
        self.setup_instance()
        self.write_compose_env()
        self.assertEqual(self.info()["release"], {"installed": OLD_RELEASE, "bundled": BUNDLED, "available": True, "message": ""})
        self.hold_lock()
        self.assertEqual(self.info()["release"], {"installed": OLD_RELEASE, "bundled": BUNDLED, "available": False,
                                                  "message": "Wait for the current operation to finish."})

    def test_operation_record_reads_back_as_interrupted_without_the_lock(self):
        self.setup_instance()
        record = {"operation": "upgrade", "state": "running", "phase": "waiting", "message": "Waiting.",
                  "request_id": REQUEST_ID, "started_at": "2026-12-02T04:00:00Z", "finished_at": None}
        self.write_state_file("operation.json", record)
        operation = self.info()["operation"]
        self.assertEqual((operation["state"], operation["request_id"], operation["phase"]), ("interrupted", REQUEST_ID, "waiting"))
        self.assertEqual(operation["message"], "The operation stopped before it finished. Check the log, then retry.")
        self.hold_lock()
        self.assertEqual(self.info()["operation"], record)
        self.write_state_file("operation.json", {"operation": "rm -rf", "state": "weird", "request_id": "x"})
        self.assertEqual(self.info()["operation"], {"operation": None, "state": "idle", "phase": None, "message": "",
                                                    "request_id": None, "started_at": None, "finished_at": None})

    def test_move_details(self):
        self.classic_project(release="2026.1114.195738")
        move = self.info()["move"]
        self.assertEqual((move["available"], move["message"]), (False, "Upgrade to 2026.1124.80040 first."))
        self.classic_project()
        upgrades = self.project.with_name("fluxer-upgrades")
        upgrades.mkdir(mode=0o700)
        (upgrades / "pending").write_text("{}")
        move = self.info()["move"]
        self.assertEqual((move["available"], move["message"]),
                         (False, "An upgrade or restore needs recovery. Recover Fluxer before you move it."))
        (upgrades / "pending").unlink()
        self.move_record("failed", message="The move failed at the import.", data_folder=str(self.data))
        move = self.info()["move"]
        self.assertEqual(move, {"state": "failed", "available": True, "message": "The move failed at the import.",
                                "data_folder": str(self.data), "moved_at": None, "left_out_settings": []})
        self.setup_layout_for_move()
        self.move_record("moved", moved_at="2026-12-02T08:00:00Z", data_folder=str(self.data),
                         left_out_settings=["MY_OWN_KEY", "bad key", 5, "FLUXER_OTHER"], message="Moved.")
        move = self.info()["move"]
        self.assertEqual(move, {"state": "moved", "available": False, "message": "Moved.", "data_folder": str(self.data),
                                "moved_at": "2026-12-02T08:00:00Z", "left_out_settings": ["MY_OWN_KEY", "FLUXER_OTHER"]})

    def test_refused_background_request_is_recorded_for_settings(self):
        self.setup_instance()
        self.assertIsNone(self.info()["refused"])
        holder = {"operation": "backup", "state": "running", "phase": "backing_up", "message": "Saving a backup.",
                  "request_id": OTHER_REQUEST_ID, "started_at": "2026-12-02T04:00:00Z", "finished_at": None}
        self.write_state_file("operation.json", holder)
        self.hold_lock()
        for args, label in ((("release_upgrade", BUNDLED), "Upgrade"), (("backup_now",), "Backup"),
                            (("backup_restore", "data/" + backup_name("20261201-030000")), "Restore"),
                            (("move", str(self.data)), "Move"), (("move_finish",), "Finish move"),
                            (("move_undo",), "Undo move"), (("upgrade", "2026.1124.80040"), "Upgrade"),
                            (("restore", "backup-abcdef"), "Restore")):
            with self.subTest(args=args):
                request_id = f"{len(args[0]):032x}"
                result = self.failure(*args, request_id, message=BUSY)
                self.assertRegex(result.stdout, rf"^{DATED} {label}: Refused. {re.escape(BUSY)}\n$")
                refused = self.info()["refused"]
                self.assertEqual({key: refused[key] for key in ("action", "request_id", "message")},
                                 {"action": args[0], "request_id": request_id, "message": BUSY})
                self.assertRegex(refused["finished_at"], ISO_TIME)
                self.assertEqual(stat.S_IMODE((self.base / "state/refused.json").stat().st_mode), 0o600)
                self.assertEqual(self.operation_file(), holder, "The record of the running operation stays")
        # Without a request ID, as from a terminal, nothing is recorded.
        (self.base / "state/refused.json").unlink()
        self.failure("backup_now", message=BUSY)
        self.assertIsNone(self.info()["refused"])
        self.failure("stop", REQUEST_ID, message=BUSY)
        self.assertIsNone(self.info()["refused"], "Start and Stop report in action.json")

    def setup_layout_for_move(self):
        self.container.mkdir(mode=0o700, exist_ok=True)
        (self.container / "fluxer.env").write_text("FLUXER_DOMAIN=chat.example.com\n")

    def test_info_never_fails(self):
        self.setup_instance()
        (self.container / ".env").write_text("garbage\n")
        self.write_state_file("operation.json", "[1, 2")
        self.write_state_file("backups.json", '{"copy_keep": "x", "plugin_backups": "y"}')
        self.write_state_file("auto-upgrade.json", "{}")
        info = self.info()
        self.assert_shape(info)
        self.assertEqual(info["auto_upgrade"], {"enabled": False, "last_attempt": None})
        self.assertEqual(info["backups"]["copy_keep"], 7)


class UpgradeTests(ContainerTestCase):
    def setUp(self):
        super().setUp()
        self.start_with_an_earlier_plugin()
        self.clear_docker_log()

    def upgrade(self, *args, ok=True):
        result = self.call("release_upgrade", *(args or (BUNDLED, REQUEST_ID)))
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def env_value(self, key, name=".env"):
        for line in (self.container / name).read_text().splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1]
        return None

    def test_upgrade_pulls_starts_and_removes_the_old_images(self):
        result = self.upgrade()
        self.assertRegex(result.stdout, rf"^{DATED} Upgrade: Started.\n")
        self.assertRegex(result.stdout, rf"\n{DATED} Upgrade: Completed. Fluxer upgraded to {BUNDLED}.\n$")
        self.assertRegex(result.stdout, rf"\n{DATED} Upgrade: Updated cloudflared to "
                                        rf"{re.escape(BUNDLED_CLOUDFLARED.split('@')[0])}.\n")
        self.assertEqual(self.env_value("CLOUDFLARED_IMAGE"), BUNDLED_CLOUDFLARED)
        self.assertEqual(self.container_state("fluxer-cloudflared")["image"], BUNDLED_CLOUDFLARED)
        self.assertEqual([event["image"] for event in self.events("pull")], [BUNDLED_IMAGE, BUNDLED_CLOUDFLARED])
        self.assertEqual(self.env_value("FLUXER_RELEASE"), BUNDLED)
        self.assertEqual(self.env_value("FLUXER_IMAGE"), BUNDLED_IMAGE)
        self.assertEqual(self.env_value("FLUXER_DATA_FOLDER"), str(self.data))
        self.assertEqual(self.env_value("FLUXER_NAS_IP"), NAS_IP)
        self.assertEqual(self.env_value("FLUXER_RELEASE", ".env.previous"), OLD_RELEASE)
        self.assertEqual(self.container_state()["image"], BUNDLED_IMAGE)
        self.assertEqual([event["image"] for event in self.events("image_rm")], [OLD_IMAGE, OLD_CLOUDFLARED])
        operation = self.operation_file()
        self.assertEqual({key: operation[key] for key in ("operation", "state", "phase", "message", "request_id")},
                         {"operation": "upgrade", "state": "completed", "phase": None,
                          "message": f"Fluxer upgraded to {BUNDLED}.", "request_id": REQUEST_ID})
        self.assertRegex(operation["started_at"], ISO_TIME)
        self.assertRegex(operation["finished_at"], ISO_TIME)
        self.assertEqual(mode(self.container / ".unraid/operation.json"), 0o600)
        self.assertTrue((self.container / ".unraid/initialized").exists())
        self.assertTrue((self.container / ".unraid/autostart").exists())
        self.assertEqual(self.notifications(), [])
        self.assertFalse(self.info()["release"]["available"])

    def test_upgrade_ignores_a_failed_image_removal(self):
        self.scenario(image_rm_fail=True)
        self.upgrade()
        self.assertEqual(self.operation_file()["state"], "completed")

    def assert_refused(self, args, message):
        before = (self.container / ".env").read_bytes()
        result = self.upgrade(*args, ok=False)
        operation = self.operation_file()
        self.assertEqual((operation["state"], operation["request_id"]), ("failed", REQUEST_ID))
        self.assertIn(message, operation["message"])
        self.assertRegex(result.stdout, rf"\n{DATED} Upgrade: Failed. ")
        self.assertEqual(self.events("pull"), [])
        self.assertEqual((self.container / ".env").read_bytes(), before)
        self.assertFalse((self.container / ".env.previous").exists())
        return operation

    def test_upgrade_refusals(self):
        self.assert_refused(("2026.1301.10000", REQUEST_ID), "The bundled release changed.")
        self.assert_refused(("not-a-release", REQUEST_ID), "Select a valid bundled Fluxer release.")
        token = self.container / "secrets/cloudflare-tunnel-token"
        token.write_text("")
        self.assert_refused((BUNDLED, REQUEST_ID), "Save the Cloudflare Tunnel token")
        token.write_text(TUNNEL_TOKEN)
        self.env["FAKE_FREE_KIB"] = "1048576"
        self.env["FAKE_FREE_PATH"] = str(self.data)
        self.assert_refused((BUNDLED, REQUEST_ID), "The data folder needs at least 2 GiB of free space for the upgrade. "
                                                   "Only 1 GiB is free.")
        self.env["FAKE_FREE_KIB"] = ""
        self.write_compose_env(release=BUNDLED, image=BUNDLED_IMAGE, cloudflared=BUNDLED_CLOUDFLARED)
        self.assert_refused((BUNDLED, REQUEST_ID), f"Fluxer {BUNDLED} is not older than {BUNDLED}.")
        alerts = self.notifications()
        self.assertEqual(len(alerts), 5)
        self.assertEqual(alerts[0][alerts[0].index("-s") + 1], "Fluxer upgrade failed")
        self.failure("release_upgrade", BUNDLED, "bad-id", message="The upgrade needs the bundled release")

    def test_upgrade_refuses_other_layouts(self):
        self.move_record("undone")
        self.classic_project_files()
        self.upgrade(ok=False)
        self.assertIn("Fluxer runs in the old containers.", self.operation_file()["message"])

    def classic_project_files(self):
        self.project.mkdir(parents=True, mode=0o700)
        (self.project / ".env").write_text("FLUXER_DOMAIN=classic.example.com\n")

    def test_failed_download_changes_nothing(self):
        self.scenario(pull_fail=[BUNDLED_CLOUDFLARED])
        result = self.upgrade(ok=False)
        self.assertIn("pull access denied", result.stdout)
        self.assertIn("diagnostic: tunnel token [hidden]", result.stdout)
        operation = self.operation_file()
        self.assertEqual((operation["state"], operation["phase"]), ("failed", "pulling"))
        self.assertEqual(operation["message"], "Cannot download the new cloudflared image. Check the network connection, then retry.")
        self.assertEqual(self.env_value("FLUXER_RELEASE"), OLD_RELEASE)
        self.assertFalse((self.container / ".env.previous").exists())
        self.assertEqual(self.events("start"), [])
        self.assertEqual(self.container_state()["image"], OLD_IMAGE)

    def test_unhealthy_release_goes_back_to_the_previous_one(self):
        self.scenario(health={BUNDLED_IMAGE: "unhealthy"})
        result = self.upgrade(ok=False)
        operation = self.operation_file()
        self.assertEqual(operation["state"], "failed")
        self.assertEqual(operation["message"], f"Fluxer {BUNDLED} did not become healthy. Fluxer {OLD_RELEASE} runs "
                                               "again. The database was not restored.")
        self.assertEqual(self.env_value("FLUXER_RELEASE"), OLD_RELEASE)
        self.assertEqual(self.env_value("FLUXER_IMAGE"), OLD_IMAGE)
        self.assertEqual(self.container_state()["image"], OLD_IMAGE)
        self.assertEqual([event["image"] for event in self.events("start") if event["container"] == "fluxer"],
                         [BUNDLED_IMAGE, OLD_IMAGE])
        self.assertEqual(self.events("image_rm"), [])
        self.assertRegex(result.stdout, rf"\n{DATED} Upgrade: Going back to Fluxer {OLD_RELEASE}.\n")
        alerts = self.notifications()
        self.assertEqual(len(alerts), 1)
        self.assertIn(f"Fluxer {OLD_RELEASE} runs again.", alerts[0][alerts[0].index("-d") + 1])
        self.assertEqual(self.info()["auto_upgrade"], {"enabled": False, "last_attempt": BUNDLED},
                         "The scheduled upgrade does not retry a failed release")

    def test_rollback_restores_the_backup_from_before_the_upgrade(self):
        archive = f"/var/lib/fluxer/backups/{backup_name('20261202-040000')}"
        self.scenario(health={BUNDLED_IMAGE: "exited", OLD_IMAGE: "unhealthy"}, logs={
            "fluxer": "level=info msg=starting\nlevel=error msg=\"this release is older than the data, upgrade to "
                      f"{BUNDLED}, or go back to the backup from before the upgrade with fluxerd restore {archive}\"\n"})
        result = self.upgrade(ok=False)
        self.assertIn(["exec", "fluxer", "fluxerd", "restore", archive], self.docker_calls())
        self.assertIn(["logs", "--tail", "200", "fluxer"], self.docker_calls())
        operation = self.operation_file()
        self.assertEqual(operation["message"], f"Fluxer {BUNDLED} did not become healthy. Fluxer {OLD_RELEASE} runs "
                                               "again. The database was restored from the backup before the upgrade, "
                                               f"{archive.rsplit('/', 1)[1]}.")
        self.assertIn("Restoring the database from the backup before the upgrade", result.stdout)
        self.assertEqual(self.container_state()["health"], "healthy")

    def test_rollback_refuses_an_unexpected_restore_path(self):
        for path in ("/var/lib/fluxer/backups/../../etc/passwd.tar.zst", "/etc/fluxer.tar.zst",
                     "/var/lib/fluxer/backups/name with space.tar.zst"):
            with self.subTest(path=path):
                self.scenario(health={BUNDLED_IMAGE: "unhealthy", OLD_IMAGE: "unhealthy"}, logs={
                    "fluxer": f"or go back to the backup from before the upgrade with fluxerd restore {path}\n"})
                self.write_compose_env()
                self.update_docker(lambda state: state["containers"]["fluxer"].update(image=OLD_IMAGE, health="healthy"))
                self.upgrade(ok=False)
                self.assertFalse(any(call[:3] == ["exec", "fluxer", "fluxerd"] and "restore" in call
                                     for call in self.docker_calls()))
                self.assertIn(f"Fluxer {OLD_RELEASE} did not become healthy after going back. The database was not "
                              "restored.", self.operation_file()["message"])

    def test_rollback_reports_a_failed_restore(self):
        archive = f"/var/lib/fluxer/backups/{backup_name('20261202-040000')}"
        self.scenario(health={BUNDLED_IMAGE: "unhealthy", OLD_IMAGE: "unhealthy"}, exec_restore_fail=True,
                      logs={"fluxer": f"go back to the backup from before the upgrade with fluxerd restore {archive}"})
        self.upgrade(ok=False)
        self.assertIn(f"Fluxer {OLD_RELEASE} did not become healthy, and the restore of the backup before the upgrade, "
                      f"{archive.rsplit('/', 1)[1]}, failed.", self.operation_file()["message"])

    def test_upgrade_needs_room_for_the_database_backup_of_fluxerd(self):
        # fluxerd backs up the database before the new release starts, and needs 2.2 times its size free.
        postgres = self.data / "postgres/base"
        postgres.mkdir(parents=True)
        with open(postgres / "16384", "wb") as stream:
            stream.truncate(1024 ** 3)
        self.env.update(FAKE_FREE_PATH=str(self.data), FAKE_FREE_KIB=str(int(2.1 * 1024 * 1024)))
        self.assert_refused((BUNDLED, REQUEST_ID), "The data folder needs at least 5 GiB of free space for the upgrade. "
                                                   "Only 2 GiB is free. Free up space, then retry.")
        self.assertEqual(self.container_state()["image"], OLD_IMAGE)
        self.env["FAKE_FREE_KIB"] = str(5 * 1024 * 1024)
        self.upgrade()
        self.assertEqual(self.container_state()["image"], BUNDLED_IMAGE)

    def test_failed_release_leaves_its_log_in_the_plugin_log(self):
        # The database grows while the new image downloads, so fluxerd refuses to start the new release.
        self.env.update(FAKE_FREE_PATH=str(self.data), FAKE_FREE_KIB=str(3 * 1024 * 1024))
        self.scenario(grow_database_at_pull=int(1.5 * 1024 ** 3))
        result = self.upgrade(ok=False)
        refusal = f"the backup before the upgrade from Fluxer {OLD_RELEASE} to {BUNDLED} failed, so Fluxer did not start"
        self.assertRegex(result.stdout, rf"{DATED} Upgrade: The last lines of the log of Fluxer {BUNDLED} follow\.\n"
                                        rf"\[error\] {re.escape(refusal)}: backup: /var/lib/fluxer/backups has ")
        self.assertLess(result.stdout.index(refusal), result.stdout.index(f"Going back to Fluxer {OLD_RELEASE}."))
        self.assertEqual(self.operation_file()["message"], f"Fluxer {BUNDLED} did not become healthy. Fluxer {OLD_RELEASE} "
                                                           "runs again. The database was not restored.")
        # Going back recreated the container, and Docker deleted the log of the new release with it.
        self.assertEqual(self.container_state()["image"], OLD_IMAGE)
        self.assertNotIn(refusal, self.container_state().get("log", ""))

    def test_upgrade_waits_for_the_lock(self):
        self.hold_lock()
        self.failure("release_upgrade", BUNDLED, REQUEST_ID, message=BUSY)
        self.assertEqual(self.events("pull"), [])


class BackupTests(ContainerTestCase):
    def setUp(self):
        super().setUp()
        self.setup_instance(start=True)
        self.clear_docker_log()

    def plugin_backups(self):
        path = self.container / ".unraid/backups.json"
        return json.loads(path.read_text())["plugin_backups"] if path.exists() else []

    def test_backup_now_records_and_keeps_three_plugin_backups(self):
        scheduled = self.write_backup(backup_name("20261101-030000"))
        names = [backup_name(f"202612{day:02d}-100000") for day in (1, 2, 3, 4)]
        self.scenario(backup_names=list(names))
        for index, name in enumerate(names):
            result = self.success("backup_now", REQUEST_ID)
            self.assertRegex(result.stdout, rf"\n{DATED} Backup: Completed. Backup saved: {re.escape(name)}.\n$")
            operation = self.operation_file()
            self.assertEqual((operation["operation"], operation["state"], operation["message"]),
                             ("backup", "completed", f"Backup saved: {name}."))
        self.assertEqual(self.events("backup")[0]["reason"], "unraid")
        self.assertEqual(self.plugin_backups(), list(reversed(names[1:])))
        self.assertFalse((self.data / "backups" / names[0]).exists())
        self.assertTrue(scheduled.exists(), "Only plugin backups are removed")
        self.assertIn(f"Removed the older plugin backup {names[0]}.", result.stdout)
        listed = self.info()["backups"]["list"]
        self.assertEqual([item["id"] for item in listed], [f"data/{name}" for name in reversed(names[1:])] +
                         [f"data/{scheduled.name}"])
        self.assertEqual([item["made_by_plugin"] for item in listed], [True, True, True, False])

    def test_backup_now_needs_a_running_fluxer(self):
        self.success("stop")
        self.failure("backup_now", REQUEST_ID, message="Start Fluxer before you back it up.")
        operation = self.operation_file()
        self.assertEqual((operation["state"], operation["message"]), ("failed", "Start Fluxer before you back it up."))
        alerts = self.notifications()
        self.assertEqual(alerts[0][alerts[0].index("-s") + 1], "Fluxer backup failed")

    def test_backup_failures(self):
        self.scenario(backup_fail="nospace")
        result = self.failure("backup_now")
        self.assertEqual(self.operation_file()["message"],
                         "The data folder does not have enough free space for a backup. Free up space, then retry.")
        self.assertIn('"Need": 4096', result.stdout, "The space report reaches the log")
        self.scenario(backup_fail="error")
        result = self.failure("backup_now")
        self.assertEqual(self.operation_file()["message"], "Fluxer could not make the backup. See /var/log/fluxer-unraid.log.")
        self.assertIn("FLUXER_SECRET_KEY_BASE=[hidden]", result.stdout)
        self.assertEqual(self.plugin_backups(), [])

    def test_backup_list_shows_data_and_copies_newest_first(self):
        copy = self.mnt / "user/backups/fluxer"
        self.success("backup_settings", "weekly", "5", "3", str(copy))
        self.write_backup(backup_name("20261201-030000"), contents=b"x" * 10)
        self.write_backup(backup_name("20261201-030000", 2), contents=b"x" * 11)
        self.write_backup(backup_name("20261130-030000"), folder=copy, contents=b"y" * 7)
        for name in ("fluxer-chat.example.com-20261202-030000.tar.zst.partial", "other.tar.zst",
                     "fluxer-Chat-20261202-030000.tar.zst", "fluxer-chat.example.com-2026120-030000.tar.zst"):
            self.write_backup(name)
        (self.data / "backups/link.tar.zst").symlink_to(self.base)
        backups = self.info()["backups"]
        self.assertEqual(backups["list"], [
            {"id": f"data/{backup_name('20261201-030000', 2)}", "created_at": "2026-12-01T03:00:00Z", "size": 11, "made_by_plugin": False},
            {"id": f"data/{backup_name('20261201-030000')}", "created_at": "2026-12-01T03:00:00Z", "size": 10, "made_by_plugin": False},
            {"id": f"copy/{backup_name('20261130-030000')}", "created_at": "2026-11-30T03:00:00Z", "size": 7, "made_by_plugin": False},
        ])
        self.assertEqual({key: backups[key] for key in ("schedule", "keep", "copy_folder", "copy_keep")},
                         {"schedule": "weekly", "keep": 5, "copy_folder": str(copy), "copy_keep": 3})

    def test_backup_settings_edit_fluxer_env_in_place(self):
        env = self.container / "fluxer.env"
        env.write_text(FLUXER_ENV.replace("FLUXER_BACKUP_HOUR=3\n", "FLUXER_BACKUP_HOUR=3\n# my comment\nMY_SETTING='a b'\n")
                       + f"FLUXER_EMAIL_SMTP_PASSWORD={SMTP_PASSWORD}\nFLUXER_BACKUP_KEEP=9\n")
        env.chmod(0o600)
        result = self.success("backup_settings", "weekly", "14", "5")
        self.assertEqual(result.stdout, "Backup settings saved. Fluxer uses the new schedule after its next restart.\n")
        self.assertEqual(env.read_text(), FLUXER_ENV.replace("FLUXER_BACKUP_SCHEDULE=daily", "FLUXER_BACKUP_SCHEDULE=weekly")
                         .replace("FLUXER_BACKUP_KEEP=7", "FLUXER_BACKUP_KEEP=14")
                         .replace("FLUXER_BACKUP_HOUR=3\n", "FLUXER_BACKUP_HOUR=3\n# my comment\nMY_SETTING='a b'\n")
                         + f"FLUXER_EMAIL_SMTP_PASSWORD={SMTP_PASSWORD}\n")
        self.assertEqual(mode(env), 0o600)
        self.assertEqual(json.loads((self.container / ".unraid/backups.json").read_text()),
                         {"copy_folder": "", "copy_keep": 5, "plugin_backups": []})
        lines = [line for line in env.read_text().splitlines() if not line.startswith("FLUXER_BACKUP")]
        env.write_text("\n".join(lines) + "\n")
        self.success("backup_settings", "off", "1", "365")
        self.assertTrue(env.read_text().endswith("FLUXER_BACKUP_SCHEDULE=off\nFLUXER_BACKUP_KEEP=1\n"))
        self.assertEqual(self.container_state()["status"], "running", "Saving does not restart Fluxer")
        self.assertEqual([call for call in self.compose_calls() if call[0] in ("up", "stop")], [])

    def test_backup_settings_validation(self):
        before = (self.container / "fluxer.env").read_bytes()
        for args, message in ((("hourly", "7", "7"), "Choose daily, weekly or off"),
                              (("daily", "0", "7"), "Keep from 1 to 365 scheduled backups."),
                              (("daily", "366", "7"), "Keep from 1 to 365 scheduled backups."),
                              (("daily", "07", "7"), "Keep from 1 to 365 scheduled backups."),
                              (("daily", "7", "x"), "Keep from 1 to 365 backup copies."),
                              (("daily", "7", "7", "relative/copies"), "Enter the copy folder as a full path"),
                              (("daily", "7", "7", f"{self.mnt}/user/backups/a b"), "Enter the copy folder as a full path"),
                              (("daily", "7", "7", f"{self.mnt}/user/missing/fluxer"), "The share missing does not exist."),
                              (("daily", "7", "7", f"{self.mnt}/user/backups"), "Choose a copy folder in a share"),
                              (("daily", "7", "7", f"{self.mnt}/disks/usb/fluxer"), "Choose a copy folder in a share"),
                              (("daily", "7", "7", f"{self.mnt}/nand"), "Choose a copy folder in a share"),
                              (("daily", "7", "7", f"{self.data}/copies"), "cannot be inside the Fluxer folder or the data folder"),
                              (("daily", "7", "7", f"{self.mnt}/user/appdata/fluxer-data/copies"),
                               "cannot be inside the Fluxer folder or the data folder")):
            with self.subTest(args=args):
                self.failure("backup_settings", *args, message=message)
        self.assertEqual((self.container / "fluxer.env").read_bytes(), before)
        self.assertFalse((self.container / ".unraid/backups.json").exists())
        open_folder = self.mnt / "user/backups/open"
        open_folder.mkdir()
        open_folder.chmod(0o777)
        self.failure("backup_settings", "daily", "7", "7", str(open_folder), message="Other users can change the copy folder")
        for folder in (self.mnt / "user/backups/fluxer/daily", self.mnt / "zfs-capacity/fluxer-copies", self.mnt / "disk1/copies"):
            with self.subTest(folder=folder):
                self.success("backup_settings", "daily", "7", "7", str(folder))
                self.assertEqual(mode(folder), 0o700)
        self.success("backup_settings", "daily", "7", "7", "")
        self.assertEqual(self.info()["backups"]["copy_folder"], "")

    def test_backup_copy_run_copies_new_backups_and_keeps_the_newest(self):
        copy = self.mnt / "user/backups/fluxer"
        self.assertEqual(self.success("backup_copy_run").stdout, "", "Without a copy folder the job does nothing")
        self.success("backup_settings", "daily", "7", "3", str(copy))
        old_copy = self.write_backup(backup_name("20261120-030000"), folder=copy)
        names = [backup_name(f"202611{day}-030000") for day in (25, 26, 27, 28)]
        for name in names:
            self.write_backup(name)
        (copy / f".{names[0]}.partial").write_text("left over")
        result = self.success("backup_copy_run")
        kept = names[1:]
        self.assertEqual(sorted(path.name for path in copy.iterdir()), sorted(kept))
        for name in kept:
            self.assertEqual((copy / name).read_bytes(), (self.data / "backups" / name).read_bytes())
            self.assertEqual(mode(copy / name), 0o600)
            self.assertRegex(result.stdout, rf"{DATED} Backup copy: Copied {re.escape(name)}.\n")
        self.assertRegex(result.stdout, rf"{DATED} Backup copy: Removed {re.escape(old_copy.name)}.\n")
        self.assertRegex(result.stdout, rf"{DATED} Backup copy: Completed. Copied 3 and removed 1 backups.\n$")
        self.assertNotIn(f"Copied {names[0]}", result.stdout, "A backup outside the newest copies is not copied")
        self.assertEqual(self.success("backup_copy_run").stdout, "")
        newest = self.write_backup(backup_name("20261129-030000"))
        result = self.success("backup_copy_run")
        self.assertIn(f"Copied {newest.name}.", result.stdout)
        self.assertIn(f"Removed {names[1]}.", result.stdout)
        self.assertEqual(len(list(copy.iterdir())), 3)
        self.assertTrue((self.data / "backups" / names[1]).exists(), "The copy job never removes backups in the data folder")

    def test_backup_copy_run_skips_and_fails_visibly(self):
        copy = self.mnt / "user/backups/fluxer"
        self.success("backup_settings", "daily", "7", "3", str(copy))
        self.write_backup(backup_name("20261128-030000"))
        lock = self.hold_lock()
        result = self.success("backup_copy_run")
        self.assertRegex(result.stdout, rf"^{DATED} Backup copy: Skipped. Another Fluxer operation is in progress.\n$")
        self.assertEqual(list(copy.iterdir()), [])
        fcntl.flock(lock, fcntl.LOCK_UN)
        shutil.rmtree(copy)
        reason = f"The copy folder {copy} is missing. Check that its share or disk is available."
        # Like the cron job, send both outputs to one log.
        log = self.base / "fluxer-unraid.log"
        job = subprocess.run(["bash", "-c", 'bash "$0" backup_copy_run >> "$1" 2>&1', str(self.controller), str(log)],
                             env=self.env, stdin=subprocess.DEVNULL)
        self.assertEqual(job.returncode, 1)
        self.assertRegex(log.read_text(), rf"\A{DATED} Backup copy: Failed. {re.escape(reason)}\n\Z")
        result = self.failure("backup_copy_run")
        self.assertRegex(result.stdout, rf"\A{DATED} Backup copy: Failed. {re.escape(reason)}\n\Z")
        self.assertEqual(result.stderr, "")
        alerts = self.notifications()
        self.assertEqual(alerts[-1][alerts[-1].index("-s") + 1], "Fluxer backup copy failed")
        self.assertEqual(alerts[-1][alerts[-1].index("-d") + 1], reason)

    def test_scheduled_copy_runs_two_hours_after_the_backup_hour_in_utc(self):
        copy = self.mnt / "user/backups/fluxer"
        self.success("backup_settings", "daily", "7", "3", str(copy))
        backup = self.write_backup(backup_name("20261128-030000"))
        settings = self.container / "fluxer.env"
        text = settings.read_text()
        self.assertIn("FLUXER_BACKUP_HOUR=3\n", text)
        now = datetime.datetime.now(datetime.timezone.utc).hour
        settings.write_text(text.replace("FLUXER_BACKUP_HOUR=3\n", f"FLUXER_BACKUP_HOUR={(now + 12) % 24}\n"))
        lock = self.hold_lock()
        self.assertEqual(self.success("backup_copy_run", "scheduled").stdout, "",
                         "Outside its hour the hourly job leaves before the lock, without a log line")
        fcntl.flock(lock, fcntl.LOCK_UN)
        self.assertEqual(list(copy.iterdir()), [])
        for _ in range(3):
            now = datetime.datetime.now(datetime.timezone.utc).hour
            settings.write_text(text.replace("FLUXER_BACKUP_HOUR=3\n", f"FLUXER_BACKUP_HOUR={(now - 2) % 24}\n"))
            result = self.success("backup_copy_run", "scheduled")
            if datetime.datetime.now(datetime.timezone.utc).hour == now:
                break
        self.assertIn(f"Copied {backup.name}.", result.stdout)
        self.assertEqual(self.failure("backup_copy_run", "now").stderr.strip(),
                         "The backup copy takes only the word scheduled.")

    def test_backup_copy_run_does_nothing_for_the_classic_layout(self):
        self.success("backup_settings", "daily", "7", "3", str(self.mnt / "user/backups/fluxer"))
        self.write_backup(backup_name("20261128-030000"))
        self.move_record("undone")
        self.assertEqual(self.success("backup_copy_run").stdout, "")
        self.assertEqual(list((self.mnt / "user/backups/fluxer").iterdir()), [])

    def restore(self, backup_id, ok=True):
        result = self.call("backup_restore", backup_id, REQUEST_ID)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def test_restore_from_the_data_folder_takes_a_safety_backup_first(self):
        chosen = self.write_backup(backup_name("20261201-030000"))
        safety = backup_name("20261202-120000")
        self.scenario(backup_names=[safety])
        result = self.restore(f"data/{chosen.name}")
        message = f"Restored the backup from {local_time(chosen.name)}. Anything posted after it is gone."
        operation = self.operation_file()
        self.assertEqual((operation["operation"], operation["state"], operation["message"], operation["request_id"]),
                         ("restore", "completed", message, REQUEST_ID))
        self.assertRegex(result.stdout, rf"\n{DATED} Restore: Completed. {re.escape(message)}\n$")
        calls = self.docker_calls()
        backup_call = calls.index(["exec", "fluxer", "fluxerd", "backup", "--reason", "unraid"])
        stop_call = calls.index(["compose", "stop", "--timeout", "130", "fluxer"])
        restore_call = calls.index(["compose", "run", "--rm", "-T", "fluxer", "restore", f"/var/lib/fluxer/backups/{chosen.name}"])
        up_call = len(calls) - 1 - calls[::-1].index(["compose", "up", "-d"])
        self.assertLess(backup_call, stop_call)
        self.assertLess(stop_call, restore_call)
        self.assertLess(restore_call, up_call)
        self.assertEqual(self.plugin_backups(), [safety])
        self.assertEqual(self.container_state()["status"], "running")
        self.assertEqual(self.info()["release"]["installed"], BUNDLED, "Restores do not change the release")

    def test_restore_keeps_the_oldest_plugin_backup_that_it_restores(self):
        names = [backup_name(f"202612{day:02d}-100000") for day in (1, 2, 3)]
        safety = backup_name("20261204-100000")
        self.scenario(backup_names=[*names, safety])
        for _ in names:
            self.success("backup_now")
        result = self.restore(f"data/{names[0]}")
        self.assertEqual([event["archive"] for event in self.events("run_restore")], [f"/var/lib/fluxer/backups/{names[0]}"])
        self.assertTrue((self.data / "backups" / names[0]).exists(), "The restored backup stays")
        self.assertNotIn(f"Removed the older plugin backup {names[0]}.", result.stdout)
        self.assertEqual(self.plugin_backups(), [safety, names[2], names[1], names[0]])
        self.assertEqual(self.operation_file()["state"], "completed")
        # The next backup removes it like any other older plugin backup.
        self.scenario(backup_names=[backup_name("20261205-100000")])
        self.success("backup_now")
        self.assertEqual(self.plugin_backups(), [backup_name("20261205-100000"), safety, names[2]])
        self.assertFalse((self.data / "backups" / names[0]).exists())

    def test_restore_from_the_copy_folder_streams_the_file(self):
        copy = self.mnt / "user/backups/fluxer"
        self.success("backup_settings", "daily", "7", "3", str(copy))
        chosen = self.write_backup(backup_name("20261130-030000"), folder=copy, contents=b"copied archive " * 100)
        self.restore(f"copy/{chosen.name}")
        restores = self.events("run_restore")
        self.assertEqual(len(restores), 1)
        self.assertEqual((restores[0]["archive"], restores[0]["bytes"]), ("-", len(chosen.read_bytes())))

    def test_restore_of_a_copy_refills_the_data_folder_after_a_lost_pool(self):
        copy = self.mnt / "user/backups/fluxer"
        self.success("backup_settings", "daily", "7", "3", str(copy))
        chosen = self.write_backup(backup_name("20261130-030000"), folder=copy, contents=b"copied archive " * 100)
        in_data = self.write_backup(backup_name("20261201-030000"))
        self.touch_private(self.container / ".unraid/initialized")
        self.success("stop")
        for lost in ("missing", "empty"):
            with self.subTest(lost=lost):
                # The pool failed and was made again, so the data folder is gone or empty.
                shutil.rmtree(self.data)
                if lost == "empty":
                    self.data.mkdir(mode=0o755)
                    self.failure("start", message=f"The data folder {self.data} is empty.")
                else:
                    self.failure("start", message=f"The data folder {self.data} is missing.")
                self.clear_docker_log()
                # The folder must still be on a mounted pool or disk.
                self.env["FAKE_MOUNTS"] = str(self.mnt / "zfs-capacity")
                self.restore(f"copy/{chosen.name}", ok=False)
                self.assertEqual(self.operation_file()["message"], f"{self.mnt}/nand is not mounted. Start the array, then retry.")
                self.assertEqual(self.data.exists(), lost == "empty")
                self.env["FAKE_MOUNTS"] = ":".join(str(self.mnt / name) for name in ("nand", "zfs-capacity", "disk1", "disk2"))
                # A backup that was in the lost data folder cannot refill it.
                self.restore(f"data/{in_data.name}", ok=False)
                self.assertEqual(self.events("run_restore"), [])
                result = self.restore(f"copy/{chosen.name}")
                self.assertEqual(self.operation_file()["state"], "completed")
                if lost == "missing":
                    self.assertRegex(result.stdout, rf"\n{DATED} Restore: Created the missing data folder {re.escape(str(self.data))}.\n")
                else:
                    self.assertNotIn("Created the missing data folder", result.stdout)
                self.assertEqual(mode(self.data), 0o700)
                self.assertEqual((self.data.stat().st_uid, self.data.stat().st_gid), (os.getuid(), os.getgid()))
                restores = self.events("run_restore")
                self.assertEqual([(event["archive"], event["bytes"]) for event in restores], [("-", len(chosen.read_bytes()))])
                self.assertEqual(len(self.events("restore_filled")), 1, "fluxerd made the database and secrets.env")
                self.assertTrue((self.data / "secrets.env").is_file())
                self.assertEqual(self.events("backup"), [], "Fluxer did not run, so there is no safety backup")
                self.assertEqual(self.container_state()["status"], "running")
                self.success("stop")
                self.success("start")
                self.success("stop")

    def test_failed_restore_restores_the_safety_backup(self):
        chosen = self.write_backup(backup_name("20261201-030000"))
        safety = backup_name("20261202-120000")
        self.scenario(backup_names=[safety], restore_fail=[chosen.name])
        result = self.restore(f"data/{chosen.name}", ok=False)
        operation = self.operation_file()
        self.assertEqual(operation["state"], "failed")
        self.assertEqual(operation["message"], f"The restore of the backup from {local_time(chosen.name)} failed. "
                                               f"Fluxer runs again with the safety backup {safety}, saved before the restore.")
        self.assertEqual([event["archive"] for event in self.events("run_restore")],
                         [f"/var/lib/fluxer/backups/{chosen.name}", f"/var/lib/fluxer/backups/{safety}"])
        self.assertIn("the backup comes from a newer release", result.stdout)
        self.assertEqual(self.container_state()["status"], "running")
        self.assertEqual(len(self.notifications()), 1)

    def test_unhealthy_restore_also_goes_back_to_the_safety_backup(self):
        chosen = self.write_backup(backup_name("20261201-030000"))
        self.update_docker(lambda state: state["scenario"].update(health={BUNDLED_IMAGE: "unhealthy"}))
        self.scenario(backup_names=[backup_name("20261202-120000")])
        self.restore(f"data/{chosen.name}", ok=False)
        self.assertIn("could not be restored either", self.operation_file()["message"])

    def test_failed_safety_backup_refuses_the_restore(self):
        chosen = self.write_backup(backup_name("20261201-030000"))
        self.scenario(backup_fail="error")
        self.restore(f"data/{chosen.name}", ok=False)
        self.assertEqual(self.operation_file()["message"], "The safety backup failed, so the restore did not start. "
                                                           "Fluxer could not make the backup. See /var/log/fluxer-unraid.log.")
        self.assertNotIn(["compose", "stop", "--timeout", "130", "fluxer"], self.docker_calls())
        self.assertEqual(self.events("run_restore"), [])
        self.assertEqual(self.container_state()["status"], "running")

    def test_restore_of_a_stopped_fluxer_has_no_safety_backup(self):
        self.success("stop")
        chosen = self.write_backup(backup_name("20261201-030000"))
        self.restore(f"data/{chosen.name}")
        self.assertEqual(self.events("backup"), [])
        self.assertEqual(self.container_state()["status"], "running")
        self.scenario(restore_fail=[chosen.name])
        self.success("stop")
        self.restore(f"data/{chosen.name}", ok=False)
        self.assertIn("Fluxer was stopped, so there is no safety backup. Fluxer stays stopped.", self.operation_file()["message"])
        self.assertEqual(self.container_state()["status"], "exited")

    def test_restore_refuses_unknown_backups(self):
        for backup_id in ("data/../../etc/passwd", "other/" + backup_name("20261201-030000"),
                          "data/" + backup_name("20261201-030000"), "copy/" + backup_name("20261201-030000")):
            with self.subTest(backup_id=backup_id):
                self.restore(backup_id, ok=False)
                self.assertEqual(self.operation_file()["state"], "failed")
        self.assertEqual(self.events("run_restore"), [])
        self.failure("backup_restore", "data/x", "bad", message="needs one selection and an optional request ID")


class SecretTests(ContainerTestCase):
    def test_secrets_stay_out_of_the_log_json_and_status(self):
        self.setup_instance(start=True)
        self.scenario(pull_fail=[BUNDLED_IMAGE])
        self.write_compose_env()
        outputs = []
        for args in (("status",), ("check",), ("backup_now",), ("release_upgrade", BUNDLED), ("container_info",),
                     ("auto_upgrade_info",), ("action_info",), ("stop",)):
            result = self.call(*args)
            outputs.append(result.stdout + result.stderr)
        joined = "\n".join(outputs)
        self.assertIn("[hidden]", joined)
        self.assert_no_secrets(joined)
        for path in (self.container / ".unraid").iterdir():
            self.assert_no_secrets(path.read_text())
        self.assert_no_secrets((self.base / "state/action.json").read_text())


if __name__ == "__main__":
    unittest.main()
