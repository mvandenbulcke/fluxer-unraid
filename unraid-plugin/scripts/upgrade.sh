#!/bin/bash
# fluxerctl sources this library after it sets the shared settings. It sources upgrade.sh first,
# because restore.sh, retention.sh and auto-upgrade.sh use upgrade_dir when they load.
# From fluxerctl: project_dir, plugin_dir, lock_file, fail (which also sets upgrade_failure),
# notify_failure, env_value, check_runtime, check_project_ownership, project_real_path,
# project_privacy_error, enter_project_dir, check_project_dir_entered and managed_ingress_known.
# Unraid runs only the Linux branch of each $OSTYPE check. The other branches are untested.
# The upgrade and restore write their dated lines and the Docker Compose output to standard output,
# which Settings and the daily job append to /var/log/fluxer-unraid.log.
# shellcheck disable=SC2154

# fluxerctl can source redact.sh itself, so load it only once.
# shellcheck source=redact.sh
declare -F redact_output >/dev/null || source "$(dirname -- "${BASH_SOURCE[0]}")/redact.sh"

upgrade_dir="$project_dir-upgrades"
upgrade_pending_file="$upgrade_dir/pending"
upgrade_status_file="$upgrade_dir/status.json"
upgrade_manifest="$plugin_dir/upgrade.tsv"
upgrade_bundle="$plugin_dir/bundle"
upgrade_compose_files=(
  docker-compose.yml docker-compose.proxy.yml compose.unraid.yml
  compose.ingress.yml compose.voice-direct.yml
)
# Seconds to wait for health checks after an upgrade or restore, and for each container to stop.
upgrade_wait_timeout=600
upgrade_stop_timeout=60
upgrade_containers_warning='Some Fluxer containers may still run. Stop them in the Docker tab.'
upgrade_mount_root=${FLUXER_MOUNT_ROOT:-/mnt}

