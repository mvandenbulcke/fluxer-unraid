# Fluxer on Unraid

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[Documentation](README.md) · [Installation](installation.md) · [Move to the single container](moving.md) · [Troubleshooting](troubleshooting.md)

This guide covers the classic layout: the old set of containers that the plugin ran up to version `2026.12.02.2`. New installs use Fluxer's single container instead. The plugin sets it up for you, as in [Installation](installation.md). To run the single container without the plugin, follow upstream's [Compose guide](https://docs.fluxer.com/operator/compose/) and [Unraid guide](https://docs.fluxer.com/operator/platforms/unraid/). To move a classic install, see [Move Fluxer to the single container](moving.md).

Fluxer `2026.1124.80040` is the last release of the classic layout. It gets no more releases or security fixes. Use this guide to run, repair, or restore a classic install until you move it.

The web app uses Cloudflare Tunnel and Traefik. Calls connect directly through two router port forwards to the NAS. Callers need no VPN.

The website remains public with Fluxer account authentication. LiveKit detects the public IP address automatically. LAN callers use the same instance.

```text
Web:   Internet -> Cloudflare Tunnel -> Traefik -> Fluxer
Calls: Internet / LAN clients -> router public IP -> NAS LAN address -> LiveKit
```

This project includes the official Fluxer Compose bundle for release `2026.1124.80040`, the last release with this multi-container layout. `UPSTREAM.json` records the source and archive checksum. The three local Compose files add Unraid storage, Traefik, Cloudflare Tunnel, and call access.

## Requirements

- A Cloudflare-managed domain, such as `example.com`.
- Unraid with Docker Engine 25 or newer and Docker Compose 2.24.4 or newer. The ingress file uses inline Compose configs, which need Compose 2.23.1 or newer on any host.
- At least 2 CPU cores, 4 GB of memory for Fluxer, and 20 GB of free disk space. Uploads need more space.
- A public WAN address and router forwards for TCP 7881 and UDP 7882 to the NAS LAN address.

Fluxer publishes its [host requirements](https://fluxer.com/selfhost). Its current guides describe the single container only. The Compose version requirement comes from its [override syntax](https://docs.docker.com/reference/compose-file/merge/#replace-value). Install [Compose Manager Plus](https://github.com/mstrhakr/compose_plugin) if the Compose command is absent.

## Deploy

1. Copy this folder to `/mnt/user/appdata/fluxer`. Use a cache pool for appdata if available.

   Docker runs these files as root, so only root may change them. If you copied the folder over the network, fix its owner and permissions in the Unraid terminal before setup creates the data folder:

   ```bash
   chown -R root:root /mnt/user/appdata/fluxer
   chmod -R go-w /mnt/user/appdata/fluxer
   ```

   The plugin refuses a project folder that other users can change. See [Keep the project folder private](installation.md#keep-the-project-folder-private).

2. Run setup with your domain, certificate email, and NAS LAN address:

   ```bash
   cd /mnt/user/appdata/fluxer
   bash setup.sh chat.example.com admin@example.com 192.168.1.10
   ```

   Setup creates `.env`, empty token files, and data folders. It creates the application secrets once. It refuses to replace an existing `.env` file. The default data path is `/mnt/user/appdata/fluxer/data`. If you edit `.env` later, values can use single quotes, double quotes, or no quotes, as in Docker Compose. The last line for a setting counts.

3. Create a [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/). Copy its connector token. Create a separate DNS API token with **Zone:DNS:Edit** and **Zone:Zone:Read**, scoped to your domain. Traefik uses that token for its [DNS certificate challenge](https://go-acme.github.io/lego/dns/cloudflare/). Save both tokens with the hidden prompts:

   ```bash
   bash set-tokens.sh
   ```

4. Add your tunnel's public hostname with these settings:

   | Setting | Value |
   | --- | --- |
   | Public hostname | `chat.example.com` |
   | Service | `https://traefik:443` |
   | Origin Server Name | `chat.example.com` |
   | HTTP Host Header | Optional. Leave it empty, or use `chat.example.com` |
   | No TLS Verify | Off |

   These names must match `FLUXER_DOMAIN` in `.env`. Cloudflare documents the [origin settings](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/). The connector reaches Traefik through a private Docker network.

5. Start the stack:

   ```bash
   bash start.sh
   docker compose ps
   ```

   Wait for the services and certificate. `docker compose ps` shows each service and its health. `seaweedfs-init` exits with code 0 after success. Open your domain. Read `FLUXER_SETUP_TOKEN` from `.env` to create the first admin account. Choose username sign-in if you do not need email. Configure the router forwards below before the call test.

## Call access

`compose.voice-direct.yml` publishes TCP 7881 and UDP 7882 on the saved NAS LAN address. LiveKit uses STUN, an address discovery protocol, to detect its public IP address. The default is `FLUXER_LIVEKIT_USE_EXTERNAL_IP=true`. Call media bypasses Cloudflare Tunnel. No service publishes a web port on the NAS.

Create these router port forwards:

| WAN port | Protocol | Forward address | Forward port |
| --- | --- | --- | --- |
| 7881 | TCP | `192.168.1.10` | 7881 |
| 7882 | UDP | `192.168.1.10` | 7882 |

Use your actual NAS LAN address. Keep each external and internal port the same. UniFi documents [port forwarding](https://help.ui.com/hc/en-us/articles/235723207-UniFi-Gateway-Port-Forwarding). Test a call from a separate internet connection after the forwards are active.

LAN callers use the gateway's public address through hairpin NAT. UniFi enables [hairpin NAT](https://help.ui.com/hc/en-us/articles/30202160464023-Hairpin-NAT-in-UniFi) by default. If only LAN calls fail, check that behavior on your router.

If the gateway lacks a public WAN address, resolve double NAT or carrier-grade NAT before the call test. An upstream router may also need the same forwards. Carrier-grade NAT may require a public address from your ISP. See [UniFi public access guidance](https://help.ui.com/hc/en-us/articles/30076583334935-Setting-Up-Public-Access-to-Local-Resources-in-UniFi).

LiveKit documents its [call ports](https://docs.livekit.io/transport/self-hosting/ports-firewall/).

## Cloudflare settings

Enable WebSockets. Disable Rocket Loader and HTML caching for this hostname. Exclude Fluxer's API and WebSocket routes from browser challenges or external login screens. Use Fluxer's own account authentication. See the [Fluxer proxy guide](https://docs.fluxer.com/operator/reverse-proxy/).

Cloudflare limits uploads before they reach Fluxer. Free and Pro plans currently limit each upload to 100 MB. See [Cloudflare upload limits](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/4xx-client-error/error-413/).

## Traefik and the tunnel

Traefik reads one fixed route from `compose.ingress.yml`. It receives HTTPS requests for `FLUXER_DOMAIN` and passes them to the `edge` service. Traefik has no access to the Docker socket. It ignores the Traefik labels on `edge` in `compose.unraid.yml`. Cloudflare Tunnel connects to `https://traefik:443` with TLS verification on.

These optional `.env` settings apply to Traefik and Cloudflare Tunnel:

| Setting | Default | Purpose |
| --- | --- | --- |
| `FLUXER_TRAEFIK_MEMORY_LIMIT` | `384mb` | Memory limit for Traefik |
| `FLUXER_CLOUDFLARED_MEMORY_LIMIT` | `256mb` | Memory limit for Cloudflare Tunnel |
| `FLUXER_RESTART_POLICY` | `unless-stopped` | Restart policy, shared with the Fluxer services |
| `FLUXER_LOG_MAX_SIZE` and `FLUXER_LOG_MAX_FILE` | `10m` and `3` | Container log size, shared with the Fluxer services |

The Traefik and cloudflared images are pinned by tag and digest. Plugin releases update them.

## Supported Compose files

The plugin uses this `COMPOSE_FILE` list, which `setup.sh` writes to `.env`:

```text
docker-compose.yml:docker-compose.proxy.yml:compose.unraid.yml:compose.ingress.yml:compose.voice-direct.yml
```

The upstream `.env.example` also describes optional overlays: `tunnel.compose.yml`, `external-object-store.compose.yml`, `filesystem-object-store.compose.yml`, `kv-postgres.compose.yml`, `rust-server.compose.yml`, `ipv6.compose.yml`, and `external-voice.compose.yml`. The plugin package does not include them, and this project uses its own ingress file instead of `tunnel.compose.yml`. Copies of four overlays sit at the top of this repository, but the plugin never uses them. Get any overlay from the official bundle at `bundle_url` in [UPSTREAM.json](../UPSTREAM.json), for the same Fluxer release.

**Start Fluxer** uses the `COMPOSE_FILE` list from `.env`. The guided upgrade and **Restore backup** refuse any other list, and backup retention keeps those backups. Use the manual upgrade and restore steps below for such a project.

## VPN routing and certificates

Cloudflare Tunnel needs outbound TCP and UDP port 7844 to its [published tunnel addresses](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/). If an outbound VPN blocks this traffic, add a WAN exception for only those addresses and port 7844. Keep the VPN route for other NAS traffic.

LiveKit uses STUN to detect the public address. An outbound VPN can make it announce the VPN exit address instead of the gateway's WAN address. If STUN finds the VPN exit, set these values in `.env`:

```dotenv
FLUXER_LIVEKIT_NODE_IP=<WANIPv4>
FLUXER_LIVEKIT_USE_EXTERNAL_IP=false
```

Replace `<WANIPv4>` with the gateway's public IPv4 address. Apply the change with `cd /mnt/user/appdata/fluxer && docker compose up -d --no-deps livekit`. Update this address when the gateway's WAN address changes. With the default STUN setting, LiveKit finds the address only when it starts. After a WAN address change, restart it with `cd /mnt/user/appdata/fluxer && docker compose restart livekit`. Test the return route for call media from a separate internet connection. A destination-port exception for 7882 does not cover replies to clients on random ports. Keep other NAS applications on their existing VPN route.

Some VPNs block direct queries to authoritative DNS servers. The ingress file uses these Traefik options:

```text
--certificatesresolvers.dns-cloudflare.acme.dnschallenge.propagation.disableanschecks=true
--certificatesresolvers.dns-cloudflare.acme.dnschallenge.propagation.requireallrns=true
```

Traefik checks the challenge TXT record through all configured recursive resolvers instead. The certificate authority still validates the challenge. HTTPS certificate verification remains enabled. See [Traefik's DNS challenge options](https://doc.traefik.io/traefik/reference/install-configuration/tls/certificate-resolvers/acme/).

During testing, cached DNS misses behind an outbound VPN lasted longer than the default 120-second wait. The ingress file sets these environment variables for Traefik:

```dotenv
CLOUDFLARE_PROPAGATION_TIMEOUT=3600
CLOUDFLARE_POLLING_INTERVAL=10
```

This allows up to 3600 seconds for propagation, with a check every 10 seconds. Recursive TXT checks and certificate authority validation remain enabled. See [Lego's Cloudflare configuration](https://go-acme.github.io/lego/dns/cloudflare/#additional-configuration). Future certificate renewal through the VPN alone remains untested.

## Storage and updates

All eight Docker volumes use bind mounts under `FLUXER_DATA_DIR`. Traefik stores its certificates in that folder too. Keep `.env` and `secrets/` with your backups. Keep the database and application keys unchanged after first use.

The native plugin replaces a `compose.ingress.yml` from an earlier plugin version during **Start Fluxer**. It refuses any other changed ingress file. Replace a changed file with the bundled copy at `/usr/local/emhttp/plugins/fluxer/bundle/compose.ingress.yml` before you start Fluxer. This update does not change the database, application keys, or tokens.

The plugin can check for a supported bundled application upgrade each day at 04:00 in the NAS time zone. This setting is off by default. Clear **Enable automatic upgrades** and select **Save automatic upgrades** before a manual update or recovery. [Automatic upgrades](installation.md#automatic-upgrades-for-a-classic-install)

Use the guided upgrade for the supported source releases and default project layout. Use these manual steps for other releases, custom Compose files, external data, or a release that adds settings. [Guided upgrade](installation.md#upgrade-a-classic-install)

1. Download the target Fluxer Compose release to a separate folder. Read its release notes.
2. Compare the new Compose files, `Caddyfile`, and `.env.example` with the files in `/mnt/user/appdata/fluxer`. Check storage mounts, LiveKit settings, and port bindings. Note each active setting that the new `.env.example` adds. Prepare any override changes in the separate folder.
3. Stop the stack with **Stop Fluxer**, or with `cd /mnt/user/appdata/fluxer && docker compose stop` for a manual installation. Back up the complete project and any data outside it, including external object storage.
4. Copy the reviewed files into the project folder as root. Add the new settings to the existing `.env`. Generate a new secret with a command such as `openssl rand -hex 32`. Keep the same Compose project name, settings, and keys. Set `"release"` in `UPSTREAM.json` to the new Fluxer release. When the installed plugin bundles that release, copy `/usr/local/emhttp/plugins/fluxer/bundle/UPSTREAM.json` instead.
5. Run `cd /mnt/user/appdata/fluxer && docker compose config --quiet`. If it passes, start Fluxer. With the plugin, select **Start Fluxer**. It also turns automatic start and the scheduled upgrade check back on. Without the plugin, run `bash start.sh`. Check service health, then test sign-in, chat, uploads, and a call.

Settings reads the installed release from `UPSTREAM.json`. Without step 4, it shows the old release.

Upstream no longer documents upgrades of the classic layout. Its old Compose guide now leads to the [moving guide](https://docs.fluxer.com/operator/moving/). The guided upgrade and these steps keep a complete copy of the project, which includes the database and uploads in `data/`.

`FLUXER_TUNNEL_SUBNET` defaults to `172.30.90.0/24`. Change it before first start if that range overlaps another network. To change the NAS address, email, or domain, see [Change classic settings after setup](installation.md#change-classic-settings-after-setup).

### Recover from an upgrade

If an upgrade or restore reports a failure, read the status in **Settings > Fluxer** and the log in `/var/log/fluxer-unraid.log`. Scheduled upgrades write to that log too. [Messages and fixes](troubleshooting.md#messages-and-fixes)

If the upgrade failed before it changed the project, the project still holds the original release. The status ends with "Select Start Fluxer to resume the original release." when Fluxer had stopped. Correct the reported error, then select **Start Fluxer**. A restore that stopped before it changed the project works the same way.

If the status calls for recovery, use **Restore backup** in **Settings > Fluxer** with the complete backup made before the upgrade. The backup list shows the time and release. [Restore an upgrade backup](installation.md#restore-an-upgrade-backup)

Use the [manual restore steps](#restore-a-backup-by-hand) if the restore action is unavailable or the deployment uses custom storage. If you cannot identify a complete copy of the intended release and its data, follow the [troubleshooting guide](troubleshooting.md#request-support) before restarting.

Check the service status and open the instance to check your data. The restored instance contains data only through the backup time.

The [retention setting](installation.md#set-a-backup-retention-period) applies to complete backups the plugin marks for cleanup. A project preserved by a restore stays available for manual recovery.

### Restore a backup by hand

The guided upgrade saves its copy in a `backup-XXXXXX/project` folder under `/mnt/user/appdata/fluxer-upgrades`. **Deployment backup** shows the path once the copy is complete. An upgrade that stopped before that point did not change the project. **Restore backup** moves the project it replaces to a `displaced-XXXXXX/project` folder. **Preserved projects** lists those folders.

A backup from before a NAS address change cannot start on this NAS. Settings lists it as unavailable and never changes its settings. You can set `FLUXER_NAS_IP` in the backup's own `.env`, such as `/mnt/user/appdata/fluxer-upgrades/backup-XXXXXX/project/.env`, to the current address. **Restore backup** then accepts it. Cleanup no longer removes that backup, so delete it yourself when you no longer need it. You can also restore by hand and change the address in step 5.

1. Stop the Fluxer containers. While recovery is pending, automatic start stops the containers that Docker restarts at boot. It leaves them running when one belongs to another folder. Check the **Docker** tab, or list them with `docker ps --filter label=com.docker.compose.project=fluxer`.
2. Move the failed project folder aside for diagnosis, such as with `mv /mnt/user/appdata/fluxer /mnt/user/appdata/fluxer-failed`. If the project folder is a ZFS dataset or another separate file system, `mv` fails. Use `zfs rename` for a dataset, or move the folder contents instead of the folder.
3. Restore the complete backup to the original project path with its file permissions, such as with `cp -a /mnt/user/appdata/fluxer-upgrades/backup-XXXXXX/project /mnt/user/appdata/fluxer`. If the project folder is a dataset that you emptied, copy the contents with `cp -a /mnt/user/appdata/fluxer-upgrades/backup-XXXXXX/project/. /mnt/user/appdata/fluxer/` instead. Restore external data from the matching backup if the deployment uses it.
4. Check that `UPSTREAM.json` identifies the release of the backup. Run `docker compose config --quiet` in the restored project. Check that the data path points to the restored data.
5. If the backup uses a LAN address that the NAS no longer has, set `FLUXER_NAS_IP` in the restored `.env` to the current address. Change the router forwards too.
6. If `/mnt/user/appdata/fluxer-upgrades/pending` exists, remove only that marker after these checks pass. It holds a short record of the operation that needs recovery. Settings then stops showing recovery, and **Start Fluxer**, **Save tokens**, and **Upgrade Fluxer** work again. After a failed upgrade, the upgrade card says "A previous upgrade failed and its recovery marker was removed. Check the project, then start Fluxer or retry the upgrade." Select **Start Fluxer** to start the restored release.

## Checks

This section is the test record for the package. The other guides link here.

Local checks cover the upstream archive checksum, script syntax, secret creation, key formats, and protection against a second setup. The merged Compose configuration binds both call ports to the saved NAS address. The automated tests cover the upgrade, restore, retention, and scheduled upgrade flows with a simulated Docker. They also cover the single container setup, Start, upgrades, backups, restores, and the move. They do not replace a test on Unraid.

| Area | Result |
| --- | --- |
| Settings page and 21 container health checks | Passed after the beta `2026.11.03.6` management update on Unraid 7.3.4, with Fluxer `2026.1102.205049` |
| Public HTTPS setup wizard, discovery, API, app readiness, and Gateway handshake | Passed HTTP and browser checks with beta `2026.11.03.5` |
| Voice and video | The operator reports success |
| Text chat | Unconfirmed after a possible desktop delay |
| Certificate renewal through the VPN alone | Not yet tested |
| Plugin update from 2026.11.15.2, **Start Fluxer**, and 21 container health checks | Passed with a test build of 2026.12.02.2 on Unraid 7.3.4 on December 2, 2026. Start replaced the managed ingress file and recreated Traefik and Cloudflare Tunnel. |
| Guided upgrade from Fluxer `2026.1114.195738` to `2026.1124.80040` | Passed twice on December 2, 2026. Each run took 63 to 93 seconds, with about one minute offline. |
| Backup restore | Passed on December 2, 2026. It restored `2026.1114.195738` from the upgrade backup in 93 seconds and kept the replaced project. |
| Guided upgrade from Fluxer `2026.1102.205049` | Not yet tested on Unraid |
| Automatic start after Docker starts | Passed for the single container on December 3, 2026, after an array start and after a reboot. Fluxer was healthy within a minute each time. Not yet tested for a classic install. |
| Backup retention and the daily cleanup | Not yet tested on Unraid |
| Automatic upgrades and the daily upgrade check | Not yet tested on Unraid |
| Daily certificate check and alert | Not yet tested on Unraid |
| Move from a classic install with **Check the move** and **Move Fluxer** | Passed on December 2, 2026, with a test build of the next release on Unraid 7.3.4. It moved Fluxer `2026.1124.80040` to `2026.1201.184727` in 68 seconds, with about one minute offline, onto a ZFS pool. It copied one changed setting. The messages, users, and communities were all there. |
| Cloudflare route change to `http://fluxer:8080` and public checks | Passed on December 2, 2026. `/.well-known/fluxer`, `/_ready`, `/`, and `/api/v1/_health` returned HTTP 200. |
| **Finish the move** | Passed on December 2, 2026. It removed the 23 old containers, their Docker volume records, the three old networks, and the old images, and kept the old data folder. |
| **Back up now** in the single container | Passed on December 2, 2026, in 10 seconds with a short maintenance page. |
| Search reindex after the move | **Reindex everything** fails in Fluxer `2026.1201.184727` with "Meilisearch adapter not initialised". A threads reindex on a community's page first works around it. See [Check your instance](moving.md#check-your-instance). |
| **Undo the move** | Not yet tested on Unraid |
| Single container setup on a new install, Stop, and automatic start | Not yet tested on Unraid |
| Stop before Unraid stops Docker, at an array stop, at a reboot, and in **Settings > Docker** | Passed on December 3, 2026, with a test build of the next release on Unraid 7.3.4, with Fluxer `2026.1201.184727` in the single container. At an array stop from the **Main** page, the stop got 140 seconds. It stopped Fluxer in 3 seconds, before Unraid stopped Docker. At a reboot, the stop saw the shutdown and got 22 seconds, because the steps before it, mostly a VM stop, had used 28 seconds of the 90-second time-out. It stopped Fluxer in 2 seconds. The array stop ended 48 seconds into the time-out, with no forced shutdown. Each time, the database log showed a clean shutdown, automatic start brought Fluxer back, and `/.well-known/fluxer`, `/_ready`, `/`, and `/api/v1/_health` returned HTTP 200. Turning Docker off in **Settings > Docker** ran the same stop. It got 140 seconds and stopped Fluxer in 2 seconds, with a clean database shutdown. When Docker was turned on again, automatic start brought Fluxer back. |
| Single container upgrade, scheduled backups, backup copies, and restore | Not yet tested on Unraid |

The public HTTPS setup wizard loads. These public checks passed. On December 2, 2026, the first three also returned HTTP 200 after each Start, upgrade, and restore.

| Check | Observed result |
| --- | --- |
| `/.well-known/fluxer` | HTTP 200 |
| `/api/_health` | HTTP 200 with the classic containers. The single container serves it at `/api/v1/_health` and returns 404 here. |
| `/_ready` | HTTP 200 |
| `/gateway` WebSocket | HTTP 101, then opcode 10 Hello with a 41250 ms heartbeat interval |

The operator reports are separate from the public checks above. The beta was submitted to Community Applications on November 3, 2026. This repository records no Apps approval.
