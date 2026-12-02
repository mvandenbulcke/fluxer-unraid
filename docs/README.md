# Fluxer for Unraid documentation

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

Start with the [installation guide](installation.md). It covers the Unraid interface, the Cloudflare Tunnel, the data folder, direct calls, backups, upgrades, and restore.

New installs run Fluxer in a single container. Installs made with plugin version `2026.12.02.2` or earlier run the classic layout, the old set of containers. Fluxer `2026.1124.80040` is the last classic release, and it gets no more security fixes. Move a classic install with the [moving guide](moving.md).

## Find a guide

| Task | Guide |
| --- | --- |
| Install through the Unraid interface | [Installation](installation.md) |
| Choose where Fluxer keeps its data | [Choose the data folder](installation.md#choose-the-data-folder) |
| Move a classic install to the single container | [Move to the single container](moving.md) |
| Check the folders, backups, and backup copies | [Storage and backups](installation.md#storage-and-backups) |
| Restore a backup | [Restore a backup](installation.md#restore-a-backup) |
| Read the log and Unraid alerts | [Logs and alerts](installation.md#logs-and-alerts) |
| Update or remove the plugin | [Updates and removal](installation.md#updates-and-removal) |
| Change the NAS address or domain | [Change settings after setup](installation.md#change-settings-after-setup) |
| Change Fluxer settings or the containers | [Make local changes](installation.md#make-local-changes) |
| Remove Fluxer and all its data | [Remove Fluxer completely](installation.md#remove-fluxer-completely) |
| Upgrade the Fluxer application | [Upgrade Fluxer](installation.md#upgrade-the-fluxer-application) |
| Turn on automatic upgrades | [Automatic upgrades](installation.md#enable-automatic-upgrades) |
| Run, upgrade, or restore a classic install | [Classic installs](installation.md#classic-installs) |
| Remove old classic backups | [Backup retention](installation.md#set-a-backup-retention-period) |
| Fix an error message from the plugin | [Messages and fixes](troubleshooting.md#messages-and-fixes) |
| Fix a problem with the move | [Move problems](troubleshooting.md#move-problems) and [Move failures](troubleshooting.md#move-failures) |
| Fix a connection or client problem | [Troubleshooting](troubleshooting.md) |
| Recover a classic install from a failed upgrade or restore | [Recovery guide](manual-deployment.md#recover-from-an-upgrade) |
| Run the classic layout by hand or configure an outbound VPN | [Manual deployment](manual-deployment.md) |
| Run the single container without the plugin | Fluxer's [Compose guide](https://docs.fluxer.com/operator/compose/) and [Unraid guide](https://docs.fluxer.com/operator/platforms/unraid/) |
| Report a bug or contribute | [Contribution guide](../CONTRIBUTING.md) |
| Review releases and Apps submission work | [Publishing guide](../PUBLISHING.md) and [changelog](../CHANGELOG.md) |

## How the deployment connects

For the single container:

```text
Web app and signaling: Internet -> Cloudflare Tunnel -> fluxer:8080
Voice and video media: Internet -> router TCP 7881 / UDP 7882 -> fluxer on the NAS
```

The plugin runs two containers: `fluxer` and `fluxer-cloudflared`. Fluxer runs every part, including its own PostgreSQL database and voice server, inside its one container. It reports healthy when all its parts are ready. No container publishes a web port on the NAS.

For a classic install:

```text
Web app and signaling: Internet -> Cloudflare Tunnel -> Traefik -> Fluxer
Voice and video media: Internet -> router TCP 7881 / UDP 7882 -> LiveKit on the NAS
```

A classic install has 23 services, including Traefik, Cloudflare Tunnel, and a storage initialization service. That initialization service stops after success. It is normal for the other 22 containers to remain running.

The web app uses Fluxer's own account authentication. Callers need no VPN for the direct call setup. An outbound VPN on the NAS needs [additional routing checks](manual-deployment.md#vpn-routing-and-certificates).

## What testing shows

Beta `2026.11.03.6` passed its Settings page and 21 container health checks on Unraid 7.3.4 with Fluxer `2026.1102.205049`. Public HTTP and browser checks passed. The operator reports working voice and video. Text chat and certificate renewal through a VPN alone still need tests.

A test build of `2026.12.02.2` passed on Unraid 7.3.4 on December 2, 2026: the plugin update, Start, the guided upgrade from Fluxer `2026.1114.195738` to `2026.1124.80040`, and a restore of its backup. Backup retention, automatic upgrades, and automatic start after Docker starts are not yet tested on Unraid.

The move from a classic install, **Finish the move**, and **Back up now** in the single container passed on Unraid 7.3.4 on December 2, 2026. A new single container install, upgrades, restores, and **Undo the move** are not yet tested on Unraid. Automated tests with a simulated Docker cover them. The [test record](manual-deployment.md#checks) lists each check and its result.

The beta was submitted to Community Applications on November 3, 2026. This repository records no Apps approval.

This documentation applies to the releases recorded in [release.json](../unraid-plugin/container/release.json) for the single container and [UPSTREAM.json](../UPSTREAM.json) for classic installs. The package is an unofficial beta for Unraid 7 only.
