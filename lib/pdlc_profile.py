"""Finds a session's pdlc profile and reads the registry and profiles.

This is the one place that reads and writes the registry (profiles.toml)
and reads each profile's workflow.toml. Hooks and bin/ scripts import it
with IMPORT_RULE, which works in both the plugin layout and the installed
guard layout (~/.claude/hooks/pdlc/hooks/ beside ~/.claude/hooks/pdlc/lib/).

The registry lists profile folders and the folder roots each one covers:

    [[profile]]
    path = "~/code/agents/project"
    roots = ["~/code/product", "~/code/agents"]

Every error is a ProfileError whose message names the file and the fix.
The Bash guard treats any ProfileError as a reason to block.

Named pdlc_profile, not profile, because the standard library has a
`profile` module: once anything imports cProfile, `import profile` returns
that module and never this one.
"""

import contextlib
import os
import re
import stat
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_REGISTRY = "~/.config/pdlc/profiles.toml"
DEFAULT_HOME = "~/.claude"
# The files `wf-init --install-guard` copies, by (folder, name), in the plugin
# and under guard_install_dir() alike.
GUARD_FILES = (("hooks", "protected_bash_guard.py"), ("lib", "pdlc_profile.py"))
# print_rules.py prints a profile's rules file into context, unless it is over
# RULES_LIMIT characters (Claude Code caps hook output at 10,000); wf-check
# fails on the same limit.
RULES_FILE = "workflow-rules.md"
RULES_LIMIT = 9000

# Callers paste this at the top, before `import pdlc_profile`.
IMPORT_RULE = (
    "import os, sys\n"
    "sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), '..', 'lib'))\n"
    "import pdlc_profile\n"
)

VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
PROFILE_KEYS = {"path", "roots"}
PROTECTED_KEYS = {"needle", "variable", "message"}
# The keys SPEC.md lists. An unknown one is an error, so a misspelled
# [[protected]] cannot load with nothing protected.
WORKFLOW_KEYS = {
    "owner",
    "product_repo",
    "spec_files",
    "state_dir",
    "decision_log",
    "kit",
    "session_prefix",
    "commands",
    "owner_only",
    "no_session",
    "protected",
}


class ProfileError(Exception):
    """A registry or profile problem; the message names the file and the fix."""


@dataclass(frozen=True)
class Profile:
    path: Path
    roots: tuple[Path, ...]

    @property
    def workflow_file(self) -> Path:
        return self.path / "workflow.toml"


@dataclass(frozen=True)
class Protected:
    needle: str | None
    variable: str | None
    message: str
    source: Path


def registry_path() -> Path:
    """The registry file: $PDLC_REGISTRY, else ~/.config/pdlc/profiles.toml.

    Not resolved, so a dangling symlink stays visible to load_registry.
    """
    return _expand(os.environ.get("PDLC_REGISTRY") or DEFAULT_REGISTRY, "PDLC_REGISTRY")


def pdlc_home() -> Path:
    """The user's Claude Code folder: $PDLC_HOME, else ~/.claude.

    Its settings.json holds the user-level guard entry.
    """
    return _expand(os.environ.get("PDLC_HOME") or DEFAULT_HOME, "PDLC_HOME")


def guard_install_dir() -> Path:
    """Where `wf-init --install-guard` puts GUARD_FILES."""
    return pdlc_home() / "hooks" / "pdlc"


def _read_toml(path: Path) -> dict:
    try:
        # A FIFO or device would hang the read, and a hook that times out
        # lets the call run.
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise ProfileError(f"cannot read {path}: not a regular file")
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfileError(f"cannot read {path}: {exc}") from exc
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        # The parser message carries the line and column.
        raise ProfileError(f"cannot parse {path}: {exc}") from exc


def _expand(value, where: str) -> Path:
    """value with ~ expanded; must be absolute. `where` names it in errors."""
    if not isinstance(value, str):
        raise ProfileError(f"{where} must be a string, got {value!r}")
    try:
        path = Path(value).expanduser()
    except RuntimeError as exc:  # an unknown ~user
        raise ProfileError(f"{where}: cannot expand {value!r}: {exc}") from exc
    if not path.is_absolute():
        raise ProfileError(f"{where} must be an absolute path or start with ~, got {value!r}")
    return path


