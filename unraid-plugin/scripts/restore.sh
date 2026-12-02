#!/bin/bash
# fluxerctl sources this library after upgrade.sh, which sets upgrade_dir and the upgrade helpers.
# From fluxerctl: project_dir, lock_file, state_dir and action_status_file (the last Start or Stop result),
# fail (which also sets upgrade_failure), env_value, check_runtime, check_project_ownership and project_real_path.
# Unraid runs only the Linux branch of each $OSTYPE check. The other branches are untested.
# shellcheck disable=SC2154

restore_status_file="$upgrade_dir/restore-status.json"
# Each folder a restore moves aside keeps a record of where it came from.
restore_preserved_record=.fluxer-preserved.json

valid_restore_id() { [[ "$1" =~ ^backup-[A-Za-z0-9]{6}$ ]]; }

restore_path_timestamp() {
  if [[ "$OSTYPE" == linux* ]]; then
    stat -c '%Y' -- "$1" 2>/dev/null
  else
    stat -f '%m' -- "$1" 2>/dev/null
  fi
}

restore_backup_shape() {
  local backup=$1 path
  for path in .env UPSTREAM.json Caddyfile "${upgrade_compose_files[@]}" \
    secrets/cloudflare-dns-token secrets/cloudflare-tunnel-token \
    data/postgres-data/PG_VERSION data/postgres-data/global/pg_control; do
    [[ -f "$backup/$path" && ! -L "$backup/$path" && -s "$backup/$path" ]] || return 1
  done
  for path in data data/postgres-data data/postgres-data/global data/seaweedfs-data secrets; do
    [[ -d "$backup/$path" && ! -L "$backup/$path" ]] || return 1
  done
}

restore_backup_project() {
  local directory="$upgrade_dir/$1" backup current stamp state_stamp
  valid_restore_id "$1" || return 1
  upgrade_dir_is_private || return 1
  [[ -d "$directory" && ! -L "$directory" && -O "$directory" ]] || return 1
  [[ -n $(find "$directory" -prune -perm 0700 -print) ]] || return 1
  backup="$directory/project"
  [[ -d "$backup" && ! -L "$backup" && -O "$backup" ]] || return 1
  [[ -n $(find "$backup" -prune ! -perm -0020 ! -perm -0002 -print) ]] || return 1
  restore_backup_shape "$backup" || return 1
  current=$(upgrade_previous_status)
  if jq -e '.state == "running" and .phase == "backing_up" and .backup == null' <<< "$current" >/dev/null; then
    # A legacy upgrade copied directly into backup-*/project. Skip copies that
    # could belong to the interrupted backup operation.
    stamp=$(restore_path_timestamp "$directory") || return 1
    state_stamp=$(restore_path_timestamp "$upgrade_status_file") || return 1
    [[ "$stamp" =~ ^[0-9]+$ && "$state_stamp" =~ ^[0-9]+$ ]] || return 1
    (( stamp < state_stamp )) || return 1
  fi
  printf '%s\n' "$backup"
}

restore_nas_addresses() { ip -4 -o addr show 2>/dev/null || true; }

