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

Keep the official upstream bundle separate from local packaging changes. `UPSTREAM.json` records the classic release and checksum. `unraid-plugin/container/release.json` records the single container release and its image digests. Review the upstream changes before you change either. See the [release process](PUBLISHING.md#prepare-a-fluxer-upgrade) and [Bump the single container release](PUBLISHING.md#bump-the-single-container-release).

## Required checks

Use Bash, Python 3.11 or newer, PHP, jq, OpenSSL, and ShellCheck 0.11 for these checks. Ubuntu 24.04 has bash 5.2, like Unraid 7.0 and 7.1. GitHub runs the same checks there and on the latest Ubuntu.

```bash
for script in setup.sh set-tokens.sh start.sh unraid-plugin/scripts/* unraid-plugin/event/docker_started; do
  bash -n "$script" || exit
done
shellcheck setup.sh set-tokens.sh start.sh unraid-plugin/scripts/* unraid-plugin/event/docker_started
! grep -nE '(^|[;&|{(]|\bthen|\bdo|\belse)[[:space:]]*return[[:space:]]*($|[;&|})#])' \
  setup.sh set-tokens.sh start.sh unraid-plugin/scripts/* unraid-plugin/event/docker_started
for file in unraid-plugin/include/*.php tests/*.php; do php -l "$file" || exit; done
python3 -m unittest discover -s tests -v
python3 tools/build-unraid-plugin.py
git diff --check
```

The `grep` line finds a bare `return`. Bash 5.2 gives a bare `return` in a trap the status from before the trap, so always return an explicit status, such as `return 0`. ShellCheck reads its settings from `.shellcheckrc`. GitHub installs it with `pipx run --spec shellcheck-py==0.11.0.1 shellcheck`. The test suite takes about 10 minutes on one core. To run four test modules at a time, as GitHub does:

```bash
cd tests && printf '%s\n' test_*.py | sed 's/\.py$//' | xargs -P 4 -n 1 python3 -m unittest
```

The tests run on Linux, like Unraid. Each test module also runs alone, such as `python3 -m unittest tests/test_unraid_restore.py`. They never use the real Docker. A fake `docker` command on `PATH` records each call and answers from a state file.

| Module | What it covers |
| --- | --- |
| `test_unraid_controller.py`, `test_unraid_upgrade.py`, `test_unraid_restore.py`, `test_unraid_retention.py`, `test_unraid_auto_upgrade.py` | The classic layout: Start, Stop, the guided upgrade, restore, backup retention, and scheduled upgrades |
| `test_container.py` | The single container: the layout, data folder rules, setup, Start and Stop, status, upgrades with rollback, backups, backup copies, restores, and secrets in the log |
| `test_move.py` | The move check, the move and its rollback, **Finish the move**, and **Undo the move** |
| `test_redact.py` | The helper that hides secret values in command output |
| `test_unraid_php.py`, `test_unraid_settings_page.py` | The PHP checks and the Settings page |
| `test_unraid_package.py`, `test_docs.py` | The package build, the bundled files, the guides, and their links |

The shared fixtures are in `tests/fixtures.py` for the classic layout and in `tests/container_fixtures.py` for the single container and the move. The fake Docker of the single container is plain Python in `container_fixtures.py`. Its docstring lists the scenario keys that make a command fail or report another result.

The tests point the controller at temporary folders with these variables. They exist only for tests. Do not set them on Unraid.

| Variable | Default | Purpose |
| --- | --- | --- |
| `FLUXER_PLUGIN_DIR` | `/usr/local/emhttp/plugins/fluxer` | The installed plugin files |
| `FLUXER_PROJECT_DIR` | `/mnt/user/appdata/fluxer` | The classic project folder |
| `FLUXER_CONTAINER_DIR` | `/mnt/user/appdata/fluxer-container` | The Fluxer folder of the single container |
| `FLUXER_LOCK_FILE` | `/var/lock/fluxer-unraid.lock` | The lock that lets one operation run at a time |
| `FLUXER_STATE_DIR` | `/var/local/fluxer-unraid` | The result of the last Start, Stop, or automatic start |
| `FLUXER_START_TIMEOUT` | `2700` | Seconds that Start may take |
| `FLUXER_ARRAY_MOUNT` | `/mnt/user` | The folder that shows that the array runs |
| `FLUXER_MOUNT_ROOT` | `/mnt` | The folder that holds the pools and disks, for space checks and data folder checks |
| `FLUXER_POOLS_DIR` | `/boot/config/pools` | One `.cfg` file for each pool |
| `FLUXER_SHARES_DIR` | `/boot/config/shares` | One `.cfg` file for each share, with its mover settings |
| `FLUXER_TEST_FS_TYPE` | Empty | A file system type, such as `xfs`, that replaces the one `stat -f` reports |
| `FLUXER_TEST_DATA_OWNER` | `65532:65532` | The owner of the data folder, so that tests run without root |
| `FLUXER_POLL_INTERVAL` | `5` | Seconds between health checks |
| `FLUXER_WAIT_LIMIT` | Empty | An upper limit in seconds for every health wait |
| `FLUXER_NOTIFY_SCRIPT` | Unraid's `notify` script | The command that sends Unraid alerts |
| `FLUXER_CA_UPDATE_DIR` | `/boot/config/plugins/ca.update.applications` | The settings of CA Docker Auto Update |

The builder uses the version and repository defaults in its source. Record changes under `## Unreleased` at the top of [CHANGELOG.md](CHANGELOG.md). Before a release build or tag, rename that section to `## YYYY.MM.DD.N` and set `DEFAULT_VERSION` in `tools/build-unraid-plugin.py` to the same version. A package test checks that they match. For a release, pass the intended version and repository as described in [PUBLISHING.md](PUBLISHING.md). The GitHub checks must pass for the final commit.

The GitHub release page records the current public version. Keep release and submission claims consistent with their recorded results.

Changes to runtime behavior also need a separate Unraid 7 test system. Check installation, start, stop, update, and restart behavior for the affected path. Confirm that application keys and data remain unchanged. Record tests that you cannot complete in the [test record](docs/manual-deployment.md#checks). Keep test results there, and link to it from other documents.

The test record separates operator reports from maintainer tests. Do not describe operator reports as independent maintainer tests.

## Report a bug

Include these details in [GitHub Issues](https://github.com/mvandenbulcke/fluxer-unraid/issues):

- Plugin and Unraid versions.
- Docker Engine and Docker Compose versions, and the installed and bundled Fluxer releases from **Settings > Fluxer**, if known.
- Whether Fluxer runs in the single container or as a classic install.
- For an upgrade, restore, or move problem, its status message and whether automatic upgrades are on.
- Steps that cause the problem, expected behavior, and actual behavior.
- The affected container or service and its health state.
- A short relevant log excerpt after removing secrets and personal details.

Never attach `.env`, `fluxer.env`, `secrets.env`, token files, setup keys, passwords, complete Compose output, or Docker inspect output. Remove personal email addresses, hostnames, and IP addresses from log excerpts. Package logs can include private values even when the error itself contains no secret.
