"""Shared fixtures for the tests of the single container layout.

Discover collects only test_*.py files, so it does not run this module on its own.

The fake docker command is fake_docker_main() below. The shim on PATH imports this module and calls
it, so the fake is plain Python that later tests can extend: add a handler method to FakeDocker, or
fill in classic_compose() for the classic project. It keeps its state in one JSON file
(FAKE_DOCKER_STATE): the containers, images and volumes, the calls that matter to the tests, and a
"scenario" dict that tests change to make commands fail or report other results. Every call is also
appended to FAKE_DOCKER_LOG as {"args": [...], "cwd": "...", "stdin": bytes or null}.

Scenario keys (all optional):
  docker_stopped           docker version fails, as when Docker is stopped
  compose_version          the Compose version (default 2.40.0)
  noise                    print secret values from the project files on stderr (default true)
  health                   {image: "healthy" | "starting" | "unhealthy" | "exited"} after a start (default healthy)
  health_after_restore     the health after docker exec fluxer fluxerd restore (default healthy)
  up_fail, stop_fail       compose up or stop exits 1
  pull_fail                [image, ...] that docker pull cannot download
  stop_after_pull          the fluxer container exits after a docker pull, as when someone stops it meanwhile
  config_fail              compose config exits 1
  config_patch             a dict merged into the compose config output
  backup_fail              "nospace" or "error" for fluxerd backup
  backup_names             [file name, ...] that the next backups use
  restore_fail             [archive file name or "-", ...] that compose run restore cannot restore
  exec_restore_fail        docker exec fluxer fluxerd restore exits 1
  image_rm_fail            docker image rm exits 1
  logs                     {container name: text} for docker logs
  setup_token              the output of fluxerd setup-token
  foreign                  [{name, project, working_dir}] containers of another project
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
import subprocess
import sys
import tempfile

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

IP_SHIM = "#!/bin/sh\nprintf '2: br0 inet %s/24 brd 192.168.1.255 scope global br0\\n' \"${FAKE_NAS_IP:-192.168.1.10}\"\n"

NOTIFY_SHIM = '''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_NOTIFY_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
'''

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

    # Output helpers ---------------------------------------------------------------------------

    def out(self, text):
        sys.stdout.write(text if text.endswith("\n") or not text else text + "\n")

    def err(self, text):
        sys.stderr.write(text if text.endswith("\n") else text + "\n")

    def event(self, kind, **details):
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
        if self.find(name) is None:
            self.err(f"Error: No such container: {name}")
            return 1
        self.out(self.scenario.get("logs", {}).get(name, ""))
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
            self.out(f"restored the backup of {container.get('domain', DOMAIN)}")
            return 0
        if command == ["setup-token"]:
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

    def classic_compose(self, project_dir, files, command, args):
        """The classic project. Tests of the move fill this in."""
        return 92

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
        fluxer_env = read_env(project_dir / "fluxer.env")
        container = {
            "id": existing["id"] if existing and existing["image"] == image and not force else self.new_id(),
            "name": name, "project": CONTAINER_PROJECT, "service": service, "working_dir": str(project_dir),
            "config_files": str(project_dir / "compose.yaml"), "image": image, "status": "running",
            "exit_code": 0, "health": None, "started_at": now_iso(),
            "env": [f"{key}={value}" for key, value in fluxer_env.items()],
            "data_folder": values["FLUXER_DATA_FOLDER"], "domain": fluxer_env.get("FLUXER_DOMAIN", DOMAIN),
            "release": values.get("FLUXER_RELEASE"),
        }
        if service == "fluxer":
            health = self.scenario.get("health", {}).get(image, "healthy")
            if health == "exited":
                container["status"] = "exited"
                container["exit_code"] = 1
            else:
                container["health"] = health
        if image not in self.state["images"]:
            self.state["images"].append(image)
        self.state["containers"][name] = container
        self.event("start", container=name, image=image)
        return 0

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
            for service in services:
                if service in wanted and self.start_container(project_dir, service, values, force):
                    return 1
            self.event("up", services=wanted, force=force, files=files)
            return 0
        if command == "stop":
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
        command = args[index + 1:]
        if command[:1] == ["restore"]:
            archive = command[-1]
            details = {"archive": archive}
            if archive == "-":
                data = self.read_stdin()
                details.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            self.event("run_restore", files=files, **details)
            self.noise(project_dir)
            if (Path(archive).name if archive != "-" else "-") in self.scenario.get("restore_fail", []):
                self.err("fluxerd restore: the backup comes from a newer release")
                return 1
            self.out(f"restored the backup of {read_env(project_dir / 'fluxer.env').get('FLUXER_DOMAIN', DOMAIN)}")
            return 0
        if command == ["check-config"]:
            self.event("run_check_config", files=files)
            self.out(f"configuration is valid: 12 services, data in /var/lib/fluxer")
            return 0
        return self.compose_run_other(project_dir, files, values, command)

    def compose_run_other(self, project_dir, files, values, command):
        """Other fluxerd commands, such as import and print-env. Tests of the move fill this in."""
        return 92


def fake_docker_main(args):
    cwd = os.getcwd()
    stdin = None
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
        log.write(json.dumps({"args": args, "cwd": cwd}) + "\n")
    with locked_state(Path(os.environ["FAKE_DOCKER_STATE"])) as state:
        docker = FakeDocker(state, args, cwd)
        code = docker.run()
        stdin = docker.stdin
    if stdin is not None:
        with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
            log.write(json.dumps({"stdin_bytes": len(stdin)}) + "\n")
    sys.stdout.flush()
    sys.exit(code)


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
