# Troubleshoot Fluxer on Unraid

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[Documentation](README.md) · [Installation](installation.md) · [Move to the single container](moving.md) · [Manual deployment](manual-deployment.md)

New installs run Fluxer in a single container. Classic installs run the old set of containers in `/mnt/user/appdata/fluxer`. Sections and messages that apply to one layout only say so.

## Find the affected layer

| Symptom | First check |
| --- | --- |
| An action shows an error message | [Messages and fixes](#messages-and-fixes) |
| Save or Start is unavailable | Array, Docker, Compose Manager Plus, and the saved NAS LAN address |
| Setup or the move refuses the data folder | [The data folder is refused](#the-data-folder-is-refused) |
| Start refuses the Fluxer folder or the project folder | [Folder permissions](#folder-permissions) |
| The move check shows problems | [Move problems](#move-problems) |
| The move failed or stopped | [Move failures](#move-failures) and [When the move was interrupted](moving.md#when-the-move-was-interrupted) |
| Settings asks for recovery | Classic installs: the upgrade or restore status and the [recovery guide](manual-deployment.md#recover-from-an-upgrade) |
| An upgrade, restore, or backup fails | [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems) |
| Unraid shows a Fluxer alert | [Logs and alerts](installation.md#logs-and-alerts) |
| You expect more or fewer containers | [Expected containers](#expected-containers) |
| Cloudflare reports an unavailable tunnel | Tunnel connector state and outbound port 7844 |
| The hostname returns 502 | The tunnel route, and for classic installs the Traefik certificate |
| The web app works but the desktop app does not | Desktop version and instance address |
| Chat pauses or reconnects | Gateway WebSockets, client version, and a second-client test |
| Calls connect without media | Router forwards, announced voice address, and VPN return routing |

## Read the status and logs

Open **Settings > Fluxer** and select **Refresh status**. The status box shows the Docker status of each container or service, such as `fluxer: Up 3 minutes (healthy)` or `cloudflared: Up 3 minutes`. A stopped container shows its exit code. [Status notes](#status-notes) explains the notes below it.

- For the single container, the box also shows the installed release, the data folder, storage and Docker Auto Update notes, and the newest backup.
- For a classic install, it shows the data folder, storage and Docker Auto Update notes, and the certificate end date.

For one container, open **Docker**, select its icon, then select **Logs**.

Settings shows the last Start, Stop, or automatic start result under the buttons. Below it, Settings shows the last upgrade, restore, backup, or move step of the single container. Each other action reports next to its own button. The classic upgrade and restore cards show their last status.

For local command checks, open the Unraid web interface at your NAS LAN address, such as `http://192.168.1.10`. Select **Terminal** in the toolbar.

These commands read the controller status and recent log entries for the single container:

```bash
/usr/local/emhttp/plugins/fluxer/scripts/fluxerctl status
tail -n 80 /var/log/fluxer-unraid.log
docker logs --tail 80 fluxer
docker logs --tail 80 fluxer-cloudflared
```

For a classic install, read `fluxer-traefik-1` and `fluxer-cloudflared-1` instead, or run these commands in the project folder:

```bash
cd /mnt/user/appdata/fluxer
docker compose ps -a
docker compose logs --tail 80 api
```

Replace `api` with the affected service.

`/var/log/fluxer-unraid.log` holds the dated results of each Start that runs, Stop, automatic start, stop before Unraid stops Docker, upgrade, restore, backup, backup copy, move step, scheduled upgrade, backup cleanup, and certificate check. It also holds the Docker Compose and `fluxerd` output of these operations. The plugin replaces secret values in that output with `[hidden]`. A Start that the check refuses does not run, so the log has no entry for it. The reason appears only next to the buttons.

Before posting logs, remove tokens, setup keys, passwords, email addresses, personal hostnames, and IP addresses that remain. Include only the relevant excerpt. Do not post `.env`, `fluxer.env`, `secrets.env`, token files, full Compose output, or Docker inspect output.

## Prerequisites or saved address fail

The array and Docker service must run before setup. While the array is stopped, the status says "Start the Unraid array to manage Fluxer. Its settings and data stay on the array." Install Compose Manager Plus from Apps. Use Docker Engine 25 or newer and Compose 2.24.4 or newer. For an older Compose, update **Compose Manager Plus** in **Plugins**.

The saved NAS LAN address must belong to this NAS. A stale address can prevent startup after a network change. See [Change settings after setup](installation.md#change-settings-after-setup) for the single container and [Change classic settings after setup](installation.md#change-classic-settings-after-setup) for a classic install.

If the controller reports a foreign Fluxer project or a container that the plugin did not make, use that project's original folder, or rename or remove the container in the **Docker** tab. The plugin refuses to manage another project with the same name.

## The data folder is refused

Setup, Start, and the move check the data folder. The message names the rule:

| Message | What to do |
| --- | --- |
| Fluxer cannot keep its data in /mnt/user, because its database can lose data there. Choose the same folder on its pool, such as /mnt/cache/*folder*. Also: Fluxer cannot keep its data in /mnt/user0 ... | Use the pool path, such as `/mnt/cache/appdata/fluxer-data`. Find the pool of a share in **Shares**. |
| Fluxer cannot keep its data in /mnt/*name*. Choose a folder on a pool or an array disk. Also: Fluxer cannot keep its data in /mnt/*name*. Use a pool, such as /mnt/cache, or an array disk. | `/mnt/disks`, `/mnt/remotes`, `/mnt/addons`, and `/mnt/rootshare` are not supported. Use a pool or an array disk. |
| /mnt/*name* is not a pool or an array disk. Choose a folder on a pool or an array disk. | Check the pool name in **Main**. Pool names are case sensitive. |
| /mnt/*name* is not mounted. Start the array, then retry. | Start the array in **Main**. |
| Choose a folder inside a pool or an array disk, such as /mnt/cache/appdata/fluxer-data. Also: Use a folder inside a pool or array disk, such as /mnt/cache/appdata/fluxer-data. | Enter a folder at least two levels below the pool, such as `/mnt/cache/fluxer`. |
| Enter the data folder as a full path, such as /mnt/cache/appdata/fluxer-data, with letters, digits, dots, dashes and underscores only. Also: Enter the data folder., The data folder path is too long. Use at most 255 characters., Enter the data folder as a path that starts with /mnt/ ..., Enter the data folder path without //, /./, /../, or a slash at the end. | Enter a plain full path without spaces or other special characters. |
| The path *path* is a symbolic link. Choose a path without links. Also: The path *path* leads to another folder. Choose a path without links., *path* is a file, not a folder. | Choose a path whose folders are real folders on the pool. |
| The folder *path* uses the file system *type*. Choose a pool or an array disk with XFS, Btrfs, ZFS or ext4. | Use a pool or disk formatted with one of these file systems. |
| The mover moves the files of the share *share* off *pool*. Choose a share that stays on that device, such as appdata. | The mover would move the database while Fluxer runs. Use a share that stays on the pool, or change the mover setting of that share in **Shares**. |
| The folder *path* already has files. Choose a new or empty folder. | Setup and the move need a new or empty folder. Choose another folder, or empty this one. |
| The data folder cannot be inside the Fluxer folders *folder* or *folder*. Choose another folder. Also: The data folder cannot be inside the data folder of the old containers, *folder*. Choose another folder. | Choose a folder outside `/mnt/user/appdata/fluxer-container`, `/mnt/user/appdata/fluxer`, and the classic `data` folder. |
| The data folder *path* is missing. Check that its pool or disk is mounted. Also: The data folder is missing. Check that its pool or disk is mounted. | Start the array and check the pool in **Main**. If the pool was lost, see below. |
| The data folder *path* is empty. Check that its pool or disk is mounted, or restore a backup. | See below. |

Start refuses an empty data folder after Fluxer was healthy once, because a pool that is not mounted can look empty. First check in **Main** that the pool is mounted, and that `FLUXER_DATA_FOLDER` in `/mnt/user/appdata/fluxer-container/.env` names the right folder. If the pool was lost, restore a copy of a backup:

1. Create the pool again in **Main** with the same name, and start the array.
2. If `/mnt/user/appdata/fluxer-container` was on that pool too, it is gone as well. Set up Fluxer again in **Settings > Fluxer** with the same domain and data folder, and save the Cloudflare Tunnel token. Enter the copy folder under **Backups** and select **Save backup settings**. The backups do not hold `fluxer.env`, so add the settings that you had changed there again, such as the email settings.
3. Under **Backups**, select **Restore** next to the newest backup in the copy folder, and confirm.

A restore from the copy folder creates a missing data folder, gives it to the Fluxer user with mode 700, and fills it from the backup, with the passwords and keys. Fluxer then starts. The data folder must still follow the rules in [Choose the data folder](installation.md#choose-the-data-folder), so the pool must be mounted. The backups in the data folder were lost with the pool. If your only backup is elsewhere, put it in the copy folder first and keep its file name.

## Folder permissions

### Fluxer folder permissions

The plugin refuses a Fluxer folder that other users can change. These messages stop **Start Fluxer**, automatic start, upgrades, backups, and restores of the single container:

- "Other users can read or change files in the Fluxer folder. Fix the permissions in the Unraid terminal with this command, then retry: ..." Run the command from the message, then retry. With the default folder, it is the command in [Keep the Fluxer folder private](installation.md#keep-the-fluxer-folder-private).
- "The Fluxer folder contains a symbolic link: *path*. Replace the link with the file or folder it points to, then retry."
- "The Fluxer folder *path* must be a folder, not a symbolic link." Also: "The Fluxer folder *path* is missing or is a symbolic link. Set up Fluxer in Settings > Fluxer." Move the real folder to `/mnt/user/appdata/fluxer-container`.
- "The Fluxer folder was moved or replaced during this operation. Check which users and containers can change the appdata share, then retry." Find the user or container that changes folders in `/mnt/user/appdata`, and remove its write access.

### Project folder permissions

Classic installs only. The plugin refuses a project folder that other users can change. These messages stop **Start Fluxer**, automatic start, the guided upgrade, and the move. Settings does not offer **Upgrade Fluxer** while one applies. The scheduled upgrade skips the project and writes the same message to the log:

- "Other users can read or change files in the Fluxer project folder. Fix the permissions in the Unraid terminal with this command, then retry: ..." Run the command from the message, then select **Start Fluxer** again. With the default data folder, the message contains this command:

  ```bash
  cd /mnt/user/appdata/fluxer && find . -path './data/*' -prune -o ! -type l -exec chown root:root {} \; -exec chmod go-w {} \; && find .env secrets ! -type l -exec chmod go-rwx {} \; && find data/traefik-acme -maxdepth 1 ! -type l -exec chown root:root {} \; -exec chmod u=rwX,go= {} \;
  ```

  The command skips symbolic links, so it changes nothing outside the project. The last part makes the Traefik certificate file private again.
- "The Fluxer project folder contains a symbolic link: *path*. Replace the link with the file or folder it points to, then retry." Copy the target into the project in place of the link.
- "The Fluxer project folder *path* must be a folder, not a symbolic link." Move the real folder to `/mnt/user/appdata/fluxer`.
- "The Fluxer project folder was moved or replaced during this operation. Check which users and containers can change the appdata share, then retry." Something renamed or replaced the project folder while Start or the upgrade ran. Fluxer did not use the other folder. Find the user or container that changes folders in `/mnt/user/appdata`, and remove its write access. Then check that `/mnt/user/appdata/fluxer` is your project and retry.

**Tools > New Permissions** on the `appdata` share causes the first message of either list. Run the command after it. New Permissions also changes the container folders in `data/` and the files in `fluxer-upgrades`, and the owner of a single container data folder inside `appdata`. After **Start Fluxer**, read the log of each container that does not become healthy. For the backup folder, see [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). The rules are in [Keep the Fluxer folder private](installation.md#keep-the-fluxer-folder-private) and [Keep the project folder private](installation.md#keep-the-project-folder-private).

## Expected containers

The single container layout has two containers: `fluxer` and `fluxer-cloudflared`. Fluxer reports healthy after its parts are ready, which can take up to 5 minutes. `fluxer-cloudflared` has no Docker health check, so also check its connection state in Cloudflare.

A classic install has 23 services. `seaweedfs-init` initializes storage and exits with code 0 after success. The other 22 containers remain running. Of those, 21 have health checks.

A running container alone does not prove that the application works. Check the public page and the affected API or client path.

## Cloudflare tunnel cannot connect

Cloudflare Tunnel needs outbound TCP or UDP port 7844 to its published tunnel addresses. A VPN or firewall can block this path. Check for connection timeouts in the `fluxer-cloudflared` container, or `fluxer-cloudflared-1` for a classic install, and compare the tunnel status in Cloudflare.

If an outbound VPN blocks the tunnel, use an exception limited to the NAS, Cloudflare's tunnel addresses, and port 7844. Keep other NAS traffic on its existing route. See [Cloudflare's firewall requirements](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/) and the [VPN guide](manual-deployment.md#vpn-routing-and-certificates).

## The hostname returns 502

For the single container, check the route of the public hostname:

| Setting | Required value |
| --- | --- |
| Service type | `HTTP` |
| URL | `fluxer:8080` |

A route that still points at `https://traefik:443` returns 502 after the move. Change it as in [Change the Cloudflare route](moving.md#change-the-cloudflare-route). While Fluxer starts, the hostname can also return 502 for a few minutes. Wait until the status shows `fluxer: Up ... (healthy)`.

For a classic install, check these values against the instance domain:

| Setting | Required value |
| --- | --- |
| Service URL | `https://traefik:443` |
| Origin Server Name | The Fluxer instance hostname |
| HTTP Host Header | Empty or the same hostname |
| No TLS Verify / Disable TLS certificate verification | Off |

Then read the certificate line in the status box and the Traefik log. A healthy Traefik container can appear before its certificate exists. The status says "No certificate for *domain* yet." until Traefik gets one. A failed certificate challenge can leave Cloudflare unable to validate the origin certificate. After an undo of the move, change the route back to these values.

A DNS `REFUSED` response or propagation timeout needs a DNS-path check. The classic bundle uses recursive TXT checks when authoritative queries are unavailable. It allows up to 3600 seconds for propagation and checks every 10 seconds. Certificate authority validation remains enabled. See the [certificate configuration](manual-deployment.md#vpn-routing-and-certificates).

Certificate renewal through the VPN alone remains untested. Check the renewal result in the Traefik log when renewal occurs.

## Start reports local ingress changes

Classic installs only. **Start Fluxer** accepts only the bundled `compose.ingress.yml` or a file from an earlier plugin version, which it replaces. Any other change stops **Start Fluxer** and automatic start with "The ingress file has local changes. Back up compose.ingress.yml, replace it with the bundled copy at /usr/local/emhttp/plugins/fluxer/bundle/compose.ingress.yml, then start Fluxer." A merged file still counts as a change. The plugin does not support custom ingress changes.

Run these commands in the Unraid terminal, then select **Start Fluxer**:

```bash
cd /mnt/user/appdata/fluxer
cp -p compose.ingress.yml compose.ingress.yml.local
cp /usr/local/emhttp/plugins/fluxer/bundle/compose.ingress.yml compose.ingress.yml
```

`compose.ingress.yml.local` keeps your changes for reference. Application keys and data stay unchanged. Use the [guided upgrade](installation.md#upgrade-a-classic-install) for the supported Fluxer releases. Use the [manual update procedure](manual-deployment.md#storage-and-updates) for a custom deployment.

## Upgrade, restore, or backup problems

Read the result line under the buttons, or the status on the classic upgrade or restore card, first. It gives the reason for the failure. The [messages tables](#messages-and-fixes) list each reason and its fix.

For the single container:

- **Image downloads fail.** Check the internet connection and free space in the Docker storage location. Retry later. Fluxer keeps running while the upgrade downloads images.
- **Fluxer does not become healthy after an upgrade.** The plugin goes back to the previous release by itself. Read the `Upgrade:` lines in `/var/log/fluxer-unraid.log`. After "The last lines of the log of Fluxer *release* follow.", they hold the end of the log of the new release, which Docker deleted when the plugin went back. Then retry with **Upgrade Fluxer**.
- **A backup fails for lack of space.** Free space in the data folder, or keep fewer scheduled backups. Each backup holds the uploads.
- **The backup copy fails.** Check that the copy folder is on a mounted disk with free space, and that only root can write to it.
- **A restore fails.** The plugin restores its safety backup and starts Fluxer again. A backup from a newer release cannot be restored. Upgrade first.

For a classic install:

- **Image downloads fail.** Check the internet connection and free space in the Docker storage location. Docker Hub can limit downloads. Retry later.
- **A service fails its health check.** Run `cd /mnt/user/appdata/fluxer && docker compose ps -a` to find it. Then read its log with `docker compose logs --tail 80` and the service name. The log also holds the Docker Compose output of the upgrade or restore. Remove secrets before you share the log.
- **Space is low.** The status names the space that the copy needs. Free space on the `appdata` pool. See [Free backup space](installation.md#free-backup-space).
- **The backup list is empty or shows a permission message.** The backup folder and each `backup-XXXXXX` folder must belong to root and use mode 700. Other users must not be able to change the `project` folder inside. The settings files in the backup folder must belong to root and use mode 600. Otherwise Settings shows a retention period of 0 days and automatic upgrades off. Run this command in the Unraid terminal:

  ```bash
  cd /mnt/user/appdata/fluxer-upgrades &&
    find . -maxdepth 1 ! -type l -exec chown root:root {} \; -exec chmod go-rwx {} \; &&
    find . -mindepth 2 -maxdepth 2 -name '.fluxer-*.json' ! -type l -exec chown root:root {} \; -exec chmod go-rwx {} \; &&
    find . -mindepth 2 -maxdepth 2 -path './backup-*/project' ! -type l -exec chown root:root {} \; -exec chmod go-w {} \;
  ```

  The command skips symbolic links. Then check **Backup retention** and **Automatic upgrades** in **Settings > Fluxer**, and save them again if needed. Do not run **Tools > New Permissions** on the `appdata` share. It changes these permissions too.
- **Settings asks for recovery.** Use **Restore backup**, or follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade).

The classic upgrade and restore save their status in `/mnt/user/appdata/fluxer-upgrades/status.json` and `restore-status.json`. The recovery marker is `/mnt/user/appdata/fluxer-upgrades/pending`. Remove it only as the recovery guide describes. The single container keeps the last operation in `/mnt/user/appdata/fluxer-container/.unraid/operation.json`.

## Move problems

**Check the move** lists each problem that stops the move. Fix them all, then select **Check the move** again.

| Problem | What to do |
| --- | --- |
| Upgrade to 2026.1124.80040 first. | Select **Upgrade Fluxer** under **Application upgrade**. See [Upgrade a classic install](installation.md#upgrade-a-classic-install). |
| An upgrade or restore needs recovery. Recover Fluxer before you move it. | Finish the recovery with **Restore backup** or the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| The old containers use a custom Compose file list in .env. Move Fluxer by hand with the upstream guide. Also: The old containers must keep their data in /mnt/user/appdata/fluxer/data. Move Fluxer by hand with the upstream guide. | The guided move supports only the default classic layout. See [Move by hand](moving.md#move-by-hand). |
| The old containers have no settings file *path*. Restore it, then retry. Also: Fluxer has no old containers to move. | The move needs a working classic install with its `.env`. |
| The old settings have no valid domain. *reason* | Correct `FLUXER_DOMAIN` in `/mnt/user/appdata/fluxer/.env`. |
| Save the Cloudflare Tunnel token in Settings > Fluxer before you move Fluxer. | Enter the tunnel token under **Cloudflare tokens** and select **Save tokens**. |
| The move needs about *N* GiB of free space for the data folder. Only *M* GiB is free. Free up space or choose another pool. | Free space on that pool, or choose a data folder on another pool. |
| The backup of the old containers needs about *N* GiB of free space in /mnt/user/appdata/fluxer-upgrades. Only *M* GiB is free. Free up space before you retry. | Free space on the `appdata` pool. See [Free backup space](installation.md#free-backup-space). |
| Cannot measure the size of the old data. Check the old data folder, then retry. Also: Cannot measure the size of the old project folder. Check it, then retry., Cannot check the free space for the data folder., Cannot check the free space for the backup of the old containers. | Check that the pools are mounted and that root can read the folders. |
| A container named *name* exists that the Fluxer plugin did not make. Rename or remove it in the Docker tab, then retry. | The names `fluxer` and `fluxer-cloudflared` must be free. |
| Any message from [The data folder is refused](#the-data-folder-is-refused) | Choose another folder as the message says. |
| Any message from [Project folder permissions](#project-folder-permissions) or [Fluxer folder permissions](#fluxer-folder-permissions) | Fix the permissions as the message says. |
| Update Docker Compose to version 2.24.4 or newer. Also: other Docker or NAS address messages from [Start, Stop, and automatic start](#start-stop-and-automatic-start) | Fix as for Start. |
| The bundled release file is missing or invalid. Reinstall the Fluxer plugin. Also: The bundled compose.yaml is missing. Reinstall the Fluxer plugin., The bundled compose.move.yaml is missing. Reinstall the Fluxer plugin., The bundled .env.example is missing. Reinstall the Fluxer plugin. | Reinstall the plugin from the plugin URL in **Plugins > Install Plugin**. |
| Another Fluxer operation is in progress. Wait for it to finish. | Wait until the running action finishes. |
| The move check did not return a result. Check /var/log/fluxer-unraid.log, then try again. Also: The move check did not finish. Check /var/log/fluxer-unraid.log, then try again. | The check stopped after 3 minutes or failed. Read the log and retry. Many uploads make the size check slow. |

The notes under the result do not stop the move. They remind you of the route change, the search reindex, the time Fluxer is offline, and an array disk.

## Move failures

A failed move removes the new containers, puts the new data folder aside, and starts the old containers again. See [When the move fails](moving.md#when-the-move-fails). The message has three parts: the step, the reason, and what runs now. It starts with "The move failed while *step*." The step is one of: preparing the single container, downloading Fluxer *release*, stopping the old containers, backing up the old containers, copying the data from the old containers, restoring the data in the single container, or starting Fluxer in the single container.

| Reason | What to do |
| --- | --- |
| The move did not start. *problems* | The check found problems when the move began. Select **Check the move**. |
| Cannot download Fluxer *release*. Check the network connection, then retry. Also: Cannot download the cloudflared image. Check the network connection, then retry. | Check the internet connection and the Docker storage space. Fluxer kept running. |
| Fluxer *release* does not accept the settings. See /var/log/fluxer-unraid.log. Also: Fluxer *release* could not list its settings. See /var/log/fluxer-unraid.log., Fluxer *release* did not list its settings. | Read the `check-config` output in the log. Correct the named setting in the old `.env`, then move again. |
| Docker Compose must mount the data folder *path* at /var/lib/fluxer ... | Remove `compose.override.yaml` from `/mnt/user/appdata/fluxer-container`. |
| Docker Compose could not stop the old containers. Also: Some old containers still run. Check them in the Docker tab, then retry., Cannot check whether the old containers stopped. | Stop the remaining `fluxer-` containers in the **Docker** tab, then move again. |
| Cannot copy the old containers and their data. Check the free space, then retry. Also: The backup of the old containers needs about *N* GiB of free space ..., Cannot save the backup of the old containers., Cannot create the backup folder. | Free space on the `appdata` pool. Check the `fluxer-upgrades` permissions. |
| The database, cache, queue and object store of the old containers did not start. | Read the logs of the classic `postgres`, `valkey`, `nats`, and `seaweedfs` services. |
| fluxerd import could not copy the data from the old containers. See /var/log/fluxer-unraid.log. Also: fluxerd import did not report where it saved the archive., The import archive *name* is missing in the data folder., Cannot find the old api and unfurl containers. | Read the import output in the log. Check the free space in the new data folder. |
| fluxerd restore could not restore the import archive *name*. See /var/log/fluxer-unraid.log. | Read the restore output in the log. Check the free space in the new data folder. |
| Cannot copy the certificates of the old containers. Also: Cannot give the copied certificates to the Fluxer user., The path *path* in the data folder must be a folder. | Check the free space and the file system of the data folder. |
| Docker Compose could not start Fluxer in the single container. Also: Fluxer did not become healthy in the single container., fluxerd health reports that Fluxer is not ready. | Read `Move:` lines and the Fluxer output in the log. Then move again. |
| Cannot read the NAS LAN address of the old containers. Also: Cannot copy the Cloudflare Tunnel token., Cannot save the move record., Cannot reset the backup settings., Cannot save the automatic upgrade setting., Cannot save the copied settings in fluxer.env. | Check that the array runs and that `/mnt/user/appdata` has free space. |

The message ends with what runs now and what was left behind:

| Text | What to do |
| --- | --- |
| Fluxer runs in the old containers again. Also: Fluxer still runs in the old containers., The old containers stay stopped, as before the move. | Nothing. Keep the Cloudflare route on HTTPS `traefik:443`. |
| The old containers did not start again. Check them in the Docker tab, then select Start Fluxer. | Select **Start Fluxer**. Read the logs of the services that do not start. If the `Move:` lines say that other users can change the project folder, run the command in that line first. |
| The new data is now in *folder*. Delete that folder when you no longer need it. | Delete the folder after you checked the cause in the log. |
| The data folder *folder* could not be renamed. Empty it before you retry the move. | Move its contents away, then check the move again. |
| The new containers could not be removed. Remove fluxer and fluxer-cloudflared in the Docker tab. | Remove both containers in the **Docker** tab before you retry. |
| Cannot put back the automatic start setting of the old containers. Select Start Fluxer to save it. | Select **Start Fluxer**. |

**Finish the move** and **Undo the move** can fail with these messages:

| Message | What to do |
| --- | --- |
| Start Fluxer in the single container and wait until it is healthy, then finish the move. | Select **Start Fluxer**, wait for `fluxer: Up ... (healthy)`, then finish. |
| The backup failed, so the old containers stay and you can still undo the move. Also: The data folder is missing. Check that its pool or disk is mounted. | Finish saves a backup before it removes anything. Read the `Finish move:` lines in the log. For a space problem, free up space on the pool or disk of the data folder, then select **Finish the move** again. |
| Cannot list the Docker volumes of the old containers. Also: Docker Compose could not remove the old containers., Cannot rename /mnt/user/appdata/fluxer/.env to .env.moved. | Check that Docker runs. Read the `Finish move:` lines in the log, then retry. |
| The old settings file /mnt/user/appdata/fluxer/.env is missing, so the old containers cannot start. | Undo needs the classic `.env`. Restore it from the backup that the move made in `fluxer-upgrades`. |
| Other users can read or change files in the Fluxer project folder. Fix the permissions in the Unraid terminal with this command, then retry: *command* Also: The Fluxer project folder contains a symbolic link: *path*. Replace the link with the file or folder it points to, then retry., The Fluxer project folder /mnt/user/appdata/fluxer must be a folder, not a symbolic link. | Undo checks the old project folder as **Start Fluxer** does, and stops before it changes anything. Run the command, then select **Undo the move** again. See [Project folder permissions](#project-folder-permissions). |
| Docker Compose could not stop Fluxer in the single container. Also: Docker Compose could not stop the old containers. | Stop the containers in the **Docker** tab, then retry. |
| The old containers did not start within 10 minutes. Check them in the Docker tab, then select Start Fluxer. | The undo is recorded, and the old containers are the active layout. Select **Start Fluxer**. |
| The data folder *folder* still holds the data of the single container. Empty it before you move Fluxer again. | Move its contents away before a new move. |
| The move is already finished. Also: The move is finished, so it cannot be undone., There is no move to finish., There is no move to undo., Fluxer runs in the old containers. There is no move to finish., Fluxer runs in the old containers. There is no move to undo. | Select **Refresh status**. The page shows the current layout. |
| The move stopped before it finished. Select Undo the move in Settings > Fluxer. | See [When the move was interrupted](moving.md#when-the-move-was-interrupted). |

## Desktop client is outdated or slow

First open the instance in a current browser. If the browser works, check the desktop app's version and selected instance address. Get current desktop builds from [Fluxer's official download page](https://fluxer.com/download).

An outdated-client message needs a compatible client update. For a delay without a version error, compare message delivery between the browser and a second account. This helps separate a client delay from a shared Gateway problem.

## Messages pause or reconnect

If every message takes a moment to appear, read the status box first. On a classic install, a note about the `/mnt/user` share file system means that each database write passes through that layer. See [Use the pool directly](installation.md#use-the-pool-directly). A single container data folder on an array disk is slower too. The move or a new data folder on a pool fixes both.

Keep WebSockets enabled for the hostname. Exclude `/.well-known/fluxer`, `/api/`, `/gateway`, and `/livekit/` from browser challenges and external login screens. Keep Rocket Loader and HTML caching off for this hostname. See [Fluxer's Cloudflare guidance](https://docs.fluxer.com/operator/reverse-proxy/#cloudflare).

The public checks include instance discovery, API health, app readiness, and a Gateway WebSocket handshake. A handshake checks transport connectivity. Authenticated message delivery needs a separate test with two accounts.

## Fluxer restarts every night

When Fluxer goes offline at the same time each night, check CA **Docker Auto Update**. The status box warns while it includes Fluxer. It restarts the single container on its schedule. On a classic install, it stops and starts the containers one by one in name order and ignores the order that Compose uses. Services start before the database and message queue they need, and their logs show connection errors. See [Updates and removal](installation.md#updates-and-removal) for the setting.

## Calls have no audio or video

Check TCP 7881 and UDP 7882 forwarding to the saved NAS LAN address. Keep each external and internal port the same. Test from a separate internet connection. After a move from old containers with other voice ports, the single container still uses 7881 and 7882. Change the router forwards, or see [Settings that the move copies](moving.md#settings-that-the-move-copies).

LiveKit finds the public address through STUN only when it starts. After the WAN address changes, or after a start without internet access, calls connect but carry no media. The containers still report healthy. Restart Fluxer: select **Stop Fluxer**, then **Start Fluxer**. For a classic install, you can restart LiveKit alone in the Unraid terminal:

```bash
cd /mnt/user/appdata/fluxer && docker compose restart livekit
```

An outbound VPN can make LiveKit announce the VPN exit address. Set `FLUXER_LIVEKIT_NODE_IP` to the WAN address and `FLUXER_LIVEKIT_USE_EXTERNAL_IP=false` in `fluxer.env`, or in `.env` for a classic install. See the [manual voice settings](manual-deployment.md#vpn-routing-and-certificates). Also test the return route for media. A destination-port exception for 7882 does not match replies to random client ports.

If external calls work but LAN calls fail, check the gateway's NAT loopback behavior. See [UniFi hairpin NAT](https://help.ui.com/hc/en-us/articles/30202160464023-Hairpin-NAT-in-UniFi).

## Messages and fixes

These tables list the messages that the plugin shows in Settings or writes to `/var/log/fluxer-unraid.log`. *Italic* words stand for values, such as a path or an exit code. Search the page for a few words of your message. The data folder messages are in [The data folder is refused](#the-data-folder-is-refused), and the move messages in [Move problems](#move-problems) and [Move failures](#move-failures).

### Setup and tokens

| Message | What to do |
| --- | --- |
| Install Compose Manager Plus from Apps before you continue. Also: Install Compose Manager Plus from Apps before you start Fluxer., Install Compose Manager Plus from Apps to manage the Fluxer containers., Install Compose Manager Plus to manage this stack., Install Compose Manager Plus to manage Fluxer. | Install **Compose Manager Plus** from **Apps**, then select **Refresh status**. |
| Update Docker Compose to version 2.24.4 or newer. Also: Cannot read the Docker Compose version. | Update **Compose Manager Plus** in **Plugins**. |
| Start the Unraid array before you continue. Also: Start the Unraid array before you save retention settings., Start the Unraid array before you save automatic upgrades., Start the Unraid array before you save automatic upgrade settings., Start the Unraid array before you save backup settings., Start the array and user shares before you set up Fluxer. | Start the array in **Main**, then refresh the page. |
| Start the Unraid array to manage Fluxer. Its settings and data stay on the array. | Start the array. The settings and data return with it. |
| Enter a domain without a scheme, port, or path. Also: Enter a lowercase domain without a scheme, port, or path., The domain contains an invalid label., The domain contains an empty label. | Enter only the hostname, such as `chat.example.com`. |
| Enter the private IPv4 address of the NAS on your local network. Also: Enter the private LAN IPv4 address of the NAS., Use the private LAN address of the NAS., The NAS address contains an invalid IPv4 octet., Enter the NAS address without leading zeros., The LAN address *address* does not belong to this NAS. | Enter the NAS LAN address, such as `192.168.1.10`. Find it on the Unraid **Dashboard**. |
| Enter a new token in at least one field. Also: Enter a new Cloudflare Tunnel token. | Paste the token. **Save tokens** keeps a field that you leave empty. |
| Fluxer no longer uses the Cloudflare DNS token. Leave that field empty. | The single container needs only the tunnel token. |
| The Cloudflare *DNS or Tunnel* token contains spaces. Paste only the token value. Also: The Cloudflare *DNS or Tunnel* token is too short. Paste the whole token value., ... is too long. Paste only the token value., ... contains characters that Cloudflare tokens do not use. Paste only the token value. | Paste only the token value. For the tunnel token, the whole cloudflared command also works. |
| Fluxer already has settings. Also: Fluxer already has settings. Use the token form to change the Cloudflare Tunnel token. | Setup runs once. See [Change settings after setup](installation.md#change-settings-after-setup). |
| The folder /mnt/user/appdata/fluxer-container already has files. Move them away, then retry. Also: Cannot make the empty Fluxer folder private., Cannot create the Fluxer folder *path*. | Move the files away from `/mnt/user/appdata/fluxer-container`, then save setup again. |
| A container named *name* exists that the Fluxer plugin did not make. Rename or remove it in the Docker tab, then retry. Also: Cannot list the Docker containers. Start Docker from Unraid Settings, then retry. | The names `fluxer` and `fluxer-cloudflared` must be free. Rename or remove the other container. |
| Cannot create the data folder *path*. Also: The data folder *path* must be a folder., Cannot give the data folder *path* to the Fluxer user. | Check that the pool is mounted, writable, and has free space. |
| Cannot save the Fluxer settings file fluxer.env. Also: Cannot save the Compose settings file .env., Cannot create the Cloudflare Tunnel token file., Cannot make the Cloudflare Tunnel token file private., Cannot create the folder *name*., Cannot make the folder *name* private., The path *name* in the Fluxer folder must be a folder., Install Docker before you set up Fluxer. | Check that the array runs and that `/mnt/user/appdata` has free space. Enable Docker in **Settings > Docker**. |
| The setup command failed. | Read the next line of the message. It is one of the messages on this page. |
| The bundled release file is missing or invalid. Reinstall the Fluxer plugin. Also: The bundled compose.yaml is missing. Reinstall the Fluxer plugin., The ingress bundle is missing or uses a symbolic link., The bundled file *name* does not match the upgrade manifest., The plugin does not have a valid upgrade manifest. | Reinstall the plugin from the plugin URL in **Plugins > Install Plugin**. Your settings and data stay in place. |
| Save setup before you start Fluxer. Also: Save setup before you continue., Set up Fluxer in Settings > Fluxer first., The Fluxer settings are incomplete. Set up Fluxer in Settings > Fluxer., The data folder is not set. Set up Fluxer in Settings > Fluxer., Configure Fluxer before you start it., Configure Fluxer before you upgrade it., Fluxer has no saved settings., Fluxer needs its first setup. | Fill the setup form and select **Save setup**. |
| Save the Cloudflare Tunnel token before you start Fluxer. | Enter the token under **Cloudflare Tunnel token** and select **Save tokens**. |
| Save both Cloudflare tokens before you start Fluxer. Also: Save both Cloudflare tokens before you upgrade Fluxer. | Classic installs: save both tokens with **Save tokens**. |
| The token cannot be empty. Also: Run bash set-tokens.sh before you start Fluxer., Run setup.sh first., Enter an email address for the certificate account., The .env file exists. Keep it. Setup does not replace existing keys., The data folder contains files. Restore the original .env file before you start Fluxer., Use a dedicated absolute data path without apostrophes or line breaks., Install OpenSSL before setup. | Messages of the classic `setup.sh`, `set-tokens.sh`, and `start.sh`. See [Manual deployment](manual-deployment.md). |
| The token folder is not available. Also: The token file could not be saved., The token change could not be saved. | Check that the array runs and that the `secrets` folder in `/mnt/user/appdata/fluxer-container`, or `/mnt/user/appdata/fluxer` for a classic install, is a folder on a pool with free space. |
| Operation in progress. Refresh the status before you save tokens. Also: Another Fluxer operation is in progress. Wait for it to finish. | Wait until the running action finishes, then try again. |
| Follow the recovery steps before you save tokens. Also: Follow the recovery steps before you save setup. | Classic installs: finish the recovery first. See the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Start Fluxer before you show the setup token. Also: Fluxer did not return a setup token. Check that Fluxer is healthy, then retry., Cannot read the setup token. | Select **Start Fluxer** and wait for `fluxer: Up ... (healthy)`. The single container prints the token with `docker exec fluxer fluxerd setup-token`. |
| The admin account exists, so the setup token no longer works. Sign in with that account. | Fluxer gives a setup token only until the first admin account exists. A moved instance and a restored backup already have one. Sign in with that account. If nobody can sign in as an admin, follow [Fluxer's admin account steps](https://docs.fluxer.com/operator/docker/#admin-accounts). |
| The setup token is not available. Also: The Fluxer settings have no setup token., Configure Fluxer before you show the setup token. | For a classic install, the token is `FLUXER_SETUP_TOKEN` in `/mnt/user/appdata/fluxer/.env`. For the single container, start Fluxer first. |

### Start, Stop, and automatic start

| Message | What to do |
| --- | --- |
| The saved LAN address must belong to this NAS. | The NAS address changed. See [Change settings after setup](installation.md#change-settings-after-setup). |
| Start Docker from Unraid Settings before you start Fluxer. | Enable Docker in **Settings > Docker**. |
| Docker Engine 25 or newer is required. | Update Unraid to a release with Docker Engine 25 or newer. |
| Another Fluxer Compose project exists. Keep its data and settings. Use its original project folder. | Classic installs: containers of another Fluxer project run from another folder. Manage that project from its own folder, or remove it. |
| Cannot check the project folder. Also: Cannot check the existing Docker projects., Cannot check the Fluxer folder., Cannot open the Fluxer folder. | Check that Docker runs and that the Fluxer folder or `/mnt/user/appdata/fluxer` exists. |
| Other users can read or change files in the Fluxer folder. Also: Other users can read or change files in the Fluxer project folder., ... contains a symbolic link, ... must be a folder, not a symbolic link., ... was moved or replaced during this operation. | See [Folder permissions](#folder-permissions). |
| Docker Compose cannot read the Fluxer settings. Check compose.override.yaml and fluxer.env, then retry. | Run `cd /mnt/user/appdata/fluxer-container && docker compose config --quiet` to see the error. Correct the file, then retry. |
| Docker Compose must mount the data folder *path* at /var/lib/fluxer in the container fluxer of the project fluxer-container. Remove the change from compose.override.yaml, then retry. | Remove the volume, container name, or project change from `compose.override.yaml`. See [Make local changes](installation.md#make-local-changes). |
| compose.yaml in the Fluxer folder must be a file. Also: Cannot keep the changed compose.yaml., Cannot create the temporary compose.yaml., Cannot install the bundled compose.yaml., Cannot check compose.yaml in the Fluxer folder., Cannot check the bundled compose.yaml. | Remove the folder or link at `compose.yaml`. Check the free space on the `appdata` pool. |
| Start: Updated compose.yaml to the bundled copy of this plugin version. Also: Start: Updated cloudflared to *image*., Upgrade: Updated cloudflared to *image*. | No action needed. A plugin update brought a new `compose.yaml` or a newer cloudflared image, and Start or the upgrade installed it. |
| Start: Replaced compose.yaml with the bundled copy. The old file is now compose.yaml.replaced. Put your own changes in compose.override.yaml. | `compose.yaml` had changes that the plugin did not write. Move the changes that you still need to `compose.override.yaml`, then select **Start Fluxer**. See [Make local changes](installation.md#make-local-changes). |
| Cannot save the new cloudflared image in .env. | Check that the array runs and that `/mnt/user/appdata` has free space. |
| Start: Cannot download the new cloudflared image. Fluxer starts with the old one. The next Start tries again. | Fluxer runs with the old cloudflared image. Check the internet connection and the Docker storage space, then select **Start Fluxer** again. |
| The ingress file has local changes. Back up compose.ingress.yml, replace it with the bundled copy at *path*, then start Fluxer. | Classic installs: see [Start reports local ingress changes](#start-reports-local-ingress-changes). |
| The ingress file is missing or uses a symbolic link. Restore compose.ingress.yml before you start Fluxer. | Classic installs: copy the bundled file, as in [Start reports local ingress changes](#start-reports-local-ingress-changes). |
| Cannot check the ingress file. Also: Cannot create the temporary ingress file., Cannot update the managed ingress file. | Classic installs: check free space and permissions in the project folder, then start again. |
| An upgrade needs recovery. See the upgrade status before you start Fluxer. Also: A restore needs recovery. See Restore from backup before you start Fluxer. | Classic installs: Start stays blocked until recovery. Use **Restore backup**, or follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Docker Compose could not start Fluxer (exit code *N*). | Read the Docker Compose output in `/var/log/fluxer-unraid.log`. An image download error needs a working internet connection. Then select **Start Fluxer** again. |
| Docker Compose could not apply the new Cloudflare Tunnel token (exit code *N*). Also: Docker Compose could not apply the new Cloudflare tokens (exit code *N*). | Read the `fluxer-cloudflared` log, or the `traefik` and `cloudflared` logs for a classic install. Check the token, save it again, and select **Start Fluxer**. |
| Docker Compose could not stop Fluxer (exit code *N*). Also: Fluxer did not stop (exit code *N*). | Stop the remaining Fluxer containers in the **Docker** tab, then select **Stop Fluxer** again. |
| Fluxer did not start (exit code *N*). | Read the lines before it in `/var/log/fluxer-unraid.log`. |
| Fluxer did not start within 45 minutes. Check the network connection, then select Start Fluxer again. | The image download or startup stalled. Check the internet connection and the Docker storage space, then start again. |
| Cannot save the automatic start setting. | Check that the array runs and that `/mnt/user/appdata` has free space. |
| Automatic start: Skipped. Fluxer is not set up. Also: Automatic start: Skipped. The move to the single container is in progress. | No action needed. |
| Automatic start: Skipped. The move stopped before it finished. Select Undo the move in Settings > Fluxer. | See [When the move was interrupted](moving.md#when-the-move-was-interrupted). |
| Docker stop: Docker Compose could not stop the Fluxer containers. Stopping them directly. Also: Docker stop: Docker Compose could not stop the old Fluxer containers. Stopping them directly. | When the array stopped, Docker Compose failed or did not finish in time, so the plugin stopped the containers with `docker stop`. A broken `compose.override.yaml` or `fluxer.env`, a Docker error, or a container that stops slowly can cause this. Read the Docker Compose output above the line and the next `Docker stop:` line. To check the settings, run `cd /mnt/user/appdata/fluxer-container && docker compose config --quiet`. For the old containers, run it in `/mnt/user/appdata/fluxer`. |
| Docker stop: The Fluxer containers still run. Docker stops them itself. Also: Docker stop: The old Fluxer containers still run. Docker stops them itself., Docker stop: Docker did not list the containers. Docker stops the Fluxer containers itself., Docker stop: Docker did not list the containers. Docker stops the old Fluxer containers itself. | Docker did not answer, or a container did not stop in time. Unraid then stops Docker, which can cut Fluxer short. After the array starts, check that Fluxer is healthy. To give Fluxer more time at a reboot, raise the **Shutdown time-out** in **Settings > Disk Settings**. See [Stop and automatic start](installation.md#stop-and-automatic-start). |
| Docker stop: Turned on automatic start, because the Fluxer containers ran. They start again when Docker starts. Also: Docker stop: Turned on automatic start, because the old Fluxer containers ran. They start again when Docker starts. | No action needed. Fluxer ran without automatic start. After this stop, Docker does not start it again by itself, so the plugin turned automatic start on. To keep Fluxer stopped, select **Stop Fluxer** after Fluxer starts again. |
| Docker stop: Another Fluxer action still runs. Fluxer stays stopped until it ends, for up to *N* seconds. | Another Fluxer action, such as an upgrade, a restore, the move, a backup, or a Start, ran when the array stopped. An action that needs Fluxer fails because Fluxer stopped. Check its result after the array starts, and retry it if it failed. |
| The controller stopped before this action finished. Also: The operation stopped before it finished. Check the log, then retry. | A reboot or a stopped process ended the action. Select **Refresh status**, then retry. |
| The controller did not report a result. Refresh the status and check /var/log/fluxer-unraid.log. | Select **Refresh status**. The action can still be running. |
| The controller could not start. Also: The controller is not installed., The controller did not respond within *N* seconds. | Reinstall the plugin. Check that `/var/log/fluxer-unraid.log` is a regular file. |
| Recovery is pending, but Fluxer containers still run. Stop them before you recover the project. | Classic installs: stop the Fluxer containers in the **Docker** tab. Then follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Recovery is pending. Stopped the Fluxer containers that Docker restarted. | Classic installs: automatic start stopped the containers after a reboot. Follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Recovery is no longer pending. Select Start Fluxer to start it. | Select **Start Fluxer**. |
| Settings cannot read the Fluxer layout. Refresh the status before you try again. Also: Settings cannot read the Fluxer settings from the controller. Refresh the status. If this stays, reinstall the Fluxer plugin. | Select **Refresh status**. If it stays, reinstall the plugin. |
| This action is only for the old containers. Fluxer now runs in the single container. Also: Move Fluxer to the single container before you use this action., Fluxer runs in the old containers. Move it to the single container first., Fluxer runs in the single container. Select Upgrade Fluxer in Settings > Fluxer., Fluxer runs in the single container. Restore a backup under Backups in Settings > Fluxer. | Reload **Settings > Fluxer**. It shows the sections of the current layout. |
| Reload this Unraid page, then try again. Also: This endpoint requires the Unraid web interface., This endpoint accepts POST requests only., The request is too large., The request contains an invalid field., The requested action is not available. | Reload **Settings > Fluxer** and use its buttons. |
| The request failed. Refresh the status before you try again. | Select **Refresh status**, then retry. If it repeats, reload the page and read `/var/log/fluxer-unraid.log`. |
| Fluxer is not ready to start. | The check stopped without a reason. Select **Refresh status**, then read `/var/log/fluxer-unraid.log` and retry. |

### Single container upgrade

| Message | What to do |
| --- | --- |
| The data folder needs at least *N* GiB of free space for the upgrade. Only *M* GiB is free. Free up space, then retry. Also: Cannot check the free space in the data folder., Cannot measure the database in the data folder. | The upgrade needs 2 GiB plus about 2.2 times the size of the `postgres` folder in the data folder, because Fluxer backs up its database there before the new release starts. Free space on the pool of the data folder. Delete old backups, or keep fewer. |
| Cannot download Fluxer *release*. Check the network connection, then retry. Also: Cannot download the new cloudflared image. Check the network connection, then retry. | Check the internet connection and the Docker storage space. Fluxer keeps running. |
| Fluxer *release* did not become healthy. Also: Docker Compose could not start Fluxer *release*. | The plugin went back to the previous release. Read the rest of the message and the log. |
| Fluxer *release* runs again. The database was not restored. | The previous release runs on the same data. Read the last lines of the log of the new release in `/var/log/fluxer-unraid.log`, then retry later. |
| Fluxer *release* runs again. The database was restored from the backup before the upgrade, *file*. | The previous release runs with the database from before the upgrade. Messages from the failed upgrade attempt are gone. |
| Fluxer *release* did not become healthy after going back. The database was not restored. See /var/log/fluxer-unraid.log. Also: Fluxer *release* did not become healthy, and the restore of the backup before the upgrade, *file*, failed. See /var/log/fluxer-unraid.log. | Read the log. Restore the newest backup under **Backups**. Report the problem with a redacted log excerpt. |
| Cannot put back the settings of Fluxer *release*. Check .env.previous in /mnt/user/appdata/fluxer-container. | Stop Fluxer, copy `.env.previous` over `.env` in that folder, and start Fluxer. |
| Fluxer *release* is not older than *release*. There is nothing to upgrade. Also: Fluxer already runs the bundled release. | No action needed. |
| The bundled release changed. Refresh Settings > Fluxer, then retry. Also: The bundled release changed. Refresh the status before you try again., The upgrade is not available. Refresh the status before you try again., Wait for the current operation to finish. | The plugin was updated or an operation runs. Select **Refresh status**, then retry. |
| Cannot read the installed Fluxer release in .env. Also: Cannot read the NAS LAN address in .env., Cannot keep a copy of the current settings., Cannot save the new release in .env. | Check `/mnt/user/appdata/fluxer-container/.env`. It needs `FLUXER_RELEASE` and `FLUXER_NAS_IP`. Check the free space on the `appdata` pool. |
| Fluxer stopped while the scheduled upgrade downloaded the images. | Select **Start Fluxer**. The next scheduled check does not retry this release. Use **Upgrade Fluxer**. |
| Select a valid bundled Fluxer release. Also: The request ID is invalid. | Reload the page and retry. |
| Another Fluxer operation is in progress. Wait for it to finish. Also: Upgrade: Refused. Another Fluxer operation is in progress. Wait for it to finish., the same `Refused.` line with `Restore:`, `Backup:`, `Move:`, `Finish move:`, or `Undo move:` | Another action ran, so this one did not start and changed nothing. Wait until the status no longer says "Operation in progress.", then select the button again. |

### Single container backups and restore

| Message | What to do |
| --- | --- |
| Start Fluxer before you back it up. | **Back up now** needs a running Fluxer. Select **Start Fluxer**. |
| The data folder does not have enough free space for a backup. Free up space, then retry. | Free space on the pool of the data folder, or keep fewer scheduled backups. |
| Fluxer could not make the backup. See /var/log/fluxer-unraid.log. Also: Fluxer did not report where it saved the backup. | Read the `fluxerd backup` output in the log. A backup that already runs stops a second one. Retry later. |
| The safety backup failed, so the restore did not start. *reason* | Fix the reason, then retry the restore. Fluxer keeps running with its current data. |
| The restore of the backup from *time* failed. Also: Fluxer did not start after the restore of the backup from *time*., Fluxer did not become healthy after the restore of the backup from *time*. | Read the rest of the message. It says which backup runs now. A backup from a newer Fluxer release cannot be restored. |
| Fluxer runs again with the safety backup *file*, saved before the restore. Also: Fluxer runs with the data it had before. | Fluxer runs with the data from before the restore. Read the log, then retry with another backup. |
| Fluxer was stopped, so there is no safety backup. Fluxer stays stopped. Restore another backup in Settings > Fluxer. Also: The safety backup *file* could not be restored either. See /var/log/fluxer-unraid.log. | Restore another backup under **Backups**. If none works, report the problem. |
| The backup *file* is missing. Refresh the list, then retry. Also: Select a backup from the list., Set a copy folder before you restore a copy., The selected backup is unavailable. Refresh the status and select a backup., Select a valid backup. | Select **Refresh status** and select the backup again. |
| Select daily, weekly, or off for scheduled backups. Also: Choose daily, weekly or off for the backup schedule., Keep from 1 to 365 scheduled backups., Keep from 1 to 365 backup copies. | Enter values in the allowed range. |
| Enter the copy folder as a full path, such as /mnt/user/backups/fluxer, with letters, digits, dots, dashes and underscores only. Also: Choose a copy folder in a share, a pool or an array disk, such as /mnt/user/backups/fluxer., Use a copy folder in a share, pool, or array disk, such as /mnt/user/backups/fluxer. | Enter a plain full path in a share, a pool, or an array disk. |
| The share *share* does not exist. Create it in the Shares tab, then retry. | Create the share, such as `backups`, in **Shares**. |
| The copy folder cannot be inside the Fluxer folder or the data folder. Choose another folder. | Use a folder on another disk. |
| Other users can change the copy folder *path*. Remove their write access with chmod go-w, then retry. | Run `chmod go-w` with the folder path. |
| Cannot create the copy folder *path*. Also: The copy folder *path* must be a folder., Cannot save the backup copy settings., Cannot save the backup schedule in fluxer.env. | Check that the disk is mounted and writable, and that the path is not a file. |
| Backup copy: Failed. The copy folder *path* is missing. Check that its share or disk is available. Also: Backup copy: Failed. Cannot copy *file* to *path*. Check its free space., Backup copy: Failed. The data folder is missing. Check that its pool or disk is mounted. | Unraid also sends an alert. Mount the disk or free space. The next daily run copies the missing backups. |
| Backup copy: Skipped. Another Fluxer operation is in progress. | No action needed. The copy runs again the next day. |

### Classic upgrade

| Message | What to do |
| --- | --- |
| There is no supported automatic upgrade for this project. See the manual upgrade guide. Also: The installed release is outside this upgrade path. | Use the [manual upgrade guide](manual-deployment.md#storage-and-updates). |
| The automatic upgrade requires the standard project folder and .env file. Also: This project uses a custom Compose file list., The automatic upgrade requires storage in the project data folder., The existing containers use a custom Compose file list., The existing containers use different Compose files., The effective Compose configuration uses unsupported storage settings., An existing Docker volume uses another data folder., The bundled upgrade changes the Compose layout. | The project differs from the default layout. Use the [manual upgrade guide](manual-deployment.md#storage-and-updates). |
| The project file *name* differs from the supported source release. Use the manual upgrade guide. | A managed file has local changes. Use the [manual upgrade guide](manual-deployment.md#storage-and-updates). |
| The bundled release adds settings that this project does not have: *names*. Use the manual upgrade guide. | Follow the [manual upgrade guide](manual-deployment.md#storage-and-updates). Step 4 adds the new settings. |
| Select Start Fluxer to update the managed ingress file before you upgrade. | Select **Start Fluxer**, wait for it to finish, then select **Upgrade Fluxer**. |
| Select Start Fluxer to apply the saved Cloudflare tokens before you upgrade. | Select **Start Fluxer**, then retry the upgrade. |
| The project contains a symbolic link. Back up the linked data and use the manual upgrade guide. | Replace the link with the real file or folder, or use the [manual upgrade guide](manual-deployment.md#storage-and-updates). |
| The bundled release changed. Refresh the upgrade details. Also: The bundled release changed. Refresh the status before you try again., A staged release file does not match the upgrade manifest. | The plugin was updated. Select **Refresh status**, then retry. |
| The current Compose configuration failed validation. Also: The bundled Compose configuration failed validation with the saved settings. | Read the Docker Compose output in `/var/log/fluxer-unraid.log`, or run `cd /mnt/user/appdata/fluxer && docker compose config --quiet`. Correct `.env`, then retry. |
| Cannot download all images for the bundled release. | Check the internet connection and the Docker storage space. Retry later. Fluxer keeps running. |
| The instance settings changed during preflight. Retry the upgrade. | Retry when nothing else changes `.env`. |
| The project stopped while the scheduled upgrade downloaded images. | Select **Start Fluxer**. The next scheduled check does not retry this release. Use **Upgrade Fluxer**. |
| The local backup needs about *N* GiB of free space. Only *M* GiB is free. Free up space before you retry. | Free space on the `appdata` pool. See [Free backup space](installation.md#free-backup-space). |
| Cannot measure the size of the data to copy. Also: Cannot check the free space for the copy. | Check that the project and `fluxer-upgrades` folders are readable and on a mounted pool, then retry. |
| Cannot stop all Fluxer services for the backup. Also: Some Fluxer containers still run. Check them before you retry., Cannot check if the Fluxer stack stopped. | Check the containers in the **Docker** tab. Select **Start Fluxer** to resume the original release, then retry. |
| Cannot copy the full project. Check available space before you retry. | Free space, then select **Start Fluxer** or retry the upgrade. The project is unchanged. |
| Cannot create the upgrade staging folder. Also: Cannot stage the bundled release files., Cannot create the backup folder., Cannot publish the completed project backup., Cannot reserve the upgrade recovery marker., Cannot flush the project files to storage., Cannot open the project folder., Cannot check the saved instance settings., Cannot check the project backup paths., Cannot check the Compose files used by the existing containers., Cannot check the existing Docker volumes., Cannot read the existing Docker volume settings., A required data folder is missing or uses a symbolic link. | Check that the pool is mounted, writable, and has free space. Check the `fluxer-upgrades` permissions. If the status adds "Select Start Fluxer to resume the original release.", the project is unchanged. |
| Cannot replace a managed release file. Also: The new release did not start and pass its container health checks., Cannot record the upgraded Fluxer release. | The status adds "Restore the matching backup before starting Fluxer." Use **Restore backup** with the backup from this upgrade. See [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). |
| Some Fluxer containers may still run. Stop them in the Docker tab. | Stop the Fluxer containers in the **Docker** tab before you restore. |
| The upgrade was interrupted before it replaced the project files. Select Start Fluxer to resume the original release, or retry the upgrade. | Select **Start Fluxer**, or retry the upgrade. |
| The upgrade was interrupted. Check the backup and follow the recovery guide before starting Fluxer. | Use **Restore backup**, or follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| A previous upgrade failed and its recovery marker was removed. Check the project, then start Fluxer or retry the upgrade. | Check the project, then select **Start Fluxer** or **Upgrade Fluxer**. |
| A restore needs recovery. See Restore from backup. Also: A restore is in progress. See Restore from backup. | Read the **Restore from backup** card. |
| The upgrade folder must belong to the administrator and use mode 700. Also: The upgrade status path must be a regular file. | Run `chown root:root /mnt/user/appdata/fluxer-upgrades` and `chmod 700 /mnt/user/appdata/fluxer-upgrades`. Remove anything else at the path of `status.json`. |
| The backup will be kept because the retention record could not be saved. | Cleanup never removes this backup. Delete it yourself when you no longer need it. |
| The upgrade requires jq. Also: Select a valid bundled Fluxer release., The upgrade request ID is invalid. | Reload the page and retry. Unraid 7 includes `jq`. |
| The upgrade stopped because an operation failed. | A shutdown, an array stop, or a stopped process ended the upgrade, or a step failed without its own message. Read `/var/log/fluxer-unraid.log`. If the status adds "Select Start Fluxer to resume the original release.", the project is unchanged. If it adds "Restore the matching backup before starting Fluxer.", use **Restore backup**. |
| The upgrade status is not available. | Select **Refresh status**. Check that the array runs and that `/mnt/user/appdata/fluxer-upgrades` is reachable, then read `/var/log/fluxer-unraid.log`. |

### Classic restore

| Message | What to do |
| --- | --- |
| The backup folder *path* must belong to root and use mode 700. Fix its permissions to see the backups. Also: The backup directory must belong to the administrator and use mode 700. | Run the commands in [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). |
| The backups in *path* cannot be used. Each backup folder must belong to root, use mode 700, and hold a complete copy of the project. | Fix the permissions as in [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). An incomplete copy cannot be restored. |
| No local Fluxer deployment backups are available. | The plugin has made no backup yet. Use the [manual restore steps](manual-deployment.md#restore-a-backup-by-hand) for a backup kept elsewhere. |
| No backup can start on this NAS. The list shows the reason for each backup. Also: This backup uses the LAN address *address*. This NAS does not have that address., This backup has no valid LAN address. | Use the [manual restore steps](manual-deployment.md#restore-a-backup-by-hand). They show how to set the address. |
| The project or backup folder is a separate file system, such as a ZFS dataset. The restore cannot move it. Use the manual restore guide. | Use the [manual restore steps](manual-deployment.md#restore-a-backup-by-hand). |
| The selected backup is missing or does not have safe permissions. Also: The selected backup is unavailable. Refresh the status and select a backup., Select a valid backup., Select a valid Fluxer backup ID. | Select **Refresh status** and select the backup again. Check the backup permissions. |
| The selected backup contains a symbolic link. Use the manual restore guide. Also: The selected backup uses a custom Compose file list. Use the manual restore guide., The selected backup uses another data location. Use the manual restore guide. | Use the [manual restore steps](manual-deployment.md#restore-a-backup-by-hand). |
| The selected backup is missing settings or local data. Also: The selected backup is missing PostgreSQL data., The selected backup is missing required project files., The selected backup is missing a Cloudflare token., Cannot identify the release in the selected backup., The selected backup failed Compose validation. | The backup is incomplete or damaged. Select another backup. |
| The restore copy needs about *N* GiB of free space. Only *M* GiB is free. Free up space before you retry. Also: Cannot copy the selected backup. Check available storage space. | Free space on the `appdata` pool, then retry. Fluxer keeps running. |
| Cannot download the images for the selected backup. | Check the internet connection and the Docker storage space. Retry later. |
| The selected backup changed during staging. Retry the restore. | Retry the restore. |
| Cannot stop all Fluxer containers. Check their status before retrying. | Check the containers in the **Docker** tab. Select **Start Fluxer** to resume the original project, or retry. |
| Cannot disable automatic upgrades before the restore. | Check the `fluxer-upgrades` permissions and free space. Turn off automatic upgrades yourself, then retry. |
| Cannot create the restore staging folder. Also: Cannot reserve a folder for the current project., Cannot record where the current project came from., Cannot reserve the restore recovery marker., Cannot check the copied backup files., Cannot check the live project location., Cannot safely rename project folders on this host. | Check that the pool is mounted, writable, and has free space, then retry. |
| Cannot move the current project to its preserved folder. Also: Cannot move the selected backup into the live project folder. | Read the card. Without a recovery message, the project is unchanged. With one, retry the restore or use the [manual restore steps](manual-deployment.md#restore-a-backup-by-hand). |
| The restored project failed Compose validation before startup. Also: The live Compose configuration differs from the checked backup configuration., The restored release did not start and pass its container health checks. | The status adds "Check the preserved project and retry with a complete backup." Read the failed service log, then retry with the same or another backup. |
| The restore was interrupted before it changed the project. Select Start Fluxer to resume the original project, or retry the restore. | Select **Start Fluxer**, or retry the restore. |
| The restore was interrupted before it changed the project. Retry the restore. | An earlier upgrade still needs recovery. Retry the restore. |
| The restore was interrupted. Review the preserved project and retry with a complete backup. Also: The project still needs recovery. Retry the restore with a complete backup. | Retry the restore with a complete backup, or use the [manual restore steps](manual-deployment.md#restore-a-backup-by-hand). |
| The live project path must be a directory. Also: The recovery marker must be a regular file., The restore status path must be a regular file. | Remove the file or link at that path, then retry. |
| Restore requires jq. Also: Restore needs a backup ID., The restore request ID is invalid. | Reload the page and retry. |
| The restore stopped because an operation failed. | A shutdown, an array stop, or a stopped process ended the restore, or a step failed without its own message. Read `/var/log/fluxer-unraid.log`. If the status adds "Select Start Fluxer to resume the original project.", the project is unchanged. Otherwise retry the restore. |
| The controller cannot read the restore status. | Select **Refresh status**. Check that the array runs and that `/mnt/user/appdata/fluxer-upgrades` is reachable, then read `/var/log/fluxer-unraid.log`. |

### Scheduled jobs and backup retention

The scheduled upgrade writes `Scheduled upgrade: Skipped` with the release and one of these reasons. A skipped run does not use up the attempt for that release. For a classic install, an attempt writes `Scheduled upgrade: Starting the upgrade to` the release, then `Scheduled upgrade: Completed the upgrade to` the release or `Scheduled upgrade: Failed.` with one of the upgrade messages on this page. For the single container, it writes `Scheduled upgrade: Starting the upgrade to` the release, then `Scheduled upgrade: Started.`, its steps, and `Scheduled upgrade: Completed. Fluxer upgraded to` the release or `Scheduled upgrade: Failed.` with the reason.

| Reason after "Skipped *release*." | What to do |
| --- | --- |
| An upgrade or restore needs recovery. | Classic installs: finish the recovery. |
| Fluxer is stopped. Also: Fluxer is not running. | Select **Start Fluxer** if Fluxer should run. |
| Some Fluxer services are not running. | Classic installs: check the status box and the failed service log. |
| Save both Cloudflare tokens. Also: Select Start Fluxer to apply the saved Cloudflare tokens. | Classic installs: save the tokens, then select **Start Fluxer**. |
| Select Start Fluxer to update the managed ingress file. | Classic installs: select **Start Fluxer**. The next check runs the upgrade. |
| The project contains a symbolic link. | Classic installs: replace the link with the real file or folder. |
| The Docker and project checks failed. Also: The checks before the upgrade failed., or any upgrade or Start message on this page | Fix the cause as that message describes. |

| Message | What to do |
| --- | --- |
| Cannot record the scheduled upgrade attempt. | Unraid also sends an alert. Check the permissions and free space of `fluxer-upgrades`, or of `/mnt/user/appdata/fluxer-container/.unraid` for the single container. |
| Scheduled upgrade: Skipped. Another Fluxer operation is in progress. | No action needed. The check runs again the next day. |
| Backup retention: Skipped. An upgrade or restore needs recovery. | Finish the recovery. Cleanup runs again the next day. |
| Backup retention: Skipped. The backup folder must belong to root and use mode 700. | Fix the permissions as in [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). |
| Backup retention: Skipped. Another Fluxer operation is in progress. | No action needed. Cleanup runs again the next day. |
| Backup retention: Skipped. *backup* has a creation time in the future. Check the NAS clock. | Correct the clock in **Settings > Date and Time**. If that backup still shows a future date, check it and delete it yourself. |
| Backup retention: Kept *backup*, the most recent backup, because its creation time is out of order. Check the NAS clock. | Correct the NAS clock. Cleanup keeps the most recent backup anyway. |
| Backup retention: Cannot remove *backup*. Also: Cannot detach an expired Fluxer backup. | Unraid also sends an alert. Check that the backup folder is on a mounted pool with normal permissions. Delete the backup yourself if needed. |
| Enter a retention period from 0 to 3650 days. Also: The retention settings path must be a regular file., Cannot create the retention settings file., Cannot save the retention settings., The controller could not save retention settings. | Enter a whole number from 0 to 3650. Check the `fluxer-upgrades` permissions. |
| Cannot save the automatic upgrade setting. Also: Automatic upgrades require jq., Select on or off for automatic upgrades., Use on or off to set automatic upgrades., The controller could not save automatic upgrades. | Check the permissions and free space of `fluxer-upgrades`, or of `/mnt/user/appdata/fluxer-container/.unraid` for the single container, then save again. |

### Status notes

| Message | What to do |
| --- | --- |
| The data folder is on the array disk *disk*. The array is slower, and Fluxer waits while the disk spins up. A pool, such as an SSD, keeps chat fast. | No action needed. To move the data to a pool, see [Change settings after setup](installation.md#change-settings-after-setup). |
| A local compose.override.yaml changes the containers. | Your `compose.override.yaml` is in use. See [Make local changes](installation.md#make-local-changes). |
| Restart Fluxer to apply the changed settings. | `fluxer.env` changed after Fluxer started. Select **Start Fluxer** to apply it. |
| No backups in the data folder yet. Also: Backups in the data folder: *N*. The newest is from *time*., Backup copies in *folder*: *N*. | The backup count. With scheduled backups on, the first one appears after the backup hour. |
| Finish the move in Settings > Fluxer when you have checked your instance. | See [Finish the move](moving.md#finish-the-move). |
| Docker Auto Update restarts Fluxer on its schedule, which takes Fluxer offline for a few minutes. In Settings > Auto Update Applications > Docker Auto Update Settings, set Ignore 3rd Party Containers to Yes, or set Update All Docker Applications to No and leave fluxer and fluxer-cloudflared off. | Change one of the two settings. Older versions of the updater have only the second one. See [Fluxer restarts every night](#fluxer-restarts-every-night). |
| Some Fluxer data is on array disks: *disks*. Keep the appdata share on a pool. Array disks are slower and can pause while they spin up. | Classic installs: move the `appdata` files to the pool with the mover, as in steps 1 to 3 of [Use the pool directly](installation.md#use-the-pool-directly). Then select **Start Fluxer**. |
| Fluxer reads its data through the /mnt/user share file system, which slows the database. Make the appdata share an exclusive share on its pool. | Classic installs: see [Use the pool directly](installation.md#use-the-pool-directly), or move to the single container. |
| Docker Auto Update stops and starts the Fluxer containers one by one in name order, so services start before the database they need. In Settings > Auto Update Applications > Docker Auto Update Settings, set Ignore 3rd Party Containers to Yes, or set Update All Docker Applications to No and leave the fluxer- containers off. | Classic installs: change one of the two settings. See [Fluxer restarts every night](#fluxer-restarts-every-night). |
| Operation in progress. Fluxer is moving to the single container. Wait for the move to finish. | Wait. The **Move in progress** box shows the step. |

### Certificate

Classic installs only.

| Message | What to do |
| --- | --- |
| No certificate for *domain* yet. Traefik requests it after Fluxer starts. | Wait a few minutes after the start. If it stays, read the `traefik` container log and check the DNS API token. |
| The certificate for *domain* expires on *date*. Its renewal may be failing. Check the traefik container log. | Read the `traefik` log. Check the DNS API token and its expiry date. See [The hostname returns 502](#the-hostname-returns-502). |
| The certificate for *domain* expired on *date*. Check the traefik container log. | As above. Cloudflare cannot reach Fluxer until Traefik has a valid certificate. |
| Cannot read the certificate for *domain*. | Check that `traefik-acme/acme.json` in the data folder is a regular file. |

### Plugin install, update, and removal

| Message | What to do |
| --- | --- |
| A Fluxer operation is running. Update the plugin after it finishes. | Wait for the upgrade, restore, backup, or move to finish, then update the plugin. |
| The backup schedule path must be a regular file. | Remove the folder or link at `/boot/config/plugins/fluxer/backup-retention.cron`, then install again. |
| The Fluxer package contains an unexpected path. Also: The Fluxer package contains an invalid path. | Install again from the plugin URL. Report the problem if it repeats. |
| The Fluxer plugin requires Unraid 7. Also: The Fluxer plugin supports Unraid 7 only., Install the Fluxer plugin as root., Remove the Fluxer plugin as root., or an Unraid message that the version is too high | The plugin supports Unraid 7 only. Use **Plugins** as root on Unraid 7. |

### Command line

Messages such as "Status takes no arguments.", "Use setup, check, start, stop, status, ...", "The move check needs the data folder.", or "Usage: bash setup.sh ..." mean that a command ran with the wrong arguments. Use the Settings page, or follow the [manual deployment guide](manual-deployment.md).

## Request support

Open a [GitHub issue](https://github.com/mvandenbulcke/fluxer-unraid/issues) with the plugin, Unraid, Docker Engine, and Compose versions. Say whether Fluxer runs in the single container or as a classic install. Add the installed and bundled Fluxer releases, the affected container or service, reproduction steps, expected result, actual result, and a short redacted log excerpt. For an upgrade, restore, or move problem, add its status message and say whether automatic upgrades are on.

The [test record](manual-deployment.md#checks) lists what was tested on Unraid and what was not.
