# Move Fluxer to the single container

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[Documentation](README.md) · [Installation](installation.md) · [Troubleshooting](troubleshooting.md)

Fluxer now ships as one container with its own database. From release `2026.1127`, upstream publishes only the image `ghcr.io/fluxerapp/fluxer`. Fluxer `2026.1124.80040` is the last release of the old set of containers, and it gets no more releases or security fixes.

This guide moves a classic install, the old containers in `/mnt/user/appdata/fluxer`, to the single container with **Settings > Fluxer**. The move keeps your messages, uploads, users, settings, and keys. You can undo it until you select **Finish the move**.

## What changes

| | Classic install | Single container |
| --- | --- | --- |
| Containers | About 23 services, Traefik, and Cloudflare Tunnel | `fluxer` and `fluxer-cloudflared` |
| Project folder | `/mnt/user/appdata/fluxer` | `/mnt/user/appdata/fluxer-container` |
| Data | `/mnt/user/appdata/fluxer/data` | A data folder that you choose on a pool, such as `/mnt/cache/appdata/fluxer-data` |
| Cloudflare route | HTTPS `traefik:443` with an origin server name | HTTP `fluxer:8080` |
| Cloudflare credentials | Tunnel token and DNS API token | Tunnel token only |
| Settings | `.env` | `fluxer.env` |
| Backups | A copy of the project at each upgrade, in `fluxer-upgrades` | Fluxer's own scheduled backups in the data folder, with an optional copy folder |

