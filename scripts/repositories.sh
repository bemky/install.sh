args=()
(( ! DRY_RUN )) || args+=(--dry-run)
(( ! CLONE_CLEAN )) || args+=(--clone-clean)
[[ -z "$BACKUP" ]] || args+=(--backup "$BACKUP")
if [[ -z "$BACKUP" ]]; then
  log "MANUAL Supply --backup SNAPSHOT to restore the code directory."
else
  migration repositories "${args[@]}"
fi