def _resolved(value, where: str) -> Path:
    path = _expand(value, where)
    try:
        return path.resolve()
    # ValueError: a NUL in the path; RuntimeError: a symlink loop on 3.11.
    except (OSError, RuntimeError, ValueError) as exc:
        raise ProfileError(f"{where}: cannot resolve {value!r}: {exc}") from exc


def read_registry(path: Path | None = None) -> list[dict]:
    """The registry's [[profile]] tables as written, for wf-init to edit.

    Checks the shape (keys, a path, a non-empty roots list) but resolves
    nothing and does not look for the folders, so an entry whose profile
    folder is gone can still be removed. Nothing at the path means [].
    """
    registry = registry_path() if path is None else Path(path)
    try:
        os.lstat(registry)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise ProfileError(f"cannot read {registry}: {exc}") from exc
    data = _read_toml(registry)
    extra = set(data) - {"profile"}
    if extra:
        raise ProfileError(f"{registry}: unknown key {sorted(extra)[0]!r}; expected [[profile]] tables")
    entries = data.get("profile", [])
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ProfileError(f"{registry}: `profile` must be [[profile]] tables")
    for number, entry in enumerate(entries, 1):
        where = f"profile {number}"
        extra = set(entry) - PROFILE_KEYS
        if extra:
            raise ProfileError(f"{registry}: {where} has unknown key {sorted(extra)[0]!r}")
        if "path" not in entry:
            raise ProfileError(f"{registry}: {where} has no path")
        if not isinstance(entry["path"], str):
            raise ProfileError(f"{registry}: {where} path must be a string, got {entry['path']!r}")
        roots = entry.get("roots")
        if not isinstance(roots, list) or not roots:
            raise ProfileError(f"{registry}: {where} needs a non-empty roots list")
        for root in roots:
            if not isinstance(root, str):
                raise ProfileError(f"{registry}: {where} root must be a string, got {root!r}")
    return entries


def toml_string(value: str) -> str:
    """value as a TOML basic string, quotes included."""
    out = []
    for char in value:
        if char in '"\\':
            out.append("\\" + char)
        elif ord(char) < 0x20 or ord(char) == 0x7F:  # TOML forbids raw control characters
            out.append("\\u%04x" % ord(char))
        else:
            out.append(char)
    return '"' + "".join(out) + '"'


def write_registry(entries: list[dict], path: Path | None = None) -> Path:
    """Replace the registry with these {"path", "roots"} entries; return its path.

    The new file is written beside the old one and moved into place, so the
    guard never reads a half-written registry. A symlinked registry is
    written through to its target. Comments in the old file are not kept.
    """
    registry = registry_path() if path is None else Path(path)
    text = "# pdlc profile registry, written by wf-init. See README.md.\n"
    for entry in entries:
        text += "\n[[profile]]\n"
        text += f"path = {toml_string(entry['path'])}\n"
        text += "roots = [" + ", ".join(toml_string(r) for r in entry["roots"]) + "]\n"
    temp = None
    try:
        target = registry.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as handle:
            temp = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())  # an empty registry after a crash would protect nothing
        os.replace(temp, target)
    except (OSError, RuntimeError, UnicodeEncodeError) as exc:
        if temp is not None and os.path.exists(temp):
            os.unlink(temp)
        raise ProfileError(f"cannot write {registry}: {exc}") from exc
    return registry


@contextlib.contextmanager
def registry_lock(path: Path | None = None):
    """Hold an exclusive lock for a read-change-write of the registry.

    Two wf-init runs that each read, change and write the registry would
    otherwise lose one run's entry, and a lost protected profile lets its
    folder through the guard. The lock file sits beside the registry's
    target and stays there. Readers need no lock: writes are atomic.
    """
    import fcntl  # POSIX only, and only wf-init needs it, so the guard never imports it

    registry = registry_path() if path is None else Path(path)
    try:
        target = registry.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = open(target.with_name(target.name + ".lock"), "a")
    except (OSError, RuntimeError) as exc:
        raise ProfileError(f"cannot lock {registry}: {exc}") from exc
    with handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def load_registry(path: Path | None = None) -> list[Profile]:
    """Every registered profile. Nothing at the registry path means no profiles.

    Raises ProfileError on anything else that cannot be read or parsed (a
    dangling symlink, a folder it cannot look in), an entry that is not a
    profile table, or a profile folder that is missing.
    """
    registry = registry_path() if path is None else Path(path)
    profiles = []
    for number, entry in enumerate(read_registry(registry), 1):
        where = f"profile {number}"
        folder = _resolved(entry["path"], f"{registry}: {where} path")
        resolved = tuple(_resolved(r, f"{registry}: {where} root") for r in entry["roots"])
        if not folder.exists():
            raise ProfileError(
                f"profile folder {folder} is missing (listed in {registry}). "
                f"Restore {folder}, or run `wf-init --remove {folder}` from a plain terminal to unregister it."
            )
        if not folder.is_dir():
            raise ProfileError(
                f"profile path {folder} is not a folder (listed in {registry}). "
                f"Fix the entry, or run `wf-init --remove {folder}` from a plain terminal."
            )
        profiles.append(Profile(folder, resolved))
    return profiles


