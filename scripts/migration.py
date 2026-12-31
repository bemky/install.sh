#!/usr/bin/env python3
"""File snapshots, inventory reports, and conflict-safe migration."""

import argparse
import ctypes
import hashlib
import json
import os
import plistlib
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from inventory import (READ_ENV, display, git, postgres, postgres_env, postgres_inventory,
                       remote_url, repositories, run, walk, working_status)

HOME = Path.home().resolve()
FORMAT = 1


def fail(message):
    raise ValueError(message)


def relative(value):
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] == ".git":
        fail(f"Expected a relative path beneath its root: {display(value)}")
    return path


def exists(path):
    return os.path.lexists(path)


def beneath(path, parent):
    return path == parent or parent in path.parents


def digest(path):
    checksum = hashlib.sha256()
    size = 0
    # Open the actual regular file. A link substituted since lstat is an error.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            fail(f"Not a regular file: {display(path)}")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            checksum.update(block)
    return size, checksum.hexdigest()


def tree(root):
    """Build a content manifest without descending into symbolic links."""
    entries = {}

    def visit(path, name):
        info = path.lstat()
        if getattr(info, "st_flags", 0) & 0x40000000 or path.name.endswith(".icloud"):
            fail(f"Download the iCloud item before backing it up: {display(path)}")
        if stat.S_ISLNK(info.st_mode):
            target = os.readlink(path)
            encoded = os.fsencode(target)
            entries[name] = ["link", len(encoded), hashlib.sha256(encoded).hexdigest(), target]
        elif stat.S_ISDIR(info.st_mode):
            entries[name] = ["directory", stat.S_IMODE(info.st_mode)]
            for child in sorted(path.iterdir()):
                child_name = f"{name}/{child.name}" if name != "." else child.name
                visit(child, child_name)
        elif stat.S_ISREG(info.st_mode):
            size, checksum = digest(path)
            entries[name] = ["file", size, checksum, stat.S_IMODE(info.st_mode)]
        else:
            fail(f"Close the owning process or move the special file out of scope: {display(path)}")

    visit(root, ".")
    return entries


