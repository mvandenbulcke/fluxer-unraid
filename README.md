# Fluxer for Unraid 7

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

Run the official Fluxer Compose bundle through a native **Settings > Fluxer** page. This unofficial beta uses Cloudflare Tunnel and Traefik for the web app. Voice and video use two direct router port forwards.

**[Open the documentation](docs/README.md)** · [Installation](docs/installation.md) · [Troubleshooting](docs/troubleshooting.md)

## Install the beta

1. Install **Compose Manager Plus** from Unraid Apps.
2. Open **Plugins > Install Plugin** and install this URL:

   ```text
   https://github.com/mvandenbulcke/fluxer-unraid/releases/latest/download/fluxer.plg
   ```

3. Follow the [installation guide](docs/installation.md) for Cloudflare credentials, the HTTPS route, voice ports, and first administrator setup.

The beta was submitted to Community Applications on November 3, 2026. This repository records no Apps approval. Install the beta from the plugin URL above. The [GitHub releases](https://github.com/mvandenbulcke/fluxer-unraid/releases) page shows the current version.

## Requirements

Use Unraid 7, Docker Engine 25 or newer, and Docker Compose 2.24.4 or newer. Allow at least 2 CPU cores, 4 GB of memory, and 20 GB of disk space. Uploads and local backups need more space. See [Fluxer's host requirements](https://fluxer.com/selfhost).

You need a Cloudflare-managed hostname and a public WAN address for direct calls. The [installation guide](docs/installation.md) covers appdata on an SSD or NVMe pool, and an [exclusive appdata share](docs/installation.md#use-the-pool-directly) that keeps the database off the `/mnt/user` share file system. The [manual guide](docs/manual-deployment.md#vpn-routing-and-certificates) covers outbound VPN routing.

## Test status

Beta `2026.11.03.6` passed its Settings page and container health checks on Unraid 7.3.4 with Fluxer `2026.1102.205049`. Public web checks passed, and the operator reports working voice and video. Text chat and certificate renewal through a VPN alone still need tests.

A test build of `2026.12.02.2` passed on Unraid 7.3.4 on December 2, 2026: the plugin update, Start, the guided upgrade from Fluxer `2026.1114.195738` to `2026.1124.80040`, and a restore of its backup. Backup retention, automatic upgrades, and automatic start after Docker starts are not yet tested on Unraid. The [test record](docs/manual-deployment.md#checks) lists each check and its result.

## Upgrades, backups, and restore

The plugin bundles Fluxer `2026.1124.80040`. [Bundle source and checksum](UPSTREAM.json). **Upgrade Fluxer** in **Settings > Fluxer** upgrades `2026.1102.205049` and `2026.1114.195738` to it. It downloads the new release before downtime and saves a local backup before it changes any files. Use the manual procedure for other releases or custom deployments. [Upgrade instructions](docs/installation.md#upgrade-the-fluxer-application)

Fluxer `2026.1124.80040` is the last release with this multi-container layout. Fluxer releases from `2026.1127` run as one container, and upstream no longer updates the older layout, security fixes included. The plugin does not support the new layout yet.

Each upgrade backup can be restored from the same page. Optional settings remove old backups and apply supported upgrades at night. See [Restore a backup](docs/installation.md#restore-an-upgrade-backup), [Backup retention](docs/installation.md#set-a-backup-retention-period), and [Automatic upgrades](docs/installation.md#enable-automatic-upgrades).

## Support and development

Use [GitHub Issues](https://github.com/mvandenbulcke/fluxer-unraid/issues) for package problems. Include versions, reproduction steps, service health, and a short redacted log excerpt. Keep `.env`, tokens, setup keys, and passwords private.

See [CONTRIBUTING.md](CONTRIBUTING.md), [PUBLISHING.md](PUBLISHING.md), and [CHANGELOG.md](CHANGELOG.md) for checks, releases, and changes.

Source code uses the [AGPL-3.0-or-later license](LICENSE). This project does not represent Fluxer or Lime Technology.
