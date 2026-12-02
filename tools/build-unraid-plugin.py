#!/usr/bin/env python3
"""Build a versioned Unraid plugin without instance data or credentials."""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath


DEFAULT_REPOSITORY = "https://github.com/mvandenbulcke/fluxer-unraid"
DEFAULT_VERSION = "2026.12.02.2"
PLUGIN_PREFIX = PurePosixPath("usr/local/emhttp/plugins/fluxer")
REQUIRED_BUNDLE_FILES = (
    ".env.example",
    "docker-compose.yml",
    "docker-compose.proxy.yml",
    "compose.unraid.yml",
    "compose.ingress.yml",
    "compose.voice-direct.yml",
    "Caddyfile",
    "setup.sh",
    "set-tokens.sh",
    "start.sh",
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "PUBLISHING.md",
    "docs/README.md",
    "docs/installation.md",
    "docs/manual-deployment.md",
    "docs/moving.md",
    "docs/troubleshooting.md",
    "LICENSE",
    "UPSTREAM.json",
)
OPTIONAL_BUNDLE_FILES = (
    "voice/Caddyfile.voice",
    "voice/voice-http.compose.yml",
    "voice/voice.compose.yml",
    "voice/voice-edge.compose.yml",
    "voice/sites.d/voice.caddy.example",
    "voice/voice.env.example",
    "voice/edge.env.example",
)
BUNDLE_DIRECTORIES = ("ca", "certs", "caddy.d", "caddy.d/sites")
UPGRADE_FILES = {
    ".env.example", "Caddyfile", "UPSTREAM.json", "docker-compose.yml",
    "docker-compose.proxy.yml", "compose.unraid.yml", "compose.ingress.yml",
    "compose.voice-direct.yml",
}
PLUGIN_SUFFIXES = {
    ".cfg", ".cron", ".css", ".html", ".js", ".json", ".md", ".page", ".php",
    ".png", ".sh", ".svg", ".tsv", ".txt", ".yaml",
}
FORBIDDEN_COMPONENTS = {".git", ".env", "data", "secrets", "backups", "dist"}
MANAGED_INGRESS_LIST = "unraid-plugin/managed-ingress.txt"
CONTAINER_RELEASE = "unraid-plugin/container/release.json"


def fail(message: str) -> None:
    raise ValueError(message)


def repository_slug(value: str) -> str:
    value = value.removeprefix("https://github.com/").removesuffix("/")
    value = value.removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", value):
        fail("Use a public GitHub URL or owner/repository for --repository.")
    return value


def release_version(value: str, option: str = "--version") -> str:
    # Unraid compares plugin versions as text, so 2026.11.03.10 would sort before 2026.11.03.9.
    if not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.[1-9]", value):
        fail(f"Use YYYY.MM.DD.N for {option}, with N from 1 to 9. Use the next date for more releases.")
    year, month, day, _ = map(int, value.split("."))
    try:
        dt.date(year, month, day)
    except ValueError as error:
        fail(f"Invalid release date: {error}")
    return value


def source_file(source: Path, relative: str) -> Path:
    path = source / relative
    current = source
    for component in PurePosixPath(relative).parts:
        current /= component
        if current.is_symlink():
            fail(f"The package cannot contain a symbolic link: {relative}")
    if not path.is_file():
        fail(f"Required package file is missing: {relative}")
    return path