def copy_verified(source, target, expected=None):
    if expected is None:
        expected = tree(source)
    result = subprocess.run(["ditto", "--rsrc", "--extattr", "--acl", str(source), str(target)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if result.returncode or tree(target) != expected or tree(source) != expected:
        fail(f"Copy failed or the source changed during copying: {display(source)}")
    return expected


def publish(source, target):
    # macOS renamex_np with RENAME_EXCL gives an atomic install that cannot replace a path.
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    if rename(os.fsencode(source), os.fsencode(target), 4):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(target))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def verify_snapshot(path):
    if not path.is_dir() or path.is_symlink():
        fail(f"Backup directory is unavailable: {display(path)}")
    top = {item.name for item in path.iterdir()}
    if "manifest.json" not in top or (path / "manifest.json").is_symlink():
        fail("Backup manifest is missing or is a symlink")
    manifest = read_json(path / "manifest.json")
    if manifest["format"] != FORMAT or manifest["failures"]:
        fail("Backup is incomplete or uses an unsupported manifest format")
    if tree(path / "payload") != manifest["payload"]:
        fail("Backup payload differs from the recorded manifest")
    if "repositories_sha256" in manifest:
        inventory = path / "repositories.json"
        if inventory.is_symlink() or digest(inventory)[1] != manifest["repositories_sha256"]:
            fail("Repository inventory checksum does not match")
    print(f"Verified backup {display(path)}")
    return manifest


def source_roots(args):
    selected = (args.public if args.public is not None
                else [*args.managed, *args.private, args.code, *args.include])
    roots = []
    for path in sorted(set(map(relative, selected)), key=lambda item: (len(item.parts), item)):
        if not any(beneath(path, root) for root in roots):
            roots.append(path)
    return roots


def is_cloud(path):
    cloud = HOME / "Library" / "CloudStorage"
    icloud = HOME / "Library" / "Mobile Documents"
    return beneath(path, cloud) or beneath(path, icloud) or any(
        beneath(path, folder.resolve()) for folder in (cloud, icloud) if folder.exists())


def backup(args):
    if args.check:
        if args.dry_run or args.destination or args.include or args.public or args.postgres_dumps or args.dump_postgres:
            fail("--verify checks an existing backup and takes no creation options")
        verify_snapshot(args.check)
        return 0
    if not args.destination and os.environ.get("BACKUP_DESTINATION"):
        args.destination = Path(os.environ["BACKUP_DESTINATION"])
    if not args.destination:
        fail("Specify --destination /Volumes/EncryptedDisk/Migration")
    if args.public and (args.include or args.postgres_dumps or args.dump_postgres):
        fail("--public accepts only explicitly reviewed paths and cannot include private data options")
    dest = args.destination.resolve()
    if beneath(dest, args.root.resolve()) or any(
            exists(item / ".git") for item in (dest, *dest.parents)):
        fail("Choose a backup destination outside the provisioning checkout")
    if is_cloud(dest) and args.public is None:
        fail("Use an encrypted local/external volume for private backups, or --public PATH for reviewed files")
    roots = source_roots(args)
    if args.public is not None:
        private = list(map(relative, [args.code, *args.private]))
        for path in roots:
            source = HOME / path
            if any(beneath(path, hidden) or beneath(hidden, path) for hidden in private) or (
                    exists(source) and source != source.resolve()):
                fail(f"Public backups cannot include private paths or redirected sources: {display(path)}")
    if args.postgres_dumps and args.dump_postgres:
        fail("Choose --dump-postgres or --postgres-dumps")
    sources = [(HOME / path, Path("home") / path) for path in roots]
    if args.postgres_dumps:
        source = args.postgres_dumps.resolve()
        if not source.is_dir() or not (source / "cluster.sql").is_file():
            fail("--postgres-dumps requires a directory containing cluster.sql")
        sources.append((source, Path("postgres")))
    for source, _ in sources:
        if beneath(dest, source.resolve()):
            fail(f"Backup destination is inside source {display(source)}")
    ready = []
    failures = []
    missing = []
    for source, name in sources:
        try:
            source.lstat()
        except FileNotFoundError:
            missing.append(str(source))
            print(f"Missing {display(source)}")
        except OSError as error:
            failures.append(f"Cannot access {display(source)}: {error.strerror}")
            print(f"ERROR {failures[-1]}", file=sys.stderr)
        else:
            ready.append((source, name))
            print(f"Copy {display(source)}")
    if args.dry_run:
        if args.dump_postgres:
            print("Would dump the selected local PostgreSQL cluster and inventory.")
        print(f"Dry run. Destination {display(dest)}")
        return 1 if failures else 0

    private_directory(dest)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    partial = Path(tempfile.mkdtemp(prefix=f".partial-{stamp}-", dir=dest))
    payload = partial / "payload"
    payload.mkdir()
    links = {}
    for source, name in ready:
        try:
            resolved = source.resolve(strict=True)
            if source != resolved:
                links[name.as_posix()] = str(resolved)
            target = payload / name
            target.parent.mkdir(parents=True, exist_ok=True)
            expected = tree(resolved)
            if args.public is not None and any(entry[0] == "link" for entry in expected.values()):
                fail("Public backup sources cannot contain symbolic links")
            copy_verified(resolved, target, expected)
        except (OSError, ValueError, RuntimeError) as error:
            failures.append(f"{display(source)}: {error}")
    if args.dump_postgres:
        try:
            dump_postgres(args, payload / "postgres")
        except (OSError, ValueError) as error:
            failures.append(str(error))
    manifest = dict(format=FORMAT, created=stamp, missing=missing, failures=failures,
                    roots=[str(name) for _, name in sources], dereferenced=links,
                    code=args.code if args.public is None else None, payload={})
    if args.public is None:
        code_copy = payload / "home" / args.code
        # Inventory the source since copied worktrees can still point back to their original Git paths.
        repos = repositories(HOME / args.code, failures.append)
        for repo in repos:
            if repo["dependencies"] or repo["errors"]:
                print(f"REVIEW Git inventory or external storage for {display(repo['path'])}")
        write_json(partial / "repositories.json", repos)
        manifest["repositories_sha256"] = digest(partial / "repositories.json")[1]
        if code_copy.is_dir() and not (HOME / args.code).exists():
            failures.append("Code directory disappeared during backup")
    if not failures:
        manifest["payload"] = tree(payload)
        if not manifest["payload"].keys() - {"."}:
            failures.append("No source files were copied")
    write_json(partial / "manifest.json", manifest)
    if failures:
        for error in failures:
            print(f"ERROR {error}", file=sys.stderr)
        fail(f"Backup is incomplete. Inspect {display(partial)} and rerun")
    verify_snapshot(partial)
    snapshot = dest / partial.name.removeprefix(".partial-")
    publish(partial, snapshot)
    print(f"Backup ready at {display(snapshot)}")
    return 0


class Report:
    def __init__(self):
        self.lines = []
        self.level = 0

    def add(self, severity, message):
        self.lines.append(f"[{severity}] {message}")
        self.level = max(self.level, {"INFO": 0, "REVIEW": 1, "HIGH": 2}[severity])

    def emit(self, path):
        body = "\n".join(self.lines) + "\n"
        if path:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(body)
            print(f"Report written to {display(path)}")
        else:
            print(body, end="")


def brew_command(args, *options):
    return run(args.brew, *options, timeout=120) if args.brew else None


def postgres_tools(args):
    configured = os.environ.get("MIGRATION_PGBIN")
    if configured:
        return Path(configured).expanduser().resolve()
    prefix = brew_command(args, "--prefix", args.postgres_formula)
    return Path(prefix.strip()) / "bin" if prefix else None


def use_postgres_tools(args):
    tools = postgres_tools(args)
    if tools and (tools / "psql").is_file():
        READ_ENV["PATH"] = os.pathsep.join([str(tools), READ_ENV.get("PATH", "")])


def dump_postgres(args, target):
    use_postgres_tools(args)
    env = postgres_env()
    before = postgres_inventory()
    if env is None or before is None or any(item is None for item in before["extensions"].values()):
        fail("Cannot inventory the selected local PostgreSQL cluster. Check socket, port, client and permissions.")
    target.mkdir()
    dump = target / "cluster.sql"
    with dump.open("xb") as stream:
        result = subprocess.run(["pg_dumpall", "--no-password", "--database=dbname=postgres"],
                                env=env, stdout=stream, stderr=subprocess.DEVNULL, check=False)
    if result.returncode or dump.stat().st_size == 0 or postgres_inventory() != before:
        fail("PostgreSQL dump failed or inventory changed. Check client major, role privileges, free space and concurrent changes.")
    write_json(target / "inventory.json", before)


def brew_inventory(args, report):
    brewfile = str(args.root / "Brewfile")
    if not args.brew:
        report.add("REVIEW", "Homebrew unavailable. Package inventory could not be collected.")
        return set()
    app_paths = set()
    for label, kind, command in (
            ("formula", "--formula", ("list", "--formula", "--versions")),
            ("cask", "--cask", ("list", "--cask", "--versions")),
            ("App Store", "--mas", ("bundle", "dump", "--mas", "--file=-"))):
        expected = brew_command(args, "bundle", "list", "--file", brewfile, kind)
        installed = brew_command(args, *command)
        if expected is None or installed is None:
            report.add("REVIEW", f"Could not compare {label} inventory with Brewfile.")
            continue
        if label == "App Store":
            planned = set(re.findall(r'^mas ["\'][^"\']+["\']\s*,\s*id:\s*(\d+)',
                                     Path(brewfile).read_text(encoding="utf-8"), re.MULTILINE))
            entries = re.findall(r'^mas "([^"]+)", id: (\d+)', installed, re.MULTILINE)
            for name, identifier in entries:
                report.add("INFO" if identifier in planned else "REVIEW",
                           f"Installed App Store app {display(name)} ({identifier})")
            continue
        planned = set(expected.splitlines())
        for line in installed.splitlines():
            name = line.split(maxsplit=1)[0]
            report.add("INFO" if name in planned else "REVIEW",
                       f"Installed {label} {display(line)}" +
                       ("" if name in planned else " is outside Brewfile"))
        if label == "cask":
            # Installed cask metadata identifies app names accurately, even when tokens differ.
            prefix = brew_command(args, "--caskroom")
            if prefix:
                for item in Path(prefix.strip()).glob("*/.metadata/*/*/Casks/*.json"):
                    try:
                        data = read_json(item)
                        for artifact in data.get("artifacts", []):
                            for app in artifact.get("app", []):
                                if isinstance(app, str):
                                    app_paths.add(Path(app).name)
                                elif isinstance(app, dict) and "target" in app:
                                    app_paths.add(Path(app["target"]).name)
                    except (OSError, ValueError):
                        report.add("REVIEW", f"Could not read cask metadata {display(item)}")
    return app_paths


def audit(args):
    report = Report()
    report.add("INFO", f"Pre-wipe audit for {display(HOME)}")
    manifest = None
    if args.backup:
        try:
            manifest = verify_snapshot(args.backup)
        except (ValueError, OSError, KeyError, TypeError) as error:
            report.add("HIGH", f"Backup verification failed. {error}")
    else:
        report.add("HIGH", "No backup selected. Run audit again with --backup SNAPSHOT.")
    payload = manifest["payload"] if manifest else {}

    def covered(item):
        if not beneath(item, HOME):
            return False
        key = str(Path("home") / item.relative_to(HOME))
        return key in payload

    def location(item, label, risk="REVIEW"):
        report.add("INFO" if covered(item) else risk, f"{label} {display(item)}")

    recorded_roots = (relative(Path(key).relative_to("home")) for key in
                      (manifest["roots"] if manifest else []) if key.startswith("home/"))
    for rel in sorted(set(source_roots(args)) | set(recorded_roots)):
        item = HOME / rel
        if exists(item):
            location(item, "Configured migration path", "HIGH")
            if covered(item):
                try:
                    prefix = str(Path("home") / rel)
                    previous = {key[len(prefix) + 1:] if key != prefix else ".": value
                                for key, value in payload.items()
                                if key == prefix or key.startswith(prefix + "/")}
                    if tree(item.resolve(strict=True)) != previous:
                        report.add("HIGH", f"Backup is older than current contents at {display(item)}")
                except (OSError, ValueError, RuntimeError) as error:
                    report.add("HIGH", str(error))
        else:
            report.add("REVIEW", f"Configured migration path is missing {display(item)}")

    cask_apps = brew_inventory(args, report)
    application_ids = set()
    for folder in (Path("/Applications"), HOME / "Applications"):
        if not folder.is_dir():
            continue
        for directory, subdirs, _ in walk(folder, lambda error: report.add("REVIEW", error)):
            for name in list(subdirs):
                if not name.endswith(".app"):
                    continue
                subdirs.remove(name)
                item = Path(directory) / name
                try:
                    with (item / "Contents/Info.plist").open("rb") as stream:
                        identifier = plistlib.load(stream).get("CFBundleIdentifier")
                        if identifier:
                            application_ids.add(identifier)
                except (OSError, ValueError, plistlib.InvalidFileException):
                    pass
                if name not in cask_apps:
                    source = "App Store receipt" if (item / "Contents/_MASReceipt/receipt").exists() else "review source"
                    report.add("REVIEW", f"Application outside recorded Homebrew casks ({source}) {display(item)}")

    for item in sorted(HOME.iterdir()):
        if item.is_symlink():
            report.add("REVIEW", f"Symlink {display(item)} -> {display(os.readlink(item))}")
        if item.name.startswith(".") and item.name not in {".DS_Store", ".Trash", ".CFUserTextEncoding"}:
            if not any(item == HOME / path for path in source_roots(args)):
                location(item, "Unmanaged home dotfile or directory")
    ssh = HOME / ".ssh"
    if ssh.is_dir():
        for directory, dirs, files in walk(ssh, lambda error: report.add("HIGH", error)):
            for name in dirs + files:
                location(Path(directory) / name, "SSH key or configuration path", "HIGH")
    else:
        report.add("REVIEW", "No ~/.ssh directory. Check hardware-backed or managed SSH keys.")
    for item in (HOME / ".gitconfig", HOME / ".config/git/config", HOME / ".gitconfig.local"):
        if exists(item):
            location(item, "Git configuration", "HIGH")
    for key in ("user.name", "user.email", "user.signingkey", "include.path"):
        found = git(HOME, "config", "--global", "--get-all", key)
        report.add("INFO" if found else "REVIEW", f"Global Git {key} {'present' if found else 'missing'}")
    includes = git(HOME, "config", "--global", "--includes", "--null",
                   "--get-regexp", r"^include(if\..*)?\.path$")
    for record in (includes or "").split("\0"):
        if "\n" in record:
            _, value = record.split("\n", 1)
            report.add("REVIEW", f"Git include requiring path and backup review {display(value)}")

    code = HOME / args.code
    for repo in repositories(code, lambda error: report.add("HIGH", error)):
        path = code / repo["path"]
        local = (repo["changes"] or repo["ignored"] or repo["stashes"] or repo["special_refs"]
                 or repo["detached_unpublished"] or repo["bare"] or not repo["branch"]
                 or not repo["remotes"] or any(not branch["upstream"] or branch["tracking"] == "[gone]"
                    or branch["unpublished"] or branch["ahead"] for branch in repo["branches"]))
        report.add("HIGH" if repo["errors"] or repo["dependencies"] or (local and not covered(path))
                   else "REVIEW" if local else "INFO",
                   f"Repository {display(path)} ({display(repo['branch'] or 'detached, unborn, or bare')})")
        if not repo["remotes"]:
            report.add("REVIEW", "  No configured remote")
        for name, urls in repo["remotes"].items():
            report.add("INFO", f"  Remote {display(name)} {json.dumps(urls, ensure_ascii=True)}")
        for branch in repo["branches"]:
            risk = bool(not branch["upstream"] or branch["tracking"] == "[gone]"
                        or branch["unpublished"] or branch["ahead"])
            report.add("REVIEW" if risk else "INFO",
                       f"  {display(branch['ref'])} upstream {display(branch['upstream'] or 'missing')} "
                       f"{branch['tracking']} ({len(branch['ahead'])} ahead, "
                       f"{len(branch['unpublished'])} absent from cached remotes)")
        for field, label in (("changes", "Working tree"), ("stashes", "Stash"),
                             ("special_refs", "Additional ref"), ("dependencies", "Storage dependency"),
                             ("errors", "Inventory check failed")):
            for item in repo[field]:
                report.add("HIGH" if field in {"dependencies", "errors"} else "REVIEW",
                           f"  {label} {display(item)}")
        if repo["ignored"] or repo["detached_unpublished"] or repo["shallow"]:
            report.add("REVIEW", f"  {len(repo['ignored'])} ignored paths, "
                       f"{len(repo['detached_unpublished'])} unpublished detached HEAD commits, "
                       f"shallow clone {'yes' if repo['shallow'] else 'no'}")
    for root in [code, *[HOME / path for path in source_roots(args) if path != relative(args.code)]]:
        if root.is_symlink() and root.parent != HOME:
            report.add("REVIEW", f"Symlink {display(root)} -> {display(os.readlink(root))}")
        if not root.is_dir():
            continue
        for path, dirs, files in walk(root.resolve(), lambda error: report.add("HIGH", error)):
            for name in dirs + files:
                item = Path(path) / name
                if item.is_symlink():
                    target = os.readlink(item)
                    try:
                        independent = (beneath(item.resolve(strict=True), root.resolve())
                                       and not os.path.isabs(target))
                    except (OSError, RuntimeError):
                        independent = False
                    if (root != code or not independent) and not beneath(item, root.resolve() / ".git"):
                        report.add("REVIEW" if independent else "HIGH",
                                   f"Symlink {display(item)} -> {display(target)}")
                if name.startswith(".env") or name.endswith((".key", ".pem", ".crt", ".p12", ".pfx", ".cer")) \
                        or name in {"credentials.yml.enc", "master.key", ".devcontainer", ".tool-versions",
                                    ".ruby-version", ".nvmrc", ".node-version", ".python-version", "mise.toml"} \
                        or (name.endswith(".yml.enc") and item.parent.name == "credentials"):
                    location(root / item.relative_to(root.resolve()), "Credentials, certificate or tooling path")
            if ".git" in dirs:
                dirs.remove(".git")
        if root == code and root.is_symlink():
            report.add("REVIEW", f"Code root data copied separately from link {display(root)}")

    use_postgres_tools(args)
    try:
        pg = postgres_inventory()
    except (ValueError, KeyError):
        pg = None
    if pg:
        report.add("INFO", f"PostgreSQL {json.dumps(pg, ensure_ascii=True)}")
        if any(values is None for values in pg["extensions"].values()):
            report.add("HIGH", "One or more databases could not be inspected for extensions.")
        if "postgres/cluster.sql" not in payload:
            report.add("HIGH", "PostgreSQL is reachable and no cluster dump is in the selected backup.")
        elif "postgres/inventory.json" in payload:
            if read_json(args.backup / "payload/postgres/inventory.json") != pg:
                report.add("HIGH", "PostgreSQL inventory differs from the selected dump. Recheck the cluster and redump.")
        else:
            report.add("REVIEW", "Confirm the manually supplied PostgreSQL dump matches this cluster and is current.")
    else:
        report.add("REVIEW", "PostgreSQL unavailable via the configured local socket. Check all clusters and ports.")
    for base in (Path("/opt/homebrew/var"), Path("/usr/local/var"), HOME / "Library/Application Support/Postgres"):
        for item in sorted(base.glob("postgres*")) + sorted(base.glob("var-*")):
            report.add("REVIEW" if "postgres/cluster.sql" in payload else "HIGH",
                       f"Review cluster and logical dump coverage {display(item)}")

    for label, command, names in (
            ("Ruby", ("ruby", "--version"), False), ("Node", ("node", "--version"), False),
            ("Python", ("python3", "--version"), False), ("Ruby gems", ("gem", "list", "--local"), True),
            ("npm global packages", ("npm", "ls", "-g", "--depth=0", "--json"), True),
            ("Python packages", ("python3", "-m", "pip", "list", "--format=freeze",
                                 "--disable-pip-version-check"), True)):
        output = run(*command)
        if output is None:
            report.add("REVIEW", f"{label} unavailable in the current environment.")
        elif names:
            if label == "npm global packages":
                try:
                    packages = sorted(json.loads(output).get("dependencies", {}))
                except (ValueError, AttributeError):
                    packages = []
            else:
                packages = [line for line in output.splitlines()
                            if re.fullmatch(r"[A-Za-z0-9_.-]+(?:==[A-Za-z0-9_.!+-]+| \([A-Za-z0-9., !+_-]+\))", line)]
            report.add("INFO", f"{label} {json.dumps(packages, ensure_ascii=True)}")
        else:
            report.add("INFO", f"{label} {display(output.strip())}")
    for name in (".rbenv", ".rvm", ".asdf", ".nvm", ".pyenv", ".local/share/mise", ".local/share/mkcert",
                 ".config/mise", "Library/Keychains", "Library/Application Support/mkcert",
                 "Library/Application Support/TextMate", "Library/Preferences/com.macromates.TextMate.plist",
                 "Library/Preferences/com.apple.Terminal.plist", "Library/Preferences/com.apple.dock.plist"):
        item = HOME / name
        if exists(item):
            location(item, "Local tooling, keychain, or application preferences")
    for identifier in sorted(application_ids):
        for prefix, suffix in (("Library/Preferences", ".plist"), ("Library/Containers", ""),
                               ("Library/Application Support", "")):
            item = HOME / prefix / (identifier + suffix)
            if exists(item):
                location(item, "Application data or preferences")
    certificates = run("security", "find-certificate", "-a", "-p")
    if certificates is not None:
        report.add("REVIEW", f"Searchable Keychains contain {certificates.count('-----BEGIN CERTIFICATE-----')} "
                   "certificates. Review private keys and trust settings in Keychain Access.")
    jobs = run("launchctl", "list")
    if jobs is not None:
        for line in jobs.splitlines()[1:]:
            columns = line.split(maxsplit=2)
            if len(columns) == 3 and not columns[2].startswith("com.apple."):
                report.add("REVIEW", f"Loaded background job {display(columns[2])}")
    for folder in (HOME / "Library/LaunchAgents", Path("/Library/LaunchAgents"), Path("/Library/LaunchDaemons")):
        for item in sorted(folder.glob("*.plist")):
            location(item, "Background job")
    service_output = brew_command(args, "services", "list", "--json")
    if service_output:
        try:
            for service in json.loads(service_output):
                report.add("REVIEW", f"Homebrew background service {display(service.get('name'))} "
                           f"status {display(service.get('status'))}")
        except (ValueError, AttributeError):
            report.add("REVIEW", "Could not interpret Homebrew service inventory.")
    crontab = shutil.which("crontab")
    if crontab:
        try:
            result = subprocess.run([crontab, "-l"], capture_output=True, text=True,
                                    errors="replace", timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            report.add("REVIEW", "User crontab could not be read.")
        else:
            if result.returncode == 0:
                jobs = sum(bool(line.strip()) and not line.lstrip().startswith("#")
                           for line in result.stdout.splitlines())
                report.add("REVIEW" if jobs else "INFO", f"User crontab contains {jobs} active lines.")
            elif "no crontab" not in result.stderr.lower():
                report.add("REVIEW", "User crontab could not be read.")
    report.add("REVIEW", "Review login items, Keychain trust, app licensing, iCloud downloads, work enrollment, and independent Time Machine coverage.")
    report.emit(args.report)
    return 2 if report.level == 2 else 0


def target_path(path):
    rel = relative(path)
    target = HOME / rel
    for parent in target.parents:
        if parent == HOME:
            break
        if parent.is_symlink() or (exists(parent) and not parent.is_dir()):
            fail(f"Resolve the existing parent path before restoring {display(parent)}")
    return target


def differences(expected, actual, *, limit=20):
    paths = sorted(key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key))
    for key in paths[:limit]:
        change = "new" if key not in actual else "existing only" if key not in expected else "different"
        print(f"  {change}: {display(key)}")
    if len(paths) > limit:
        print(f"  {len(paths) - limit} more differences")


def restore_item(source, target, dry_run):
    if source.is_symlink():
        # Stored nested links travel as part of a tree. Managed top-level sources must be explicit.
        fail(f"Review the top-level source symlink before restoring {display(source)}")
    expected = tree(source)
    if exists(target):
        actual = tree(target)
        if expected == actual:
            print(f"Already matches {display(target)}")
            return True
        print(f"CONFLICT {display(target)}. Incoming copy is at {display(source)}")
        differences(expected, actual)
        if target.is_symlink():
            print(f"  existing link -> {display(os.readlink(target))}")
        return False
    print(f"{'Would restore' if dry_run else 'Restoring'} {display(target)} from {display(source)}")
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".provision-", dir=target.parent) as folder:
            temporary = Path(folder) / "incoming"
            copy_verified(source, temporary, expected)
            publish(temporary, target)
    return True


