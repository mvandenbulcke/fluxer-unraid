#!/bin/bash
# fluxerctl sources this library after container.sh. It moves a classic project to the single container.
# From fluxerctl: project_dir, container_dir, fail and lock_held. From upgrade.sh: upgrade_pending and
# release_version. From container.sh: fluxer_layout, container_move_file, container_move_state and
# container_read_json.
# shellcheck disable=SC2154

# The move starts from the last release of the old layout.
move_classic_release=2026.1124.80040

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

# The move builder replaces these stubs.
move_not_ready() {
  printf '%s\n' 'The move is not available yet.' >&2
  return 1
}

# Usage: move_check DATA_FOLDER. Prints the move check JSON.
move_check() { move_not_ready; }

# Usage: run_move DATA_FOLDER [REQUEST_ID]
run_move() { move_not_ready; }

# Usage: move_finish [REQUEST_ID]
move_finish() { move_not_ready; }

# Usage: move_undo [REQUEST_ID]
move_undo() { move_not_ready; }