def package_inventory(source: Path) -> dict[PurePosixPath, Path | None]:
    inventory: dict[PurePosixPath, Path | None] = {PLUGIN_PREFIX: None}

    def add(relative: PurePosixPath, path: Path | None) -> None:
        if relative in inventory and inventory[relative] != path:
            fail(f"Duplicate package path: {relative}")
        inventory[relative] = path
        for parent in relative.parents:
            if parent == PLUGIN_PREFIX or PLUGIN_PREFIX in parent.parents:
                inventory.setdefault(parent, None)

    plugin_source = source / "unraid-plugin"
    source_file(source, "unraid-plugin/Fluxer.page")
    source_file(source, "unraid-plugin/backup-retention.cron")
    for path in sorted(plugin_source.rglob("*")):
        relative = PurePosixPath(path.relative_to(plugin_source).as_posix())
        if path.is_symlink():
            fail(f"The plugin source cannot contain a symbolic link: {relative}")
        if path.name == ".DS_Store":
            continue
        if (
            any(part in FORBIDDEN_COMPONENTS for part in relative.parts)
            or any(part.startswith(".") for part in relative.parts)
            or relative.parts[0] == "bundle"
        ):
            fail(f"The plugin source contains a reserved path: {relative}")
        if path.is_dir():
            add(PLUGIN_PREFIX / relative, None)
            continue
        if not path.is_file():
            fail(f"Unsupported plugin source file: {relative}")
        executable_script = relative.parts[0] in {"scripts", "event"} and path.read_bytes().startswith(b"#!")
        if path.suffix not in PLUGIN_SUFFIXES and not executable_script:
            fail(f"Unsupported plugin source file type: {relative}")
        add(PLUGIN_PREFIX / relative, path)

    for relative in REQUIRED_BUNDLE_FILES:
        add(PLUGIN_PREFIX / "bundle" / relative, source_file(source, relative))
    for relative in OPTIONAL_BUNDLE_FILES:
        if (source / relative).exists() or (source / relative).is_symlink():
            add(PLUGIN_PREFIX / "bundle" / relative, source_file(source, relative))
    for relative in BUNDLE_DIRECTORIES:
        add(PLUGIN_PREFIX / "bundle" / relative, None)
    return inventory


def write_archive(target: Path, inventory: dict[PurePosixPath, Path | None]) -> None:
    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        with temporary.open("wb") as raw:
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped:
                with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as archive:
                    for relative, source in sorted(inventory.items()):
                        entry = tarfile.TarInfo(str(relative))
                        entry.uid = entry.gid = 0
                        entry.uname = entry.gname = "root"
                        entry.mtime = 0
                        if source is None:
                            entry.type = tarfile.DIRTYPE
                            entry.mode = 0o755
                            archive.addfile(entry)
                            continue
                        contents = source.read_bytes()
                        executable = source.suffix == ".sh" or any(
                            component in {"scripts", "event"} for component in relative.parts
                        )
                        entry.mode = 0o755 if executable else 0o644
                        entry.size = len(contents)
                        archive.addfile(entry, io.BytesIO(contents))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def managed_ingress_digests(source: Path) -> set[str]:
    """Return the digests of older managed ingress files that Start may replace."""
    path = source / MANAGED_INGRESS_LIST
    if not path.exists() and not path.is_symlink():
        return set()
    digests = set()
    for line in source_file(source, MANAGED_INGRESS_LIST).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            if not re.fullmatch(r"[0-9a-f]{64}", line):
                fail(f"Invalid digest in {MANAGED_INGRESS_LIST}: {line}")
            digests.add(line)
    return digests


RELEASE_PATTERN = re.compile(r"[0-9]{4}\.[0-9]{4}\.[0-9]{1,6}")


def release_key(value: str) -> tuple[int, ...]:
    """Fluxer drops leading zeros from the release time, so compare each part as a number."""
    return tuple(map(int, value.split(".")))


