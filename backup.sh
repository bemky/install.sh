#!/bin/zsh
source ./config
source ./utils.sh

# COLOR
RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m' # No Color

echo "BACKUP.sh"

# Expand SYNC_DIR (replace ~ with $HOME)
SYNC_DIR="${SYNC_DIR/#\~/$HOME}"

# Sync Files
echo
echo "${GREEN}SYNCING${NC}"
echo
if [[ -n $SYNC_FILES ]]; then
  for file in "${SYNC_FILES[@]}"; do
    # Expand tilde in file path
    expanded_file="${file/#\~/$HOME}"
    # Replace ~ prefix with SYNC_DIR for destination
    dest="${SYNC_DIR}${file#\~}"
    dest_dir="$(dirname "$dest")"

    if [[ -e "$expanded_file" ]]; then
      printf "\r\033[KSyncing: %s" "$(basename "$expanded_file")"
      mkdir -p "$dest_dir"
      ditto "$expanded_file" "$dest"
      rm -rf "$expanded_file"
      ln -s "$dest" "$expanded_file"
    else
      printf "\r\033[KSkipping (not found): %s" "$(basename "$expanded_file")"
    fi
  done
  printf "\r\033[K"
fi

echo
echo "${GREEN}MIGRATING${NC}"
echo
if [[ -n ${(k)MIGRATION_DIRS} ]]; then
  for dir in "${(@k)MIGRATION_DIRS}"; do
    dest="${MIGRATION_DIRS[$dir]}"
    # Expand tildes
    expanded_dir="${dir/#\~/$HOME}"
    expanded_dest="${dest/#\~/$HOME}"
    echo "Migrating: $expanded_dir"
    copy_children "$expanded_dir" "$expanded_dest"
  done
  printf "\r\033[K"
fi

echo "Done!"