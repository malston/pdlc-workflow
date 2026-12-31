"""Finds the settings files that need the guard entry, and judges the entry in each.

wf-check and `wf-init --install-guard` share it, so an entry wf-check fails is
never one wf-init calls good. Import it by the rule in pdlc_profile.IMPORT_RULE.
"""

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import pdlc_profile

PLUGIN = Path(__file__).resolve().parent.parent
GUARD_NAME = "protected_bash_guard.py"
# The start of the guard's refusal. Exit 2 without it is a guard that blocks
# for some other reason, such as a script python3 cannot open.
REFUSAL = "Refused: this command names a protected folder"
# The tools that run a shell command, which the guard checks. A guard entry must reach each.
GUARDED_TOOLS = ("Bash", "Monitor")
# Claude Code reads a matcher made only of these as exact tool names split on
# | or , (with optional whitespace); any other matcher is a JavaScript regular
# expression, which wf-check does not try to judge.
EXACT_MATCHER = re.compile(r"[A-Za-z0-9_\- ,|]*")
# The only keys a guard entry may have. Others, such as async, asyncRewake,
# if, args and shell, can stop the hook blocking or change how it runs.
HANDLER_KEYS = {"type", "command", "timeout", "statusMessage", "onFailure"}
TIMEOUT = 30  # seconds, or the entry's own timeout if shorter; a hook that times out does not block
# A value the template leaves for the owner to fill in, such as "<owner>": the
# whole string is one <...>. Text that only contains < or > is a real value.
PLACEHOLDER = re.compile(r"<[^<>]+>")


@dataclass(frozen=True)
class Unfound:
    """A kit whose settings.json could not be found."""

    kit: str  # which one, in words
    reason: str


@dataclass(frozen=True)
class SettingsFile:
    path: Path
    guards: list[dict]  # the guard hooks Claude Code runs for any of GUARDED_TOOLS
    left_out: list[str]  # the GUARDED_TOOLS that none of them covers
    problems: list[str]  # guard entries with a matcher that cannot be judged
    other_matchers: list[str]  # the matchers of guard entries that cover none of GUARDED_TOOLS
    env: dict[str, str]
    hooks_disabled: bool


def first_line(text):
    lines = text.strip().splitlines()
    return lines[0] if lines else ""


def read_regular(path):
    """path's bytes. OSError if it is not a regular file, since a FIFO would hang the read."""
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise OSError(f"{path} is not a regular file")
    return Path(path).read_bytes()


def canary_calls(entries):
    calls = []
    for entry in entries:
        if entry.needle is not None:
            calls.append(f"ls {entry.needle}")
        if entry.variable is not None:
            calls.append(f"echo ${entry.variable}")
    return list(dict.fromkeys(calls))


