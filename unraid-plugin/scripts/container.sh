#!/bin/bash
# fluxerctl sources this library after the classic libraries. It runs Fluxer as upstream's single
# container ("container" layout) in container_dir, next to the classic project in project_dir.
# From fluxerctl: container_dir, project_dir, plugin_dir, lock_file, lock_owned, start_timeout, fail
# (which also sets operation_failure), notify_failure, env_value, compose_available, check_runtime,
# lock_held, action_step, action_message, action_name, refused_info and the test settings container_pools_dir,
# container_shares_dir, container_data_owner, container_poll_interval and container_wait_cap.
# From upgrade.sh: upgrade_mount_root, valid_release, release_before and upgrade_free_space.
# From retention.sh: retention_array_available. From redact.sh: redact_output.
# fluxerctl opens file descriptor 8 on its standard output, the log. Functions here write log lines
# and Docker output to it, so a caller that captures standard output never captures the log.
# shellcheck disable=SC2154

container_bundle="$plugin_dir/container"
container_state_dir="$container_dir/.unraid"
container_move_file="$container_state_dir/move.json"
container_operation_file="$container_state_dir/operation.json"
# shellcheck disable=SC2034 # fluxerctl and auto-upgrade.sh use this marker.
container_autostart_file="$container_state_dir/autostart"
container_initialized_file="$container_state_dir/initialized"
container_backups_file="$container_state_dir/backups.json"
# The SHA256 of the bundled compose.yaml that the plugin wrote last. A file with it has no changes of the owner.
container_compose_record="$container_state_dir/compose.yaml.sha256"
container_token_file="$container_dir/secrets/cloudflare-tunnel-token"
container_project=fluxer-container
container_stop_timeout=130
# Fluxer names its backups fluxer-<domain>-<YYYYMMDD-HHMMSS UTC>[-n].tar.zst.
container_backup_pattern='^fluxer-[a-z0-9.-]+-([0-9]{8})-([0-9]{6})(-([0-9]+))?\.tar\.zst$'
container_archive_pattern='^/var/lib/fluxer/backups/[A-Za-z0-9._-]+\.tar\.zst$'
container_restore_hint='go back to the backup from before the upgrade with fluxerd restore '
container_plugin_backups_kept=3
# Fluxer needs this much free space in the data folder for an upgrade, in KiB, on top of the room for the
# database backup that it makes before a newer release starts on older data.
container_upgrade_space=2097152
container_busy_message='Another Fluxer operation is in progress. Wait for it to finish.'
container_interrupted_message='The move stopped before it finished. Select Undo the move in Settings > Fluxer.'
# The move adds the classic settings and secrets files to this list, so redact_output hides them too.
container_redact_extra=()
# The label of the dated log lines that the current action writes.
container_log_label=Start
container_data=''
# The file name of the backup that a restore uses. The plugin never deletes it as an older plugin backup.
container_backup_protected=''

container_log() { printf '%s %s: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" "$2" >&8; }

# Sets container_redact_files to the files whose secret values redact_output hides.
container_redact_list() {
  local data
  container_redact_files=("$container_dir/.env" "$container_dir/fluxer.env" "$container_token_file")
  if data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) && [[ -n "$data" ]]; then
    # Fluxer keeps the passwords and keys that it makes in this file.
    container_redact_files+=("$data/secrets.env")
  fi
  container_redact_files+=("${container_redact_extra[@]}")
  return 0
}

# Runs a command and writes its output, without secret values, to the log. Returns its status.
# The command reads the caller's standard input, as in: container_logged docker ... < file
container_logged() {
  container_redact_list
  "$@" 2>&1 | redact_output "${container_redact_files[@]}" >&8
}

# Runs a command, prints its standard output and writes its errors, without secret values, to the log.
container_capture() {
  container_redact_list
  { "$@" 2>&1 1>&3 3>&- | redact_output "${container_redact_files[@]}" >&8; } 3>&1
}

# Writes text, without secret values, to the log.
container_log_text() {
  container_redact_list
  redact_output "${container_redact_files[@]}" <<< "$1" >&8
}

# ---------------------------------------------------------------------------------------------
# Layout

# Prints the state in move.json, unknown for a record that cannot be read, or nothing without one.
container_move_state() {
  local state=''
  [[ -e "$container_move_file" || -L "$container_move_file" ]] || return 0
  if [[ -f "$container_move_file" && ! -L "$container_move_file" ]] && command -v jq >/dev/null; then
    state=$(jq -r 'select(type == "object") | .state | strings' "$container_move_file" 2>/dev/null) || state=''
  fi
  case "$state" in
    running|moved|finished|failed|undone) printf '%s' "$state" ;;
    *) printf 'unknown' ;;
  esac
  return 0
}

# Prints none, classic, container, moving, moved or move_interrupted.
# A process that holds the lock reads a running move as move_interrupted, unless it runs the move
# itself and sets move_active=true.
fluxer_layout() {
  local state
  state=$(container_move_state)
  case "$state" in
    running)
      if [[ "${move_active:-false}" == true ]]; then
        printf 'moving'
      elif [[ "${lock_owned:-false}" != true ]] && lock_held; then
        printf 'moving'
      else
        printf 'move_interrupted'
      fi
      ;;
    unknown) printf 'move_interrupted' ;;
    moved) printf 'moved' ;;
    finished) printf 'container' ;;
    failed|undone) printf 'classic' ;;
    *)
      if [[ -f "$container_dir/fluxer.env" ]]; then
        printf 'container'
      elif [[ -f "$project_dir/.env" ]]; then
        printf 'classic'
      else
        printf 'none'
      fi
      ;;
  esac
  return 0
}

container_layout_active() { [[ "$1" == container || "$1" == moved ]]; }

# Fails unless the single container is the active layout.
container_require_layout() {
  local layout
  layout=$(fluxer_layout)
  case "$layout" in
    container|moved) return 0 ;;
    moving) fail "$container_busy_message" ;;
    move_interrupted) fail "$container_interrupted_message" ;;
    classic) fail 'Fluxer runs in the old containers. Move it to the single container first.' ;;
    *) fail 'Set up Fluxer in Settings > Fluxer first.' ;;
  esac
}

# ---------------------------------------------------------------------------------------------
# Small helpers

container_real_path() {
  local parent
  if [[ -d "$container_dir" ]]; then
    (cd -- "$container_dir" && pwd -P)
    return $?
  fi
  parent=$(cd -- "$(dirname -- "$container_dir")" && pwd -P) || return 1
  printf '%s/%s' "$parent" "${container_dir##*/}"
}

# Prints the JSON object in a plugin state file, or {}.
container_read_json() {
  if [[ -f "$1" && ! -L "$1" && -O "$1" ]] && command -v jq >/dev/null; then
    jq -ce 'select(type == "object")' "$1" 2>/dev/null && return 0
  fi
  printf '{}'
}

# Writes JSON, or another line of text, to a file in the private state folder with a temporary file and a rename.
container_write_json() {
  local file=$1 json=$2 temporary
  container_state_ready || return 1
  [[ ! -L "$file" && ( ! -e "$file" || -f "$file" ) ]] || return 1
  temporary=$(mktemp "$container_state_dir/.state-XXXXXX") || return 1
  if ! printf '%s\n' "$json" > "$temporary" || ! chmod 600 -- "$temporary" || ! mv -f -- "$temporary" "$file"; then
    rm -f -- "$temporary"
    return 1
  fi
  return 0
}

# Creates the private state folder when the Fluxer folder exists.
container_state_ready() {
  [[ -d "$container_dir" && ! -L "$container_dir" ]] || return 1
  if [[ ! -e "$container_state_dir" && ! -L "$container_state_dir" ]]; then
    mkdir -m 700 -- "$container_state_dir" 2>/dev/null || return 1
  fi
  [[ -d "$container_state_dir" && ! -L "$container_state_dir" && -O "$container_state_dir" ]]
}

# Writes an empty marker file in the state folder.
container_mark() {
  container_state_ready || return 1
  [[ ! -L "$1" ]] || return 1
  : > "$1" && chmod 600 -- "$1"
}

container_valid_request_id() { [[ -z "$1" || "$1" =~ ^[0-9a-f]{32}$ ]]; }

# Succeeds for a folder that holds nothing but the folders that file systems add by themselves.
container_folder_empty() {
  local found
  found=$(find "$1" -mindepth 1 -maxdepth 1 ! -name lost+found ! -name .zfs ! -name .snapshots -print -quit 2>/dev/null) || return 1
  [[ -z "$found" ]]
}

# Succeeds when the path is the folder or inside it.
container_path_inside() { [[ "$1" == "$2" || "$1" == "$2/"* ]]; }

# Prints the size of the files in a folder in KiB, as fluxerd counts it: the file sizes, not the blocks
# that a compressed file system uses.
container_size_kib() {
  local size
  size=$( { du -s --apparent-size -k -- "$1" 2>/dev/null || true; } | awk 'NR == 1 { print $1 }')
  [[ "$size" =~ ^[0-9]+$ ]] || return 1
  printf '%s\n' "$size"
}

