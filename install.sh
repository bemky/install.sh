#!/bin/zsh
ROOT=${0:A:h}
source "$ROOT/utils.sh" || exit 1

usage() {
  cat <<'EOF'
Usage: ./install.sh [stage] [options]
Stages: homebrew applications macos dock development dotfiles repositories

Omit the stage to run the full sequence.
Every stage accepts --dry-run. Dotfiles and repositories accept --backup SNAPSHOT.
Dotfiles accepts repeated --path HOME_RELATIVE_PATH. Repositories accepts --clone-clean.
--start-services applies to development or a full run.
For the dock stage or a full run, --replace-dock-apps replaces the current pinned apps.
EOF
}

stages=(homebrew applications macos dock development dotfiles repositories)
selected=
DRY_RUN=0
START_SERVICES=0
REPLACE_DOCK=0
BACKUP=
CLONE_CLEAN=0
RESTORE_PATHS=()
while (( $# )); do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --dry-run) DRY_RUN=1 ;;
    --start-services) START_SERVICES=1 ;;
    --replace-dock-apps) REPLACE_DOCK=1 ;;
    --clone-clean) CLONE_CLEAN=1 ;;
    --backup|--path)
      (( $# >= 2 )) && [[ -n "$2" && "$2" != --* ]] || fail "$1 requires an argument"
      if [[ "$1" == --backup ]]; then BACKUP=$2; else RESTORE_PATHS+=("$2"); fi
      shift ;;
    homebrew|applications|macos|dock|development|dotfiles|repositories)
      [[ -z "$selected" ]] || fail "Specify one stage"
      selected=$1 ;;
    *) fail "Unknown argument $1. See --help." ;;
  esac
  shift
done

if [[ -n "$selected" ]]; then
  stages=("$selected")
  [[ -z "$BACKUP" || "$selected" == dotfiles || "$selected" == repositories ]] ||
    fail "--backup applies to dotfiles or repositories"
  (( ! START_SERVICES )) || [[ "$selected" == development ]] || fail "--start-services applies to development"
  (( ! REPLACE_DOCK )) || [[ "$selected" == dock ]] || fail "--replace-dock-apps applies to dock"
fi
(( ! CLONE_CLEAN )) || [[ "$selected" == repositories ]] || fail "--clone-clean requires the repositories stage"
(( ! CLONE_CLEAN )) || [[ -n "$BACKUP" ]] || fail "--clone-clean requires --backup"
(( ! ${#RESTORE_PATHS[@]} )) || [[ "$selected" == dotfiles ]] || fail "--path requires the dotfiles stage"

[[ "$(uname -s)" == Darwin ]] || fail "Installation requires macOS"
(( EUID != 0 )) || fail "Run as the logged-in user without sudo"
result=0
for stage in "${stages[@]}"; do
  log "== $stage =="
  if ! ( source "$ROOT/scripts/$stage.sh" ); then
    printf 'Stage %s needs attention. Rerun it after resolving the errors above.\n' "$stage" >&2
    result=1
  fi
done
exit "$result"