# Writes a dated line to the log, such as: 2026-12-02 03:00:00 Upgrade: Started.
# Usage: upgrade_log LABEL MESSAGE
upgrade_log() { printf '%s %s: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" "$2"; }

# Copies command output to the log without the secret values of the given project folders: the
# settings in .env and every file in secrets/. Missing folders and files are skipped.
# Usage: some_command 2>&1 | upgrade_redact FOLDER...
upgrade_redact() {
  local folder
  local -a files=()
  for folder in "$@"; do
    [[ -n "$folder" ]] || continue
    files+=("$folder/.env" "$folder"/secrets/*)
  done
  redact_output "${files[@]}"
}

upgrade_pending() { [[ -e "$upgrade_pending_file" || -L "$upgrade_pending_file" ]]; }
# The recovery marker names the operation that last changed the project. Older versions left it empty.
upgrade_pending_record() {
  if upgrade_dir_is_private && [[ -f "$upgrade_pending_file" && ! -L "$upgrade_pending_file" ]]; then
    jq -ce 'select(type == "object")' "$upgrade_pending_file" 2>/dev/null && return 0
  fi
  printf '{}'
}
upgrade_pending_owner() { upgrade_pending_record | jq -r '.operation | select(. == "upgrade" or . == "restore")' 2>/dev/null || true; }
pending_marker_record() {
  jq -nc --arg operation "$1" --arg request_id "$2" --arg selected_id "${3:-}" '
    {operation: $operation, request_id: ($request_id | select(length > 0) // null),
     selected_id: ($selected_id | select(length > 0) // null)}'
}
replace_pending_marker() {
  local temporary
  temporary=$(mktemp "$upgrade_dir/.pending-XXXXXX") || return 1
  if ! printf '%s\n' "$1" > "$temporary" || ! mv -f -- "$temporary" "$upgrade_pending_file"; then
    rm -f -- "$temporary"
    return 1
  fi
}
check_upgrade_pending() {
  if upgrade_pending; then
    if [[ $(upgrade_pending_owner) == restore ]]; then
      fail 'A restore needs recovery. See Restore from backup before you start Fluxer.'
    fi
    fail 'An upgrade needs recovery. See the upgrade status before you start Fluxer.'
  fi
}

# Fluxer releases are dates and times, such as 2026.1114.195738. Upstream drops the leading zeros
# of the time, as in 2026.1124.80040, so the parts compare as numbers, not as text.
valid_release() { [[ "$1" =~ ^[0-9]{4}\.[0-9]{4}\.[0-9]{1,6}$ ]]; }
release_before() {
  local year month time other_year other_month other_time
  valid_release "$1" && valid_release "$2" || return 1
  IFS=. read -r year month time <<< "$1"
  IFS=. read -r other_year other_month other_time <<< "$2"
  (( 10#$year < 10#$other_year ||
     (10#$year == 10#$other_year && (10#$month < 10#$other_month ||
       (10#$month == 10#$other_month && 10#$time < 10#$other_time))) ))
}

release_version() {
  [[ -f "$1" && ! -L "$1" ]] || return 1
  jq -er '.release | strings | select(test("^[0-9]{4}\\.[0-9]{4}\\.[0-9]{1,6}$"))' "$1" 2>/dev/null
}

# upgrade.tsv has one block for each supported source release, separated by a blank line. A block
# starts with the source and target releases, separated by a tab. Each of the 8 deployment files
# then has a line with its path, source SHA256 and target SHA256. All blocks share one target.
# Usage: read_upgrade_manifest [SOURCE]. It checks every block and selects the block for SOURCE,
# or the first block without one. It fails when the file is invalid or has no block for SOURCE.
read_upgrade_manifest() {
  local wanted=${1:-} line path previous next extra source target='' seen=' ' sources=' '
  local count=0 blocks=0 in_block=false selected=false
  upgrade_paths=()
  upgrade_previous_hashes=()
  upgrade_next_hashes=()
  upgrade_source=''
  upgrade_target=''
  [[ -f "$upgrade_manifest" && ! -L "$upgrade_manifest" ]] || return 1
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ -z "$line" ]]; then
      if [[ "$in_block" == true ]]; then
        [[ $count == 8 ]] || return 1
        in_block=false
        blocks=$((blocks + 1))
      fi
      continue
    fi
    if [[ "$in_block" == false ]]; then
      IFS=$'\t' read -r source next extra <<< "$line"
      [[ -z "$extra" && "$sources" != *" $source "* ]] && release_before "$source" "$next" || return 1
      [[ -z "$target" || "$next" == "$target" ]] || return 1
      target=$next
      sources+="$source "
      in_block=true
      count=0
      seen=' '
      selected=false
      if [[ -z "$upgrade_source" && ( -z "$wanted" || "$wanted" == "$source" ) ]]; then
        selected=true
        upgrade_source=$source
        upgrade_target=$target
      fi
      continue
    fi
    IFS=$'\t' read -r path previous next extra <<< "$line"
    case "$path" in
      docker-compose.yml|docker-compose.proxy.yml|compose.unraid.yml|compose.ingress.yml|compose.voice-direct.yml|Caddyfile|.env.example|UPSTREAM.json) ;;
      *) return 1 ;;
    esac
    [[ "$seen" != *" $path "* && -z "$extra" &&
       "$previous" =~ ^[0-9a-f]{64}$ && "$next" =~ ^[0-9a-f]{64}$ ]] || return 1
    seen+="$path "
    count=$((count + 1))
    if [[ "$selected" == true ]]; then
      upgrade_paths+=("$path")
      upgrade_previous_hashes+=("$previous")
      upgrade_next_hashes+=("$next")
    fi
  done < "$upgrade_manifest"
  if [[ "$in_block" == true ]]; then
    [[ $count == 8 ]] || return 1
    blocks=$((blocks + 1))
  fi
  [[ $blocks -gt 0 && -n "$upgrade_source" ]]
}

upgrade_hash_matches() {
  local digest
  [[ -f "$1" && ! -L "$1" ]] || return 1
  digest=$(sha256sum < "$1") || return 1
  [[ "${digest%% *}" == "$2" ]]
}

# Start replaces older managed ingress files, so the project can already have the bundled file.
upgrade_ingress_matches() {
  local digest
  [[ -f "$project_dir/compose.ingress.yml" && ! -L "$project_dir/compose.ingress.yml" ]] || return 1
  digest=$(sha256sum < "$project_dir/compose.ingress.yml") || return 1
  digest=${digest%% *}
  [[ "$digest" == "$1" ]] || managed_ingress_known "$digest"
}

upgrade_file_error() {
  local index path
  for index in "${!upgrade_paths[@]}"; do
    path=${upgrade_paths[$index]}
    if ! upgrade_hash_matches "$upgrade_bundle/$path" "${upgrade_next_hashes[$index]}"; then
      printf 'The bundled file %s does not match the upgrade manifest. Reinstall the Fluxer plugin.' "$path"
      return 0
    fi
    if [[ "$path" == compose.ingress.yml ]] && upgrade_ingress_matches "${upgrade_next_hashes[$index]}"; then
      continue
    fi
    if ! upgrade_hash_matches "$project_dir/$path" "${upgrade_previous_hashes[$index]}"; then
      printf 'The project file %s differs from the supported source release. Use the manual upgrade guide.' "$path"
      return 0
    fi
  done
}

upgrade_layout_error() {
  local saved_files data root actual_data expected_files
  if [[ -L "$project_dir" || ! -f "$project_dir/.env" || -L "$project_dir/.env" ]]; then
    printf '%s' 'The automatic upgrade requires the standard project folder and .env file.'
    return 0
  fi
  saved_files=$(env_value COMPOSE_FILE) || saved_files=''
  expected_files=$(IFS=:; printf '%s' "${upgrade_compose_files[*]}")
  if [[ "$saved_files" != "$expected_files" ]]; then
    printf '%s' 'This project uses a custom Compose file list. Use the manual upgrade guide.'
    return 0
  fi
  data=$(env_value FLUXER_DATA_DIR) || data=''
  root=$(realpath "$project_dir" 2>/dev/null) || root=''
  actual_data=$(realpath "$data" 2>/dev/null) || actual_data=''
  if [[ -z "$root" || ! -d "$data" || -L "$project_dir/data" || "$actual_data" != "$root/data" ]]; then
    printf '%s' 'The automatic upgrade requires storage in the project data folder. Use the manual upgrade guide.'
  fi
}

upgrade_env_keys() {
  local line
  [[ -f "$1" && ! -L "$1" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)= ]]; then printf '%s\n' "${BASH_REMATCH[1]}"; fi
  done < "$1"
  return 0
}

upgrade_env_error() {
  local key source_keys live_keys added=''
  source_keys=$'\n'$(upgrade_env_keys "$project_dir/.env.example")$'\n'
  live_keys=$'\n'$(upgrade_env_keys "$project_dir/.env")$'\n'
  while IFS= read -r key; do
    [[ "$source_keys" != *$'\n'"$key"$'\n'* && "$live_keys" != *$'\n'"$key"$'\n'* &&
       ", $added, " != *", $key, "* ]] || continue
    added+="${added:+, }$key"
  done < <(upgrade_env_keys "$upgrade_bundle/.env.example")
  if [[ -n "$added" ]]; then
    printf 'The bundled release adds settings that this project does not have: %s. Use the manual upgrade guide.' "$added"
  fi
  return 0
}

upgrade_dir_is_private() {
  [[ -d "$upgrade_dir" && ! -L "$upgrade_dir" && -O "$upgrade_dir" ]] &&
    [[ -n $(find "$upgrade_dir" -prune -perm 0700 -print) ]]
}

upgrade_previous_status() {
  local status_file=${1:-$upgrade_status_file}
  if upgrade_dir_is_private && [[ -f "$status_file" && ! -L "$status_file" ]]; then
    jq -ce 'select(type == "object")' "$status_file" 2>/dev/null && return 0
  fi
  printf '{}'
}

upgrade_info() {
  local installed target previous state message available phase locked error marker owner
  if ! command -v jq >/dev/null; then
    printf '%s\n' '{"installed":null,"target":null,"available":false,"state":"unavailable","message":"The upgrade requires jq."}'
    return 0
  fi
  installed=$(release_version "$project_dir/UPSTREAM.json") || installed=''
  target=$(release_version "$upgrade_bundle/UPSTREAM.json") || target=''
  previous=$(upgrade_previous_status)
  state=$(jq -r '.state // ""' <<< "$previous")
  message=$(jq -r '.message // ""' <<< "$previous")
  phase=$(jq -r '.phase // ""' <<< "$previous")
  available=false
  locked=false
  if [[ -e "$lock_file" ]] && ! flock -n "$lock_file" true; then locked=true; fi
  if [[ "$locked" == false && "$state" == running ]]; then
    # The upgrade can finish between the status read and the lock check. Read the final status.
    previous=$(upgrade_previous_status)
    state=$(jq -r '.state // ""' <<< "$previous")
    message=$(jq -r '.message // ""' <<< "$previous")
    phase=$(jq -r '.phase // ""' <<< "$previous")
    if [[ -e "$lock_file" ]] && ! flock -n "$lock_file" true; then locked=true; fi
  fi
  if [[ "$phase" == recovery ]] && ! upgrade_pending; then
    # Manual recovery removed the marker.
    phase=''
    message='A previous upgrade failed and its recovery marker was removed. Check the project, then start Fluxer or retry the upgrade.'
  fi
  if [[ "$locked" == true && "$state" == running ]]; then
    :
  elif upgrade_pending; then
    marker=$(upgrade_pending_record)
    owner=$(jq -r '.operation // ""' <<< "$marker")
    if [[ "$locked" == true && "$state" == completed ]] &&
      jq -e --argjson status "$previous" '. == {} or (.operation == "upgrade" and .request_id == $status.request_id)' <<< "$marker" >/dev/null; then
      state=running
      phase=finishing
      message='Saving the upgrade result.'
    elif [[ "$owner" == restore ]]; then
      state=unavailable
      phase=recovery
      if [[ "$locked" == true ]]; then
        message='A restore is in progress. See Restore from backup.'
      else
        message='A restore needs recovery. See Restore from backup.'
      fi
    elif [[ "$state" != failed || "$phase" != recovery ]]; then
      state=interrupted
      phase=recovery
      message='The upgrade was interrupted. Check the backup and follow the recovery guide before starting Fluxer.'
    fi
  elif [[ ! -f "$project_dir/.env" ]]; then
    state=idle
    message='Configure Fluxer before you upgrade it.'
  elif [[ -n "$installed" && "$installed" == "$target" ]]; then
    if [[ "$state" != completed ]]; then
      state=idle
      message='The project already uses the bundled Fluxer release.'
    fi
  elif ! read_upgrade_manifest "$installed" || [[ "$installed" != "$upgrade_source" || "$target" != "$upgrade_target" ]]; then
    state=unavailable
    message='There is no supported automatic upgrade for this project. See the manual upgrade guide.'
  else
    error=$(upgrade_layout_error)
    if [[ -z "$error" ]]; then error=$(upgrade_file_error); fi
    if [[ -z "$error" ]]; then error=$(upgrade_env_error); fi
    # The upgrade refuses these cases before it stops Fluxer. Do not offer it until they are fixed.
    if [[ -z "$error" ]]; then error=$(upgrade_start_first_error); fi
    if [[ -z "$error" ]]; then error=$(project_privacy_error); fi
    if [[ -n "$error" ]]; then
      state=unavailable
      message=$error
    else
      available=true
      if [[ "$state" == running ]]; then
        state=failed
        message='The upgrade was interrupted before it replaced the project files. Select Start Fluxer to resume the original release, or retry the upgrade.'
      elif [[ "$state" != failed ]]; then
        state=ready
        message='The bundled upgrade is ready. Fluxer will stop for the backup and start after the update.'
      fi
    fi
  fi
  jq -n --argjson previous "$previous" --arg installed "$installed" --arg target "$target" \
    --arg state "$state" --arg message "$message" --arg phase "$phase" --argjson available "$available" '
    {installed: ($installed | select(length > 0) // null), target: ($target | select(length > 0) // null),
     available: $available, state: $state, message: $message, phase: ($phase | select(length > 0) // null),
     backup: ($previous.backup // null), request_id: ($previous.request_id // null)}'
}

# Prints what Start must apply before the upgrade. Start installs a newer managed ingress file,
# which can change the Compose layout, and applies saved Cloudflare tokens.
upgrade_start_first_error() {
  if ! cmp -s -- "$upgrade_bundle/compose.ingress.yml" "$project_dir/compose.ingress.yml"; then
    printf '%s' 'Select Start Fluxer to update the managed ingress file before you upgrade.'
  elif [[ -e "$project_dir/.cloudflare-tokens-changed" ]]; then
    printf '%s' 'Select Start Fluxer to apply the saved Cloudflare tokens before you upgrade.'
  fi
  return 0
}

# The upgrade runs this inside the entered project folder.
check_backup_source() {
  local symlink error
  symlink=$(find . -type l -print -quit 2>/dev/null) || upgrade_fail 'Cannot check the project backup paths.'
  [[ -z "$symlink" ]] || upgrade_fail 'The project contains a symbolic link. Back up the linked data and use the manual upgrade guide.'
  # The upgrade runs the project files as root, and the backup keeps their owners.
  error=$(project_privacy_error entered)
  [[ -z "$error" ]] || upgrade_fail "$error"
}

sync_upgrade_storage() {
  # The /mnt/user FUSE file system ignores sync -f, so flush every file system.
  sync >/dev/null 2>&1 || upgrade_fail 'Cannot flush the project files to storage.'
}

# Prints each pool or array disk folder that holds part of a /mnt/user share folder, one per line.
share_backing_folders() {
  local relative candidate
  [[ "$1" == "$upgrade_mount_root/user/"* ]] || return 0
  relative=${1#"$upgrade_mount_root/user/"}
  for candidate in "$upgrade_mount_root"/*/"$relative"; do
    case "${candidate#"$upgrade_mount_root/"}" in user/*|user0/*|disks/*|remotes/*|addons/*|rootshare/*) continue ;; esac
    [[ -d "$candidate" ]] || continue
    printf '%s\n' "$candidate"
  done
  return 0
}

# Prints the free space in KiB where new files in a folder are stored.
upgrade_free_space() {
  local path candidate folders free lowest=''
  path=$(realpath -- "$1") || return 1
  # User shares report combined space. Check each pool or disk that holds the folder.
  folders=$(share_backing_folders "$path") || return 1
  while IFS= read -r candidate; do
    [[ -n "$candidate" ]] || continue
    free=$(df -Pk -- "$candidate" | awk 'NR == 2 { print $4 }') || return 1
    [[ "$free" =~ ^[0-9]+$ ]] || return 1
    if [[ -z "$lowest" ]] || (( free < lowest )); then lowest=$free; fi
  done <<< "$folders"
  if [[ -z "$lowest" ]]; then
    lowest=$(df -Pk -- "$path" | awk 'NR == 2 { print $4 }') || return 1
  fi
  [[ "$lowest" =~ ^[0-9]+$ ]] || return 1
  printf '%s\n' "$lowest"
}

# Fails unless the folder for a copy has the size of the source plus 10%, and at least 2 GiB more.
check_copy_space() {
  local source=$1 label=$2 size free extra required
  size=$( { du -sk -- "$source" 2>/dev/null || true; } | awk 'NR == 1 { print $1 }')
  [[ "$size" =~ ^[0-9]+$ ]] || upgrade_fail 'Cannot measure the size of the data to copy.'
  free=$(upgrade_free_space "$upgrade_dir") || upgrade_fail 'Cannot check the free space for the copy.'
  extra=$(( size / 10 ))
  if (( extra < 2097152 )); then extra=2097152; fi
  required=$(( size + extra ))
  if (( free < required )); then
    upgrade_fail "$label needs about $(( (required + 1048575) / 1048576 )) GiB of free space. Only $(( free / 1048576 )) GiB is free. Free up space before you retry."
  fi
  return 0
}

remove_interrupted_copies() {
  local leftover
  # Only these temporary folders remain after an interrupted copy. Preserved projects are never removed.
  for leftover in "$upgrade_dir"/.backup-?????? "$upgrade_dir"/stage-?????? "$upgrade_dir"/.restore-stage-??????; do
    retention_private_directory "$leftover" || continue
    # Older versions created the recovery marker before the backup copy. Keep that copy for recovery.
    if [[ "${leftover##*/}" == .backup-* ]] && upgrade_pending; then continue; fi
    if [[ "$OSTYPE" == linux* ]]; then
      retention_unmounted "$leftover" || continue
      rm -rf --one-file-system -- "$leftover" || true
    else
      rm -rf -- "$leftover" || true
    fi
  done
  for leftover in "$upgrade_dir"/displaced-??????; do
    retention_private_directory "$leftover" || continue
    [[ ! -e "$leftover/project" && ! -L "$leftover/project" ]] || continue
    rm -f -- "$leftover/$restore_preserved_record"
    rmdir -- "$leftover" 2>/dev/null || true
  done
  return 0
}

check_container_compose_files() {
  local owner_files container file_list resolved path index
  local -a files
  resolved=$(project_real_path) || upgrade_fail 'Cannot check the project folder.'
  owner_files=$(docker ps -a --filter label=com.docker.compose.project=fluxer \
    --format '{{.ID}}|{{.Label "com.docker.compose.project.config_files"}}' 2>/dev/null) ||
    upgrade_fail 'Cannot check the Compose files used by the existing containers.'
  while IFS='|' read -r container file_list; do
    [[ -n "$container" ]] || continue
    IFS=, read -ra files <<< "$file_list"
    [[ -n "$file_list" && ${#files[@]} == "${#upgrade_compose_files[@]}" ]] ||
      upgrade_fail 'The existing containers use a custom Compose file list. Use the manual upgrade guide.'
    for index in "${!upgrade_compose_files[@]}"; do
      path=${upgrade_compose_files[$index]}
      [[ "${files[$index]}" == "$project_dir/$path" || "${files[$index]}" == "$resolved/$path" ]] ||
        upgrade_fail 'The existing containers use different Compose files. Use the manual upgrade guide.'
    done
  done <<< "$owner_files"
}

write_upgrade_status() {
  local status_tmp
  if [[ "$1" == running ]]; then upgrade_phase=$2; fi
  status_tmp=$(mktemp "$upgrade_dir/.status-XXXXXX") || return 1
  if ! jq -n --arg state "$1" --arg phase "$2" --arg message "$3" \
    --arg backup "$upgrade_backup" --arg request_id "$upgrade_request_id" '
    {state: $state, phase: $phase, message: $message,
     backup: ($backup | select(length > 0) // null), request_id: ($request_id | select(length > 0) // null)}' > "$status_tmp" ||
    ! mv -f -- "$status_tmp" "$upgrade_status_file"; then
    rm -f -- "$status_tmp"
    return 1
  fi
}

upgrade_fail() {
  upgrade_failure=$1
  fail "$1"
}

# Writes the dated failure line. The scheduled upgrade keeps its own label and sends an alert.
upgrade_log_failure() {
  if [[ "$upgrade_scheduled" == true ]]; then
    auto_upgrade_log "Failed. $upgrade_failure"
    notify_failure 'Fluxer scheduled upgrade failed' "$upgrade_failure"
  else
    upgrade_log Upgrade "Failed. $upgrade_failure"
  fi
  return 0
}

# Until the upgrade can save its status, a refusal writes only the failure line.
upgrade_early_exit() {
  local code=$1
  trap - EXIT
  set +e
  if (( code != 0 )); then upgrade_log_failure; fi
  exit "$code"
}

cleanup_upgrade() {
  local code=$1 running
  trap - EXIT
  set +e
  if (( code != 0 )); then
    if [[ "$upgrade_files_started" == true ]]; then
      upgrade_failure="$upgrade_failure Restore the matching backup before starting Fluxer."
      if [[ "$upgrade_launch_started" == true ]] && { ! docker compose stop --timeout "$upgrade_stop_timeout" 2>&1 | upgrade_redact . ||
        ! running=$(docker ps --filter label=com.docker.compose.project=fluxer --format '{{.ID}}' 2>/dev/null) ||
        [[ -n "$running" ]]; }; then
        upgrade_failure="$upgrade_failure $upgrade_containers_warning"
      fi
      write_upgrade_status failed recovery "$upgrade_failure"
    else
      if [[ "$upgrade_created_pending" == true ]]; then rm -f -- "$upgrade_pending_file"; fi
      if [[ "$upgrade_stop_started" == true ]]; then
        upgrade_failure="$upgrade_failure Select Start Fluxer to resume the original release."
      fi
      write_upgrade_status failed "$upgrade_phase" "$upgrade_failure"
    fi
    # The scheduled upgrade does not retry a release that failed. Retry it from Settings.
    if [[ -n "${upgrade_target:-}" && "${upgrade_target:-}" == "$upgrade_expected" ]]; then
      auto_upgrade_record_attempt "$upgrade_target"
    fi
    upgrade_log_failure
  fi
  if [[ -n "$upgrade_stage" ]]; then rm -rf -- "$upgrade_stage"; fi
  if [[ -n "$upgrade_backup_dir" && -z "$upgrade_backup" ]]; then rm -rf -- "$upgrade_backup_dir"; fi
  exit "$code"
}

check_local_upgrade_storage() {
  local config=$1 backing_root=${2:-$project_dir} volume device backing_device actual volume_names canonical
  local storage_keys='["edge-config","edge-data","media-proxy-tmp","meilisearch-data","nats-data","postgres-data","seaweedfs-data","valkey-data"]'
  # An exclusive share reaches the project through a symbolic link. Accept both paths.
  # Ingress files before the Traefik file provider also mount the Docker socket.
  canonical=$(project_real_path) || upgrade_fail 'Cannot check the project folder.'
  # jq 1.8 binds "A and B as $x" as "(A and B) as $x", and jq 1.7 as "A and (B as $x)".
  # Keep each binding in parentheses so both versions read the filter the same way.
  if ! jq -e --arg root "$project_dir" --arg canonical "$canonical" --argjson keys "$storage_keys" '
    def in_project: . as $path | any($root, $canonical; . as $base | $path | startswith($base + "/"));
    .name == "fluxer" and (.services | has("api")) and (.volumes | keys == $keys) and
    (all(.volumes | to_entries[]; .key as $key | .value |
      .name == ("fluxer_" + $key) and .driver == "local" and (.external // false) == false and
      (.driver_opts as $options |
        any($root, $canonical; $options == {device: (. + "/data/" + $key), type: "none", o: "bind"})))) and
    (all(.services[].volumes[]?; .type != "bind" or .source == "/var/run/docker.sock" or
      (.source | in_project))) and
    (.services.api.environment |
      (.FLUXER_POSTGRES_HOST // "postgres") == "postgres" and (.FLUXER_POSTGRES_URL // "") == "" and
      ((.FLUXER_POSTGRES_PORT // "") as $port | ($port == "" or $port == "5432")) and
      (.FLUXER_KV_URL // "redis://valkey:6379/0") == "redis://valkey:6379/0" and
      (.FLUXER_NATS_URL // "nats://nats:4222") == "nats://nats:4222" and
      (.FLUXER_NATS_JETSTREAM_URL // "nats://nats:4222") == "nats://nats:4222" and
      (.FLUXER_SVC_NATS_URL // "nats://nats:4222") == "nats://nats:4222" and
      (.FLUXER_SEARCH_URL // "http://meilisearch:7700") == "http://meilisearch:7700" and
      (.FLUXER_S3_ENDPOINT // "http://seaweedfs:8333") == "http://seaweedfs:8333")' "$config" >/dev/null 2>&1; then
    upgrade_fail 'The effective Compose configuration uses unsupported storage settings. Use the manual upgrade guide.'
  fi
  volume_names=$(docker volume ls --format '{{.Name}}' 2>/dev/null) || upgrade_fail 'Cannot check the existing Docker volumes.'
  while IFS=$'\t' read -r volume device; do
    backing_device="$backing_root/data/${device##*/}"
    [[ -d "$backing_device" && ! -L "$backing_device" ]] || upgrade_fail 'A required data folder is missing or uses a symbolic link.'
    if [[ $'\n'"$volume_names"$'\n' == *$'\n'"$volume"$'\n'* ]]; then
      actual=$(docker volume inspect "$volume" --format '{{json .Options}}' 2>/dev/null) || upgrade_fail 'Cannot read the existing Docker volume settings.'
      if ! jq -e --arg device "$device" '. == {device: $device, type: "none", o: "bind"}' <<< "$actual" >/dev/null 2>&1; then
        upgrade_fail 'An existing Docker volume uses another data folder. Use the manual upgrade guide.'
      fi
    fi
  done < <(jq -r '.volumes[] | [.name, .driver_opts.device] | @tsv' "$config")
}

# Removes the images that only the previous release used. Docker keeps an image that a container still uses.
remove_previous_images() {
  local image
  while IFS= read -r image; do
    [[ -n "$image" ]] || continue
    docker image rm -- "$image" >/dev/null 2>&1 || true
  done <<< "$upgrade_old_images"
  return 0
}

# The upgrade runs this inside the entered project folder.
install_upgrade_file() {
  local path=$1 temporary
  temporary=$(mktemp ./.fluxer-upgrade-file-XXXXXX) || return 1
  if ! cat -- "$upgrade_stage/$path" > "$temporary" || ! mv -f -- "$temporary" "$path"; then
    rm -f -- "$temporary"
    return 1
  fi
}

# Usage: run_upgrade RELEASE [REQUEST_ID [scheduled]]
run_upgrade() {
  local expected=$1 installed index path error running env_digest backup_final marker
  local candidate_args=(--project-directory "$project_dir" --env-file "$project_dir/.env")
  upgrade_request_id=${2:-}
  upgrade_scheduled=false
  if [[ "${3:-}" == scheduled ]]; then upgrade_scheduled=true; fi
  valid_release "$expected" || fail 'Select a valid bundled Fluxer release.'
  [[ -z "$upgrade_request_id" || "$upgrade_request_id" =~ ^[0-9a-f]{32}$ ]] || fail 'The upgrade request ID is invalid.'
  upgrade_failure='The upgrade stopped because an operation failed.'
  # The scheduled upgrade writes its own start line before it calls this function.
  if [[ "$upgrade_scheduled" == false ]]; then
    installed=$(release_version "$project_dir/UPSTREAM.json") || installed=''
    upgrade_log Upgrade "Started. Upgrading Fluxer ${installed:+$installed }to $expected."
  fi
  trap 'upgrade_early_exit "$?"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' HUP TERM
  command -v jq >/dev/null || fail 'The upgrade requires jq.'
  [[ -f "$project_dir/.env" ]] || fail 'Configure Fluxer before you upgrade it.'
  check_upgrade_pending
  if [[ ! -e "$upgrade_dir" && ! -L "$upgrade_dir" ]]; then mkdir -m 700 -- "$upgrade_dir"; fi
  upgrade_dir_is_private || fail 'The upgrade folder must belong to the administrator and use mode 700.'
  [[ ! -L "$upgrade_status_file" && ( ! -e "$upgrade_status_file" || -f "$upgrade_status_file" ) ]] ||
    fail 'The upgrade status path must be a regular file.'
  upgrade_expected=$expected
  upgrade_backup=''
  upgrade_backup_dir=''
  upgrade_stage=''
  upgrade_old_images=''
  upgrade_phase=checking
  upgrade_created_pending=false
  upgrade_stop_started=false
  upgrade_files_started=false
  upgrade_launch_started=false
  trap 'cleanup_upgrade "$?"' EXIT
  write_upgrade_status running checking 'Checking the bundled release and project files.'
  remove_interrupted_copies
  read_upgrade_manifest || upgrade_fail 'The plugin does not have a valid upgrade manifest.'
  [[ "$upgrade_target" == "$expected" && $(release_version "$upgrade_bundle/UPSTREAM.json") == "$expected" ]] ||
    upgrade_fail 'The bundled release changed. Refresh the upgrade details.'
  installed=$(release_version "$project_dir/UPSTREAM.json") || installed=''
  if [[ -z "$installed" ]] || ! read_upgrade_manifest "$installed"; then
    upgrade_fail 'The installed release is outside this upgrade path. Use the manual upgrade guide.'
  fi
  error=$(upgrade_layout_error)
  [[ -z "$error" ]] || upgrade_fail "$error"
  error=$(upgrade_file_error)
  [[ -z "$error" ]] || upgrade_fail "$error"
  error=$(upgrade_env_error)
  [[ -z "$error" ]] || upgrade_fail "$error"
  error=$(upgrade_start_first_error)
  [[ -z "$error" ]] || upgrade_fail "$error"
  # From here on, the upgrade uses the project folder that it checked, through relative paths.
  enter_project_dir
  check_backup_source
  check_runtime
  check_project_ownership
  check_container_compose_files
  for path in cloudflare-dns-token cloudflare-tunnel-token; do
    [[ -s "secrets/$path" ]] || upgrade_fail 'Save both Cloudflare tokens before you upgrade Fluxer.'
  done
  env_digest=$(sha256sum < .env) || upgrade_fail 'Cannot check the saved instance settings.'
  env_digest=${env_digest%% *}

  upgrade_stage=$(mktemp -d "$upgrade_dir/stage-XXXXXX") || upgrade_fail 'Cannot create the upgrade staging folder.'
  for index in "${!upgrade_paths[@]}"; do
    path=${upgrade_paths[$index]}
    cp -- "$upgrade_bundle/$path" "$upgrade_stage/$path" || upgrade_fail 'Cannot stage the bundled release files.'
    upgrade_hash_matches "$upgrade_stage/$path" "${upgrade_next_hashes[$index]}" ||
      upgrade_fail 'A staged release file does not match the upgrade manifest. Refresh the upgrade details.'
  done
  for path in "${upgrade_compose_files[@]}"; do candidate_args+=(-f "$upgrade_stage/$path"); done
  # The configuration holds every setting, so only the error output reaches the log.
  { docker compose config --format json 2>&1 >&3 3>&- | upgrade_redact .; } 3> "$upgrade_stage/current.json" ||
    upgrade_fail 'The current Compose configuration failed validation.'
  { docker compose "${candidate_args[@]}" config --format json 2>&1 >&3 3>&- | upgrade_redact .; } 3> "$upgrade_stage/candidate.json" ||
    upgrade_fail 'The bundled Compose configuration failed validation with the saved settings.'
  check_local_upgrade_storage "$upgrade_stage/current.json"
  check_local_upgrade_storage "$upgrade_stage/candidate.json"
  # The release can change images and settings, but not services, volumes, networks, mounts or ports.
  # The backup and recovery steps rely on the same layout before and after the upgrade.
  # The SELinux relabel option, such as :z, does not change which folder a bind mount uses.
  if ! jq -es 'def mounts: if type == "array" then map(del(.bind.selinux) | if .bind == {} then del(.bind) else . end) else . end;
    def layout: {name, services: (.services | keys), volumes, networks,
    mounts: (.services | map_values({volumes: (.volumes | mounts), ports}))}; (.[0] | layout) == (.[1] | layout)' \
    "$upgrade_stage/current.json" "$upgrade_stage/candidate.json" >/dev/null 2>&1; then
    upgrade_fail 'The bundled upgrade changes the Compose layout. Use the manual upgrade guide.'
  fi
  upgrade_old_images=$(jq -nr --slurpfile current "$upgrade_stage/current.json" --slurpfile candidate "$upgrade_stage/candidate.json" '
    ([$current[0].services[].image | strings] | unique) - [$candidate[0].services[].image | strings] | .[]') ||
    upgrade_old_images=''

  write_upgrade_status running pulling 'Downloading the bundled images. The current stack can still run.'
  # Without --quiet, Compose writes a line for each download step of each image.
  docker compose "${candidate_args[@]}" pull --policy missing --quiet 2>&1 | upgrade_redact . ||
    upgrade_fail 'Cannot download all images for the bundled release.'
  error=$(upgrade_file_error)
  [[ -z "$error" ]] || upgrade_fail "$error"
  upgrade_hash_matches .env "$env_digest" || upgrade_fail 'The instance settings changed during preflight. Retry the upgrade.'
  if [[ "$upgrade_scheduled" == true ]] && ! auto_upgrade_stack_running; then
    upgrade_fail 'The project stopped while the scheduled upgrade downloaded images.'
  fi
  check_copy_space . 'The local backup'
  upgrade_backup_dir=$(mktemp -d "$upgrade_dir/.backup-XXXXXX") || upgrade_fail 'Cannot create the backup folder.'
  write_upgrade_status running stopping 'Stopping Fluxer for a consistent backup.'
  check_project_dir_entered
  upgrade_stop_started=true
  docker compose stop --timeout "$upgrade_stop_timeout" 2>&1 | upgrade_redact . ||
    upgrade_fail 'Cannot stop all Fluxer services for the backup.'
  running=$(docker ps --filter label=com.docker.compose.project=fluxer --format '{{.ID}}' 2>/dev/null) ||
    upgrade_fail 'Cannot check if the Fluxer stack stopped.'
  [[ -z "$running" ]] || upgrade_fail 'Some Fluxer containers still run. Check them before you retry.'
  check_backup_source
  write_upgrade_status running backing_up 'Copying the stopped project and its data.'
  cp -a -- . "$upgrade_backup_dir/project" >/dev/null 2>&1 ||
    upgrade_fail 'Cannot copy the full project. Check available space before you retry.'
  # The complete copy moves from .backup-XXXXXX to backup-XXXXXX. Restore and retention list only backup-*.
  backup_final="$upgrade_dir/${upgrade_backup_dir##*/.}"
  if ! retention_record_backup "$upgrade_backup_dir" "${backup_final##*/}"; then
    rm -f -- "$upgrade_backup_dir/$retention_marker"
    printf '%s\n' 'The backup will be kept because the retention record could not be saved.' >&2
  fi
  sync_upgrade_storage "$upgrade_dir"
  move_project_directory "$upgrade_backup_dir" "$backup_final" || upgrade_fail 'Cannot publish the completed project backup.'
  upgrade_backup_dir=$backup_final
  upgrade_backup="$upgrade_backup_dir/project"
  # Until this marker exists, an interruption leaves the original release ready to start.
  marker=$(pending_marker_record upgrade "$upgrade_request_id") || upgrade_fail 'Cannot reserve the upgrade recovery marker.'
  (set -o noclobber; printf '%s\n' "$marker" > "$upgrade_pending_file") || upgrade_fail 'Cannot reserve the upgrade recovery marker.'
  upgrade_created_pending=true
  write_upgrade_status running applying 'Applying the bundled release files.'
  sync_upgrade_storage "$upgrade_dir"

  upgrade_files_started=true
  for index in "${!upgrade_paths[@]}"; do
    path=${upgrade_paths[$index]}
    # Replace each file that differs from the bundled release. The checks allow only the source
    # release and, for ingress, the bundled file.
    if [[ "$path" != UPSTREAM.json ]] && ! upgrade_hash_matches "$path" "${upgrade_next_hashes[$index]}"; then
      install_upgrade_file "$path" || upgrade_fail 'Cannot replace a managed release file.'
    fi
  done
  write_upgrade_status running starting 'Starting the new Fluxer release and waiting for container health checks.'
  sync_upgrade_storage "$project_dir" "$upgrade_dir"
  check_project_dir_entered
  upgrade_launch_started=true
  docker compose up -d --pull never --wait --wait-timeout "$upgrade_wait_timeout" 2>&1 | upgrade_redact . ||
    upgrade_fail 'The new release did not start and pass its container health checks.'
  : > .unraid-autostart
  chmod 600 .unraid-autostart
  install_upgrade_file UPSTREAM.json || upgrade_fail 'Cannot record the upgraded Fluxer release.'
  write_upgrade_status completed complete 'Fluxer started, passed container health checks, and recorded the upgraded release.'
  sync_upgrade_storage "$project_dir" "$upgrade_dir"
  rm -f -- "$upgrade_pending_file"
  sync >/dev/null 2>&1 || true
  # A restore of an older backup downloads its images again.
  remove_previous_images
  if [[ "$upgrade_scheduled" == true ]]; then
    auto_upgrade_log "Completed the upgrade to $upgrade_target."
  else
    upgrade_log Upgrade "Completed. Upgraded Fluxer $installed to $upgrade_target."
  fi
}
