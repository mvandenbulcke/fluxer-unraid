# Changelog

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

Each version has an exact heading for the package builder. Release notes separate package changes from runtime test results. Changes for the next release wait under **Unreleased**. The builder never ships that section. Rename it to the release version before the release build.

## 2026.12.03.2

Fluxer now stops cleanly before Unraid stops Docker. A test build passed on Unraid 7.3.4 on December 3, 2026, with the single container: an array stop from the **Main** page, a reboot, and turning Docker off and on in **Settings > Docker**. Each time, Fluxer stopped in 2 or 3 seconds before Unraid stopped Docker, its database shut down cleanly, and automatic start brought it back. At the reboot, the stop stayed within Unraid's shutdown time-out, with no forced shutdown. The same stop for a classic install is not yet tested on Unraid. Automated tests with a simulated Docker cover it.

- Stop Fluxer cleanly when the array stops, also at a reboot or a shutdown. Unraid stops only its template containers, then kills Docker after 30 seconds, so Fluxer's database could be cut off while it closed. A new `stopping_docker` hook stops the single container, or the old containers of a classic install, just before Unraid stops Docker. It stops the tunnel first and gives it 5 seconds. At a reboot or a shutdown, the stop stays within the **Shutdown time-out** of **Settings > Disk Settings**, because Unraid forces the shutdown after that time. The stop gets what is left of the time-out less 40 seconds, between 15 and 140 seconds. With the default time-out of 90 seconds, that is about 50 seconds. A time-out of 180 seconds or more, plus the time that VMs take to stop, gives Fluxer its full 130 seconds. A new `stopping` hook notes when the array stop began, so the time that VMs take to stop counts too. Other array stops have no time limit, and Fluxer gets 130 seconds. After this stop, Docker no longer starts Fluxer again by itself, so automatic start does. When Fluxer ran without automatic start, the hook turns it on, unless Stop or another action still runs. The stop does not wait for another running action, such as an upgrade, a restore, or the move, but it keeps Fluxer stopped until that action ends. It leaves containers of other folders alone. It writes `Docker stop:` lines to the log and to the syslog. A stuck Docker command ends soon after its time-out. Turning Docker off in **Settings > Docker** runs the same stop too.

## 2026.12.02.4

New installs now run Fluxer in its official single container. Classic installs, the old set of containers in `/mnt/user/appdata/fluxer`, keep working, and **Settings > Fluxer** offers a guided move that can be undone until you finish it. A test build passed the move from Fluxer `2026.1124.80040` on Unraid 7.3.4 on December 2, 2026: **Check the move**, **Move Fluxer** in 68 seconds with about one minute offline, the Cloudflare route change, **Finish the move**, and **Back up now**. A new single container install, upgrades, restores, and **Undo the move** are not yet tested on Unraid. Automated tests with a simulated Docker cover them.

**Fluxer release**

- Bundle Fluxer `2026.1201.184727` as the single container image `ghcr.io/fluxerapp/fluxer`, pinned by digest in `unraid-plugin/container/release.json`. Pin cloudflared `2026.10.3` by digest too. The package build refuses a `release.json` without these pins.
- Classic installs keep the bundled Fluxer `2026.1124.80040`, the last release of the old layout. Upstream gives that layout no more releases or security fixes.

**New installs**

- Setup asks for the domain, the data folder, the NAS LAN address, and the Cloudflare Tunnel token. It no longer asks for a certificate email or a DNS API token.
- The plugin writes `compose.yaml`, `.env`, `fluxer.env`, and the token file in `/mnt/user/appdata/fluxer-container`, and runs the containers `fluxer` and `fluxer-cloudflared`. The tunnel route is HTTP `fluxer:8080`. The call ports bind to the NAS LAN address.
- The data folder must be on a pool or an array disk with XFS, Btrfs, ZFS, or ext4. Setup refuses `/mnt/user`, `/mnt/user0`, Unassigned Devices, remote shares, symbolic links, and a share whose mover moves the files off the device. It suggests `appdata/fluxer-data` on each mounted pool, and gives the folder to the Fluxer user with mode 700.
- Start refuses an empty data folder after Fluxer was healthy once, because a pool that is not mounted can look empty. A restore from the copy folder still works then. After a lost pool, it also creates the missing data folder for the Fluxer user.
- **Show setup token** reads the token from the running container. After the first admin account exists, as on a moved or restored instance, it says "The admin account exists, so the setup token no longer works. Sign in with that account."
- `compose.override.yaml` and `fluxer.env` are yours to change. When a plugin update changes `compose.yaml`, Start and upgrades install the new file with one log line. They keep your copy as `compose.yaml.replaced` only when you changed the file. The plugin knows its own file by the SHA256 in `.unraid/compose.yaml.sha256`.

**Upgrades and backups for the single container**