# Succeeds when the path is the folder or inside it, also when one of them reaches the same folder
# through a user share, as /mnt/user/appdata/x reaches /mnt/cache/appdata/x.
container_same_folder_or_inside() {
  local path=$1 folder real root=$upgrade_mount_root prefix device
  real=$(realpath -m -- "$2" 2>/dev/null) || real=$2
  for folder in "$2" "$real"; do
    if container_path_inside "$path" "$folder"; then return 0; fi
    for prefix in user user0; do
      if [[ "$folder" == "$root/$prefix/"* && "$path" == "$root/"* ]]; then
        device=${path#"$root/"}
        device=${device%%/*}
        if container_path_inside "$path" "$root/$device/${folder#"$root/$prefix/"}"; then return 0; fi
      fi
      if [[ "$path" == "$root/$prefix/"* && "$folder" == "$root/"* ]]; then
        device=${folder#"$root/"}
        device=${device%%/*}
        if container_path_inside "$root/$device/${path#"$root/$prefix/"}" "$folder"; then return 0; fi
      fi
    done
  done
  return 1
}

# Prints the sort key of a backup file name: its UTC time and its number.
container_backup_key() {
  [[ "$1" =~ $container_backup_pattern ]] || return 1
  printf '%s%s-%09d\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "$((10#${BASH_REMATCH[4]:-0}))"
}

# Prints the UTC time of a backup file name in seconds since 1970.
container_backup_epoch() {
  local stamp
  [[ "$1" =~ $container_backup_pattern ]] || return 1
  stamp=${BASH_REMATCH[1]}${BASH_REMATCH[2]}
  date -u -d "${stamp:0:4}-${stamp:4:2}-${stamp:6:2} ${stamp:8:2}:${stamp:10:2}:${stamp:12:2}" +%s 2>/dev/null
}

# Prints the time of a backup in the time zone of the NAS.
container_backup_local_time() {
  local epoch
  epoch=$(container_backup_epoch "$1") || { printf '%s' "$1"; return 0; }
  date -d "@$epoch" '+%Y-%m-%d %H:%M %Z'
}

# ---------------------------------------------------------------------------------------------
# Bundle, settings files and privacy

# Sets bundled_release, bundled_image and bundled_cloudflared from the bundled release.json.
container_read_bundle() {
  local file="$container_bundle/release.json" values image_pattern cloudflared_pattern
  bundled_release=''
  bundled_image=''
  bundled_cloudflared=''
  [[ -f "$file" && ! -L "$file" ]] && command -v jq >/dev/null || return 1
  values=$(jq -er 'select(type == "object") | [.release, .image, .cloudflared] |
    select(all(.[]; type == "string")) | @tsv' "$file" 2>/dev/null) || return 1
  IFS=$'\t' read -r bundled_release bundled_image bundled_cloudflared <<< "$values"
  image_pattern='^ghcr\.io/fluxerapp/fluxer:([0-9.]+)@sha256:[0-9a-f]{64}$'
  cloudflared_pattern='^cloudflare/cloudflared:[0-9.]+@sha256:[0-9a-f]{64}$'
  valid_release "$bundled_release" && [[ "$bundled_image" =~ $image_pattern ]] &&
    [[ "${BASH_REMATCH[1]}" == "$bundled_release" && "$bundled_cloudflared" =~ $cloudflared_pattern ]]
}

# Prints a value for fluxer.env, in single quotes when it has spaces or special characters.
# Fails for a value with a single quote or a line break, which fluxer.env cannot hold safely.
container_env_quote() {
  local value=$1
  [[ "$value" != *"'"* && "$value" != *$'\n'* && "$value" != *$'\r'* ]] || return 1
  if [[ "$value" =~ ^[A-Za-z0-9._/:@+,=-]*$ ]]; then
    printf '%s' "$value"
  else
    printf "'%s'" "$value"
  fi
}

# Usage: container_env_set FILE KEY VALUE [KEY VALUE]...
# Replaces the first line of each key in place, drops later lines of that key and keeps every
# other line. Adds missing keys at the end. Writes a temporary file and renames it.
container_env_set() {
  local file=$1 line key quoted temporary folder
  local -A values=() written=()
  local -a order=()
  shift
  while (( $# >= 2 )); do
    [[ "$1" =~ ^[A-Z][A-Z0-9_]*$ ]] || return 1
    quoted=$(container_env_quote "$2") || return 1
    values[$1]=$quoted
    order+=("$1")
    shift 2
  done
  (( $# == 0 )) || return 1
  [[ -f "$file" && ! -L "$file" ]] || return 1
  folder=$(dirname -- "$file")
  temporary=$(mktemp "$folder/.fluxer-env-XXXXXX") || return 1
  {
    while IFS= read -r line || [[ -n "$line" ]]; do
      key=${line%%=*}
      if [[ "$line" == *=* && -n "${values[$key]+set}" ]]; then
        [[ -z "${written[$key]+set}" ]] || continue
        printf '%s=%s\n' "$key" "${values[$key]}"
        written[$key]=1
        continue
      fi
      printf '%s\n' "$line"
    done < "$file"
    for key in "${order[@]}"; do
      [[ -n "${written[$key]+set}" ]] && continue
      printf '%s=%s\n' "$key" "${values[$key]}"
      written[$key]=1
    done
  } > "$temporary" || { rm -f -- "$temporary"; return 1; }
  if ! chmod 600 -- "$temporary" || ! mv -f -- "$temporary" "$file"; then
    rm -f -- "$temporary"
    return 1
  fi
  return 0
}

# Writes the Compose values file .env. It holds no secrets. Upgrades keep FLUXER_DATA_FOLDER and FLUXER_NAS_IP,
# and Start changes only CLOUDFLARED_IMAGE, with container_update_cloudflared.
# Usage: container_write_compose_env FILE RELEASE IMAGE CLOUDFLARED DATA_FOLDER NAS_IP
container_write_compose_env() {
  local file=$1 temporary
  temporary=$(mktemp "$(dirname -- "$file")/.compose-env-XXXXXX") || return 1
  if ! printf '%s\n' \
    '# Managed by the Fluxer plugin for Unraid. Setup, the move and upgrades write this file.' \
    '# Start sets CLOUDFLARED_IMAGE to the bundled image. Change only FLUXER_NAS_IP and FLUXER_DATA_FOLDER.' \
    "FLUXER_RELEASE=$2" "FLUXER_IMAGE=$3" "CLOUDFLARED_IMAGE=$4" "FLUXER_DATA_FOLDER=$5" "FLUXER_NAS_IP=$6" > "$temporary" ||
    ! chmod 600 -- "$temporary" || ! mv -f -- "$temporary" "$file"; then
    rm -f -- "$temporary"
    return 1
  fi
  return 0
}

# Writes the first fluxer.env for a domain. The move adds the settings that it copies afterwards.
container_write_fluxer_env() {
  local file=$1 domain=$2 temporary
  temporary=$(mktemp "$(dirname -- "$file")/.fluxer-env-XXXXXX") || return 1
  if ! printf '%s\n' \
    '# Fluxer settings. Settings > Fluxer writes the lines it manages. Restart Fluxer after you edit this file.' \
    "FLUXER_DOMAIN=$domain" \
    'FLUXER_EDGE_MODE=tunnel' \
    'FLUXER_LIVEKIT_USE_EXTERNAL_IP=true' \
    'FLUXER_BACKUP_SCHEDULE=daily' \
    'FLUXER_BACKUP_KEEP=7' \
    'FLUXER_BACKUP_HOUR=3' \
    "FLUXER_UPGRADE_COMMAND='Update the Fluxer plugin in Unraid to a version that includes Fluxer {version}, then select Upgrade Fluxer in Settings > Fluxer'" \
    > "$temporary" || ! chmod 600 -- "$temporary" || ! mv -f -- "$temporary" "$file"; then
    rm -f -- "$temporary"
    return 1
  fi
  return 0
}

# Prints why other users could change the Fluxer folder. The controller runs its files as root.
# Run it in a subshell. With the argument entered, it checks the current folder, not the path.
container_privacy_error() {
  local found folder owner private
  if [[ -L "$container_dir" || ! -d "$container_dir" ]]; then
    printf 'The Fluxer folder %s must be a folder, not a symbolic link.' "$container_dir"
    return 0
  fi
  if [[ "${1:-}" != entered ]]; then
    cd -- "$container_dir" 2>/dev/null || { printf 'Cannot check the Fluxer folder.'; return 0; }
  fi
  found=$(find . -type l -print -quit 2>/dev/null) || found=''
  if [[ -n "$found" ]]; then
    printf 'The Fluxer folder contains a symbolic link: %s. Replace the link with the file or folder it points to, then retry.' "$container_dir/${found#./}"
    return 0
  fi
  if found=$(find . \( ! -user "$(id -u)" -o -perm -0020 -o -perm -0002 -o \
    \( \( -path ./.env -o -path ./fluxer.env -o -path ./secrets -o -path './secrets/*' -o -path ./.unraid -o -path './.unraid/*' \) \
    \( -perm -0040 -o -perm -0010 -o -perm -0004 -o -perm -0001 \) \) \) -print -quit 2>/dev/null) && [[ -z "$found" ]]; then
    return 0
  fi
  printf -v folder '%q' "$container_dir"
  owner="$(id -un):$(id -gn)"
  private="find . ! -type l \\( -path ./.env -o -path ./fluxer.env -o -path ./secrets -o -path './secrets/*' -o -path ./.unraid -o -path './.unraid/*' \\) -exec chmod go-rwx {} \\;"
  printf 'Other users can read or change files in the Fluxer folder. Fix the permissions in the Unraid terminal with this command, then retry: cd %s && find . ! -type l -exec chown %s {} %s -exec chmod go-w {} %s && %s' \
    "$folder" "$owner" '\;' '\;' "$private"
}

# Start, upgrades and restores run the project files as root. They enter the folder, check that
# folder and then use only relative paths, so another folder swapped in at the path is never used.
enter_container_dir() {
  local error
  [[ -d "$container_dir" && ! -L "$container_dir" ]] ||
    fail "The Fluxer folder $container_dir is missing or is a symbolic link. Set up Fluxer in Settings > Fluxer."
  cd -- "$container_dir" || fail 'Cannot open the Fluxer folder.'
  error=$(container_privacy_error entered)
  [[ -z "$error" ]] || fail "$error"
  check_container_dir_entered
}

check_container_dir_entered() {
  [[ ! -L "$container_dir" && "$container_dir" -ef . ]] ||
    fail 'The Fluxer folder was moved or replaced during this operation. Check which users and containers can change the appdata share, then retry.'
}

# Prints why the names fluxer or fluxer-cloudflared belong to a container that this plugin did not make.
container_names_error() {
  local rows names project working resolved name
  local -a list
  rows=$(docker ps -a --format '{{.Names}}|{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null) ||
    { printf 'Cannot list the Docker containers. Start Docker from Unraid Settings, then retry.'; return 0; }
  resolved=$(container_real_path 2>/dev/null) || resolved=$container_dir
  while IFS='|' read -r names project working; do
    [[ -n "$names" ]] || continue
    IFS=, read -ra list <<< "$names"
    for name in "${list[@]}"; do
      name=${name#/}
      [[ "$name" == fluxer || "$name" == fluxer-cloudflared ]] || continue
      if [[ "$project" != "$container_project" || ( "$working" != "$container_dir" && "$working" != "$resolved" ) ]]; then
        printf 'A container named %s exists that the Fluxer plugin did not make. Rename or remove it in the Docker tab, then retry.' "$name"
        return 0
      fi
    done
  done <<< "$rows"
  return 0
}

# ---------------------------------------------------------------------------------------------
# Data folder rules

# Prints the mounted pools, one per line. Unraid can keep a configuration for a pool that is not
# mounted, such as the boot pool, and Fluxer cannot use that pool.
container_pools() {
  local cfg name
  for cfg in "$container_pools_dir"/*.cfg; do
    [[ -f "$cfg" ]] || continue
    name=${cfg##*/}
    name=${name%.cfg}
    [[ "$name" =~ ^[A-Za-z0-9._-]+$ ]] || continue
    if mountpoint -q -- "$upgrade_mount_root/$name" 2>/dev/null; then printf '%s\n' "$name"; fi
  done
  return 0
}

container_is_pool() { [[ "$1" =~ ^[A-Za-z0-9._-]+$ && -f "$container_pools_dir/$1.cfg" ]]; }

# Prints the suggested data folder on the pool of the appdata share, or on the first pool.
container_suggested_data_folder() {
  local pool first
  pool=$(env_value shareCachePool "$container_shares_dir/appdata.cfg" 2>/dev/null) || pool=''
  if ! container_is_pool "$pool" || ! mountpoint -q -- "$upgrade_mount_root/$pool" 2>/dev/null; then
    first=$(container_pools | head -n 1)
    pool=$first
  fi
  [[ -n "$pool" ]] || return 1
  printf '%s/%s/appdata/fluxer-data' "$upgrade_mount_root" "$pool"
}

# Prints why the folder cannot hold the shared parts of a path: a symbolic link, a path that
# resolves elsewhere, or a file in its place. Sets data_folder_deepest to its deepest existing part.
container_path_link_error() {
  local path=$1 start=$2 current part real
  local -a parts
  data_folder_deepest=''
  current=$start
  if [[ -L "$current" ]]; then
    printf 'The path %s is a symbolic link. Choose a path without links.' "$current"
    return 0
  fi
  [[ -d "$current" ]] || return 0
  data_folder_deepest=$current
  IFS=/ read -ra parts <<< "${path#"$start/"}"
  for part in "${parts[@]}"; do
    current+="/$part"
    if [[ -L "$current" ]]; then
      printf 'The path %s is a symbolic link. Choose a path without links.' "$current"
      return 0
    fi
    [[ -e "$current" ]] || break
    if [[ ! -d "$current" ]]; then
      printf '%s is a file, not a folder.' "$current"
      return 0
    fi
    data_folder_deepest=$current
  done
  real=$(realpath -e -- "$data_folder_deepest" 2>/dev/null) || real=''
  if [[ "$real" != "$data_folder_deepest" ]]; then
    printf 'The path %s leads to another folder. Choose a path without links.' "$data_folder_deepest"
  fi
  return 0
}

# Prints a reason when a folder cannot hold the Fluxer data. With new, the folder must also be new or
# empty and outside the Fluxer folders. Usage: data_folder_error PATH [new]
data_folder_error() {
  local path=$1 mode=${2:-} root=$upgrade_mount_root rest name share kind error fs cfg use pool pool2 classic_data
  if (( ${#path} > 255 )) || [[ "$path" != /* || "$path" == *[!A-Za-z0-9._/-]* || "$path" == *//* ||
    "$path" == */./* || "$path" == */../* || "$path" == */. || "$path" == */.. || "$path" == */ ]]; then
    printf 'Enter the data folder as a full path, such as %s/cache/appdata/fluxer-data, with letters, digits, dots, dashes and underscores only.' "$root"
    return 0
  fi
  if [[ "$path" != "$root/"*/?* ]]; then
    printf 'Choose a folder inside a pool or an array disk, such as %s/cache/appdata/fluxer-data.' "$root"
    return 0
  fi
  rest=${path#"$root/"}
  name=${rest%%/*}
  share=${rest#*/}
  share=${share%%/*}
  case "$name" in
    user|user0)
      printf 'Fluxer cannot keep its data in %s/%s, because its database can lose data there. Choose the same folder on its pool, such as %s/cache/%s.' "$root" "$name" "$root" "${rest#*/}"
      return 0
      ;;
    rootshare|remotes|addons|disks)
      printf 'Fluxer cannot keep its data in %s/%s. Choose a folder on a pool or an array disk.' "$root" "$name"
      return 0
      ;;
  esac
  if [[ "$name" =~ ^disk[0-9]+$ ]]; then
    kind=disk
  elif container_is_pool "$name"; then
    kind=pool
  else
    printf '%s/%s is not a pool or an array disk. Choose a folder on a pool or an array disk.' "$root" "$name"
    return 0
  fi
  if ! mountpoint -q -- "$root/$name" 2>/dev/null; then
    printf '%s/%s is not mounted. Start the array, then retry.' "$root" "$name"
    return 0
  fi
  error=$(container_path_link_error "$path" "$root/$name")
  if [[ -n "$error" ]]; then
    printf '%s' "$error"
    return 0
  fi
  container_path_link_error "$path" "$root/$name" >/dev/null
  fs=${FLUXER_TEST_FS_TYPE:-}
  if [[ -z "$fs" ]]; then fs=$(stat -f -c %T -- "$data_folder_deepest" 2>/dev/null) || fs=unknown; fi
  case "$fs" in
    xfs|btrfs|zfs|ext2/ext3) ;;
    *)
      printf 'The folder %s uses the file system %s. Choose a pool or an array disk with XFS, Btrfs, ZFS or ext4.' "$data_folder_deepest" "$fs"
      return 0
      ;;
  esac
  cfg="$container_shares_dir/$share.cfg"
  if [[ -f "$cfg" ]]; then
    use=$(env_value shareUseCache "$cfg" 2>/dev/null) || use=''
    pool=$(env_value shareCachePool "$cfg" 2>/dev/null) || pool=''
    pool2=$(env_value shareCachePool2 "$cfg" 2>/dev/null) || pool2=''
    # yes moves files from the primary pool to the secondary storage, and prefer moves them back.
    if [[ "$kind" == pool && "$use" == yes && "$pool" == "$name" ]] ||
      [[ "$kind" == pool && "$use" == prefer && -n "$pool" && "$pool2" == "$name" ]] ||
      [[ "$kind" == disk && "$use" == prefer && -z "$pool2" ]]; then
      printf 'The mover moves the files of the share %s off %s. Choose a share that stays on that device, such as appdata.' "$share" "$name"
      return 0
    fi
  fi
  [[ "$mode" == new ]] || return 0
  if [[ -d "$path" ]] && ! container_folder_empty "$path"; then
    printf 'The folder %s already has files. Choose a new or empty folder.' "$path"
    return 0
  fi
  if container_same_folder_or_inside "$path" "$container_dir" || container_same_folder_or_inside "$path" "$project_dir"; then
    printf 'The data folder cannot be inside the Fluxer folders %s or %s. Choose another folder.' "$container_dir" "$project_dir"
    return 0
  fi
  classic_data=$(env_value FLUXER_DATA_DIR "$project_dir/.env" 2>/dev/null) || classic_data=''
  if [[ "$classic_data" == /* ]] && container_same_folder_or_inside "$path" "$classic_data"; then
    printf 'The data folder cannot be inside the data folder of the old containers, %s. Choose another folder.' "$classic_data"
    return 0
  fi
  return 0
}

# Prints a status note for a data folder on an array disk.
data_location_note() {
  local name=${1#"$upgrade_mount_root/"}
  name=${name%%/*}
  if [[ "$1" == "$upgrade_mount_root/"* && "$name" =~ ^disk[0-9]+$ ]]; then
    printf 'The data folder is on the array disk %s. The array is slower, and Fluxer waits while the disk spins up. A pool, such as an SSD, keeps chat fast.\n' "$name"
  fi
  return 0
}

# Prints a reason when a folder cannot hold copies of the backups.
copy_folder_error() {
  local path=$1 root=$upgrade_mount_root rest name share error data
  if (( ${#path} > 255 )) || [[ "$path" != /* || "$path" == *[!A-Za-z0-9._/-]* || "$path" == *//* ||
    "$path" == */./* || "$path" == */../* || "$path" == */. || "$path" == */.. || "$path" == */ ]]; then
    printf 'Enter the copy folder as a full path, such as %s/user/backups/fluxer, with letters, digits, dots, dashes and underscores only.' "$root"
    return 0
  fi
  rest=${path#"$root/"}
  name=${rest%%/*}
  if [[ "$path" != "$root/"*/?* ]] || { [[ "$name" == user ]] && [[ "$rest" != user/*/?* ]]; }; then
    printf 'Choose a copy folder in a share, a pool or an array disk, such as %s/user/backups/fluxer.' "$root"
    return 0
  fi
  if [[ "$name" == user ]]; then
    share=${rest#user/}
    share=${share%%/*}
    if [[ ! -d "$root/user/$share" || -L "$root/user/$share" ]]; then
      printf 'The share %s does not exist. Create it in the Shares tab, then retry.' "$share"
      return 0
    fi
    error=$(container_path_link_error "$path" "$root/user/$share")
  elif [[ "$name" =~ ^disk[0-9]+$ ]] || container_is_pool "$name"; then
    if ! mountpoint -q -- "$root/$name" 2>/dev/null; then
      printf '%s/%s is not mounted. Start the array, then retry.' "$root" "$name"
      return 0
    fi
    error=$(container_path_link_error "$path" "$root/$name")
  else
    printf 'Choose a copy folder in a share, a pool or an array disk, such as %s/user/backups/fluxer.' "$root"
    return 0
  fi
  if [[ -n "$error" ]]; then
    printf '%s' "$error"
    return 0
  fi
  data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''
  if container_same_folder_or_inside "$path" "$container_dir" ||
    { [[ "$data" == /* ]] && container_same_folder_or_inside "$path" "$data"; }; then
    printf 'The copy folder cannot be inside the Fluxer folder or the data folder. Choose another folder.'
    return 0
  fi
  if [[ -d "$path" && -n $(find "$path" -prune \( -perm -0020 -o -perm -0002 \) -print 2>/dev/null) ]]; then
    printf 'Other users can change the copy folder %s. Remove their write access with chmod go-w, then retry.' "$path"
    return 0
  fi
  return 0
}

# ---------------------------------------------------------------------------------------------
# Setup

container_domain_error() {
  local domain=$1 label
  local -a labels
  if (( ${#domain} > 253 )) || [[ "$domain" != *.* || "$domain" == *[!a-z0-9.-]* ]]; then
    printf 'Enter a lowercase domain without a scheme, port, or path.'
    return 0
  fi
  if [[ "$domain" == *. || "$domain" == .* || "$domain" == *..* ]]; then
    printf 'The domain contains an empty label.'
    return 0
  fi
  IFS=. read -r -a labels <<< "$domain"
  for label in "${labels[@]}"; do
    if [[ -z "$label" || ${#label} -gt 63 || "$label" == -* || "$label" == *- ]]; then
      printf 'The domain contains an invalid label.'
      return 0
    fi
  done
  return 0
}

container_nas_error() {
  local address=$1 one two three four addresses
  if [[ ! "$address" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
    printf 'Enter the private LAN IPv4 address of the NAS.'
    return 0
  fi
  one=$((10#${BASH_REMATCH[1]}))
  two=$((10#${BASH_REMATCH[2]}))
  three=$((10#${BASH_REMATCH[3]}))
  four=$((10#${BASH_REMATCH[4]}))
  if (( one > 255 || two > 255 || three > 255 || four > 255 )); then
    printf 'The NAS address contains an invalid IPv4 octet.'
    return 0
  fi
  if [[ "$address" != "$one.$two.$three.$four" ]]; then
    printf 'Enter the NAS address without leading zeros.'
    return 0
  fi
  if ! (( one == 10 || (one == 172 && two >= 16 && two <= 31) || (one == 192 && two == 168) || (one == 100 && two >= 64 && two <= 127) )); then
    printf 'Use the private LAN address of the NAS.'
    return 0
  fi
  addresses=$(ip -4 -o addr show 2>/dev/null) || addresses=''
  if [[ "$addresses" != *" inet $address/"* ]]; then
    printf 'The LAN address %s does not belong to this NAS.' "$address"
  fi
  return 0
}

# Writes the project files inside the entered Fluxer folder: the state and secrets folders, an empty
# token file when none exists, compose.yaml and .env. The setup and the move call it.
# Usage: container_write_project DATA_FOLDER NAS_IP
container_write_project() {
  local data=$1 nas=$2
  container_read_bundle || fail 'The bundled release file is missing or invalid. Reinstall the Fluxer plugin.'
  for folder in .unraid secrets; do
    if [[ ! -e "$folder" && ! -L "$folder" ]]; then mkdir -m 700 -- "$folder" || fail "Cannot create the folder $folder."; fi
    [[ -d "$folder" && ! -L "$folder" ]] || fail "The path $folder in the Fluxer folder must be a folder."
    chmod 700 -- "$folder" || fail "Cannot make the folder $folder private."
  done
  if [[ ! -e secrets/cloudflare-tunnel-token ]]; then
    : > secrets/cloudflare-tunnel-token || fail 'Cannot create the Cloudflare Tunnel token file.'
  fi
  chmod 600 -- secrets/cloudflare-tunnel-token || fail 'Cannot make the Cloudflare Tunnel token file private.'
  container_install_compose
  container_write_compose_env .env "$bundled_release" "$bundled_image" "$bundled_cloudflared" "$data" "$nas" ||
    fail 'Cannot save the Compose settings file .env.'
}

# Creates the data folder for the Fluxer user and sets container_data_created when it made it.
container_create_data_folder() {
  local data=$1
  container_data_created=false
  if [[ ! -e "$data" && ! -L "$data" ]]; then
    mkdir -p -- "$data" || fail "Cannot create the data folder $data."
    container_data_created=true
  fi
  [[ -d "$data" && ! -L "$data" ]] || fail "The data folder $data must be a folder."
  if ! chown -- "$container_data_owner" "$data" || ! chmod 700 -- "$data"; then
    fail "Cannot give the data folder $data to the Fluxer user."
  fi
}

container_setup_cleanup() {
  local code=$1
  trap - EXIT
  set +e
  if (( code != 0 )); then
    if [[ "$container_data_created" == true ]]; then rmdir -- "$container_setup_data" 2>/dev/null; fi
    if [[ "$container_setup_created" == true ]]; then
      cd / && rm -rf --one-file-system -- "$container_dir"
    elif [[ "$container_setup_emptied" == true && -n "$container_setup_folder" &&
      $(stat -c '%d:%i' . 2>/dev/null) == "$container_setup_folder" ]]; then
      # The folder was empty before the setup. Leave it empty, so that the next setup can use it. This works
      # in the folder that the setup entered, not at its path, which another user could fill with another folder.
      find . -mindepth 1 -maxdepth 1 -exec rm -rf --one-file-system -- {} +
    fi
  fi
  exit "$code"
}

# Usage: container_setup DOMAIN DATA_FOLDER NAS_IP
container_setup() {
  local domain=$1 data=$2 nas=$3 error layout
  container_setup_created=false
  container_setup_emptied=false
  container_setup_folder=''
  container_data_created=false
  container_setup_data=$data
  layout=$(fluxer_layout)
  [[ "$layout" == none ]] || fail 'Fluxer already has settings.'
  retention_array_available || fail 'Start the array and user shares before you set up Fluxer.'
  error=$(container_domain_error "$domain")
  [[ -z "$error" ]] || fail "$error"
  error=$(container_nas_error "$nas")
  [[ -z "$error" ]] || fail "$error"
  container_read_bundle || fail 'The bundled release file is missing or invalid. Reinstall the Fluxer plugin.'
  error=$(data_folder_error "$data" new)
  [[ -z "$error" ]] || fail "$error"
  command -v docker >/dev/null || fail 'Install Docker before you set up Fluxer.'
  error=$(container_names_error)
  [[ -z "$error" ]] || fail "$error"
  if [[ ! -e "$container_dir" && ! -L "$container_dir" ]]; then
    mkdir -p -m 700 -- "$container_dir" || fail "Cannot create the Fluxer folder $container_dir."
    container_setup_created=true
  elif [[ -d "$container_dir" && ! -L "$container_dir" && -z $(ls -A -- "$container_dir") ]]; then
    # A share or file manager can create the empty folder with open permissions.
    if ! chown -h -- "$(id -u):$(id -g)" "$container_dir" || ! chmod 700 -- "$container_dir"; then
      fail 'Cannot make the empty Fluxer folder private.'
    fi
    container_setup_emptied=true
  elif [[ -d "$container_dir" && ! -L "$container_dir" ]]; then
    fail "The folder $container_dir already has files. Move them away, then retry."
  fi
  trap 'container_setup_cleanup "$?"' EXIT
  enter_container_dir
  container_setup_folder=$(stat -c '%d:%i' .) || container_setup_folder=''
  container_write_project "$data" "$nas"
  container_create_data_folder "$data"
  # fluxer.env decides the layout, so it comes last.
  container_write_fluxer_env fluxer.env "$domain" || fail 'Cannot save the Fluxer settings file fluxer.env.'
  trap - EXIT
  printf '%s\n' 'Settings saved. Fluxer stays stopped until you select Start Fluxer.'
}

# ---------------------------------------------------------------------------------------------
# compose.yaml, checks, Start and Stop

# Prints the SHA256 of a file.
container_sha256() {
  local digest
  digest=$(sha256sum < "$1" 2>/dev/null) || return 1
  digest=${digest%% *}
  [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 1
  printf '%s' "$digest"
}

# Prints the SHA256 of the compose.yaml that the plugin wrote last. Fails without a record, as on installs
# from before the plugin kept one.
container_compose_recorded() {
  local digest=''
  [[ -f "$container_compose_record" && ! -L "$container_compose_record" && -O "$container_compose_record" ]] || return 1
  IFS= read -r digest < "$container_compose_record" || [[ -n "$digest" ]] || return 1
  [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 1
  printf '%s' "$digest"
}

# Records the SHA256 of the compose.yaml that the plugin wrote. Without the record, the next plugin update
# keeps the file as compose.yaml.replaced, so a failure here changes no file of the owner.
container_record_compose() {
  local recorded
  recorded=$(container_compose_recorded) || recorded=''
  [[ "$recorded" != "$1" ]] || return 0
  container_write_json "$container_compose_record" "$1" || true
  return 0
}

# Copies the bundled compose.yaml into the entered Fluxer folder and records its SHA256. Replaces a file
# that the plugin wrote with one log line. Keeps a file that the owner changed as compose.yaml.replaced.
container_install_compose() {
  local bundled="$container_bundle/compose.yaml" temporary digest current recorded updated=false
  [[ -f "$bundled" && ! -L "$bundled" ]] || fail 'The bundled compose.yaml is missing. Reinstall the Fluxer plugin.'
  digest=$(container_sha256 "$bundled") || fail 'Cannot check the bundled compose.yaml.'
  if [[ -f compose.yaml && ! -L compose.yaml ]] && cmp -s -- "$bundled" compose.yaml; then
    container_record_compose "$digest"
    return 0
  fi
  if [[ -e compose.yaml || -L compose.yaml ]]; then
    [[ -f compose.yaml && ! -L compose.yaml ]] || fail 'compose.yaml in the Fluxer folder must be a file.'
    current=$(container_sha256 compose.yaml) || fail 'Cannot check compose.yaml in the Fluxer folder.'
    recorded=$(container_compose_recorded) || recorded=''
    if [[ "$current" == "$recorded" ]]; then
      updated=true
    else
      mv -f -- compose.yaml compose.yaml.replaced || fail 'Cannot keep the changed compose.yaml.'
      container_log "$container_log_label" 'Replaced compose.yaml with the bundled copy. The old file is now compose.yaml.replaced. Put your own changes in compose.override.yaml.'
    fi
  fi
  temporary=$(mktemp ./.compose.yaml.XXXXXX) || fail 'Cannot create the temporary compose.yaml.'
  if ! cat -- "$bundled" > "$temporary" || ! chmod 600 -- "$temporary" || ! mv -f -- "$temporary" compose.yaml; then
    rm -f -- "$temporary"
    fail 'Cannot install the bundled compose.yaml.'
  fi
  container_record_compose "$digest"
  if [[ "$updated" == true ]]; then container_log "$container_log_label" 'Updated compose.yaml to the bundled copy of this plugin version.'; fi
  return 0
}

# Sets CLOUDFLARED_IMAGE in the entered .env to the image in release.json, so that a plugin update that pins
# another cloudflared reaches existing installs at their next Start. Downloads the image first: Docker Compose
# starts no container when it cannot download an image, as at a start without internet access. Without the new
# image, Fluxer starts with the old one and the next Start tries again. Sets container_old_cloudflared to the
# image that it replaced, or to nothing.
container_update_cloudflared() {
  local current
  local -a foreground=()
  container_old_cloudflared=''
  container_read_bundle || fail 'The bundled release file is missing or invalid. Reinstall the Fluxer plugin.'
  current=$(env_value CLOUDFLARED_IMAGE .env) || current=''
  [[ "$current" != "$bundled_cloudflared" ]] || return 0
  if [[ -t 0 ]]; then foreground=(--foreground); fi
  if [[ -n "$current" ]] &&
    ! container_logged timeout "${foreground[@]}" --kill-after=60 "$start_timeout" docker pull "$bundled_cloudflared"; then
    container_log "$container_log_label" 'Cannot download the new cloudflared image. Fluxer starts with the old one. The next Start tries again.'
    return 0
  fi
  check_container_dir_entered
  container_env_set .env CLOUDFLARED_IMAGE "$bundled_cloudflared" || fail 'Cannot save the new cloudflared image in .env.'
  container_log "$container_log_label" "Updated cloudflared to ${bundled_cloudflared%%@*}."
  container_old_cloudflared=$current
  return 0
}

# Checks that Compose mounts the data folder at /var/lib/fluxer, inside the entered Fluxer folder.
container_check_config() {
  local config
  config=$(container_capture docker compose config --format json) ||
    fail 'Docker Compose cannot read the Fluxer settings. Check compose.override.yaml and fluxer.env, then retry.'
  if ! jq -e --arg data "$container_data" --arg project "$container_project" '
    .name == $project and .services.fluxer.container_name == "fluxer" and
    .services.cloudflared.container_name == "fluxer-cloudflared" and
    ([.services.fluxer.volumes[]? | select(.target == "/var/lib/fluxer")] |
      length == 1 and .[0].type == "bind" and .[0].source == $data)' <<< "$config" >/dev/null 2>&1; then
    fail "Docker Compose must mount the data folder $container_data at /var/lib/fluxer in the container fluxer of the project fluxer-container. Remove the change from compose.override.yaml, then retry."
  fi
  return 0
}

# The checks before Start, upgrades and restores. Enters the Fluxer folder and sets container_data.
# With restore, the data folder can be missing or empty, as after a lost pool. Its path rules still apply.
# Usage: container_check [restore]
container_check() {
  local error mode=${1:-}
  [[ -f "$container_dir/.env" && -f "$container_dir/fluxer.env" ]] ||
    fail 'The Fluxer settings are incomplete. Set up Fluxer in Settings > Fluxer.'
  check_runtime "$container_dir/.env"
  error=$(container_names_error)
  [[ -z "$error" ]] || fail "$error"
  enter_container_dir
  [[ -f .env && ! -L .env && -f fluxer.env && ! -L fluxer.env ]] || fail 'The Fluxer settings files must be files.'
  [[ -s secrets/cloudflare-tunnel-token ]] || fail 'Save the Cloudflare Tunnel token before you start Fluxer.'
  container_data=$(env_value FLUXER_DATA_FOLDER .env) || container_data=''
  [[ -n "$container_data" ]] || fail 'The data folder is not set. Set up Fluxer in Settings > Fluxer.'
  error=$(data_folder_error "$container_data")
  [[ -z "$error" ]] || fail "$error"
  [[ "$mode" != restore ]] || return 0
  [[ -d "$container_data" ]] || fail "The data folder $container_data is missing. Check that its pool or disk is mounted."
  if [[ -f .unraid/initialized ]] && container_folder_empty "$container_data"; then
    fail "The data folder $container_data is empty. Check that its pool or disk is mounted, or restore a backup."
  fi
  return 0
}

# Prints the state and health of the fluxer container, such as "running healthy", or "missing none".
container_fluxer_state() {
  local json
  json=$(docker inspect --type container fluxer 2>/dev/null) || { printf 'missing none'; return 0; }
  jq -r '.[0] | "\(.State.Status // "unknown") \(.State.Health.Status // "none")"' <<< "$json" 2>/dev/null ||
    printf 'unknown none'
  return 0
}

container_running() { [[ $(container_fluxer_state) == "running "* ]]; }

# Waits until the fluxer container is healthy. Stops early when it exits. Usage: container_wait_healthy SECONDS
container_wait_healthy() {
  local limit=$1 interval=$container_poll_interval polls index state
  if [[ -n "$container_wait_cap" ]] && (( limit > container_wait_cap )); then limit=$container_wait_cap; fi
  if (( interval > 0 )); then polls=$(( limit / interval )); else polls=$limit; fi
  (( polls >= 1 )) || polls=1
  for (( index = 0; index < polls; index++ )); do
    state=$(container_fluxer_state)
    case "$state" in
      'running healthy') return 0 ;;
      exited\ *|dead\ *|missing\ *) return 1 ;;
    esac
    sleep "$interval"
  done
  [[ $(container_fluxer_state) == 'running healthy' ]]
}

# Writes the end of the log of the fluxer container to the plugin log. fluxerd reports why it did not start
# only there, and Docker deletes that log with the container. Usage: container_save_fluxer_log NAME
container_save_fluxer_log() {
  [[ $(container_fluxer_state) != 'missing '* ]] || return 0
  container_log "$operation_label" "The last lines of the log of $1 follow."
  container_logged docker logs --tail 200 fluxer || true
  return 0
}

# Records that Fluxer reached healthy once. An empty data folder then means a missing disk.
container_mark_initialized() {
  [[ -f "$container_initialized_file" ]] || container_mark "$container_initialized_file" || true
  return 0
}

container_start() {
  local had_cloudflared code=0 minutes unit=minutes
  local -a foreground=()
  container_require_layout
  container_check
  container_install_compose
  container_update_cloudflared
  container_check_config
  if container_folder_empty "$container_data"; then
    # Fluxer runs as 65532:65532 and needs to own its empty data folder.
    if ! chown -- "$container_data_owner" "$container_data" || ! chmod 700 -- "$container_data"; then
      fail "Cannot give the data folder $container_data to the Fluxer user."
    fi
  fi
  # A new cloudflared container reads the saved token. Only an existing one needs a forced restart.
  had_cloudflared=$(docker compose ps -a -q cloudflared 2>/dev/null) || had_cloudflared=''
  action_step='Docker Compose could not start Fluxer'
  # In a terminal, keep the command in the terminal's process group so that Ctrl-C stops it.
  if [[ -t 0 ]]; then foreground=(--foreground); fi
  check_container_dir_entered
  container_logged timeout "${foreground[@]}" --kill-after=60 "$start_timeout" docker compose up -d || code=$?
  if (( code == 124 || code == 137 )); then
    minutes=$(( (start_timeout + 59) / 60 ))
    if (( minutes == 1 )); then unit=minute; fi
    fail "Fluxer did not start within $minutes $unit. Check the network connection, then select Start Fluxer again."
  fi
  (( code == 0 )) || exit "$code"
  if [[ -f .unraid/tunnel-token-changed ]]; then
    if [[ -n "$had_cloudflared" ]]; then
      action_step='Docker Compose could not apply the new Cloudflare Tunnel token'
      container_logged docker compose up -d --force-recreate cloudflared || exit "$?"
    fi
    rm -f -- .unraid/tunnel-token-changed
  fi
  # Compose made cloudflared again with the new image. Docker keeps an image that a container still uses.
  if [[ -n "$container_old_cloudflared" ]]; then docker image rm -- "$container_old_cloudflared" >/dev/null 2>&1 || true; fi
  action_step='Fluxer did not start'
  container_mark .unraid/autostart || fail 'Cannot save the automatic start setting.'
  action_message='Fluxer start completed. Fluxer can need up to 5 minutes to become healthy.'
  printf '%s\n' "$action_message"
}

container_stop() {
  local data
  container_require_layout
  [[ -d "$container_dir" && ! -L "$container_dir" ]] || fail 'The Fluxer folder is missing or is a symbolic link.'
  compose_available || fail 'Install Compose Manager Plus to manage Fluxer.'
  cd -- "$container_dir" || fail 'Cannot open the Fluxer folder.'
  check_container_dir_entered
  rm -f -- .unraid/autostart
  # shellcheck disable=SC2034 # finish_action in fluxerctl reports it.
  action_step='Docker Compose could not stop Fluxer'
  container_logged docker compose stop --timeout "$container_stop_timeout" || exit "$?"
  data=$(env_value FLUXER_DATA_FOLDER .env) || data='its data folder'
  action_message="Fluxer stopped. Its data stays in $data."
  printf '%s\n' "$action_message"
}

# Prints the first line of the setup token for the first admin account.
container_setup_token() {
  local token error_file error code=0
  container_require_layout
  container_running || fail 'Start Fluxer before you show the setup token.'
  # fluxerd says on standard error why it has no token. That text holds no secret.
  error_file=$(mktemp) || fail 'Cannot read the setup token.'
  token=$(docker exec fluxer fluxerd setup-token 2>"$error_file") || code=$?
  error=$(head -c 4096 -- "$error_file" 2>/dev/null) || error=''
  rm -f -- "$error_file"
  if (( code != 0 )); then
    # After the first admin account exists, fluxerd refuses on purpose. A moved instance always has one.
    if [[ "$error" == *'no longer works'* ]]; then
      fail 'The admin account exists, so the setup token no longer works. Sign in with that account.'
    fi
    fail 'Fluxer did not return a setup token. Check that Fluxer is healthy, then retry.'
  fi
  token=${token%%$'\n'*}
  token=${token%$'\r'}
  [[ -n "$token" ]] || fail 'Fluxer did not return a setup token. Check that Fluxer is healthy, then retry.'
  printf '%s\n' "$token"
}

# ---------------------------------------------------------------------------------------------
# Status

container_docker_auto_update_status() {
  local settings="$ca_update_dir/DockerUpdateSettings.json"
  [[ -f "$ca_update_dir/docker_update.cron" && -f "$settings" ]] && command -v jq >/dev/null || return 0
  jq -e '(.global.dockerIgnoreThirdParty // "no") != "yes" and
    (.global.dockerUpdateAll == "yes" or
      any((.containers // {})[]?; (.name? // "") | type == "string" and (. == "fluxer" or . == "fluxer-cloudflared")))' \
    "$settings" >/dev/null 2>&1 || return 0
  printf '%s\n' 'Docker Auto Update restarts Fluxer on its schedule, which takes Fluxer offline for a few minutes. In Settings > Auto Update Applications > Docker Auto Update Settings, set Ignore 3rd Party Containers to Yes, or set Update All Docker Applications to No and leave fluxer and fluxer-cloudflared off.'
}

# Prints the backup names in a folder, newest first.
container_backup_names() {
  local folder=$1 path name key
  [[ -d "$folder" && ! -L "$folder" ]] || return 0
  for path in "$folder"/fluxer-*.tar.zst; do
    [[ -f "$path" && ! -L "$path" ]] || continue
    name=${path##*/}
    key=$(container_backup_key "$name") || continue
    printf '%s\t%s\n' "$key" "$name"
  done | LC_ALL=C sort -r | cut -f 2
  return 0
}

container_status() {
  local layout=$1 installed data started started_epoch env_epoch names count newest copy copies
  if lock_held; then printf '%s\n' 'Operation in progress.'; fi
  if ! retention_array_available; then
    printf '%s\n' 'Start the Unraid array to manage Fluxer. Its settings and data stay on the array.'
    return 0
  fi
  if ! compose_available; then
    printf '%s\n' 'Install Compose Manager Plus from Apps to manage the Fluxer containers.'
  elif [[ -d "$container_dir" && ! -L "$container_dir" ]]; then
    # Status shows the exit code of a stopped container and the health of a running one.
    (cd -- "$container_dir" && docker compose ps --all --format '{{.Service}}: {{.Status}}') || true
  fi
  installed=$(env_value FLUXER_RELEASE "$container_dir/.env" 2>/dev/null) || installed=unknown
  if container_read_bundle && [[ "$bundled_release" != "$installed" ]]; then
    printf 'Fluxer release: %s, bundled: %s\n' "$installed" "$bundled_release"
  else
    printf 'Fluxer release: %s\n' "$installed"
  fi
  data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''
  printf 'Data folder: %s\n' "${data:-not set}"
  if [[ -n "$data" ]]; then data_location_note "$data"; fi
  if [[ -e "$container_dir/compose.override.yaml" || -e "$container_dir/compose.override.yml" ]]; then
    printf '%s\n' 'A local compose.override.yaml changes the containers.'
  fi
  if compose_available; then
    started=$(docker inspect --type container fluxer 2>/dev/null |
      jq -r '.[0] | select(.State.Status == "running") | .State.StartedAt // empty' 2>/dev/null) || started=''
    if [[ -n "$started" ]]; then
      started_epoch=$(date -d "$started" +%s 2>/dev/null) || started_epoch=''
      env_epoch=$(stat -c %Y -- "$container_dir/fluxer.env" 2>/dev/null) || env_epoch=''
      if [[ "$started_epoch" =~ ^[0-9]+$ && "$env_epoch" =~ ^[0-9]+$ ]] && (( env_epoch > started_epoch )); then
        printf '%s\n' 'Restart Fluxer to apply the changed settings.'
      fi
    fi
    if [[ ! -f "$container_initialized_file" && $(container_fluxer_state) == 'running healthy' ]]; then
      container_mark_initialized
    fi
  fi
  container_docker_auto_update_status
  if [[ -n "$data" ]]; then
    names=$(container_backup_names "$data/backups")
    count=0
    if [[ -n "$names" ]]; then count=$(wc -l <<< "$names"); fi
    if (( count > 0 )); then
      newest=$(container_backup_local_time "${names%%$'\n'*}")
      printf 'Backups in the data folder: %s. The newest is from %s.\n' "$count" "$newest"
    else
      printf '%s\n' 'No backups in the data folder yet.'
    fi
    copy=$(container_backup_settings_json | jq -r '.copy_folder' 2>/dev/null) || copy=''
    if [[ -n "$copy" ]]; then
      copies=$(container_backup_names "$copy")
      count=0
      if [[ -n "$copies" ]]; then count=$(wc -l <<< "$copies"); fi
      printf 'Backup copies in %s: %s.\n' "$copy" "$count"
    fi
  fi
  if [[ "$layout" == moved ]]; then
    printf '%s\n' 'Finish the move in Settings > Fluxer when you have checked your instance.'
  fi
  return 0
}

# ---------------------------------------------------------------------------------------------
# Background operations: operation.json

operation_name=''
operation_label=''
operation_request_id=''
operation_started_at=''
operation_phase=''
operation_message=''
operation_failure=''
operation_step='The operation stopped'
operation_notify_subject=''
# A function that the failure path runs before it saves the result. It can add to operation_failure.
operation_cleanup=''

container_write_operation() {
  local state=$1 message=$2 finished='' json
  command -v jq >/dev/null || return 0
  if [[ "$state" != running ]]; then finished=$(date -u '+%Y-%m-%dT%H:%M:%SZ'); fi
  json=$(jq -nc --arg operation "$operation_name" --arg state "$state" --arg phase "$operation_phase" \
    --arg message "$message" --arg request_id "$operation_request_id" --arg started_at "$operation_started_at" \
    --arg finished_at "$finished" '
    def optional: select(length > 0) // null;
    {operation: $operation, state: $state, phase: ($phase | optional), message: $message,
     request_id: ($request_id | optional), started_at: ($started_at | optional), finished_at: ($finished_at | optional)}') ||
    return 0
  container_write_json "$container_operation_file" "$json" || true
  return 0
}

# Usage: operation_begin NAME LABEL REQUEST_ID
# Saves a running record first, so Settings can match the request. The EXIT trap saves the result.
operation_begin() {
  operation_name=$1
  operation_label=$2
  operation_request_id=${3:-}
  container_valid_request_id "$operation_request_id" || fail 'The request ID is invalid.'
  container_log_label=$operation_label
  operation_started_at=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
  operation_phase=checking
  operation_message=''
  operation_failure=''
  trap 'operation_finish "$?"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' HUP TERM
  container_write_operation running 'Checking Fluxer.'
  container_log "$operation_label" 'Started.'
}

# Usage: operation_set_phase PHASE MESSAGE
operation_set_phase() {
  operation_phase=$1
  container_write_operation running "$2"
  container_log "$operation_label" "$2"
}

operation_finish() {
  local code=$1 state=completed message
  trap - EXIT
  set +e
  if (( code != 0 )); then
    state=failed
    if [[ -z "$operation_failure" ]]; then operation_failure="$operation_step (exit code $code)."; fi
    if [[ -n "$operation_cleanup" ]]; then "$operation_cleanup"; fi
    message=$operation_failure
  else
    message=$operation_message
    operation_phase=''
  fi
  container_write_operation "$state" "$message"
  if [[ "$state" == failed ]]; then
    container_log "$operation_label" "Failed. $message"
    notify_failure "${operation_notify_subject:-Fluxer $operation_label failed}" "$message"
  else
    container_log "$operation_label" "Completed. $message"
  fi
  exit "$code"
}

# Prints operation.json for Settings. A running record without the lock reads as interrupted.
container_operation_json() {
  local record locked=false
  record=$(container_read_json "$container_operation_file")
  if lock_held; then locked=true; fi
  if [[ "$locked" == false && $(jq -r '.state // ""' <<< "$record" 2>/dev/null) == running ]]; then
    # The operation can finish between the first read and the lock check.
    record=$(container_read_json "$container_operation_file")
  fi
  jq -c --argjson locked "$locked" '
    def text: (strings // "");
    def optional: ((strings | select(length > 0)) // null);
    def time: ((strings | select(test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"))) // null);
    {operation: ((.operation | strings | select(. == "upgrade" or . == "restore" or . == "backup" or
        . == "move" or . == "move_finish" or . == "move_undo")) // null),
     state: ((.state | strings | select(. == "running" or . == "completed" or . == "failed")) // "idle"),
     phase: (.phase | optional), message: (.message | text),
     request_id: ((.request_id | strings | select(test("^[0-9a-f]{32}$"))) // null),
     started_at: (.started_at | time), finished_at: (.finished_at | time)} |
    if .state == "running" and ($locked | not) then
      .state = "interrupted" | .message = "The operation stopped before it finished. Check the log, then retry."
    else . end' <<< "$record" 2>/dev/null ||
    printf '%s' '{"operation":null,"state":"idle","phase":null,"message":"","request_id":null,"started_at":null,"finished_at":null}'
}

# ---------------------------------------------------------------------------------------------
# Upgrade to the bundled release

container_upgrade_cleanup() {
  local path runs
  [[ "$container_upgrade_applied" == true ]] || return 0
  cd -- "$container_dir" 2>/dev/null || return 0
  if [[ ! -f .env.previous ]] || ! mv -f -- .env.previous .env; then
    operation_failure="$operation_failure Cannot put back the settings of Fluxer $container_upgrade_from. Check .env.previous in $container_dir."
    return 0
  fi
  # Going back replaces the container of the new release, and Docker deletes its log with it.
  container_save_fluxer_log "Fluxer $container_upgrade_target"
  container_log "$operation_label" "Going back to Fluxer $container_upgrade_from."
  container_logged docker compose up -d
  if container_wait_healthy 600; then
    runs="Fluxer $container_upgrade_from runs again. The database was not restored."
  else
    path=$(docker logs --tail 200 fluxer 2>&1 | grep -oE "${container_restore_hint}/var/lib/fluxer/backups/[A-Za-z0-9._-]+\\.tar\\.zst" |
      tail -n 1) || path=''
    path=${path#"$container_restore_hint"}
    if [[ "$path" =~ $container_archive_pattern ]]; then
      container_log "$operation_label" "Restoring the database from the backup before the upgrade: ${path##*/}."
      if container_logged docker exec fluxer fluxerd restore "$path" && container_wait_healthy 600; then
        runs="Fluxer $container_upgrade_from runs again. The database was restored from the backup before the upgrade, ${path##*/}."
      else
        runs="Fluxer $container_upgrade_from did not become healthy, and the restore of the backup before the upgrade, ${path##*/}, failed. See /var/log/fluxer-unraid.log."
      fi
    else
      runs="Fluxer $container_upgrade_from did not become healthy after going back. The database was not restored. See /var/log/fluxer-unraid.log."
    fi
  fi
  operation_failure="$operation_failure $runs"
  return 0
}

container_upgrade_failure_cleanup() {
  container_upgrade_cleanup
  # The scheduled upgrade does not retry a release that failed. Retry it from Settings.
  if [[ -n "$container_upgrade_target" ]]; then container_auto_upgrade_record_attempt "$container_upgrade_target"; fi
  return 0
}

# Usage: container_release_upgrade TARGET [REQUEST_ID [scheduled]]
container_release_upgrade() {
  local target=$1 request_id=${2:-} label=Upgrade free database need previous_image previous_cloudflared nas
  local scheduled=false
  if [[ "${3:-}" == scheduled ]]; then scheduled=true; label='Scheduled upgrade'; fi
  container_upgrade_applied=false
  container_upgrade_from=''
  container_upgrade_target=''
  operation_begin upgrade "$label" "$request_id"
  operation_notify_subject='Fluxer upgrade failed'
  if [[ "$scheduled" == true ]]; then operation_notify_subject='Fluxer scheduled upgrade failed'; fi
  operation_cleanup=container_upgrade_failure_cleanup
  operation_step='The upgrade stopped'
  valid_release "$target" || fail 'Select a valid bundled Fluxer release.'
  container_require_layout
  container_read_bundle || fail 'The bundled release file is missing or invalid. Reinstall the Fluxer plugin.'
  [[ "$target" == "$bundled_release" ]] || fail 'The bundled release changed. Refresh Settings > Fluxer, then retry.'
  container_upgrade_from=$(env_value FLUXER_RELEASE "$container_dir/.env" 2>/dev/null) || container_upgrade_from=''
  valid_release "$container_upgrade_from" || fail 'Cannot read the installed Fluxer release in .env.'
  release_before "$container_upgrade_from" "$target" || fail "Fluxer $container_upgrade_from is not older than $target. There is nothing to upgrade."
  container_upgrade_target=$target
  container_check
  container_check_config
  free=$(upgrade_free_space "$container_data") || fail 'Cannot check the free space in the data folder.'
  # Before the new release starts, fluxerd backs up the database into the data folder. It refuses to start
  # unless 2.2 times the size of the database is free there, counted like its own check of the file sizes.
  database=0
  if [[ -d "$container_data/postgres" ]]; then
    database=$(container_size_kib "$container_data/postgres") || fail 'Cannot measure the database in the data folder.'
  fi
  need=$(( container_upgrade_space + (database * 22 + 9) / 10 ))
  (( free >= need )) ||
    fail "The data folder needs at least $(( (need + 1048575) / 1048576 )) GiB of free space for the upgrade. Only $(( free / 1048576 )) GiB is free. Free up space, then retry."
  previous_image=$(env_value FLUXER_IMAGE .env) || previous_image=''
  previous_cloudflared=$(env_value CLOUDFLARED_IMAGE .env) || previous_cloudflared=''
  nas=$(env_value FLUXER_NAS_IP .env) || fail 'Cannot read the NAS LAN address in .env.'

  operation_set_phase pulling "Downloading Fluxer $target. Fluxer keeps running."
  container_logged docker pull "$bundled_image" || fail "Cannot download Fluxer $target. Check the network connection, then retry."
  container_logged docker pull "$bundled_cloudflared" || fail 'Cannot download the new cloudflared image. Check the network connection, then retry.'
  if [[ "$scheduled" == true ]] && ! container_running; then
    fail 'Fluxer stopped while the scheduled upgrade downloaded the images.'
  fi

  operation_set_phase applying "Starting Fluxer $target."
  check_container_dir_entered
  cp -p -- .env .env.previous || fail 'Cannot keep a copy of the current settings.'
  container_upgrade_applied=true
  container_write_compose_env .env "$target" "$bundled_image" "$bundled_cloudflared" "$container_data" "$nas" ||
    fail 'Cannot save the new release in .env.'
  container_install_compose
  container_check_config
  container_logged docker compose up -d || fail "Docker Compose could not start Fluxer $target."
  operation_set_phase waiting "Waiting for Fluxer $target to become healthy. This can take several minutes."
  container_wait_healthy 1200 || fail "Fluxer $target did not become healthy."
  container_upgrade_applied=false
  container_mark .unraid/autostart || true
  container_mark_initialized
  # A later restore of an older backup does not need the old image. Docker keeps an image in use.
  if [[ -n "$previous_image" && "$previous_image" != "$bundled_image" ]]; then
    docker image rm -- "$previous_image" >/dev/null 2>&1 || true
  fi
  if [[ "$previous_cloudflared" != "$bundled_cloudflared" ]]; then
    container_log "$operation_label" "Updated cloudflared to ${bundled_cloudflared%%@*}."
    if [[ -n "$previous_cloudflared" ]]; then docker image rm -- "$previous_cloudflared" >/dev/null 2>&1 || true; fi
  fi
  operation_message="Fluxer upgraded to $target."
}

# Prints the release details for container_info.
container_release_json() {
  local layout=$1 installed='' available=false message=''
  if container_layout_active "$layout"; then
    installed=$(env_value FLUXER_RELEASE "$container_dir/.env" 2>/dev/null) || installed=''
    valid_release "$installed" || installed=''
  fi
  container_read_bundle || bundled_release=''
  if [[ -n "$installed" && -n "$bundled_release" ]] && release_before "$installed" "$bundled_release"; then
    if lock_held; then
      message='Wait for the current operation to finish.'
    else
      available=true
    fi
  fi
  jq -nc --arg installed "$installed" --arg bundled "$bundled_release" --argjson available "$available" --arg message "$message" '
    {installed: ($installed | select(length > 0) // null), bundled: ($bundled | select(length > 0) // null),
     available: $available, message: $message}'
}

# ---------------------------------------------------------------------------------------------
# Backups

# Prints backups.json with defaults: {"copy_folder": "", "copy_keep": 7, "plugin_backups": []}.
container_backup_settings_json() {
  container_read_json "$container_backups_file" | jq -c --arg pattern "$container_backup_pattern" '
    {copy_folder: ((.copy_folder | strings) // ""),
     copy_keep: ((.copy_keep | numbers | select(. >= 1 and . <= 365 and . == floor)) // 7),
     plugin_backups: [(.plugin_backups // [])[]? | strings | select(test($pattern))]}' 2>/dev/null ||
    printf '%s' '{"copy_folder":"","copy_keep":7,"plugin_backups":[]}'
}

# Adds a backup that the plugin made and deletes the older plugin backups beyond the newest 3.
# Never deletes other backups, or the backup in container_backup_protected that a restore is about to use.
# Usage: container_record_plugin_backup FILE
container_record_plugin_backup() {
  local file=$1 settings name kept=() removed=() json index=0
  settings=$(container_backup_settings_json)
  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    if (( index < container_plugin_backups_kept )) || [[ "$name" == "${container_backup_protected:-}" ]]; then
      kept+=("$name")
    else
      removed+=("$name")
    fi
    index=$((index + 1))
  done < <({ jq -r '.plugin_backups[]' <<< "$settings"; printf '%s\n' "$file"; } | sort -u |
    while IFS= read -r name; do printf '%s\t%s\n' "$(container_backup_key "$name")" "$name"; done | LC_ALL=C sort -r | cut -f 2)
  json=$(jq -c --args '.plugin_backups = $ARGS.positional' "${kept[@]}" <<< "$settings") || return 1
  container_write_json "$container_backups_file" "$json" || return 1
  for name in "${removed[@]}"; do
    [[ "$name" =~ $container_backup_pattern ]] || continue
    if [[ -f "$container_data/backups/$name" && ! -L "$container_data/backups/$name" ]]; then
      if rm -f -- "$container_data/backups/$name"; then
        container_log "$operation_label" "Removed the older plugin backup $name."
      fi
    fi
  done
  return 0
}

# Runs fluxerd backup in the running container. Sets container_backup_file. Usage: container_make_backup
container_make_backup() {
  local output code=0 path
  container_backup_file=''
  output=$(container_capture docker exec fluxer fluxerd backup --reason unraid) || code=$?
  if (( code != 0 )); then
    if [[ -n "$output" ]]; then container_log_text "$output"; fi
    if jq -e 'type == "object"' <<< "$output" >/dev/null 2>&1; then
      container_backup_error='The data folder does not have enough free space for a backup. Free up space, then retry.'
    else
      container_backup_error='Fluxer could not make the backup. See /var/log/fluxer-unraid.log.'
    fi
    return 1
  fi
  path=${output%$'\n'}
  path=${path##*$'\n'}
  path=${path%$'\r'}
  if [[ ! "$path" =~ $container_archive_pattern || ! "${path##*/}" =~ $container_backup_pattern ]]; then
    container_backup_error='Fluxer did not report where it saved the backup.'
    return 1
  fi
  container_backup_file=${path##*/}
  container_record_plugin_backup "$container_backup_file" ||
    container_log "$operation_label" 'Cannot record the backup in backups.json.'
  return 0
}

# Usage: container_backup_now [REQUEST_ID]
container_backup_now() {
  operation_begin backup Backup "${1:-}"
  operation_notify_subject='Fluxer backup failed'
  operation_step='The backup stopped'
  container_require_layout
  enter_container_dir
  container_data=$(env_value FLUXER_DATA_FOLDER .env) || container_data=''
  [[ -d "$container_data" ]] || fail 'The data folder is missing. Check that its pool or disk is mounted.'
  container_running || fail 'Start Fluxer before you back it up.'
  operation_set_phase backing_up 'Saving a backup. Fluxer shows a maintenance page while it copies.'
  container_make_backup || fail "$container_backup_error"
  operation_message="Backup saved: $container_backup_file."
}

# Usage: container_backup_settings SCHEDULE KEEP COPY_KEEP [COPY_FOLDER]
container_backup_settings() {
  local schedule=$1 keep=$2 copy_keep=$3 copy=${4:-} error settings json
  container_require_layout
  case "$schedule" in daily|weekly|off) ;; *) fail 'Choose daily, weekly or off for the backup schedule.' ;; esac
  if [[ ! "$keep" =~ ^[1-9][0-9]{0,2}$ ]] || (( keep > 365 )); then fail 'Keep from 1 to 365 scheduled backups.'; fi
  if [[ ! "$copy_keep" =~ ^[1-9][0-9]{0,2}$ ]] || (( copy_keep > 365 )); then fail 'Keep from 1 to 365 backup copies.'; fi
  enter_container_dir
  if [[ -n "$copy" ]]; then
    error=$(copy_folder_error "$copy")
    [[ -z "$error" ]] || fail "$error"
    if [[ ! -e "$copy" ]]; then
      mkdir -p -m 700 -- "$copy" || fail "Cannot create the copy folder $copy."
      error=$(copy_folder_error "$copy")
      [[ -z "$error" ]] || fail "$error"
    fi
    [[ -d "$copy" && ! -L "$copy" ]] || fail "The copy folder $copy must be a folder."
  fi
  settings=$(container_backup_settings_json)
  json=$(jq -c --arg copy "$copy" --argjson keep "$copy_keep" '.copy_folder = $copy | .copy_keep = $keep' <<< "$settings") ||
    fail 'Cannot save the backup copy settings.'
  container_env_set fluxer.env FLUXER_BACKUP_SCHEDULE "$schedule" FLUXER_BACKUP_KEEP "$keep" ||
    fail 'Cannot save the backup schedule in fluxer.env.'
  container_write_json "$container_backups_file" "$json" || fail 'Cannot save the backup copy settings.'
  printf '%s\n' 'Backup settings saved. Fluxer uses the new schedule after its next restart.'
}

# Prints the backups for Settings, newest first, as a JSON array.
container_backup_list_json() {
  local data=$1 copy=$2 plugin=$3 name path size key
  {
    for path in "$data/backups" "$copy"; do
      [[ -n "$path" && "$path" == /* ]] || continue
      while IFS= read -r name; do
        [[ -n "$name" ]] || continue
        size=$(stat -c %s -- "$path/$name" 2>/dev/null) || continue
        key=$(container_backup_key "$name") || continue
        if [[ "$path" == "$data/backups" ]]; then
          printf '%s\tdata/%s\t%s\t%s\n' "$key" "$name" "$name" "$size"
        else
          printf '%s\tcopy/%s\t%s\t%s\n' "$key" "$name" "$name" "$size"
        fi
      done < <(container_backup_names "$path")
    done
  } | jq -Rsc --argjson plugin "$plugin" '
    [split("\n")[] | select(length > 0) | split("\t") |
      {key: .[0], id: .[1], name: .[2], size: (.[3] | tonumber)}] |
    sort_by(.key, .id) | reverse |
    map({id, created_at: (.key | "\(.[0:4])-\(.[4:6])-\(.[6:8])T\(.[8:10]):\(.[10:12]):\(.[12:14])Z"),
         size, made_by_plugin: (.name as $name | $plugin | index($name) != null)})' 2>/dev/null || printf '[]'
}

# Prints the backups part of container_info.
container_backups_json() {
  local layout=$1 data schedule keep settings list
  if ! container_layout_active "$layout"; then
    printf '%s' '{"schedule":null,"keep":null,"copy_folder":"","copy_keep":null,"list":[]}'
    return 0
  fi
  data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''
  schedule=$(env_value FLUXER_BACKUP_SCHEDULE "$container_dir/fluxer.env" 2>/dev/null) || schedule=off
  case "$schedule" in daily|weekly|off) ;; *) schedule=off ;; esac
  keep=$(env_value FLUXER_BACKUP_KEEP "$container_dir/fluxer.env" 2>/dev/null) || keep=7
  [[ "$keep" =~ ^[1-9][0-9]{0,2}$ ]] || keep=7
  settings=$(container_backup_settings_json)
  list='[]'
  if [[ "$data" == /* ]]; then
    list=$(container_backup_list_json "$data" "$(jq -r '.copy_folder' <<< "$settings")" "$(jq -c '.plugin_backups' <<< "$settings")")
  fi
  jq -nc --arg schedule "$schedule" --argjson keep "$keep" --argjson settings "$settings" --argjson list "$list" '
    {schedule: $schedule, keep: $keep, copy_folder: $settings.copy_folder, copy_keep: $settings.copy_keep, list: $list}'
}

container_copy_log() { container_log 'Backup copy' "$1"; }

# Cron starts the copy every hour, because Fluxer takes its daily backup at FLUXER_BACKUP_HOUR in
# UTC and the NAS clock can be in any time zone. The copy runs once a day, two hours after that.
container_backup_copy_due() {
  local hour
  hour=$(env_value FLUXER_BACKUP_HOUR "$container_dir/fluxer.env" 2>/dev/null) || hour=3
  [[ "$hour" =~ ^([0-9]|1[0-9]|2[0-3])$ ]] || hour=3
  (( 10#$(date -u '+%H') == (hour + 2) % 24 ))
}

# Logs one line when the daily copy cannot run because another operation holds the lock.
container_backup_copy_skip() {
  local layout copy
  layout=$(fluxer_layout)
  container_layout_active "$layout" || return 0
  copy=$(container_backup_settings_json | jq -r '.copy_folder' 2>/dev/null) || copy=''
  [[ -n "$copy" ]] || return 0
  container_copy_log 'Skipped. Another Fluxer operation is in progress.'
}

# Cron sends standard output and standard error to the same log, so the reason appears only in the dated line.
# fail would print it again. The copy has no EXIT trap that reads the failure variables.
container_copy_fail() {
  container_copy_log "Failed. $1"
  notify_failure 'Fluxer backup copy failed' "$1"
  exit 1
}

# The daily job copies the finished backups to the copy folder and keeps the newest copies.
# Cron passes scheduled; Settings can also run it at once without it.
container_backup_copy_run() {
  local layout settings copy keep data error name leftover index=0 copied_count=0 removed_count=0
  local -A wanted=() present=() source=()
  layout=$(fluxer_layout)
  container_layout_active "$layout" || return 0
  retention_array_available || return 0
  command -v jq >/dev/null || return 0
  settings=$(container_backup_settings_json)
  copy=$(jq -r '.copy_folder' <<< "$settings")
  keep=$(jq -r '.copy_keep' <<< "$settings")
  [[ -n "$copy" ]] || return 0
  container_log_label='Backup copy'
  data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''
  [[ "$data" == /* && -d "$data" ]] || container_copy_fail 'The data folder is missing. Check that its pool or disk is mounted.'
  error=$(copy_folder_error "$copy")
  [[ -z "$error" ]] || container_copy_fail "$error"
  [[ -d "$copy" && ! -L "$copy" ]] || container_copy_fail "The copy folder $copy is missing. Check that its share or disk is available."
  if [[ $(container_fluxer_state 2>/dev/null) == 'running healthy' ]]; then container_mark_initialized; fi
  for leftover in "$copy"/.fluxer-*.tar.zst.partial; do
    if [[ -f "$leftover" && ! -L "$leftover" ]]; then rm -f -- "$leftover"; fi
  done
  while IFS= read -r name; do
    if [[ -n "$name" ]]; then present[$name]=1; fi
  done < <(container_backup_names "$copy")
  while IFS= read -r name; do
    if [[ -n "$name" ]]; then source[$name]=1; fi
  done < <(container_backup_names "$data/backups")
  # Keep the newest copies of all backups. Copy only the ones in that set, so nothing is copied to be deleted.
  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    (( index < keep )) || break
    wanted[$name]=1
    index=$((index + 1))
  done < <(for name in "${!present[@]}" "${!source[@]}"; do printf '%s\t%s\n' "$(container_backup_key "$name")" "$name"; done |
    LC_ALL=C sort -ru | cut -f 2)
  for name in "${!wanted[@]}"; do
    [[ -z "${present[$name]+set}" && -n "${source[$name]+set}" ]] || continue
    if ! cp -- "$data/backups/$name" "$copy/.$name.partial" || ! chmod 600 -- "$copy/.$name.partial" ||
      ! mv -f -- "$copy/.$name.partial" "$copy/$name"; then
      rm -f -- "$copy/.$name.partial"
      container_copy_fail "Cannot copy $name to $copy. Check its free space."
    fi
    container_copy_log "Copied $name."
    copied_count=$((copied_count + 1))
  done
  for name in "${!present[@]}"; do
    [[ -z "${wanted[$name]+set}" ]] || continue
    if rm -f -- "$copy/$name"; then
      container_copy_log "Removed $name."
      removed_count=$((removed_count + 1))
    fi
  done
  if (( copied_count > 0 || removed_count > 0 )); then
    container_copy_log "Completed. Copied $copied_count and removed $removed_count backups."
  fi
  return 0
}

# Restores a safety backup after a failed restore and starts Fluxer. Adds the result to operation_failure.
container_restore_cleanup() {
  [[ "$container_restore_stopped" == true ]] || return 0
  cd -- "$container_dir" 2>/dev/null || return 0
  if [[ "$container_restore_changed" != true ]]; then
    if [[ "$container_restore_was_running" == true ]]; then
      container_logged docker compose up -d
      operation_failure="$operation_failure Fluxer runs with the data it had before."
    fi
    return 0
  fi
  if [[ -z "$container_restore_safety" ]]; then
    operation_failure="$operation_failure Fluxer was stopped, so there is no safety backup. Fluxer stays stopped. Restore another backup in Settings > Fluxer."
    return 0
  fi
  container_log "$operation_label" "Restoring the safety backup $container_restore_safety."
  container_logged docker compose stop --timeout "$container_stop_timeout" fluxer
  if container_logged docker compose run --rm -T fluxer restore "/var/lib/fluxer/backups/$container_restore_safety" &&
    container_logged docker compose up -d && container_wait_healthy 900; then
    operation_failure="$operation_failure Fluxer runs again with the safety backup $container_restore_safety, saved before the restore."
  else
    operation_failure="$operation_failure The safety backup $container_restore_safety could not be restored either. See /var/log/fluxer-unraid.log."
  fi
  return 0
}

# Usage: container_backup_restore ID [REQUEST_ID]
container_backup_restore() {
  local id=$1 kind file source copy when error
  container_restore_stopped=false
  container_restore_changed=false
  container_restore_was_running=false
  container_restore_safety=''
  operation_begin restore Restore "${2:-}"
  operation_notify_subject='Fluxer restore failed'
  operation_step='The restore stopped'
  operation_cleanup=container_restore_cleanup
  kind=${id%%/*}
  file=${id#*/}
  [[ ( "$kind" == data || "$kind" == copy ) && "$file" =~ $container_backup_pattern ]] || fail 'Select a backup from the list.'
  container_require_layout
  # A copy can refill a data folder that is missing or empty after a lost pool. A backup in the data folder cannot.
  if [[ "$kind" == copy ]]; then container_check restore; else container_check; fi
  container_check_config
  if [[ "$kind" == data ]]; then
    source="$container_data/backups/$file"
  else
    copy=$(container_backup_settings_json | jq -r '.copy_folder')
    [[ -n "$copy" ]] || fail 'Set a copy folder before you restore a copy.'
    error=$(copy_folder_error "$copy")
    [[ -z "$error" ]] || fail "$error"
    source="$copy/$file"
  fi
  [[ -f "$source" && ! -L "$source" ]] || fail "The backup $file is missing. Refresh the list, then retry."
  when=$(container_backup_local_time "$file")
  if [[ "$kind" == copy ]] && { [[ ! -e "$container_data" && ! -L "$container_data" ]] || container_folder_empty "$container_data"; }; then
    # fluxerd restore fills an empty folder like a new machine: it makes the database and secrets.env, then
    # restores the backup into them. Docker does not create the folder, and Fluxer must own it, as after setup.
    container_create_data_folder "$container_data"
    if [[ "$container_data_created" == true ]]; then container_log "$operation_label" "Created the missing data folder $container_data."; fi
  fi
  if container_running; then
    container_restore_was_running=true
    # The safety backup can push the chosen backup out of the newest plugin backups. Keep its file.
    if [[ "$kind" == data ]]; then container_backup_protected=$file; fi
    operation_set_phase backing_up 'Saving a safety backup of the current data.'
    container_make_backup || fail "The safety backup failed, so the restore did not start. $container_backup_error"
    container_restore_safety=$container_backup_file
  fi
  operation_set_phase stopping 'Stopping Fluxer for the restore.'
  container_restore_stopped=true
  check_container_dir_entered
  container_logged docker compose stop --timeout "$container_stop_timeout" fluxer || fail 'Docker Compose could not stop Fluxer.'
  operation_set_phase restoring "Restoring the backup from $when."
  container_restore_changed=true
  if [[ "$kind" == data ]]; then
    container_logged docker compose run --rm -T fluxer restore "/var/lib/fluxer/backups/$file" ||
      fail "The restore of the backup from $when failed."
  else
    container_logged docker compose run --rm -T fluxer restore - < "$source" ||
      fail "The restore of the backup from $when failed."
  fi
  operation_set_phase starting 'Starting Fluxer with the restored data.'
  container_logged docker compose up -d || fail "Fluxer did not start after the restore of the backup from $when."
  container_wait_healthy 900 || fail "Fluxer did not become healthy after the restore of the backup from $when."
  container_restore_stopped=false
  container_mark .unraid/autostart || true
  container_mark_initialized
  operation_message="Restored the backup from $when. Anything posted after it is gone."
}

# ---------------------------------------------------------------------------------------------
# container_info

container_setup_json() {
  local pools suggested
  pools=$(container_pools | jq -Rsc 'split("\n") | map(select(length > 0))' 2>/dev/null) || pools='[]'
  suggested=$(container_suggested_data_folder 2>/dev/null) || suggested=''
  jq -nc --argjson pools "$pools" --arg suggested "$suggested" '{pools: $pools, suggested: ($suggested | select(length > 0) // null)}'
}

container_info() {
  local layout setup data='' domain='' release operation backups move route auto refused
  if ! command -v jq >/dev/null; then
    printf '%s\n' '{"layout":null,"setup":{"pools":[],"suggested":null},"data_folder":null,"domain":null,"release":{"installed":null,"bundled":null,"available":false,"message":"Fluxer needs jq."},"operation":{"operation":null,"state":"idle","phase":null,"message":"","request_id":null,"started_at":null,"finished_at":null},"backups":{"schedule":null,"keep":null,"copy_folder":"","copy_keep":null,"list":[]},"move":{"state":"none","available":false,"message":"","data_folder":null,"moved_at":null,"left_out_settings":[]},"tunnel_route":{"service":"HTTP","url":"fluxer:8080"},"auto_upgrade":{"enabled":false,"last_attempt":null},"refused":null}'
    return 0
  fi
  layout=$(fluxer_layout)
  setup=$(container_setup_json) || setup='{"pools":[],"suggested":null}'
  route='{"service":"HTTP","url":"fluxer:8080"}'
  case "$layout" in
    container|moved)
      data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''
      domain=$(env_value FLUXER_DOMAIN "$container_dir/fluxer.env" 2>/dev/null) || domain=''
      ;;
    classic|moving|move_interrupted)
      domain=$(env_value FLUXER_DOMAIN "$project_dir/.env" 2>/dev/null) || domain=''
      route='{"service":"HTTPS","url":"traefik:443"}'
      ;;
  esac
  release=$(container_release_json "$layout") || release='{"installed":null,"bundled":null,"available":false,"message":""}'
  operation=$(container_operation_json) || operation='{"operation":null,"state":"idle","phase":null,"message":"","request_id":null,"started_at":null,"finished_at":null}'
  backups=$(container_backups_json "$layout") || backups='{"schedule":null,"keep":null,"copy_folder":"","copy_keep":null,"list":[]}'
  move=$(move_info_json 2>/dev/null) || move='{"state":"none","available":false,"message":"","data_folder":null,"moved_at":null,"left_out_settings":[]}'
  auto=$(auto_upgrade_layout_info "$layout" 2>/dev/null) || auto='{"enabled":false,"last_attempt":null}'
  refused=$(refused_info) || refused=null
  jq -n --arg layout "$layout" --argjson setup "$setup" --arg data "$data" --arg domain "$domain" \
    --argjson release "$release" --argjson operation "$operation" --argjson backups "$backups" \
    --argjson move "$move" --argjson route "$route" --argjson auto "$auto" --argjson refused "$refused" '
    {layout: $layout, setup: $setup, data_folder: ($data | select(length > 0) // null),
     domain: ($domain | select(length > 0) // null), release: $release, operation: $operation,
     backups: $backups, move: $move, tunnel_route: $route, auto_upgrade: $auto, refused: $refused}'
}
