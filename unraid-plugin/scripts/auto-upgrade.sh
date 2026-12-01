#!/bin/bash
# fluxerctl sources this library last. It uses upgrade_dir and the upgrade functions from upgrade.sh.
# From fluxerctl: project_dir, fail, notify_failure, check_runtime, check_project_ownership
# and project_privacy_error.
# shellcheck disable=SC2154

auto_upgrade_file="$upgrade_dir/auto-upgrade.json"

auto_upgrade_info() {
  if command -v jq >/dev/null && upgrade_dir_is_private && retention_private_file "$auto_upgrade_file"; then
    jq -ces '
      select(length == 1) | .[0] |
      select(type == "object" and (.enabled | type == "boolean") and
        (.last_attempt == null or (.last_attempt | strings | test("^[0-9]{4}\\.[0-9]{4}\\.[0-9]{1,6}$")))) |
      {enabled,last_attempt}' "$auto_upgrade_file" 2>/dev/null && return 0
  fi
  printf '%s\n' '{"enabled":false,"last_attempt":null}'
}

write_auto_upgrade_settings() {
  local enabled=$1 last=$2 temporary
  if [[ ! -e "$upgrade_dir" && ! -L "$upgrade_dir" ]]; then mkdir -m 700 -- "$upgrade_dir" || return 1; fi
  upgrade_dir_is_private || return 1
  [[ ! -L "$auto_upgrade_file" && ( ! -e "$auto_upgrade_file" || -f "$auto_upgrade_file" ) ]] || return 1
  temporary=$(mktemp "$upgrade_dir/.auto-upgrade-XXXXXX") || return 1
  if ! jq -nc --argjson enabled "$enabled" --arg last "$last" \
    '{enabled: $enabled, last_attempt: ($last | select(length > 0) // null)}' > "$temporary" ||
    ! mv -f -- "$temporary" "$auto_upgrade_file"; then
    rm -f -- "$temporary"
    return 1
  fi
  # The upgrade cleanup calls this function, so it returns a status instead of exiting.
  sync >/dev/null 2>&1 || return 1
}

auto_upgrade_record_attempt() {
  local settings enabled
  settings=$(auto_upgrade_info)
  [[ $(jq -r '.last_attempt // ""' <<< "$settings") != "$1" ]] || return 0
  enabled=$(jq -r '.enabled' <<< "$settings") || return 1
  write_auto_upgrade_settings "$enabled" "$1"
}

auto_upgrade_set() {
  local enabled last
  case "$1" in
    on) enabled=true ;;
    off) enabled=false ;;
    *) fail 'Use on or off to set automatic upgrades.' ;;
  esac
  retention_array_available || fail 'Start the Unraid array before you save automatic upgrade settings.'
  command -v jq >/dev/null || fail 'Automatic upgrades require jq.'
  last=$(auto_upgrade_info | jq -r '.last_attempt // ""')
  write_auto_upgrade_settings "$enabled" "$last" || fail 'Cannot save the automatic upgrade setting.'
  auto_upgrade_info
}

auto_upgrade_disable_for_restore() {
  local settings last
  settings=$(auto_upgrade_info)
  if ! jq -e '.enabled' <<< "$settings" >/dev/null; then return 0; fi
  last=$(jq -r '.last_attempt // ""' <<< "$settings")
  write_auto_upgrade_settings false "$last" || upgrade_fail 'Cannot disable automatic upgrades before the restore.'
}

auto_upgrade_stack_running() (
  local desired running service
  cd "$project_dir" || return 1
  desired=$(docker compose config --services 2>/dev/null) || return 1
  running=$(docker compose ps --status running --services 2>/dev/null) || return 1
  [[ $'\n'"$desired"$'\n' == *$'\napi\n'* ]] || return 1
  while IFS= read -r service; do
    # seaweedfs-init runs once at startup and then exits, so it is not expected to run.
    [[ -n "$service" && "$service" != seaweedfs-init ]] || continue
    [[ $'\n'"$running"$'\n' == *$'\n'"$service"$'\n'* ]] || return 1
  done <<< "$desired"
)

auto_upgrade_log() { printf '%s Scheduled upgrade: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1"; }

auto_upgrade_run() {
  local settings last installed bundled error output path
  retention_array_available && command -v jq >/dev/null || return 0
  [[ -f "$project_dir/.env" && ! -L "$project_dir/.env" ]] || return 0
  settings=$(auto_upgrade_info)
  jq -e '.enabled' <<< "$settings" >/dev/null || return 0
  installed=$(release_version "$project_dir/UPSTREAM.json") || return 0
  read_upgrade_manifest "$installed" || return 0
  last=$(jq -r '.last_attempt // ""' <<< "$settings")
  [[ "$last" != "$upgrade_target" ]] || return 0
  bundled=$(release_version "$upgrade_bundle/UPSTREAM.json") || return 0
  [[ "$installed" == "$upgrade_source" && "$bundled" == "$upgrade_target" ]] || return 0
  # Skipped runs do not use up the one attempt for this release.
  if upgrade_pending; then
    auto_upgrade_log "Skipped $upgrade_target. An upgrade or restore needs recovery."
    return 0
  fi
  if [[ ! -f "$project_dir/.unraid-autostart" || -L "$project_dir/.unraid-autostart" ]]; then
    auto_upgrade_log "Skipped $upgrade_target. Fluxer is stopped."
    return 0
  fi
  error=$(upgrade_layout_error)
  if [[ -z "$error" ]]; then error=$(upgrade_file_error); fi
  if [[ -z "$error" ]]; then error=$(upgrade_env_error); fi
  if [[ -z "$error" ]]; then error=$(project_privacy_error); fi
  if [[ -z "$error" ]] && ! output=$( (check_runtime && check_project_ownership && check_container_compose_files) 2>&1 >/dev/null ); then
    error=${output##*$'\n'}
    [[ -n "$error" ]] || error='The Docker and project checks failed.'
  fi
  for path in cloudflare-dns-token cloudflare-tunnel-token; do
    if [[ -z "$error" && ! -s "$project_dir/secrets/$path" ]]; then error='Save both Cloudflare tokens.'; fi
  done
  if [[ -z "$error" && -e "$project_dir/.cloudflare-tokens-changed" ]]; then
    error='Select Start Fluxer to apply the saved Cloudflare tokens.'
  fi
  # A newer managed ingress file can change the Compose layout. Start installs it.
  if [[ -z "$error" ]] && ! cmp -s -- "$upgrade_bundle/compose.ingress.yml" "$project_dir/compose.ingress.yml"; then
    error='Select Start Fluxer to update the managed ingress file.'
  fi
  if [[ -z "$error" && -n $(find "$project_dir" -type l -print -quit 2>/dev/null) ]]; then
    error='The project contains a symbolic link.'
  fi
  if [[ -z "$error" ]] && ! auto_upgrade_stack_running; then error='Some Fluxer services are not running.'; fi
  if [[ -n "$error" ]]; then
    auto_upgrade_log "Skipped $upgrade_target. $error"
    return 0
  fi
  if ! write_auto_upgrade_settings true "$upgrade_target"; then
    auto_upgrade_log 'Failed. Cannot record the scheduled upgrade attempt.'
    notify_failure 'Fluxer scheduled upgrade failed' 'Cannot record the scheduled upgrade attempt.'
    fail 'Cannot record the scheduled upgrade attempt.'
  fi
  auto_upgrade_log "Starting the upgrade to $upgrade_target."
  run_upgrade "$upgrade_target" '' scheduled
}
