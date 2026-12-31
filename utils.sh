#!/bin/zsh

log() { printf '%s\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

source "$ROOT/config" || fail "Could not load $ROOT/config"
if [[ -n ${PROVISION_CONFIG:-} ]]; then
  source "$PROVISION_CONFIG" || fail "Could not load the specified PROVISION_CONFIG"
fi

export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1

find_brew() {
  if command -v brew >/dev/null; then
    command -v brew
  elif [[ -x /opt/homebrew/bin/brew ]]; then
    printf '%s\n' /opt/homebrew/bin/brew
  elif [[ -x /usr/local/bin/brew ]]; then
    printf '%s\n' /usr/local/bin/brew
  else
    return 1
  fi
}

enable_brew() {
  local shellenv
  shellenv=$("$BREW" shellenv zsh) || fail "Could not initialize Homebrew at $BREW"
  eval "$shellenv"
}

migration() {
  local -a options
  local item
  options=(--root "$ROOT" --code "$CODE_PATH" --postgres-formula "$POSTGRES_FORMULA")
  for item in "${MANAGED_PATHS[@]}"; do options+=("--managed=$item"); done
  for item in "${PRIVATE_PATHS[@]}"; do options+=("--private=$item"); done
  for item in "${SSH_ALIASES[@]}"; do options+=("--ssh-alias=$item"); done
  for item in "${REQUIRED_EXTENSIONS[@]}"; do options+=("--extension=$item"); done
  if BREW=$(find_brew); then options+=(--brew "$BREW"); fi
  command -v python3 >/dev/null || fail "Install Apple's Command Line Tools with xcode-select --install"
  python3 -B "$ROOT/scripts/migration.py" "${options[@]}" "$@"
}
