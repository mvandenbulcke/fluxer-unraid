"""Shared fixtures for the tests of the single container layout.

Discover collects only test_*.py files, so it does not run this module on its own.

The fake docker command is fake_docker_main() below. The shim on PATH imports this module and calls
it, so the fake is plain Python that later tests can extend: add a handler method to FakeDocker, or
fill in classic_compose() for the classic project. It keeps its state in one JSON file
(FAKE_DOCKER_STATE): the containers, images and volumes, the calls that matter to the tests, and a
"scenario" dict that tests change to make commands fail or report other results. Every call is also
appended to FAKE_DOCKER_LOG as {"args": [...], "cwd": "...", "stdin": bytes or null}.

Like Docker with create_host_path: false, compose up and compose run refuse a data folder that does not exist.

A fluxer container that starts a newer release on data of an older one first backs up the database, like
fluxerd: it needs 2.2 times the size of <data>/postgres free (the df shims set the free space). Without it,
fluxerd exits, Docker restarts the container again and again, and the log says why.

Scenario keys (all optional):
  docker_stopped           docker version fails, as when Docker is stopped
  compose_version          the Compose version (default 2.40.0)
  noise                    print secret values from the project files on stderr (default true)
  health                   {image: "healthy" | "starting" | "unhealthy" | "exited"} after a start (default healthy)
  health_after_restore     the health after docker exec fluxer fluxerd restore (default healthy)
  up_fail, stop_fail       compose up or stop exits 1
  docker_stop_fail         docker stop exits 1 and leaves the containers running
  ps_fail                  docker ps exits 1, as when Docker does not answer
  stop_hang                compose stop hangs for a minute, as when Docker does not answer
  pull_fail                [image, ...] that docker pull cannot download. Compose up then starts nothing while one
                           of them is missing.
  stop_after_pull          the fluxer container exits after a docker pull, as when someone stops it meanwhile
  config_fail              compose config exits 1
  config_patch             a dict merged into the compose config output
  backup_fail              "nospace" or "error" for fluxerd backup
  backup_names             [file name, ...] that the next backups use
  restore_fail             [archive file name or "-", ...] that compose run restore cannot restore. A restore into
                           an empty data folder makes the database and secrets.env first, as fluxerd does.
  exec_restore_fail        docker exec fluxer fluxerd restore exits 1
  image_rm_fail            docker image rm exits 1
  logs                     {container name: text} for docker logs, in place of the log of the container
  image_logs               {image: text} that a new container of that image logs. Docker deletes the log of a
                           container that it removes or recreates.
  setup_token              the output of fluxerd setup-token
  setup_progress           "admin" or "done": fluxerd setup-token refuses, as after the first admin exists. A
                           successful restore also makes the admin exist, as the restored data has one.
  grow_database_at_pull    a size in bytes that <data>/postgres grows to during docker pull, while Fluxer runs
  foreign                  [{name, project, working_dir}] containers of another project

Scenario keys of the classic project and the move (MoveFixture sets up the classic project):
  classic_up_fail          "infra" (up with service names), "all" (up without names) or true: compose up exits 1
  classic_stop_fail        compose stop in the classic project exits 1
  classic_still_running    compose stop in the classic project leaves the containers running
  catalog_fail             fluxerd print-env --catalog exits 1
  catalog_drop             [name, ...] that print-env --catalog leaves out
  check_config_invalid     fluxerd check-config reports an invalid configuration
  import_fail              fluxerd import exits 1 after it printed secret values on stderr
  import_output            the text that fluxerd import prints on stdout in place of the archive path
  kill_at                  "import": fluxerd import writes its archive, then kills the controller (FAKE_KILL_PID)
  open_classic_file        a file of the classic project that fluxerd import makes writable for all users
"""

import contextlib
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
BUNDLE = ROOT / "unraid-plugin/container"
RELEASE = json.loads((BUNDLE / "release.json").read_text())
BUNDLED = RELEASE["release"]
BUNDLED_IMAGE = RELEASE["image"]
BUNDLED_CLOUDFLARED = RELEASE["cloudflared"]
# An earlier single container release for the upgrade tests.
OLD_RELEASE = "2026.1127.90000"
OLD_IMAGE = f"ghcr.io/fluxerapp/fluxer:{OLD_RELEASE}@sha256:" + "1" * 64
OLD_CLOUDFLARED = "cloudflare/cloudflared:2026.9.1@sha256:" + "2" * 64
CONTAINER_PROJECT = "fluxer-container"
DOMAIN = "chat.example.com"
NAS_IP = "192.168.1.10"
REQUEST_ID = "0123456789abcdef0123456789abcdef"
OTHER_REQUEST_ID = "fedcba9876543210fedcba9876543210"

# Fake secrets. Tests check that they never reach the log, JSON or status output.
TUNNEL_TOKEN = "private-test-container-tunnel-token"
SMTP_PASSWORD = "private-test-smtp-password-value"
FLUXER_SECRET = "private-test-fluxer-secret-key-value"
SECRETS = (TUNNEL_TOKEN, SMTP_PASSWORD, FLUXER_SECRET)
SETUP_TOKEN = "fake-setup-token-for-the-first-admin"

DOCKER_SHIM = f'''#!/usr/bin/env python3
import sys
sys.path.insert(0, {str(TESTS)!r})
import container_fixtures
container_fixtures.fake_docker_main(sys.argv[1:])
'''

MOUNTPOINT_SHIM = '''#!/bin/sh
for path; do :; done
case ":$FAKE_MOUNTS:" in
  *":$path:"*) exit 0 ;;
esac
exit 1
'''

# logger writes to the syslog. The tests record its arguments instead.
LOGGER_SHIM = "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$FAKE_SYSLOG\"\n"

# runlevel prints the previous and the current runlevel. Unraid goes to 0 or 6 to shut down or reboot.
RUNLEVEL_SHIM = "#!/bin/sh\nprintf '%s\\n' \"${FAKE_RUNLEVEL:-N 3}\"\n"

# pgrep -f PATTERN, against the one command line in FAKE_PROCESS.
PGREP_SHIM = '''#!/bin/sh
[ "$1" = -f ] || exit 3
[ -n "$FAKE_PROCESS" ] || exit 1
printf '%s\\n' "$FAKE_PROCESS" | grep -Eq -- "$2" || exit 1
echo 4242
'''

IP_SHIM = "#!/bin/sh\nprintf '2: br0 inet %s/24 brd 192.168.1.255 scope global br0\\n' \"${FAKE_NAS_IP:-192.168.1.10}\"\n"

NOTIFY_SHIM = '''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_NOTIFY_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
'''

# The classic project that the move starts from.
CLASSIC_RELEASE = "2026.1124.80040"
CLASSIC_PROJECT = "fluxer"
CLASSIC_SERVICES = ("postgres", "valkey", "nats", "meilisearch", "seaweedfs", "livekit", "api", "unfurl", "edge",
                    "traefik", "cloudflared")
CLASSIC_INFRA = ("postgres", "valkey", "nats", "seaweedfs")
CLASSIC_COMPOSE_FILES = ("docker-compose.yml", "docker-compose.proxy.yml", "compose.unraid.yml", "compose.ingress.yml",
                         "compose.voice-direct.yml")
CLASSIC_VOLUMES = ("edge-data", "edge-config", "postgres-data", "valkey-data", "nats-data", "meilisearch-data",
                   "seaweedfs-data", "media-proxy-tmp")

# Fake secrets of the classic project. Tests check that they never reach the log, JSON or status output.
CLASSIC_TUNNEL_TOKEN = "private-test-classic-tunnel-token"
CLASSIC_DNS_TOKEN = "private-test-classic-dns-token"
CLASSIC_POSTGRES_PASSWORD = "private-test-classic-postgres-password"
CLASSIC_SUDO_SECRET = "private-test-classic-sudo-mode-secret"
CLASSIC_SETUP_TOKEN = "private-test-classic-setup-token"
CLASSIC_COOKIE = "private-test-classic-erlang-cookie"
CLASSIC_SECRETS = (CLASSIC_TUNNEL_TOKEN, CLASSIC_DNS_TOKEN, CLASSIC_POSTGRES_PASSWORD, CLASSIC_SUDO_SECRET,
                   CLASSIC_SETUP_TOKEN, CLASSIC_COOKIE)

