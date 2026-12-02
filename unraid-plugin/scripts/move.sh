#!/bin/bash
# fluxerctl sources this library after container.sh. It moves a classic project to the single container
# and keeps the old containers and their data until the owner finishes the move or undoes it.
# From fluxerctl: project_dir, container_dir, fail, env_value, check_runtime, check_project_ownership,
# project_real_path, project_privacy_error, check_project_privacy, enter_project_dir, check_project_dir_entered,
# compose_available and lock_held.
# From upgrade.sh: upgrade_dir, upgrade_bundle, upgrade_pending, release_version, upgrade_compose_files,
# upgrade_stop_timeout, upgrade_wait_timeout, upgrade_free_space, share_backing_folders, check_copy_space,
# check_backup_source, remove_interrupted_copies, upgrade_dir_is_private and sync_upgrade_storage.
# From restore.sh: move_project_directory. From retention.sh: retention_record_backup and retention_marker.
# From auto-upgrade.sh: auto_upgrade_classic_info and container_write_auto_upgrade. From container.sh:
# fluxer_layout, the container helpers and the operation.json functions.
# container.sh reads the operation_* settings, container_data and move_active that this file sets.
# The single-quoted filters for move_record_set use jq variables.
# shellcheck disable=SC2154,SC2034,SC2016

# The move starts from the last release of the old layout.
move_classic_release=2026.1124.80040
move_classic_autostart_file="$project_dir/.unraid-autostart"
# fluxerd import reads from these old containers while the others stay stopped.
move_infra_services=(postgres valkey nats seaweedfs)
# The old data that the import copies. The new data folder needs room for it twice: the archive and the restore.
move_classic_data_folders=(postgres-data valkey-data nats-data seaweedfs-data)
# The extra free space in KiB that the new data folder needs, as for an upgrade.
move_space_margin=2097152
# Seconds to wait for the single container after the move, as for a restore.
move_health_timeout=900
# True while this process runs the move, so that fluxer_layout reads its running record as moving.
move_active=false
# The values of the settings that the move copies. Only fluxer.env receives them.
declare -A move_setting_values=()

# ---------------------------------------------------------------------------------------------
# move.json and container_info

