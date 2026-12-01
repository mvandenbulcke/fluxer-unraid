import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = "2026.1102.205049"
TARGET = "2026.1114.195738"
COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.proxy.yml",
    "compose.unraid.yml",
    "compose.ingress.yml",
    "compose.voice-direct.yml",
)
MANAGED_FILES = (*COMPOSE_FILES, "Caddyfile", ".env.example", "UPSTREAM.json")
REPLACED_FILES = {"docker-compose.yml", "Caddyfile", ".env.example", "UPSTREAM.json"}
DATA_VOLUMES = (
    "edge-data", "edge-config", "postgres-data", "valkey-data", "nats-data",
    "meilisearch-data", "seaweedfs-data", "media-proxy-tmp",
)
LIVE_FILES = {
    "secrets/cloudflare-dns-token": b"private-test-dns-token",
    "secrets/cloudflare-tunnel-token": b"private-test-tunnel-token",
    "data/postgres-data/PG_VERSION": b"16\n",
    "data/seaweedfs-data/uploads.test": b"user upload",
    "data/traefik-acme/acme.json": b"certificate data",
    "caddy.d/sites/custom.caddy": b"local proxy override",
}

DOCKER = '''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
if not args:
    sys.exit(90)
with Path(os.environ['FAKE_DOCKER_LOG']).open('a') as log:
    log.write(json.dumps(args) + '\\n')
project = Path(os.environ['FLUXER_PROJECT_DIR'])
if args == ['version', '--format', '{{.Server.Version}}']:
    print('29.0.0')
elif args[:2] == ['ps', '-a']:
    if 'com.docker.compose.project.config_files' in args[-1]:
        filenames = os.environ['FAKE_COMPOSE_FILES'].split(':')
        print('mockid|' + ','.join(str(project / name) for name in filenames))
    else:
        print(os.environ.get('FAKE_PROJECT_OWNER', str(project)))
elif args[0] == 'ps' or args[:2] == ['volume', 'ls']:
    started = os.environ.get('FAKE_RUNNING_AFTER_UP') == '1' and any(
        '"up"' in line for line in Path(os.environ['FAKE_DOCKER_LOG']).read_text().splitlines())
    if args[0] == 'ps' and (os.environ.get('FAKE_STILL_RUNNING') == '1' or started):
        print('0123456789ab')
elif args[:2] == ['compose', 'version']:
    print('2.40.0')
elif args[0] != 'compose':
    sys.exit(91)
elif 'config' in args:
    if '--quiet' not in args:
        config = json.loads(Path(os.environ['FAKE_COMPOSE_CONFIG']).read_text())
        if '-f' in args and os.environ.get('FAKE_STAGE_VOLUME_DRIFT') == '1':
            config['volumes']['postgres-data']['driver_opts']['device'] = '/unexpected/postgres-data'
        if '-f' in args and os.environ.get('FAKE_STAGE_LAYOUT_DRIFT') == '1':
            config['services']['api']['ports'] = [{'target': 8080, 'published': '8080'}]
        print(json.dumps(config))
elif 'pull' in args:
    if os.environ.get('FAKE_PULL_FAIL') == '1':
        print('pull diagnostic includes private-test-tunnel-token', file=sys.stderr)
        sys.exit(1)
elif 'stop' in args:
    if os.environ.get('FAKE_STOP_CHMOD'):
        os.chmod(os.environ['FAKE_STOP_CHMOD'], 0o666)
elif 'up' in args:
    if os.environ.get('FAKE_HEALTH_FAIL') == '1' and '--wait' in args:
        print('service failed its health check', file=sys.stderr)
        sys.exit(1)
elif 'ps' in args:
    print('api: running (healthy)')
else:
    sys.exit(92)
'''