BACKUP_PATTERN = re.compile(r"^fluxer-[a-z0-9.-]+-([0-9]{8})-([0-9]{6})(-([0-9]+))?\.tar\.zst$")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f000Z")


def read_env(path):
    """Read KEY=VALUE lines like Compose. The last assignment wins. One pair of outer quotes is removed."""
    values = {}
    path = Path(path)
    if not path.is_file():
        return values
    for line in path.read_text().splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def merge(target, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            merge(target[key], value)
        else:
            target[key] = value
    return target


@contextlib.contextmanager
def locked_state(path):
    lock = open(str(path) + ".lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else {}
        for key, default in (("containers", {}), ("images", []), ("volumes", {}), ("scenario", {}),
                             ("events", []), ("next_id", 1)):
            state.setdefault(key, default)
        yield state
        temporary = Path(str(path) + ".tmp")
        temporary.write_text(json.dumps(state, indent=1))
        temporary.replace(path)
    finally:
        lock.close()


class FakeDocker:
    def __init__(self, state, args, cwd):
        self.state = state
        self.args = args
        self.cwd = cwd
        self.scenario = state["scenario"]
        self.stdin = None
        self.kill_controller = False

    # Output helpers ---------------------------------------------------------------------------

    def out(self, text):
        sys.stdout.write(text if text.endswith("\n") or not text else text + "\n")

    def err(self, text):
        sys.stderr.write(text if text.endswith("\n") else text + "\n")

    def event(self, kind, **details):
        classic = [container for container in self.state["containers"].values()
                   if container.get("project") == CLASSIC_PROJECT]
        if classic:
            details["classic_running"] = sum(container["status"] == "running" for container in classic)
        self.state["events"].append({"kind": kind, **details})

    def read_stdin(self):
        if self.stdin is None:
            self.stdin = sys.stdin.buffer.read()
        return self.stdin

    def noise(self, folder):
        """Print the secret values of a project on stderr, as a careless diagnostic could."""
        if not self.scenario.get("noise", True):
            return
        folder = Path(folder)
        token = folder / "secrets/cloudflare-tunnel-token"
        lines = []
        if token.is_file():
            lines.append("tunnel token " + token.read_text().strip())
        for key, value in read_env(folder / "fluxer.env").items():
            if "PASSWORD" in key or "SECRET" in key:
                lines.append(f"{key}={value}")
        data = read_env(folder / ".env").get("FLUXER_DATA_FOLDER")
        if data:
            for key, value in read_env(Path(data) / "secrets.env").items():
                lines.append(f"{key}={value}")
        for line in lines:
            self.err("diagnostic: " + line)

    # Containers -------------------------------------------------------------------------------

    def new_id(self):
        number = self.state["next_id"]
        self.state["next_id"] = number + 1
        return hashlib.sha256(f"container-{number}".encode()).hexdigest()

    def containers(self):
        rows = list(self.state["containers"].values())
        for foreign in self.scenario.get("foreign", []):
            rows.append({
                "id": hashlib.sha256(foreign["name"].encode()).hexdigest(), "name": foreign["name"],
                "project": foreign.get("project", ""), "service": foreign.get("service", ""),
                "working_dir": foreign.get("working_dir", ""), "image": foreign.get("image", "other/image"),
                "status": foreign.get("status", "running"), "health": None, "exit_code": 0,
                "started_at": now_iso(), "env": [],
            })
        return rows

    def find(self, reference):
        for container in self.containers():
            if reference in (container["name"], "/" + container["name"]) or (
                    len(reference) >= 12 and container["id"].startswith(reference)):
                return container
        return None

    @staticmethod
    def labels(container):
        labels = dict(container.get("labels", {}))
        if container.get("project"):
            labels.update({
                "com.docker.compose.project": container["project"],
                "com.docker.compose.project.working_dir": container.get("working_dir", ""),
                "com.docker.compose.service": container.get("service", ""),
                "com.docker.compose.project.config_files": container.get("config_files", ""),
                # docker compose run makes one-off containers.
                "com.docker.compose.oneoff": "True" if container.get("oneoff") else "False",
            })
        return labels

    @staticmethod
    def status_text(container):
        if container["status"] == "running":
            health = container.get("health")
            if health == "healthy":
                return "Up 2 minutes (healthy)"
            if health == "starting":
                return "Up 10 seconds (health: starting)"
            if health == "unhealthy":
                return "Up 6 minutes (unhealthy)"
            return "Up 2 minutes"
        if container["status"] == "restarting":
            return f"Restarting ({container.get('exit_code', 1)}) 5 seconds ago"
        return f"Exited ({container.get('exit_code', 0)}) 1 minute ago"

    def render(self, template, container):
        labels = self.labels(container)
        fields = {
            "Names": container["name"], "Name": container["name"], "ID": container["id"][:12],
            "Image": container["image"], "Status": self.status_text(container), "State": container["status"],
            "Service": container.get("service", ""), "Project": container.get("project", ""),
        }
        text = re.sub(r'\{\{\s*\.Label\s+"([^"]+)"\s*\}\}', lambda match: labels.get(match.group(1), ""), template)
        text = re.sub(r"\{\{\s*json\s+\.\s*\}\}", lambda match: json.dumps(self.inspect_record(container)), text)
        return re.sub(r"\{\{\s*\.(\w+)\s*\}\}", lambda match: fields.get(match.group(1), ""), text)

    def inspect_record(self, container):
        record = {
            "Id": container["id"], "Name": "/" + container["name"],
            "Image": "sha256:" + hashlib.sha256(container["image"].encode()).hexdigest(),
            "Config": {"Image": container["image"], "Labels": self.labels(container), "Env": container.get("env", [])},
            "State": {"Status": container["status"], "Running": container["status"] == "running",
                      "ExitCode": container.get("exit_code", 0), "StartedAt": container.get("started_at", "")},
        }
        if container.get("health"):
            record["State"]["Health"] = {"Status": container["health"]}
        return record

    def matches(self, container, filters):
        labels = self.labels(container)
        for item in filters:
            key, _, value = item.partition("=")
            if key == "label":
                name, has_value, expected = value.partition("=")
                if name not in labels or (has_value and labels[name] != expected):
                    return False
            elif key == "name":
                if not re.search(value, container["name"]):
                    return False
            elif key == "status":
                if container["status"] != value:
                    return False
            elif key == "id":
                if not container["id"].startswith(value):
                    return False
        return True

    # Commands ---------------------------------------------------------------------------------

    def run(self):
        args = self.args
        if not args:
            return 90
        command = args[0]
        handler = getattr(self, "cmd_" + command.replace("-", "_"), None)
        if handler is None:
            return 91
        return handler(args[1:])

    def cmd_version(self, args):
        if self.scenario.get("docker_stopped"):
            self.err("Cannot connect to the Docker daemon at unix:///var/run/docker.sock.")
            return 1
        self.out(self.scenario.get("docker_version", "29.0.0"))
        return 0

    def cmd_ps(self, args):
        show_all = quiet = False
        filters, template = [], None
        index = 0
        while index < len(args):
            argument = args[index]
            if argument in ("-a", "--all"):
                show_all = True
            elif argument in ("-q", "--quiet"):
                quiet = True
            elif argument == "--filter":
                index += 1
                filters.append(args[index])
            elif argument == "--format":
                index += 1
                template = args[index]
            elif argument == "--no-trunc":
                pass
            else:
                return 93
            index += 1
        if self.scenario.get("ps_fail"):
            self.err("Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?")
            return 1
        for container in self.containers():
            if not show_all and container["status"] != "running":
                continue
            if not self.matches(container, filters):
                continue
            if quiet:
                self.out(container["id"][:12])
            elif template is not None:
                self.out(self.render(template, container))
            else:
                self.out(f"{container['id'][:12]} {container['image']} {container['name']}")
        return 0

    def cmd_stop(self, args):
        """docker stop --time N CONTAINER..., as the stopping_docker hook uses when Compose cannot stop a project."""
        references, seconds, index = [], None, 0
        while index < len(args):
            if args[index] in ("--time", "-t", "--timeout"):
                seconds = args[index + 1]
                index += 2
                continue
            if args[index].startswith("-"):
                return 93
            references.append(args[index])
            index += 1
        self.event("docker_stop", containers=[self.find(reference)["name"] for reference in references
                                              if self.find(reference)], time=seconds)
        if self.scenario.get("docker_stop_fail"):
            self.err("Error response from daemon: cannot stop container: tried to kill container, but did not receive an exit event")
            return 1
        for reference in references:
            container = self.find(reference)
            if container is None:
                self.err(f"Error response from daemon: No such container: {reference}")
                return 1
            container.update(status="exited", exit_code=0)
            self.out(reference)
        return 0

    def cmd_inspect(self, args):
        names = []
        index = 0
        while index < len(args):
            if args[index] in ("--type", "-f", "--format"):
                if args[index] != "--type":
                    return 93
                index += 2
                continue
            names.append(args[index])
            index += 1
        records = []
        for name in names:
            container = self.find(name)
            if container is None:
                self.out("[]")
                self.err(f"Error: No such container: {name}")
                return 1
            records.append(self.inspect_record(container))
        self.out(json.dumps(records, indent=4))
        return 0

    def cmd_logs(self, args):
        name = args[-1]
        container = self.find(name)
        if container is None:
            self.err(f"Error: No such container: {name}")
            return 1
        logs = self.scenario.get("logs", {})
        self.out(logs[name] if name in logs else container.get("log", ""))
        return 0

    def cmd_pull(self, args):
        image = args[-1]
        self.event("pull", image=image)
        if image in self.scenario.get("pull_fail", []):
            self.noise(self.cwd)
            self.err(f"Error response from daemon: pull access denied for {image}")
            return 1
        if image not in self.state["images"]:
            self.state["images"].append(image)
        if self.scenario.get("stop_after_pull") and "fluxer" in self.state["containers"]:
            self.state["containers"]["fluxer"]["status"] = "exited"
        if self.scenario.get("grow_database_at_pull") and "fluxer" in self.state["containers"]:
            grown = Path(self.state["containers"]["fluxer"]["data_folder"]) / "postgres/base/grown"
            grown.parent.mkdir(parents=True, exist_ok=True)
            with open(grown, "ab") as stream:
                stream.truncate(self.scenario["grow_database_at_pull"])
        self.out(f"Status: Downloaded newer image for {image}")
        return 0

    def cmd_image(self, args):
        if args[:1] != ["rm"]:
            return 93
        images = [argument for argument in args[1:] if argument not in ("-f", "--force", "--")]
        for image in images:
            self.event("image_rm", image=image)
            if self.scenario.get("image_rm_fail"):
                self.err(f"Error response from daemon: conflict: unable to remove {image}")
                return 1
            if image in self.state["images"]:
                self.state["images"].remove(image)
        return 0

    def cmd_volume(self, args):
        volumes = self.state["volumes"]
        if args[:1] == ["ls"]:
            filters = [args[index + 1] for index, argument in enumerate(args) if argument == "--filter"]
            for name, volume in sorted(volumes.items()):
                labels = volume.get("labels", {})
                if all(labels.get(item.split("=", 2)[1]) == item.split("=", 2)[2] for item in filters
                       if item.startswith("label=") and item.count("=") == 2):
                    self.out(name)
            return 0
        if args[:1] == ["inspect"]:
            names = [argument for argument in args[1:] if not argument.startswith("-")]
            missing = [name for name in names if name not in volumes]
            if missing:
                self.err(f"Error response from daemon: get {missing[0]}: no such volume")
                return 1
            self.out(json.dumps([{"Name": name, "Driver": volumes[name].get("driver", "local"),
                                  "Options": volumes[name].get("options", {}),
                                  "Labels": volumes[name].get("labels", {})} for name in names]))
            return 0
        return 93

    def cmd_exec(self, args):
        while args and args[0].startswith("-"):
            args = args[1:]
        if len(args) < 2:
            return 93
        container = self.find(args[0])
        if container is None or container["status"] != "running":
            self.err(f"Error response from daemon: container {args[0]} is not running")
            return 1
        if args[1] != "fluxerd":
            return 93
        command = args[2:]
        self.event("exec", container=container["name"], command=command)
        if command[:1] == ["backup"]:
            return self.fluxerd_backup(container, command[1:])
        if command[:1] == ["restore"]:
            archive = command[-1]
            if self.scenario.get("exec_restore_fail"):
                self.err(f"fluxerd restore: cannot restore {archive}")
                return 1
            container["health"] = self.scenario.get("health_after_restore", "healthy")
            self.admin_made(container["data_folder"])
            self.out(f"restored the backup of {container.get('domain', DOMAIN)}")
            return 0
        if command == ["setup-token"]:
            progress = self.scenario.get("setup_progress")
            if progress is None and container["data_folder"] in self.state.get("admin_made", []):
                progress = "admin"
            # fluxerd asks its API how far the setup is. After the first admin exists, the token no longer works.
            if progress == "admin":
                self.err("fluxerd setup-token: the admin account exists, so the setup token no longer works. "
                         "Sign in with that account to finish setup")
                return 1
            if progress == "done":
                self.err("fluxerd setup-token: setup is finished, so the setup token no longer works. "
                         "Sign in with the admin account")
                return 1
            self.out(self.scenario.get("setup_token", SETUP_TOKEN + "\nUse it once to create the first admin."))
            return 0
        if command == ["health"]:
            return 0 if container.get("health") == "healthy" else 1
        return 93

    def fluxerd_backup(self, container, args):
        failure = self.scenario.get("backup_fail")
        if failure == "nospace":
            self.err("fluxerd backup: not enough space in /var/lib/fluxer/backups")
            self.out(json.dumps({"Dir": "/var/lib/fluxer/backups", "Need": 4096, "Free": 12}))
            return 3
        if failure:
            self.noise(container["working_dir"])
            self.err("fluxerd backup: the database copy failed")
            return 1
        folder = Path(container["data_folder"]) / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        names = self.scenario.get("backup_names", [])
        if names:
            name = names.pop(0)
        else:
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
            name = f"fluxer-{container.get('domain', DOMAIN)}-{stamp}.tar.zst"
            number = 1
            while (folder / name).exists():
                number += 1
                name = f"fluxer-{container.get('domain', DOMAIN)}-{stamp}-{number}.tar.zst"
        (folder / name).write_bytes(b"fake backup " + name.encode())
        self.event("backup", name=name, reason=args[args.index("--reason") + 1] if "--reason" in args else None)
        self.err("backup: copying the database")
        self.out(f"/var/lib/fluxer/backups/{name}")
        return 0

    # Compose ----------------------------------------------------------------------------------

    def cmd_compose(self, args):
        if args[:1] == ["version"]:
            version = self.scenario.get("compose_version", "2.40.0")
            if args[1:] == ["--short"]:
                self.out(version)
            else:
                self.out(f"Docker Compose version v{version}")
            return 0
        files, project_dir, index = [], self.cwd, 0
        while index < len(args) and args[index].startswith("-"):
            option = args[index]
            if option == "-f":
                files.append(args[index + 1])
            elif option == "--project-directory":
                project_dir = args[index + 1]
            elif option not in ("--env-file", "-p"):
                return 93
            index += 2
        if index >= len(args):
            return 93
        project_dir = Path(project_dir)
        compose_files = [project_dir / name for name in files] or [project_dir / "compose.yaml"]
        container_project = any(path.is_file() and f"name: {CONTAINER_PROJECT}" in path.read_text()
                                for path in compose_files)
        if not container_project:
            return self.classic_compose(project_dir, files, args[index], args[index + 1:])
        return self.container_compose(project_dir, files, args[index], args[index + 1:])

    # The classic project ------------------------------------------------------------------------

    def classic_containers(self, project_dir):
        return [container for container in self.state["containers"].values()
                if container.get("project") == CLASSIC_PROJECT and container.get("working_dir") == str(project_dir)]

    def classic_noise(self, project_dir):
        """Print the secret values of the classic project on stderr, as a careless diagnostic could."""
        if not self.scenario.get("noise", True):
            return
        for key, value in read_env(project_dir / ".env").items():
            if any(word in key for word in ("PASSWORD", "SECRET", "TOKEN", "COOKIE")):
                self.err(f"diagnostic: {key}={value}")
        for path in sorted((project_dir / "secrets").glob("*")):
            if path.is_file():
                self.err(f"diagnostic: {path.name} {path.read_text().strip()}")

    @staticmethod
    def service_names(args, options_with_values=("--timeout", "-t", "--wait-timeout", "--format", "--status")):
        names, index = [], 0
        while index < len(args):
            if args[index] in options_with_values:
                index += 2
                continue
            if not args[index].startswith("-"):
                names.append(args[index])
            index += 1
        return names

    def classic_compose(self, project_dir, files, command, args):
        """The classic project in its own folder, with the services of the old layout."""
        containers = self.classic_containers(project_dir)
        by_service = {container["service"]: container for container in containers}
        if command == "ps":
            show_all = "--all" in args or "-a" in args or "-aq" in args
            quiet = "-q" in args or "-aq" in args
            status = args[args.index("--status") + 1] if "--status" in args else None
            template = args[args.index("--format") + 1] if "--format" in args else None
            wanted = self.service_names([argument for argument in args if argument != "-aq"])
            for container in containers:
                if wanted and container["service"] not in wanted:
                    continue
                if (not show_all or status) and container["status"] != (status or "running"):
                    continue
                if "--services" in args:
                    self.out(container["service"])
                elif quiet:
                    self.out(container["id"][:12])
                elif template:
                    self.out(self.render(template, container))
            return 0
        if command == "stop":
            self.classic_noise(project_dir)
            wanted = self.service_names(args)
            self.event("classic_stop", services=wanted, args=args)
            if self.scenario.get("classic_stop_fail"):
                self.err("Error response from daemon: cannot stop container fluxer-postgres-1")
                return 1
            if self.scenario.get("classic_still_running"):
                return 0
            for container in containers:
                if not wanted or container["service"] in wanted:
                    container["status"] = "exited"
            return 0
        if command == "up":
            self.classic_noise(project_dir)
            wanted = self.service_names(args)
            self.event("classic_up", services=wanted, args=args)
            failure = self.scenario.get("classic_up_fail")
            if failure is True or (failure == "infra" and wanted) or (failure == "all" and not wanted):
                self.err("dependency failed to start: container fluxer-postgres-1 is unhealthy")
                return 1
            for service in wanted or CLASSIC_SERVICES:
                container = by_service.get(service)
                if container is None:
                    container = self.classic_container(project_dir, service)
                    self.state["containers"][container["name"]] = container
                container.update(status="running", health="healthy", started_at=now_iso())
            return 0
        if command == "down":
            self.classic_noise(project_dir)
            volumes = "-v" in args or "--volumes" in args
            self.event("classic_down", volumes=volumes, args=args)
            for container in containers:
                del self.state["containers"][container["name"]]
            if volumes:
                for name in [name for name, volume in self.state["volumes"].items()
                             if volume.get("labels", {}).get("com.docker.compose.project") == CLASSIC_PROJECT]:
                    del self.state["volumes"][name]
            return 0
        return 93

    def classic_container(self, project_dir, service, env=None):
        image = {"postgres": "postgres:16-alpine", "valkey": "valkey/valkey:8", "nats": "nats:2"}.get(
            service, f"ghcr.io/fluxerapp/fluxer-{service}:{CLASSIC_RELEASE}")
        return {
            "id": self.new_id(), "name": f"{CLASSIC_PROJECT}-{service}-1", "project": CLASSIC_PROJECT,
            "service": service, "working_dir": str(project_dir),
            "config_files": ",".join(str(project_dir / name) for name in CLASSIC_COMPOSE_FILES),
            "image": image, "status": "running", "exit_code": 0, "health": "healthy", "started_at": now_iso(),
            "env": env or [],
        }

    def container_env(self, project_dir):
        values = read_env(project_dir / ".env")
        missing = [key for key in ("FLUXER_IMAGE", "CLOUDFLARED_IMAGE", "FLUXER_DATA_FOLDER", "FLUXER_NAS_IP")
                   if not values.get(key)]
        return values, missing

    def container_config(self, project_dir, values):
        environment = {"FLUXER_INSTALL_METHOD": "compose", **read_env(project_dir / "fluxer.env")}
        config = {
            "name": CONTAINER_PROJECT,
            "services": {
                "fluxer": {
                    "container_name": "fluxer", "image": values["FLUXER_IMAGE"], "environment": environment,
                    "ports": [{"target": 7881, "published": "7881", "host_ip": values["FLUXER_NAS_IP"], "protocol": "tcp"},
                              {"target": 7882, "published": "7882", "host_ip": values["FLUXER_NAS_IP"], "protocol": "udp"}],
                    "volumes": [{"type": "bind", "source": values["FLUXER_DATA_FOLDER"], "target": "/var/lib/fluxer",
                                 "bind": {"create_host_path": False}}],
                },
                "cloudflared": {"container_name": "fluxer-cloudflared", "image": values["CLOUDFLARED_IMAGE"]},
            },
            "secrets": {"cloudflare-tunnel-token": {"file": str(project_dir / "secrets/cloudflare-tunnel-token")}},
        }
        return merge(config, json.loads(json.dumps(self.scenario.get("config_patch", {}))))

    def project_containers(self, project_dir):
        return [container for container in self.state["containers"].values()
                if container.get("project") == CONTAINER_PROJECT and container.get("working_dir") == str(project_dir)]

    def start_container(self, project_dir, service, values, force):
        name = "fluxer" if service == "fluxer" else "fluxer-cloudflared"
        image = values["FLUXER_IMAGE"] if service == "fluxer" else values["CLOUDFLARED_IMAGE"]
        existing = self.state["containers"].get(name)
        if existing and existing.get("project") != CONTAINER_PROJECT:
            self.err(f'Error response from daemon: Conflict. The container name "/{name}" is already in use')
            return 1
        if existing and existing["status"] == "running" and existing["image"] == image and not force:
            return 0
        if service == "fluxer" and not self.data_folder_ready(values):
            return 1
        fluxer_env = read_env(project_dir / "fluxer.env")
        kept = existing and existing["image"] == image and not force
        container = {
            "id": existing["id"] if kept else self.new_id(),
            "name": name, "project": CONTAINER_PROJECT, "service": service, "working_dir": str(project_dir),
            "config_files": str(project_dir / "compose.yaml"), "image": image, "status": "running",
            "exit_code": 0, "health": None, "started_at": now_iso(),
            "env": [f"{key}={value}" for key, value in fluxer_env.items()],
            "data_folder": values["FLUXER_DATA_FOLDER"], "domain": fluxer_env.get("FLUXER_DOMAIN", DOMAIN),
            "release": values.get("FLUXER_RELEASE"),
        }
        # Docker keeps the log of a container that it starts again, and deletes it with a recreated one.
        container["log"] = (existing.get("log", "") if kept else "") + self.scenario.get("image_logs", {}).get(image, "")
        if service == "fluxer":
            health = self.scenario.get("health", {}).get(image, "healthy")
            refusal = self.pre_upgrade_backup(values)
            if refusal:
                # fluxerd exits 1, and restart: unless-stopped starts it again and again.
                container.update(status="restarting", exit_code=1, health="starting")
                container["log"] += refusal
            elif health == "exited":
                container["status"] = "exited"
                container["exit_code"] = 1
            else:
                container["health"] = health
        if image not in self.state["images"]:
            self.state["images"].append(image)
        self.state["containers"][name] = container
        self.event("start", container=name, image=image)
        return 0

    def data_folder_ready(self, values):
        """compose.yaml binds the data folder with create_host_path: false, so Docker refuses a missing one."""
        data = values["FLUXER_DATA_FOLDER"]
        if Path(data).is_dir():
            return True
        self.err(f'Error response from daemon: invalid mount config for type "bind": bind source path does not exist: {data}')
        return False

    def admin_made(self, data_folder):
        made = self.state.setdefault("admin_made", [])
        if data_folder not in made:
            made.append(data_folder)

    def pre_upgrade_backup(self, values):
        """Like fluxerd before a newer release runs on older data: back up the database or refuse to start.
        Returns the log text of a refusal, or "" when Fluxer starts."""
        data, release = values["FLUXER_DATA_FOLDER"], values.get("FLUXER_RELEASE")
        stamps = self.state.setdefault("stamps", {})
        stamped = stamps.get(data)
        if not release or (stamped and release_key(release) <= release_key(stamped)):
            return ""
        if stamped:
            postgres = Path(data) / "postgres"
            database = sum(path.stat().st_size for path in postgres.rglob("*") if path.is_file() and not path.is_symlink())
            need = database * 2 * 110 // 100
            free = fake_free_bytes(Path(data) / "backups")
            if need > free:
                return (f"[error] the backup before the upgrade from Fluxer {stamped} to {release} failed, so Fluxer did "
                        f"not start: backup: /var/lib/fluxer/backups has {free} bytes free and the backup needs about {need}\n")
        stamps[data] = release
        return ""

    def container_compose(self, project_dir, files, command, args):
        values, missing = self.container_env(project_dir)
        services = ["fluxer", "cloudflared"]
        if command == "config":
            if missing:
                self.err(f'error while interpolating: required variable {missing[0]} is missing a value')
                return 1
            if self.scenario.get("config_fail"):
                self.noise(project_dir)
                self.err("yaml: line 3: mapping values are not allowed in this context")
                return 1
            if "--services" in args:
                self.out("\n".join(services))
                return 0
            if args != ["--format", "json"]:
                return 93
            self.out(json.dumps(self.container_config(project_dir, values), indent=2))
            return 0
        if command == "ps":
            show_all = "--all" in args or "-a" in args
            quiet = "-q" in args
            template = args[args.index("--format") + 1] if "--format" in args else None
            wanted = [argument for argument in args if not argument.startswith("-") and argument != template]
            for container in self.project_containers(project_dir):
                if wanted and container["service"] not in wanted:
                    continue
                if not show_all and container["status"] != "running":
                    continue
                if quiet:
                    self.out(container["id"][:12])
                elif template:
                    self.out(self.render(template, container))
            return 0
        if missing:
            self.err(f'error while interpolating: required variable {missing[0]} is missing a value')
            return 1
        if command == "up":
            self.noise(project_dir)
            if self.scenario.get("up_fail"):
                self.err("Error response from daemon: failed to set up container networking")
                return 1
            force = "--force-recreate" in args
            wanted = [argument for argument in args if not argument.startswith("-")] or services
            # Compose first downloads the images that are missing, and starts nothing when a download fails.
            for service in services:
                image = values["FLUXER_IMAGE"] if service == "fluxer" else values["CLOUDFLARED_IMAGE"]
                if service in wanted and image not in self.state["images"] and image in self.scenario.get("pull_fail", []):
                    self.err(f"Error response from daemon: pull access denied for {image}")
                    return 1
            for service in services:
                if service in wanted and self.start_container(project_dir, service, values, force):
                    return 1
            self.event("up", services=wanted, force=force, files=files)
            return 0
        if command == "stop":
            self.noise(project_dir)
            if self.scenario.get("stop_hang"):
                time.sleep(60)
            if self.scenario.get("stop_fail"):
                self.err("Error response from daemon: cannot stop container")
                return 1
            wanted = [argument for index, argument in enumerate(args)
                      if not argument.startswith("-") and (index == 0 or args[index - 1] not in ("--timeout", "-t"))]
            for container in self.project_containers(project_dir):
                if not wanted or container["service"] in wanted:
                    container["status"] = "exited"
                    container["exit_code"] = 0
            self.event("stop", services=wanted)
            return 0
        if command == "down":
            for container in self.project_containers(project_dir):
                del self.state["containers"][container["name"]]
            self.event("down", volumes="-v" in args)
            return 0
        if command == "pull":
            return 0
        if command == "run":
            return self.compose_run(project_dir, files, values, args)
        return 93

    def compose_run(self, project_dir, files, values, args):
        index = 0
        while index < len(args) and args[index].startswith("-"):
            index += 1
        if args[index:index + 1] != ["fluxer"]:
            return 93
        if not self.data_folder_ready(values):
            return 1
        command = args[index + 1:]
        if command[:1] == ["restore"]:
            archive = command[-1]
            details = {"archive": archive}
            data_folder = Path(values["FLUXER_DATA_FOLDER"])
            fresh = not any(data_folder.iterdir())
            if archive == "-":
                data = self.read_stdin()
                details.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            self.event("run_restore", files=files, **details)
            self.noise(project_dir)
            # The archive is a path inside the container, where the data folder is /var/lib/fluxer.
            if archive != "-" and not (archive.startswith("/var/lib/fluxer/") and (
                    Path(values["FLUXER_DATA_FOLDER"]) / archive[len("/var/lib/fluxer/"):]).is_file()):
                self.err(f"fluxerd restore: open {archive}: no such file or directory")
                return 1
            if (Path(archive).name if archive != "-" else "-") in self.scenario.get("restore_fail", []):
                self.err("fluxerd restore: the backup comes from a newer release")
                return 1
            if fresh:
                # fluxerd makes a new database and secrets.env, then puts the secrets of the backup into the file.
                (data_folder / "postgres").mkdir(mode=0o700)
                (data_folder / "postgres/PG_VERSION").write_text("17\n")
                secrets = data_folder / "secrets.env"
                secrets.write_text(f"FLUXER_SECRET_KEY_BASE={FLUXER_SECRET}\n")
                secrets.chmod(0o600)
                self.event("restore_filled", data_folder=str(data_folder))
            self.admin_made(values["FLUXER_DATA_FOLDER"])
            self.out(f"restored the backup of {read_env(project_dir / 'fluxer.env').get('FLUXER_DOMAIN', DOMAIN)}")
            return 0
        if command == ["check-config"]:
            self.event("run_check_config", files=files)
            self.noise(project_dir)
            if self.scenario.get("check_config_invalid"):
                self.out("FLUXER_EMAIL_SMTP_PORT: not a number\nconfiguration has 1 error")
                return 1
            self.out(f"configuration is valid: 12 services, data in /var/lib/fluxer")
            return 0
        return self.compose_run_other(project_dir, files, values, command)

    def catalog(self):
        """The settings that the fake fluxerd knows: the classic ones and the new ones."""
        names = set(CATALOG_EXTRA)
        for line in (ROOT / ".env.example").read_text().splitlines():
            match = re.match(r"^(?:# )?(FLUXER_[A-Z0-9_]+)=", line)
            if match:
                names.add(match.group(1))
        return sorted(names - set(self.scenario.get("catalog_drop", [])))

    def compose_run_other(self, project_dir, files, values, command):
        """fluxerd import and print-env."""
        if command == ["print-env", "--catalog"]:
            self.event("run_catalog", files=files)
            if self.scenario.get("catalog_fail"):
                self.err("print-env: unknown flag --catalog")
                return 1
            for name in self.catalog():
                self.out(f"{name}=")
            return 0
        if command == ["import", "-"]:
            return self.fluxerd_import(project_dir, files, values)
        return 92

    def fluxerd_import(self, project_dir, files, values):
        data = self.read_stdin()
        details = {"files": files, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        try:
            records = json.loads(data)
            details["containers"] = sorted(record["Name"].lstrip("/") for record in records)
            env = [item for record in records for item in record["Config"]["Env"]]
            details["env_keys"] = sorted({item.split("=", 1)[0] for item in env})
        except (ValueError, KeyError, TypeError):
            env = []
            details["containers"] = None
        classic = {container["service"]: container for container in self.state["containers"].values()
                   if container.get("project") == CLASSIC_PROJECT}
        details["infra_running"] = sorted(service for service in CLASSIC_INFRA
                                          if classic.get(service, {}).get("status") == "running")
        self.event("run_import", **details)
        # The import prints progress on stderr. A careless line shows a secret from the old settings.
        for item in env:
            if item.startswith("FLUXER_SUDO_MODE_SECRET="):
                self.err("import: keeping " + item)
        if "compose.move.yaml" not in files or len(details["infra_running"]) != len(CLASSIC_INFRA):
            self.err("import: cannot reach postgres:5432 on the old network")
            return 1
        if self.scenario.get("open_classic_file"):
            # Like a change of the share permissions while the move runs.
            (Path(classic["api"]["working_dir"]) / self.scenario["open_classic_file"]).chmod(0o666)
        if self.scenario.get("import_fail"):
            self.err("import: copying the uploads failed")
            return 1
        domain = read_env(project_dir / "fluxer.env").get("FLUXER_DOMAIN", DOMAIN)
        name = f"fluxer-{domain}-20261202-083000.tar.zst"
        folder = Path(values["FLUXER_DATA_FOLDER"]) / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"fake import archive")
        self.err("import: copied 12 tables, 3 streams and 42 files")
        if self.scenario.get("kill_at") == "import":
            self.kill_controller = True
            return 1
        self.out("import: done")
        self.out(self.scenario.get("import_output", f"/var/lib/fluxer/backups/{name}"))
        return 0


def release_key(release):
    return tuple(int(part) for part in release.split("."))


def fake_free_bytes(path):
    """The free space that the df shims report for a path."""
    path, env = str(path), os.environ
    if env.get("FAKE_LOW_PATH") and env["FAKE_LOW_PATH"] in path:
        return int(env.get("FAKE_LOW_KIB") or 0) * 1024
    if env.get("FAKE_FREE_KIB") and env.get("FAKE_FREE_PATH", "/") in path:
        return int(env["FAKE_FREE_KIB"]) * 1024
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free


def fake_docker_main(args):
    cwd = os.getcwd()
    stdin = None
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
        log.write(json.dumps({"args": args, "cwd": cwd}) + "\n")
    # docker inspect feeds fluxerd import through a pipe and needs the state lock to do so.
    piped = sys.stdin.buffer.read() if args[-2:] == ["import", "-"] else None
    with locked_state(Path(os.environ["FAKE_DOCKER_STATE"])) as state:
        docker = FakeDocker(state, args, cwd)
        docker.stdin = piped
        code = docker.run()
        stdin = docker.stdin
    if stdin is not None:
        with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
            log.write(json.dumps({"stdin_bytes": len(stdin)}) + "\n")
    sys.stdout.flush()
    if docker.kill_controller:
        # Like a power loss during the step. Close the inherited lock so that the next call can run.
        os.closerange(3, 256)
        os.kill(int(os.environ["FAKE_KILL_PID"]), signal.SIGKILL)
    sys.exit(code)


# Settings that the fake fluxerd knows beyond the classic .env.example, for the move tests.
CATALOG_EXTRA = ("FLUXER_EDGE_MODE", "FLUXER_BACKUP_SCHEDULE", "FLUXER_BACKUP_KEEP", "FLUXER_BACKUP_HOUR",
                 "FLUXER_UPGRADE_COMMAND", "FLUXER_INSTALL_METHOD", "FLUXER_INSTANCE_MOTTO", "FLUXER_GREETING",
                 "FLUXER_LITERAL_PRICE")


def write_executable(path, contents):
    path.write_text(contents)
    path.chmod(0o755)


class ContainerFixture:
    """An Unraid-like folder tree with pools, a plugin with the container bundle, and a fake Docker."""

    def setUp(self):
        # Like a root shell on Unraid. The controller refuses files that other users can change.
        self.addCleanup(os.umask, os.umask(0o022))
        workspace = tempfile.TemporaryDirectory(prefix="fluxer-container-test-")
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name).resolve()
        self.mnt = self.base / "mnt"
        for name in ("nand", "zfs-capacity", "disk1", "disk2", "user/appdata", "user/backups"):
            (self.mnt / name).mkdir(parents=True)
        self.pools = self.base / "boot/config/pools"
        self.shares = self.base / "boot/config/shares"
        self.pools.mkdir(parents=True)
        self.shares.mkdir(parents=True)
        for pool in ("nand", "zfs-capacity"):
            (self.pools / f"{pool}.cfg").write_text('diskFsType="xfs"\n')
        (self.shares / "appdata.cfg").write_text('shareUseCache="only"\nshareCachePool="nand"\n')
        self.plugin = self.base / "plugin"
        shutil.copytree(ROOT / "unraid-plugin/scripts", self.plugin / "scripts")
        shutil.copytree(BUNDLE, self.plugin / "container")
        self.controller = self.plugin / "scripts/fluxerctl"
        self.project = self.base / "appdata/fluxer"
        self.container = self.base / "appdata/fluxer-container"
        self.data = self.mnt / "nand/appdata/fluxer-data"
        self.fakebin = self.base / "bin"
        self.fakebin.mkdir()
        write_executable(self.fakebin / "docker", DOCKER_SHIM)
        write_executable(self.fakebin / "mountpoint", MOUNTPOINT_SHIM)
        write_executable(self.fakebin / "ip", IP_SHIM)
        write_executable(self.fakebin / "logger", LOGGER_SHIM)
        write_executable(self.fakebin / "runlevel", RUNLEVEL_SHIM)
        write_executable(self.fakebin / "pgrep", PGREP_SHIM)
        notify = self.base / "notify"
        write_executable(notify, NOTIFY_SHIM)
        sys.path.insert(0, str(TESTS))
        from fixtures import DF_SHIM, install_missing_tools  # noqa: E402
        real_df = shutil.which("df")
        write_executable(self.fakebin / "df", DF_SHIM.replace("{real_df}", real_df))
        install_missing_tools(self.fakebin)
        self.state_file = self.base / "docker-state.json"
        self.docker_log = self.base / "docker.log"
        self.notify_log = self.base / "notify.log"
        self.syslog = self.base / "syslog"
        self.env = {
            **os.environ,
            "PATH": str(self.fakebin) + os.pathsep + os.environ["PATH"],
            "FLUXER_PLUGIN_DIR": str(self.plugin),
            "FLUXER_PROJECT_DIR": str(self.project),
            "FLUXER_CONTAINER_DIR": str(self.container),
            "FLUXER_LOCK_FILE": str(self.base / "fluxer.lock"),
            "FLUXER_STATE_DIR": str(self.base / "state"),
            "FLUXER_MOUNT_ROOT": str(self.mnt),
            "FLUXER_POOLS_DIR": str(self.pools),
            "FLUXER_SHARES_DIR": str(self.shares),
            "FLUXER_TEST_FS_TYPE": "xfs",
            "FLUXER_TEST_DATA_OWNER": f"{os.getuid()}:{os.getgid()}",
            "FLUXER_POLL_INTERVAL": "0",
            "FLUXER_WAIT_LIMIT": "3",
            "FLUXER_CA_UPDATE_DIR": str(self.base / "ca.update.applications"),
            "FLUXER_NOTIFY_SCRIPT": str(notify),
            # Unraid's settings with the shutdown time-out. Tests that need it write the file.
            "FLUXER_UNRAID_VAR_INI": str(self.base / "var.ini"),
            # event/stopping writes the time when the array stop began here.
            "FLUXER_ARRAY_STOPPING_FILE": str(self.base / "array-stopping"),
            "FAKE_SYSLOG": str(self.syslog),
            # Unraid reboots, so the shutdown time-out limits the stop before Docker stops. FAKE_PROCESS can hold
            # the command line of a process for pgrep.
            "FAKE_RUNLEVEL": "3 6",
            "FAKE_NOTIFY_LOG": str(self.notify_log),
            "FAKE_MOUNTS": ":".join(str(self.mnt / name) for name in ("nand", "zfs-capacity", "disk1", "disk2")),
            "FAKE_DOCKER_STATE": str(self.state_file),
            "FAKE_DOCKER_LOG": str(self.docker_log),
            "FAKE_FREE_PATH": "/",
            "FAKE_FREE_KIB": "",
        }
        self.env.pop("FLUXER_ARRAY_MOUNT", None)
        self.state_file.write_text(json.dumps({"containers": {}, "images": [], "volumes": {}, "scenario": {}}))

    # Running the controller --------------------------------------------------------------------

    def call(self, *args, stdin=None, timeout=60):
        result = subprocess.run(
            ["bash", str(self.controller), *args], env=self.env, text=True, capture_output=True,
            timeout=timeout, stdin=subprocess.DEVNULL if stdin is None else None, input=stdin,
        )
        self.assert_no_secrets(result.stdout + result.stderr)
        return result

    def run_function(self, name, *args):
        """Run one function of the controller and its libraries, without an action."""
        text = self.controller.read_text()
        harness = self.plugin / "scripts/function-harness"
        harness.write_text(text[:text.index('\ncase "$action" in')] + '\n"$action" "$@"\n')
        result = subprocess.run(["bash", str(harness), name, *args], env=self.env, text=True, capture_output=True,
                                timeout=60, stdin=subprocess.DEVNULL)
        self.assert_no_secrets(result.stdout + result.stderr)
        return result

    def success(self, *args):
        result = self.call(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def failure(self, *args, message=None):
        result = self.call(*args)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        if message is not None:
            self.assertIn(message, result.stderr)
        return result

    def assert_no_secrets(self, text):
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def info(self):
        result = self.success("container_info")
        info = json.loads(result.stdout)
        self.assert_no_secrets(json.dumps(info))
        return info

    def operation_file(self):
        path = self.container / ".unraid/operation.json"
        if not path.exists():
            return None
        self.assert_no_secrets(path.read_text())
        return json.loads(path.read_text())

    def notifications(self):
        if not self.notify_log.exists():
            return []
        return [json.loads(line) for line in self.notify_log.read_text().splitlines()]

    # Instance helpers --------------------------------------------------------------------------

    def setup_instance(self, data=None, start=False):
        data = self.data if data is None else data
        self.success("setup", DOMAIN, str(data), NAS_IP)
        token = self.container / "secrets/cloudflare-tunnel-token"
        token.write_text(TUNNEL_TOKEN + "\n")
        token.chmod(0o600)
        env = self.container / "fluxer.env"
        with env.open("a") as stream:
            stream.write(f"FLUXER_EMAIL_SMTP_PASSWORD={SMTP_PASSWORD}\n")
        (data / "secrets.env").write_text(f"FLUXER_SECRET_KEY_BASE={FLUXER_SECRET}\n")
        (data / "secrets.env").chmod(0o600)
        if start:
            self.success("start")
        return data

    def start_with_an_earlier_plugin(self):
        """Set up and start Fluxer with a plugin that bundled OLD_RELEASE and OLD_CLOUDFLARED, then update the
        plugin to the bundled release without a Start since."""
        release = self.plugin / "container/release.json"
        bundled = release.read_bytes()
        release.write_text(json.dumps({"release": OLD_RELEASE, "image": OLD_IMAGE, "cloudflared": OLD_CLOUDFLARED}))
        self.setup_instance(start=True)
        release.write_bytes(bundled)

    def write_compose_env(self, release=OLD_RELEASE, image=OLD_IMAGE, cloudflared=OLD_CLOUDFLARED):
        """Make the instance run an earlier release, as after a plugin update."""
        env = self.container / ".env"
        lines = [line for line in env.read_text().splitlines()
                 if not line.startswith(("FLUXER_RELEASE=", "FLUXER_IMAGE=", "CLOUDFLARED_IMAGE="))]
        lines += [f"FLUXER_RELEASE={release}", f"FLUXER_IMAGE={image}", f"CLOUDFLARED_IMAGE={cloudflared}"]
        env.write_text("\n".join(lines) + "\n")
        env.chmod(0o600)

    def write_backup(self, name, folder=None, contents=None):
        folder = self.data / "backups" if folder is None else folder
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(contents if contents is not None else b"fake backup " + name.encode())
        return path

    @staticmethod
    def touch_private(path):
        """Make a marker file as Settings does, readable only by root."""
        path.touch()
        path.chmod(0o600)
        return path

    def write_state_file(self, name, value):
        folder = self.container / ".unraid"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / name
        path.write_text(json.dumps(value) if not isinstance(value, str) else value)
        path.chmod(0o600)
        return path

    # Fake Docker helpers ---------------------------------------------------------------------

    def docker_state(self):
        return json.loads(self.state_file.read_text())

    def update_docker(self, change):
        state = self.docker_state()
        change(state)
        self.state_file.write_text(json.dumps(state))

    def scenario(self, **values):
        self.update_docker(lambda state: state["scenario"].update(values))

    def set_container(self, name, **values):
        self.update_docker(lambda state: state["containers"][name].update(values))

    def container_state(self, name="fluxer"):
        return self.docker_state()["containers"].get(name)

    def events(self, kind=None):
        events = self.docker_state()["events"]
        return [event for event in events if kind is None or event["kind"] == kind]

    def docker_calls(self):
        if not self.docker_log.exists():
            return []
        return [json.loads(line)["args"] for line in self.docker_log.read_text().splitlines()
                if "args" in json.loads(line)]

    def compose_calls(self):
        return [call[1:] for call in self.docker_calls() if call[:1] == ["compose"] and call[1:2] != ["version"]]

    def clear_docker_log(self):
        if self.docker_log.exists():
            self.docker_log.unlink()
        self.update_docker(lambda state: state.update(events=[]))


# Reports FAKE_FREE_KIB of free space, or FAKE_LOW_KIB for paths that contain FAKE_LOW_PATH.
MOVE_DF_SHIM = '''#!/bin/sh
for path; do :; done
kib=$FAKE_FREE_KIB
if [ -n "$FAKE_LOW_PATH" ]; then
  case "$path" in *"$FAKE_LOW_PATH"*) kib=$FAKE_LOW_KIB ;; esac
fi
printf '%s\\n' 'Filesystem 1024-blocks Used Available Capacity Mounted on'
printf 'test 999999999 1 %s 1%% /\\n' "$kib"
'''

CLASSIC_ENV = """FLUXER_SETTINGS_LOADED='true'
FLUXER_DOMAIN='{domain}'
FLUXER_SETUP_TOKEN='{setup_token}'
FLUXER_S3_ACCESS_KEY='fluxer'
LIVEKIT_API_KEY='fluxer'
POSTGRES_PASSWORD='{postgres}'
FLUXER_SUDO_MODE_SECRET='{sudo}'
FLUXER_ERLANG_COOKIE='{cookie}'
FLUXER_VAPID_PUBLIC_KEY='public-vapid-key-value'
COMPOSE_FILE={compose_files}
FLUXER_DATA_DIR='{data}'
FLUXER_ACME_EMAIL='admin@example.com'
FLUXER_NAS_IP='{nas}'
FLUXER_LIVEKIT_USE_EXTERNAL_IP=true
FLUXER_LIVEKIT_TURN_SERVERS='[]'
TRAEFIK_NETWORK=fluxer-proxy
FLUXER_TUNNEL_SUBNET=172.30.90.0/24
FLUXER_EMAIL_ENABLED=true
FLUXER_EMAIL_PROVIDER=
FLUXER_EMAIL_SMTP_HOST=smtp.example.com
FLUXER_EMAIL_SMTP_PASSWORD='{smtp}'
FLUXER_EMAIL_FROM_NAME='Chat at Example'
FLUXER_LIVEKIT_NODE_IP=203.0.113.1
FLUXER_LITERAL_PRICE='costs $5'
FLUXER_GREETING="Hello $USER"
FLUXER_INSTANCE_MOTTO="It's ours"
FLUXER_RETIRED_SETTING=yes
MY_OWN_KEY=mine
FLUXER_POSTGRES_SHARED_BUFFERS=1GB
FLUXER_API_MEMORY_LIMIT=4gb
FLUXER_EDGE_IMAGE=caddy:2
FLUXER_LOG_MAX_SIZE=20m
"""
# The settings of CLASSIC_ENV that the move check lists, in the order of .env.
CHECK_COPIED = ["FLUXER_EMAIL_ENABLED", "FLUXER_EMAIL_SMTP_HOST", "FLUXER_EMAIL_SMTP_PASSWORD", "FLUXER_EMAIL_FROM_NAME",
                "FLUXER_LIVEKIT_NODE_IP", "FLUXER_LITERAL_PRICE", "FLUXER_RETIRED_SETTING"]
CHECK_LEFT_OUT = ["FLUXER_GREETING", "FLUXER_INSTANCE_MOTTO", "MY_OWN_KEY"]
# The fake fluxerd does not know FLUXER_RETIRED_SETTING, so the move leaves it out.
MOVE_COPIED = [name for name in CHECK_COPIED if name != "FLUXER_RETIRED_SETTING"]
MOVE_LEFT_OUT = CHECK_LEFT_OUT + ["FLUXER_RETIRED_SETTING"]


class MoveFixture(ContainerFixture):
    """A classic project on the last release of the old layout, with its running containers, next to an
    empty place for the single container."""

    def setUp(self):
        super().setUp()
        write_executable(self.fakebin / "df", MOVE_DF_SHIM)
        self.env.update(FAKE_FREE_KIB=str(512 * 1024 * 1024), FAKE_LOW_PATH="", FAKE_LOW_KIB="0")
        self.upgrades = self.project.with_name("fluxer-upgrades")
        bundle = self.plugin / "bundle"
        bundle.mkdir()
        shutil.copy2(ROOT / ".env.example", bundle / ".env.example")
        shutil.copy2(ROOT / "UPSTREAM.json", bundle / "UPSTREAM.json")

    def assert_no_secrets(self, text):
        super().assert_no_secrets(text)
        for secret in CLASSIC_SECRETS:
            self.assertNotIn(secret, text)

    def classic_setup(self, release=CLASSIC_RELEASE, running=True, autostart=True, env=None):
        project = self.project
        project.mkdir(parents=True, mode=0o700)
        for name in (*CLASSIC_COMPOSE_FILES, "Caddyfile", ".env.example", "start.sh"):
            shutil.copy2(ROOT / name, project / name)
            (project / name).chmod(0o644)
        (project / "UPSTREAM.json").write_text(json.dumps({"release": release}) + "\n")
        data = project / "data"
        for volume in CLASSIC_VOLUMES:
            (data / volume).mkdir(parents=True, mode=0o755)
        files = {
            "postgres-data/PG_VERSION": "16\n", "postgres-data/global/pg_control": "control\n",
            "valkey-data/dump.rdb": "valkey\n", "nats-data/jetstream/stream": "nats\n",
            "seaweedfs-data/volume.dat": "uploads " * 100, "traefik-acme/acme.json": "{}\n",
            "edge-data/caddy/pki/authorities/local/root.crt": "root certificate\n",
            "edge-data/caddy/certificates/acme-v02/chat.example.com/chat.example.com.crt": "certificate\n",
            "edge-data/caddy/acme/acme-v02/users/default/default.json": "{}\n",
            "edge-data/caddy/locks/storage.lock": "lock\n",
        }
        for name, text in files.items():
            path = data / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        (data / "traefik-acme").chmod(0o700)
        secrets = project / "secrets"
        secrets.mkdir(mode=0o700)
        for name, value in (("cloudflare-dns-token", CLASSIC_DNS_TOKEN), ("cloudflare-tunnel-token", CLASSIC_TUNNEL_TOKEN)):
            (secrets / name).write_text(value + "\n")
            (secrets / name).chmod(0o600)
        text = env if env is not None else CLASSIC_ENV.format(
            domain=DOMAIN, setup_token=CLASSIC_SETUP_TOKEN, postgres=CLASSIC_POSTGRES_PASSWORD, sudo=CLASSIC_SUDO_SECRET,
            cookie=CLASSIC_COOKIE, compose_files=":".join(CLASSIC_COMPOSE_FILES), data=data, nas=NAS_IP,
            smtp=SMTP_PASSWORD)
        (project / ".env").write_text(text)
        (project / ".env").chmod(0o600)
        if autostart:
            self.touch_private(project / ".unraid-autostart")
        self.upgrades.mkdir(mode=0o700)

        def add(state):
            for key, default in (("containers", {}), ("images", []), ("volumes", {}), ("scenario", {}),
                                 ("events", []), ("next_id", 1)):
                state.setdefault(key, default)
            docker = FakeDocker(state, [], str(project))
            env_lines = [f"FLUXER_DOMAIN={DOMAIN}", f"FLUXER_SUDO_MODE_SECRET={CLASSIC_SUDO_SECRET}",
                         f"POSTGRES_PASSWORD={CLASSIC_POSTGRES_PASSWORD}", f"FLUXER_ERLANG_COOKIE={CLASSIC_COOKIE}"]
            for service in CLASSIC_SERVICES:
                container = docker.classic_container(project, service, env_lines if service in ("api", "unfurl") else None)
                if not running:
                    container["status"] = "exited"
                state["containers"][container["name"]] = container
                if container["image"] not in state["images"]:
                    state["images"].append(container["image"])
            for volume in CLASSIC_VOLUMES:
                state["volumes"][f"{CLASSIC_PROJECT}_{volume}"] = {
                    "driver": "local",
                    "labels": {"com.docker.compose.project": CLASSIC_PROJECT, "com.docker.compose.volume": volume},
                    "options": {"device": str(data / volume), "o": "bind", "type": "none"},
                }
        self.update_docker(add)
        return project

    # Running the move ------------------------------------------------------------------------

    def move_check(self, data=None):
        result = self.success("move_check", str(self.data if data is None else data))
        self.assertEqual(result.stdout.count("\n"), 1, "The check prints one line of JSON")
        check = json.loads(result.stdout)
        self.assertEqual(set(check), {"ready", "problems", "notes", "release", "target", "data_folder", "space_needed",
                                      "space_free", "copied_settings", "left_out_settings"})
        return check

    def call_killable(self, *args):
        """Run the controller so that the fake docker can kill it, as a power loss would."""
        result = subprocess.run(
            ["bash", "-c", 'export FAKE_KILL_PID=$$; exec bash "$@"', "bash", str(self.controller), *args],
            env=self.env, text=True, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        self.assert_no_secrets(result.stdout + result.stderr)
        return result

    def move_record(self):
        path = self.container / ".unraid/move.json"
        self.assert_no_secrets(path.read_text())
        self.assertEqual(stat_mode(path), 0o600)
        return json.loads(path.read_text())

    def classic_containers(self):
        return {container["service"]: container for container in self.docker_state()["containers"].values()
                if container.get("project") == CLASSIC_PROJECT}

    def classic_running(self):
        return sorted(service for service, container in self.classic_containers().items()
                      if container["status"] == "running")

    def located_calls(self):
        """The docker calls, each with "classic", "container" or "other" for the folder it ran in."""
        calls = []
        if not self.docker_log.exists():
            return calls
        for line in self.docker_log.read_text().splitlines():
            entry = json.loads(line)
            if "args" not in entry:
                continue
            where = {str(self.project): "classic", str(self.container): "container"}.get(entry["cwd"], "other")
            calls.append((where, entry["args"]))
        return calls

    def backup_ids(self):
        return sorted(path.name for path in self.upgrades.glob("backup-*"))


def stat_mode(path):
    return os.stat(path).st_mode & 0o7777
