if (( DRY_RUN )); then
  log "Would set the Dock size and auto-hide behavior and add configured apps."
  (( ! REPLACE_DOCK )) || log "Would replace pinned apps with the configured list."
  printf '  %s\n' "${DOCK_APPS[@]}"
  exit 0
fi
BREW=$(find_brew) || fail "Run ./install.sh applications first"
enable_brew
command -v dockutil >/dev/null || fail "Run ./install.sh applications to install dockutil"
for app in "${DOCK_APPS[@]}"; do
  [[ -d "$app" ]] || fail "Dock application is missing at $app. Install the app or adjust DOCK_APPS."
done
apply() { "$@" || fail "Could not apply: $*"; }
apply defaults write com.apple.dock tilesize -int 64
apply defaults write com.apple.dock autohide -bool true
apply defaults write com.apple.dock autohide-delay -float 0
apply defaults write com.apple.dock autohide-time-modifier -float 0
typeset -a dock_args
if (( REPLACE_DOCK )); then
  # Remove pinned apps while preserving stacks and folders in the Dock's other section.
  apply defaults write com.apple.dock persistent-apps -array
fi
for app in "${DOCK_APPS[@]}"; do
  name=${${app:t}%.app}
  if (( REPLACE_DOCK )) || ! dockutil --find "$name" >/dev/null 2>&1; then
    dock_args+=(--add "$app")
  fi
done
if (( ${#dock_args[@]} )); then
  apply dockutil "${dock_args[@]}" --no-restart
fi
log "Dock changes take effect when the Dock reloads. Sign out and back in if needed."
