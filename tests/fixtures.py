"""Shared fixtures for the controller tests.

Discover collects only test_*.py files, so it does not run this module on its own.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = "2026.1102.205049"
# Upstream drops leading zeros from the release time, so the target has a five-digit time.
TARGET = "2026.1124.80040"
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
SECRETS = ("private-test-dns-token", "private-test-tunnel-token", "private-test-database-key")
# The controller writes these dated lines to /var/log/fluxer-unraid.log through its standard output.
DATED = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} "
LIVE_FILES = {
    "secrets/cloudflare-dns-token": b"private-test-dns-token",
    "secrets/cloudflare-tunnel-token": b"private-test-tunnel-token",
    "data/postgres-data/PG_VERSION": b"16\n",
    "data/seaweedfs-data/uploads.test": b"user upload",
    "data/traefik-acme/acme.json": b"certificate data",
    "caddy.d/sites/custom.caddy": b"local proxy override",
}

# The shims that simulate a power loss kill FAKE_KILL_PID, the controller process that
# UnraidUpgradeFixture.call starts. A wrapper such as timeout between the controller and
# the shim would otherwise receive the signal instead of the controller.
DOCKER_SHIM = '''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import signal
import sys

args = sys.argv[1:]
if not args:
    sys.exit(90)
with Path(os.environ['FAKE_DOCKER_LOG']).open('a') as log:
    log.write(json.dumps(args) + '\\n')
project = Path(os.environ['FLUXER_PROJECT_DIR'])
# FAKE_COMPOSE_ECHO is a line that Compose prints, such as a diagnostic that repeats a secret value.
echo = os.environ.get('FAKE_COMPOSE_ECHO')
if echo and args[0] == 'compose' and any(step in args for step in ('config', 'pull', 'stop', 'up')):
    # The configuration goes to standard output as JSON, so it echoes only on standard error.
    if 'config' not in args:
        print(echo, flush=True)
    print(echo, file=sys.stderr, flush=True)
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
elif args[:2] == ['image', 'rm']:
    sys.exit(1 if os.environ.get('FAKE_IMAGE_RM_FAIL') == '1' else 0)
elif args[0] != 'compose':
    sys.exit(91)
elif 'config' in args:
    if '--quiet' not in args:
        config = json.loads(Path(os.environ['FAKE_COMPOSE_CONFIG']).read_text())
        # Calls with -f read the staged release or backup. Calls without -f read the live project.
        if '-f' in args and os.environ.get('FAKE_STAGE_VOLUME_DRIFT') == '1':
            config['volumes']['postgres-data']['driver_opts']['device'] = '/unexpected/postgres-data'
        if '-f' in args and os.environ.get('FAKE_STAGE_IMAGE'):
            config['services']['api']['image'] = os.environ['FAKE_STAGE_IMAGE']
        if '-f' in args and os.environ.get('FAKE_STAGE_LAYOUT_DRIFT') == '1':
            config['services']['api']['ports'] = [{'target': 8080, 'published': '8080'}]
        if '-f' in args and os.environ.get('FAKE_STAGE_SELINUX') == '1':
            # Fluxer 2026.1124 adds the SELinux relabel option :z to its bind mounts.
            for volume in config['services']['api'].get('volumes', []):
                volume.setdefault('bind', {})['selinux'] = 'z'
        if '-f' not in args and os.environ.get('FAKE_LIVE_CONFIG_DRIFT') == '1':
            config['services']['api']['ports'] = [{'target': 8080, 'published': '8080'}]
        print(json.dumps(config))
elif 'pull' in args:
    if os.environ.get('FAKE_PULL_SWAP'):
        # Another user swaps a folder in at the project path.
        project.rename(project.with_name('fluxer-real'))
        Path(os.environ['FAKE_PULL_SWAP']).rename(project)
    if os.environ.get('FAKE_PULL_TOUCH_ENV') == '1':
        with (project / '.env').open('a') as env:
            env.write('FLUXER_EDITED_DURING_PULL=1\\n')
    if os.environ.get('FAKE_PULL_FAIL') == '1':
        print('pull diagnostic includes private-test-tunnel-token', file=sys.stderr)
        sys.exit(1)
elif 'stop' in args:
    if os.environ.get('FAKE_STOP_CHMOD'):
        os.chmod(os.environ['FAKE_STOP_CHMOD'], 0o666)
elif 'up' in args:
    if os.environ.get('FAKE_KILL_AT_UP') == '1' and '--wait' in args:
        os.closerange(3, 256)
        os.kill(int(os.environ['FAKE_KILL_PID']), signal.SIGKILL)
        sys.exit(1)
    if os.environ.get('FAKE_HEALTH_FAIL') == '1' and '--wait' in args:
        print('service failed its health check', file=sys.stderr)
        sys.exit(1)
elif 'ps' in args:
    print('api: running (healthy)')
else:
    sys.exit(92)
'''

CP_SHIM = '''#!/usr/bin/env python3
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
    # Close the inherited lock so that the next call can run.
    os.closerange(3, 256)
    os.kill(int(os.environ['FAKE_KILL_PID']), signal.SIGKILL)
    sys.exit(1)
os.execv(cp, [cp, *sys.argv[1:]])
'''

SYNC_SHIM = "#!/bin/sh\nprintf '%s\\n' \"$#\" >> \"$FAKE_SYNC_LOG\"\n"

# Reports FAKE_FREE_KIB of free space for paths that contain FAKE_FREE_PATH.
DF_SHIM = '''#!/bin/sh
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
'''

# Fallbacks for systems without util-linux flock or GNU sha256sum. Linux CI has both.
FLOCK_SHIM = '''#!/usr/bin/env python3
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
'''

SHA256SUM_SHIM = '''#!/usr/bin/env python3
import hashlib
from pathlib import Path
import sys

paths = [argument for argument in sys.argv[1:] if argument != '--']
if not paths:
    print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest() + '  -')
for path in paths:
    print(hashlib.sha256(Path(path).read_bytes()).hexdigest() + '  ' + path)
'''


def write_executable(path, contents):
    path.write_text(contents)
    path.chmod(0o755)


def install_missing_tools(fakebin):
    """Add the flock and sha256sum fallbacks to fakebin when the system lacks them."""
    if shutil.which("flock") is None:
        write_executable(fakebin / "flock", FLOCK_SHIM)
    if shutil.which("sha256sum") is None:
        write_executable(fakebin / "sha256sum", SHA256SUM_SHIM)


class UnraidUpgradeFixture:
    """A project on the source release, a bundle with the target release, and fake Docker tools."""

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
        for name in MANAGED_FILES:
            (self.project / name).write_bytes(self.original[name])
            (self.bundle / name).write_bytes(self.target[name])
        self.write_manifest()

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
        self.write_executable(fakebin / "docker", DOCKER_SHIM)
        self.write_executable(fakebin / "ip", "#!/bin/sh\necho '2: br0 inet 192.168.1.10/24 scope global br0'\n")
        real_cp = shutil.which("cp")
        self.assertIsNotNone(real_cp)
        self.write_executable(fakebin / "cp", CP_SHIM)
        self.write_executable(fakebin / "sync", SYNC_SHIM)
        real_df = shutil.which("df")
        self.assertIsNotNone(real_df)
        self.write_executable(fakebin / "df", DF_SHIM.replace("{real_df}", real_df))
        install_missing_tools(fakebin)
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
        write_executable(path, contents)

    @staticmethod
    def versioned_contents(name, version):
        if name == "UPSTREAM.json":
            return (json.dumps({"release": version}) + "\n").encode()
        return f"# {name} {version if name in REPLACED_FILES else 'unchanged'}\n".encode()

    def manifest_rows(self, source=SOURCE, original=None):
        original = self.original if original is None else original
        rows = [f"{source}\t{TARGET}"]
        for name in MANAGED_FILES:
            old, new = original[name], self.target[name]
            rows.append(f"{name}\t{hashlib.sha256(old).hexdigest()}\t{hashlib.sha256(new).hexdigest()}")
        return rows

    def write_manifest(self, rows=None):
        rows = self.manifest_rows() if rows is None else rows
        (self.plugin / "upgrade.tsv").write_text("\n".join(rows) + "\n")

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
        self.write_manifest()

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
        # exec keeps the process ID, so FAKE_KILL_PID names the controller itself.
        result = subprocess.run(
            ["bash", "-c", 'export FAKE_KILL_PID=$$; exec bash "$@"', "bash", str(self.controller), *args],
            env=self.env, text=True, capture_output=True, timeout=30,
        )
        for secret in SECRETS:
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def assert_no_secrets(self, *texts, secrets=SECRETS):
        """Check log output, JSON, or status files for the fake secrets."""
        for text in texts:
            if isinstance(text, Path):
                text = text.read_text()
            for secret in secrets:
                self.assertNotIn(secret, text)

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
