#!/usr/bin/env bash
# Save provider keys from THIS shell to a user-only file so they survive WSL and computer restarts.
#   bash ops/acquisition/persist-credentials.sh     (prints names only, never values)
# The file is not loaded into every shell: only operator-session.sh reads it, and only the confined
# worker receives keys at run time (systemd LoadCredential from root-only copies). Never commit it.
set -euo pipefail
umask 077
DIR=${XDG_CONFIG_HOME:-$HOME/.config}/vibe-trading
FILE=$DIR/credentials.env
install -d -m 0700 "$DIR"
declare -A KEEP=()
if [[ -f $FILE ]]; then
  while IFS= read -r line; do [[ $line =~ ^export\ ([A-Z_]+)= ]] && KEEP[${BASH_REMATCH[1]}]=$line; done < "$FILE"
fi
TMP=$(mktemp "$DIR/.credentials.XXXXXX")
for name in DATABENTO_API_KEY APCA_API_KEY_ID APCA_API_SECRET_KEY BEA_API_KEY; do
  value=${!name:-}
  if [[ -n $value ]]; then
    [[ $value =~ ^[A-Za-z0-9_-]{8,128}$ ]] || { rm -f "$TMP"; echo "$name has an unexpected format; nothing saved" >&2; exit 1; }
    printf 'export %s=%s\n' "$name" "$value" >> "$TMP"; echo "saved $name"
  elif [[ -n ${KEEP[$name]:-} ]]; then
    printf '%s\n' "${KEEP[$name]}" >> "$TMP"; echo "kept $name (already saved)"
  else
    echo "missing $name (not set in this shell)"
  fi
done
chmod 0600 "$TMP"; mv -f "$TMP" "$FILE"
echo "credentials file: $FILE (mode $(stat -c %a "$FILE"), owner $(stat -c %U "$FILE"))"
