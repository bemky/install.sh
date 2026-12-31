# Provision and migrate a Mac

This checkout provisions macOS and restores a development environment. It supersedes the older [bemky/dotfiles](https://github.com/bemky/dotfiles) workflow. The entry points use macOS zsh, Apple Command Line Tools (Git and Python 3.9 or later), and built-in macOS file tools. Homebrew is needed for package installation. Run the scripts as your normal user from any working directory.

## 1. Prepare and audit the old Mac

Install Apple Command Line Tools if needed with `xcode-select --install`. Keep an independent, current Time Machine backup and test that you can read it. Prepare a connected, encrypted APFS volume with enough space for all of `~/code`, including ignored files, and your database exports. Record how to unlock the backup volume and 1Password without this Mac. Check with IT about backup destinations, device management, VPN, certificates and reinstall procedures.

Run the audit before starting the migration. The report contains private paths, repository names and database names. Store it on the encrypted volume.

```sh
vault="/Volumes/Encrypted Migration"
./audit.sh --report "$vault/audit-before.txt"
```

The audit reports installed formulae, casks and App Store apps against the Brewfile, plus app bundles in the global and user Applications folders outside the recorded Homebrew casks. It also inventories Git state, SSH and Git configuration locations, project credentials, runtimes and global packages, local database extensions, background jobs, and common preference and certificate locations. Credential contents, identity values, cron commands and token-bearing remote URLs are withheld. `HIGH` calls for action before erasing, `REVIEW` calls for a manual decision, and `INFO` records observations. Exit status 2 indicates at least one high-severity finding, 1 an execution error, and 0 no high-severity findings.

Review logs, generated assets, Rails Active Storage and `public/system`, media libraries, any encrypted volumes and external drives, container volumes, project environments outside `~/code`, and unsynced documents. Also check Login Items & Extensions, password-manager recovery, Keychain certificates and trust, any second data directory or PostgreSQL listening port, and files used by work enrollment. Use native application exports where available. The audit cannot infer all application data locations, check iCloud upload completion, or prove a repository state can be recovered from remote caches.

## 2. Create and verify backups

Quit applications that write to the files being copied, stop jobs that change project trees, and finish downloading iCloud placeholders. The scripts read the old iCloud link targets for configured paths and copy their bytes. Nested links are copied as links. For each external, absolute or broken link, review its target and add that data to the migration separately if needed. Keep the original checkout and the old iCloud folders until the new Mac is verified.

```sh
vault="/Volumes/Encrypted Migration"
./backup.sh --destination "$vault/snapshots" --dry-run
./backup.sh --destination "$vault/snapshots" --include "Documents/Local Exports"
# Set snapshot to the exact folder printed by backup.sh.
snapshot="$vault/snapshots/REPLACE-WITH-PRINTED-FOLDER"
./backup.sh --verify "$snapshot"
./audit.sh --backup "$snapshot" --report "$vault/audit-after.txt"
```

Use `--dump-postgres` in the backup command when a local PostgreSQL cluster holds data. See the next section before dumping. Set `BACKUP_DESTINATION` to reuse a destination. Use repeated `--include` options for additional home-relative paths, or add recurring paths to a private config as described below.

Each run creates a UTC-timestamped folder. It checks file sizes, SHA-256 hashes, permission bits and link targets against the source before publishing the snapshot. It uses `ditto` to copy macOS metadata. Checksums cover the data forks and link text. Back up to APFS to preserve metadata, ACLs and resource forks, and test any important metadata during a trial restore. The manifest records missing paths. Failed copies are reported and leave an unpublished `.partial-*` directory for inspection. A rerun starts a fresh snapshot. Verification checks the backup against its manifest. The final audit also compares configured source paths against it. Recheck the backup after reconnecting the drive, trial-restore important files, and repeat the backup if data has changed.

Full snapshots are private. They include `~/code` as a whole, with `.git`, untracked and ignored files. The old exclusions for `.git`, `public/system`, `tmp`, `node_modules` and `log` have been removed. Keep SSH keys, database dumps and audit reports on encrypted media and comply with your employer's storage rules. To store a deliberately reviewed subset in iCloud Drive, name each path with `--public HOME_RELATIVE_PATH` and use a destination beneath iCloud Drive. Check that those files have uploaded and download and verify them from another device. To use iCloud for private data where policy permits, use a mounted, encrypted disk image, eject it, and verify the synced image can be downloaded and unlocked. The scripts do not check whether a mounted volume is encrypted.

The audit is a separate package inventory. For a standalone installed-state Brewfile, also run the following on the old Mac. Review it before adopting any entries.

```sh
umask 077
brew bundle dump --file "$vault/Brewfile.installed"
```

## 3. Back up PostgreSQL databases and roles

Identify every live cluster, its server major, and each extension version in the source audit. Select a local socket and port using `MIGRATION_PGHOST` and `MIGRATION_PGPORT` (defaults `/tmp` and `5432`). Use `PGUSER` to select the database role, and a protected `.pgpass` or other local authentication as needed. Use a role with read access to the entire cluster, including role definitions and password verifiers, typically the local cluster superuser. Set `MIGRATION_PGBIN` to the source server's PostgreSQL `bin` directory so the tools match that major. Check application and extension compatibility before planning a major-version change. [PostgreSQL SQL dump documentation](https://www.postgresql.org/docs/current/backup-dump.html)

```sh
# Example only. Substitute the source installation, socket, port and database role.
export MIGRATION_PGBIN="/opt/homebrew/opt/postgresql@17/bin"
export MIGRATION_PGHOST=/tmp MIGRATION_PGPORT=5432 PGUSER="$USER"
./audit.sh --report "$vault/audit-source-postgres.txt"
./backup.sh --destination "$vault/snapshots" --dump-postgres
```

The backup stores the complete `pg_dumpall` SQL output with databases, ownership, roles and tablespace definitions in `payload/postgres/cluster.sql`. `inventory.json` records the server version, database and extension names and role inventory. Pause application writes during the dump, especially across multiple databases. For multiple local clusters, repeat with each socket/port and label the snapshots in your notes. `--postgres-dumps DIRECTORY` can incorporate an existing private export directory with `cluster.sql` and any additional dumps. Verify each dump with a test restore. Include extensions, foreign data wrappers, external assets and tablespace dependencies in that test. Archive custom PostgreSQL configuration and authentication rules separately and review them for the target environment before applying them.

## 4. Erase and reinstall macOS

Proceed after resolving audit findings, verifying and trial-restoring all needed snapshots, checking Time Machine, and securing recovery credentials. Disconnect backup media during the erase. On Apple Silicon, follow Apple's Mac-specific Recovery instructions for an erase and reinstall. If your goal is to reset user data while keeping the installed macOS, Apple's guide also covers Erase All Content and Settings. Follow the organization's instructions for an enrolled Mac. [Apple Silicon macOS Recovery](https://support.apple.com/guide/mac-help/macos-recovery-a-mac-apple-silicon-mchl82829c17/mac)

Complete Setup Assistant, connect to the network, and sign in to the Mac App Store. Download Pages, Numbers, Keynote and iMovie there if `mas` requests an entitlement or cannot see an app. Homebrew and individual packages may request administrator privileges as needed. [mas privileges and account requirements](https://github.com/mas-cli/mas#root-privileges)

## 5. Bootstrap the repository

Clone the provisioning checkout outside `~/code`, so the backup can restore that directory in one operation. Ensure the desired commit is available remotely or through the verified backup. A private checkout may require bootstrapping authentication first or running the scripts from its backed-up copy.

```sh
xcode-select --install
# Continue after the tools finish installing.
git clone https://github.com/bemky/install.sh.git "$HOME/install.sh"
cd "$HOME/install.sh"
./install.sh --dry-run
./install.sh homebrew
./install.sh applications
```

`./install.sh` runs the full sequence. Each stage can run independently as `./install.sh STAGE`. It checks for Homebrew in the current PATH and the standard Apple Silicon and Intel locations. Applications uses `brew bundle check --no-upgrade` and installs missing entries with `brew bundle install --no-upgrade`. Homebrew can still update dependencies needed by a newly installed package. Rerun an interrupted stage after addressing its error. Updates, cleanup and OS restarts are manual. [Homebrew Bundle](https://docs.brew.sh/Brew-Bundle-and-Brewfile)

The Brewfile uses `vips` for libvips, the `ngrok` cask for ngrok, and `claude-code` for the Claude CLI. The former Office App Store ID now points to Copilot, so the Brewfile installs the `microsoft-office` cask. The legacy Dash 6 and Kaleidoscope 3 casks remain to match existing licenses. Review `dash` and `kaleidoscope` when upgrading those licenses. Pages, Numbers and Keynote use the current universal Mac App Store listings. They still support basic editing without a Creator Studio subscription. If IT distributes Office, use its installer and adjust the Brewfile for that Mac. [vips](https://formulae.brew.sh/formula/vips) · [ngrok](https://formulae.brew.sh/cask/ngrok) · [Claude Code](https://formulae.brew.sh/cask/claude-code) · [Former App Store ID](https://apps.apple.com/us/app/id541164041) · [Microsoft Office cask](https://formulae.brew.sh/cask/microsoft-office) · [Apple’s guidance on the universal iWork apps](https://support.apple.com/en-is/126151)

```sh
./install.sh macos
./install.sh dock
# On a fresh desktop, use the old pinned app list and order.
./install.sh dock --replace-dock-apps
```

The Dock stage normally adds missing configured apps alongside existing pins. It preserves Dock folders and stacks when replacing app pins. Secure Empty Trash was removed from modern macOS. The other legacy defaults are retained, although mouse, keyboard and Image Capture behavior can vary by macOS version. Sign out and back in if settings need to reload.

## 6. Restore configuration, repositories and databases

Reconnect and unlock the encrypted volume. Set `snapshot` to the verified snapshot you intend to restore.

```sh
./backup.sh --verify "$snapshot"
./install.sh dotfiles --backup "$snapshot" --dry-run
./install.sh dotfiles --backup "$snapshot"
./install.sh dotfiles --backup "$snapshot" --path .ssh --path .gitconfig.local
./install.sh repositories --backup "$snapshot" --dry-run
./install.sh repositories --backup "$snapshot"
```

The dotfiles stage prefers the selected backup for paths it contains. Otherwise it uses reviewed files under `dotfiles/`. Existing identical files are skipped. Differences are shown by path and type without printing file contents. Destination conflicts, including legacy symlinks, preserve the original and identify the incoming path. Review the diff locally and move the existing item to a path of your choosing before rerunning. For private paths beyond the default managed list, use `--path` explicitly. Review old LaunchAgents and private files before restoring or loading them.

The repository inventory in `repositories.json` records remote URLs with credentials removed, tracked changes, untracked and ignored paths, branch tips, upstream status, unpushed commits based on cached refs, stashes and known storage dependencies. Some repositories use linked worktrees, alternates, partial or shallow clones, external Git/LFS storage, or absolute paths. Preserve all referenced data, copy external data separately if needed, and repair relocated pointers before using the repository. The repository stage reports those dependencies for manual review. Also confirm local tags, Git notes, submodules and LFS content when they matter.

Full restore retains the entire source code tree. When the destination code directory already exists, absent top-level items can be restored individually and conflicts are reported. For a clone-only workflow, `./install.sh repositories --backup "$snapshot" --clone-clean` attempts only conservative clean candidates. It publishes a clone only when the remote branch tip matches the recorded commit. A rejected clone still has its original full backup. Clone-only does not restore other projects, ignored files or work outside repositories. Use the full snapshot for complete recovery.

### Restore Git and SSH access

Sign in to 1Password and configure the SSH agent if you use it. For private key files, check restrictive ownership and permissions on `~/.ssh`, config, and keys. Review key includes and known hosts, confirm GitHub's host key through a trusted channel, and test each alias and repository. Restore a private global configuration or use per-directory Git includes for separate identities. [GitHub SSH documentation](https://docs.github.com/en/authentication/connecting-to-github-with-ssh)

```sshconfig
Host github-work
  HostName github.com
  User git
  IdentityFile ~/.ssh/id_ed25519_work
  IdentitiesOnly yes
```

Use `ssh -G github-work` to inspect effective configuration, `ssh -T git@github-work` to confirm which account GitHub recognizes, and `git ls-remote origin` in each account's checkout. GitHub's successful SSH greeting can exit with status 1. Review `git config --show-origin --get user.email` inside a checkout for each identity. Keep personal and work tokens out of shell history and the provisioning checkout.

### Restore the local development stack

Homebrew provides baseline Ruby, Node and Python tools plus native libraries. Use existing project pins and runtime managers for the versions in `.ruby-version`, `.nvmrc`, `.python-version`, `.tool-versions` or the project README. Rebuild dependencies from lockfiles, rebuild Python virtual environments, and rebuild native gems against compatible arm64 libraries. Restore Rails master keys and credentials, Django environment and any local developer certificates from approved storage. Test Ruby-VIPS and relevant PDF/image operations in your applications. Bundler's old global `auto_install` setting can be restored from a reviewed Bundler configuration if needed.

Mise can coordinate project-local tool versions and read `.tool-versions`. Support for idiomatic version files such as `.ruby-version` depends on configuration. Adoption remains a separate decision. A trial in one project can confirm exact Ruby, Node and Python version selection and native installs before changing the provisioning setup. [Mise configuration](https://mise.jdx.dev/configuration.html)

**Choose PostgreSQL and PostGIS together.** The Brewfile defaults to PostgreSQL 18, a supported build target for the current Homebrew PostGIS formula. Compare the old audit to the target before restoring. Prefer restoring on the source major with a compatible extension build, then plan a major upgrade separately. For another major, update both the Brewfile and `POSTGRES_FORMULA`, and confirm that your PostGIS distribution provides the extension files for that exact server. If Homebrew PostGIS does not support the source major, use a compatible isolated distribution for a trial restore or rehearse a supported logical migration. Check available extensions with SQL on the actual target server. [Homebrew PostGIS formula](https://formulae.brew.sh/formula/postgis) · [PostgreSQL major upgrades](https://www.postgresql.org/docs/current/upgrading.html)

Use an empty destination cluster with a bootstrap superuser name that did not exist in the source. For a trial, initialize a dedicated empty data directory owned by your user, bind only to a private socket, and choose an unused port. This keeps the trial separate from any Homebrew or Postgres.app service. Prepare any custom tablespace paths and install all required extensions on the target before running the restore.

```sh
# Example. Select the target major and secure local directories.
pgtarget="$(brew --prefix postgresql@18)/bin"
trial="$(mktemp -d "$HOME/pg-restore.XXXXXX")"
mkdir -m 700 "$trial/socket"
"$pgtarget/initdb" -D "$trial/data" -U provision_restore_admin
"$pgtarget/pg_ctl" -D "$trial/data" -l "$trial/server.log" \
  -o "-c listen_addresses= -k '$trial/socket' -p 55432" -w start
"$pgtarget/psql" -X -h "$trial/socket" -p 55432 -U provision_restore_admin -d postgres \
  -c "SELECT name, default_version FROM pg_available_extensions WHERE name LIKE 'postgis%';"
"$pgtarget/psql" -X -v ON_ERROR_STOP=1 -h "$trial/socket" -p 55432 \
  -U provision_restore_admin -d postgres -f "$snapshot/payload/postgres/cluster.sql"
```

Supply a locale compatible with the source during `initdb` if needed. Review the restore output, then check role memberships, owners, privileges, extension versions, row counts and GIS queries in each restored database. Run `ANALYZE` and project smoke tests. Stop the trial using `"$pgtarget/pg_ctl" -D "$trial/data" -m fast -w stop`. Repeat against the chosen empty final local cluster once the trial succeeds. Treat a failed restore as partial and retry into a new empty test cluster. Avoid overlaying a data directory from another major or replaying a full dump into an existing populated cluster.

```sh
./install.sh development
# Start the Brewfile's local services after choosing the correct cluster.
./install.sh development --start-services
```

If PostgreSQL is managed by another local distribution, start only the needed services via their native commands. Import any durable Redis data with its own backup procedure if you use Redis beyond disposable caches. If using Homebrew runtimes interactively, add the appropriate `brew shellenv` line and any keg-only Ruby or PostgreSQL paths to reviewed shell config. Use the project manager's precedence in projects requiring pinned runtimes.

## 7. Verify and finish setup

```sh
./verify.sh --backup "$snapshot"
```

Pass the source backup while the new code tree and configuration are still fresh. Verification compares the Brewfile, expected configuration, runtime commands, PostgreSQL connection and extension availability, Redis and Memcached responses, Git identities, configured SSH aliases, and restored code contents. It checks captured role, database and extension names if the backup includes PostgreSQL inventory. Use the target socket and port variables for a trial restore. Exit status 0 means all automated checks passed, and 1 means at least one check or prerequisite failed. Address manual tasks printed by the verifier as well.

- Check 1Password vault access, recovery, browser integration and SSH agent.
- Reauthenticate the Apple Account, browsers, Google Drive, GitHub accounts, work SSO and VPN.
- Apply macOS privacy permissions as needed for development tools, Terminal, screen recording and accessibility.
- Activate Office, Dash, Kaleidoscope and other licensed software using the correct accounts.
- Re-enroll with IT, configure required device management and endpoint tools, and verify corporate certificates.
- Load reviewed background jobs, restore application-specific data, and test representative Rails and Django projects.

## 8. Manage changes between reinstalls

Commit only reviewed, portable files under `dotfiles/` and keep the desired package list in `Brewfile`. Store identities, SSH config and keys, tokens, private dotfile overrides, app data and inventory outside Git. To customize a machine, set `PROVISION_CONFIG` to an absolute path to a trusted local zsh file. It is loaded after `config`.

```zsh
MANAGED_PATHS+=(.config/example/settings.toml)
PRIVATE_PATHS+=("Library/Application Support/Example")
SSH_ALIASES=(github-personal github-work)
REQUIRED_EXTENSIONS=(postgis)
```

Run the audit and verification after changes. Keep Time Machine operating independently, refresh private backups before major changes, and occasionally perform a full test restore.