class UnraidUpgradeFixture:
    def setUp(self):
        # Like a root shell on Unraid. The controller refuses project files that other users can change.
        self.addCleanup(os.umask, os.umask(0o022))
        workspace = tempfile.TemporaryDirectory(prefix="fluxer-upgrade-test-")
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name).resolve()
        self.plugin = self.base / "plugin"
        self.project = self.base / "appdata" / "fluxer"
        self.canonical = self.project
        self.backups = self.project.with_name("fluxer-upgrades")
        self.project.mkdir(parents=True, mode=0o700)
        self.bundle = self.plugin / "bundle"
        self.bundle.mkdir(parents=True)
        shutil.copytree(ROOT / "unraid-plugin" / "scripts", self.plugin / "scripts")
        self.controller = self.plugin / "scripts" / "fluxerctl"

        self.original = {name: self.versioned_contents(name, SOURCE) for name in MANAGED_FILES}
        self.target = {name: self.versioned_contents(name, TARGET) for name in MANAGED_FILES}
        manifest_rows = [f"{SOURCE}\t{TARGET}"]
        for name in MANAGED_FILES:
            old, new = self.original[name], self.target[name]
            (self.project / name).write_bytes(old)
            (self.bundle / name).write_bytes(new)
            manifest_rows.append(f"{name}\t{hashlib.sha256(old).hexdigest()}\t{hashlib.sha256(new).hexdigest()}")
        (self.plugin / "upgrade.tsv").write_text("\n".join(manifest_rows) + "\n")

        self.preserved = {
            **LIVE_FILES,
            ".env": (
                f"COMPOSE_FILE={':'.join(COMPOSE_FILES)}\n"
                f"FLUXER_DATA_DIR='{self.project / 'data'}'\n"
                "FLUXER_DOMAIN='chat.example.com'\n"
                "FLUXER_NAS_IP='192.168.1.10'\n"
                "POSTGRES_PASSWORD='private-test-database-key'\n"
                "FLUXER_LIVEKIT_USE_EXTERNAL_IP=false\n"
                "FLUXER_LIVEKIT_NODE_IP=203.0.113.1\n"
            ).encode(),
        }
        for name, contents in self.preserved.items():
            path = self.project / name
            path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            path.write_bytes(contents)
            path.chmod(0o600)
        for volume in DATA_VOLUMES:
            (self.project / "data" / volume).mkdir(exist_ok=True)
        (self.project / ".unraid-autostart").touch()
        (self.project / "start.sh").write_text("#!/bin/bash\ndocker compose up -d\n")

        fakebin = self.base / "bin"
        fakebin.mkdir()
        self.write_executable(fakebin / "docker", DOCKER)
        self.write_executable(fakebin / "ip", "#!/bin/sh\necho '2: br0 inet 192.168.1.10/24 scope global br0'\n")
        real_cp = shutil.which("cp")
        self.assertIsNotNone(real_cp)
        self.write_executable(
            fakebin / "cp",
            '''#!/usr/bin/env python3
import os
from pathlib import Path
import sys
import signal
import subprocess
destination = Path(sys.argv[-1])
if os.environ.get('FAKE_BACKUP_FAIL') == '1' and destination.name == 'project':
    sys.exit(1)
cp = os.environ['REAL_CP']
if os.environ.get('FAKE_BACKUP_KILL') == '1' and destination.parent.name.startswith('.backup-'):
    subprocess.run([cp, *sys.argv[1:]], check=True)
    os.closerange(3, 256)
    os.kill(os.getppid(), signal.SIGKILL)
    sys.exit(1)
os.execv(cp, [cp, *sys.argv[1:]])
''',
        )
        self.write_executable(
            fakebin / "sync",
            "#!/bin/sh\nprintf '%s\\n' \"$#\" >> \"$FAKE_SYNC_LOG\"\n",
        )
        real_df = shutil.which("df")
        self.assertIsNotNone(real_df)
        self.write_executable(
            fakebin / "df",
            f'''#!/bin/sh
for path; do :; done
case "$path" in
  *"$FAKE_FREE_PATH"*)
    if [ -n "$FAKE_FREE_KIB" ]; then
      printf '%s\\n' 'Filesystem 1024-blocks Used Available Capacity Mounted on'
      printf 'test 999999999 1 %s 1%% /\\n' "$FAKE_FREE_KIB"
      exit 0
    fi ;;
esac
exec {real_df} "$@"
''',
        )
        if shutil.which("flock") is None:
            self.write_executable(
                fakebin / "flock",
                '''#!/usr/bin/env python3
import fcntl
import os
import subprocess
import sys

args = sys.argv[1:]
if args and args[0] == '-n':
    args.pop(0)
if args and args[0] == '-w':
    del args[:2]
target = args.pop(0)
descriptor = int(target) if target.isdigit() else os.open(target, os.O_CREAT | os.O_RDWR, 0o600)
try:
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(1)
if args:
    sys.exit(subprocess.run(args).returncode)
''',
            )
        self.config_file = self.base / "config.json"
        self.docker_log = self.base / "docker.log"
        self.env = {
            **os.environ,
            "PATH": str(fakebin) + os.pathsep + os.environ["PATH"],
            "FLUXER_PLUGIN_DIR": str(self.plugin),
            "FLUXER_PROJECT_DIR": str(self.project),
            "FLUXER_LOCK_FILE": str(self.base / "fluxer.lock"),
            "FLUXER_STATE_DIR": str(self.base / "state"),
            "FAKE_COMPOSE_FILES": ':'.join(COMPOSE_FILES),
            "FAKE_COMPOSE_CONFIG": str(self.config_file),
            "FAKE_DOCKER_LOG": str(self.docker_log),
            "FAKE_SYNC_LOG": str(self.base / "sync.log"),
            "FAKE_FREE_PATH": "/",
            "FAKE_FREE_KIB": "",
            "FLUXER_NOTIFY_SCRIPT": str(self.base / "notify"),
            "REAL_CP": real_cp,
        }
        self.config_file.write_text(json.dumps(self.compose_config()))

    @staticmethod
    def write_executable(path, contents):
        path.write_text(contents)
        path.chmod(0o755)

    @staticmethod
    def versioned_contents(name, version):
        if name == "UPSTREAM.json":
            return (json.dumps({"release": version}) + "\n").encode()
        return f"# {name} {version if name in REPLACED_FILES else 'unchanged'}\n".encode()

    def compose_config(self):
        return {
            "name": "fluxer",
            "services": {"api": {"image": "fluxer/mock", "environment": {}}},
            "volumes": {
                key: {
                    "name": f"fluxer_{key}",
                    "driver": "local",
                    "driver_opts": {
                        "type": "none", "o": "bind", "device": str(self.canonical / "data" / key),
                    },
                }
                for key in DATA_VOLUMES
            },
            "networks": {"default": {"name": "fluxer_default"}},
        }

    def relocate_appdata(self, appdata, link=None):
        """Move appdata to a new parent. With link, reach it through that symbolic link."""
        appdata.parent.mkdir(parents=True, exist_ok=True)
        (self.base / "appdata").rename(appdata)
        old_data = os.fsencode(self.project / "data")
        self.canonical = appdata / "fluxer"
        if link is not None:
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(appdata)
            appdata = link
        self.project = appdata / "fluxer"
        self.backups = self.project.with_name("fluxer-upgrades")
        self.env["FLUXER_PROJECT_DIR"] = str(self.project)
        env = self.project / ".env"
        env.write_bytes(env.read_bytes().replace(old_data, os.fsencode(self.canonical / "data")))
        self.preserved[".env"] = env.read_bytes()
        config = self.compose_config()
        config["services"]["api"]["volumes"] = [
            {"type": "bind", "source": str(self.canonical / "data/traefik-acme"), "target": "/acme"},
            {"type": "bind", "source": str(self.project / "Caddyfile"), "target": "/etc/caddy/Caddyfile"},
        ]
        self.config_file.write_text(json.dumps(config))

    def set_target_file(self, name, contents):
        self.target[name] = contents
        (self.bundle / name).write_bytes(contents)
        rows = [f"{SOURCE}\t{TARGET}"]
        for managed in MANAGED_FILES:
            old, new = self.original[managed], self.target[managed]
            rows.append(f"{managed}\t{hashlib.sha256(old).hexdigest()}\t{hashlib.sha256(new).hexdigest()}")
        (self.plugin / "upgrade.tsv").write_text("\n".join(rows) + "\n")

    def recover_manually(self):
        """Follow the manual recovery guide: restore the backup copy and remove the marker."""
        backup = self.backup()
        self.project.rename(self.project.with_name("fluxer-failed"))
        shutil.copytree(backup, self.project, symlinks=True)
        (self.backups / "pending").unlink()

    def sync_calls(self):
        path = Path(self.env["FAKE_SYNC_LOG"])
        return path.read_text().split() if path.exists() else []

    def call(self, *args):
        result = subprocess.run(
            ["bash", str(self.controller), *args],
            env=self.env, text=True, capture_output=True, timeout=30,
        )
        for secret in ("private-test-dns-token", "private-test-tunnel-token", "private-test-database-key"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def info(self):
        status = self.call("upgrade_info")
        self.assertEqual(status.returncode, 0, status.stderr)
        return json.loads(status.stdout)

    def docker_commands(self):
        if not self.docker_log.exists():
            return []
        return [json.loads(line) for line in self.docker_log.read_text().splitlines()]

    def upgrade_commands(self):
        steps = {"config", "pull", "stop", "up"}
        return [argument for command in self.docker_commands() for argument in command if argument in steps]

    def assert_files(self, directory, expected):
        for name, contents in expected.items():
            self.assertEqual((directory / name).read_bytes(), contents, f"{directory.name}/{name}")

    def backup(self):
        projects = list(self.backups.glob("backup-*/project"))
        self.assertEqual(len(projects), 1, projects)
        return projects[0]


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
        status = self.info()
        self.assertEqual(status["state"], "failed")
        self.assertIn("chmod -R go-rwx .env secrets", status["message"])
        self.assert_files(self.project, {**self.original, **self.preserved})

        caddyfile.chmod(0o600)
        self.env["FAKE_STOP_CHMOD"] = str(self.project / "secrets/cloudflare-dns-token")
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Other users can read or change files in the Fluxer project folder.", result.stderr)
        self.assertIn("stop", self.upgrade_commands())
        self.assertNotIn("up", self.upgrade_commands())
        self.assertFalse((self.backups / "pending").exists())
        self.assertEqual(list(self.backups.glob("*backup-*")), [], "No backup copies a project that other users can read")
        status = self.info()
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

    def test_start_updates_the_managed_ingress_and_keeps_the_upgrade_available(self):
        # A plugin update can change compose.ingress.yml. Start then replaces the source release's file.
        source_ingress = self.original["compose.ingress.yml"]
        (self.plugin / "managed-ingress.txt").write_text(hashlib.sha256(source_ingress).hexdigest() + "\n")
        self.set_target_file("compose.ingress.yml", b"# compose.ingress.yml from the plugin update\n")
        self.assertTrue(self.info()["available"])
        result = self.call("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.project / "compose.ingress.yml").read_bytes(), self.target["compose.ingress.yml"])
        status = self.info()
        self.assertTrue(status["available"], status)
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.project, {**self.target, **self.preserved})

    def test_upgrade_replaces_an_older_managed_ingress_file(self):
        # A project that has not started since a plugin update can keep an older managed ingress file.
        ingress = self.project / "compose.ingress.yml"
        older = b"# compose.ingress.yml from an earlier plugin release\n"
        ingress.write_bytes(older)
        status = self.info()
        self.assertFalse(status["available"])
        self.assertIn("compose.ingress.yml", status["message"])
        (self.plugin / "managed-ingress.txt").write_text(f"# Earlier releases\n{hashlib.sha256(older).hexdigest()}\n")
        self.assertTrue(self.info()["available"])
        result = self.call("upgrade", TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_files(self.project, {**self.target, **self.preserved})
        self.assertEqual((self.backup() / "compose.ingress.yml").read_bytes(), older)

    def test_new_ingress_layout_asks_for_start_before_the_upgrade(self):
        older = b"# compose.ingress.yml from an earlier plugin release\n"
        (self.project / "compose.ingress.yml").write_bytes(older)
        (self.plugin / "managed-ingress.txt").write_text(hashlib.sha256(older).hexdigest() + "\n")
        self.env["FAKE_STAGE_LAYOUT_DRIFT"] = "1"
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Select Start Fluxer to update the managed ingress file, then retry the upgrade.", result.stderr)
        self.assertEqual(self.upgrade_commands(), ["config", "config"])
        self.assert_files(self.project, {**self.original, **self.preserved, "compose.ingress.yml": older})

        (self.project / "compose.ingress.yml").write_bytes(self.target["compose.ingress.yml"])
        result = self.call("upgrade", TARGET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changes the Compose layout", result.stderr)
        self.assertNotIn("stop", self.upgrade_commands())


if __name__ == "__main__":
    unittest.main()