def check_upgrade_manifest(source: Path) -> None:
    manifest = source / "unraid-plugin/upgrade.tsv"
    if not manifest.exists() and not manifest.is_symlink():
        return
    text = source_file(source, "unraid-plugin/upgrade.tsv").read_text(encoding="utf-8")
    # One block for each supported source release, separated by blank lines.
    blocks: list[list[str]] = [[]]
    for line in text.splitlines():
        if line:
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])
    blocks = [block for block in blocks if block]
    if not blocks:
        fail("The upgrade manifest must name a source release and a newer target release.")
    upstream = json.loads(source_file(source, "UPSTREAM.json").read_text(encoding="utf-8"))
    managed = managed_ingress_digests(source)
    sources = set()
    for lines in blocks:
        versions = lines[0].split("\t")
        if (
            len(versions) != 2
            or not all(RELEASE_PATTERN.fullmatch(version) for version in versions)
            or release_key(versions[0]) >= release_key(versions[1])
        ):
            fail("The upgrade manifest must name a source release and a newer target release.")
        if not isinstance(upstream, dict) or upstream.get("release") != versions[1]:
            fail("The upgrade target must match the bundled Fluxer release.")
        if versions[0] in sources:
            fail(f"The upgrade manifest lists source release {versions[0]} twice.")
        sources.add(versions[0])
        seen = set()
        for line in lines[1:]:
            fields = line.split("\t")
            if len(fields) != 3:
                fail("Each upgrade file must have a path and two SHA256 checksums.")
            name, installed, bundled = fields
            if name not in UPGRADE_FILES or name in seen:
                fail(f"Unexpected or duplicate upgrade file: {name}")
            if not re.fullmatch(r"[0-9a-f]{64}", installed) or bundled != sha256(source_file(source, name)):
                fail(f"Invalid upgrade checksum: {name}")
            # Start replaces the source release's ingress file before an upgrade, so it must know that file.
            if name == "compose.ingress.yml" and installed != bundled and installed not in managed:
                fail(f"Add the source compose.ingress.yml digest to {MANAGED_INGRESS_LIST}.")
            seen.add(name)
        if seen != UPGRADE_FILES:
            fail("The upgrade manifest must cover all deployment files.")


# The patterns of container_read_bundle in unraid-plugin/scripts/container.sh. The controller refuses a
# release.json that does not match them, and then Setup, Start, upgrades and the move cannot run.
FLUXER_IMAGE_PATTERN = re.compile(r"ghcr\.io/fluxerapp/fluxer:([0-9.]+)@sha256:[0-9a-f]{64}")
CLOUDFLARED_IMAGE_PATTERN = re.compile(r"cloudflare/cloudflared:[0-9.]+@sha256:[0-9a-f]{64}")


def check_container_release(source: Path) -> None:
    """Check the release of the single container that the controller reads from release.json."""
    path = source_file(source, CONTAINER_RELEASE)
    try:
        release = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        fail(f"{CONTAINER_RELEASE} is not valid JSON: {error}")
    if not isinstance(release, dict):
        fail(f"{CONTAINER_RELEASE} must hold a JSON object.")
    for key in ("release", "image", "cloudflared", "source_commit", "checked_on"):
        if not isinstance(release.get(key), str):
            fail(f"{CONTAINER_RELEASE} needs {key} as a string.")
    version = release["release"]
    if not RELEASE_PATTERN.fullmatch(version):
        fail(f"The release {version!r} in {CONTAINER_RELEASE} must look like 2026.1201.184727.")
    image = FLUXER_IMAGE_PATTERN.fullmatch(release["image"])
    if not image:
        fail(f"The image in {CONTAINER_RELEASE} must be ghcr.io/fluxerapp/fluxer:<release>@sha256:<64 hex digits>.")
    if image.group(1) != version:
        fail(f"The image tag {image.group(1)} in {CONTAINER_RELEASE} must equal the release {version}.")
    if not CLOUDFLARED_IMAGE_PATTERN.fullmatch(release["cloudflared"]):
        fail(f"The cloudflared image in {CONTAINER_RELEASE} must be cloudflare/cloudflared:<version>@sha256:<64 hex digits>.")
    if not re.fullmatch(r"[0-9a-f]{40}", release["source_commit"]):
        fail(f"source_commit in {CONTAINER_RELEASE} must be the 40 character upstream commit of the release.")
    checked = release["checked_on"]
    try:
        dated = bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", checked)) and bool(dt.date.fromisoformat(checked))
    except ValueError:
        dated = False
    if not dated:
        fail(f"checked_on in {CONTAINER_RELEASE} must be a date such as 2026-12-02.")


