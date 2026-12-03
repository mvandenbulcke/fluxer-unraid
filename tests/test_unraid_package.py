import fcntl
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "tools/build-unraid-plugin.py"
PREFIX = PurePosixPath("usr/local/emhttp/plugins/fluxer")
VERSION = "2026.11.03.9"
REPOSITORY = "example-owner/fluxer-unraid"
ARCHIVE_NAME = f"fluxer-unraid-{VERSION}.tar.gz"
FIXTURE_FILES = {
    ".env.example": b"FLUXER_DOMAIN=chat.example.com\n",
    "docker-compose.yml": b"services: {}\n",
    "docker-compose.proxy.yml": b"services: {}\n",
    "compose.unraid.yml": b"services: {}\n",
    "compose.ingress.yml": b"services: {}\n",
    "compose.voice-direct.yml": b"services: {}\n",
    "Caddyfile": b":8080 { respond OK }\n",
    "setup.sh": b"#!/bin/bash\nexit 0\n",
    "set-tokens.sh": b"#!/bin/bash\nexit 0\n",
    "start.sh": b"#!/bin/bash\nexit 0\n",
    "README.md": b"Fluxer package fixture.\n",
    "CONTRIBUTING.md": b"# Contributing\n\nRun the package tests before a change.\n",
    "PUBLISHING.md": b"# Publishing\n\nTest the release before submission.\n",
    "CHANGELOG.md": (
        b"# Changes\n\n"
        b"## 2026.11.03.10\n\n- Future release marker.\n\n"
        b"## 2026.11.03.9\n\n"
        b"- Preserve application keys during managed upgrades.\n"
        b"- Check outbound tunnel access before the public test.\n\n"
        b"## 2026.11.03.8\n\n- Previous release marker.\n"
    ),
    "docs/README.md": b"# Documentation\n\nRead the installation guide.\n",
    "docs/installation.md": b"# Installation\n\nInstall the plugin from Apps.\n",
    "docs/manual-deployment.md": b"# Manual deployment\n\nUse the saved instance settings.\n",
    "docs/moving.md": b"# Moving\n\nMove to the single container.\n",
    "docs/troubleshooting.md": b"# Troubleshooting\n\nRead the container logs.\n",
    "LICENSE": b"AGPL-3.0-only\n",
    "UPSTREAM.json": b'{"release":"fixture"}\n',
    "voice/voice.compose.yml": b"services: {}\n",
    "unraid-plugin/Fluxer.page": b'Menu="Settings"\nTitle="Fluxer"\n',
    "unraid-plugin/backup-retention.cron": (
        b"0 4 * * * /usr/local/emhttp/plugins/fluxer/scripts/fluxerctl auto_upgrade_run >/dev/null\n"
        b"15 4 * * * /usr/local/emhttp/plugins/fluxer/scripts/fluxerctl retention_cleanup >/dev/null\n"
    ),
    "unraid-plugin/include/control.php": b"<?php\nexit;\n",
    "unraid-plugin/include/lib.php": b"<?php\n",
    "unraid-plugin/scripts/fluxerctl": b"#!/bin/bash\nexit 0\n",
    "unraid-plugin/event/docker_started": b"#!/bin/bash\nexit 0\n",
    "unraid-plugin/event/stopping": b"#!/bin/bash\nexit 0\n",
    "unraid-plugin/event/stopping_docker": b"#!/bin/bash\nexit 0\n",
    "unraid-plugin/images/fluxer.svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>\n',
    "unraid-plugin/container/release.json": json.dumps({
        "release": "2026.1201.184727",
        "image": "ghcr.io/fluxerapp/fluxer:2026.1201.184727@sha256:" + "a" * 64,
        "cloudflared": "cloudflare/cloudflared:2026.10.3@sha256:" + "b" * 64,
        "source_commit": "c" * 40,
        "checked_on": "2026-12-02",
    }).encode() + b"\n",
}
CONTAINER_RELEASE = "unraid-plugin/container/release.json"
PRIVATE_RUNTIME_PATHS = (
    ".env", "secrets/cloudflare-dns-token", "secrets/cloudflare-tunnel-token",
    "data/postgres-data/database", "backups/settings.env", "dist/old-release.txt",
    "certs/server.key", "ca/private.key", "caddy.d/sites/local.caddy",
    "voice/voice.env", "voice/edge.env", "voice/sites.d/voice.caddy",
)
UPGRADE_PATHS = (
    "docker-compose.yml", "docker-compose.proxy.yml", "compose.unraid.yml",
    "compose.ingress.yml", "compose.voice-direct.yml", "Caddyfile", ".env.example",
    "UPSTREAM.json",
)
# These absolute paths move into a temporary root when a test runs the generated plugin scripts.
FAKE_ROOT_PATHS = re.compile(r"(?<![\w.$/@-])/(?:boot|usr/local|var/lock|etc/unraid-version)\b")


class UnraidPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fluxer-package-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / "source"
        self.output = self.base / "output"
        for relative, contents in FIXTURE_FILES.items():
            self.write_source(relative, contents)

    def write_source(self, relative, contents):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def build(self, output=None, version=VERSION, *options):
        return subprocess.run(
            [
                sys.executable, str(BUILDER),
                "--source", str(self.source),
                "--output-dir", str(output or self.output),
                "--repository", REPOSITORY,
                "--version", version,
                *options,
            ],
            text=True, capture_output=True, timeout=20,
        )

    def build_successfully(self, output=None, version=VERSION, *options):
        result = self.build(output, version, *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return output or self.output

    def build_repository(self):
        output = self.base / "repository-output"
        result = subprocess.run(
            [sys.executable, str(BUILDER), "--source", str(ROOT), "--output-dir", str(output)],
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return output

    def write_upgrade_manifest(self, ingress_source=None):
        self.write_source("UPSTREAM.json", b'{"release":"2026.1124.80040"}\n')
        rows = ["2026.1102.205049\t2026.1124.80040"]
        for name in UPGRADE_PATHS:
            digest = hashlib.sha256((self.source / name).read_bytes()).hexdigest()
            source = ingress_source if name == "compose.ingress.yml" and ingress_source else digest
            rows.append(f"{name}\t{source}\t{digest}")
        manifest = ("\n".join(rows) + "\n").encode()
        self.write_source("unraid-plugin/upgrade.tsv", manifest)
        return manifest

    def fake_root(self, name="root"):
        """Create the Unraid paths that the generated plugin scripts use."""
        root = self.base / name
        (root / "etc").mkdir(parents=True)
        (root / "etc/unraid-version").write_text('version="7.1.4"\n')
        (root / "usr/local/sbin").mkdir(parents=True)
        update_cron = root / "usr/local/sbin/update_cron"
        update_cron.write_text(f"#!/bin/bash\necho updated >> '{self.base / 'update_cron.log'}'\n")
        update_cron.chmod(0o755)
        (root / "var/lock").mkdir(parents=True)
        return root

    def run_plugin(self, manifest_path, root, method="install", lock_wait=None):
        """Run the manifest's FILE steps in order like the Unraid plugin command, inside a fake root."""
        if shutil.which("flock") is None:
            self.skipTest("The plugin scripts need flock.")
        result = None
        for entry in ET.parse(manifest_path).getroot().findall("FILE"):
            if entry.get("Method", "install") != method:
                continue
            if entry.get("Name"):
                # The plugin command downloads the archive. Use the one from the build output.
                target = root / entry.get("Name").lstrip("/")
                if not target.exists():
                    shutil.copyfile(manifest_path.with_name(target.name), target)
                self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), entry.findtext("SHA256"))
                continue
            result = self.run_inline(entry.findtext("INLINE"), root, lock_wait)
            if result.returncode != 0:
                break
        return result

    def run_inline(self, script, root, lock_wait=None):
        """Run one INLINE script of the manifest as root inside the fake root."""
        script = FAKE_ROOT_PATHS.sub(lambda match: "@ROOT@" + match.group(0), script)
        script = script.replace(" -C / ", " -C @ROOT@/ ").replace("EUID", "FAKE_EUID")
        if lock_wait is not None and "flock" in script:
            self.assertIn("flock -w 60 ", script)
            script = script.replace("flock -w 60 ", f"flock -w {lock_wait} ")
        for path in re.findall(r"(?<![\w.$/@-])/[A-Za-z][\w./-]*", script):
            self.assertEqual(path, "/dev/null", "A plugin script uses a path outside the fake root.")
        return subprocess.run(
            ["bash", "-c", script.replace("@ROOT@", str(root))],
            env={**os.environ, "FAKE_EUID": "0"}, text=True, capture_output=True, timeout=90,
        )

    def test_manifest_and_checksums_identify_the_actual_release_artifacts(self):
        self.build_successfully()
        self.assertEqual(
            {path.name for path in self.output.iterdir()},
            {ARCHIVE_NAME, "fluxer.plg", "SHA256SUMS"},
        )
        archive_path = self.output / ARCHIVE_NAME
        manifest_path = self.output / "fluxer.plg"
        manifest = ET.parse(manifest_path).getroot()
        repository_url = f"https://github.com/{REPOSITORY}"
        self.assertEqual(manifest.tag, "PLUGIN")
        self.assertEqual(manifest.attrib["name"], "fluxer")
        self.assertEqual(manifest.attrib["version"], VERSION)
        self.assertEqual(manifest.attrib["min"], "7.0.0")
        self.assertEqual(manifest.attrib["max"], "7.99.99")
        self.assertEqual(manifest.attrib["launch"], "Settings/Fluxer")
        self.assertEqual(
            manifest.attrib["pluginURL"],
            f"{repository_url}/releases/latest/download/fluxer.plg",
        )
        payloads = manifest.findall("./FILE[@Name]")
        self.assertEqual(len(payloads), 1)
        payload = payloads[0]
        self.assertEqual(
            payload.attrib["Name"],
            f"/boot/config/plugins/fluxer/{ARCHIVE_NAME}",
        )
        self.assertEqual(
            payload.findtext("URL"),
            f"{repository_url}/releases/download/v{VERSION}/{ARCHIVE_NAME}",
        )
        self.assertEqual(
            payload.findtext("SHA256"),
            hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        )
        checksums = (self.output / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(checksums), 2)
        for line, path in zip(checksums, (archive_path, manifest_path)):
            digest, name = line.split("  ", 1)
            self.assertEqual(name, path.name)
            self.assertEqual(digest, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_archive_ignores_runtime_secrets_and_unlisted_source_files(self):
        marker = b"PRIVATE-RUNTIME-DATA-MUST-NOT-ENTER-THE-PUBLIC-PACKAGE"
        for relative in (*PRIVATE_RUNTIME_PATHS, "compose.private.yml", "unlisted-notes.md"):
            self.write_source(relative, marker)
        self.build_successfully()
        archive_path = self.output / ARCHIVE_NAME
        with tarfile.open(archive_path, "r:gz") as archive:
            actual_files = {member.name for member in archive.getmembers() if member.isfile()}
            expected_files = {
                str(PREFIX / (relative.removeprefix("unraid-plugin/")
                              if relative.startswith("unraid-plugin/") else "bundle/" + relative))
                for relative in FIXTURE_FILES
            }
            self.assertEqual(actual_files, expected_files)
            for member in archive.getmembers():
                name = PurePosixPath(member.name)
                self.assertFalse(name.is_absolute(), member.name)
                self.assertNotIn("..", name.parts)
                self.assertTrue(name == PREFIX or PREFIX in name.parents, member.name)
                self.assertTrue(member.isfile() or member.isdir(), member.name)
        self.assertNotIn(marker, gzip.decompress(archive_path.read_bytes()))

    def test_manifest_uses_only_the_selected_release_notes(self):
        self.build_successfully()
        manifest = ET.parse(self.output / "fluxer.plg").getroot()
        changes = manifest.findtext("CHANGES")
        self.assertIsNotNone(changes)
        self.assertIn("Preserve application keys during managed upgrades.", changes)
        self.assertIn("Check outbound tunnel access before the public test.", changes)
        self.assertNotIn("Future release marker.", changes)
        self.assertNotIn("Previous release marker.", changes)

    def test_manifest_includes_unpublished_sections_since_the_latest_release(self):
        # A version that was never published keeps its notes in the next release.
        self.build_successfully(None, VERSION, "--since", "2026.11.03.7")
        changes = ET.parse(self.output / "fluxer.plg").getroot().findtext("CHANGES")
        self.assertIn("Preserve application keys during managed upgrades.", changes)
        self.assertIn("Previous release marker.", changes)
        self.assertLess(changes.index("### 2026.11.03.9"), changes.index("### 2026.11.03.8"))
        self.assertNotIn("Future release marker.", changes)
        self.build_successfully(self.base / "after-previous", VERSION, "--since", "2026.11.03.8")
        changes = ET.parse(self.base / "after-previous/fluxer.plg").getroot().findtext("CHANGES")
        self.assertIn("Preserve application keys during managed upgrades.", changes)
        self.assertNotIn("Previous release marker.", changes)

    def test_unreleased_changelog_section_is_never_shipped(self):
        # CHANGELOG.md collects changes under Unreleased until a release renames the section.
        changelog = FIXTURE_FILES["CHANGELOG.md"].replace(
            b"# Changes\n\n", b"# Changes\n\n## Unreleased\n\n- Unreleased change marker.\n\n", 1,
        )
        self.write_source("CHANGELOG.md", changelog)
        self.build_successfully(None, VERSION, "--since", "2026.11.03.7")
        changes = ET.parse(self.output / "fluxer.plg").getroot().findtext("CHANGES")
        self.assertIn("Preserve application keys during managed upgrades.", changes)
        self.assertNotIn("Unreleased", changes)

    def test_release_version_rejects_two_digit_build_numbers(self):
        # Unraid compares plugin versions as text, so 2026.11.03.10 sorts before 2026.11.03.9.
        result = self.build(None, "2026.11.03.10")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("N from 1 to 9", result.stderr)
        self.assertFalse(self.output.exists())

    def test_release_must_sort_after_the_latest_release(self):
        for index, since in enumerate(("2026.11.03.9", "2026.11.04.1")):
            with self.subTest(since=since):
                output = self.base / f"rejected-order-{index}"
                result = self.build(output, VERSION, "--since", since)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"must sort after the latest release {since}", result.stderr)
                self.assertFalse(output.exists())

    def test_missing_release_notes_prevent_release_artifacts(self):
        self.write_source("CHANGELOG.md", b"# Changes\n\n## 2026.11.03.8\n\n- Previous release marker.\n")
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(VERSION, result.stderr)
        self.assertFalse(self.output.exists() and any(self.output.iterdir()))

    def test_upgrade_manifest_must_match_the_bundled_files(self):
        manifest = self.write_upgrade_manifest()
        self.build_successfully()
        with tarfile.open(self.output / ARCHIVE_NAME, "r:gz") as archive:
            self.assertEqual(archive.extractfile(str(PREFIX / "upgrade.tsv")).read(), manifest)
        self.write_source("Caddyfile", b":8080 { respond Changed }\n")
        result = self.build(self.base / "rejected-upgrade")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid upgrade checksum: Caddyfile", result.stderr)
        self.assertFalse((self.base / "rejected-upgrade").exists())

    def test_upgrade_manifest_rejects_duplicate_rows_and_wrong_release_order(self):
        rows = self.write_upgrade_manifest().decode().splitlines()
        target = "2026.1124.80040"
        for index, (case, broken, message) in enumerate((
            ("duplicate row", [*rows[:-1], rows[1]], "Unexpected or duplicate upgrade file: docker-compose.yml"),
            ("missing row", rows[:-1], "The upgrade manifest must cover all deployment files."),
            ("same release", [f"{target}\t{target}", *rows[1:]], "a newer target release"),
            ("older target", [f"{target}\t2026.1102.205049", *rows[1:]], "a newer target release"),
            # As text, 2026.1124.195738 sorts before 2026.1124.80040, but its time is later.
            ("later time", [f"2026.1124.195738\t{target}", *rows[1:]], "a newer target release"),
            ("duplicate source", [*rows, "", *rows], "lists source release 2026.1102.205049 twice"),
            ("other target", [*rows, "", "2026.1114.195738\t2026.1201.184727", *rows[1:]],
             "The upgrade target must match the bundled Fluxer release."),
            ("short block", [*rows, "", "2026.1114.195738\t" + target, *rows[1:-1]],
             "The upgrade manifest must cover all deployment files."),
        )):
            with self.subTest(case=case):
                self.write_source("unraid-plugin/upgrade.tsv", ("\n".join(broken) + "\n").encode())
                output = self.base / f"rejected-manifest-{index}"
                result = self.build(output)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(output.exists())

    def test_upgrade_manifest_accepts_a_block_for_each_source_release(self):
        rows = self.write_upgrade_manifest().decode().splitlines()
        manifest = ("\n".join([*rows, "", "2026.1114.195738\t2026.1124.80040", *rows[1:]]) + "\n").encode()
        self.write_source("unraid-plugin/upgrade.tsv", manifest)
        self.build_successfully()
        with tarfile.open(self.output / ARCHIVE_NAME, "r:gz") as archive:
            self.assertEqual(archive.extractfile(str(PREFIX / "upgrade.tsv")).read(), manifest)

    def test_installer_rejects_archive_paths_outside_the_plugin_folder(self):
        if shutil.which("flock") is None:
            self.skipTest("The plugin scripts need flock.")
        self.build_successfully()
        install = next(
            entry.findtext("INLINE") for entry in ET.parse(self.output / "fluxer.plg").getroot().findall("FILE")
            if "tar -xzf" in (entry.findtext("INLINE") or "")
        )
        for index, (member, message) in enumerate((
            (f"{PREFIX}/../../../../../../escape.txt", "The Fluxer package contains an invalid path."),
            (f"{PREFIX}/./scripts/fluxerctl", "The Fluxer package contains an invalid path."),
            ("etc/escape.txt", "The Fluxer package contains an unexpected path."),
        )):
            with self.subTest(member=member):
                root = self.fake_root(f"root-{index}")
                archive = root / "boot/config/plugins/fluxer" / ARCHIVE_NAME
                archive.parent.mkdir(parents=True)
                with tarfile.open(archive, "w:gz") as crafted:
                    folder = tarfile.TarInfo(str(PREFIX))
                    folder.type = tarfile.DIRTYPE
                    crafted.addfile(folder)
                    escape = tarfile.TarInfo(member)
                    escape.size = 7
                    crafted.addfile(escape, io.BytesIO(b"escaped"))
                result = self.run_inline(install, root)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertFalse((root / PREFIX).exists())
                self.assertEqual(list(self.base.rglob("escape.txt")), [])
                self.assertFalse((self.base / "update_cron.log").exists())

    def test_changed_ingress_requires_the_source_digest_in_the_managed_list(self):
        # Start replaces the source release's ingress file only when it knows the file's digest.
        shipped = hashlib.sha256(b"services: {} # shipped ingress\n").hexdigest()
        self.write_upgrade_manifest(ingress_source=shipped)
        result = self.build(self.base / "rejected-ingress")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unraid-plugin/managed-ingress.txt", result.stderr)
        self.assertFalse((self.base / "rejected-ingress").exists())

        managed = f"# Earlier ingress files\n{shipped}\n".encode()
        self.write_source("unraid-plugin/managed-ingress.txt", managed)
        self.build_successfully()
        with tarfile.open(self.output / ARCHIVE_NAME, "r:gz") as archive:
            member = archive.getmember(str(PREFIX / "managed-ingress.txt"))
            self.assertEqual(member.mode, 0o644)
            self.assertEqual(archive.extractfile(member).read(), managed)

        self.write_source("unraid-plugin/managed-ingress.txt", managed + b"not-a-digest\n")
        result = self.build(self.base / "rejected-list")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid digest", result.stderr)
        self.assertFalse((self.base / "rejected-list").exists())

    def test_every_shipped_ingress_file_is_current_or_managed(self):
        # Start refuses an ingress file that it does not know. Keep every committed version known.
        def git(*args):
            return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, timeout=30)

        in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
        if not in_ci and (shutil.which("git") is None or not (ROOT / ".git").exists()):
            self.skipTest("The ingress history needs a git checkout.")
        shallow = git("rev-parse", "--is-shallow-repository")
        if shallow.returncode != 0 or shallow.stdout.strip() != b"false":
            if in_ci:
                self.fail(f"Check out the full git history with fetch-depth 0. {shallow.stderr.decode()}")
            self.skipTest("The ingress history needs the full git history.")
        known = {hashlib.sha256((ROOT / "compose.ingress.yml").read_bytes()).hexdigest()}
        known.update(line for line in (ROOT / "unraid-plugin/managed-ingress.txt").read_text().splitlines()
                     if line and not line.startswith("#"))
        revisions = git("tag", "--list", "v20*").stdout.decode().split()
        revisions += git("log", "--format=%H", "HEAD", "--", "compose.ingress.yml").stdout.decode().split()
        checked = 0
        for revision in revisions:
            shipped = git("show", f"{revision}:compose.ingress.yml")
            if shipped.returncode != 0:
                continue
            checked += 1
            with self.subTest(revision=revision):
                self.assertIn(hashlib.sha256(shipped.stdout).hexdigest(), known)
        self.assertGreater(checked, 0)

    def test_archive_installs_executable_scripts_and_readable_configuration(self):
        self.build_successfully()
        with tarfile.open(self.output / ARCHIVE_NAME, "r:gz") as archive:
            for relative in (
                "scripts/fluxerctl", "event/docker_started", "event/stopping", "event/stopping_docker",
                "bundle/setup.sh", "bundle/set-tokens.sh", "bundle/start.sh",
            ):
                with self.subTest(relative=relative):
                    self.assertEqual(archive.getmember(str(PREFIX / relative)).mode, 0o755)
            for relative in (
                "Fluxer.page", "include/control.php", "include/lib.php", "images/fluxer.svg",
                "bundle/compose.ingress.yml", "bundle/.env.example",
            ):
                with self.subTest(relative=relative):
                    self.assertEqual(archive.getmember(str(PREFIX / relative)).mode, 0o644)
            for member in archive.getmembers():
                self.assertEqual((member.uid, member.gid), (0, 0))
                self.assertEqual(member.mode & 0o6000, 0)

    def test_repository_package_contains_the_controller_and_its_library(self):
        output = self.build_repository()
        archive_path = next(output.glob("fluxer-unraid-*.tar.gz"))
        with tarfile.open(archive_path, "r:gz") as archive:
            for relative in (
                "include/control.php", "include/lib.php", "Fluxer.page", "scripts/fluxerctl", "managed-ingress.txt",
            ):
                with self.subTest(relative=relative):
                    member = archive.getmember(str(PREFIX / relative))
                    self.assertEqual(member.mode, 0o755 if relative.startswith("scripts/") else 0o644)
                    self.assertEqual(archive.extractfile(member).read(), (ROOT / "unraid-plugin" / relative).read_bytes())

    def test_package_contains_the_single_container_bundle(self):
        output = self.build_repository()
        archive_path = next(output.glob("fluxer-unraid-*.tar.gz"))
        with tarfile.open(archive_path, "r:gz") as archive:
            for relative in (
                "container/compose.yaml", "container/compose.move.yaml", "container/release.json",
                "scripts/container.sh", "scripts/move.sh",
            ):
                with self.subTest(relative=relative):
                    member = archive.getmember(str(PREFIX / relative))
                    self.assertEqual(member.mode, 0o755 if relative.startswith("scripts/") else 0o644)
                    self.assertEqual(archive.extractfile(member).read(), (ROOT / "unraid-plugin" / relative).read_bytes())

    def test_single_container_images_are_pinned_by_digest(self):
        release = json.loads((ROOT / "unraid-plugin/container/release.json").read_text())
        self.assertRegex(release["release"], r"^[0-9]{4}\.[0-9]{3,4}\.[0-9]+$")
        self.assertRegex(release["image"], rf"^ghcr\.io/fluxerapp/fluxer:{re.escape(release['release'])}@sha256:[0-9a-f]{{64}}$")
        self.assertRegex(release["cloudflared"], r"^cloudflare/cloudflared:[0-9.]+@sha256:[0-9a-f]{64}$")
        compose = (ROOT / "unraid-plugin/container/compose.yaml").read_text()
        self.assertIn("\nname: fluxer-container\n", compose)
        self.assertIn("    image: ${FLUXER_IMAGE:?", compose)
        self.assertIn("    image: ${CLOUDFLARED_IMAGE:?", compose)

    def test_build_checks_the_single_container_release(self):
        valid = json.loads(FIXTURE_FILES[CONTAINER_RELEASE])
        image = "ghcr.io/fluxerapp/fluxer:2026.1201.184727@sha256:"
        cloudflared = "cloudflare/cloudflared:2026.10.3@sha256:"
        cases = (
            (b'{"release": ', "is not valid JSON"),
            (b"[]", "must hold a JSON object."),
            ({key: value for key, value in valid.items() if key != "image"}, "needs image as a string."),
            ({**valid, "cloudflared": None}, "needs cloudflared as a string."),
            ({**valid, "release": "2026.12.1"}, "must look like 2026.1201.184727."),
            ({**valid, "image": "ghcr.io/fluxerapp/fluxer:2026.1201.184727"},
             "must be ghcr.io/fluxerapp/fluxer:<release>@sha256:<64 hex digits>."),
            ({**valid, "image": image + "a" * 63}, "must be ghcr.io/fluxerapp/fluxer:<release>@sha256:<64 hex digits>."),
            ({**valid, "image": "docker.io/fluxerapp/fluxer:2026.1201.184727@sha256:" + "a" * 64},
             "must be ghcr.io/fluxerapp/fluxer:<release>@sha256:<64 hex digits>."),
            ({**valid, "image": "ghcr.io/fluxerapp/fluxer:2026.1127.90000@sha256:" + "a" * 64},
             "The image tag 2026.1127.90000 in unraid-plugin/container/release.json must equal the release 2026.1201.184727."),
            ({**valid, "cloudflared": "cloudflare/cloudflared:2026.10.3"},
             "must be cloudflare/cloudflared:<version>@sha256:<64 hex digits>."),
            ({**valid, "cloudflared": cloudflared + "B" * 64},
             "must be cloudflare/cloudflared:<version>@sha256:<64 hex digits>."),
            ({**valid, "source_commit": "219b478"}, "must be the 40 character upstream commit of the release."),
            ({**valid, "checked_on": "2026-13-02"}, "must be a date such as 2026-12-02."),
        )
        for index, (contents, message) in enumerate(cases):
            with self.subTest(message=message, index=index):
                self.write_source(CONTAINER_RELEASE, contents if isinstance(contents, bytes) else json.dumps(contents).encode())
                output = self.base / f"rejected-release-{index}"
                result = self.build(output)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertTrue(result.stderr.startswith("Build failed: "), result.stderr)
                self.assertFalse(output.exists())
        (self.source / CONTAINER_RELEASE).unlink()
        result = self.build(self.base / "rejected-missing-release")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Required package file is missing: {CONTAINER_RELEASE}", result.stderr)
        self.write_source(CONTAINER_RELEASE, FIXTURE_FILES[CONTAINER_RELEASE])
        self.build_successfully()

    def test_archive_bytes_do_not_depend_on_output_folder_or_source_metadata(self):
        first = self.build_successfully()
        for relative in FIXTURE_FILES:
            path = self.source / relative
            path.chmod(0o700)
            os.utime(path, (1_000_000, 2_000_000))
        second = self.build_successfully(self.base / "second-output")
        for name in (ARCHIVE_NAME, "fluxer.plg", "SHA256SUMS"):
            with self.subTest(name=name):
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())

    def test_source_symlinks_cannot_import_files_into_the_public_archive(self):
        outside = self.base / "private-file"
        outside.write_bytes(b"private content outside the package source")
        for index, relative in enumerate((
            "setup.sh", "unraid-plugin/scripts/fluxerctl", "voice/voice.compose.yml",
        )):
            with self.subTest(relative=relative):
                path = self.source / relative
                original = path.read_bytes()
                path.unlink()
                path.symlink_to(outside)
                output = self.base / f"rejected-symlink-{index}"
                try:
                    result = self.build(output)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("symbolic link", result.stderr)
                    self.assertFalse(output.exists())
                finally:
                    path.unlink()
                    path.write_bytes(original)

    def test_runtime_paths_inside_the_plugin_fail_the_build(self):
        for index, relative in enumerate((
            ".env", "secrets/token.txt", "data/database.txt", "backups/keys.txt", "dist/old.txt",
        )):
            with self.subTest(relative=relative):
                path = self.write_source("unraid-plugin/" + relative, b"private runtime content")
                output = self.base / f"rejected-runtime-{index}"
                try:
                    result = self.build(output)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("reserved path", result.stderr)
                    self.assertFalse(output.exists())
                finally:
                    path.unlink()
                    while path.parent != self.source / "unraid-plugin":
                        path = path.parent
                        path.rmdir()

    def test_docker_stop_hook_stops_fluxer_in_the_foreground_with_a_time_limit(self):
        # Unraid waits for each stopping_docker hook, then stops Docker. A hook in the background would let Docker
        # stop first. The time limit keeps a stuck stop from holding up the array stop.
        hook = (ROOT / "unraid-plugin/event/stopping_docker").read_text()
        commands = [line for line in hook.splitlines() if "fluxerctl" in line and not line.startswith("#")]
        self.assertEqual(len(commands), 1)
        self.assertRegex(commands[0], r"^timeout --kill-after=\d+ \d+ /usr/local/emhttp/plugins/fluxer/scripts/fluxerctl "
                                      r"docker_stopping >> /var/log/fluxer-unraid.log 2>&1 < /dev/null$")
        start = (ROOT / "unraid-plugin/event/docker_started").read_text()
        self.assertIn("fluxerctl autostart", start)
        self.assertTrue(start.rstrip().endswith("&"), "Automatic start waits for the network, so it runs in the background")

    def test_array_stop_hook_notes_the_time_where_the_docker_stop_reads_it(self):
        # The stop of Fluxer subtracts the time that the array stop used before it, such as for VMs.
        controller = (ROOT / "unraid-plugin/scripts/fluxerctl").read_text()
        path = re.search(r"\$\{FLUXER_ARRAY_STOPPING_FILE:-([^}]+)\}", controller).group(1)
        hook = (ROOT / "unraid-plugin/event/stopping").read_text()
        self.assertIn(f"\ndate +%s > {path} 2>/dev/null\nexit 0\n", hook)

    def test_shipped_scripts_return_explicit_status_values(self):
        # Bash 5.2 gives a bare return the status from before a trap. Cleanup traps call these functions.
        bare_return = re.compile(r"(?:^|[;&|{(]|\bthen|\belse|\bdo)\s*return\s*(?:$|[;&|)}])")
        scripts = [*sorted((ROOT / "unraid-plugin/scripts").iterdir()), *sorted((ROOT / "unraid-plugin/event").iterdir()),
                   ROOT / "setup.sh", ROOT / "set-tokens.sh", ROOT / "start.sh"]
        for script in scripts:
            for number, line in enumerate(script.read_text().splitlines(), 1):
                code = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
                with self.subTest(script=script.name, line=number):
                    self.assertIsNone(bare_return.search(code), line)

    def test_public_files_use_the_documented_example_address(self):
        # The guides, the Settings page and setup use one neutral example LAN address.
        paths = [
            *ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / ".github").rglob("*.yml"),
            ROOT / "setup.sh", ROOT / "set-tokens.sh", ROOT / "start.sh",
            ROOT / "templates/fluxer.xml", ROOT / "ca_profile.xml",
            *(path for path in (ROOT / "unraid-plugin").rglob("*") if path.is_file()),
        ]
        address = re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b")
        for path in paths:
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertLessEqual(set(address.findall(path.read_text(errors="replace"))), {"192.168.1.10"})

    def test_maintenance_jobs_append_to_the_private_log(self):
        jobs = [line for line in (ROOT / "unraid-plugin/backup-retention.cron").read_text().splitlines()
                if line and not line.startswith("#")]
        self.assertEqual([job.split(" >> ")[0].split("/fluxerctl ")[1] for job in jobs],
                         ["auto_upgrade_run", "retention_cleanup", "certificate_check", "backup_copy_run scheduled"])
        self.assertEqual([job.split()[:5] for job in jobs][-1], ["45", "*", "*", "*", "*"],
                         "The copy runs hourly and copies once a day, after Fluxer's backup hour in UTC")
        for job in jobs:
            with self.subTest(job=job):
                self.assertIn(" umask 077; /usr/local/emhttp/plugins/fluxer/scripts/fluxerctl ", job)
                self.assertTrue(job.endswith(" >> /var/log/fluxer-unraid.log 2>&1 < /dev/null"), job)

    def test_ingress_routes_to_edge_without_the_docker_socket(self):
        # Traefik faces the internet. It reads one fixed route from a file, not containers from Docker.
        ingress = (ROOT / "compose.ingress.yml").read_text()
        self.assertNotIn("docker.sock", ingress)
        self.assertNotIn("--providers.docker", ingress)
        self.assertIn("      - --providers.file.filename=/etc/traefik/dynamic.yml\n", ingress)
        self.assertIn("    configs:\n      - source: traefik-dynamic\n        target: /etc/traefik/dynamic.yml\n", ingress)
        route = ingress.split("\nconfigs:\n  traefik-dynamic:\n    content: |\n", 1)[1]
        self.assertEqual(route, (
            "      http:\n"
            "        routers:\n"
            "          fluxer:\n"
            "            rule: Host(`${FLUXER_DOMAIN:?Set FLUXER_DOMAIN in .env}`)\n"
            "            entryPoints:\n"
            "              - websecure\n"
            "            service: fluxer\n"
            "            tls:\n"
            "              certResolver: dns-cloudflare\n"
            "        services:\n"
            "          fluxer:\n"
            "            loadBalancer:\n"
            "              passHostHeader: true\n"
            "              servers:\n"
            "                - url: http://edge:8080\n"
        ))

    def test_a_new_domain_changes_the_traefik_service(self):
        # Compose before 2.37.3 copies the route config only into a new container. The service hash
        # covers the service, not the config, so the domain must also be part of the service.
        ingress = (ROOT / "compose.ingress.yml").read_text()
        service = ingress.split("\n  traefik:\n", 1)[1].split("\n  cloudflared:\n", 1)[0]
        self.assertIn("    labels:\n      fluxer.route-host: ${FLUXER_DOMAIN:?Set FLUXER_DOMAIN in .env}\n", service)
        compose = shutil.which("docker")
        if compose is None or subprocess.run([compose, "compose", "version"], capture_output=True).returncode != 0:
            self.skipTest("Docker Compose is not installed.")
        hashes = []
        for domain in ("chat.example.com", "chat2.example.com"):
            env = {**os.environ, "FLUXER_DOMAIN": domain, "FLUXER_DATA_DIR": "/srv/fluxer/data", "FLUXER_ACME_EMAIL": "admin@example.com"}
            result = subprocess.run(
                [compose, "compose", "-p", "fluxer", "-f", str(ROOT / "compose.ingress.yml"), "config", "--hash", "traefik"],
                env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            hashes.append(result.stdout)
        self.assertNotEqual(hashes[0], hashes[1])

    def test_compose_images_are_pinned_by_digest(self):
        # A tag can move to another image. A digest names exactly one image index.
        files = sorted(ROOT.glob("*.yml")) + sorted((ROOT / "voice").glob("*.yml"))
        images = 0
        for path in files:
            for line in path.read_text().splitlines():
                if line.strip().startswith("image:"):
                    images += 1
                    with self.subTest(path=path.name, line=line.strip()):
                        self.assertRegex(line, r"@sha256:[0-9a-f]{64}\}?$")
        self.assertGreater(images, 2)

    def test_merged_compose_config_gives_traefik_no_docker_socket(self):
        # Checks the real bundle files with Docker Compose. It needs no Docker daemon.
        if shutil.which("docker") is None or shutil.which("openssl") is None or subprocess.run(
                ["docker", "compose", "version"], capture_output=True, timeout=30).returncode != 0:
            self.skipTest("This check needs Docker Compose and OpenSSL.")
        project = self.base / "project"
        project.mkdir()
        for name in (*UPGRADE_PATHS, "setup.sh"):
            shutil.copy2(ROOT / name, project / name)
        setup = subprocess.run(["bash", "setup.sh", "chat.example.com", "admin@example.com", "192.168.1.10"],
                               cwd=project, text=True, capture_output=True, timeout=60)
        self.assertEqual(setup.returncode, 0, setup.stderr)
        result = subprocess.run(["docker", "compose", "config", "--format", "json"],
                                cwd=project, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        sources = [volume.get("source") for service in config["services"].values() for volume in service.get("volumes", [])]
        self.assertNotIn("/var/run/docker.sock", sources)
        traefik = config["services"]["traefik"]
        self.assertEqual([option for option in traefik["command"] if option.startswith("--providers.")],
                         ["--providers.file.filename=/etc/traefik/dynamic.yml"])
        self.assertEqual(traefik["configs"], [{"source": "traefik-dynamic", "target": "/etc/traefik/dynamic.yml"}])
        route = config["configs"]["traefik-dynamic"]["content"]
        self.assertIn("rule: Host(`chat.example.com`)", route)
        self.assertIn("url: http://edge:8080", route)
        for name in ("traefik", "cloudflared"):
            with self.subTest(service=name):
                service = config["services"][name]
                self.assertRegex(service["image"], r"@sha256:[0-9a-f]{64}$")
                self.assertTrue(service["deploy"]["resources"]["limits"]["memory"])
                self.assertEqual(service["restart"], "unless-stopped")
                self.assertEqual(service["logging"]["options"], {"max-size": "10m", "max-file": "3"})

    def test_generated_installer_and_remove_scripts_have_valid_bash_syntax(self):
        self.build_successfully()
        manifest = ET.parse(self.output / "fluxer.plg").getroot()
        scripts = manifest.findall("./FILE[@Run='/bin/bash']/INLINE")
        self.assertEqual(len(scripts), 3)
        for index, script in enumerate(scripts):
            with self.subTest(script=index):
                result = subprocess.run(
                    ["bash", "-n"], input=script.text, text=True,
                    capture_output=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_plugin_update_removes_dropped_files_and_old_archives(self):
        root = self.fake_root()
        plugin = root / PREFIX
        flash = root / "boot/config/plugins/fluxer"
        other_plugin = root / "usr/local/emhttp/plugins/other/Other.page"
        other_plugin.parent.mkdir(parents=True)
        other_plugin.write_text("Menu=Settings\n")
        # The first release ships files that the next release drops.
        self.write_source("unraid-plugin/include/legacy.php", b"<?php\nexit;\n")
        self.write_source("unraid-plugin/scripts/old-helper", b"#!/bin/bash\nexit 0\n")
        first = self.build_successfully(self.base / "first", "2026.11.03.8")
        result = self.run_plugin(first / "fluxer.plg", root)
        self.assertEqual(result.returncode, 0, result.stderr)
        for relative in ("include/legacy.php", "scripts/old-helper", "bundle/voice/voice.compose.yml"):
            self.assertTrue((plugin / relative).is_file(), relative)
        self.assertTrue((flash / "fluxer-unraid-2026.11.03.8.tar.gz").is_file())

        for relative in ("unraid-plugin/include/legacy.php", "unraid-plugin/scripts/old-helper", "voice/voice.compose.yml"):
            (self.source / relative).unlink()
        second = self.build_successfully(self.base / "second")
        result = self.run_plugin(second / "fluxer.plg", root)
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(second / ARCHIVE_NAME, "r:gz") as archive:
            packaged = {member.name.rstrip("/") for member in archive.getmembers()}
            for member in archive.getmembers():
                if member.isfile():
                    self.assertEqual((root / member.name).read_bytes(), archive.extractfile(member).read())
        installed = {path.relative_to(root).as_posix() for path in plugin.rglob("*")} | {str(PREFIX)}
        self.assertEqual(installed, packaged)
        self.assertEqual({path.name for path in flash.iterdir()}, {ARCHIVE_NAME, "backup-retention.cron"})
        self.assertEqual(
            (flash / "backup-retention.cron").read_bytes(), FIXTURE_FILES["unraid-plugin/backup-retention.cron"],
        )
        self.assertTrue(other_plugin.is_file())

        result = self.run_plugin(second / "fluxer.plg", root, "remove")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("application data remain in place", result.stdout)
        self.assertFalse(plugin.exists())
        self.assertFalse(flash.exists())
        self.assertTrue(other_plugin.is_file())
        self.assertEqual((self.base / "update_cron.log").read_text().split(), ["updated"] * 3)

    def test_plugin_update_waits_for_a_running_operation(self):
        # An upgrade or restore reads the bundled files while it holds the controller lock.
        root = self.fake_root()
        self.build_successfully()
        with (root / "var/lock/fluxer-unraid.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.run_plugin(self.output / "fluxer.plg", root, lock_wait=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn("A Fluxer operation is running. Update the plugin after it finishes.", result.stderr)
        self.assertFalse((root / PREFIX).exists())
        self.assertFalse((self.base / "update_cron.log").exists())

    def test_manifest_version_range_matches_ca_template(self):
        manifest = ET.parse(self.build_repository() / "fluxer.plg").getroot()
        template = ET.parse(ROOT / "templates/fluxer.xml").getroot()
        for attribute, element in (
            ("min", "MinVer"), ("max", "MaxVer"), ("pluginURL", "PluginURL"),
            ("support", "Support"), ("project", "Project"), ("author", "PluginAuthor"),
        ):
            with self.subTest(attribute=attribute):
                self.assertEqual(manifest.attrib[attribute], template.findtext(element))

    def test_default_version_matches_the_newest_changelog_section(self):
        default = re.search(r'^DEFAULT_VERSION = "([^"]+)"$', BUILDER.read_text(), re.MULTILINE).group(1)
        headings = [line[3:] for line in (ROOT / "CHANGELOG.md").read_text().splitlines() if line.startswith("## ")]
        # Changes wait under an Unreleased section at the top until the release gets its version.
        if headings and headings[0] == "Unreleased":
            headings = headings[1:]
        self.assertNotIn("Unreleased", headings)
        self.assertEqual(default, headings[0])
        # The builder ships no notes for the Unreleased section.
        self.assertTrue(all(re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.[1-9]", heading) for heading in headings), headings)

    def test_gitignore_covers_private_runtime_paths(self):
        if shutil.which("git") is None or not (ROOT / ".git").exists():
            self.skipTest("The ignore rules need a git checkout.")
        public = (
            ".env.example", "voice/voice.env.example", "voice/edge.env.example",
            "voice/sites.d/voice.caddy.example", "compose.ingress.yml", "unraid-plugin/managed-ingress.txt",
        )
        result = subprocess.run(
            ["git", "-C", str(ROOT), "check-ignore", "--no-index", *PRIVATE_RUNTIME_PATHS, *public],
            capture_output=True, text=True, timeout=30,
        )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertEqual(set(result.stdout.split()), set(PRIVATE_RUNTIME_PATHS))

    def test_ca_overview_starts_with_description_and_keeps_attribution(self):
        # Community Applications cards show only the start of the text.
        attribution = (
            "Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated "
            "with, endorsed, or sponsored by Lime Technology, Inc."
        )
        for path, element in ((ROOT / "templates/fluxer.xml", "Overview"), (ROOT / "ca_profile.xml", "Profile")):
            with self.subTest(path=path.name):
                text = ET.parse(path).getroot().findtext(element)
                self.assertTrue(text.startswith("Unofficial"), text[:80])
                self.assertIn(attribution, text[:300])
                self.assertEqual(text[text.index("Unraid"):][:7], "Unraid®")


if __name__ == "__main__":
    unittest.main()