def kit_folders(profiles):
    """({kit: config folder}, [Unfound]) for the kits the profiles name, from `claude-kit kits`.

    Raises ProfileError when a profile cannot be read or its kit is not a name.
    """
    wanted = {}
    for profile in profiles:
        source = profile.workflow_file
        kit = pdlc_profile.load_workflow(profile).get("kit")
        if kit is None:
            continue
        if isinstance(kit, str) and PLACEHOLDER.fullmatch(kit):
            continue  # wf-check fails on it as a placeholder; looking it up would stop its other checks
        if not isinstance(kit, str) or not kit:
            raise pdlc_profile.ProfileError(f"{source}: kit must be a kit name, got {kit!r}")
        wanted.setdefault(kit, source)
    if not wanted:
        return {}, []
    names = ", ".join(wanted)

    def none_found(reason):
        return {}, [Unfound(f"kit {names}", reason)]

    claude_kit = shutil.which("claude-kit")
    if claude_kit is None:
        return none_found(f"claude-kit is not on PATH, so the settings of kit {names} cannot be found")
    try:
        result = subprocess.run(
            [claude_kit, "kits"], capture_output=True, text=True, errors="replace", timeout=TIMEOUT
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return none_found(f"cannot run `claude-kit kits`: {exc}")
    if result.returncode != 0:
        return none_found(f"`claude-kit kits` failed: {first_line(result.stderr)}")
    # One line per kit: name, config folder, extra args, aliases, tab-separated.
    listed = dict(line.split("\t")[:2] for line in result.stdout.splitlines() if "\t" in line)
    folders, unfound = {}, []
    for kit, source in wanted.items():
        if kit not in listed:
            unfound.append(Unfound(f"kit {kit}", f"kit {kit!r} (from {source}) is not listed by `claude-kit kits`"))
        elif not Path(listed[kit]).is_absolute():
            reason = f"`claude-kit kits` gives kit {kit!r} the folder {listed[kit]!r}, not an absolute path"
            unfound.append(Unfound(f"kit {kit}", reason))
        else:
            folders[kit] = Path(listed[kit])
    return folders, unfound


def default_files(profiles):
    """(settings files, [Unfound]): the user's settings.json and that of each kit the profiles name."""
    folders, unfound = kit_folders(profiles)
    return [folder / "settings.json" for folder in (pdlc_profile.pdlc_home(), *folders.values())], unfound


def distinct(files):
    """files without a second path to the same file."""
    seen = {}
    for path in files:
        seen.setdefault(os.path.realpath(path), path)
    return list(seen.values())


def covered_tools(matcher):
    """The GUARDED_TOOLS that this matcher names or takes in. ValueError when wf-check cannot tell."""
    if matcher is None or matcher in ("", "*"):
        return set(GUARDED_TOOLS)
    if not isinstance(matcher, str):
        raise ValueError(f"matcher {matcher!r} is not a string")
    if EXACT_MATCHER.fullmatch(matcher):
        return {name.strip() for name in re.split(r"[|,]", matcher)} & set(GUARDED_TOOLS)
    raise ValueError(
        f"matcher {matcher!r} is a regular expression, which Claude Code reads as JavaScript; "
        "use an exact matcher such as Bash|Monitor"
    )


def is_guard(hook):
    return (
        isinstance(hook, dict)
        and hook.get("type") == "command"
        and isinstance(hook.get("command"), str)
        and GUARD_NAME in hook["command"]
    )


def guard_hooks(settings):
    """The guards, left_out, problems and other_matchers of a SettingsFile, from a settings dict. ValueError on the wrong shape."""
    if not isinstance(settings, dict):
        raise ValueError("not a JSON object")
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError('"hooks" is not an object')
    groups = hooks.get("PreToolUse", [])
    if not isinstance(groups, list):
        raise ValueError('"hooks.PreToolUse" is not a list')
    found, covered, problems, other_matchers = [], set(), [], []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks", []), list):
            raise ValueError('a "hooks.PreToolUse" entry is not an object with a "hooks" list')
        guards = [hook for hook in group.get("hooks", []) if is_guard(hook)]
        if not guards:
            continue
        try:
            tools = covered_tools(group.get("matcher"))
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if tools:
            found.extend(guards)
            covered |= tools
        else:
            other_matchers.append(group["matcher"])
    return found, [tool for tool in GUARDED_TOOLS if tool not in covered], problems, other_matchers


def reject_constant(name):
    raise ValueError(f"{name} is not valid JSON; Claude Code skips a settings file it cannot parse, hooks and all")


def settings_env(settings):
    """A settings file's env block. Claude Code puts it in its own environment, which hooks inherit."""
    env = settings.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(value, str) for value in env.values()):
        raise ValueError('"env" must be an object of string values')
    return env


def expand(word, env):
    """word with $VAR, ${VAR} and a leading ~/ expanded from env over this process's own environment,
    as the hook's shell would; an unset variable is left as written."""
    merged = {**os.environ, **env}
    word = re.sub(r"\$(\w+)|\$\{(\w+)\}", lambda m: merged.get(m.group(1) or m.group(2), m.group(0)), word)
    if word == "~" or word.startswith("~/"):
        return Path(merged.get("HOME", "~") + word[1:])
    return Path(os.path.expanduser(word))  # ~user


def shell_word(path, env):
    """path as a word of a hook's command, starting with ~/ when it is in the home folder of a hook run with env.

    Only the rest is quoted: a shell does not expand a quoted ~/. Links are not followed. With no HOME,
    or one that is not a full path or is /, a full path stays as it is.
    """
    path = PurePosixPath(path)
    home = PurePosixPath({**os.environ, **env}.get("HOME", ""))
    if len(home.parts) > 1 and path.is_relative_to(home):
        # A .. in path can lead out of the home folder again.
        if PurePosixPath(os.path.normpath(path)).is_relative_to(os.path.normpath(home)):
            return "~/" + shlex.quote(str(path.relative_to(home)))
    return shlex.quote(str(path))


def called_guards(command, env):
    """Every guard file a command names, expanded with env, or [] if no word of it does."""
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    return [expand(w, env) for w in words if w.endswith(GUARD_NAME)]


def guard_mismatch(guard):
    """Why a guard file a command runs, with the lib/ it imports, is not the plugin's; None if it is."""
    if not guard.is_absolute():
        return f"{guard} is a relative path, which Claude Code would look up from the session's folder"
    try:
        base = guard.resolve().parent.parent  # the guard imports lib/ from beside its real path
    except (OSError, RuntimeError) as exc:
        return f"cannot resolve {guard}: {exc}"
    for folder, name in pdlc_profile.GUARD_FILES:
        copy, source = base / folder / name, PLUGIN / folder / name
        try:
            if read_regular(copy) != read_regular(source):
                return f"{copy} differs from {source}"
        except OSError as exc:
            return f"cannot compare {copy} with {source}: {exc}"
    return None


def time_limit(hook):
    return min(hook.get("timeout", TIMEOUT), TIMEOUT)


