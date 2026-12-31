if BREW=$(find_brew); then
  log "Homebrew already installed at $BREW"
  exit 0
fi
if (( DRY_RUN )); then
  log "Would run the official Homebrew installer as the current user."
  exit 0
fi
xcode-select -p >/dev/null 2>&1 || fail "Run xcode-select --install and wait for Command Line Tools to finish."
(
  installer=$(mktemp "${TMPDIR:-/tmp}/provision-homebrew.XXXXXX") || exit 1
  trap 'rm -f -- "$installer"' EXIT
  curl --fail --silent --show-error --location \
    https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh --output "$installer" &&
    /bin/bash "$installer"
) || fail "Homebrew installation failed. Address the installer output and rerun homebrew."
find_brew >/dev/null || fail "Homebrew installer finished but brew could not be found"