- **Upgrade Fluxer** needs 2 GiB plus about 2.2 times the size of the database free in the data folder, for the backup that Fluxer makes before a newer release starts, and names the GiB it needs. It downloads the bundled release while Fluxer runs, then starts it and waits up to 20 minutes. When the new release does not become healthy, the plugin goes back to the previous release. When Fluxer's log asks for it, it also restores the backup that Fluxer made before the upgrade.
- Automatic upgrades run at 04:00 NAS time when Fluxer runs and the bundled release is newer. They do not retry a release that failed.
- A plugin update that pins a newer cloudflared image reaches existing installs at the next Start. Start downloads the image, sets `CLOUDFLARED_IMAGE` in `.env`, logs one line, and Docker Compose creates `fluxer-cloudflared` again. When the download fails, Fluxer starts with the old image. **Upgrade Fluxer** logs the change too.
- **Backups** sets Fluxer's own schedule: daily, weekly, or off, and how many backups to keep. The default is daily at 03:00 UTC, keeping 7.
- **Back up now** saves a backup at once. The plugin keeps its own 3 newest backups.
- The plugin can copy the backups to a folder on another disk each day, two hours after the backup hour, and keeps the newest copies.
- **Restore** lists the backups in the data folder and the copy folder. When Fluxer runs, it saves a safety backup first and goes back to it when the restore fails.

**Move from the classic layout**

- **Check the move** lists what stops the move, the space it needs, and the settings it copies to `fluxer.env` or leaves out. It changes nothing.
- The move leaves out `FLUXER_LIVEKIT_TCP_PORT` and `FLUXER_LIVEKIT_UDP_PORT` when they differ from 7881 and 7882, the voice ports that the single container publishes. The check then says to forward 7881 and 7882, or how to keep the old ports.
- **Move Fluxer** downloads and checks the new release while the old containers run. It then stops them, saves a complete backup in `fluxer-upgrades`, copies the data with `fluxerd import`, restores it in the single container, and starts Fluxer. A failed step removes the new containers, puts the new data folder aside, and starts the old containers again.
- **Finish the move** first saves a backup of the moved instance, then removes the old containers and their images, and renames the old `.env` to `.env.moved`. If the backup fails, the old containers stay. The old files stay until you delete them.
- **Undo the move** starts the old containers again, before you finish or after a move that a reboot stopped. Like Start, it first refuses an old project folder that other users can change, and shows the command that fixes it. A failed move starts the old containers again only when other users cannot change that folder.
- You change the Cloudflare route from HTTPS `traefik:443` to HTTP `fluxer:8080` yourself. Search starts empty after the move, so reindex it once in the admin panel.

**Settings page**

- Show the sections of the current layout: setup, the classic containers with the move, the move while it runs, the review after it, an interrupted move, or the single container.
- Show the installed and bundled release, the data folder, the backups, the tunnel route values, and notes for an array disk, a local `compose.override.yaml`, and changed settings that need a restart.
- Write dated `Upgrade:`, `Restore:`, `Backup:`, `Backup copy:`, `Move:`, `Finish move:`, and `Undo move:` lines to `/var/log/fluxer-unraid.log`. After a failed upgrade, or a move that fails while Fluxer starts, also write the last 200 lines of the `fluxer` container log, which Docker deletes when the plugin goes back. Send an Unraid alert when an upgrade, backup, backup copy, restore, move, finish, or undo fails, also when you started it.
- Read the controller's answer from standard output only, so a long backup list or a warning no longer breaks a reply.
- When another operation runs, an upgrade, restore, backup, or move step that you start does not run. Settings shows that reason next to its button, and the log gets a `Refused.` line.

**Classic installs**

- Backup retention now removes complete backups older than 30 days by default. This also applies to installs that never saved a retention setting. It still keeps the newest backup and preserved projects. A saved 0 keeps every backup.
- The guided upgrade and **Restore backup** write dated `Upgrade:` and `Restore:` lines to the log, with the Docker Compose output and secret values hidden.
- Settings no longer shows a completed restore after a later Start, Stop, or automatic start.
- The DNS API token stays in the token form for classic installs only.

**Security**

- Hide secret values in the Docker and `fluxerd` output that reaches the log. This covers settings whose names contain words such as `TOKEN`, `PASSWORD`, `SECRET`, or `KEY`, and the content of secret files.
- Refuse Start, automatic start, upgrades, backups, and restores when other users can read the settings or change the Fluxer folder, or when it contains a symbolic link. The message shows the command that fixes the permissions.
- Keep the token file, `.env`, `fluxer.env`, and the plugin state private with mode 600 or 700. Create the copy folder with mode 700, and refuse one that other users can change.
- Refuse containers named `fluxer` or `fluxer-cloudflared` that the plugin did not make.
- The move never copies the passwords, keys, or setup token of the old containers to `fluxer.env`.

## 2026.12.02.2

A test build of this release passed on Unraid 7.3.4 on December 2, 2026. Only messages and guides changed after that build. The test covered the install over 2026.11.15.2, **Start Fluxer**, the guided upgrade from Fluxer `2026.1114.195738` to `2026.1124.80040`, a restore of that upgrade's backup, and a second upgrade. Each step passed the container health checks, and the public checks returned HTTP 200. Not yet tested on Unraid: the upgrade from `2026.1102.205049`, automatic start after Docker starts, the daily upgrade, cleanup and certificate jobs, and certificate renewal.

**Fluxer release**

