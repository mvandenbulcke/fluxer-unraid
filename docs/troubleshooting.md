# Troubleshoot Fluxer on Unraid

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[Documentation](README.md) · [Installation](installation.md) · [Manual deployment](manual-deployment.md)

## Find the affected layer

| Symptom | First check |
| --- | --- |
| An action shows an error message | [Messages and fixes](#messages-and-fixes) |
| Save or Start is unavailable | Array, Docker, Compose Manager Plus, and the saved NAS LAN address |
| Start refuses the project folder | [Project folder permissions](#project-folder-permissions) |
| Settings asks for recovery | The upgrade or restore status and the [recovery guide](manual-deployment.md#recover-from-an-upgrade) |
| An upgrade, restore, or backup list fails | [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems) |
| Unraid shows a Fluxer alert | [Logs and alerts](installation.md#logs-and-alerts) |
| Many Fluxer containers appear | The expected service layout below |
| Cloudflare reports an unavailable tunnel | Tunnel connector state and outbound port 7844 |
| The hostname returns 502 | Traefik certificate and tunnel origin settings |
| The web app works but the desktop app does not | Desktop version and instance address |
| Chat pauses or reconnects | Gateway WebSockets, client version, and a second-client test |
| Calls connect without media | Router forwards, announced voice address, and VPN return routing |

## Read the status and logs

Open **Settings > Fluxer** and select **Refresh status**. The status box shows the Docker status of each service, such as `api: Up 3 minutes (healthy)` or `seaweedfs-init: Exited (0) 2 minutes ago`. A stopped service shows its exit code. Below the services, the box shows the data folder, storage and Docker Auto Update notes, and the certificate end date. [Status notes](#status-notes) explains each note. For one container, open **Docker**, select its icon, then select **Logs**.

Settings shows the last Start, Stop, or automatic start result under the buttons. Each other action reports next to its own button. The upgrade and restore cards show their last status.

For local command checks, open the Unraid web interface at your NAS LAN address, such as `http://192.168.1.10`. Select **Terminal** in the toolbar.

These commands read the controller status and recent log entries:

```bash
/usr/local/emhttp/plugins/fluxer/scripts/fluxerctl status
tail -n 80 /var/log/fluxer-unraid.log
docker logs --tail 80 fluxer-traefik-1
docker logs --tail 80 fluxer-cloudflared-1
```

`/var/log/fluxer-unraid.log` holds the dated results of each Start that runs, Stop, automatic start, the scheduled upgrade, backup cleanup, and the certificate check. It also holds the reason for each failed upgrade or restore. A Start that the check refuses does not run, so the log has no entry for it. The reason appears only next to the buttons. Upgrades and restores leave out Docker output there, because it can contain secrets. To see the Docker error for one service, run these commands in the project folder:

```bash
cd /mnt/user/appdata/fluxer
docker compose ps -a
docker compose logs --tail 80 api
```

Replace `api` with the affected service.

Before posting logs, remove tokens, setup keys, passwords, email addresses, personal hostnames, and IP addresses. Include only the relevant excerpt. Do not post `.env`, token files, full Compose output, or Docker inspect output.

## Prerequisites or saved address fail

The array and Docker service must run before setup. While the array is stopped, the status says "Start the Unraid array to manage Fluxer. Its settings and data stay on the array." Install Compose Manager Plus from Apps. Use Docker Engine 25 or newer and Compose 2.24.4 or newer. For an older Compose, update **Compose Manager Plus** in **Plugins**.

The saved NAS LAN address must belong to this NAS. A stale address can prevent startup after a network change. See [Change settings after setup](installation.md#change-settings-after-setup) for the `.env` setting and the router changes.

If the controller reports a foreign Fluxer project, use that project's original folder. The plugin refuses to manage another project with the same Compose name.

## Project folder permissions

The plugin refuses a project folder that other users can change. These messages stop **Start Fluxer**, automatic start, and the guided upgrade. Settings does not offer **Upgrade Fluxer** while one applies. The scheduled upgrade skips the project and writes the same message to the log:

- "Other users can read or change files in the Fluxer project folder. Fix the permissions in the Unraid terminal with this command, then retry: ..." Run the command from the message, then select **Start Fluxer** again. With the default data folder, the message contains this command:

  ```bash
  cd /mnt/user/appdata/fluxer && find . -path './data/*' -prune -o ! -type l -exec chown root:root {} \; -exec chmod go-w {} \; && find .env secrets ! -type l -exec chmod go-rwx {} \; && find data/traefik-acme -maxdepth 1 ! -type l -exec chown root:root {} \; -exec chmod u=rwX,go= {} \;
  ```

  The command skips symbolic links, so it changes nothing outside the project. The last part makes the Traefik certificate file private again.
- "The Fluxer project folder contains a symbolic link: *path*. Replace the link with the file or folder it points to, then retry." Copy the target into the project in place of the link.
- "The Fluxer project folder *path* must be a folder, not a symbolic link." Move the real folder to `/mnt/user/appdata/fluxer`.
- "The Fluxer project folder was moved or replaced during this operation. Check which users and containers can change the appdata share, then retry." Something renamed or replaced the project folder while Start, setup, or the upgrade ran. Fluxer did not use the other folder. Find the user or container that changes folders in `/mnt/user/appdata`, and remove its write access. Then check that `/mnt/user/appdata/fluxer` is your project and retry.

**Tools > New Permissions** on the `appdata` share causes the first message. Run the command after it. New Permissions also changes the container folders in `data/` and the files in `fluxer-upgrades`. After **Start Fluxer**, read the log of each service that does not become healthy, starting with `traefik`. For the backup folder, see [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). The rules are in [Keep the project folder private](installation.md#keep-the-project-folder-private).

## One stopped container is expected

The stack has 23 services. `seaweedfs-init` initializes storage and exits with code 0 after success. The other 22 containers remain running. Of those, 21 have health checks. Cloudflared has no Docker health check, so also check its connection state in Cloudflare.

A running proxy alone does not prove that the application works. Check the public page and the affected API or client path.

## Cloudflare tunnel cannot connect

Cloudflare Tunnel needs outbound TCP or UDP port 7844 to its published tunnel addresses. A VPN or firewall can block this path. Check for connection timeouts in `fluxer-cloudflared-1` and compare the tunnel status in Cloudflare.

If an outbound VPN blocks the tunnel, use an exception limited to the NAS, Cloudflare's tunnel addresses, and port 7844. Keep other NAS traffic on its existing route. See [Cloudflare's firewall requirements](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/) and the [VPN guide](manual-deployment.md#vpn-routing-and-certificates).

## The hostname returns 502

Check these values against the instance domain:

| Setting | Required value |
| --- | --- |
| Service URL | `https://traefik:443` |
| Origin Server Name | The Fluxer instance hostname |
| HTTP Host Header | Empty or the same hostname |
| No TLS Verify / Disable TLS certificate verification | Off |

Then read the certificate line in the status box and the Traefik log. A healthy Traefik container can appear before its certificate exists. The status says "No certificate for *domain* yet." until Traefik gets one. A failed certificate challenge can leave Cloudflare unable to validate the origin certificate.

A DNS `REFUSED` response or propagation timeout needs a DNS-path check. The bundle uses recursive TXT checks when authoritative queries are unavailable. It allows up to 3600 seconds for propagation and checks every 10 seconds. Certificate authority validation remains enabled. See the [certificate configuration](manual-deployment.md#vpn-routing-and-certificates).

Certificate renewal through the VPN alone remains untested. Check the renewal result in the Traefik log when renewal occurs.

## Start reports local ingress changes

**Start Fluxer** accepts only the bundled `compose.ingress.yml` or a file from an earlier plugin version, which it replaces. Any other change stops **Start Fluxer** and automatic start with "The ingress file has local changes. Back up compose.ingress.yml, replace it with the bundled copy at /usr/local/emhttp/plugins/fluxer/bundle/compose.ingress.yml, then start Fluxer." A merged file still counts as a change. The plugin does not support custom ingress changes.

Run these commands in the Unraid terminal, then select **Start Fluxer**:

```bash
cd /mnt/user/appdata/fluxer
cp -p compose.ingress.yml compose.ingress.yml.local
cp /usr/local/emhttp/plugins/fluxer/bundle/compose.ingress.yml compose.ingress.yml
```

`compose.ingress.yml.local` keeps your changes for reference. Application keys and data stay unchanged. Use the [guided upgrade](installation.md#upgrade-the-fluxer-application) for the supported Fluxer releases. Use the [manual update procedure](manual-deployment.md#storage-and-updates) for a custom deployment.

## Upgrade, restore, or backup problems

Read the status on the upgrade or restore card first. It gives the reason for the failure. The [messages table](#messages-and-fixes) lists each reason and its fix.

- **Image downloads fail.** Check the internet connection and free space in the Docker storage location. Docker Hub can limit downloads. Retry later.
- **A service fails its health check.** Run `cd /mnt/user/appdata/fluxer && docker compose ps -a` to find it. Then read its log with `docker compose logs --tail 80` and the service name. Remove secrets before you share the log.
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

The upgrade and restore save their status in `/mnt/user/appdata/fluxer-upgrades/status.json` and `restore-status.json`. The recovery marker is `/mnt/user/appdata/fluxer-upgrades/pending`. Remove it only as the recovery guide describes.

## Desktop client is outdated or slow

First open the instance in a current browser. If the browser works, check the desktop app's version and selected instance address. Get current desktop builds from [Fluxer's official download page](https://fluxer.com/download).

An outdated-client message needs a compatible client update. For a delay without a version error, compare message delivery between the browser and a second account. This helps separate a client delay from a shared Gateway problem.

## Messages pause or reconnect

If every message takes a moment to appear, read the status box first. A note about the `/mnt/user` share file system means that each database write passes through that layer. See [Use the pool directly](installation.md#use-the-pool-directly).

Keep WebSockets enabled for the hostname. Exclude `/.well-known/fluxer`, `/api/`, `/gateway`, and `/livekit/` from browser challenges and external login screens. Keep Rocket Loader and HTML caching off for this hostname. See [Fluxer's Cloudflare guidance](https://docs.fluxer.com/operator/reverse-proxy/#cloudflare).

The public checks include instance discovery, API health, app readiness, and a Gateway WebSocket handshake. A handshake checks transport connectivity. Authenticated message delivery needs a separate test with two accounts.

## Fluxer restarts every night

When all Fluxer containers restart at the same time each night, check CA **Docker Auto Update**. The status box warns while it includes Fluxer. It stops and starts the containers one by one in name order and ignores the order that Compose uses. Services start before the database and message queue they need, and their logs show connection errors. See [Updates and removal](installation.md#updates-and-removal) for the setting.

## Calls have no audio or video

Check TCP 7881 and UDP 7882 forwarding to the saved NAS LAN address. Keep each external and internal port the same. Test from a separate internet connection.

LiveKit finds the public address through STUN only when it starts. After the WAN address changes, or after a start without internet access, calls connect but carry no media. All containers still report healthy. Restart LiveKit in the Unraid terminal:

```bash
cd /mnt/user/appdata/fluxer && docker compose restart livekit
```

The `livekit` container log shows the address that STUN found at startup.

An outbound VPN can make LiveKit announce the VPN exit address. Use the [manual voice settings](manual-deployment.md#vpn-routing-and-certificates) to set a WAN address when needed. Also test the return route for media. A destination-port exception for 7882 does not match replies to random client ports.

If external calls work but LAN calls fail, check the gateway's NAT loopback behavior. See [UniFi hairpin NAT](https://help.ui.com/hc/en-us/articles/30202160464023-Hairpin-NAT-in-UniFi).

## Messages and fixes

These tables list the messages that the plugin shows in Settings or writes to `/var/log/fluxer-unraid.log`. *Italic* words stand for values, such as a path or an exit code. Search the page for a few words of your message.

### Setup and tokens

| Message | What to do |
| --- | --- |
| Install Compose Manager Plus from Apps before you continue. Also: Install Compose Manager Plus from Apps before you start Fluxer., Install Compose Manager Plus from Apps to manage the Fluxer containers., Install Compose Manager Plus to manage this stack. | Install **Compose Manager Plus** from **Apps**, then select **Refresh status**. |
| Update Docker Compose to version 2.24.4 or newer. Also: Cannot read the Docker Compose version. | Update **Compose Manager Plus** in **Plugins**. |
| Start the Unraid array before you continue. Also: Start the Unraid array before you save retention settings., Start the Unraid array before you save automatic upgrades., Start the Unraid array before you save automatic upgrade settings., Start the array and user shares before you configure Fluxer. | Start the array in **Main**, then refresh the page. |
| Start the Unraid array to manage Fluxer. Its settings and data stay on the array. | Start the array. The settings and data return with it. |
| Enter a domain without a scheme, port, or path. Also: Enter a lowercase domain without a scheme, port, or path., The domain contains an invalid label., The domain contains an empty label. | Enter only the hostname, such as `chat.example.com`. |
| Enter an email address for the certificate account. | Enter a plain email address, such as `admin@example.com`. |
| Enter the private IPv4 address of the NAS on your local network. Also: Enter the private LAN IPv4 address of the NAS., Use the private LAN address of the NAS., The NAS address contains an invalid IPv4 octet., Enter the NAS address without leading zeros. | Enter the NAS LAN address, such as `192.168.1.10`. Find it on the Unraid **Dashboard**. |
| Enter both Cloudflare tokens before you save setup. Also: Enter a new token in at least one field. | Paste the missing token. **Save tokens** keeps a field that you leave empty. |
| The Cloudflare *DNS or Tunnel* token contains spaces. Paste only the token value. Also: The Cloudflare *DNS or Tunnel* token is too short. Paste the whole token value., ... is too long. Paste only the token value., ... contains characters that Cloudflare tokens do not use. Paste only the token value. | Paste only the token value. For the tunnel token, the whole cloudflared command also works. |
| Setup already exists. Use Save tokens to change the Cloudflare tokens. Also: Fluxer already has settings. Keep the existing application keys., The .env file exists. Keep it. Setup does not replace existing keys. | Setup runs once and keeps the application keys. See [Change settings after setup](installation.md#change-settings-after-setup). |
| The setup command failed. | Read the next line of the message. It is one of the messages on this page. |
| The data folder contains files. Restore the original .env file before you start Fluxer. | The data belongs to an earlier setup. Restore its `.env` and `secrets/` from a backup. Setup never replaces application keys. |
| Cannot make the empty project folder private. | Run `chown root:root /mnt/user/appdata/fluxer` and `chmod 700 /mnt/user/appdata/fluxer`, then save setup again. |
| Use a dedicated absolute data path without apostrophes or line breaks. Also: Install OpenSSL before setup. | For a manual `setup.sh` run, set `FLUXER_DATA_DIR` to a plain absolute path, and install OpenSSL. |
| The deployment bundle is missing. Reinstall the Fluxer plugin. Also: The ingress bundle is missing or uses a symbolic link., The bundled file *name* does not match the upgrade manifest., The plugin does not have a valid upgrade manifest. | Reinstall the plugin from the plugin URL in **Plugins > Install Plugin**. Your settings and data stay in place. |
| Save setup before you start Fluxer. Also: Configure Fluxer before you start it., Configure Fluxer before you upgrade it., Fluxer has no saved settings., Fluxer needs its first setup. | Fill the setup form and select **Save setup**. |
| Save both Cloudflare tokens before you start Fluxer. Also: Save both Cloudflare tokens before you upgrade Fluxer., The token cannot be empty., Run bash set-tokens.sh before you start Fluxer., Run setup.sh first. | Save both tokens with **Save tokens**, or with `bash set-tokens.sh` for a manual deployment. |
| The token folder is not available. Also: The token file could not be saved., The token change could not be saved. | Check that the array runs and that `/mnt/user/appdata/fluxer/secrets` is a folder on a pool with free space. |
| Operation in progress. Refresh the status before you save tokens. Also: Another Fluxer operation is in progress. Wait for it to finish. | Wait until the running action finishes, then try again. |
| Follow the recovery steps before you save tokens. | Finish the recovery first. See the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| The setup token is not available. | Save setup first. The token is `FLUXER_SETUP_TOKEN` in `.env`. |

### Start, Stop, and automatic start

| Message | What to do |
| --- | --- |
| The saved LAN address must belong to this NAS. | The NAS address changed. See [Change settings after setup](installation.md#change-settings-after-setup). |
| Start Docker from Unraid Settings before you start Fluxer. | Enable Docker in **Settings > Docker**. |
| Docker Engine 25 or newer is required. | Update Unraid to a release with Docker Engine 25 or newer. |
| Another Fluxer Compose project exists. Keep its data and settings. Use its original project folder. | Containers of another Fluxer project run from another folder. Manage that project from its own folder, or remove it. |
| Cannot check the project folder. Also: Cannot check the existing Docker projects. | Check that Docker runs and that `/mnt/user/appdata/fluxer` exists. |
| Other users can read or change files in the Fluxer project folder. Also: The Fluxer project folder contains a symbolic link, or must be a folder, not a symbolic link., The Fluxer project folder was moved or replaced during this operation. | See [Project folder permissions](#project-folder-permissions). |
| The ingress file has local changes. Back up compose.ingress.yml, replace it with the bundled copy at *path*, then start Fluxer. | See [Start reports local ingress changes](#start-reports-local-ingress-changes). |
| The ingress file is missing or uses a symbolic link. Restore compose.ingress.yml before you start Fluxer. | Copy the bundled file, as in [Start reports local ingress changes](#start-reports-local-ingress-changes). |
| Cannot check the ingress file. Also: Cannot create the temporary ingress file., Cannot update the managed ingress file. | Check free space and permissions in the project folder, then start again. |
| An upgrade needs recovery. See the upgrade status before you start Fluxer. Also: A restore needs recovery. See Restore from backup before you start Fluxer. | Start stays blocked until recovery. Use **Restore backup**, or follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Docker Compose could not start Fluxer (exit code *N*). | Run `cd /mnt/user/appdata/fluxer && docker compose ps -a` and read the log of the failed service. An image download error needs a working internet connection. Then select **Start Fluxer** again. |
| Docker Compose could not apply the new Cloudflare tokens (exit code *N*). | Read the `traefik` and `cloudflared` container logs. Check the tokens, save them again, and select **Start Fluxer**. |
| Docker Compose could not stop Fluxer (exit code *N*). Also: Fluxer did not stop (exit code *N*). | Stop the remaining Fluxer containers in the **Docker** tab, then select **Stop Fluxer** again. |
| Fluxer did not start (exit code *N*). | Read the lines before it in `/var/log/fluxer-unraid.log`. |
| Fluxer did not start within 45 minutes. Check the network connection, then select Start Fluxer again. | The image download or startup stalled. Check the internet connection and the Docker storage space, then start again. |
| The controller stopped before this action finished. | A reboot or a stopped process ended the action. Select **Refresh status**, then retry. |
| The controller did not report a result. Refresh the status and check /var/log/fluxer-unraid.log. | Select **Refresh status**. The action can still be running. |
| The controller could not start. Also: The controller is not installed., The controller did not respond within *N* seconds. | Reinstall the plugin. Check that `/var/log/fluxer-unraid.log` is a regular file. |
| Recovery is pending, but Fluxer containers still run. Stop them before you recover the project. | Stop the Fluxer containers in the **Docker** tab. Then follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Recovery is pending. Stopped the Fluxer containers that Docker restarted. | Automatic start stopped the containers after a reboot. Follow the [recovery guide](manual-deployment.md#recover-from-an-upgrade). |
| Recovery is no longer pending. Select Start Fluxer to start it. | Select **Start Fluxer**. |
| Reload this Unraid page, then try again. Also: This endpoint requires the Unraid web interface., This endpoint accepts POST requests only., The request is too large., The request contains an invalid field., The requested action is not available. | Reload **Settings > Fluxer** and use its buttons. |
| The request failed. Refresh the status before you try again. | Select **Refresh status**, then retry. If it repeats, reload the page and read `/var/log/fluxer-unraid.log`. |
| Fluxer is not ready to start. | The check stopped without a reason. Select **Refresh status**, then read `/var/log/fluxer-unraid.log` and retry. |

### Upgrade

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
| The current Compose configuration failed validation. Also: The bundled Compose configuration failed validation with the saved settings. | Run `cd /mnt/user/appdata/fluxer && docker compose config --quiet` to see the error. Correct `.env`, then retry. |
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

### Restore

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

The scheduled upgrade writes `Scheduled upgrade: Skipped` with the release and one of these reasons. A skipped run does not use up the attempt for that release. An attempt writes `Scheduled upgrade: Starting the upgrade to` the release, then `Scheduled upgrade: Completed the upgrade to` the release or `Scheduled upgrade: Failed.` with one of the upgrade messages on this page.

| Reason after "Skipped *release*." | What to do |
| --- | --- |
| An upgrade or restore needs recovery. | Finish the recovery. |
| Fluxer is stopped. | Select **Start Fluxer** if Fluxer should run. |
| Some Fluxer services are not running. | Check the status box and the failed service log. |
| Save both Cloudflare tokens. Also: Select Start Fluxer to apply the saved Cloudflare tokens. | Save the tokens, then select **Start Fluxer**. |
| Select Start Fluxer to update the managed ingress file. | Select **Start Fluxer**. The next check runs the upgrade. |
| The project contains a symbolic link. | Replace the link with the real file or folder. |
| The Docker and project checks failed. Or any upgrade or Start message on this page | Fix the cause as that message describes. |

| Message | What to do |
| --- | --- |
| Cannot record the scheduled upgrade attempt. | Unraid also sends an alert. Check the `fluxer-upgrades` permissions and free space. |
| Scheduled upgrade: Skipped. Another Fluxer operation is in progress. | No action needed. The check runs again the next day. |
| Backup retention: Skipped. An upgrade or restore needs recovery. | Finish the recovery. Cleanup runs again the next day. |
| Backup retention: Skipped. The backup folder must belong to root and use mode 700. | Fix the permissions as in [Upgrade, restore, or backup problems](#upgrade-restore-or-backup-problems). |
| Backup retention: Skipped. Another Fluxer operation is in progress. | No action needed. Cleanup runs again the next day. |
| Backup retention: Skipped. *backup* has a creation time in the future. Check the NAS clock. | Correct the clock in **Settings > Date and Time**. If that backup still shows a future date, check it and delete it yourself. |
| Backup retention: Kept *backup*, the most recent backup, because its creation time is out of order. Check the NAS clock. | Correct the NAS clock. Cleanup keeps the most recent backup anyway. |
| Backup retention: Cannot remove *backup*. Also: Cannot detach an expired Fluxer backup. | Unraid also sends an alert. Check that the backup folder is on a mounted pool with normal permissions. Delete the backup yourself if needed. |
| Enter a retention period from 0 to 3650 days. Also: The retention settings path must be a regular file., Cannot create the retention settings file., Cannot save the retention settings., The controller could not save retention settings. | Enter a whole number from 0 to 3650. Check the `fluxer-upgrades` permissions. |
| Cannot save the automatic upgrade setting. Also: Automatic upgrades require jq., Select on or off for automatic upgrades., The controller could not save automatic upgrades. | Check the `fluxer-upgrades` permissions and free space, then save again. |

### Status notes

| Message | What to do |
| --- | --- |
| Some Fluxer data is on array disks: *disks*. Keep the appdata share on a pool. Array disks are slower and can pause while they spin up. | Move the `appdata` files to the pool with the mover, as in steps 1 to 3 of [Use the pool directly](installation.md#use-the-pool-directly). Then select **Start Fluxer**. |
| Fluxer reads its data through the /mnt/user share file system, which slows the database. Make the appdata share an exclusive share on its pool. | See [Use the pool directly](installation.md#use-the-pool-directly). |
| Docker Auto Update stops and starts the Fluxer containers one by one in name order, so services start before the database they need. In Settings > Auto Update Applications > Docker Auto Update Settings, set Ignore 3rd Party Containers to Yes, or set Update All Docker Applications to No and leave the fluxer- containers off. | Change one of the two settings. Older versions of the updater have only the second one. See [Fluxer restarts every night](#fluxer-restarts-every-night). |

### Certificate

| Message | What to do |
| --- | --- |
| No certificate for *domain* yet. Traefik requests it after Fluxer starts. | Wait a few minutes after the start. If it stays, read the `traefik` container log and check the DNS API token. |
| The certificate for *domain* expires on *date*. Its renewal may be failing. Check the traefik container log. | Read the `traefik` log. Check the DNS API token and its expiry date. See [The hostname returns 502](#the-hostname-returns-502). |
| The certificate for *domain* expired on *date*. Check the traefik container log. | As above. Cloudflare cannot reach Fluxer until Traefik has a valid certificate. |
| Cannot read the certificate for *domain*. | Check that `traefik-acme/acme.json` in the data folder is a regular file. |

### Plugin install, update, and removal

| Message | What to do |
| --- | --- |
| A Fluxer operation is running. Update the plugin after it finishes. | Wait for the upgrade or restore to finish, then update the plugin. |
| The backup schedule path must be a regular file. | Remove the folder or link at `/boot/config/plugins/fluxer/backup-retention.cron`, then install again. |
| The Fluxer package contains an unexpected path. Also: The Fluxer package contains an invalid path. | Install again from the plugin URL. Report the problem if it repeats. |
| The Fluxer plugin requires Unraid 7. Also: The Fluxer plugin supports Unraid 7 only., Install the Fluxer plugin as root., Remove the Fluxer plugin as root., or an Unraid message that the version is too high | The plugin supports Unraid 7 only. Use **Plugins** as root on Unraid 7. |

### Command line

Messages such as "Status takes no arguments.", "Use prepare, check, start, ...", or "Usage: bash setup.sh ..." mean that a command ran with the wrong arguments. Use the Settings page, or follow the [manual deployment guide](manual-deployment.md).

## Request support

Open a [GitHub issue](https://github.com/mvandenbulcke/fluxer-unraid/issues) with the plugin, Unraid, Docker Engine, and Compose versions. Add the installed and bundled Fluxer releases, the affected service, reproduction steps, expected result, actual result, and a short redacted log excerpt. For an upgrade or restore problem, add its status message and say whether automatic upgrades are on.

The [test record](manual-deployment.md#checks) lists what was tested on Unraid and what was not.