def run_hook(command, call, limit, env):
    """The result of a hook command given a Bash call, run as Claude Code runs it, or None if it timed out."""
    payload = json.dumps(
        {
            "session_id": "wf-check",
            "cwd": os.getcwd(),
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": call},
        }
    )
    try:
        return subprocess.run(
            ["/bin/sh", "-c", command],
            input=payload,
            capture_output=True,
            text=True,
            errors="replace",
            env={**os.environ, **env},
            timeout=limit,
        )
    except subprocess.TimeoutExpired:
        return None


def run_call(report, command, call, limit, env):
    result = run_hook(command, call, limit, env)
    if result is None:
        report.call("NOT BLOCKED", call, f" (timed out after {limit}s)")
    elif result.returncode == 2 and result.stderr.startswith(REFUSAL):
        report.call("blocked", call)
    elif result.returncode == 2:
        report.call("ERROR", call, f" exit 2 without the guard's refusal: {first_line(result.stderr)}")
    else:
        report.call("NOT BLOCKED", call, f" (exit {result.returncode})")


def harmless_call_problem(command, limit, env):
    """Why this guard command would stop a call that names no protected folder, or None."""
    result = run_hook(command, "true", limit, env)
    if result is not None and result.returncode == 0:
        return None
    why = f"timed out after {limit}s" if result is None else f"exit {result.returncode}: {first_line(result.stderr)}"
    return f"{command}: does not let a harmless call through ({why})"


def entry_problem(hook):
    """Why wf-check cannot run this guard entry the way Claude Code would, or None."""
    extra = sorted(set(hook) - HANDLER_KEYS)
    if extra:
        return (
            f"has {extra[0]!r}; a guard entry may have only {', '.join(sorted(HANDLER_KEYS))}, "
            "since keys such as async, if, args and shell can stop it blocking or change how it runs"
        )
    timeout = hook.get("timeout", TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        return f"timeout must be a positive number of seconds, got {timeout!r}"
    return None


def load_settings(path):
    """The SettingsFile at path. ValueError, saying why, if it cannot be read."""
    try:
        settings = json.loads(read_regular(path).decode("utf-8"), parse_constant=reject_constant)
        guards, left_out, problems, other_matchers = guard_hooks(settings)
        env = settings_env(settings)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    return SettingsFile(path, guards, left_out, problems, other_matchers, env, bool(settings.get("disableAllHooks")))


def check_guards(report, settings, calls, harmless=False, plugin_root=None, env=None, env_source=None):
    """Check a SettingsFile's guard entries, run with env (default: the file's own env block).

    Each canary in calls must be refused. With harmless, each entry must also let a harmless call through.

    report gets fail(text) for each problem, entry(text) for each entry it runs,
    and call(word, call, detail) for each canary, where word is "blocked" if it was.
    """
    path = settings.path
    if settings.hooks_disabled:
        report.fail(f"{path}: disableAllHooks is set, so Claude Code runs none of its hooks")
        return
    if env is None:
        env = settings.env
    for problem in settings.problems:
        report.fail(f"{path}: {problem}")
    if settings.left_out and not settings.problems:
        why = f"no PreToolUse guard entry for {' or '.join(settings.left_out)} (a command hook that names {GUARD_NAME})"
        if settings.left_out == ["Monitor"]:
            why += ". Claude Code before 2.1.314 does not run a Bash matcher for Monitor commands; use the matcher Bash|Monitor"
        report.fail(f"{path}: {why}")
    for hook in settings.guards:
        command = hook["command"]
        if plugin_root is not None:
            command = command.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin_root))
        if hook.get("onFailure") != "block":
            # Reported before entry_problem's early continue, so an entry with two problems shows both.
            # The entry still blocks when it runs, so its canaries run too.
            shown = json.dumps(hook["onFailure"]) if "onFailure" in hook else "missing"
            report.fail(
                f'{path}: {command}: onFailure is {shown}; set "onFailure": "block" '
                "so Claude Code blocks the call when the guard cannot start"
            )
        problem = entry_problem(hook)
        if problem is not None:
            report.fail(f"{path}: {command}: {problem}")
            continue
        report.entry(f"{path}: {command}" + (f" (with the env of {env_source})" if env_source else ""))
        guards = called_guards(command, env)
        mismatches = [guard_mismatch(guard) for guard in guards] if guards else [f"cannot find the {GUARD_NAME} it runs"]
        installed = shell_word(pdlc_profile.guard_install_dir() / "hooks" / GUARD_NAME, env)
        for mismatch in filter(None, mismatches):
            report.fail(f"{path}: {mismatch}; point the entry at {installed} (`wf-init --install-guard`)")
        for call in calls:
            run_call(report, command, call, time_limit(hook), env)
        problem = harmless_call_problem(command, time_limit(hook), env) if harmless else None
        if problem is not None:
            report.fail(f"{path}: {problem}")
