# Install Fluxer through Unraid

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[Documentation](README.md) · [Troubleshooting](troubleshooting.md) · [Manual deployment](manual-deployment.md)

This guide uses the native Unraid interface. The plugin supports Unraid 7 only. It runs the official Fluxer bundle with Cloudflare Tunnel, Traefik, and direct call ports.

## Before installation

1. Start the Unraid array and Docker service.
2. Install **Compose Manager Plus** from **Apps**.
3. Choose a hostname in a domain that Cloudflare manages, such as `chat.example.com`.
4. Check the storage pool for the `appdata` and Docker system shares.
5. Confirm that your gateway has a public WAN address for direct calls.

Use Docker Engine 25 or newer and Compose 2.24.4 or newer. Allow at least 2 CPU cores, 4 GB of memory, and 20 GB of free space. See [Fluxer's requirements](https://fluxer.com/selfhost).

Use the NAS LAN address throughout the guide. `192.168.1.10` is an example. Use your own hostname, email address, and LAN address in the forms.

## Create the Cloudflare credentials

The deployment uses two separate credentials:

| Credential | Purpose |
| --- | --- |
| Tunnel connector token | Connect the NAS to one Cloudflare Tunnel |
| DNS API token | Create certificate challenge records for your selected domain |

### Tunnel connector token

1. Open Cloudflare's **Networking > Tunnels** page or the corresponding Zero Trust tunnel page.
2. Create a cloudflared tunnel with a descriptive name, such as `fluxer`.
3. Select the Docker connector instructions.
4. Copy the token from the connector command.

Keep this page open. Some Cloudflare setup screens require the connector to connect before they allow hostname configuration. The plugin starts the connector when you select **Start Fluxer**. You can paste the whole connector command into the plugin. The plugin keeps only the token.

See [Cloudflare's tunnel guide](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/).

### DNS API token

Create a separate custom API token with these permissions:

| Resource | Permission |
| --- | --- |
| Your selected domain only | Zone DNS Edit, sometimes shown as DNS Write |
| Your selected domain only | Zone Read |

Limit the token to that domain. The certificate flow needs no broader account permissions. See [Cloudflare token creation](https://developers.cloudflare.com/fundamentals/api/get-started/create-token/) and [Lego's Cloudflare permissions](https://go-acme.github.io/lego/dns/cloudflare/).

Choose an expiration policy that supports unattended certificate renewal. If you use an expiry date, replace the token before it expires. Save the token securely when Cloudflare shows it. Cloudflare may show it only once.

## Install and configure the plugin

1. Open **Plugins > Install Plugin**.
2. Enter this URL and select **Install**:

   ```text
   https://github.com/mvandenbulcke/fluxer-unraid/releases/latest/download/fluxer.plg
   ```

3. Open **Settings > Fluxer**.
4. Fill the fields below and select **Save setup**.
5. Select **Start Fluxer**.

| Field | Example or value |
| --- | --- |
| Instance domain | `chat.example.com`, without a scheme or path |
| Certificate email | Your email address for the certificate account |
| NAS LAN address | The NAS address, such as `192.168.1.10` |
| Cloudflare DNS token | The domain-scoped DNS API token |
| Cloudflare Tunnel token | The tunnel connector token |

The plugin changes the domain to lowercase. An error names the field to correct, such as the Cloudflare Tunnel token. After a successful save, the page says: "Setup saved. Select Start Fluxer, then add the public hostname shown under Cloudflare Tunnel route."

The certificate email goes to Let's Encrypt. The plugin saves the application keys and tokens under `/mnt/user/appdata/fluxer`. It preserves existing application keys. The project folder must stay private. See [Keep the project folder private](#keep-the-project-folder-private).

The first image download can take several minutes. A line under the **Start Fluxer** button shows the result, such as "Start, *time*: Fluxer start completed." A failed result is red and names the log file. Settings checks the project before it starts Fluxer. If the check fails, the reason appears in red next to the buttons and the line shows no older result. Start did not run, so the log has no entry for it. The status box shows the Docker status of each service. After a start, the page refreshes the status every 10 seconds for up to 5 minutes while a service is still starting. If the start does not finish within 45 minutes, the plugin stops it. Check the network connection, then select **Start Fluxer** again.

Follow the next section while the tunnel connector connects.

## Configure the HTTPS tunnel route

1. Return to the tunnel in Cloudflare.
2. Add a published application or public hostname route.
3. Enter the values in the table below.
4. Save the route.

| Setting | Value |
| --- | --- |
| Public hostname | `chat.example.com` |
| Service URL | `https://traefik:443` |
| Path | Empty, so every application path reaches Fluxer |
| Origin Server Name | `chat.example.com` |
| HTTP Host Header | Optional. Leave it empty, or use `chat.example.com` |
| No TLS Verify / Disable TLS certificate verification | Off |

Use the same hostname as **Instance domain** in Unraid. The **Cloudflare Tunnel route** box on **Settings > Fluxer** shows the main values. Cloudflare passes the public hostname to Traefik when **HTTP Host Header** is empty. Cloudflare creates the tunnel DNS route when you save the published application. The connector reaches Traefik inside the Docker network. The web app needs no inbound NAS web port.

Keep origin certificate verification enabled. Traefik gets the origin certificate through a DNS challenge. See [Cloudflare origin parameters](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/).

Keep WebSockets enabled. Disable Rocket Loader and HTML caching for this hostname. Exclude `/.well-known/fluxer`, `/api/`, `/gateway`, and `/livekit/` from browser challenges or external login screens. Use Fluxer's account authentication. See [Fluxer's proxy settings](https://docs.fluxer.com/operator/reverse-proxy/#cloudflare).

## Configure direct voice and video

Create these forwards on the gateway's public WAN interface:

| WAN port | Protocol | Forward address | Forward port |
| --- | --- | --- | --- |
| 7881 | TCP | NAS LAN address, such as `192.168.1.10` | 7881 |
| 7882 | UDP | NAS LAN address, such as `192.168.1.10` | 7882 |

Keep the external and internal port numbers the same. This deployment sends call media directly to LiveKit. Traefik and Cloudflare Tunnel carry the web app and signaling.

If another router sits upstream, it may also need these forwards. Carrier-grade NAT can prevent direct access without a public address from the ISP. See [UniFi port forwarding](https://help.ui.com/hc/en-us/articles/235723207-UniFi-Gateway-Port-Forwarding) and [LiveKit's ports](https://docs.livekit.io/transport/self-hosting/ports-firewall/).

An outbound VPN can change the address that LiveKit announces. Read the [VPN guide](manual-deployment.md#vpn-routing-and-certificates) before testing calls on that route. LAN callers also depend on the gateway's NAT loopback support.

## Create the first administrator

1. Wait for the public hostname to load over HTTPS.
2. Select **Show setup token** on **Settings > Fluxer**.
3. Select **Open Fluxer**.
4. Enter the setup token in Fluxer's setup wizard.
5. Complete the instance setup and create the first administrator account.

Enter the new account password directly in Fluxer. Keep the setup token private. A username sign-in method can avoid the need for an email server. Self-hosting requires no Operator Pass license key. See [Fluxer's self-hosting guide](https://fluxer.com/selfhost).

Test text chat with a second account. Test voice and video from a separate internet connection as well as the LAN.

## Storage and backups

The default project path is `/mnt/user/appdata/fluxer`. Unraid maps this user-share path to the pool selected for `appdata`. The pool can be an SSD or NVMe pool named `nand`, `cache`, or another name. An exclusive `appdata` share also works.

For example, a pool named `nand` can store the project at `/mnt/nand/appdata/fluxer`. Check **Shares > appdata** for its primary and secondary storage settings. For an existing share, check its current data location before changing pools.

All eight Fluxer volumes use bind mounts under the project's data folder. Traefik stores certificates there too. Docker images and container layers use Unraid's Docker storage location, which is separate from appdata. Check that location in **Settings > Docker** and check the pool for its share.

The status box on **Settings > Fluxer** shows where the data folder is stored:

- `Data folder:` shows the path. For a `/mnt/user` path, it also names each pool or disk that holds part of the folder.
- A warning names any array disk that holds Fluxer data. Keep the `appdata` share on a pool. Array disks are slower and can pause while they spin up.
- A note says when Fluxer reads its data through the `/mnt/user` share file system. See [Use the pool directly](#use-the-pool-directly).
- A warning says when Docker Auto Update restarts the Fluxer containers. See [Updates and removal](#updates-and-removal).
- One line shows the certificate for your domain and its end date.

Unraid also stores the plugin manifest and cached package on its boot device. Those plugin files are separate from Fluxer's application data.

To make a consistent backup:

1. Select **Stop Fluxer**.
2. Back up the complete `/mnt/user/appdata/fluxer` folder, including `.env`, `secrets/`, certificates, and data.
3. Select **Start Fluxer** after the backup completes.

Keep the database and its matching application keys together for restoration. A plugin archive is not an application-data backup.

### Use the pool directly

Fluxer advises against running its database through `/mnt/user`, the Unraid share file system. Each database write then passes through that layer, which slows chat. Unraid skips the layer for an exclusive share. A share is exclusive when its primary storage is a pool, its secondary storage is **None**, and all of its folders are on that pool. This applies to the whole `appdata` share, not only to Fluxer. The project path stays `/mnt/user/appdata/fluxer`, and Unraid links `/mnt/user/appdata` to the folder on the pool.

1. Select **Stop Fluxer**. In **Docker**, stop the other containers that use `appdata`.
2. Check where `appdata` is stored. In the Unraid terminal, run `ls -d /mnt/*/appdata`. Apart from `/mnt/user` and `/mnt/user0`, it must list only the pool, such as `/mnt/nand/appdata`.
3. If it lists array disks or other pools, open **Shares > appdata**. Set **Secondary storage** to the array or that pool, and set the mover action to move files to the primary pool. Run the mover in **Main** and wait until it finishes. Check again, and remove empty `appdata` folders that remain on other disks or pools.
4. In **Shares > appdata**, set **Primary storage** to the pool and **Secondary storage** to **None**. Turn off NFS export for the share. Select **Apply**.
5. Stop the array in **Main**. In **Settings > Global Share Settings**, set **Permit exclusive shares** to **Yes**, and select **Apply**.
6. Start the array. The **Shares** page marks `appdata` as exclusive. If it does not, repeat steps 2 to 4.
7. Start the other containers. Select **Start Fluxer**, then **Refresh status**. `Data folder:` shows the pool path, such as `/mnt/nand/appdata/fluxer/data`, and the note about `/mnt/user` is gone.

Other containers that use `appdata` also skip the layer. Application keys, data, and backups stay in place.

### Keep the project folder private

Docker runs the project files as root. The plugin refuses to use a project folder that other users can change:

- The project folder must be a real folder, not a symbolic link, and it must belong to root.
- Outside `data/`, every file and folder must belong to root. None may be writable by the group or other users.
- Outside `data/`, the project must not contain symbolic links. A linked `data/` folder is refused too. The plugin does not check the folders inside `data/`, because the containers own them.
- `.env`, the `secrets/` folder, and the token files in it must not be readable or writable by the group or other users.

**Start Fluxer**, automatic start, and the guided upgrade check these rules. The scheduled upgrade skips a project that fails them. Settings does not offer **Upgrade Fluxer** while the project fails them. **Save setup** makes an empty project folder private and refuses a folder with files that fails them. **Stop Fluxer**, status, **Restore backup**, and **Save tokens** do not check them.

Users and containers that can change the `appdata` share can also replace the whole project folder. Start, setup, and the upgrade use the folder that they checked. If the folder is moved or replaced while they run, they stop with "The Fluxer project folder was moved or replaced during this operation." Give write access to `/mnt/user/appdata` only to users and containers that you trust.

Do not run **Tools > New Permissions** on the `appdata` share. It gives every file and folder in the share to other users. Fluxer then stops at the next start or upgrade. If it ran, run this command in the Unraid terminal:

```bash
cd /mnt/user/appdata/fluxer && find . -path './data/*' -prune -o ! -type l -exec chown root:root {} \; -exec chmod go-w {} \; && find .env secrets ! -type l -exec chmod go-rwx {} \; && find data/traefik-acme -maxdepth 1 ! -type l -exec chown root:root {} \; -exec chmod u=rwX,go= {} \;
```

The command skips symbolic links, so it changes nothing outside the project. The last part makes the Traefik certificate file `acme.json` private again. Traefik ignores that file while other users can read it, and the hostname then returns 502. New Permissions also changes the folders that the containers own in `data/`. After **Start Fluxer**, check the status box. Read the log of any service that does not become healthy, starting with `traefik`. New Permissions changes the backups and settings files in `fluxer-upgrades` too. See [Upgrade, restore, or backup problems](troubleshooting.md#upgrade-restore-or-backup-problems).

New projects use mode 755 for the `certs`, `ca`, `caddy.d`, and `caddy.d/sites` folders, so the containers can read them. Projects from earlier plugin versions can use mode 700. Before you add a custom CA, a certificate, or a Caddy snippet to such a project, run `chmod 755 certs ca caddy.d caddy.d/sites` in the project folder. Keep private key files in `certs/` at mode 600.

## Logs and alerts

The plugin writes to `/var/log/fluxer-unraid.log`. Only root can read it. Unraid keeps `/var/log` in memory, so a reboot clears the log. Result lines start with the date and time. The log receives:

- Start, Stop, and automatic start results, such as `Start: Started.` or `Automatic start: Failed.` with the reason.
- Upgrade and restore messages, including the reason for a failure. Upgrades and restores leave out Docker output, because it can contain secrets.
- The Docker Compose output of Start and Stop.
- Scheduled upgrade results, such as `Scheduled upgrade: Skipped` with the release and reason, `Scheduled upgrade: Starting the upgrade to` the release, and then `Scheduled upgrade: Completed the upgrade to` the release or `Scheduled upgrade: Failed.` with the reason.
- Backup cleanup results, such as `Backup retention: Removed` with the backup name.
- Certificate warnings, such as `Certificate check:` with the end date.

Settings shows the last Start, Stop, or automatic start result under the buttons. The plugin keeps it in `/var/local/fluxer-unraid/action.json`, and a reboot clears it. Settings never shows Docker output. Read the container logs in the **Docker** tab for details.

Unraid sends an alert notification for these failures only:

| Subject | Cause |
| --- | --- |
| Fluxer scheduled upgrade failed | The scheduled upgrade failed. The alert contains the reason. |
| Fluxer backup cleanup failed | Cleanup could not remove an expired backup. |
| Fluxer certificate expires soon | The certificate expires within 20 days. Its renewal may be failing. |
| Fluxer certificate expired | The certificate has expired. |

The plugin checks the certificate daily at 04:30 in the NAS time zone while Fluxer should run. **Stop Fluxer** turns this check off until the next start. Let's Encrypt no longer sends expiry emails, so this alert replaces them. Read the `traefik` container log when it appears.

A successful scheduled upgrade sends no notification. Guided upgrades and restores send none either. Settings shows their result.

## Updates and removal

A plugin update replaces the management code. It waits up to 60 seconds for a running Fluxer operation. If the operation still runs, the update fails with "A Fluxer operation is running. Update the plugin after it finishes." The update removes plugin files that the new version no longer ships. It also removes older package archives from the boot device. The plugin supports Unraid 7 only. Unraid refuses to install it on Unraid 8.

**Start Fluxer** also replaces a managed `compose.ingress.yml` from an earlier plugin version with the bundled file. It then recreates the Traefik and Cloudflare Tunnel containers. **Upgrade Fluxer** stays unavailable until Start has done this. Application keys and data stay unchanged. Automatic start after a reboot does the same. The plugin does not support custom changes to `compose.ingress.yml`. A changed file stops **Start Fluxer** and automatic start until you replace it with the bundled copy. See [the ingress message](troubleshooting.md#start-reports-local-ingress-changes).

CA Auto Update Applications can install a newer published plugin package when Fluxer is selected for plugin updates. Use **Upgrade Fluxer** or enable automatic upgrades to apply its bundled application release. With both on, Fluxer can apply the bundled release at the first 04:00 check after CA installs the package. CA installs a release only after its configured delay. A release that changes the managed ingress file waits until **Start Fluxer** or automatic start after a reboot has updated that file. See [Enable automatic upgrades](#enable-automatic-upgrades). [CA plugin updater](https://github.com/Squidly271/ca.update.applications/blob/master/source/ca.update.applications/usr/local/emhttp/plugins/ca.update.applications/scripts/updateApplications.php#L62-L98)

Keep the Fluxer containers out of CA's **Docker Auto Update**. It has no template for them, so it stops and starts every selected container one by one in name order and ignores the order that Compose uses. Services then start before the database they need, and Fluxer is offline for a few minutes. In **Settings > Auto Update Applications > Docker Auto Update Settings**, set **Ignore 3rd Party Containers** to **Yes**, or set **Update All Docker Applications** to **No** and leave the `fluxer-` containers off. Versions of the updater from before April 2026 have only the second setting. The status box on **Settings > Fluxer** warns while Docker Auto Update includes Fluxer. The Fluxer images change only with a new release, through **Upgrade Fluxer**. [CA Docker updater](https://github.com/Squidly271/ca.update.applications/blob/master/source/ca.update.applications/usr/local/emhttp/plugins/ca.update.applications/scripts/updateDocker.php)

**Start Fluxer** enables automatic start after Docker starts. **Stop Fluxer** disables that behavior. It gives each container 60 seconds to stop. While the array is stopped, the status says "Start the Unraid array to manage Fluxer. Its settings and data stay on the array." and the setup form is hidden.

Plugin removal deletes the plugin files, its daily jobs, and its package archives on the boot device. It keeps the containers, settings, secrets, data, and backups. Stop Fluxer before removing its management plugin. To delete everything, see [Remove Fluxer completely](#remove-fluxer-completely).

To replace a Cloudflare token, use **Save tokens** on **Settings > Fluxer**. Empty fields keep their saved values. Select **Start Fluxer** to apply a token change.

### Change settings after setup

**Settings > Fluxer** changes only the Cloudflare tokens after setup. Change other settings in `/mnt/user/appdata/fluxer/.env` with the Unraid terminal, for example with `nano`. Values can use single quotes, double quotes, or no quotes. If a setting appears twice, the last line counts.

To change the NAS LAN address:

1. Select **Stop Fluxer**.
2. Set `FLUXER_NAS_IP` in `.env` to the new address.
3. Change the router forwards for TCP 7881 and UDP 7882 to the new address.
4. Select **Start Fluxer**. Start refuses an address that the NAS does not have.

Backups made before the change keep the old address. **Restore backup** lists them as unavailable. See [manual restore](manual-deployment.md#restore-a-backup-by-hand).

To change the certificate email, set `FLUXER_ACME_EMAIL` in `.env`. Then select **Start Fluxer**.

Clients and links use the instance domain. Change it only before other people use the instance, unless Fluxer's operator documentation covers the change. To change it:

1. Select **Stop Fluxer**.
2. Set `FLUXER_DOMAIN` in `.env` to the new lowercase hostname.
3. In Cloudflare, change the tunnel's public hostname and **Origin Server Name** to the new hostname. The DNS API token must cover the new domain.
4. Select **Start Fluxer**. Start recreates Traefik with the new hostname, and Traefik requests a certificate for it.

### Remove Fluxer completely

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

Docker keeps the downloaded Fluxer images. List them with `docker image ls` and remove them with `docker image rm` if you need the space. A reboot clears `/var/log/fluxer-unraid.log` and `/var/local/fluxer-unraid`.

## Upgrade the Fluxer application

New setups use Fluxer `2026.1124.80040`. The guided upgrade supports `2026.1102.205049` and `2026.1114.195738` to `2026.1124.80040` with the managed Compose files and default data location. If you changed a managed file, added a Compose override, or changed the data path, use the manual procedure. [Manual deployment](manual-deployment.md#storage-and-updates)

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

### Enable automatic upgrades

Automatic upgrades are off by default.

1. Open **Automatic upgrades** in **Settings > Fluxer**.
2. Select **Enable automatic upgrades**.
3. Select **Save automatic upgrades**.

The plugin checks daily at 04:00 in the NAS time zone. It checks the Fluxer release bundled with the installed plugin package. If CA Auto Update Applications installs a package with a supported upgrade, Fluxer can apply it at the next scheduled check.

The scheduled job uses the same checks and local backup as **Upgrade Fluxer**. It stops Fluxer while it copies the project and applies the new release.

The job skips a day without using its attempt when Fluxer is not ready for an upgrade. For example, Fluxer is stopped, recovery is pending, a service is not running, the project fails a check, or saved tokens are not yet applied. It also skips a project whose managed ingress file **Start Fluxer** has not yet updated. Each skip writes `Scheduled upgrade: Skipped` with the release and reason to `/var/log/fluxer-unraid.log`. When another Fluxer operation runs at that time, the line is `Scheduled upgrade: Skipped. Another Fluxer operation is in progress.` without the release. With automatic upgrades off, the job writes nothing.

**Last attempted release:** shows the target of the last failed or scheduled upgrade. The daily check does not retry that release, even after a failed **Upgrade Fluxer**. Correct the reported error, then select **Upgrade Fluxer** to retry. Unraid sends an alert when a scheduled upgrade fails. See [Logs and alerts](#logs-and-alerts).

## Restore an upgrade backup

Use **Restore backup** in **Settings > Fluxer** for complete backups the plugin created with the default project and data layout. Use the manual procedure for a custom layout, external storage, or a backup kept elsewhere. [Manual recovery](manual-deployment.md#recover-from-an-upgrade)

The restore copies the selected backup before Fluxer stops. It needs free space for the size of the backup plus 10%, and at least 2 GiB more. The free space check works like the upgrade check. Allow space for the container images too.

1. Under **Restore from backup**, select a **Backup** by its Fluxer release and time. The list shows times in the time zone of your browser. Point at an entry to see the UTC time.
2. During a maintenance window, select **Restore backup** and confirm your selection.
3. Wait for the restore to finish. The plugin copies and checks the backup and downloads images before it stops Fluxer. It starts the restored release and waits up to 600 seconds for container health checks.
4. Check the installed release and open Fluxer. Test sign-in, message delivery, uploads, and a call.

The restore turns automatic upgrades off before it replaces the project. After you check the restored instance, enable automatic upgrades again if you want future scheduled updates.

The restored project uses the ingress file from the backup. The next **Start Fluxer** replaces it with the bundled file.

The list shows each backup that the plugin can read. Some backups cannot be selected:

- A backup whose saved LAN address is not on this NAS shows "This backup uses the LAN address *address*. This NAS does not have that address. Use the manual restore guide." The plugin never changes the restored settings. See [manual restore](manual-deployment.md#restore-a-backup-by-hand).
- If no backup can start on this NAS, the card says "No backup can start on this NAS. The list shows the reason for each backup."
- If the project folder or the `fluxer-upgrades` folder is a separate file system, such as a ZFS dataset, the restore cannot move it. Use the [manual restore](manual-deployment.md#restore-a-backup-by-hand) steps.
- Backups need safe permissions. See [Upgrade, restore, or backup problems](troubleshooting.md#upgrade-restore-or-backup-problems).

### Preserved projects

If the current project exists, the restore moves it to a private `displaced-XXXXXX/project` folder under `/mnt/user/appdata/fluxer-upgrades`. **Preserved projects** lists every such folder with its time and origin:

| Origin | Meaning |
| --- | --- |
| In use before the restore of *backup* | The live project before a normal restore. It holds data written after the backup. |
| Failed restore of *backup*, replaced by the restore of *backup* | A restore that failed after it changed the project. |
| Failed upgrade, replaced by the restore of *backup* | An upgrade that failed after it changed the project. |
| Project that needed recovery, replaced by the restore of *backup* | A project that an earlier plugin version marked for recovery. |
| Moved aside by an earlier restore | A folder from an earlier plugin version without a record. |

Each folder holds its record in `.fluxer-preserved.json`. Fluxer never deletes these folders. The restored instance contains only the data from the selected backup. Messages, uploads, and settings changes made after that time stay in the preserved project. Delete a folder yourself when you no longer need its data.

### When a restore fails

If the restore stops before it changes the project, the original project stays in place. **Start Fluxer** works again. If Fluxer had already stopped, the status ends with "Select Start Fluxer to resume the original project." After a power loss or crash, it says "The restore was interrupted before it changed the project. Select Start Fluxer to resume the original project, or retry the restore."

A restore that you start while an earlier upgrade or restore needs recovery leaves that recovery in place when it stops early. Retry the restore with a complete backup.

If the restore fails after it changed the project, Settings asks for recovery and blocks **Start Fluxer**. The status ends with "Check the preserved project and retry with a complete backup." Correct the reported error. Select **Restore backup** again with the same or another backup. The **Application upgrade** card then says "A restore needs recovery. See Restore from backup."

If the status adds "Some Fluxer containers may still run. Stop them in the Docker tab.", stop those containers before you retry. If a restore is unavailable, use the [recovery guide](manual-deployment.md#recover-from-an-upgrade).

## Set a backup retention period

1. Open **Backup retention** in **Settings > Fluxer**.
2. Enter a number from 0 to 3650 in **Retention period (days)**.
3. Select **Save retention**.

The default is 0, which keeps all backups. With a positive period, Unraid checks for expired backups at 04:15 in the NAS time zone. Saving the setting schedules no immediate deletion.

Cleanup only considers backups this version or a later version of the plugin marks complete. It always keeps the most recent backup, even when a wrong NAS clock makes it look older. It also keeps legacy backups, incomplete copies, and projects preserved by a restore.

Cleanup skips that day's run while another Fluxer operation runs or an upgrade or restore needs recovery. It also skips the run when the backup folder has unsafe permissions, or when a backup has a creation time more than one day in the future. Check the NAS clock in that case. Cleanup writes each removed backup and each skipped run to `/var/log/fluxer-unraid.log`. If it cannot remove an expired backup, Unraid sends an alert.

### Free backup space

Each backup is a full copy of the project and its data, about the size of `/mnt/user/appdata/fluxer`. With a retention period of 0, the plugin keeps every backup. Backups and preserved projects share the `appdata` pool with other containers.

To free space by hand:

- Set a retention period, or delete an old `backup-XXXXXX` folder under `/mnt/user/appdata/fluxer-upgrades`. Keep the newest backup.
- After you check a restored instance, delete the `displaced-XXXXXX` folder that holds the project you no longer need.
- Delete nothing while `/mnt/user/appdata/fluxer-upgrades/pending` exists. That file means an upgrade or restore needs recovery.

For example, `rm -rf /mnt/user/appdata/fluxer-upgrades/backup-AbC123` deletes one backup. The next upgrade or restore deletes leftover temporary folders by itself.