# Prints the move object of container_info from .unraid/move.json.
move_info_json() {
  local record state layout installed available=false reason=''
  record=$(container_read_json "$container_move_file")
  layout=$(fluxer_layout)
  state=$(container_move_state)
  case "$state" in
    '') state=none ;;
    running) if [[ "$layout" != moving ]]; then state=interrupted; fi ;;
    unknown) state=interrupted ;;
  esac
  if [[ "$layout" == classic ]]; then
    installed=$(release_version "$project_dir/UPSTREAM.json") || installed=''
    if upgrade_pending; then
      reason='An upgrade or restore needs recovery. Recover Fluxer before you move it.'
    elif [[ "$installed" != "$move_classic_release" ]]; then
      reason="Upgrade to $move_classic_release first."
    else
      available=true
    fi
  fi
  jq -nc --argjson record "$record" --arg state "$state" --argjson available "$available" --arg reason "$reason" '
    def time: ((strings | select(test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"))) // null);
    {state: $state, available: $available,
     message: (if $reason != "" then $reason
       elif $state != "none" then (($record.message | strings) // "") else "" end),
     data_folder: (($record.data_folder | strings | select(startswith("/"))) // null),
     moved_at: ($record.moved_at | time),
     left_out_settings: [($record.left_out_settings // [])[]? | strings | select(test("^[A-Za-z_][A-Za-z0-9_]*$"))]}'
}

# Changes move.json with a jq filter. Usage: move_record_set FILTER [JQ_OPTIONS]...
move_record_set() {
  local filter=$1 record json
  shift
  record=$(container_read_json "$container_move_file")
  json=$(jq -c "$@" "$filter" <<< "$record") || return 1
  container_write_json "$container_move_file" "$json"
}

move_now() { date -u '+%Y-%m-%dT%H:%M:%SZ'; }

# Prints the arguments as a JSON array of strings.
move_json_list() { printf '%s\n' "$@" | jq -Rsc 'split("\n") | map(select(length > 0))'; }

# Hides the old settings and tokens in the log, as for the files of the single container.
move_redact_classic() {
  local file
  container_redact_extra=("$project_dir/.env")
  for file in "$project_dir"/secrets/*; do
    if [[ -f "$file" && ! -L "$file" ]]; then container_redact_extra+=("$file"); fi
  done
  return 0
}

# Runs docker compose in the old project folder. The output goes to the log without secret values.
# Compose runs the project files as root, so it starts the old containers only from a private folder,
# as Start does. Stopping them never waits for that check.
move_classic_compose() {
  ( cd -- "$project_dir" && check_project_dir_entered && { [[ "$1" != up ]] || move_classic_private; } &&
    container_logged docker compose "$@" )
}

# Succeeds when other users cannot change the entered old project folder. Logs why not.
move_classic_private() {
  local error
  error=$(project_privacy_error entered)
  [[ -n "$error" ]] || return 0
  container_log "$operation_label" "$error"
  return 1
}

# Puts back the marker that starts the old containers after a reboot.
move_classic_mark() { : > "$move_classic_autostart_file" && chmod 600 -- "$move_classic_autostart_file"; }

move_classic_running() {
  local running
  running=$(docker ps -q --filter label=com.docker.compose.project=fluxer 2>/dev/null) || return 1
  [[ -n "$running" ]]
}

# ---------------------------------------------------------------------------------------------
# Settings

# Sets move_value and move_quote from the text after = in a settings line, like env_value does.
move_parse_value() {
  move_value=$1
  move_quote=''
  move_value=${move_value#"${move_value%%[![:space:]]*}"}
  move_value=${move_value%"${move_value##*[![:space:]]}"}
  if [[ ${#move_value} -ge 2 && ( "$move_value" == \'*\' || "$move_value" == \"*\" ) ]]; then
    move_quote=${move_value:0:1}
    move_value=${move_value:1:${#move_value}-2}
  fi
  return 0
}

# Succeeds for a setting that the move never copies and never lists: the values that classic setup.sh
# makes, the domain, and the settings of the old database, cache, queue, object store, search, edge and images.
move_setting_skipped() {
  case "$1" in
    FLUXER_DOMAIN|FLUXER_SETUP_TOKEN|POSTGRES_PASSWORD|MEILI_MASTER_KEY|FLUXER_S3_SECRET_KEY|LIVEKIT_API_SECRET|\
    FLUXER_SUDO_MODE_SECRET|FLUXER_CONNECTION_INITIATION_SECRET|FLUXER_PROFILE_PSEUDONYM_SECRET|\
    FLUXER_GATEWAY_RPC_AUTH_TOKEN|FLUXER_ERLANG_COOKIE|FLUXER_MEDIA_PROXY_SECRET_KEY|FLUXER_ADMIN_SECRET_KEY_BASE|\
    FLUXER_ADMIN_OAUTH_CLIENT_SECRET|FLUXER_MEDIA_PROXY_UPLOAD_RELAY_SECRET_BASE64|FLUXER_ACTIVITYPUB_SIGNING_KEY_BASE64|\
    FLUXER_VAPID_PUBLIC_KEY|FLUXER_VAPID_PRIVATE_KEY|COMPOSE_FILE|FLUXER_DATA_DIR|FLUXER_ACME_EMAIL|FLUXER_NAS_IP|\
    TRAEFIK_NETWORK|FLUXER_TUNNEL_SUBNET|FLUXER_LIVEKIT_USE_EXTERNAL_IP)
      return 0 ;;
    FLUXER_LIVEKIT_TURN_SERVERS)
      if [[ "$2" == '[]' ]]; then return 0; fi
      return 1 ;;
    FLUXER_POSTGRES_*|FLUXER_KV_*|FLUXER_VALKEY_*|FLUXER_NATS_*|FLUXER_S3_*|FLUXER_MEILI*|MEILI_*|POSTGRES_*|\
    FLUXER_SVC_*|FLUXER_EDGE_*|FLUXER_IMAGE*|FLUXER_RESTART_POLICY*|FLUXER_LOG_MAX_*|*_MEMORY_LIMIT|*_IMAGE|*_IMAGE_TAG)
      return 0 ;;
  esac
  return 1
}

# Compares the old .env with the defaults in the bundled classic .env.example. Sets move_copied_settings
# and move_left_out_settings to setting names, and move_setting_values to the values that the move copies.
move_classify_settings() {
  local example="$upgrade_bundle/.env.example" line key value port
  local -A defaults=() values=() quotes=()
  local -a order=()
  move_copied_settings=()
  move_left_out_settings=()
  move_setting_values=()
  move_voice_ports_changed=false
  [[ -f "$example" && ! -L "$example" && -f "$project_dir/.env" ]] || return 1
  # Optional settings appear as "# KEY=" lines. Their default is empty.
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      key=${BASH_REMATCH[1]}
      move_parse_value "${BASH_REMATCH[2]}"
      defaults[$key]=$move_value
    elif [[ "$line" =~ ^#\ ([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      key=${BASH_REMATCH[1]}
      move_parse_value "${BASH_REMATCH[2]}"
      if [[ -z "${defaults[$key]+set}" ]]; then defaults[$key]=$move_value; fi
    fi
  done < "$example"
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    key=${BASH_REMATCH[1]}
    move_parse_value "${BASH_REMATCH[2]}"
    if [[ -z "${values[$key]+set}" ]]; then order+=("$key"); fi
    values[$key]=$move_value
    quotes[$key]=$move_quote
  done < "$project_dir/.env"
  for key in "${order[@]}"; do
    value=${values[$key]}
    if move_setting_skipped "$key" "$value"; then continue; fi
    # A setting without a default is unset, which Compose passes on as empty.
    [[ "$value" != "${defaults[$key]-}" ]] || continue
    # compose.yaml publishes the voice ports 7881 and 7882 only. LiveKit on other ports would get no calls.
    if [[ "$key" == FLUXER_LIVEKIT_TCP_PORT || "$key" == FLUXER_LIVEKIT_UDP_PORT ]]; then
      port=7881
      if [[ "$key" == FLUXER_LIVEKIT_UDP_PORT ]]; then port=7882; fi
      if [[ -n "$value" && "$value" != "$port" ]]; then
        move_left_out_settings+=("$key")
        move_voice_ports_changed=true
      fi
      continue
    fi
    # fluxer.env cannot hold a single quote or a line break. Compose replaced a $ outside single quotes
    # with another value, so the text in .env is not what Fluxer used.
    if [[ "$key" =~ ^FLUXER_[A-Z0-9_]+$ && "$value" != *"'"* && "$value" != *$'\r'* &&
      ( "$value" != *'$'* || "${quotes[$key]}" == "'" ) ]]; then
      move_copied_settings+=("$key")
      move_setting_values[$key]=$value
    else
      move_left_out_settings+=("$key")
    fi
  done
  return 0
}

# ---------------------------------------------------------------------------------------------
# The move check

move_add_problem() { move_problems+=("$1"); }

# Runs a check that fails with a message in a subshell. Prints the message, or nothing when it passes.
move_failure_of() {
  local output
  output=$( ("$@") 2>&1 >/dev/null ) && return 0
  output=${output%$'\n'}
  output=${output##*$'\n'}
  printf '%s' "${output:-Fluxer could not check the old containers.}"
  return 0
}

move_check_project_files() {
  cd -- "$project_dir" || fail 'Cannot open the project folder of the old containers.'
  check_backup_source
}

# Prints the size of a folder in KiB.
move_size_kib() {
  local size
  size=$( { du -sk -- "$1" 2>/dev/null || true; } | awk 'NR == 1 { print $1 }')
  [[ "$size" =~ ^[0-9]+$ ]] || return 1
  printf '%s\n' "$size"
}

# Prints the deepest folder of a path that exists.
move_existing_parent() {
  local path=$1
  while [[ ! -d "$path" && "$path" == /?* ]]; do
    path=${path%/*}
    [[ -n "$path" ]] || path=/
  done
  printf '%s' "$path"
}

# Succeeds when the folder for the new data and the folder for the backup are on the same pool or disk.
move_same_device() {
  local device candidate path folders
  device=$(stat -c %d -- "$1" 2>/dev/null) || return 1
  path=$(realpath -- "$2" 2>/dev/null) || return 1
  folders=$(share_backing_folders "$path")
  [[ -n "$folders" ]] || folders=$path
  while IFS= read -r candidate; do
    [[ -n "$candidate" ]] || continue
    if [[ $(stat -c %d -- "$candidate" 2>/dev/null) == "$device" ]]; then return 0; fi
  done <<< "$folders"
  return 1
}

move_gib() { printf '%s' "$(( ($1 + 1048575) / 1048576 ))"; }

# Checks the free space for the new data and for the backup of the old project. The new data folder needs
# twice the old data: the import archive and the restored data. The backup needs what the classic backup
# needs. On one pool or disk, both come from the same free space.
move_check_space() {
  local data=$1 classic_data=$2 folder size total=0 project_size backup_need data_need parent location free backup_free extra
  for folder in "${move_classic_data_folders[@]}"; do
    [[ -d "$classic_data/$folder" ]] || continue
    if ! size=$(move_size_kib "$classic_data/$folder"); then
      move_add_problem 'Cannot measure the size of the old data. Check the old data folder, then retry.'
      return 0
    fi
    total=$(( total + size ))
  done
  if ! project_size=$(move_size_kib "$project_dir"); then
    move_add_problem 'Cannot measure the size of the old project folder. Check it, then retry.'
    return 0
  fi
  extra=$(( project_size / 10 ))
  if (( extra < move_space_margin )); then extra=$move_space_margin; fi
  backup_need=$(( project_size + extra ))
  data_need=$(( 2 * total + move_space_margin ))
  location=$upgrade_dir
  [[ -d "$location" ]] || location=$(move_existing_parent "$upgrade_dir")
  backup_free=$(upgrade_free_space "$location" 2>/dev/null) || backup_free=''
  parent=$(move_existing_parent "$data")
  free=$(upgrade_free_space "$parent" 2>/dev/null) || free=''
  if move_same_device "$parent" "$location"; then data_need=$(( data_need + backup_need )); fi
  move_space_needed=$(( data_need * 1024 ))
  if [[ -z "$free" ]]; then
    move_add_problem 'Cannot check the free space for the data folder.'
  else
    move_space_free=$(( free * 1024 ))
    if (( free < data_need )); then
      move_add_problem "The move needs about $(move_gib "$data_need") GiB of free space for the data folder. Only $(( free / 1048576 )) GiB is free. Free up space or choose another pool."
    fi
  fi
  if [[ -z "$backup_free" ]]; then
    move_add_problem 'Cannot check the free space for the backup of the old containers.'
  elif (( backup_free < backup_need )); then
    move_add_problem "The backup of the old containers needs about $(move_gib "$backup_need") GiB of free space in $upgrade_dir. Only $(( backup_free / 1048576 )) GiB is free. Free up space before you retry."
  fi
  return 0
}

# Sets move_problems, move_notes, move_release, move_target, move_domain, move_space_needed and
# move_space_free (in bytes), and the setting lists. Usage: move_evaluate DATA_FOLDER
move_evaluate() {
  local data=$1 layout env="$project_dir/.env" error files classic_data root actual note
  move_problems=()
  move_notes=()
  move_release=''
  move_target=''
  move_domain=''
  move_space_needed=''
  move_space_free=''
  move_copied_settings=()
  move_left_out_settings=()
  move_voice_ports_changed=false
  if container_read_bundle; then
    move_target=$bundled_release
  else
    move_add_problem 'The bundled release file is missing or invalid. Reinstall the Fluxer plugin.'
  fi
  layout=$(fluxer_layout)
  case "$layout" in
    classic) ;;
    none) move_add_problem 'Fluxer has no old containers to move.'; return 0 ;;
    container|moved) move_add_problem 'Fluxer already runs in the single container.'; return 0 ;;
    moving) move_add_problem "$container_busy_message"; return 0 ;;
    *) move_add_problem "$container_interrupted_message"; return 0 ;;
  esac
  move_release=$(release_version "$project_dir/UPSTREAM.json") || move_release=''
  if upgrade_pending; then
    move_add_problem 'An upgrade or restore needs recovery. Recover Fluxer before you move it.'
  fi
  if [[ "$move_release" != "$move_classic_release" ]]; then move_add_problem "Upgrade to $move_classic_release first."; fi
  if [[ -L "$project_dir" || -L "$env" || ! -f "$env" ]]; then
    move_add_problem "The old containers have no settings file $env. Restore it, then retry."
    return 0
  fi
  files=$(env_value COMPOSE_FILE "$env") || files=''
  if [[ "$files" != "$(IFS=:; printf '%s' "${upgrade_compose_files[*]}")" ]]; then
    move_add_problem 'The old containers use a custom Compose file list in .env. Move Fluxer by hand with the upstream guide.'
  fi
  # The backup copies the project folder, so the old data must be inside it.
  classic_data=$(env_value FLUXER_DATA_DIR "$env") || classic_data=''
  root=$(project_real_path 2>/dev/null) || root=''
  actual=$(realpath -e -- "$classic_data" 2>/dev/null) || actual=''
  if [[ -z "$root" || -z "$classic_data" || ! -d "$classic_data" || -L "$project_dir/data" || "$actual" != "$root/data" ]]; then
    move_add_problem "The old containers must keep their data in $project_dir/data. Move Fluxer by hand with the upstream guide."
    classic_data=''
  fi
  move_domain=$(env_value FLUXER_DOMAIN "$env") || move_domain=''
  error=$(container_domain_error "$move_domain")
  if [[ -n "$error" ]]; then move_add_problem "The old settings have no valid domain. $error"; fi
  error=$(move_failure_of check_runtime)
  if [[ -n "$error" ]]; then move_add_problem "$error"; fi
  error=$(move_failure_of check_project_ownership)
  if [[ -n "$error" ]]; then move_add_problem "$error"; fi
  error=$(move_failure_of move_check_project_files)
  if [[ -n "$error" ]]; then move_add_problem "$error"; fi
  if [[ ! -f "$project_dir/secrets/cloudflare-tunnel-token" || -L "$project_dir/secrets/cloudflare-tunnel-token" ||
    ! -s "$project_dir/secrets/cloudflare-tunnel-token" ]]; then
    move_add_problem 'Save the Cloudflare Tunnel token in Settings > Fluxer before you move Fluxer.'
  fi
  for note in compose.yaml compose.move.yaml; do
    if [[ ! -f "$container_bundle/$note" || -L "$container_bundle/$note" ]]; then
      move_add_problem "The bundled $note is missing. Reinstall the Fluxer plugin."
    fi
  done
  if [[ -e "$container_dir" || -L "$container_dir" ]]; then
    error=$(container_privacy_error)
    if [[ -n "$error" ]]; then move_add_problem "$error"; fi
  fi
  error=$(data_folder_error "$data" new)
  if [[ -n "$error" ]]; then
    move_add_problem "$error"
  elif [[ -n "$classic_data" ]]; then
    move_check_space "$data" "$classic_data"
  fi
  error=$(container_names_error)
  if [[ -n "$error" ]]; then move_add_problem "$error"; fi
  if ! move_classify_settings; then
    move_add_problem 'The bundled .env.example is missing. Reinstall the Fluxer plugin.'
  fi
  move_notes+=("After the move, change the public hostname route of the Cloudflare Tunnel for ${move_domain:-your domain} to Service type HTTP and URL fluxer:8080 in the Cloudflare dashboard. Fluxer is offline until you change it.")
  move_notes+=('Search starts empty. After the move, select Reindex everything under Search Index in the admin panel.')
  move_notes+=('Fluxer is offline while the move runs, for a few minutes and up to about half an hour with many uploads.')
  move_notes+=('The old containers and their data stay until you select Finish the move, so you can undo the move until then.')
  if (( ${#move_left_out_settings[@]} > 0 )); then
    move_notes+=('Some settings are not copied. Add the ones that you still need to fluxer.env after the move.')
  fi
  if [[ "$move_voice_ports_changed" == true ]]; then
    move_notes+=('The old containers use other voice ports than 7881 and 7882. The single container uses TCP 7881 and UDP 7882, so forward these ports to the NAS in your router after the move. To keep your ports, add FLUXER_LIVEKIT_TCP_PORT and FLUXER_LIVEKIT_UDP_PORT to fluxer.env and publish the same port numbers on both sides in compose.override.yaml.')
  fi
  note=$(data_location_note "$data")
  if [[ -n "$note" ]]; then move_notes+=("${note%$'\n'}"); fi
  return 0
}

# Usage: move_check DATA_FOLDER. Prints the move check JSON. It changes nothing.
move_check() {
  local ready=true
  command -v jq >/dev/null || fail 'The move check requires jq.'
  move_evaluate "$1"
  if (( ${#move_problems[@]} > 0 )); then ready=false; fi
  jq -nc --argjson ready "$ready" --argjson problems "$(move_json_list "${move_problems[@]}")" \
    --argjson notes "$(move_json_list "${move_notes[@]}")" --arg release "$move_release" --arg target "$move_target" \
    --arg data "$1" --arg needed "$move_space_needed" --arg free "$move_space_free" \
    --argjson copied "$(move_json_list "${move_copied_settings[@]}")" \
    --argjson left_out "$(move_json_list "${move_left_out_settings[@]}")" '
    def optional: select(length > 0) // null;
    def number: if . == "" then null else tonumber end;
    {ready: $ready, problems: $problems, notes: $notes, release: ($release | optional), target: ($target | optional),
     data_folder: $data, space_needed: ($needed | number), space_free: ($free | number),
     copied_settings: $copied, left_out_settings: $left_out}'
}

# ---------------------------------------------------------------------------------------------
# The move

move_reset() {
  move_started=false
  move_active=false
  move_data=''
  move_data_created=false
  move_data_aside=''
  move_classic_stopped=false
  move_classic_was_running=false
  move_classic_autostart=false
  move_classic_backup_id=''
  move_backup_partial=''
  move_archive=''
}

# The step that failed, for the failure message.
move_phase_text() {
  case "$operation_phase" in
    preparing) printf 'preparing the single container' ;;
    pulling) printf 'downloading Fluxer %s' "$move_target" ;;
    stopping) printf 'stopping the old containers' ;;
    backing_up) printf 'backing up the old containers' ;;
    importing) printf 'copying the data from the old containers' ;;
    restoring) printf 'restoring the data in the single container' ;;
    starting) printf 'starting Fluxer in the single container' ;;
    *) printf 'checking Fluxer' ;;
  esac
}

# Renames a data folder to DATA.SUFFIX-YYYYMMDD-HHMMSS. With empty, it renames a folder that holds nothing
# too. Otherwise it removes an empty folder that the move made. Sets move_data_aside to the new path.
# Usage: move_set_aside DATA SUFFIX [empty]
move_set_aside() {
  local data=$1 suffix=$2 base target number=1
  move_data_aside=''
  [[ "$data" == /?* && -d "$data" && ! -L "$data" ]] || return 0
  if [[ "${3:-}" != empty ]] && container_folder_empty "$data"; then
    if [[ "$move_data_created" == true ]]; then rmdir -- "$data" 2>/dev/null || true; fi
    return 0
  fi
  base="$data.$suffix-$(date '+%Y%m%d-%H%M%S')"
  target=$base
  while [[ -e "$target" || -L "$target" ]]; do
    number=$(( number + 1 ))
    target="$base-$number"
  done
  move_project_directory "$data" "$target" || return 1
  move_data_aside=$target
  return 0
}

# Writes the project of the single container inside the entered Fluxer folder, with the old domain, NAS
# address, tunnel token and automatic upgrade setting, and creates the data folder.
move_write_project() {
  local data=$1 nas enabled temporary settings
  nas=$(env_value FLUXER_NAS_IP "$project_dir/.env") || fail 'Cannot read the NAS LAN address of the old containers.'
  container_write_project "$data" "$nas"
  temporary=$(mktemp secrets/.cloudflare-tunnel-token.XXXXXX) || fail 'Cannot copy the Cloudflare Tunnel token.'
  if ! cat -- "$project_dir/secrets/cloudflare-tunnel-token" > "$temporary" || ! chmod 600 -- "$temporary" ||
    ! mv -f -- "$temporary" secrets/cloudflare-tunnel-token; then
    rm -f -- "$temporary"
    fail 'Cannot copy the Cloudflare Tunnel token.'
  fi
  # A move after an undone one starts like a new instance.
  rm -f -- .unraid/autostart .unraid/initialized .unraid/tunnel-token-changed compose.move.yaml
  settings=$(container_backup_settings_json | jq -c '.plugin_backups = []') || fail 'Cannot reset the backup settings.'
  container_write_json "$container_backups_file" "$settings" || fail 'Cannot reset the backup settings.'
  enabled=$(auto_upgrade_classic_info | jq -r '.enabled') || enabled=false
  [[ "$enabled" == true ]] || enabled=false
  container_write_auto_upgrade "$enabled" '' || fail 'Cannot save the automatic upgrade setting.'
  container_create_data_folder "$data"
  move_data_created=$container_data_created
  container_data=$data
  container_write_fluxer_env fluxer.env "$move_domain" || fail 'Cannot save the Fluxer settings file fluxer.env.'
}

# Keeps the copied settings that the new release knows and writes them into fluxer.env.
move_copy_settings() {
  local output line name
  local -A catalog=()
  local -a copied=() pairs=()
  check_container_dir_entered
  output=$(container_capture docker compose run --rm -T fluxer print-env --catalog) ||
    fail "Fluxer $move_target could not list its settings. See /var/log/fluxer-unraid.log."
  while IFS= read -r line; do
    if [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)= ]]; then catalog[${BASH_REMATCH[1]}]=1; fi
  done <<< "$output"
  (( ${#catalog[@]} > 0 )) || fail "Fluxer $move_target did not list its settings."
  for name in "${move_copied_settings[@]}"; do
    if [[ -n "${catalog[$name]+set}" ]]; then
      copied+=("$name")
      pairs+=("$name" "${move_setting_values[$name]}")
    else
      move_left_out_settings+=("$name")
      container_log "$operation_label" "Left out the setting $name, which Fluxer $move_target does not use."
    fi
  done
  move_copied_settings=("${copied[@]}")
  if (( ${#pairs[@]} > 0 )); then
    container_env_set fluxer.env "${pairs[@]}" || fail 'Cannot save the copied settings in fluxer.env.'
  fi
  move_setting_values=()
  move_record_set '.copied_settings = $copied | .left_out_settings = $left_out' \
    --argjson copied "$(move_json_list "${move_copied_settings[@]}")" \
    --argjson left_out "$(move_json_list "${move_left_out_settings[@]}")" || fail 'Cannot save the move record.'
}

# Runs fluxerd check-config with the new settings.
move_check_config() {
  local output last=''
  check_container_dir_entered
  output=$(container_capture docker compose run --rm -T fluxer check-config) ||
    { container_log_text "$output"; fail "Fluxer $move_target does not accept the settings. See /var/log/fluxer-unraid.log."; }
  container_log_text "$output"
  while IFS= read -r line; do
    line=${line%$'\r'}
    if [[ -n "$line" ]]; then last=$line; fi
  done <<< "$output"
  [[ "$last" == 'configuration is valid'* ]] ||
    fail "Fluxer $move_target does not accept the settings. See /var/log/fluxer-unraid.log."
}

# Checks the space for the classic backup and removes copies that an interrupted backup left behind.
move_prepare_backup() {
  if [[ ! -e "$upgrade_dir" && ! -L "$upgrade_dir" ]]; then
    mkdir -m 700 -- "$upgrade_dir" || fail "Cannot create the backup folder $upgrade_dir."
  fi
  upgrade_dir_is_private || fail "The backup folder $upgrade_dir must belong to root and use mode 700."
  remove_interrupted_copies
  enter_project_dir
  check_copy_space . 'The backup of the old containers'
  cd -- "$container_dir" || fail 'Cannot open the Fluxer folder.'
  check_container_dir_entered
}

move_stop_classic() {
  local running
  move_classic_stopped=true
  move_classic_compose stop --timeout "$upgrade_stop_timeout" || fail 'Docker Compose could not stop the old containers.'
  running=$(docker ps --filter label=com.docker.compose.project=fluxer --format '{{.ID}}' 2>/dev/null) ||
    fail 'Cannot check whether the old containers stopped.'
  [[ -z "$running" ]] || fail 'Some old containers still run. Check them in the Docker tab, then retry.'
  # move.json already records whether the marker existed.
  rm -f -- "$move_classic_autostart_file"
}

# Backs up the stopped project like the classic upgrade does, so that the classic Restore lists it.
move_backup_classic() {
  local final
  enter_project_dir
  check_backup_source
  move_backup_partial=$(mktemp -d "$upgrade_dir/.backup-XXXXXX") || fail 'Cannot create the backup folder.'
  cp -a -- . "$move_backup_partial/project" >/dev/null 2>&1 ||
    fail 'Cannot copy the old containers and their data. Check the free space, then retry.'
  # The complete copy moves from .backup-XXXXXX to backup-XXXXXX. Restore and retention list only backup-*.
  final="$upgrade_dir/${move_backup_partial##*/.}"
  if ! retention_record_backup "$move_backup_partial" "${final##*/}"; then
    rm -f -- "$move_backup_partial/$retention_marker"
    container_log "$operation_label" 'The backup is kept until you delete it, because its retention record could not be saved.'
  fi
  sync_upgrade_storage "$upgrade_dir"
  move_project_directory "$move_backup_partial" "$final" || fail 'Cannot save the backup of the old containers.'
  move_backup_partial=''
  move_classic_backup_id=${final##*/}
  move_record_set '.classic_backup_id = $id' --arg id "$move_classic_backup_id" || fail 'Cannot save the move record.'
  container_log "$operation_label" "Saved the backup $move_classic_backup_id of the old containers."
  cd -- "$container_dir" || fail 'Cannot open the Fluxer folder.'
  check_container_dir_entered
}

# Pipes docker inspect of the old api and unfurl containers into fluxerd import. The settings in that
# output never touch the disk. Sets move_archive to the file name of the archive.
move_import() {
  local ids line output archive='' bundled="$container_bundle/compose.move.yaml" temporary
  local -a list=() lines=()
  ids=$(cd -- "$project_dir" && check_project_dir_entered && docker compose ps -aq api unfurl 2>/dev/null) ||
    fail 'Cannot find the old api and unfurl containers.'
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    [[ "$line" =~ ^[0-9a-f]{12,64}$ ]] || fail 'Docker Compose listed an invalid container ID.'
    list+=("$line")
  done <<< "$ids"
  (( ${#list[@]} > 0 )) || fail 'Cannot find the old api and unfurl containers.'
  [[ -f "$bundled" && ! -L "$bundled" ]] || fail 'The bundled compose.move.yaml is missing. Reinstall the Fluxer plugin.'
  temporary=$(mktemp ./.compose.move.yaml.XXXXXX) || fail 'Cannot create the temporary compose.move.yaml.'
  if ! cat -- "$bundled" > "$temporary" || ! chmod 600 -- "$temporary" || ! mv -f -- "$temporary" compose.move.yaml; then
    rm -f -- "$temporary"
    fail 'Cannot install compose.move.yaml.'
  fi
  check_container_dir_entered
  output=$(docker inspect --type container "${list[@]}" 2>/dev/null |
    container_capture docker compose -f compose.yaml -f compose.move.yaml run --rm -T fluxer import -) ||
    fail 'fluxerd import could not copy the data from the old containers. See /var/log/fluxer-unraid.log.'
  rm -f -- compose.move.yaml
  while IFS= read -r line; do
    line=${line%$'\r'}
    [[ -n "$line" ]] || continue
    lines+=("$line")
  done <<< "$output"
  if (( ${#lines[@]} > 0 )); then
    archive=${lines[-1]}
    if (( ${#lines[@]} > 1 )); then container_log_text "$(printf '%s\n' "${lines[@]:0:${#lines[@]}-1}")"; fi
  fi
  [[ "$archive" =~ $container_archive_pattern ]] || fail 'fluxerd import did not report where it saved the archive.'
  move_archive=${archive##*/}
  [[ -f "$move_data/backups/$move_archive" && ! -L "$move_data/backups/$move_archive" ]] ||
    fail "The import archive $move_archive is missing in the data folder."
  move_record_set '.archive = $archive' --arg archive "$move_archive" || fail 'Cannot save the move record.'
  container_log "$operation_label" "Saved the import archive $move_archive."
}

# Copies the certificates, the Let's Encrypt account and the local authority of the old edge.
move_copy_certificates() {
  local classic_data source edge="$move_data/edge" caddy="$move_data/edge/caddy" folder found=false path
  classic_data=$(env_value FLUXER_DATA_DIR "$project_dir/.env") || return 0
  source="$classic_data/edge-data/caddy"
  [[ -d "$source" && ! -L "$source" ]] || return 0
  for folder in pki certificates acme; do
    if [[ -d "$source/$folder" && ! -L "$source/$folder" ]]; then found=true; fi
  done
  [[ "$found" == true ]] || return 0
  for path in "$edge" "$caddy"; do
    if [[ -L "$path" || ( -e "$path" && ! -d "$path" ) ]]; then fail "The path $path in the data folder must be a folder."; fi
    if [[ ! -e "$path" ]]; then mkdir -m 700 -- "$path" || fail "Cannot create the folder $path."; fi
  done
  for folder in pki certificates acme; do
    [[ -d "$source/$folder" && ! -L "$source/$folder" ]] || continue
    rm -rf -- "${caddy:?}/$folder"
    cp -a -- "$source/$folder" "$caddy/" || fail 'Cannot copy the certificates of the old containers.'
  done
  if ! chown -R -- "$container_data_owner" "$edge" || ! chmod 700 -- "$edge" "$caddy"; then
    fail 'Cannot give the copied certificates to the Fluxer user.'
  fi
  container_log "$operation_label" 'Copied the certificates of the old containers.'
}

# The failure path of the move: removes the new containers, puts the data folder aside and starts the
# old containers again. operation_finish saves the result.
move_failure_cleanup() {
  local runs='' notes=''
  move_active=false
  [[ "$move_started" == true ]] || return 0
  cd / || true
  operation_failure="The move failed while $(move_phase_text). $operation_failure"
  if [[ -n "$move_backup_partial" && -d "$move_backup_partial" ]]; then rm -rf -- "$move_backup_partial"; fi
  if [[ -d "$container_dir" && ! -L "$container_dir" ]]; then
    rm -f -- "$container_dir/compose.move.yaml" "$container_autostart_file"
    if [[ -f "$container_dir/compose.yaml" && -f "$container_dir/.env" ]]; then
      # docker compose down deletes the log of the new container, which says why Fluxer did not start.
      if [[ "$operation_phase" == starting ]]; then container_save_fluxer_log "Fluxer $move_target in the single container"; fi
      container_log "$operation_label" 'Removing the new containers.'
      if ! (cd -- "$container_dir" && check_container_dir_entered && container_logged docker compose down); then
        notes+=' The new containers could not be removed. Remove fluxer and fluxer-cloudflared in the Docker tab.'
      fi
    fi
  fi
  if ! move_set_aside "$move_data" failed; then
    notes+=" The data folder $move_data could not be renamed. Empty it before you retry the move."
  elif [[ -n "$move_data_aside" ]]; then
    notes+=" The new data is now in $move_data_aside. Delete that folder when you no longer need it."
  fi
  if [[ "$move_classic_stopped" == true ]]; then
    if [[ "$move_classic_autostart" == true ]] && ! move_classic_mark; then
      notes+=' Cannot put back the automatic start setting of the old containers. Select Start Fluxer to save it.'
    fi
    if [[ "$move_classic_was_running" == true || "$move_classic_autostart" == true ]]; then
      container_log "$operation_label" 'Starting the old containers again.'
      if move_classic_compose up -d --wait --wait-timeout "$upgrade_wait_timeout"; then
        runs='Fluxer runs in the old containers again.'
      else
        runs='The old containers did not start again. Check them in the Docker tab, then select Start Fluxer.'
      fi
    else
      move_classic_compose stop --timeout "$upgrade_stop_timeout" || true
      runs='The old containers stay stopped, as before the move.'
    fi
  elif [[ "$move_classic_was_running" == true ]]; then
    runs='Fluxer still runs in the old containers.'
  else
    runs='The old containers stay stopped, as before the move.'
  fi
  operation_failure="$operation_failure $runs$notes"
  if ! move_record_set '.state = "failed" | .failed_at = $now | .failed_phase = $phase | .message = $message |
      .failed_data_folder = ($aside | select(length > 0) // null)' \
      --arg now "$(move_now)" --arg phase "$operation_phase" --arg message "$operation_failure" --arg aside "$move_data_aside"; then
    operation_failure="$operation_failure Cannot save the move record. Check $container_move_file."
  fi
  return 0
}

# Usage: run_move DATA_FOLDER [REQUEST_ID]
run_move() {
  local data=$1 request_id=${2:-} record
  move_reset
  # operation.json lives in the Fluxer folder, so it must exist before the operation starts.
  if [[ ! -e "$container_dir" && ! -L "$container_dir" ]]; then mkdir -p -m 700 -- "$container_dir" 2>/dev/null || true; fi
  operation_begin move Move "$request_id"
  operation_notify_subject='Fluxer move failed'
  operation_step='The move stopped'
  operation_cleanup=move_failure_cleanup
  command -v jq >/dev/null || fail 'The move requires jq.'
  move_evaluate "$data"
  (( ${#move_problems[@]} == 0 )) || fail "The move did not start. ${move_problems[*]}"
  move_redact_classic
  if move_classic_running; then move_classic_was_running=true; fi
  if [[ -f "$move_classic_autostart_file" ]]; then move_classic_autostart=true; fi
  move_data=$data
  record=$(jq -nc --arg data "$data" --arg now "$(move_now)" --arg request_id "$request_id" \
    --arg release "$move_release" --arg target "$move_target" --argjson autostart "$move_classic_autostart" \
    --argjson running "$move_classic_was_running" '
    {state: "running", data_folder: $data, started_at: $now, request_id: ($request_id | select(length > 0) // null),
     from_release: $release, release: $target, classic_autostart: $autostart, classic_was_running: $running,
     classic_backup_id: null, archive: null, copied_settings: [], left_out_settings: [], message: ""}') ||
    fail 'The move did not start. Cannot save the move record.'
  container_write_json "$container_move_file" "$record" || fail 'The move did not start. Cannot save the move record.'
  move_started=true
  move_active=true

  operation_set_phase preparing 'Preparing the single container. Fluxer keeps running in the old containers.'
  enter_container_dir
  move_write_project "$data"
  operation_set_phase pulling "Downloading Fluxer $move_target. Fluxer keeps running in the old containers."
  container_logged docker pull "$bundled_image" || fail "Cannot download Fluxer $move_target. Check the network connection, then retry."
  container_logged docker pull "$bundled_cloudflared" ||
    fail 'Cannot download the cloudflared image. Check the network connection, then retry.'
  move_copy_settings
  move_check_config
  container_check_config
  move_prepare_backup

  operation_set_phase stopping 'Stopping the old containers. Fluxer is offline until the move finishes.'
  move_stop_classic
  operation_set_phase backing_up 'Backing up the old containers and their data.'
  move_backup_classic

  operation_set_phase importing 'Copying the database, cache, streams and uploads from the old containers.'
  move_classic_compose up -d --wait --wait-timeout "$upgrade_wait_timeout" "${move_infra_services[@]}" ||
    fail 'The database, cache, queue and object store of the old containers did not start.'
  move_import
  operation_set_phase restoring 'Restoring the copied data in the single container.'
  check_container_dir_entered
  container_logged docker compose run --rm -T fluxer restore "/var/lib/fluxer/backups/$move_archive" ||
    fail "fluxerd restore could not restore the import archive $move_archive. See /var/log/fluxer-unraid.log."
  move_copy_certificates

  operation_set_phase starting 'Starting Fluxer in the single container.'
  move_classic_compose stop --timeout "$upgrade_stop_timeout" || fail 'Docker Compose could not stop the old containers.'
  check_container_dir_entered
  container_logged docker compose up -d || fail 'Docker Compose could not start Fluxer in the single container.'
  container_wait_healthy "$move_health_timeout" || fail 'Fluxer did not become healthy in the single container.'
  container_logged docker exec fluxer fluxerd health || fail 'fluxerd health reports that Fluxer is not ready.'

  operation_message='Fluxer runs in the single container. Change the Cloudflare Tunnel route to HTTP fluxer:8080, sign in and check your messages, reindex search in the admin panel, then select Finish the move.'
  move_record_set '.state = "moved" | .moved_at = $now | .message = $message' \
    --arg now "$(move_now)" --arg message "$operation_message" || fail 'Cannot save the move record.'
  move_active=false
  container_mark "$container_autostart_file" || container_log "$operation_label" 'Cannot save the automatic start setting.'
  container_mark_initialized
}

# ---------------------------------------------------------------------------------------------
# Finish and undo

# Usage: move_finish [REQUEST_ID]
move_finish() {
  local layout record volume volumes options image images other kept='' bind=true data archive classic_data
  local -a remove_options=()
  local -A in_use=()
  operation_begin move_finish 'Finish move' "${1:-}"
  operation_notify_subject='Fluxer finish move failed'
  operation_step='Finishing the move stopped'
  command -v jq >/dev/null || fail 'Finishing the move requires jq.'
  layout=$(fluxer_layout)
  case "$layout" in
    moved) ;;
    container) fail 'The move is already finished.' ;;
    move_interrupted) fail "$container_interrupted_message" ;;
    moving) fail "$container_busy_message" ;;
    *) fail 'Fluxer runs in the old containers. There is no move to finish.' ;;
  esac
  [[ $(container_fluxer_state) == 'running healthy' ]] ||
    fail 'Start Fluxer in the single container and wait until it is healthy, then finish the move.'
  compose_available || fail 'Install Compose Manager Plus to manage Fluxer.'
  move_redact_classic
  record=$(container_read_json "$container_move_file")
  # Finish deletes the import archive, which is the only backup in the data folder until Fluxer's first
  # scheduled backup. Save a backup of the moved data first, and keep the old containers if that fails.
  container_data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || container_data=''
  [[ "$container_data" == /?* && -d "$container_data" ]] ||
    fail 'The data folder is missing. Check that its pool or disk is mounted.'
  operation_set_phase backing_up 'Saving a backup of Fluxer in the single container. Fluxer shows a maintenance page while it copies.'
  container_make_backup || fail "The backup failed, so the old containers stay and you can still undo the move. $container_backup_error"
  container_log "$operation_label" "Saved the backup $container_backup_file."
  operation_set_phase removing 'Removing the old containers.'
  if [[ -f "$project_dir/.env" && ! -L "$project_dir/.env" ]]; then
    classic_data=$(env_value FLUXER_DATA_DIR "$project_dir/.env") || classic_data="$project_dir/data"
    # docker compose down -v deletes only the Docker records of bind volumes. Their folders stay.
    volumes=$(docker volume ls -q --filter label=com.docker.compose.project=fluxer 2>/dev/null) ||
      fail 'Cannot list the Docker volumes of the old containers.'
    while IFS= read -r volume; do
      [[ -n "$volume" ]] || continue
      options=$(docker volume inspect "$volume" 2>/dev/null) || options='[]'
      if ! jq -e '.[0].Options.o // "" | split(",") | index("bind") != null' <<< "$options" >/dev/null 2>&1; then
        bind=false
        kept+="${kept:+, }$volume"
      fi
    done <<< "$volumes"
    # Remove only the images that no other container uses. Docker also keeps an image that is in use.
    while IFS='|' read -r image other; do
      [[ -n "$image" && "$other" != fluxer ]] || continue
      in_use[$image]=1
    done < <(docker ps -a --format '{{.Image}}|{{.Label "com.docker.compose.project"}}' 2>/dev/null || true)
    images=$(docker ps -a --filter label=com.docker.compose.project=fluxer --format '{{.Image}}' 2>/dev/null | sort -u) || images=''
    if [[ "$bind" == true ]]; then remove_options=(-v); fi
    move_classic_compose down "${remove_options[@]}" || fail 'Docker Compose could not remove the old containers.'
    if [[ "$bind" == true ]]; then
      container_log "$operation_label" "Removed the old containers and their Docker volumes. The old data stays in $classic_data."
    else
      container_log "$operation_label" "Removed the old containers. These Docker volumes stay, because they are not bind volumes: $kept."
    fi
    while IFS= read -r image; do
      [[ -n "$image" && -z "${in_use[$image]+set}" ]] || continue
      docker image rm -- "$image" >/dev/null 2>&1 || true
    done <<< "$images"
    rm -f -- "$move_classic_autostart_file"
    mv -f -- "$project_dir/.env" "$project_dir/.env.moved" || fail "Cannot rename $project_dir/.env to .env.moved."
  else
    container_log "$operation_label" "Skipped the old containers, because $project_dir/.env is missing."
  fi
  operation_message="The move is finished. The old files stay in $project_dir and $upgrade_dir. Delete them when you no longer need them, and delete the Cloudflare DNS token you made for Traefik."
  move_record_set '.state = "finished" | .finished_at = $now | .message = $message' \
    --arg now "$(move_now)" --arg message "$operation_message" || fail 'Cannot save the move record.'
  archive=$(jq -r '.archive | strings' <<< "$record") || archive=''
  data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''
  if [[ "$archive" =~ $container_backup_pattern && "$data" == /?* && -f "$data/backups/$archive" && ! -L "$data/backups/$archive" ]]; then
    if rm -f -- "$data/backups/$archive"; then container_log "$operation_label" "Deleted the import archive $archive."; fi
  fi
}

move_undo_cleanup() {
  [[ "$move_undo_recorded" == true ]] || return 0
  move_record_set '.message = $message' --arg message "$operation_failure" || true
  return 0
}

# Usage: move_undo [REQUEST_ID]
move_undo() {
  local layout record data domain autostart notes=''
  move_reset
  move_undo_recorded=false
  operation_begin move_undo 'Undo move' "${1:-}"
  operation_notify_subject='Fluxer undo move failed'
  operation_step='Undoing the move stopped'
  operation_cleanup=move_undo_cleanup
  command -v jq >/dev/null || fail 'Undoing the move requires jq.'
  layout=$(fluxer_layout)
  case "$layout" in
    moved|move_interrupted) ;;
    container) fail 'The move is finished, so it cannot be undone.' ;;
    moving) fail "$container_busy_message" ;;
    *) fail 'Fluxer runs in the old containers. There is no move to undo.' ;;
  esac
  [[ -f "$project_dir/.env" && ! -L "$project_dir/.env" ]] ||
    fail "The old settings file $project_dir/.env is missing, so the old containers cannot start."
  compose_available || fail 'Install Compose Manager Plus to manage Fluxer.'
  # Undo can run days after the move. Check the old project as Start does, before anything changes.
  check_project_privacy
  move_redact_classic
  record=$(container_read_json "$container_move_file")
  data=$(jq -r '.data_folder | strings' <<< "$record") || data=''
  if [[ "$data" != /?* ]]; then data=$(env_value FLUXER_DATA_FOLDER "$container_dir/.env" 2>/dev/null) || data=''; fi
  autostart=$(jq -r '.classic_autostart == true' <<< "$record") || autostart=false
  domain=$(env_value FLUXER_DOMAIN "$project_dir/.env") || domain=''
  if [[ "$layout" == move_interrupted ]]; then
    operation_set_phase stopping 'Stopping the old containers that still run.'
    move_classic_compose stop --timeout "$upgrade_stop_timeout" || fail 'Docker Compose could not stop the old containers.'
  fi
  operation_set_phase stopping 'Stopping Fluxer in the single container.'
  if [[ -d "$container_dir" && ! -L "$container_dir" && -f "$container_dir/compose.yaml" && -f "$container_dir/.env" ]]; then
    (cd -- "$container_dir" && check_container_dir_entered && container_logged docker compose stop --timeout "$container_stop_timeout") ||
      fail 'Docker Compose could not stop Fluxer in the single container.'
  fi
  rm -f -- "$container_dir/compose.move.yaml" "$container_autostart_file"
  if ! move_set_aside "$data" undone empty; then
    notes=" The data folder $data still holds the data of the single container. Empty it before you move Fluxer again."
    container_log "$operation_label" "Cannot rename the data folder $data."
  elif [[ -n "$move_data_aside" ]]; then
    container_log "$operation_label" "Renamed the data folder to $move_data_aside."
  fi
  # From here on, the old containers are the active layout, also when they do not start.
  move_record_set '.state = "undone" | .undone_at = $now | .undone_data_folder = ($aside | select(length > 0) // null)' \
    --arg now "$(move_now)" --arg aside "$move_data_aside" || fail 'Cannot save the move record.'
  move_undo_recorded=true
  if [[ "$autostart" == true ]] && ! move_classic_mark; then
    container_log "$operation_label" 'Cannot save the automatic start setting of the old containers.'
  fi
  operation_set_phase starting 'Starting the old containers.'
  move_classic_compose up -d --wait --wait-timeout "$upgrade_wait_timeout" ||
    fail "The old containers did not start within 10 minutes. Check them in the Docker tab, then select Start Fluxer.$notes"
  operation_message="Fluxer runs in the old containers again. Change the Cloudflare Tunnel route back to HTTPS traefik:443 with the origin server name $domain. Anything posted after the move is gone.$notes"
  move_record_set '.message = $message' --arg message "$operation_message" || true
}