def _longest_match(folder: Path, profiles: list[Profile]) -> Profile | None:
    best, best_len = None, -1
    for profile in profiles:
        for root in profile.roots:
            if folder.is_relative_to(root) and len(root.parts) > best_len:
                best, best_len = profile, len(root.parts)
    return best


def _main_checkout(folder: Path) -> Path | None:
    # GIT_DIR and friends would make git describe some other repo.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        result = subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            env=env,
        )
    except OSError:  # no git on PATH: treat the folder as outside any worktree
        return None
    if result.returncode != 0:
        return None
    common = Path(result.stdout.strip()).resolve()
    return common.parent if common.name == ".git" else None


def find_profile(folder, profiles: list[Profile]) -> Profile | None:
    """The profile for a folder, or None.

    The longest registered root that contains the folder wins (on a tie,
    the first listed). Otherwise, inside a git worktree, the main checkout
    is matched the same way. The folder must be absolute or start with ~;
    one that cannot be resolved raises ProfileError.
    """
    if isinstance(folder, os.PathLike):
        folder = os.fspath(folder)
    folder = _resolved(folder, "folder")
    match = _longest_match(folder, profiles)
    if match is None and profiles:
        main = _main_checkout(folder)
        if main is not None:
            match = _longest_match(main, profiles)
    return match


def load_workflow(profile: Profile) -> dict:
    """The profile's workflow.toml as a dict. Raises ProfileError."""
    workflow = _read_toml(profile.workflow_file)
    extra = set(workflow) - WORKFLOW_KEYS
    if extra:
        raise ProfileError(
            f"{profile.workflow_file}: unknown key {sorted(extra)[0]!r}; expected one of {', '.join(sorted(WORKFLOW_KEYS))}"
        )
    return workflow


def _protected(entry, source: Path, number: int) -> Protected:
    where = f"{source}: protected entry {number}"
    if not isinstance(entry, dict):
        raise ProfileError(f"{where} must be a [[protected]] table")
    extra = set(entry) - PROTECTED_KEYS
    if extra:
        raise ProfileError(f"{where} has unknown key {sorted(extra)[0]!r}; expected needle, variable, message")
    needle, variable = entry.get("needle"), entry.get("variable")
    message = entry.get("message", "")
    if needle is None and variable is None:
        raise ProfileError(f"{where} needs a needle or a variable")
    # The guard looks for the needle in a command's text, and a path is written in
    # many ways there. The message must not show where the folder is.
    if isinstance(needle, str) and ("/" in needle or needle.strip().startswith("~")):
        raise ProfileError(f"{where}: needle must be the folder's name, not its path: no / in it and no ~ at the start")
    if needle is not None and (
        not isinstance(needle, str) or not needle or needle != needle.strip() or not needle.isprintable()
    ):
        raise ProfileError(f"{where}: needle must be non-empty, unpadded, visible text, got {needle!r}")
    if variable is not None and (not isinstance(variable, str) or not VARIABLE_NAME.fullmatch(variable)):
        raise ProfileError(f"{where}: variable must be a shell variable name, got {variable!r}")
    if not isinstance(message, str):
        raise ProfileError(f"{where}: message must be a string")
    return Protected(needle, variable, message, source)


def protected_entries(profiles: list[Profile]) -> list[Protected]:
    """Every [[protected]] entry across all the given profiles, in order."""
    entries = []
    for profile in profiles:
        workflow = load_workflow(profile)
        listed = workflow.get("protected", [])
        if not isinstance(listed, list):
            raise ProfileError(f"{profile.workflow_file}: `protected` must be [[protected]] tables")
        entries.extend(_protected(e, profile.workflow_file, n) for n, e in enumerate(listed, 1))
    return entries
