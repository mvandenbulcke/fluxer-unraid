# Contribute to Fluxer for Unraid

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

This repository packages an unofficial beta plugin for Unraid 7. Keep changes within the installer, controller, local Compose overrides, tests, and documentation. The beta was submitted to Community Applications on November 3, 2026. This repository records no Apps approval.

## Propose a change

1. Search [existing issues](https://github.com/mvandenbulcke/fluxer-unraid/issues) for the same problem.
2. Describe the trigger and expected behavior in an issue or pull request.
3. Make the smallest change that fixes the problem.
4. Run the checks below.
5. Explain the result, test evidence, and any limits in the pull request.

Add a regression test when a change can affect application keys, persistent data, port bindings, or ownership of an existing Compose project. Documentation changes need accurate links and examples. They do not need new runtime tests.

Keep the official upstream bundle separate from local packaging changes. `UPSTREAM.json` records the upstream release and checksum. Review the upstream changes before you add a guided upgrade. See the [release process](PUBLISHING.md#prepare-a-fluxer-upgrade).

## Required checks

Use Bash, Python 3.11 or newer, PHP, jq, OpenSSL, and ShellCheck 0.11 for these checks. Ubuntu 24.04 has bash 5.2, like Unraid 7.0 and 7.1. GitHub runs the same checks there and on the latest Ubuntu.

```bash
for script in setup.sh set-tokens.sh start.sh unraid-plugin/scripts/* unraid-plugin/event/docker_started; do
  bash -n "$script" || exit
done
shellcheck setup.sh set-tokens.sh start.sh unraid-plugin/scripts/* unraid-plugin/event/docker_started
for file in unraid-plugin/include/*.php tests/*.php; do php -l "$file" || exit; done
python3 -m unittest discover -s tests -v
python3 tools/build-unraid-plugin.py
git diff --check
```

ShellCheck reads its settings from `.shellcheckrc`. GitHub installs it with `pipx run --spec shellcheck-py==0.11.0.1 shellcheck`. The test suite takes about a minute. To run four test modules at a time, as GitHub does:

```bash
cd tests && printf '%s\n' test_*.py | sed 's/\.py$//' | xargs -P 4 -n 1 python3 -m unittest
```

The tests run on Linux, like Unraid. Each test module also runs alone, such as `python3 -m unittest tests/test_unraid_restore.py`. The shared fixtures are in `tests/fixtures.py`. The tests point the controller at temporary folders with these variables, which exist only for tests: `FLUXER_PLUGIN_DIR`, `FLUXER_PROJECT_DIR`, `FLUXER_LOCK_FILE`, `FLUXER_STATE_DIR`, `FLUXER_START_TIMEOUT`, `FLUXER_ARRAY_MOUNT`, `FLUXER_MOUNT_ROOT`, and `FLUXER_NOTIFY_SCRIPT`.

The builder uses the version and repository defaults in its source. Record changes under `## Unreleased` at the top of [CHANGELOG.md](CHANGELOG.md). Before a release build or tag, rename that section to `## YYYY.MM.DD.N` and set `DEFAULT_VERSION` in `tools/build-unraid-plugin.py` to the same version. A package test checks that they match. For a release, pass the intended version and repository as described in [PUBLISHING.md](PUBLISHING.md). The GitHub checks must pass for the final commit.

The GitHub release page records the current public version. Keep release and submission claims consistent with their recorded results.

Changes to runtime behavior also need a separate Unraid 7 test system. Check installation, start, stop, update, and restart behavior for the affected path. Confirm that application keys and data remain unchanged. Record tests that you cannot complete in the [test record](docs/manual-deployment.md#checks). Keep test results there, and link to it from other documents.

The test record separates operator reports from maintainer tests. Do not describe operator reports as independent maintainer tests.

## Report a bug

Include these details in [GitHub Issues](https://github.com/mvandenbulcke/fluxer-unraid/issues):

- Plugin and Unraid versions.
- Docker Engine and Docker Compose versions, and the installed and bundled Fluxer releases from **Settings > Fluxer**, if known.
- For an upgrade or restore problem, its status message and whether automatic upgrades are on.
- Steps that cause the problem, expected behavior, and actual behavior.
- The affected service and its health state.
- A short relevant log excerpt after removing secrets and personal details.

Never attach `.env`, token files, setup keys, passwords, complete Compose output, or Docker inspect output. Remove personal email addresses, hostnames, and IP addresses from log excerpts. Package logs can include private values even when the error itself contains no secret.
