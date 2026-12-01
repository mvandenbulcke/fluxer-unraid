# Fluxer for Unraid documentation

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

Start with the [installation guide](installation.md). It covers the Unraid interface, Cloudflare credentials, HTTPS, direct calls, storage, backups, upgrades, and restore.

## Find a guide

| Task | Guide |
| --- | --- |
| Install through the Unraid interface | [Installation](installation.md) |
| Check appdata, permissions, and backups | [Storage and backups](installation.md#storage-and-backups) |
| Read the log and Unraid alerts | [Logs and alerts](installation.md#logs-and-alerts) |
| Update or remove the plugin | [Updates and removal](installation.md#updates-and-removal) |
| Change the NAS address, email, or domain | [Change settings after setup](installation.md#change-settings-after-setup) |
| Remove Fluxer and all its data | [Remove Fluxer completely](installation.md#remove-fluxer-completely) |
| Upgrade the Fluxer application | [Upgrade Fluxer](installation.md#upgrade-the-fluxer-application) |
| Turn on automatic upgrades | [Automatic upgrades](installation.md#enable-automatic-upgrades) |
| Restore an upgrade backup | [Restore a backup](installation.md#restore-an-upgrade-backup) |
| Remove old backups | [Backup retention](installation.md#set-a-backup-retention-period) |
| Fix an error message from the plugin | [Messages and fixes](troubleshooting.md#messages-and-fixes) |
| Fix a connection or client problem | [Troubleshooting](troubleshooting.md) |
| Recover from a failed upgrade or restore | [Recovery guide](manual-deployment.md#recover-from-an-upgrade) |
| Use Compose or configure an outbound VPN | [Manual deployment](manual-deployment.md) |
| Report a bug or contribute | [Contribution guide](../CONTRIBUTING.md) |
| Review releases and Apps submission work | [Publishing guide](../PUBLISHING.md) and [changelog](../CHANGELOG.md) |

## How the deployment connects

```text
Web app and signaling: Internet -> Cloudflare Tunnel -> Traefik -> Fluxer
Voice and video media: Internet -> router TCP 7881 / UDP 7882 -> LiveKit on the NAS
```

The plugin manages one instance across multiple containers. The stack has 23 services, including Traefik, Cloudflare Tunnel, and a storage initialization service. That initialization service stops after success. It is normal for the other 22 containers to remain running.

The web app uses Fluxer's own account authentication. Callers need no VPN for the direct call setup. An outbound VPN on the NAS needs [additional routing checks](manual-deployment.md#vpn-routing-and-certificates).

## What testing shows

Beta `2026.11.03.6` passed its Settings page and 21 container health checks on Unraid 7.3.4 with Fluxer `2026.1102.205049`. Public HTTP and browser checks passed. The operator reports working voice and video. Text chat and certificate renewal through a VPN alone still need tests.

The guided upgrade, restore, backup retention, and automatic upgrades from the 2026.11.15.x betas are not yet tested on Unraid. Neither are the changes under **Unreleased** in the [changelog](../CHANGELOG.md). The [test record](manual-deployment.md#checks) lists each check and its result.

The beta was submitted to Community Applications on November 3, 2026. This repository records no Apps approval.

This documentation applies to the bundled release recorded in [UPSTREAM.json](../UPSTREAM.json). The package is an unofficial beta for Unraid 7 only.
