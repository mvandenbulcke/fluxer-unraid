# shellcheck shell=bash
# fluxerctl sources this library. It removes secret values from command output before the output
# reaches /var/log/fluxer-unraid.log, so that the log can show what Docker reported.
#
# Usage: some_command 2>&1 | redact_output [ENV_FILE | SECRET_FILE]...
#
# From each settings file (a name ending in .env, or the file .env) it hides the value of every
# setting whose name contains SECRET, PASSWORD, PASSWD, TOKEN, KEY, COOKIE, PRIVATE or CREDENTIAL.
# Any other file is a secret file, such as secrets/cloudflare-tunnel-token, and it hides the whole
# content. Values shorter than 8 characters are not hidden, because they would hide common words,
# such as the public default fluxer of LIVEKIT_API_KEY.
# Missing or unreadable files are skipped. Each hidden value becomes [hidden].

redact_min_length=8

# Prints the secret values of one file, one per line.
redact_values() {
  local file=$1 line key value
  [[ -f "$file" && -r "$file" ]] || return 0
  case "${file##*/}" in
    .env | *.env)
      while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=(.*)$ ]] || continue
        key=${BASH_REMATCH[2]}
        value=${BASH_REMATCH[3]}
        [[ "${key^^}" =~ (SECRET|PASSWORD|PASSWD|TOKEN|KEY|COOKIE|PRIVATE|CREDENTIAL) ]] || continue
        value=${value#"${value%%[![:space:]]*}"}
        value=${value%"${value##*[![:space:]]}"}
        if [[ ${#value} -ge 2 && ( "$value" == \'*\' || "$value" == \"*\" ) ]]; then
          value=${value:1:${#value}-2}
        fi
        printf '%s\n' "$value"
      done < "$file"
      ;;
    *)
      value=$(cat -- "$file" 2>/dev/null) || return 0
      value=${value%$'\n'}
      value=${value%$'\r'}
      printf '%s\n' "$value"
      ;;
  esac
  return 0
}

redact_output() {
  local file value line
  local -a values=() sorted=()
  for file in "$@"; do
    while IFS= read -r value; do
      [[ ${#value} -ge $redact_min_length && "$value" != *$'\n'* ]] && values+=("$value")
    done < <(redact_values "$file")
  done
  # Hide longer values first, so that a value inside another value cannot leave part of it behind.
  if (( ${#values[@]} > 0 )); then
    while IFS= read -r value; do
      sorted+=("${value#*$'\t'}")
    done < <(for value in "${values[@]}"; do printf '%d\t%s\n' "${#value}" "$value"; done | LC_ALL=C sort -t $'\t' -k1,1nr -k2 -u)
  fi
  while IFS= read -r line || [[ -n "$line" ]]; do
    for value in "${sorted[@]}"; do
      line=${line//"$value"/[hidden]}
    done
    printf '%s\n' "$line"
  done
  return 0
}
