if (( DRY_RUN )); then
  log "Would check $ROOT/Brewfile and install missing entries with brew bundle install --no-upgrade."
  exit 0
fi
BREW=$(find_brew) || fail "Run ./install.sh homebrew first"
enable_brew
if "$BREW" bundle check --no-upgrade --file "$ROOT/Brewfile"; then
  log "Brewfile requirements are satisfied."
  exit 0
fi
"$BREW" bundle install --no-upgrade --file "$ROOT/Brewfile" ||
  fail "Bundle installation failed. Check the errors above and sign in to the Mac App Store for mas apps."
"$BREW" bundle check --no-upgrade --file "$ROOT/Brewfile" ||
  fail "Bundle still has missing requirements"
