if (( DRY_RUN )); then
  log "Would apply Finder, mouse, trackpad, keyboard, Terminal, and screenshot defaults."
  exit 0
fi
apply() { "$@" || fail "Could not apply: $*"; }
apply defaults write -g com.apple.mouse.scaling -float 2.5
apply defaults write -g com.apple.trackpad.scaling -float 2
apply defaults write com.apple.driver.AppleBluetoothMultitouch.mouse MouseButtonMode -string TwoButton
apply defaults write com.apple.AppleMultitouchMouse MouseButtonMode -string TwoButton
apply defaults write -g AppleShowAllExtensions -bool true
apply defaults write com.apple.finder FXEnableExtensionChangeWarning -bool false
apply defaults write com.apple.finder AppleShowAllFiles -bool true
apply defaults write com.apple.finder ShowPathbar -bool true
apply defaults write com.apple.finder ShowStatusBar -bool true
apply defaults write com.apple.finder NewWindowTarget -string PfHm
apply defaults write com.apple.finder FXPreferredViewStyle -string Nlsv
apply defaults write com.apple.finder _FXSortFoldersFirst -bool true
apply defaults -currentHost write com.apple.ImageCapture disableHotPlug -bool true
apply defaults write com.apple.desktopservices DSDontWriteNetworkStores -bool true
apply defaults write com.apple.desktopservices DSDontWriteUSBStores -bool true
apply chflags nohidden "$HOME/Library"
apply defaults write -g InitialKeyRepeat -int 10
apply defaults write -g KeyRepeat -int 0
apply defaults write -g ApplePressAndHoldEnabled -bool false
apply defaults write com.apple.screencapture disable-shadow -bool true
apply defaults write com.apple.screencapture show-thumbnail -bool false
apply defaults write com.apple.Terminal StringEncodings -array 4
apply defaults write com.apple.Terminal "Default Window Settings" -string Pro
apply defaults write com.apple.Terminal "Startup Window Settings" -string Pro
log "Sign out and back in if Finder, Terminal, or input settings need to reload."