def config_source(args, rel):
    if args.backup:
        source = args.backup / "payload/home" / rel
        if exists(source):
            if not beneath(source.resolve(), (args.backup / "payload/home").resolve()):
                fail(f"Requested path resolves outside the backup payload: {display(source)}")
            return source
    source = args.root / "dotfiles" / rel
    # Reviewed sources must live in the repository, even with a symlinked ancestor.
    if exists(source):
        if not beneath(source.resolve(), (args.root / "dotfiles").resolve()):
            fail(f"Reviewed configuration resolves outside dotfiles: {display(source)}")
        return source
    return None


def dotfiles(args):
    if args.backup:
        verify_snapshot(args.backup)
    paths = args.path or args.managed
    ok = True
    for path in paths:
        rel = relative(path)
        source = config_source(args, rel)
        if source is None:
            print(f"MANUAL No reviewed source or backup entry for {display(path)}")
            continue
        try:
            ok = restore_item(source, target_path(rel), args.dry_run) and ok
        except (OSError, ValueError, RuntimeError) as error:
            print(f"ERROR {error}", file=sys.stderr)
            ok = False
    return 0 if ok else 2


def clone_matches(repo, target):
    head = git(target, "rev-parse", "--verify", "HEAD")
    branch = git(target, "symbolic-ref", "--quiet", "--short", "HEAD")
    origin = git(target, "config", "--local", "--get", "remote.origin.url")
    dirty = working_status(target)
    return (head == repo["head"] + "\n" and branch == repo["branch"] + "\n"
            and origin == repo["clone_url"] + "\n" and dirty == "")


