# Changelog

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

Each version has an exact heading for the package builder. Release notes separate package changes from runtime test results. Changes for the next release wait under **Unreleased**. The builder never ships that section. Rename it to the release version before the release build.

## Unreleased

These changes are not yet tested on Unraid.

- Traefik reads one fixed route from the Compose file and no longer mounts the Docker socket. **Start Fluxer** updates the managed ingress file and recreates Traefik and Cloudflare Tunnel.
- Pin the Traefik and cloudflared images by digest. Add memory limits, and use the restart and log settings of the other services.
- Refuse Start, automatic start, and upgrades when other users can change the project folder, or when it contains a symbolic link. The message shows the command that fixes the permissions.
- Show the last Start, Stop, or automatic start result under the buttons. Write dated results to `/var/log/fluxer-unraid.log`.
- Stop a start that does not finish within 45 minutes.
- Give each container 60 seconds to stop. Wait up to 600 seconds for health checks after an upgrade or restore.
- Show the Docker status of each container, the data folder, array disk warnings, and the certificate end date.
- Check the certificate daily at 04:30 and send an Unraid alert when it expires within 20 days.
- Check free space before the upgrade backup and the restore copy, before Fluxer stops.
- Create the recovery marker just before an upgrade or restore changes the project. If either stops earlier, **Start Fluxer** and automatic start work again.
- Remove the temporary folders that an interrupted upgrade or restore leaves behind.
- Block the guided and scheduled upgrade when the new release adds settings that the project does not have.
- Record every failed upgrade as the last attempted release. The scheduled job does not retry it.
- Log scheduled upgrade and backup cleanup results to `/var/log/fluxer-unraid.log`. Send an Unraid alert when a scheduled upgrade or a backup removal fails.
- Skip the scheduled upgrade, without using its attempt, while the project is not ready for it.
- Stop the containers that Docker restarts at boot while recovery is pending.
- List every project that a restore moved aside, with its origin.
- Show why a backup cannot be restored, such as another NAS address or a project folder on a separate file system.
- Report the real reason when an upgrade or restore fails.
- Keep the most recent backup when the NAS clock is wrong. Skip cleanup when a backup has a future time.
- Remove the images that only the previous release used after a successful upgrade.
- Support an appdata share that is an exclusive share.
- Show backup times in the time zone of the browser.
- Show each result next to the button that started it.
- Name the field in token errors, and accept a pasted cloudflared command.
- Read quoted values in `.env` like Docker Compose.
- Recreate Traefik and Cloudflare Tunnel on Start only when saved tokens changed and the containers exist.
- Flush all file systems at each upgrade, restore, and cleanup step. The `/mnt/user` share ignored the earlier flush.
- Add the system folders to `PATH`, so the daily jobs find tools such as `ip`.
- Name the bundled file in the message about local ingress changes. Report backups that exist but cannot be used.
- Stop the restored containers after a failed restore on Unraid 7.0 and 7.1.
- Wait for a running Fluxer operation before a plugin update. Remove files and archives that the new release no longer uses.
- Block Unraid 8 in the plugin manifest.
- Give the `certs`, `ca`, `caddy.d`, and `caddy.d/sites` folders mode 755 in new projects.
- Check the release version order, run the checks on two Ubuntu versions, and publish from a separate job.
- Add a table of error messages and their fixes, and guides to change settings, remove Fluxer, and free backup space.

## 2026.11.15.2

This release includes the 2026.11.15.1 changes, which were not released separately.

- List eligible Fluxer backups in Settings and restore the selected release and data.
- Keep a private copy of the project from before the restore.
- Check the restored services before reporting success.
- Add an optional backup retention period. The daily cleanup keeps the newest complete backup.
- Add opt-in daily upgrades for supported releases bundled with the plugin.
- Turn off automatic upgrades when a backup is restored.

The guided upgrade, restore, backup retention, and automatic upgrades are not yet tested on Unraid.

## 2026.11.15.1

Not released separately. Beta 2026.11.15.2 includes these changes.

- Add the required Unraid trademark attribution to the public guides and catalog metadata.
- Record the beta 6 management update test and pending Community Applications review.
- Bundle Fluxer release `2026.1114.195738`.
- Add a guided upgrade from Fluxer `2026.1102.205049` for default deployments.
- Check local files and download images before downtime. Save a backup and check service health.

## 2026.11.03.6

Public beta package for Community Applications review. Runtime behavior remains the same as beta `2026.11.03.5`.

- Add a GitHub documentation index, installation guide, and troubleshooting guide.
- Include the user and maintainer guides with this changelog in the package.
- Use the exact version section for the Unraid plugin release notes.
- Add the required author field to the Community Applications catalog entry.
- Add package artifact tests and include them in the required GitHub checks.
- Add support and contribution instructions with a bug report form that excludes secrets.

## 2026.11.03.5

- Allow 3600 seconds for Cloudflare DNS propagation, with a check every 10 seconds.
- Keep recursive TXT checks and certificate authority validation enabled.
- Upgrade only known managed ingress files from beta 3 or beta 4. Preserve custom files, application keys, and data.

The public HTTPS setup wizard, instance discovery, API health, app readiness, and Gateway WebSocket handshake passed on Unraid 7.3.4. The operator later reported successful voice and video calls. Text chat remains unconfirmed after a possible desktop delay. Certificate renewal through the VPN alone remains untested.

## 2026.11.03.4

- Use recursive DNS checks when authoritative DNS queries are unavailable.
- Keep checks against all configured recursive resolvers and retain certificate authority validation.
- Add a safe upgrade from the known beta 3 ingress file.

## 2026.11.03.3

- Add direct voice forwarding for TCP 7881 and UDP 7882 on the NAS LAN address.
- Accept longer Cloudflare account and user tokens.

## 2026.11.03.2

- Fix an occasional failure during VAPID key creation.
- Install the native Unraid 7 management plugin for local beta tests.
- Add setup, token storage, start, stop, status, and Docker restart support.

The plugin installed on Unraid 7.3.4. Its Settings page and status checks passed.