# Prints why a backup cannot start on this NAS. Compose binds the call ports to its saved LAN address.
restore_address_error() {
  local address
  address=$(env_value FLUXER_NAS_IP "$1/.env") || address=''
  if [[ ! "$address" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
    printf '%s' 'This backup has no valid LAN address. Use the manual restore guide.'
  elif [[ "$2" != *" inet $address/"* ]]; then
    printf 'This backup uses the LAN address %s. This NAS does not have that address. Use the manual restore guide.' "$address"
  fi
  return 0
}

restore_device() {
  if [[ "$OSTYPE" == linux* ]]; then
    stat -c '%d' -- "$1" 2>/dev/null
  else
    stat -f '%d' -- "$1" 2>/dev/null
  fi
}

restore_separate_mount() {
  local device parent_device
  if command -v mountpoint >/dev/null && mountpoint -q -- "$1" 2>/dev/null; then return 0; fi
  device=$(restore_device "$1") || return 1
  parent_device=$(restore_device "$(dirname -- "$1")") || return 1
  [[ "$device" != "$parent_device" ]]
}

# Prints why the restore cannot rename the project folders, such as a project folder that is its own dataset.
restore_rename_error() {
  local path relative candidate
  local -a candidates
  path=$(project_real_path) || path=$project_dir
  candidates=("$path" "$path-upgrades")
  if [[ "$path" == "$upgrade_mount_root/user/"* ]]; then
    # A user share passes renames to the pool or disk that holds each folder.
    relative=${path#"$upgrade_mount_root/user/"}
    for candidate in "$upgrade_mount_root"/*/"$relative" "$upgrade_mount_root"/*/"$relative-upgrades"; do
      case "${candidate#"$upgrade_mount_root/"}" in user/*|user0/*|disks/*|remotes/*|addons/*|rootshare/*) continue ;; esac
      candidates+=("$candidate")
    done
  fi
  for candidate in "${candidates[@]}"; do
    if [[ -d "$candidate" ]] && restore_separate_mount "$candidate"; then
      printf '%s' 'The project or backup folder is a separate file system, such as a ZFS dataset. The restore cannot move it. Use the manual restore guide.'
      return 0
    fi
  done
  return 0
}

restore_backup_records() {
  local directory backup id release stamp addresses reason
  upgrade_dir_is_private || return 0
  addresses=$(restore_nas_addresses)
  for directory in "$upgrade_dir"/backup-*; do
    id=${directory##*/}
    backup=$(restore_backup_project "$id") || continue
    release=$(release_version "$backup/UPSTREAM.json") || continue
    stamp=$(restore_path_timestamp "$directory") || continue
    [[ "$stamp" =~ ^[0-9]+$ ]] || continue
    reason=$(restore_address_error "$backup" "$addresses")
    jq -nc --arg id "$id" --arg release "$release" --argjson stamp "$stamp" --arg reason "$reason" '
      {id: $id, release: $release, created_at: ($stamp | todateiso8601),
       available: ($reason == ""), reason: ($reason | select(length > 0) // null)}'
  done
}

# Lists the projects that restores moved aside. Restores never delete them.
restore_preserved_records() {
  local directory record stamp details
  upgrade_dir_is_private || return 0
  for directory in "$upgrade_dir"/displaced-??????; do
    [[ -d "$directory" && ! -L "$directory" && -d "$directory/project" && ! -L "$directory/project" ]] || continue
    stamp=$(restore_path_timestamp "$directory") || continue
    [[ "$stamp" =~ ^[0-9]+$ ]] || continue
    record="$directory/$restore_preserved_record"
    details='{}'
    if retention_private_file "$record"; then
      details=$(jq -ce 'select(type == "object")' "$record" 2>/dev/null) || details='{}'
    fi
    jq -nc --arg path "$directory/project" --argjson stamp "$stamp" --argjson details "$details" '
      def backup_id: strings | select(test("^backup-[A-Za-z0-9]{6}$"));
      {path: $path,
       origin: (($details.origin | strings |
         select(. == "restore" or . == "failed_restore" or . == "failed_upgrade" or . == "recovery")) // "unknown"),
       restore_id: (($details.restore_id | backup_id) // null),
       replaced_id: (($details.replaced_id | backup_id) // null),
       created_at: ((($details.created_at | numbers | select(. >= 0) | floor) // $stamp) | todateiso8601)}'
  done
}

# Prints when the restore saved its result, in seconds since 1970. Status files from earlier
# plugin versions have no finished_at. The restore writes its result last, so their file time is used.
restore_finished_time() {
  local stamp
  if stamp=$(jq -er '.finished_at | strings | fromdateiso8601 | floor' <<< "$1" 2>/dev/null); then
    printf '%s\n' "$stamp"
    return 0
  fi
  restore_path_timestamp "$restore_status_file"
}

# Succeeds when a Start or Stop finished after the restore saved its result. fluxerctl saves the
# last Start or Stop result in action.json in its state folder.
restore_result_replaced() {
  local finished folder=${state_dir:-/var/local/fluxer-unraid}
  local action_file=${action_status_file:-$folder/action.json}
  finished=$(restore_finished_time "$1") || return 1
  [[ "$finished" =~ ^[0-9]+$ ]] || return 1
  retention_private_directory "$folder" && retention_private_file "$action_file" || return 1
  jq -e --argjson finished "$finished" '
    select(type == "object" and (.action == "start" or .action == "stop" or .action == "autostart") and .state != "running") |
    .finished_at | strings | fromdateiso8601 > $finished' "$action_file" >/dev/null 2>&1
}

restore_info() {
  local previous state phase message backups preserved rename_error marker directory available=false locked=false
  if ! command -v jq >/dev/null; then
    printf '%s\n' '{"backups":[],"available":false,"state":"unavailable","message":"Restore requires jq."}'
    return 0
  fi
  if [[ -e "$upgrade_dir" || -L "$upgrade_dir" ]] && ! upgrade_dir_is_private; then
    jq -n --arg message "The backup folder $upgrade_dir must belong to root and use mode 700. Fix its permissions to see the backups." '
      {backups: [], preserved_projects: [], available: false, state: "unavailable", message: $message,
       phase: null, request_id: null, preserved: null, selected_id: null}'
    return 0
  fi
  previous=$(upgrade_previous_status "$restore_status_file")
  state=$(jq -r '.state // ""' <<< "$previous")
  if [[ -e "$lock_file" ]] && ! flock -n "$lock_file" true; then locked=true; fi
  if [[ "$locked" == false && "$state" == running ]]; then
    # The restore can finish between the status read and the lock check. Read the final status.
    previous=$(upgrade_previous_status "$restore_status_file")
    state=$(jq -r '.state // ""' <<< "$previous")
    if [[ -e "$lock_file" ]] && ! flock -n "$lock_file" true; then locked=true; fi
  fi
  phase=$(jq -r '.phase // ""' <<< "$previous")
  message=$(jq -r '.message // ""' <<< "$previous")
  backups=$(restore_backup_records | jq -cs 'sort_by(.created_at, .id) | reverse | .[:100]')
  preserved=$(restore_preserved_records | jq -cs 'sort_by(.created_at, .path) | reverse | .[:100]')
  marker='{}'
  if upgrade_pending; then marker=$(upgrade_pending_record); fi

  if [[ "$locked" == true && "$state" == running ]]; then
    :
  elif [[ "$locked" == true && "$state" == completed ]] && upgrade_pending &&
    jq -e --argjson status "$previous" '. == {} or (.operation == "restore" and .request_id == $status.request_id)' <<< "$marker" >/dev/null; then
    state=running
    phase=finishing
    message='Saving the restore result.'
  else
    rename_error=$(restore_rename_error)
    if [[ -z "$rename_error" ]] && jq -e 'any(.[]; .available)' <<< "$backups" >/dev/null; then available=true; fi
    if [[ "$state" == completed ]] && restore_result_replaced "$previous"; then
      # Settings shows the later Start or Stop result. The restore card shows the backups again.
      state=''
      phase=''
      message=''
    fi
    if [[ "$state" == running ]] && upgrade_pending && [[ $(jq -r '.operation // ""' <<< "$marker") == upgrade ]]; then
      # The restore takes over the recovery marker before it changes the project.
      state=failed
      phase=''
      message='The restore was interrupted before it changed the project. Retry the restore.'
    elif [[ "$state" == running ]] && upgrade_pending; then
      state=interrupted
      phase=recovery
      message='The restore was interrupted. Review the preserved project and retry with a complete backup.'
    elif [[ "$state" == running ]]; then
      state=failed
      message='The restore was interrupted before it changed the project. Select Start Fluxer to resume the original project, or retry the restore.'
    elif [[ "$phase" == recovery ]] && ! upgrade_pending; then
      phase=''
    elif [[ "$state" != failed && "$state" != completed ]]; then
      if [[ "$available" == true ]]; then
        state=ready
        message='Select a backup to restore its Fluxer release and data.'
      elif [[ "$backups" != '[]' ]]; then
        state=unavailable
        message='No backup can start on this NAS. The list shows the reason for each backup.'
      else
        state=idle
        message='No local Fluxer deployment backups are available.'
        # The list leaves out backups with unsafe permissions or missing files. Say that they exist.
        for directory in "$upgrade_dir"/backup-*; do
          [[ -d "$directory" ]] || continue
          state=unavailable
          message="The backups in $upgrade_dir cannot be used. Each backup folder must belong to root, use mode 700, and hold a complete copy of the project."
          break
        done
      fi
    fi
    if [[ -n "$rename_error" && "$backups" != '[]' ]]; then
      if [[ "$phase" == recovery ]]; then
        message="$message $rename_error"
      else
        state=unavailable
        message=$rename_error
      fi
    fi
  fi

  jq -n --argjson backups "$backups" --argjson preserved_projects "$preserved" --argjson available "$available" \
    --argjson previous "$previous" --arg state "$state" --arg phase "$phase" --arg message "$message" '
    {backups: $backups, preserved_projects: $preserved_projects, available: $available, state: $state, message: $message,
     phase: ($phase | select(length > 0) // null), request_id: ($previous.request_id // null),
     preserved: ($previous.preserved // null), selected_id: ($previous.selected_id // null)}'
}

write_restore_status() {
  local status_tmp finished=''
  if [[ "$1" == running ]]; then
    restore_phase=$2
  else
    finished=$(date -u '+%Y-%m-%dT%H:%M:%SZ') || finished=''
  fi
  status_tmp=$(mktemp "$upgrade_dir/.restore-status-XXXXXX") || return 1
  if ! jq -n --arg state "$1" --arg phase "$2" --arg message "$3" --arg selected_id "$restore_id" \
    --arg preserved "$restore_preserved" --arg request_id "$restore_request_id" --arg finished_at "$finished" '
    {state: $state, phase: $phase, message: $message, selected_id: $selected_id,
     preserved: ($preserved | select(length > 0) // null),
     request_id: ($request_id | select(length > 0) // null),
     finished_at: ($finished_at | select(length > 0) // null)}' > "$status_tmp" ||
    ! mv -f -- "$status_tmp" "$restore_status_file"; then
    rm -f -- "$status_tmp"
    return 1
  fi
}

move_project_directory() {
  local from=$1 to=$2 from_device to_device
  [[ -d "$from" && ! -L "$from" && ! -e "$to" && ! -L "$to" ]] || return 1
  if [[ "$OSTYPE" == linux* ]]; then
    if [[ $(mv --help) == *--no-copy* ]]; then
      mv --no-copy -T -- "$from" "$to"
    else
      # PHP's file wrapper only falls back to a copy for regular files.
      # shellcheck disable=SC2016 # PHP reads $argv, not the shell.
      php -r 'exit(is_dir($argv[1]) && @rename($argv[1], $argv[2]) ? 0 : 1);' -- "$from" "$to"
    fi
  else
    from_device=$(stat -f '%d' -- "$from") || return 1
    to_device=$(stat -f '%d' -- "$(dirname -- "$to")") || return 1
    [[ "$from_device" == "$to_device" ]] || return 1
    mv -n -- "$from" "$to"
    [[ ! -e "$from" && -d "$to" ]]
  fi
}

stop_restore_containers() {
  local running container working_dir resolved
  local format='{{.ID}}|{{.Label "com.docker.compose.project.working_dir"}}'
  local ids=()
  resolved=$(project_real_path) || return 1
  running=$(docker ps --filter label=com.docker.compose.project=fluxer --format "$format" 2>/dev/null) || return 1
  [[ -n "$running" ]] || return 0
  while IFS='|' read -r container working_dir; do
    [[ "$container" =~ ^[0-9a-f]{12,64}$ && ( "$working_dir" == "$project_dir" || "$working_dir" == "$resolved" ) ]] || return 1
    ids+=("$container")
  done <<< "$running"
  docker stop --time "$upgrade_stop_timeout" "${ids[@]}" >/dev/null 2>&1 || return 1
  running=$(docker ps --filter label=com.docker.compose.project=fluxer --format "$format" 2>/dev/null) || return 1
  [[ -z "$running" ]]
}

cleanup_restore() {
  local code=$1 message
  trap - EXIT
  set +e
  if (( code != 0 )); then
    if [[ -n "$restore_preserved" && ! -d "$restore_preserved" ]]; then restore_preserved=''; fi
    if [[ "$restore_swap_started" == true ]]; then
      message="$upgrade_failure Check the preserved project and retry with a complete backup."
      if [[ "$restore_launch_started" == true ]] && ! stop_restore_containers; then
        message="$message $upgrade_containers_warning"
      fi
      write_restore_status failed recovery "$message"
    else
      if [[ "$restore_created_pending" == true ]]; then
        rm -f -- "$upgrade_pending_file"
      elif [[ -n "$restore_previous_marker" ]]; then
        # The project did not change. Give the recovery marker back to the operation that set it.
        replace_pending_marker "$restore_previous_marker"
      fi
      if [[ "$restore_stop_started" == true ]] && ! upgrade_pending; then
        upgrade_failure="$upgrade_failure Select Start Fluxer to resume the original project."
      fi
      if upgrade_pending && [[ $(upgrade_pending_owner) == restore ]]; then
        # An earlier restore changed the project, and it still needs recovery.
        message="$upgrade_failure The project still needs recovery. Retry the restore with a complete backup."
        write_restore_status failed recovery "$message"
      else
        message=$upgrade_failure
        write_restore_status failed "$restore_phase" "$message"
      fi
    fi
    upgrade_log Restore "Failed. $message"
  fi
  if [[ -n "$restore_stage" ]]; then rm -rf -- "$restore_stage"; fi
  if [[ -n "$restore_displaced" && ! -e "$restore_displaced/project" ]]; then
    rm -f -- "$restore_displaced/$restore_preserved_record"
    rmdir -- "$restore_displaced"
  fi
  exit "$code"
}

# Records where the project that this restore moves aside came from.
write_preserved_record() {
  local origin=restore replaced='' previous now
  if upgrade_pending; then
    previous=$(upgrade_pending_record)
    case $(jq -r '.operation // ""' <<< "$previous") in
      restore)
        origin=failed_restore
        replaced=$(jq -r '.selected_id // ""' <<< "$previous")
        valid_restore_id "$replaced" || replaced='' ;;
      upgrade) origin=failed_upgrade ;;
      *) origin=recovery ;;
    esac
  fi
  now=$(date +%s) || return 1
  [[ "$now" =~ ^[0-9]+$ ]] || return 1
  jq -nc --arg origin "$origin" --arg restore_id "$restore_id" --arg replaced_id "$replaced" --argjson created_at "$now" '
    {schema: 1, origin: $origin, restore_id: $restore_id,
     replaced_id: ($replaced_id | select(length > 0) // null), created_at: $created_at}' \
    > "$restore_displaced/$restore_preserved_record"
}

check_staged_restore() {
  local stage=$1 expected actual path symlink root
  symlink=$(find "$stage" -type l -print -quit 2>/dev/null) || upgrade_fail 'Cannot check the copied backup files.'
  [[ -z "$symlink" ]] || upgrade_fail 'The selected backup contains a symbolic link. Use the manual restore guide.'
  [[ -f "$stage/.env" && -d "$stage/data" ]] || upgrade_fail 'The selected backup is missing settings or local data.'
  [[ -s "$stage/data/postgres-data/PG_VERSION" && -f "$stage/data/postgres-data/PG_VERSION" &&
    -s "$stage/data/postgres-data/global/pg_control" && -f "$stage/data/postgres-data/global/pg_control" ]] ||
    upgrade_fail 'The selected backup is missing PostgreSQL data.'
  for path in "${upgrade_compose_files[@]}" Caddyfile UPSTREAM.json; do
    [[ -f "$stage/$path" ]] || upgrade_fail 'The selected backup is missing required project files.'
  done
  release_version "$stage/UPSTREAM.json" >/dev/null || upgrade_fail 'Cannot identify the release in the selected backup.'
  expected=$(IFS=:; printf '%s' "${upgrade_compose_files[*]}")
  actual=$(env_value COMPOSE_FILE "$stage/.env") || actual=''
  [[ "$actual" == "$expected" ]] || upgrade_fail 'The selected backup uses a custom Compose file list. Use the manual restore guide.'
  root=$(project_real_path) || upgrade_fail 'Cannot check the live project location.'
  actual=$(env_value FLUXER_DATA_DIR "$stage/.env") || actual=''
  [[ "$actual" == "$project_dir/data" || "$actual" == "$root/data" ]] ||
    upgrade_fail 'The selected backup uses another data location. Use the manual restore guide.'
  for path in cloudflare-dns-token cloudflare-tunnel-token; do
    [[ -f "$stage/secrets/$path" && -s "$stage/secrets/$path" ]] ||
      upgrade_fail 'The selected backup is missing a Cloudflare token.'
  done
}

# Copies command output to the log without the secret values of the live, staged and preserved projects.
# A restore can bring back older tokens and passwords, so it hides the values of every copy.
restore_redact() {
  upgrade_redact "$project_dir" "${restore_stage:+$restore_stage/project}" "${restore_preserved:-}"
}

# Until the restore can save its status, a refusal writes only the failure line.
restore_early_exit() {
  local code=$1
  trap - EXIT
  set +e
  if (( code != 0 )); then upgrade_log Restore "Failed. $upgrade_failure"; fi
  exit "$code"
}

run_restore() {
  local backup stage path error marker release
  local candidate_args=(--project-directory "$project_dir")
  restore_id=$1
  restore_request_id=${2:-}
  restore_stage=''
  restore_preserved=''
  valid_restore_id "$restore_id" || fail 'Select a valid Fluxer backup ID.'
  [[ -z "$restore_request_id" || "$restore_request_id" =~ ^[0-9a-f]{32}$ ]] || fail 'The restore request ID is invalid.'
  upgrade_failure='The restore stopped because an operation failed.'
  release=$(release_version "$upgrade_dir/$restore_id/project/UPSTREAM.json") || release=''
  upgrade_log Restore "Started. Restoring the backup $restore_id${release:+ with Fluxer $release}."
  trap 'restore_early_exit "$?"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' HUP TERM
  command -v jq >/dev/null || fail 'Restore requires jq.'
  upgrade_dir_is_private || fail 'The backup directory must belong to the administrator and use mode 700.'
  [[ ! -L "$restore_status_file" && ( ! -e "$restore_status_file" || -f "$restore_status_file" ) ]] ||
    fail 'The restore status path must be a regular file.'
  [[ ! -L "$project_dir" && ( ! -e "$project_dir" || -d "$project_dir" ) ]] ||
    fail 'The live project path must be a directory.'
  if upgrade_pending; then
    [[ -f "$upgrade_pending_file" && ! -L "$upgrade_pending_file" ]] || fail 'The recovery marker must be a regular file.'
  fi
  restore_displaced=''
  restore_previous_marker=''
  restore_created_pending=false
  restore_stop_started=false
  restore_swap_started=false
  restore_launch_started=false
  restore_phase=checking
  trap 'cleanup_restore "$?"' EXIT
  write_restore_status running checking 'Checking the selected backup.'
  backup=$(restore_backup_project "$restore_id") || upgrade_fail 'The selected backup is missing or does not have safe permissions.'
  error=$(restore_address_error "$backup" "$(restore_nas_addresses)")
  [[ -z "$error" ]] || upgrade_fail "$error"
  error=$(restore_rename_error)
  [[ -z "$error" ]] || upgrade_fail "$error"
  remove_interrupted_copies
  check_copy_space "$backup" 'The restore copy'
  restore_stage=$(mktemp -d "$upgrade_dir/.restore-stage-XXXXXX") || upgrade_fail 'Cannot create the restore staging folder.'
  stage="$restore_stage/project"
  write_restore_status running staging 'Copying the backup. The current Fluxer project can still run.'
  cp -a -- "$backup" "$stage" >/dev/null 2>&1 || upgrade_fail 'Cannot copy the selected backup. Check available storage space.'
  check_staged_restore "$stage"
  check_runtime "$stage/.env"
  check_project_ownership
  check_container_compose_files
  if [[ "$OSTYPE" == linux* && $(mv --help) != *--no-copy* ]]; then
    command -v php >/dev/null || upgrade_fail 'Cannot safely rename project folders on this host.'
  fi
  candidate_args+=(--env-file "$stage/.env")
  for path in "${upgrade_compose_files[@]}"; do candidate_args+=(-f "$stage/$path"); done
  # The configuration holds every setting, so only the error output reaches the log.
  { docker compose "${candidate_args[@]}" config --format json 2>&1 >&3 3>&- | restore_redact; } 3> "$restore_stage/candidate.json" ||
    upgrade_fail 'The selected backup failed Compose validation.'
  check_local_upgrade_storage "$restore_stage/candidate.json" "$stage"

  write_restore_status running pulling 'Downloading any missing images for the selected backup.'
  # Without --quiet, Compose writes a line for each download step of each image.
  docker compose "${candidate_args[@]}" pull --policy missing --quiet 2>&1 | restore_redact ||
    upgrade_fail 'Cannot download the images for the selected backup.'
  for path in .env UPSTREAM.json "${upgrade_compose_files[@]}" Caddyfile secrets/cloudflare-dns-token secrets/cloudflare-tunnel-token; do
    cmp -s -- "$backup/$path" "$stage/$path" || upgrade_fail 'The selected backup changed during staging. Retry the restore.'
  done
  check_project_ownership
  check_container_compose_files
  sync_upgrade_storage "$upgrade_dir"
  if [[ -d "$project_dir" ]]; then
    restore_displaced=$(mktemp -d "$upgrade_dir/displaced-XXXXXX") || upgrade_fail 'Cannot reserve a folder for the current project.'
  fi
  write_restore_status running stopping 'Stopping all Fluxer containers before restoring data.'
  restore_stop_started=true
  stop_restore_containers || upgrade_fail 'Cannot stop all Fluxer containers. Check their status before retrying.'
  auto_upgrade_disable_for_restore

  if [[ -n "$restore_displaced" ]]; then
    write_preserved_record || upgrade_fail 'Cannot record where the current project came from.'
    restore_preserved="$restore_displaced/project"
  fi
  marker=$(pending_marker_record restore "$restore_request_id" "$restore_id") ||
    upgrade_fail 'Cannot reserve the restore recovery marker.'
  # Until this marker exists, an interruption leaves the original project ready to start.
  if ! upgrade_pending; then
    (set -o noclobber; printf '%s\n' "$marker" > "$upgrade_pending_file") || upgrade_fail 'Cannot reserve the restore recovery marker.'
    restore_created_pending=true
  else
    # The restore now owns the recovery of the project.
    restore_previous_marker=$(upgrade_pending_record)
    replace_pending_marker "$marker" || upgrade_fail 'Cannot reserve the restore recovery marker.'
  fi
  write_restore_status running swapping 'Restoring the selected release and its data.'
  sync_upgrade_storage "$upgrade_dir"
  restore_swap_started=true
  if [[ -n "$restore_preserved" ]]; then
    if ! move_project_directory "$project_dir" "$restore_preserved"; then
      if [[ -d "$project_dir" && ! -e "$restore_preserved" ]]; then
        restore_preserved=''
        restore_swap_started=false
      fi
      upgrade_fail 'Cannot move the current project to its preserved folder.'
    fi
  fi
  if ! move_project_directory "$stage" "$project_dir"; then
    if [[ -n "$restore_preserved" ]] && move_project_directory "$restore_preserved" "$project_dir"; then
      restore_preserved=''
      restore_swap_started=false
    fi
    upgrade_fail 'Cannot move the selected backup into the live project folder.'
  fi
  write_restore_status running starting 'Starting the restored release and waiting for container health checks.'
  sync_upgrade_storage "$project_dir" "$upgrade_dir"
  cd -- "$project_dir" || upgrade_fail 'Cannot open the project folder.'
  { docker compose config --format json 2>&1 >&3 3>&- | restore_redact; } 3> "$restore_stage/live.json" ||
    upgrade_fail 'The restored project failed Compose validation before startup.'
  jq -es '.[0] == .[1]' "$restore_stage/candidate.json" "$restore_stage/live.json" >/dev/null 2>&1 ||
    upgrade_fail 'The live Compose configuration differs from the checked backup configuration.'
  restore_launch_started=true
  docker compose up -d --pull never --wait --wait-timeout "$upgrade_wait_timeout" --force-recreate 2>&1 | restore_redact ||
    upgrade_fail 'The restored release did not start and pass its container health checks.'
  : > .unraid-autostart
  chmod 600 .unraid-autostart
  rm -f -- "$upgrade_status_file"
  write_restore_status completed complete 'The restored Fluxer release started and passed its container health checks.'
  sync_upgrade_storage "$project_dir" "$upgrade_dir"
  rm -f -- "$upgrade_pending_file"
  sync >/dev/null 2>&1 || true
  release=$(release_version UPSTREAM.json) || release=''
  upgrade_log Restore "Completed. Restored the backup $restore_id${release:+ with Fluxer $release}."
}
