"""Read-only migration inventory. Reports contain paths and should stay private."""

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

READ_ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
                HOMEBREW_NO_AUTO_UPDATE="1", GIT_NO_LAZY_FETCH="1", PGCONNECT_TIMEOUT="3")
for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"):
    READ_ENV.pop(key, None)


def run(*args, timeout=30, env=None):
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env or READ_ENV, timeout=timeout, check=False)
        return result.stdout.decode("utf-8", "surrogateescape") if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def git(path, *args):
    return run("git", "--no-optional-locks", "-C", str(path), "-c", "core.fsmonitor=false",
               "-c", "core.untrackedCache=false", *args)


def working_status(path):
    # git status can otherwise invoke repository-defined clean filters while comparing files.
    keys = git(path, "config", "--null", "--name-only", "--get-regexp", r"^filter\..*\.(clean|process|required)$")
    options = []
    for key in sorted(set((keys or "").split("\0")) - {""}):
        value = "false" if key.endswith(".required") else ""
        options.extend(("-c", f"{key}={value}"))
    return git(path, *options, "status", "--porcelain=v1", "-z", "--untracked-files=all",
               "--ignore-submodules=dirty")


def display(value):
    return json.dumps(str(value), ensure_ascii=True)


def remote_url(raw):
    """Use a conservative network URL subset with no HTTP userinfo, query or fragment."""
    if "://" in raw:
        try:
            url = urlsplit(raw)
            if url.scheme not in {"ssh", "https", "http", "git"} or not url.hostname:
                return None
            host = url.hostname
            if not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
                return None
            if ":" in host:
                host = f"[{host}]"
            if url.port:
                host += f":{url.port}"
            if url.scheme == "ssh" and raw.split("://", 1)[1].split("/", 1)[0].startswith("git@"):
                host = "git@" + host
            if re.fullmatch(r"/[A-Za-z0-9_./~+%-]+", url.path):
                return f"{url.scheme}://{host}{url.path}"
        except ValueError:
            pass
    elif re.fullmatch(r"(?:git@)?[A-Za-z0-9_.-]+:[A-Za-z0-9_./~+%-]+", raw):
        return raw
    return None


def walk(root, on_error, *, follow_links=False):
    def error(exc):
        on_error(f"Cannot read {display(exc.filename)}")

    yield from os.walk(root, onerror=error, followlinks=follow_links)


def repositories(root, on_error):
    results = []
    root = root.resolve()
    if not root.exists():
        return results
    for path, directories, files in walk(root, on_error):
        directory = Path(path)
        if ".git" in directories:
            directories.remove(".git")
        elif ".git" not in files:
            # A bare repository has no working tree.
            if {"HEAD", "config"}.issubset(files) and "objects" in directories:
                if git(directory, "rev-parse", "--is-bare-repository") == "true\n":
                    results.append(repository(directory, root, bare=True))
                    directories[:] = []
            continue
        results.append(repository(directory, root))
    return sorted(results, key=lambda repo: repo["path"])