def clone_repository(repo, target, dry_run):
    url = repo["clone_url"]
    if not url or not repo["head"]:
        return False
    if remote_url(url) != url or url.startswith(("http:", "git:")):
        fail("Inventory contains an unsupported clone URL")
    if exists(target):
        if not target.is_symlink() and clone_matches(repo, target):
            print(f"Already cloned {display(target)}")
            return True
        print(f"CONFLICT {display(target)} already exists. Use the full backup or review it manually.")
        return False
    print(f"{'Would clone' if dry_run else 'Cloning'} {display(target)} from {display(url)}")
    if dry_run:
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".provision-", dir=target.parent) as directory:
        clone = Path(directory) / "clone"
        # Scope transport protocols and publish only when the remote still has the expected tip.
        result = subprocess.run(["git", "-c", "protocol.allow=never", "-c", "protocol.ssh.allow=always",
                                 "-c", "protocol.https.allow=always", "clone", "--branch", repo["branch"],
                                 "--", url, str(clone)], env=READ_ENV, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, check=False)
        if result.returncode or not clone_matches(repo, clone):
            print(f"ERROR Could not clone the recorded branch and tip for {display(target)}. Use its full backup.")
            return False
        publish(clone, target)
    return True


def restore_repositories(args):
    if not args.backup:
        if args.clone_clean:
            fail("--clone-clean requires --backup SNAPSHOT")
        print("MANUAL Supply --backup SNAPSHOT to restore the code directory.")
        return 0
    manifest = verify_snapshot(args.backup)
    if not manifest["code"]:
        fail("This backup does not contain a private repository inventory")
    source = args.backup / "payload/home" / relative(manifest["code"])
    target = target_path(args.code)
    if not source.is_dir() or source.is_symlink():
        fail("Code directory is missing from the backup")
    repos = read_json(args.backup / "repositories.json")
    if args.clone_clean:
        ok = True
        for repo in repos:
            if not repo["clone_url"]:
                print(f"Use the full backup for {display(repo['path'])}")
                continue
            location = relative(args.code) if repo["path"] == "." else relative(args.code) / relative(repo["path"])
            ok = clone_repository(repo, target_path(location), args.dry_run) and ok
        return 0 if ok else 2
    for repo in repos:
        if repo["dependencies"] or repo["errors"]:
            print(f"MANUAL Review the Git storage and inventory for {display(repo['path'])} before using it.")
    if target.is_symlink() or not target.is_dir() or exists(source / ".git"):
        ok = restore_item(source, target, args.dry_run)
    else:
        # An existing code root may contain other projects. Install missing peers individually.
        ok = True
        for child in sorted(source.iterdir()):
            if child.is_symlink():
                existing = target / child.name
                if existing.is_symlink() and os.readlink(child) == os.readlink(existing):
                    continue
                print(f"MANUAL Review and restore top-level code symlink {display(existing)}")
                ok = False
            else:
                ok = restore_item(child, target / child.name, args.dry_run) and ok
    return 0 if ok and not any(repo["dependencies"] or repo["errors"] for repo in repos) else 2


