# Install Fluxer through Unraid

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[Documentation](README.md) · [Move to the single container](moving.md) · [Troubleshooting](troubleshooting.md) · [Manual deployment](manual-deployment.md)

This guide uses the native Unraid interface. The plugin supports Unraid 7 only. It runs Fluxer's official single container image with Cloudflare Tunnel and direct call ports.

New installs always use the single container. Installs made with plugin version `2026.12.02.2` or earlier run the old set of containers in `/mnt/user/appdata/fluxer`. This guide calls them classic installs. They keep working, and **Settings > Fluxer** offers a guided move to the single container. See [Move Fluxer to the single container](moving.md). The sections under [Classic installs](#classic-installs) apply only to them.

## Before installation

1. Start the Unraid array and Docker service.
2. Install **Compose Manager Plus** from **Apps**. The plugin uses its Docker Compose.
3. Choose a hostname in a domain that Cloudflare manages, such as `chat.example.com`.
4. Choose a pool for the Fluxer data, such as an SSD or NVMe pool. See [Choose the data folder](#choose-the-data-folder).
5. Confirm that your gateway has a public WAN address for direct calls.

Use Docker Engine 25 or newer and Compose 2.24.4 or newer. Allow at least 2 CPU cores, 4 GB of memory, and 20 GB of free space. Uploads and backups need more space. See [Fluxer's requirements](https://fluxer.com/selfhost).

Use the NAS LAN address throughout the guide. `192.168.1.10` is an example. Use your own hostname and LAN address in the forms.

## Create the Cloudflare Tunnel

The single container needs one Cloudflare credential, the tunnel connector token. It needs no DNS API token and no certificate email.

1. Open Cloudflare's **Networking > Tunnels** page or the corresponding Zero Trust tunnel page.
2. Create a cloudflared tunnel with a descriptive name, such as `fluxer`.
3. Select the Docker connector instructions.
4. Copy the token from the connector command.

Keep this page open. Some Cloudflare setup screens require the connector to connect before they allow hostname configuration. The plugin starts the connector when you select **Start Fluxer**. You can paste the whole connector command into the plugin. The plugin keeps only the token.

See [Cloudflare's tunnel guide](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/).

## Choose the data folder

Fluxer keeps its database, uploads, search index, and backups in one data folder. It also keeps the passwords and keys that it makes on its first start there, in `secrets.env`. You choose the folder when you set up Fluxer.

Use a folder on a pool, such as `/mnt/cache/appdata/fluxer-data` or `/mnt/nand/appdata/fluxer-data`. Settings suggests a folder named `appdata/fluxer-data` on the pool of your `appdata` share. Without that pool, it suggests the first pool. The list under the field shows the same folder on each pool.

The plugin refuses these folders:

- A folder in `/mnt/user` or `/mnt/user0`. These paths use the Unraid share file system. Fluxer's database can lose data or fail to lock its files there. Use the same folder on its pool instead, such as `/mnt/cache/appdata/fluxer-data` in place of `/mnt/user/appdata/fluxer-data`.
- A folder outside a pool or an array disk, such as Unassigned Devices in `/mnt/disks` or `/mnt/remotes`. Unassigned Devices is not supported.
- A pool or disk that is not mounted, a path with a symbolic link, or a file system other than XFS, Btrfs, ZFS, or ext4.
- A folder in a share whose mover moves files off that pool or disk. For example, a share whose primary storage is the pool and whose mover moves files to the array. The `appdata` share usually stays on its pool.
- A folder that already holds files, or a folder inside `/mnt/user/appdata/fluxer-container`, `/mnt/user/appdata/fluxer`, or the data folder of a classic install.

The folder must sit at least two levels below the pool, such as `/mnt/cache/fluxer` or deeper. Enter the path with letters, digits, dots, dashes, underscores, and slashes only.

An array disk, such as `/mnt/disk1/appdata/fluxer-data`, also works. It is slower, and Fluxer waits while the disk spins up. The status box then says "The data folder is on the array disk *disk1*. The array is slower, and Fluxer waits while the disk spins up. A pool, such as an SSD, keeps chat fast."

Setup creates the folder and gives it to the user that Fluxer runs as, user and group ID 65532, with mode 700. After the first healthy start, Start refuses an empty data folder. This protects you from a new empty instance when a pool is not mounted.

## Install and set up the plugin

1. Open **Plugins > Install Plugin**.
2. Enter this URL and select **Install**:

   ```text
   https://github.com/mvandenbulcke/fluxer-unraid/releases/latest/download/fluxer.plg
   ```

3. Open **Settings > Fluxer**.
4. Fill the fields under **Set up Fluxer** and select **Save setup**.
5. Select **Start Fluxer**.

| Field | Example or value |
| --- | --- |
| Instance domain | `chat.example.com`, without a scheme or path |
| Data folder | A new or empty folder on a pool, such as `/mnt/cache/appdata/fluxer-data` |
| NAS LAN address | The NAS address, such as `192.168.1.10` |
| Cloudflare Tunnel token | The tunnel connector token |

The plugin changes the domain to lowercase. An error names the field to correct, such as the Cloudflare Tunnel token or the data folder. After a successful save, the page says: "Setup saved. Select Start Fluxer, then add the public hostname shown under Cloudflare Tunnel route."

Setup writes the Fluxer folder `/mnt/user/appdata/fluxer-container` and creates the data folder. Fluxer stays stopped until you select **Start Fluxer**. The Fluxer folder must stay private. See [Keep the Fluxer folder private](#keep-the-fluxer-folder-private).

The first start downloads the Fluxer image, which can take several minutes. A line under the **Start Fluxer** button shows the result, such as "Start, *time*: Fluxer start completed. Fluxer can need up to 5 minutes to become healthy." A failed result is red and names the log file. Settings checks Fluxer before it starts it. If the check fails, the reason appears in red next to the buttons and the line shows no older result. Start did not run, so the log has no entry for it.

The status box shows the Docker status of the two containers, such as `fluxer: Up 3 minutes (health: starting)` and `cloudflared: Up 3 minutes`. After a start, the page refreshes the status every 10 seconds for up to 5 minutes while Fluxer is still starting. If the start does not finish within 45 minutes, the plugin stops it. Check the network connection, then select **Start Fluxer** again.

Follow the next section while the tunnel connector connects.

## Configure the tunnel route

1. Return to the tunnel in Cloudflare.
2. Add a published application or public hostname route.
3. Enter the values in the table below.
4. Save the route.

| Setting | Value |
| --- | --- |
| Public hostname | `chat.example.com` |
| Service type | `HTTP` |
| URL | `fluxer:8080` |
| Path | Empty, so every application path reaches Fluxer |

Use the same hostname as **Instance domain** in Unraid. The **Cloudflare Tunnel route** box on **Settings > Fluxer** shows these values. The connector runs in the `fluxer-cloudflared` container next to Fluxer and reaches it inside Docker. Fluxer serves plain HTTP there in tunnel mode. Cloudflare serves HTTPS to the internet. The web app needs no inbound NAS web port, and the plugin publishes none.

Cloudflare creates the tunnel DNS route when you save the published application. Keep WebSockets enabled. Disable Rocket Loader and HTML caching for this hostname. Exclude `/.well-known/fluxer`, `/api/`, `/gateway`, and `/livekit/` from browser challenges or external login screens. Use Fluxer's account authentication. See [Fluxer's Cloudflare Tunnel guide](https://docs.fluxer.com/operator/platforms/cloudflare-tunnel/) and [Fluxer's proxy settings](https://docs.fluxer.com/operator/reverse-proxy/#cloudflare).

## Configure direct voice and video

Create these forwards on the gateway's public WAN interface:

| WAN port | Protocol | Forward address | Forward port |
| --- | --- | --- | --- |
| 7881 | TCP | NAS LAN address, such as `192.168.1.10` | 7881 |
| 7882 | UDP | NAS LAN address, such as `192.168.1.10` | 7882 |

Keep the external and internal port numbers the same. The plugin publishes these two ports on the saved NAS LAN address only. This deployment sends call media directly to LiveKit inside the Fluxer container. Cloudflare Tunnel carries the web app and signaling.

If another router sits upstream, it may also need these forwards. Carrier-grade NAT can prevent direct access without a public address from the ISP. See [UniFi port forwarding](https://help.ui.com/hc/en-us/articles/235723207-UniFi-Gateway-Port-Forwarding) and [LiveKit's ports](https://docs.livekit.io/transport/self-hosting/ports-firewall/).

An outbound VPN can change the address that LiveKit announces. Read the [VPN guide](manual-deployment.md#vpn-routing-and-certificates) before testing calls on that route. LAN callers also depend on the gateway's NAT loopback support.

## Create the first administrator

1. Wait until the status box shows `fluxer: Up ... (healthy)` and the public hostname loads over HTTPS.
2. Select **Show setup token** on **Settings > Fluxer**. Fluxer must run for this. The plugin asks Fluxer for the token with `fluxerd setup-token`.
3. Select **Open Fluxer**.
4. Enter the setup token in Fluxer's setup wizard.
5. Complete the instance setup and create the first administrator account.

After the first admin account exists, **Show setup token** says "The admin account exists, so the setup token no longer works. Sign in with that account." A moved instance and a restored backup already have an admin account.

Enter the new account password directly in Fluxer. Keep the setup token private. A username sign-in method can avoid the need for an email server. Self-hosting requires no Operator Pass license key. See [Fluxer's self-hosting guide](https://fluxer.com/selfhost).

Test text chat with a second account. Test voice and video from a separate internet connection as well as the LAN.

## Storage and backups

### Files and folders

| Path | What it holds |
| --- | --- |
| `/mnt/user/appdata/fluxer-container` | The Fluxer folder: `compose.yaml`, `.env` with the Compose values, `fluxer.env` with the Fluxer settings, `secrets/cloudflare-tunnel-token`, and the plugin state in `.unraid/` |
| The data folder, such as `/mnt/cache/appdata/fluxer-data` | Fluxer's database, uploads, search index, its passwords and keys in `secrets.env`, and its backups in `backups/` |
| The copy folder, if you set one | Copies of the backups, such as `/mnt/user/backups/fluxer` |

Docker images and container layers use Unraid's Docker storage location, which is separate from appdata. Check that location in **Settings > Docker**. Unraid also stores the plugin manifest and cached package on its boot device. Those plugin files are separate from Fluxer's data.

The status box on **Settings > Fluxer** shows:

- `Fluxer release:` with the installed release, and the bundled release when it differs.
- `Data folder:` with the path, and a note when the folder is on an array disk.
- "A local compose.override.yaml changes the containers." when you added that file. See [Make local changes](#make-local-changes).
- "Restart Fluxer to apply the changed settings." when `fluxer.env` changed after Fluxer started.
- A warning when Docker Auto Update restarts Fluxer. See [Updates and removal](#updates-and-removal).
- The number of backups in the data folder and the time of the newest, and the number of copies in the copy folder.

### Scheduled backups

Fluxer backs itself up. Each backup is one file, such as `fluxer-chat.example.com-20261202-030000.tar.zst`, in the `backups` folder of the data folder. It holds the database, uploads, search index, settings, and the passwords and keys that Fluxer made. The time in the name is UTC.

New installs start with daily backups at 03:00 UTC. Fluxer keeps the 7 newest scheduled backups and deletes older ones. Each backup holds a full copy of the uploads, so the data folder needs room for the number of backups you keep. To change this:

1. Open **Backups** in **Settings > Fluxer**.
2. Choose **Daily**, **Weekly**, or **Off** in **Scheduled backups**.
3. Enter a number from 1 to 365 in **Scheduled backups to keep**.
4. Select **Save backup settings**. Fluxer uses the new schedule after its next restart. Select **Stop Fluxer**, then **Start Fluxer**, to apply it now.

The hour is `FLUXER_BACKUP_HOUR` in `fluxer.env`, from 0 to 23 in UTC. Change it there if 03:00 UTC does not suit you, then restart Fluxer.

Fluxer also backs up its database, passwords, and keys by itself before it starts a newer release on older data. Those backups leave out the uploads. Fluxer keeps the newest 3 of them. Backup retention for classic installs does not apply to these backups.

### Back up now

Select **Back up now** under **Backups**. Fluxer must run. It shows a maintenance page while it copies uploads and the search index, and stays up the rest of the time. The result appears under the button, such as "Backup saved: *file name*." The list marks these backups as "Saved by the plugin".

The plugin keeps its own 3 newest backups. This includes the safety backup that a restore makes first. It deletes older backups that it made itself, and never deletes Fluxer's scheduled backups.

### Copy backups to another folder

A backup in the data folder is lost with that pool. Copy the backups to another disk:

1. Enter a folder in **Copy folder**, such as `/mnt/user/backups/fluxer`. Use a share, a pool, or an array disk. The folder cannot be inside the Fluxer folder or the data folder. A share must already exist.
2. Enter a number from 1 to 365 in **Copies to keep**.
3. Select **Save backup settings**.

The plugin creates a missing copy folder with mode 700. It refuses a folder that other users can change. Run `chmod go-w` on the folder in that case.

Every day, two hours after Fluxer's backup hour, the plugin copies each finished backup that the copy folder does not have yet. With the default hour 3, the copy runs at 05:45 UTC. It then deletes the oldest copies, so that the copy folder keeps the newest copies up to **Copies to keep**. Copies stay after Fluxer deletes the backup from its data folder. The log gets a line for each copied and removed file, such as `Backup copy: Copied` with the file name. Unraid sends an alert when a copy fails. Keep the field empty to turn copies off.

### Restore a backup

**Saved backups** under **Backups** lists every backup in the data folder and in the copy folder, newest first. Each entry shows the time in the time zone of your browser, the size, and **Data folder** or **Copy folder**.

1. During a maintenance window, select **Restore** next to the backup and confirm.
2. Wait for the restore to finish. The status refreshes while it runs.
3. Open Fluxer and test sign-in, message delivery, uploads, and a call.

The restore works like this:

1. If Fluxer runs, Fluxer saves a safety backup of the current data first. If that backup fails, the restore does not start.
2. The plugin stops Fluxer and runs `fluxerd restore` with the selected backup.
3. It starts Fluxer and waits up to 15 minutes until Fluxer is healthy.

The result says "Restored the backup from *time*. Anything posted after it is gone." If the restore fails, the plugin restores the safety backup and starts Fluxer again. The message says which backup runs now. Unraid sends an alert.

A restore keeps the installed Fluxer release. Fluxer restores backups from the same or an earlier release only. To restore a backup from a newer release, upgrade first. See [Fluxer's backup guide](https://docs.fluxer.com/operator/backups/).

A restore from the copy folder also works when the data folder is missing or empty, such as after a lost pool. The plugin then creates the folder for the Fluxer user, and Fluxer fills it from the backup. See [The data folder is refused](troubleshooting.md#the-data-folder-is-refused).

### Keep the Fluxer folder private

Docker runs the files in the Fluxer folder as root. The plugin refuses a Fluxer folder that other users can change:

- The Fluxer folder must be a real folder, not a symbolic link, and it must belong to root. It must not contain symbolic links.
- Every file and folder in it must belong to root. None may be writable by the group or other users.
- `.env`, `fluxer.env`, the `secrets` folder, the `.unraid` folder, and the files in them must not be readable or writable by the group or other users.

**Start Fluxer**, automatic start, upgrades, backups, and restores check these rules. If a check fails, the message shows the command that fixes the permissions. With the default folder, it is:

```bash
cd /mnt/user/appdata/fluxer-container && find . ! -type l -exec chown root:root {} \; -exec chmod go-w {} \; && find . ! -type l \( -path ./.env -o -path ./fluxer.env -o -path ./secrets -o -path './secrets/*' -o -path ./.unraid -o -path './.unraid/*' \) -exec chmod go-rwx {} \;
```

Do not run **Tools > New Permissions** on the `appdata` share. It gives every file and folder in the share to other users. It also changes the owner of a data folder inside `appdata`, and Fluxer can then no longer read its data. If it ran, run the command above, then give the data folder back to Fluxer, such as with `chown -R 65532:65532 /mnt/cache/appdata/fluxer-data && chmod -R go-rwx /mnt/cache/appdata/fluxer-data`. Use your own data folder in the command.

## Logs and alerts

The plugin writes to `/var/log/fluxer-unraid.log`. Only root can read it. Unraid keeps `/var/log` in memory, so a reboot clears the log. Result lines start with the date and time and a label, such as `2026-12-02 03:00:00 Upgrade: Started.` The log receives:

- Start, Stop, and automatic start results, such as `Start: Started.` or `Automatic start: Failed.` with the reason.
- The stop before Unraid stops Docker, such as `Docker stop: Stopping the Fluxer containers within 50 seconds.` and `Docker stop: Stopped the Fluxer containers before Unraid stopped Docker, in 5 seconds.` The plugin also writes these lines to the Unraid syslog. A reboot clears the log, but a syslog server or a copy of the syslog on the flash drive can keep them.
- The steps and results of upgrades, restores, backups, and the move, with the labels `Upgrade:`, `Scheduled upgrade:`, `Restore:`, `Backup:`, `Backup copy:`, `Move:`, `Finish move:`, and `Undo move:`. Each operation writes `Started.`, its steps, and then `Completed.` or `Failed.` with the reason.
- The last 200 lines of the log of the `fluxer` container after a failed upgrade, or after a move that fails while Fluxer starts in the single container. A line such as `Upgrade: The last lines of the log of Fluxer *release* follow.` comes first. Docker deletes that container log when the plugin goes back, and it says why Fluxer did not start.
- The output of Docker Compose and `fluxerd`. The plugin replaces the values of settings whose names contain words such as `SECRET`, `PASSWORD`, `TOKEN`, or `KEY`, and the Cloudflare token, with `[hidden]`. Still check a log excerpt before you share it.
- Classic installs also log backup cleanup, such as `Backup retention: Removed` with the backup name, and certificate warnings, such as `Certificate check:` with the end date.

Settings shows the last Start, Stop, or automatic start result under the buttons. The plugin keeps it in `/var/local/fluxer-unraid/action.json`, and a reboot clears it. Below it, Settings shows the last upgrade, restore, backup, or move step of the single container, such as "Backup, *time*: Backup saved: *file name*." A later Start or Stop hides a completed result. A failed result stays until the next operation.

An upgrade, restore, backup, or move step does not run while another Fluxer operation runs. Settings then shows "Another Fluxer operation is in progress. Wait for it to finish." next to its button, and the log gets a line such as `Upgrade: Refused. Another Fluxer operation is in progress. Wait for it to finish.` Wait, then select the button again.

Unraid sends an alert notification for these failures:

| Subject | Cause |
| --- | --- |
| Fluxer upgrade failed | **Upgrade Fluxer** failed. The alert contains the reason and the release that runs now. |
| Fluxer scheduled upgrade failed | The scheduled upgrade failed. The alert contains the reason. |
| Fluxer backup failed | **Back up now** failed. |
| Fluxer restore failed | A restore failed. The alert says which backup runs now. |
| Fluxer backup copy failed | The daily copy to the copy folder failed. |
| Fluxer move failed, Fluxer finish move failed, Fluxer undo move failed | A step of the move failed. See [When the move fails](moving.md#when-the-move-fails). |
| Fluxer did not start | Automatic start found a move that stopped before it finished. See [When the move was interrupted](moving.md#when-the-move-was-interrupted). |
| Fluxer backup cleanup failed | Classic installs: cleanup could not remove an expired backup. |
| Fluxer certificate expires soon, Fluxer certificate expired | Classic installs: the Traefik certificate expires within 20 days, or has expired. |

A successful operation sends no notification. Settings shows its result.

## Updates and removal

A plugin update replaces the management code. It waits up to 60 seconds for a running Fluxer operation. If the operation still runs, the update fails with "A Fluxer operation is running. Update the plugin after it finishes." The update removes plugin files that the new version no longer ships. It also removes older package archives from the boot device. The plugin supports Unraid 7 only. Unraid refuses to install it on Unraid 8.

A plugin update can bundle a newer Fluxer release. Use **Upgrade Fluxer** or enable automatic upgrades to apply it. See [Upgrade the Fluxer application](#upgrade-the-fluxer-application).

A plugin update can also pin a newer cloudflared image. The next **Start Fluxer** or automatic start uses it. Start downloads the image, sets `CLOUDFLARED_IMAGE` in `.env`, writes `Start: Updated cloudflared to` with the image to the log, and Docker Compose creates `fluxer-cloudflared` again. The tunnel is down for a few seconds while it starts. When the download fails, as at a start without internet access, Fluxer starts with the old image, and the next Start tries again. **Upgrade Fluxer** also installs the new image.

CA Auto Update Applications can install a newer published plugin package when Fluxer is selected for plugin updates. With automatic upgrades on, Fluxer can apply the bundled release at the first 04:00 check after CA installs the package. CA installs a release only after its configured delay. [CA plugin updater](https://github.com/Squidly271/ca.update.applications/blob/master/source/ca.update.applications/usr/local/emhttp/plugins/ca.update.applications/scripts/updateApplications.php#L62-L98)

Keep the Fluxer containers out of CA's **Docker Auto Update**. It has no template for them, so it restarts them on its own schedule, which takes Fluxer offline for a few minutes. In **Settings > Auto Update Applications > Docker Auto Update Settings**, set **Ignore 3rd Party Containers** to **Yes**, or set **Update All Docker Applications** to **No** and leave `fluxer` and `fluxer-cloudflared` off. Versions of the updater from before April 2026 have only the second setting. The status box on **Settings > Fluxer** warns while Docker Auto Update includes Fluxer. The Fluxer image changes only with **Upgrade Fluxer**, and the cloudflared image with **Start Fluxer** after a plugin update. [CA Docker updater](https://github.com/Squidly271/ca.update.applications/blob/master/source/ca.update.applications/usr/local/emhttp/plugins/ca.update.applications/scripts/updateDocker.php)

Plugin removal deletes the plugin files, its daily jobs, and its package archives on the boot device. It keeps the containers, settings, secrets, data, and backups. Stop Fluxer before removing its management plugin. To delete everything, see [Remove Fluxer completely](#remove-fluxer-completely).

To replace the Cloudflare Tunnel token, enter it under **Cloudflare Tunnel token** and select **Save tokens**. Then select **Start Fluxer** to apply it. Start creates the `fluxer-cloudflared` container again with the new token.

### Stop and automatic start

**Start Fluxer** enables automatic start after Docker starts. **Stop Fluxer** disables that behavior. It gives Fluxer 130 seconds to stop.

When the array stops, also for a reboot or a shutdown, Unraid stops only the containers that it made from templates. It then gives Docker 30 seconds before it kills it. So the plugin stops Fluxer just before Unraid stops Docker, as **Stop Fluxer** does, but it keeps automatic start on. It stops `fluxer-cloudflared` first and gives it 5 seconds, then it stops `fluxer`.

After this stop, Docker does not start the Fluxer containers again by itself. Automatic start does, when Docker starts. If Fluxer ran without automatic start, for example after you started the containers yourself, the plugin turns automatic start on, so that Fluxer comes back as before. It leaves automatic start off while **Stop Fluxer** or another action still runs. If a Start check fails when Docker starts, Fluxer stays stopped, and the log says why.

At a reboot or a shutdown, Unraid forces the shutdown when the whole array stop takes longer than the **Shutdown time-out** in **Settings > Disk Settings**, 90 seconds by default. A forced shutdown can leave the array unclean, so the plugin keeps its stop within that time-out. The stop gets what is left of the time-out after the steps before it, such as the stop of VMs, less 40 seconds for the rest of the array stop. It gets at least 15 and at most 140 seconds. With the default time-out, that is about 50 seconds. When the steps before it leave less than 55 seconds, the stop still gets 15 seconds and can pass the time-out. When Docker Compose cannot stop the containers in time, the plugin stops the rest directly and still gives them 10 seconds, so the stop can take about 20 seconds longer. To give Fluxer the full 130 seconds that it asks for, set the time-out to 180 seconds or more, plus the time that your VMs take to stop. A time-out of 0 means no limit. With a UPS, check that its shutdown settings leave enough battery time for the longer time-out. Other array stops, such as one from the **Main** page, have no time limit, and Fluxer gets its full 130 seconds.

If another Fluxer action runs when the array stops, such as an upgrade, a restore, the move, or a backup, the plugin stops Fluxer anyway. An action that needs Fluxer then fails, and its cleanup can start Fluxer again. So the plugin keeps Fluxer stopped until the action ends, within the same time. Retry the action after the array starts.

It is not yet known whether Unraid also runs this stop when you stop Docker in **Settings > Docker**. Until a test confirms it, select **Stop Fluxer** before you stop Docker there, and **Start Fluxer** after you start Docker again.

While the array is stopped, the status says "Start the Unraid array to manage Fluxer. Its settings and data stay on the array." and the setup form is hidden.

### Change settings after setup

**Settings > Fluxer** changes the Cloudflare Tunnel token and the backup settings after setup. Change other settings in the files of `/mnt/user/appdata/fluxer-container` with the Unraid terminal, for example with `nano`.

`fluxer.env` holds the Fluxer settings. The plugin writes `FLUXER_DOMAIN`, `FLUXER_EDGE_MODE`, `FLUXER_LIVEKIT_USE_EXTERNAL_IP`, the three `FLUXER_BACKUP_` settings, and `FLUXER_UPGRADE_COMMAND` when it creates the file. **Save backup settings** replaces the lines of `FLUXER_BACKUP_SCHEDULE` and `FLUXER_BACKUP_KEEP` and keeps every other line. Put values with spaces or special characters in single quotes. Never put passwords or keys that Fluxer made into `fluxer.env`. Fluxer keeps them in `secrets.env` in the data folder. [Fluxer's settings](https://docs.fluxer.com/operator/configuration/)

After you edit `fluxer.env`, select **Start Fluxer**. Docker Compose creates the container again with the new settings, which restarts Fluxer. **Stop Fluxer** followed by **Start Fluxer** works too.

To change the NAS LAN address:

1. Select **Stop Fluxer**.
2. Set `FLUXER_NAS_IP` in `/mnt/user/appdata/fluxer-container/.env` to the new address. Upgrades keep this value.
3. Change the router forwards for TCP 7881 and UDP 7882 to the new address.
4. Select **Start Fluxer**. Start refuses an address that the NAS does not have.

Clients and links use the instance domain. Change it only before other people use the instance, unless Fluxer's operator documentation covers the change. To change it:

1. Select **Stop Fluxer**.
2. Set `FLUXER_DOMAIN` in `fluxer.env` to the new lowercase hostname.
3. In Cloudflare, change the tunnel's public hostname to the new hostname.
4. Select **Start Fluxer**.

Settings has no field to move the data folder later. To move it, select **Stop Fluxer**, copy the folder with its owner and permissions, such as with `cp -a /mnt/cache/appdata/fluxer-data /mnt/nand/appdata/fluxer-data`, set `FLUXER_DATA_FOLDER` in `.env` to the new path, and select **Start Fluxer**. The new folder must follow the rules in [Choose the data folder](#choose-the-data-folder). Delete the old folder after you check Fluxer.

### Make local changes

Put your own Compose changes in `compose.override.yaml` next to `compose.yaml` in `/mnt/user/appdata/fluxer-container`. Docker Compose merges that file by itself. The status box then says "A local compose.override.yaml changes the containers." The override must not change where the data folder is mounted. Start refuses an override that mounts another folder at `/var/lib/fluxer`. [Compose merge rules](https://docs.docker.com/reference/compose-file/merge/)

Do not edit `compose.yaml`. When a plugin update brings a new `compose.yaml`, **Start Fluxer** and upgrades install it and write a line about it to the log. The plugin keeps the SHA256 of the file that it wrote in `.unraid/compose.yaml.sha256`. If you changed the file, they keep your copy as `compose.yaml.replaced`. The plugin also manages `.env`. Change only `FLUXER_NAS_IP` and `FLUXER_DATA_FOLDER` there. Upgrades keep these two values, and **Start Fluxer** sets `CLOUDFLARED_IMAGE` to the bundled image.

Put Fluxer settings in `fluxer.env`, as in [Change settings after setup](#change-settings-after-setup).

### Remove Fluxer completely

Plugin removal alone keeps all Fluxer data. To remove everything:

1. Select **Stop Fluxer**.
2. In the Unraid terminal, remove the containers and their network:

   ```bash
   cd /mnt/user/appdata/fluxer-container && docker compose down
   ```

   This command keeps the files in the Fluxer folder and the data folder.
3. Remove the plugin in **Plugins**.
4. Delete the Fluxer folder, the data folder, and the copy folder. They contain the Cloudflare token, the data, the passwords and keys, and the backups. Use your own folders in the command:

   ```bash
   rm -rf /mnt/user/appdata/fluxer-container /mnt/cache/appdata/fluxer-data /mnt/user/backups/fluxer
   ```

5. Delete the tunnel in Cloudflare. Remove the router forwards for TCP 7881 and UDP 7882.

Docker keeps the downloaded images. List them with `docker image ls` and remove them with `docker image rm` if you need the space. A reboot clears `/var/log/fluxer-unraid.log` and `/var/local/fluxer-unraid`.

## Upgrade the Fluxer application

New installs use Fluxer `2026.1201.184727`. A plugin update can bundle a newer release. **Fluxer release** in **Settings > Fluxer** then shows the **Installed Fluxer release** and the **Bundled Fluxer release**, and says "Select Upgrade Fluxer to install Fluxer *release*."

1. During a maintenance window, select **Upgrade Fluxer** and confirm the release.
2. Monitor progress on the Settings page. Fluxer keeps running while the plugin downloads the new images. Fluxer is then offline for a few minutes while the new release starts.
3. After the upgrade finishes, check that the status shows `fluxer: Up ... (healthy)`.
4. Open Fluxer and test sign-in, message delivery, uploads, and a call.

The checks of **Start Fluxer** must pass. Fluxer backs up its database, passwords, and keys in the data folder before it starts a newer release on older data, and it does not start without room for that backup. So the data folder needs 2 GiB of free space plus about 2.2 times the size of the database, which is the `postgres` folder in the data folder. When space is short, the upgrade stops before it changes anything, with "The data folder needs at least *N* GiB of free space for the upgrade. Only *M* GiB is free. Free up space, then retry." The upgrade keeps the current `.env` as `.env.previous`, writes the new release into `.env`, and starts the new release. The plugin waits up to 20 minutes until Fluxer is healthy. After a successful upgrade, it removes the previous Fluxer image.

If the new release does not become healthy, the plugin goes back to the previous release and waits up to 10 minutes. If the previous release cannot start on the upgraded database, the plugin restores the backup that Fluxer made before the upgrade. The message says which release runs now and whether the database was restored, such as "Fluxer *release* runs again. The database was not restored." Unraid sends an alert. Read the `Upgrade:` lines in `/var/log/fluxer-unraid.log`, correct the cause, and select **Upgrade Fluxer** again. Those lines hold the last 200 lines of the log of the new release, which say why it did not start.

An upgrade never goes back to an older release. A restore keeps the installed release. See [Fluxer's upgrade guide](https://docs.fluxer.com/operator/upgrades/).

### Enable automatic upgrades

Automatic upgrades are off by default.

1. Open **Automatic upgrades** in **Settings > Fluxer**.
2. Select **Enable automatic upgrades**.
3. Select **Save automatic upgrades**.

The plugin checks daily at 04:00 in the NAS time zone. It checks the Fluxer release bundled with the installed plugin package. If CA Auto Update Applications installs a package with a newer release, Fluxer can apply it at the next scheduled check.

For the single container, the job upgrades only while Fluxer runs, the bundled release is newer than the installed one, and the checks of **Start Fluxer** pass. It works like **Upgrade Fluxer**, with the same rollback. Each skip writes `Scheduled upgrade: Skipped` with the release and reason to `/var/log/fluxer-unraid.log`, such as "Fluxer is stopped." With automatic upgrades off, the job writes nothing.

**Last attempted release:** shows the target of the last scheduled or failed upgrade. The job records it before it starts and does not retry that release, even after a failed **Upgrade Fluxer**. Correct the reported error, then select **Upgrade Fluxer** to retry. Unraid sends an alert when a scheduled upgrade fails.

The move copies the setting of a classic install to the single container. For classic installs, see [Automatic upgrades for a classic install](#automatic-upgrades-for-a-classic-install).

## Classic installs

The sections below apply only to classic installs: the old set of containers in `/mnt/user/appdata/fluxer` that earlier plugin versions set up. Fluxer `2026.1124.80040` is the last release of that layout. Upstream no longer updates it, security fixes included. Upgrade a classic install to `2026.1124.80040`, then [move it to the single container](moving.md).

Settings shows the classic sections while a classic install is active: the HTTPS tunnel route, **Cloudflare tokens** with the DNS and tunnel token, **Application upgrade**, **Automatic upgrades**, **Restore from backup**, **Backup retention**, **Show setup token**, and **Move to the single container**. Settings no longer sets up new classic installs.

### Classic HTTPS tunnel route

A classic install uses Traefik and a certificate from Let's Encrypt. Its tunnel route is:

| Setting | Value |
| --- | --- |
| Public hostname | `chat.example.com` |
| Service URL | `https://traefik:443` |
| Path | Empty, so every application path reaches Fluxer |
| Origin Server Name | `chat.example.com` |
| HTTP Host Header | Optional. Leave it empty, or use `chat.example.com` |
| No TLS Verify / Disable TLS certificate verification | Off |

Traefik gets the origin certificate through a DNS challenge with the Cloudflare DNS API token. That token needs **Zone DNS Edit** and **Zone Read** for your domain only. Keep origin certificate verification enabled. See [Cloudflare origin parameters](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) and [Lego's Cloudflare permissions](https://go-acme.github.io/lego/dns/cloudflare/).

To replace a Cloudflare token, use **Save tokens** on **Settings > Fluxer**. Empty fields keep their saved values. Select **Start Fluxer** to apply a token change. **Show setup token** reads `FLUXER_SETUP_TOKEN` from `/mnt/user/appdata/fluxer/.env`.

### Classic storage and backups

The project path is `/mnt/user/appdata/fluxer`. Unraid maps this user-share path to the pool selected for `appdata`. All eight Fluxer volumes use bind mounts under the project's `data` folder. Traefik stores certificates there too.

The status box shows the Docker status of each service. It also shows where the data folder is stored:

- `Data folder:` shows the path. For a `/mnt/user` path, it also names each pool or disk that holds part of the folder.
- A warning names any array disk that holds Fluxer data. Keep the `appdata` share on a pool. Array disks are slower and can pause while they spin up.
- A note says when Fluxer reads its data through the `/mnt/user` share file system. See [Use the pool directly](#use-the-pool-directly).
- A warning says when Docker Auto Update restarts the Fluxer containers.
- One line shows the certificate for your domain and its end date.

To make a consistent backup by hand:

1. Select **Stop Fluxer**.
2. Back up the complete `/mnt/user/appdata/fluxer` folder, including `.env`, `secrets/`, certificates, and data.
3. Select **Start Fluxer** after the backup completes.

Keep the database and its matching application keys together for restoration. A plugin archive is not an application-data backup.

#### Use the pool directly

Fluxer advises against running its database through `/mnt/user`, the Unraid share file system. Each database write then passes through that layer, which slows chat. Unraid skips the layer for an exclusive share. A share is exclusive when its primary storage is a pool, its secondary storage is **None**, and all of its folders are on that pool. This applies to the whole `appdata` share, not only to Fluxer. The project path stays `/mnt/user/appdata/fluxer`, and Unraid links `/mnt/user/appdata` to the folder on the pool. The move to the single container also solves this, because you choose a data folder on the pool itself.

1. Select **Stop Fluxer**. In **Docker**, stop the other containers that use `appdata`.
2. Check where `appdata` is stored. In the Unraid terminal, run `ls -d /mnt/*/appdata`. Apart from `/mnt/user` and `/mnt/user0`, it must list only the pool, such as `/mnt/nand/appdata`.
3. If it lists array disks or other pools, open **Shares > appdata**. Set **Secondary storage** to the array or that pool, and set the mover action to move files to the primary pool. Run the mover in **Main** and wait until it finishes. Check again, and remove empty `appdata` folders that remain on other disks or pools.
4. In **Shares > appdata**, set **Primary storage** to the pool and **Secondary storage** to **None**. Turn off NFS export for the share. Select **Apply**.
5. Stop the array in **Main**. In **Settings > Global Share Settings**, set **Permit exclusive shares** to **Yes**, and select **Apply**.
6. Start the array. The **Shares** page marks `appdata` as exclusive. If it does not, repeat steps 2 to 4.
7. Start the other containers. Select **Start Fluxer**, then **Refresh status**. `Data folder:` shows the pool path, such as `/mnt/nand/appdata/fluxer/data`, and the note about `/mnt/user` is gone.

Other containers that use `appdata` also skip the layer. Application keys, data, and backups stay in place.

#### Keep the project folder private

Docker runs the project files as root. The plugin refuses to use a project folder that other users can change:

- The project folder must be a real folder, not a symbolic link, and it must belong to root.
- Outside `data/`, every file and folder must belong to root. None may be writable by the group or other users.
- Outside `data/`, the project must not contain symbolic links. A linked `data/` folder is refused too. The plugin does not check the folders inside `data/`, because the containers own them.
- `.env`, the `secrets/` folder, and the token files in it must not be readable or writable by the group or other users.

**Start Fluxer**, automatic start, the guided upgrade, and the move check these rules. The scheduled upgrade skips a project that fails them. Settings does not offer **Upgrade Fluxer** while the project fails them. **Stop Fluxer**, status, **Restore backup**, and **Save tokens** do not check them.

Users and containers that can change the `appdata` share can also replace the whole project folder. Start and the upgrade use the folder that they checked. If the folder is moved or replaced while they run, they stop with "The Fluxer project folder was moved or replaced during this operation." Give write access to `/mnt/user/appdata` only to users and containers that you trust.

Do not run **Tools > New Permissions** on the `appdata` share. It gives every file and folder in the share to other users. Fluxer then stops at the next start or upgrade. If it ran, run this command in the Unraid terminal:

```bash
cd /mnt/user/appdata/fluxer && find . -path './data/*' -prune -o ! -type l -exec chown root:root {} \; -exec chmod go-w {} \; && find .env secrets ! -type l -exec chmod go-rwx {} \; && find data/traefik-acme -maxdepth 1 ! -type l -exec chown root:root {} \; -exec chmod u=rwX,go= {} \;
```

The command skips symbolic links, so it changes nothing outside the project. The last part makes the Traefik certificate file `acme.json` private again. Traefik ignores that file while other users can read it, and the hostname then returns 502. New Permissions also changes the folders that the containers own in `data/`. After **Start Fluxer**, check the status box. Read the log of any service that does not become healthy, starting with `traefik`. New Permissions changes the backups and settings files in `fluxer-upgrades` too. See [Upgrade, restore, or backup problems](troubleshooting.md#upgrade-restore-or-backup-problems).

New classic projects use mode 755 for the `certs`, `ca`, `caddy.d`, and `caddy.d/sites` folders, so the containers can read them. Projects from earlier plugin versions can use mode 700. Before you add a custom CA, a certificate, or a Caddy snippet to such a project, run `chmod 755 certs ca caddy.d caddy.d/sites` in the project folder. Keep private key files in `certs/` at mode 600.

#### Classic logs and the certificate check

Classic upgrades and restores write dated lines to `/var/log/fluxer-unraid.log`, such as `Upgrade: Started. Upgrading Fluxer 2026.1114.195738 to 2026.1124.80040.`, then `Upgrade: Completed.` or `Upgrade: Failed.` with the reason. Restores use the label `Restore:` in the same way. The log also receives their Docker Compose output, with secret values from `.env` and the token files replaced by `[hidden]`. Scheduled classic upgrades write `Scheduled upgrade: Starting the upgrade to` the release, and then `Scheduled upgrade: Completed the upgrade to` the release or `Scheduled upgrade: Failed.` with the reason.

The plugin checks the certificate daily at 04:30 in the NAS time zone while a classic install should run. **Stop Fluxer** turns this check off until the next start. Let's Encrypt no longer sends expiry emails, so the alert replaces them. Read the `traefik` container log when it appears.

**Start Fluxer** also replaces a managed `compose.ingress.yml` from an earlier plugin version with the bundled file. It then recreates the Traefik and Cloudflare Tunnel containers. **Upgrade Fluxer** stays unavailable until Start has done this. Application keys and data stay unchanged. Automatic start after a reboot does the same. The plugin does not support custom changes to `compose.ingress.yml`. A changed file stops **Start Fluxer** and automatic start until you replace it with the bundled copy. See [the ingress message](troubleshooting.md#start-reports-local-ingress-changes).

Keep the classic containers out of CA's **Docker Auto Update**, too. It stops and starts every selected container one by one in name order and ignores the order that Compose uses. Services then start before the database they need. Leave the `fluxer-` containers off. **Stop Fluxer** gives each classic container 60 seconds to stop.

### Change classic settings after setup

**Settings > Fluxer** changes only the Cloudflare tokens of a classic install. Change other settings in `/mnt/user/appdata/fluxer/.env` with the Unraid terminal, for example with `nano`. Values can use single quotes, double quotes, or no quotes. If a setting appears twice, the last line counts.

To change the NAS LAN address:

1. Select **Stop Fluxer**.
2. Set `FLUXER_NAS_IP` in `.env` to the new address.
3. Change the router forwards for TCP 7881 and UDP 7882 to the new address.
4. Select **Start Fluxer**. Start refuses an address that the NAS does not have.

Backups made before the change keep the old address. **Restore backup** lists them as unavailable. See [manual restore](manual-deployment.md#restore-a-backup-by-hand).

To change the certificate email, set `FLUXER_ACME_EMAIL` in `.env`. Then select **Start Fluxer**.

To change the domain:

1. Select **Stop Fluxer**.
2. Set `FLUXER_DOMAIN` in `.env` to the new lowercase hostname.
3. In Cloudflare, change the tunnel's public hostname and **Origin Server Name** to the new hostname. The DNS API token must cover the new domain.
4. Select **Start Fluxer**. Start recreates Traefik with the new hostname, and Traefik requests a certificate for it.

### Remove a classic install completely

Plugin removal alone keeps all Fluxer data. To remove everything:

1. Select **Stop Fluxer**.
2. In the Unraid terminal, remove the containers, networks, and volume entries:

   ```bash
   cd /mnt/user/appdata/fluxer && docker compose down --volumes
   ```

   This command keeps the files in the project folder.
3. Remove the plugin in **Plugins**.
4. Delete the project folder and the backup folder. Both contain application keys, Cloudflare tokens, and data:

   ```bash
   rm -rf /mnt/user/appdata/fluxer /mnt/user/appdata/fluxer-upgrades
   ```

5. Delete the tunnel and the DNS API token in Cloudflare. Remove the router forwards for TCP 7881 and UDP 7882.

### Upgrade a classic install

The guided upgrade supports `2026.1102.205049` and `2026.1114.195738` to `2026.1124.80040` with the managed Compose files and default data location. If you changed a managed file, added a Compose override, or changed the data path, use the manual procedure. [Manual deployment](manual-deployment.md#storage-and-updates)

Keep a separate backup on another disk before the upgrade. The plugin also needs space for its local copy and for the new container images.

Before Fluxer stops, the plugin checks the free space for the local copy. It needs the size of the project plus 10%, and at least 2 GiB more. For a `/mnt/user` path, it checks each pool or disk that holds `appdata/fluxer-upgrades` and uses the lowest free space. To measure the project, the plugin reads every file, so this check can take a while with many uploads.

The guided upgrade is unavailable when the bundled release adds settings that the project's `.env` does not have. Settings then names those settings. Use the [manual upgrade guide](manual-deployment.md#storage-and-updates) for that release.

It is also unavailable until **Start Fluxer** has installed the bundled ingress file and applied saved Cloudflare tokens. Settings then says "Select Start Fluxer to update the managed ingress file before you upgrade." or "Select Start Fluxer to apply the saved Cloudflare tokens before you upgrade." Select **Start Fluxer**, wait for it to finish, then upgrade. A project folder that fails the [privacy rules](#keep-the-project-folder-private) also makes it unavailable.

1. In **Settings > Fluxer**, compare **Installed Fluxer release** with **Bundled Fluxer release** under **Application upgrade**.
2. During a maintenance window, select **Upgrade Fluxer** and confirm the target release.
3. Monitor progress on the Settings page. The plugin checks the new Compose configuration, downloads the images, and checks the free space before it stops the services. Fluxer can stay offline for about 10 minutes while the new release passes its health checks.
4. After the upgrade finishes, check the service status. Services with health checks should report healthy. The `seaweedfs-init` service exits after success.
5. Open Fluxer and test sign-in, message delivery, uploads, and a call.

After stopping the services, the plugin saves a complete copy of the project under `/mnt/user/appdata/fluxer-upgrades`. **Deployment backup** shows the path once the copy is complete. Only root can access the backup. It includes the database, uploads, application keys, Cloudflare tokens, and certificates.

The new release starts after the backup completes. The plugin waits up to 600 seconds for the container health checks. After a successful upgrade, it removes the images that only the previous release used. A later restore of an older backup downloads them again.

If an upgrade stops before it replaces the project files, the project still holds the original release. This includes a failed or interrupted backup copy. **Start Fluxer** and automatic start work again. If Fluxer had already stopped, the status ends with "Select Start Fluxer to resume the original release." After a power loss or crash, it says "The upgrade was interrupted before it replaced the project files. Select Start Fluxer to resume the original release, or retry the upgrade."

If the upgrade fails after it changed the project files, Settings asks for recovery and blocks **Start Fluxer**. Use **Restore backup** with the backup from that upgrade. See the [recovery guide](manual-deployment.md#recover-from-an-upgrade).

The next upgrade or restore deletes the temporary folders that an interrupted run left under `fluxer-upgrades`. It never deletes a complete backup or a preserved project.

#### Automatic upgrades for a classic install

The scheduled job uses the same checks and local backup as **Upgrade Fluxer**. It stops Fluxer while it copies the project and applies the new release.

The job skips a day without using its attempt when Fluxer is not ready for an upgrade. For example, Fluxer is stopped, recovery is pending, a service is not running, the project fails a check, or saved tokens are not yet applied. It also skips a project whose managed ingress file **Start Fluxer** has not yet updated. Each skip writes `Scheduled upgrade: Skipped` with the release and reason to `/var/log/fluxer-unraid.log`. When another Fluxer operation runs at that time, the line is `Scheduled upgrade: Skipped. Another Fluxer operation is in progress.` without the release.

A classic restore turns automatic upgrades off. Enable them again after you check the restored instance.

### Restore an upgrade backup

Use **Restore backup** in **Settings > Fluxer** for complete backups the plugin created with the default project and data layout. Use the manual procedure for a custom layout, external storage, or a backup kept elsewhere. [Manual recovery](manual-deployment.md#recover-from-an-upgrade)

The restore copies the selected backup before Fluxer stops. It needs free space for the size of the backup plus 10%, and at least 2 GiB more. The free space check works like the upgrade check. Allow space for the container images too.

1. Under **Restore from backup**, select a **Backup** by its Fluxer release and time. The list shows times in the time zone of your browser. Point at an entry to see the UTC time.
2. During a maintenance window, select **Restore backup** and confirm your selection.
3. Wait for the restore to finish. The plugin copies and checks the backup and downloads images before it stops Fluxer. It starts the restored release and waits up to 600 seconds for container health checks.
4. Check the installed release and open Fluxer. Test sign-in, message delivery, uploads, and a call.

The restore turns automatic upgrades off before it replaces the project. After you check the restored instance, enable automatic upgrades again if you want future scheduled updates.

The restored project uses the ingress file from the backup. The next **Start Fluxer** replaces it with the bundled file. The restore card shows the result until a later **Start Fluxer** or **Stop Fluxer** finishes.

The list shows each backup that the plugin can read, including the backup that a move to the single container made. Some backups cannot be selected:

- A backup whose saved LAN address is not on this NAS shows "This backup uses the LAN address *address*. This NAS does not have that address. Use the manual restore guide." The plugin never changes the restored settings. See [manual restore](manual-deployment.md#restore-a-backup-by-hand).
- If no backup can start on this NAS, the card says "No backup can start on this NAS. The list shows the reason for each backup."
- If the project folder or the `fluxer-upgrades` folder is a separate file system, such as a ZFS dataset, the restore cannot move it. Use the [manual restore](manual-deployment.md#restore-a-backup-by-hand) steps.
- Backups need safe permissions. See [Upgrade, restore, or backup problems](troubleshooting.md#upgrade-restore-or-backup-problems).

#### Preserved projects

If the current project exists, the restore moves it to a private `displaced-XXXXXX/project` folder under `/mnt/user/appdata/fluxer-upgrades`. **Preserved projects** lists every such folder with its time and origin:

| Origin | Meaning |
| --- | --- |
| In use before the restore of *backup* | The live project before a normal restore. It holds data written after the backup. |
| Failed restore of *backup*, replaced by the restore of *backup* | A restore that failed after it changed the project. |
| Failed upgrade, replaced by the restore of *backup* | An upgrade that failed after it changed the project. |
| Project that needed recovery, replaced by the restore of *backup* | A project that an earlier plugin version marked for recovery. |
| Moved aside by an earlier restore | A folder from an earlier plugin version without a record. |

Each folder holds its record in `.fluxer-preserved.json`. Fluxer never deletes these folders. The restored instance contains only the data from the selected backup. Messages, uploads, and settings changes made after that time stay in the preserved project. Delete a folder yourself when you no longer need its data.

#### When a restore fails

If the restore stops before it changes the project, the original project stays in place. **Start Fluxer** works again. If Fluxer had already stopped, the status ends with "Select Start Fluxer to resume the original project." After a power loss or crash, it says "The restore was interrupted before it changed the project. Select Start Fluxer to resume the original project, or retry the restore."

A restore that you start while an earlier upgrade or restore needs recovery leaves that recovery in place when it stops early. Retry the restore with a complete backup.

If the restore fails after it changed the project, Settings asks for recovery and blocks **Start Fluxer**. The status ends with "Check the preserved project and retry with a complete backup." Correct the reported error. Select **Restore backup** again with the same or another backup. The **Application upgrade** card then says "A restore needs recovery. See Restore from backup."

If the status adds "Some Fluxer containers may still run. Stop them in the Docker tab.", stop those containers before you retry. If a restore is unavailable, use the [recovery guide](manual-deployment.md#recover-from-an-upgrade).

### Set a backup retention period

1. Open **Backup retention** in **Settings > Fluxer**.
2. Enter a number from 0 to 3650 in **Retention period (days)**.
3. Select **Save retention**.

The default is 30 days. This default also applies to installs that never saved a retention setting. Enter 0 to keep every backup. Unraid checks for expired backups daily at 04:15 in the NAS time zone. Saving the setting schedules no immediate deletion.

Cleanup only considers backups this version or a later version of the plugin marks complete. It always keeps the most recent backup, even when a wrong NAS clock makes it look older. It also keeps legacy backups, incomplete copies, and projects preserved by a restore. Cleanup keeps running after a move to the single container, so the backup that the move made stays as the most recent one.

Cleanup skips that day's run while another Fluxer operation runs or an upgrade or restore needs recovery. It also skips the run when the backup folder has unsafe permissions, or when a backup has a creation time more than one day in the future. Check the NAS clock in that case. Cleanup writes each removed backup and each skipped run to `/var/log/fluxer-unraid.log`. If it cannot remove an expired backup, Unraid sends an alert.

#### Free backup space

Each backup is a full copy of the project and its data, about the size of `/mnt/user/appdata/fluxer`. With a retention period of 0, the plugin keeps every backup. Backups and preserved projects share the `appdata` pool with other containers.

To free space by hand:

- Set a retention period, or delete an old `backup-XXXXXX` folder under `/mnt/user/appdata/fluxer-upgrades`. Keep the newest backup.
- After you check a restored instance, delete the `displaced-XXXXXX` folder that holds the project you no longer need.
- Delete nothing while `/mnt/user/appdata/fluxer-upgrades/pending` exists. That file means an upgrade or restore needs recovery.

For example, `rm -rf /mnt/user/appdata/fluxer-upgrades/backup-AbC123` deletes one backup. The next upgrade or restore deletes leftover temporary folders by itself.