- Bundle Fluxer release `2026.1124.80040`, the last release with the multi-container layout. It updates the images and adds no settings. Fluxer releases from `2026.1127` run as one container and are not supported yet.
- The guided and scheduled upgrades now upgrade `2026.1102.205049` and `2026.1114.195738` to the bundled release. Releases with a time that has fewer than six digits, such as `2026.1124.80040`, are read and ordered correctly.
- The upgrade ignores the SELinux relabel option `:z` that Fluxer now adds to its mounts, because it does not change which folders the containers use.

**Upgrade, restore, and backups**

- Check free space before the upgrade backup and the restore copy, before Fluxer stops.
- Create the recovery marker just before an upgrade or restore changes the project. If either stops earlier, **Start Fluxer** and automatic start work again.
- Remove the temporary folders that an interrupted upgrade or restore leaves behind.
- Block the guided and scheduled upgrade when the new release adds settings that the project does not have.
- Offer the guided upgrade only after **Start Fluxer** has installed the bundled ingress file and applied saved tokens, and while the project folder passes its checks.
- Record every failed upgrade as the last attempted release. The scheduled job does not retry it.
- Skip the scheduled upgrade, without using its attempt, while the project is not ready for it.
- Log scheduled upgrade and backup cleanup results to `/var/log/fluxer-unraid.log`, with the date. This includes a run skipped while another operation runs. Send an Unraid alert when a scheduled upgrade or a backup removal fails.
- Stop the containers that Docker restarts at boot while recovery is pending.
- List every project that a restore moved aside, with its origin.
- Show why a backup cannot be restored, such as another NAS address or a project folder on a separate file system.
- Report the real reason when an upgrade or restore fails.
- Stop the restored containers after a failed restore on Unraid 7.0 and 7.1.
- Keep the most recent backup when the NAS clock is wrong. Skip cleanup when a backup has a future time.
- Remove the images that only the previous release used after a successful upgrade.
- Support an appdata share that is an exclusive share.
- Flush all file systems at each upgrade, restore, and cleanup step. The `/mnt/user` share ignored the earlier flush.

**Security**

- Refuse Start, automatic start, and upgrades when other users can change the project folder, or when it contains a symbolic link. The message shows the command that fixes the permissions. The command skips symbolic links and also makes the Traefik certificate file private again.
- Start, automatic start, setup, and the upgrade use the project folder that they checked. They stop when the folder is moved or replaced while they run.
- Make an empty project folder private when you save setup.
- Traefik reads one fixed route from the Compose file and no longer mounts the Docker socket. **Start Fluxer** updates the managed ingress file and recreates Traefik and Cloudflare Tunnel. A new domain in `.env` also recreates Traefik, so it uses the new route.
- Pin the Traefik and cloudflared images by digest. Add memory limits, and use the restart and log settings of the other services.

**Start, Stop, and Settings**

- Show the last Start, Stop, or automatic start result under the buttons. Write dated results to `/var/log/fluxer-unraid.log`. When the check refuses a Start, hide the older result.
- Stop a start that does not finish within 45 minutes. Ctrl-C stops a start that runs in a terminal.
- Keep Fluxer stopped when a Stop runs while automatic start waits.
- Refresh the status every 10 seconds for up to 5 minutes after a start, while services still start.
- Give each container 60 seconds to stop. Wait up to 600 seconds for health checks after an upgrade or restore.
- Show the Docker status of each container, the data folder, array disk warnings, and the certificate end date.
- Warn in the status box when CA Docker Auto Update includes the Fluxer containers. It stops and starts them one by one in name order, so services start before the database they need.
- Check the certificate daily at 04:30 and send an Unraid alert when it expires within 20 days.
- Show backup times in the time zone of the browser.
- Show each result next to the button that started it.
- Name the field in token errors, and accept a pasted cloudflared command. **Save tokens** with both fields empty is refused.
- Change the domain to lowercase when you save setup.
- Say when Docker Compose is too old, apart from when it is missing.
- Refuse **Stop Fluxer**, **Upgrade Fluxer**, and **Restore backup** at once while another operation runs.
- Link Settings to the documentation, and the upgrade and restore cards to the manual guides.
- Read quoted values in `.env` like Docker Compose.
- Recreate Traefik and Cloudflare Tunnel on Start only when saved tokens changed and the containers exist.
- Add the system folders to `PATH`, so the daily jobs find tools such as `ip`.
- Name the bundled file in the message about local ingress changes. Report backups that exist but cannot be used.
- Give the `certs`, `ca`, `caddy.d`, and `caddy.d/sites` folders mode 755 in new projects.

**Plugin package and guides**

- Wait for a running Fluxer operation before a plugin update. Remove files and archives that the new release no longer uses. Plugin removal also deletes the package archives and the plugin folder on the boot device.
- Block Unraid 8 in the plugin manifest.
- Check the release version order, run the checks on two Ubuntu versions, and publish from a separate job. Release notes include every unpublished version after the latest release. The last part of the version runs from 1 to 9.
- Explain how an exclusive `appdata` share keeps the database off the `/mnt/user` share file system, which slows chat.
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
