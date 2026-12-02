# Fluxer for Unraid 7

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

Run Fluxer's official single container image through a native **Settings > Fluxer** page. This unofficial beta uses Cloudflare Tunnel for the web app. Voice and video use two direct router port forwards.

**[Open the documentation](docs/README.md)** · [Installation](docs/installation.md) · [Move to the single container](docs/moving.md) · [Troubleshooting](docs/troubleshooting.md)

## Install the beta

1. Install **Compose Manager Plus** from Unraid Apps.
2. Open **Plugins > Install Plugin** and install this URL:

   ```text
   https://github.com/mvandenbulcke/fluxer-unraid/releases/latest/download/fluxer.plg
   ```

3. Follow the [installation guide](docs/installation.md) for the Cloudflare Tunnel token, the data folder, the tunnel route, voice ports, and first administrator setup.

The beta was submitted to Community Applications on November 3, 2026. This repository records no Apps approval. Install the beta from the plugin URL above. The [GitHub releases](https://github.com/mvandenbulcke/fluxer-unraid/releases) page shows the current version.

## Requirements

Use Unraid 7, Docker Engine 25 or newer, and Docker Compose 2.24.4 or newer. Allow at least 2 CPU cores, 4 GB of memory, and 20 GB of disk space. Uploads and backups need more space. See [Fluxer's host requirements](https://fluxer.com/selfhost).

You need a Cloudflare-managed hostname, a Cloudflare Tunnel, and a public WAN address for direct calls. Fluxer keeps its data in a folder on a pool, such as an SSD or NVMe pool. The [installation guide](docs/installation.md#choose-the-data-folder) explains which folders work. The [manual guide](docs/manual-deployment.md#vpn-routing-and-certificates) covers outbound VPN routing.

## Single container and classic installs

New installs run Fluxer `2026.1201.184727` in one container, `fluxer`, next to `fluxer-cloudflared`. The plugin keeps the settings in `/mnt/user/appdata/fluxer-container` and the data in the folder that you choose. It needs only the tunnel token. Fluxer makes its own scheduled backups, and the plugin can copy them to another disk.

Installs made with plugin version `2026.12.02.2` or earlier run the classic layout: the old set of 23 containers with Traefik in `/mnt/user/appdata/fluxer`. Fluxer `2026.1124.80040` is its last release, and upstream no longer updates it, security fixes included. The plugin keeps classic installs working. **Settings > Fluxer** offers a guided move to the single container that keeps your data and can be undone until you finish it. See [Move Fluxer to the single container](docs/moving.md).

## Test status

Beta `2026.11.03.6` passed its Settings page and container health checks on Unraid 7.3.4 with Fluxer `2026.1102.205049`. Public web checks passed, and the operator reports working voice and video. Text chat and certificate renewal through a VPN alone still need tests.

A test build of `2026.12.02.2` passed on Unraid 7.3.4 on December 2, 2026: the plugin update, Start, the guided upgrade from Fluxer `2026.1114.195738` to `2026.1124.80040`, and a restore of its backup. Backup retention, automatic upgrades, and automatic start after Docker starts are not yet tested on Unraid.

The move from a classic install, **Finish the move**, and **Back up now** in the single container passed on Unraid 7.3.4 on December 2, 2026. A new single container install, upgrades, restores, and **Undo the move** are not yet tested on Unraid. Automated tests with a simulated Docker cover them. The [test record](docs/manual-deployment.md#checks) lists each check and its result.

## Upgrades, backups, and restore

The plugin bundles Fluxer `2026.1201.184727` for the single container. [Release and image digest](unraid-plugin/container/release.json). **Upgrade Fluxer** in **Settings > Fluxer** moves the single container to the bundled release. Fluxer saves a backup before the upgrade, and the plugin goes back to the previous release when the new one does not become healthy. See [Upgrade the Fluxer application](docs/installation.md#upgrade-the-fluxer-application).

Fluxer backs up its database, keys, and uploads on a schedule. **Back up now** makes a backup at once, and the plugin can copy the backups to a folder on another disk each day. Each backup can be restored from the same page. See [Storage and backups](docs/installation.md#storage-and-backups) and [Automatic upgrades](docs/installation.md#enable-automatic-upgrades).

For classic installs, the plugin still bundles Fluxer `2026.1124.80040`. [Bundle source and checksum](UPSTREAM.json). The guided upgrade, its backups, restore, and backup retention work as before. See [Upgrade a classic install](docs/installation.md#upgrade-a-classic-install).

## Support and development

Use [GitHub Issues](https://github.com/mvandenbulcke/fluxer-unraid/issues) for package problems. Include versions, the layout, reproduction steps, container health, and a short redacted log excerpt. Keep `.env`, `fluxer.env`, tokens, setup keys, and passwords private.

See [CONTRIBUTING.md](CONTRIBUTING.md), [PUBLISHING.md](PUBLISHING.md), and [CHANGELOG.md](CHANGELOG.md) for checks, releases, and changes.

Source code uses the [AGPL-3.0-or-later license](LICENSE). This project does not represent Fluxer or Lime Technology.