def version_key(value: str) -> tuple[int, ...]:
    return tuple(map(int, value.split(".")))


def release_notes(source: Path, version: str, since: str | None = None) -> str:
    """Return the notes for version and for every unpublished version after since, newest first."""
    lines = source_file(source, "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    sections: dict[str, str] = {}
    headings = [index for index, line in enumerate(lines) if line.startswith("## ")]
    for start, end in zip(headings, [*headings[1:], len(lines)]):
        heading = lines[start][3:].strip()
        if re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.\d+", heading):
            sections[heading] = "\n".join(lines[start + 1:end]).strip()
    if not sections.get(version):
        fail(f"Add release notes for {version} to CHANGELOG.md.")
    selected = [
        heading for heading in sections
        if heading == version or (
            since is not None and version_key(since) < version_key(heading) < version_key(version)
        )
    ]
    selected.sort(key=version_key, reverse=True)
    return "\n".join(f"### {heading}\n\n{sections[heading]}\n" for heading in selected if sections[heading])


def build_manifest(repository: str, version: str, archive_name: str, digest: str, changes: str) -> bytes:
    repository_url = f"https://github.com/{repository}"
    cache_path = f"/boot/config/plugins/fluxer/{archive_name}"
    plugin_path = f"/{PLUGIN_PREFIX}"
    manifest = ET.Element("PLUGIN", {
        "name": "fluxer",
        "author": repository.split("/", 1)[0],
        "version": version,
        "launch": "Settings/Fluxer",
        "pluginURL": f"{repository_url}/releases/latest/download/fluxer.plg",
        "min": "7.0.0",
        "max": "7.99.99",
        "support": f"{repository_url}/issues",
        "project": repository_url,
        "icon": "comments",
    })
    ET.SubElement(manifest, "CHANGES").text = changes
    preflight = ET.SubElement(manifest, "FILE", {"Run": "/bin/bash"})
    ET.SubElement(preflight, "INLINE").text = """
set -euo pipefail
if (( EUID != 0 )); then
  printf '%s\\n' 'Install the Fluxer plugin as root.' >&2
  exit 1
fi
if [[ ! -r /etc/unraid-version ]]; then
  printf '%s\\n' 'The Fluxer plugin requires Unraid 7.' >&2
  exit 1
fi
source /etc/unraid-version
if [[ "${version:-}" != 7.* ]]; then
  printf '%s\\n' 'The Fluxer plugin supports Unraid 7 only.' >&2
  exit 1
fi
install -d -m 0755 /boot/config/plugins/fluxer
""".strip() + "\n"
    payload = ET.SubElement(manifest, "FILE", {"Name": cache_path})
    ET.SubElement(payload, "URL").text = (
        f"{repository_url}/releases/download/v{version}/{archive_name}"
    )
    ET.SubElement(payload, "SHA256").text = digest
    install = ET.SubElement(manifest, "FILE", {"Run": "/bin/bash"})
    ET.SubElement(install, "INLINE").text = f"""
set -euo pipefail
umask 022
archive='{cache_path}'
prefix='{PLUGIN_PREFIX}'
plugin_path='{plugin_path}'
cron='/boot/config/plugins/fluxer/backup-retention.cron'
if [[ -L "$cron" || ( -e "$cron" && ! -f "$cron" ) ]]; then
  printf '%s\\n' 'The backup schedule path must be a regular file.' >&2
  exit 1
fi
members=$(tar -tzf "$archive")
declare -A packaged=()
while IFS= read -r member; do
  case "$member" in
    "$prefix"|"$prefix/"|"$prefix/"*) ;;
    *) printf '%s\\n' 'The Fluxer package contains an unexpected path.' >&2; exit 1 ;;
  esac
  case "/$member/" in
    *"/../"*|*"/./"*) printf '%s\\n' 'The Fluxer package contains an invalid path.' >&2; exit 1 ;;
  esac
  member=${{member%/}}
  if [[ "$member" != "$prefix" ]]; then packaged[${{member#"$prefix"}}]=1; fi
done <<< "$members"
# An upgrade or restore reads the bundled files. Wait until it finishes.
mkdir -p /var/lock
exec 9>/var/lock/fluxer-unraid.lock
if ! flock -w 60 9; then
  printf '%s\\n' 'A Fluxer operation is running. Update the plugin after it finishes.' >&2
  exit 1
fi
install -d -m 0755 "$plugin_path"
tar -xzf "$archive" -C / --no-same-owner --no-same-permissions "$prefix"
# Remove files that this release no longer ships. Otherwise they stay active until a reboot.
while IFS= read -r -d '' path; do
  relative=${{path#"$plugin_path"}}
  if [[ -z "${{packaged[$relative]:-}}" ]]; then rm -rf -- "$path"; fi
done < <(find "$plugin_path" -xdev -mindepth 1 -depth -print0)
exec 9>&-
install -m 0644 -- "$plugin_path/backup-retention.cron" "$cron"
/usr/local/sbin/update_cron
# Unraid reinstalls the current archive at boot. Archives of earlier versions are no longer used.
find /boot/config/plugins/fluxer -maxdepth 1 -type f -name 'fluxer-unraid-*.tar.gz' ! -name "${{archive##*/}}" -delete
printf '%s\\n' 'Fluxer settings are available under Settings > Fluxer.'
printf '%s\\n' 'Use the Settings page to configure and start the containers.'
""".strip() + "\n"
    remove = ET.SubElement(manifest, "FILE", {"Run": "/bin/bash", "Method": "remove"})
    ET.SubElement(remove, "INLINE").text = f"""
set -euo pipefail
if (( EUID != 0 )); then
  printf '%s\\n' 'Remove the Fluxer plugin as root.' >&2
  exit 1
fi
plugin_path='{plugin_path}'
rm -f -- /boot/config/plugins/fluxer/backup-retention.cron
/usr/local/sbin/update_cron
if [[ -d "$plugin_path" && ! -L "$plugin_path" ]]; then
  find "$plugin_path" -xdev -depth -delete
fi
rm -f -- /boot/config/plugins/fluxer/fluxer-unraid-*.tar.gz
rmdir -- /boot/config/plugins/fluxer 2>/dev/null || true
printf '%s\\n' 'Removed the Fluxer settings plugin.'
printf '%s\\n' 'Existing containers, settings, secrets, and application data remain in place.'
""".strip() + "\n"
    ET.indent(manifest, space="  ")
    return ET.tostring(manifest, encoding="utf-8", xml_declaration=True) + b"\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--since", help="the latest published version; the notes include every later version")
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path)
    arguments = parser.parse_args()
    repository = repository_slug(arguments.repository)
    version = release_version(arguments.version)
    since = release_version(arguments.since, "--since") if arguments.since else None
    if since is not None and not version > since:
        # Unraid offers an update only when the new version sorts after the installed one as text.
        fail(f"Version {version} must sort after the latest release {since}.")
    source = arguments.source.resolve()
    output = (arguments.output_dir or source / "dist").resolve()
    changes = release_notes(source, version, since)
    managed_ingress_digests(source)
    check_upgrade_manifest(source)
    check_container_release(source)
    inventory = package_inventory(source)
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f"fluxer-unraid-{version}.tar.gz"
    write_archive(archive, inventory)
    manifest = output / "fluxer.plg"
    manifest.write_bytes(build_manifest(repository, version, archive.name, sha256(archive), changes))
    ET.parse(manifest)
    checksums = output / "SHA256SUMS"
    checksums.write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in (archive, manifest)),
        encoding="utf-8",
    )
    print(f"Built {archive}")
    print(f"Built {manifest}")
    print(f"Built {checksums}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        print(f"Build failed: {error}", file=sys.stderr)
        sys.exit(1)