The voice ports stay TCP 7881 and UDP 7882 on the same NAS LAN address. Your router forwards need no change, unless the old containers used other voice ports. See [Settings that the move copies](#settings-that-the-move-copies). Search starts empty after the move, so you reindex it once in the admin panel.

## Before you move

The move needs:

- A classic install on Fluxer `2026.1124.80040`. Upgrade to it first with **Upgrade Fluxer**. See [Upgrade a classic install](installation.md#upgrade-a-classic-install).
- No pending recovery from an upgrade or restore.
- The standard classic layout: the plugin's Compose file list in `.env`, and the data in `/mnt/user/appdata/fluxer/data`.
- A saved Cloudflare Tunnel token.
- Docker Engine 25 or newer and Docker Compose 2.24.4 or newer. Update **Compose Manager Plus** in **Plugins** for a newer Compose.
- No other containers named `fluxer` or `fluxer-cloudflared`.
- A new or empty data folder on a pool or an array disk. See [Choose the data folder](installation.md#choose-the-data-folder).
- Free space. The new data folder needs twice the size of the old database, cache, message queue, and uploads, plus 2 GiB. That is the `postgres-data`, `valkey-data`, `nats-data`, and `seaweedfs-data` folders in `/mnt/user/appdata/fluxer/data`. The backup of the old containers in `/mnt/user/appdata/fluxer-upgrades` needs the size of the project plus 10%, and at least 2 GiB more. When both are on the same pool, it needs both amounts.
- A maintenance window. Fluxer is offline for a few minutes, or up to about half an hour with many uploads. It stays offline until you change the Cloudflare route.

Keep a separate backup on another disk before you move.

## Check the move

1. Open **Settings > Fluxer**. Find **Move to the single container**.
2. Check **Data folder**. Settings suggests `appdata/fluxer-data` on the pool of your `appdata` share, such as `/mnt/cache/appdata/fluxer-data`. Enter another new or empty folder if you want.
3. Select **Check the move**. The check measures the old data, so it can take a few minutes. It changes nothing.
4. Read the result.

The result shows:

- "The move can start. Fluxer 2026.1124.80040 moves to Fluxer *release* in *folder*." or "Fix the problems below, then check the move again."
- **Problems**: each problem stops the move. [Move problems](troubleshooting.md#move-problems) lists them with what to do.
- **Notes**: the route change, the search reindex, how long Fluxer is offline, a note for an array disk, and a note when the old containers use other voice ports.
- **Space needed** and **Free space** for the data folder.
- The settings that the move copies to `fluxer.env`, and the settings that it leaves out.

**Move Fluxer** stays unavailable until the check passes for the folder in the field. Check again after you change the folder.

### Settings that the move copies

The move compares the old `.env` with the defaults of the classic release. It copies each setting that you changed and that starts with `FLUXER_`, such as your email settings, to `fluxer.env`.

It never copies or lists:

- The passwords and keys that classic setup made, and the setup token. Fluxer's import keeps the keys that it needs inside the data folder.
- The domain and the NAS LAN address. The move writes them itself.
- The settings of the old database, cache, message queue, object store, search, edge, images, memory limits, restart policy, and logs. The single container runs its own.
- `COMPOSE_FILE`, `FLUXER_DATA_DIR`, `FLUXER_ACME_EMAIL`, `TRAEFIK_NETWORK`, and `FLUXER_TUNNEL_SUBNET`.

It leaves out, and lists, these changed settings:

- Settings that do not start with `FLUXER_`.
- Values with a single quote or a line break, which `fluxer.env` cannot hold.
- Values with `$` outside single quotes. Docker Compose replaced that part with another value, so the text in `.env` is not what Fluxer used.
- Settings that the new release no longer reads. The move finds these after it downloads the new image.
- `FLUXER_LIVEKIT_TCP_PORT` and `FLUXER_LIVEKIT_UDP_PORT` when they differ from 7881 and 7882. The single container publishes TCP 7881 and UDP 7882 only, so LiveKit on other ports would get no calls.

When the old containers use other voice ports, the check adds a note: "The old containers use other voice ports than 7881 and 7882. The single container uses TCP 7881 and UDP 7882, so forward these ports to the NAS in your router after the move. To keep your ports, add FLUXER_LIVEKIT_TCP_PORT and FLUXER_LIVEKIT_UDP_PORT to fluxer.env and publish the same port numbers on both sides in compose.override.yaml." Change the router forwards, or keep your ports with both settings and an override, as in [Make local changes](installation.md#make-local-changes).

Add the left-out settings that you still need to `/mnt/user/appdata/fluxer-container/fluxer.env` after the move. The **Finish the move** box lists them again.

## Move Fluxer

1. Select **Move Fluxer** and confirm.
2. Wait for the move to finish. The **Move in progress** box shows the step. You can close the page and come back later.

The move runs these steps:

| Step | What happens | Fluxer |
| --- | --- | --- |
| `preparing` | Writes `/mnt/user/appdata/fluxer-container` with the old domain, NAS LAN address, tunnel token, copied settings, and automatic upgrade setting. Creates the data folder. | Runs in the old containers |
| `pulling` | Downloads the Fluxer and cloudflared images. Checks the settings with `fluxerd check-config`. | Runs in the old containers |
| `stopping` | Stops the old containers and turns off their automatic start. | Offline from here |
| `backing_up` | Saves a complete copy of the old project in `/mnt/user/appdata/fluxer-upgrades`, like a classic upgrade. | Offline |
| `importing` | Starts the old database, cache, message queue, and object store. `fluxerd import` copies their data into an archive in the `backups` folder of the new data folder. | Offline |
| `restoring` | Restores that archive into the data folder with `fluxerd restore`. Copies the old certificates. | Offline |
| `starting` | Stops the old containers again, starts the single container, and waits up to 15 minutes until it is healthy. | Runs in the single container |

When the move succeeds, the page says "Fluxer runs in the single container. Change the Cloudflare Tunnel route to HTTP fluxer:8080, sign in and check your messages, reindex search in the admin panel, then select Finish the move." The single container starts after a reboot. The old containers do not.

Each step also writes a dated `Move:` line to `/var/log/fluxer-unraid.log`.

## Change the Cloudflare route

The plugin cannot change the route for you. Fluxer is offline until you change it.

1. Open your tunnel in Cloudflare's **Networking > Tunnels** page or the Zero Trust tunnel page.
2. Edit the published application or public hostname route of your Fluxer domain.
3. Set **Service type** to `HTTP` and **URL** to `fluxer:8080`.
4. Clear **Origin Server Name** if it is set. It applies to HTTPS only.
5. Save the route.

You can also add a second route for the same domain with `http://fluxer:8080` and drag it above the old route. Cloudflare sends each request to the first route that matches, so the old route stops getting traffic. Keep it below the new one until you finish the move. If you undo the move, put the old route back on top. Delete it after **Finish the move**.

| Setting | Before the move | After the move |
| --- | --- | --- |
| Service | `https://traefik:443` | `http://fluxer:8080` |
| Origin Server Name | Your Fluxer domain | Empty |

The tunnel itself stays the same. The `fluxer-cloudflared` container connects with the same token. The **Cloudflare Tunnel route** box on **Settings > Fluxer** shows the new values.

## Check your instance

1. Open Fluxer and sign in with your existing account. The moved instance has its admin accounts, so **Show setup token** says "The admin account exists, so the setup token no longer works. Sign in with that account."
2. Check that your communities, messages, and uploads are there. Test a call.
3. Rebuild search. Search shows no results until the reindex finishes.
   1. In the admin panel, open **Guilds**, open one of your communities, and reindex its threads. In Fluxer `2026.1201.184727`, **Reindex everything** fails with "Meilisearch adapter not initialised" in the Fluxer log until a threads reindex has run once.
   2. Open **Search Index** and select **Reindex everything**.
   3. Search for a message you know. If it is missing, select **Reindex Channel Messages** on each community's page.
4. Add the settings that the move left out to `fluxer.env`, then select **Start Fluxer** to apply them.
5. Check the backup settings under **Backups**, and set a copy folder on another disk. See [Storage and backups](installation.md#storage-and-backups).

Until you finish the move, the status box ends with "Finish the move in Settings > Fluxer when you have checked your instance." Start, Stop, upgrades, and backups already work for the single container.

## Finish the move

Select **Finish the move** in the **Finish the move** box and confirm. Fluxer must run and be healthy.

Finish does this:

- It first saves a backup of Fluxer in the single container, like **Back up now**. Fluxer shows a maintenance page while it copies. If the backup fails, Finish stops and changes nothing else, so you can still undo the move.
- It removes the old containers and their network with `docker compose down`. When every Docker volume of the old project binds a folder, it also removes those volume entries. The folders and files stay. Otherwise it keeps the volumes and names them in the log.
- It removes the Docker images that only the old containers used.
- It renames `/mnt/user/appdata/fluxer/.env` to `.env.moved`, so the plugin no longer sees a classic install.
- It deletes the import archive from the `backups` folder of the data folder. The backup from the first step replaces it.

The result says "The move is finished. The old files stay in /mnt/user/appdata/fluxer and /mnt/user/appdata/fluxer-upgrades. Delete them when you no longer need them, and delete the Cloudflare DNS token you made for Traefik." After this, you cannot undo the move.

When you no longer need the old data, delete the old folders in the Unraid terminal:

```bash
rm -rf /mnt/user/appdata/fluxer /mnt/user/appdata/fluxer-upgrades
```

Then delete the DNS API token in Cloudflare.

## Undo the move

Before you finish the move, you can go back to the old containers. Select **Undo the move** and confirm.

Undo first checks the old project folder `/mnt/user/appdata/fluxer`, as **Start Fluxer** does. If other users can change it, Undo stops before it changes anything. The message shows the command that fixes the permissions. See [Project folder permissions](troubleshooting.md#project-folder-permissions).

Undo does this:

1. It stops the single container.
2. It renames the new data folder to *folder*`.undone-`*YYYYMMDD-HHMMSS*, so the same path is free for a later move.
3. It starts the old containers and waits up to 10 minutes. It turns their automatic start back on when they had it before the move.

The result says "Fluxer runs in the old containers again. Change the Cloudflare Tunnel route back to HTTPS traefik:443 with the origin server name *domain*. Anything posted after the move is gone." Change the route back as in [Classic HTTPS tunnel route](installation.md#classic-https-tunnel-route).

The renamed folder keeps the data of the single container. Delete it when you no longer need it. The files in `/mnt/user/appdata/fluxer-container` stay but are not used. A later move replaces them. To try again, select **Check the move**.

## When the move fails

A move that fails puts things back by itself. It:

- removes the new containers with `docker compose down`,
- renames the data folder to *folder*`.failed-`*YYYYMMDD-HHMMSS* when the move wrote anything into it,
- starts the old containers again when they ran or had automatic start before the move, and turns their automatic start back on.

The message starts with the step, such as "The move failed while copying the data from the old containers." It gives the reason and says what runs now, such as "Fluxer runs in the old containers again." Unraid sends the alert "Fluxer move failed".

1. Read the `Move:` lines and the Docker output in `/var/log/fluxer-unraid.log`. When Fluxer did not start in the single container, the log also holds the last 200 lines of its container log, after "The last lines of the log of Fluxer *release* in the single container follow."
2. Correct the cause. [Move failures](troubleshooting.md#move-failures) lists the reasons.
3. If the message says "The old containers did not start again.", check them in the **Docker** tab and select **Start Fluxer**. The plugin starts them only from a project folder that other users cannot change. If they can, the log says so with the command that fixes the permissions.
4. Select **Check the move**, then **Move Fluxer** again.

Delete the `.failed-` folder when you no longer need it. The Cloudflare route stays HTTPS `traefik:443`, because the old containers run again.

## When the move was interrupted

A power loss or a reboot can stop the move before it finishes. The page then shows **Move stopped**, and the status says "The move stopped before it finished. Select Undo the move in Settings > Fluxer." Start, Stop, and the other actions refuse with the same message. Automatic start does nothing and sends the alert "Fluxer did not start".

Select **Undo the move** in the **Move stopped** box. Undo also stops any old containers that still run, then works as in [Undo the move](#undo-the-move). Afterwards, check the move and move again.

## Where the old backup stays

The move saves a complete copy of the old project in a `backup-XXXXXX` folder in `/mnt/user/appdata/fluxer-upgrades`. While the old containers are active, after an undo or a failed move, **Restore from backup** lists it like any upgrade backup. See [Restore an upgrade backup](installation.md#restore-an-upgrade-backup).

Backup cleanup for classic installs keeps running after the move. It always keeps the most recent backup, which is the one the move made. It removes older classic backups after the retention period, 30 days by default. Finish keeps all of them. Delete the folder yourself when you no longer need it.

## Move by hand

If the check says that the old containers use a custom Compose file list or keep their data elsewhere, the guided move cannot help. Follow upstream's [Move by hand with docker compose](https://docs.fluxer.com/operator/moving/#move-by-hand-with-docker-compose). The plugin then does not manage the new instance.