def repository(path, root, bare=False):
    rel = path.relative_to(root).as_posix()
    errors = []

    def read(label, *args):
        value = git(path, *args)
        if value is None:
            errors.append(label)
            return ""
        return value

    head = git(path, "rev-parse", "--verify", "HEAD")
    branch = git(path, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = branch.rstrip("\n") if branch else None
    remotes = {}
    clone_url = None
    for name in read("remote names", "remote").splitlines():
        # Read configured URLs, including all fetch and push mappings.
        urls = {}
        for key in ("url", "pushurl"):
            raw = git(path, "config", "--null", "--get-all", f"remote.{name}.{key}") or ""
            urls[key] = [remote_url(item) or "[local or unsupported URL withheld]"
                         for item in raw.split("\0") if item]
            if name == "origin" and key == "url" and raw.count("\0") == 1:
                configured = raw[:-1]
                candidate = remote_url(configured)
                # Sanitized values are for display. Clone only exact, credential-free URLs.
                if candidate == configured and not candidate.startswith(("http:", "git:")):
                    clone_url = candidate
        remotes[name] = urls
    status = "" if bare else working_status(path)
    if status is None:
        errors.append("working tree status")
    changes = (status or "").split("\0")[:-1]
    ignored = [] if bare else read("ignored paths", "ls-files", "-z", "--others", "--ignored",
                                   "--exclude-standard", "--directory").split("\0")[:-1]
    stashes = read("stashes", "stash", "list", "--format=%gd:%H").splitlines()
    branches = []
    for line in read("branches", "for-each-ref",
                     "--format=%(refname)%09%(objectname)%09%(upstream)%09%(upstream:track)",
                     "refs/heads").splitlines():
        ref, commit, upstream, tracking = line.split("\t")
        unpublished = read("unpublished commits", "rev-list", ref, "--not", "--remotes").splitlines()
        ahead = (read("upstream comparison", "rev-list", f"{upstream}..{ref}").splitlines()
                 if upstream and tracking != "[gone]" else [])
        branches.append(dict(ref=ref, commit=commit, upstream=upstream, tracking=tracking,
                             unpublished=unpublished, ahead=ahead))
    special_refs = read("other refs", "for-each-ref", "--format=%(refname)", "refs").splitlines()
    special_refs = [ref for ref in special_refs
                    if not ref.startswith(("refs/heads/", "refs/remotes/"))]
    dependencies = []
    for arg in ("--git-dir", "--git-common-dir", "--git-path"):
        args = (arg, "objects/info/alternates") if arg == "--git-path" else (arg,)
        pointer = read("Git storage paths", "rev-parse", "--path-format=absolute", *args).rstrip("\n")
        if not pointer:
            continue
        target = Path(pointer)
        if arg == "--git-path" and not target.is_file():
            continue
        if arg == "--git-path" or (target.resolve() != root and root not in target.resolve().parents):
            dependencies.append(str(target))
    git_marker = path / ".git"
    if git_marker.is_file():
        try:
            with git_marker.open("rb") as stream:
                if stream.read(9) == b"gitdir: /":
                    dependencies.append(str(git_marker))
        except OSError:
            errors.append("Git pointer file")
    head = head.rstrip("\n") if head else None
    detached_unpublished = (read("detached HEAD commits", "rev-list", head, "--not", "--remotes").splitlines()
                            if not branch and head else [])
    shallow = read("shallow repository status", "rev-parse", "--is-shallow-repository") == "true\n"
    for key in ("core.worktree", "lfs.storage", "extensions.partialClone"):
        if git(path, "config", "--local", "--get", key):
            dependencies.append(f"Git config {key} requires review")
    has_submodules = not bare and ((path / ".gitmodules").exists() or
                                  any(line.startswith("160000 ") for line in
                                      read("index entries", "ls-files", "--stage").splitlines()))
    clean = bool(head and branch and len(branches) == 1 and len(remotes) == 1 and clone_url
                 and branches[0]["upstream"] == f"refs/remotes/origin/{branch}"
                 and not branches[0]["unpublished"] and not branches[0]["tracking"]
                 and not changes and not ignored and not stashes and not special_refs
                 and not dependencies and not errors and not bare and not has_submodules and not shallow
                 and not remotes["origin"]["pushurl"])
    return dict(path=rel, head=head, branch=branch, remotes=remotes, changes=changes,
                untracked=[entry[3:] for entry in changes if entry.startswith("?? ")],
                ignored=ignored, stashes=stashes, branches=branches, special_refs=special_refs,
                dependencies=sorted(set(dependencies)), errors=errors, bare=bare, shallow=shallow,
                detached_unpublished=detached_unpublished,
                clone_url=clone_url if clean else None)


def postgres_env():
    # Use an explicit local socket/port by default. Ignore libpq service and database overrides.
    env = dict(READ_ENV)
    for key in ("PGSERVICE", "PGSERVICEFILE", "PGDATABASE", "PGHOSTADDR", "PGOPTIONS"):
        env.pop(key, None)
    host = os.environ.get("MIGRATION_PGHOST", "/tmp")
    if not host.startswith("/") and host not in {"localhost", "127.0.0.1", "::1"}:
        return None
    env.update(PGHOST=host, PGPORT=os.environ.get("MIGRATION_PGPORT", "5432"))
    return env


def postgres(query, database="postgres"):
    env = postgres_env()
    if env is None:
        return None
    # libpq expands connection strings passed as database names. Quote the literal value.
    name = database.replace("\\", "\\\\").replace("'", "\\'")
    return run("psql", "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1",
               "-d", f"dbname='{name}'", "-c", query, env=env)


def postgres_inventory():
    result = postgres("SELECT json_build_object('version', current_setting('server_version'),"
                      "'databases', coalesce((SELECT json_agg(datname ORDER BY datname) "
                      "FROM pg_database WHERE datallowconn), '[]'::json),"
                      "'role_count', (SELECT count(*) FROM pg_roles),"
                      "'roles', coalesce((SELECT json_agg(rolname ORDER BY rolname) FROM pg_roles "
                      "WHERE rolname !~ '^pg_'), '[]'::json))")
    if result is None:
        return None
    metadata = json.loads(result)
    metadata["extensions"] = {}
    for database in metadata["databases"]:
        output = postgres("SELECT coalesce(json_agg(json_build_array(extname, extversion) "
                          "ORDER BY extname), '[]'::json) FROM pg_extension", database)
        metadata["extensions"][database] = json.loads(output) if output is not None else None
    return metadata
