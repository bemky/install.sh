args=()
(( ! DRY_RUN )) || args+=(--dry-run)
[[ -z "$BACKUP" ]] || args+=(--backup "$BACKUP")
for item in "${RESTORE_PATHS[@]}"; do args+=("--path=$item"); done
migration dotfiles "${args[@]}"