def verify(args):
    issues = []

    def check(ok, label):
        print(f"{'OK' if ok else 'FAIL'} {label}")
        if not ok:
            issues.append(label)

    manifest = verify_snapshot(args.backup) if args.backup else None
    bundle = brew_command(args, "bundle", "check", "--no-upgrade", "--file", str(args.root / "Brewfile"))
    check(bundle is not None, "Homebrew Bundle requirements. Run the applications stage for missing packages.")
    for rel in map(relative, args.managed):
        target = target_path(rel)
        source = config_source(args, rel)
        if source is None:
            check(False, f"Expected configuration source for {display(rel)}. Provide a reviewed copy or backup.")
        else:
            check(exists(target) and tree(target) == tree(source), f"Managed configuration {display(rel)}")

    use_postgres_tools(args)
    prefixes = []
    ruby_bin = brew_command(args, "--prefix", "ruby")
    if ruby_bin:
        prefixes.append(str(Path(ruby_bin.strip()) / "bin"))
    env_path = READ_ENV.get("PATH", "")
    READ_ENV["PATH"] = os.pathsep.join([env_path, *prefixes])
    for command in (("ruby", "--version"), ("bundle", "--version"), ("node", "--version"),
                    ("python3", "--version"), ("vips", "--version")):
        check(bool(run(*command)), f"Runtime or tool {command[0]}")
    server = postgres("SHOW server_version")
    check(bool(server), "PostgreSQL accepts queries at the configured local endpoint")
    major = re.fullmatch(r"postgresql@(\d+)", args.postgres_formula)
    if server and major:
        check(server.split(".", 1)[0] == major[1],
              f"PostgreSQL major {major[1]} matches server {display(server.strip())}")
    if args.extensions:
        output = postgres("SELECT name FROM pg_available_extensions") or ""
        for extension in args.extensions:
            check(extension in output.splitlines(), f"PostgreSQL extension {extension} available")
    if args.backup and "postgres/cluster.sql" in manifest["payload"]:
        metadata_path = args.backup / "payload/postgres/inventory.json"
        if metadata_path.is_file():
            original = read_json(metadata_path)
            current = postgres_inventory()
            if current is None:
                check(False, "PostgreSQL database inventory")
            else:
                if "roles" in original:
                    check(set(original["roles"]) <= set(current.get("roles", [])),
                          "Restored PostgreSQL roles")
                original_extensions = original["extensions"]
                for database, extensions in original_extensions.items():
                    live = current["extensions"].get(database)
                    check(live is not None and extensions is not None and
                          {name for name, _ in extensions} <= {name for name, _ in live},
                          f"Restored database and extensions {display(database)}")
                    if live is not None and extensions is not None:
                        for name, old_version in extensions:
                            target_version = dict(live).get(name)
                            if target_version and target_version != old_version:
                                print(f"REVIEW {display(database)} extension {display(name)} "
                                      f"changed from {display(old_version)} to {display(target_version)}")
        else:
            print("MANUAL Compare restored database names, roles and extensions with the source audit.")
    check(run("redis-cli", "-h", "127.0.0.1", "ping", timeout=5) == "PONG\n", "Redis responds to PING")
    try:
        with socket.create_connection(("127.0.0.1", 11211), timeout=3) as connection:
            connection.sendall(b"version\r\n")
            with connection.makefile("rb") as stream:
                memcached = stream.readline(256).startswith(b"VERSION ")
    except OSError:
        memcached = False
    check(memcached, "Memcached responds to a version request")

    for key in ("user.name", "user.email"):
        check(bool((git(HOME, "config", "--global", "--includes", "--get", key) or "").strip()),
              f"Global Git identity {key}")
    check((HOME / ".ssh/config").is_file(), "SSH configuration file")
    for alias in args.ssh_alias:
        config = run("ssh", "-G", alias) if re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", alias) else None
        values = config.splitlines() if config else []
        hostname = next((line.split(" ", 1)[1] for line in values if line.startswith("hostname ")), alias)
        check(hostname != alias and bool(values), f"SSH Host alias {display(alias)} resolves in ssh -G")
    if not args.ssh_alias:
        print("MANUAL Set SSH_ALIASES in your private config to verify each account alias.")

    if manifest and manifest["code"]:
        source = args.backup / "payload/home" / relative(manifest["code"])
        target = target_path(args.code)
        if source.is_dir() and target.is_dir() and not target.is_symlink():
            expected, actual = tree(source), tree(target)
            repos = read_json(args.backup / "repositories.json")
            cloned_roots = set()
            for repo in repos:
                if repo["dependencies"] or repo["errors"]:
                    check(False, f"Manual Git storage review needed for {display(repo['path'])}")
                if repo["clone_url"] and clone_matches(repo, target / repo["path"]):
                    # Git preserves tracked contents and the executable bit, not full POSIX modes.
                    clone_path = Path(".") if repo["path"] == "." else relative(repo["path"])
                    cloned_roots.add(clone_path)
                    key = (clone_path / ".git").as_posix()
                    for entries in (expected, actual):
                        for name in list(entries):
                            if name == key or name.startswith(key + "/"):
                                del entries[name]
            pending = {}
            for name, value in expected.items():
                observed = actual.get(name)
                if observed is not None and value[0] == observed[0] == "directory":
                    continue
                if (observed is not None and value[0] == observed[0] == "file"
                        and any(beneath(Path(name), clone) for clone in cloned_roots)
                        and value[:3] == observed[:3]
                        and bool(value[3] & stat.S_IXUSR) == bool(observed[3] & stat.S_IXUSR)):
                    continue
                if observed != value:
                    pending[name] = value
            check(not pending, "Code backup paths and contents are present")
            if pending:
                differences(pending, {name: actual[name] for name in pending if name in actual})
        else:
            check(False, "Code directory exists in the backup and at its restore location")
    else:
        check(False, "Repository restore requires a private --backup SNAPSHOT for comparison.")
    print("MANUAL Confirm GitHub sign-in per SSH alias, project-specific runtime versions, Rails/Django "
          "smoke tests, database contents, 1Password, license activation, macOS privacy and work enrollment.")
    return 1 if issues else 0


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--code", default="code")
    cli.add_argument("--postgres-formula", required=True)
    cli.add_argument("--managed", action="append", default=[])
    cli.add_argument("--private", action="append", default=[])
    cli.add_argument("--ssh-alias", action="append", default=[])
    cli.add_argument("--extension", action="append", default=[], dest="extensions")
    cli.add_argument("--brew")
    stages = cli.add_subparsers(required=True)
    stage = stages.add_parser("backup")
    stage.set_defaults(action=backup)
    stage.add_argument("--destination", type=Path)
    stage.add_argument("--verify", dest="check", type=Path)
    stage.add_argument("--dry-run", action="store_true")
    stage.add_argument("--include", action="append", default=[], metavar="HOME_RELATIVE_PATH")
    stage.add_argument("--public", action="append", metavar="REVIEWED_HOME_RELATIVE_PATH")
    stage.add_argument("--postgres-dumps", type=Path)
    stage.add_argument("--dump-postgres", action="store_true")
    for name, action in (("audit", audit), ("verify", verify), ("dotfiles", dotfiles),
                         ("repositories", restore_repositories)):
        stage = stages.add_parser(name)
        stage.set_defaults(action=action, public=None, include=[])
        stage.add_argument("--backup", type=Path)
        if name == "audit":
            stage.add_argument("--report", type=Path)
        if name == "dotfiles":
            stage.add_argument("--path", action="append", metavar="HOME_RELATIVE_PATH")
        if name in {"dotfiles", "repositories"}:
            stage.add_argument("--dry-run", action="store_true")
        if name == "repositories":
            stage.add_argument("--clone-clean", action="store_true")
    return cli


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        relative(args.code)
        return args.action(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
