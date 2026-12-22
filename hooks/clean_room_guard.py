#!/usr/bin/env python3
"""PreToolUse hook for a clean-room session: keeps it inside its staging folder.

Why: some work must be done by a session that has seen only a chosen set of
files (for example, a first draft written from one spec section and its
inputs, never the answers). `wf-stage` copies just those files into a staging
folder and installs this hook there, in the folder's own .claude/settings.json.
It refuses any tool call that would read or write outside the folder, so the
session cannot open the rest of the project by accident.

Rules (an allow list: a tool not named here is refused):
- Read, Glob, Grep: every path must resolve inside the staging folder.
- Write, Edit: only the files given with --writable (paths relative to the
  folder), at least one. A --writable file outside the folder, this script,
  anything under .claude/ but outside .claude/skills/, a CLAUDE.md or
  CLAUDE.local.md file, or a top-level .mcp.json blocks every call, since
  the session could then change its own guard or reach outside the folder.
- WebFetch, WebSearch, TodoWrite: allowed.
- Everything else is refused with "<tool> is not available in the clean-room
  session": Bash (a shell can read anything), NotebookEdit, Skill, Agent and
  Task (they bring in context or sessions the hook cannot see), every mcp__
  tool, and any tool added to Claude Code later.

Fails closed. Claude Code blocks only on exit 2; any other non-zero exit lets
the call run. So an old interpreter, a failed import, bad arguments, bad input
and any other error all exit 2 with a message. Keep the top-level syntax valid
on old Python 3, so the version check below can run.

Usage (in the staging folder's .claude/settings.json):
    python3 .claude/hooks/clean_room_guard.py --root <staging folder> --writable <relpath> [--writable ...]
"""

import sys

GUARD = "clean-room guard"

if sys.version_info < (3, 11):
    sys.stderr.write(
        "%s needs Python 3.11 or later, found %d.%d; call blocked. "
        "Point the hook command at a Python 3.11+ interpreter.\n" % ((GUARD,) + tuple(sys.version_info[:2]))
    )
    sys.exit(2)

try:
    import argparse
    import json
    import re
    from pathlib import Path
except BaseException as error:  # SystemExit included: a guard that cannot load must block
    sys.stderr.write("%s failed to load, call blocked: %s: %s\n" % (GUARD, type(error).__name__, error))
    sys.exit(2)

READ_TOOLS = {"Read": ("file_path",), "Glob": ("path", "pattern"), "Grep": ("path",)}
WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path"}
ALLOWED_TOOLS = set(READ_TOOLS) | set(WRITE_TOOLS) | {"WebFetch", "WebSearch", "TodoWrite"}
# Glob pattern characters; a backslash escapes the next one, which can turn
# "\.." into a real "..".
WILDCARDS = "*?[{\\"
# A brace group holding a / can name a folder outside, as in {/etc,x}; one
# holding .. is caught as a climb below.
ESCAPING_BRACES = re.compile(r"\{[^}]*/")


def _resolve(value, cwd):
    path = Path(value).expanduser()  # TypeError, so a block, if value is not a string
    if not path.is_absolute():
        path = cwd / path
    return path.resolve()


def _inside(path, root):
    return path == root or root in path.parents


def _glob_base(pattern):
    """The fixed part of a glob that could leave the folder, or None if it stays put.

    "/" means the pattern could reach anywhere, so it is refused.
    """
    if ESCAPING_BRACES.search(pattern):
        return "/"
    parts = Path(pattern).parts
    climbs = [".." in part for part in parts]  # also "\.." and "x..y", to be safe
    if not (pattern.startswith(("/", "~")) or any(climbs)):
        return None
    fixed = []
    for index, part in enumerate(parts):
        if any(ch in part for ch in WILDCARDS):
            if any(climbs[index:]):
                return "/"  # a .. after a wildcard can climb out from wherever the wildcard matched
            break
        fixed.append(part)
    return str(Path(*fixed)) if fixed else "/"


def refusal(tool, tool_input, cwd, root, writable):
    """Why this tool call is refused, or None if it is allowed.

    writable maps each resolved writable file to the name it was given as.
    """
    if tool not in ALLOWED_TOOLS:
        return f"{tool} is not available in the clean-room session"
    if tool in WRITE_TOOLS:
        target = _resolve(tool_input.get(WRITE_TOOLS[tool], ""), cwd)
        if target not in writable:
            return f"{tool} may only change {', '.join(writable.values())}"
        return None
    for field in READ_TOOLS.get(tool, ()):
        value = tool_input.get(field)
        if field == "path" and not value:
            value = "."  # Glob and Grep search the session's folder when no path is given
        if not value:
            continue
        base = cwd
        if field == "pattern":
            value = _glob_base(value)
            if value is None:
                continue
            if tool_input.get("path"):  # Glob applies a relative pattern from its path
                base = _resolve(tool_input["path"], cwd)
        if not _inside(_resolve(value, base), root):
            return f"{tool} on a path outside the staging folder is not allowed"
    return None


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="clean_room_guard.py", description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, help="the staging folder")
    parser.add_argument(
        "--writable",
        action="append",
        required=True,
        metavar="RELPATH",
        help="a file the session may write, relative to --root (repeatable, at least one)",
    )
    return parser.parse_args(argv)


def _fold(path):
    """The path in lower case. macOS and Windows filesystems ignore case, so
    .claude/Settings.json there is the real settings file."""
    return Path(str(path).casefold())


def writable_problem(path, root):
    """Why a --writable file must not be written, or None. Claude Code reads
    .claude/ as configuration (settings, hooks, agents that can add hooks), so
    only .claude/skills/ may be written there; CLAUDE.md files can import
    files from outside the folder, and .mcp.json starts servers."""
    if root not in path.parents:
        return f"is outside {root}"
    path = _fold(path)
    config = _fold((root / ".claude").resolve())
    if path == _fold(Path(__file__).resolve()):
        return "is the guard itself, so the session could rewrite its own guard"
    if (path == config or config in path.parents) and (config / "skills") not in path.parents:
        return "is Claude Code configuration (only .claude/skills/ may be written), so the session could change its own guard"
    if path.name in ("claude.md", "claude.local.md"):
        return "is a CLAUDE.md file, which can import files from outside the folder"
    if path == _fold(root) / ".mcp.json":
        return "is the MCP config, which starts MCP servers outside the guard"
    return None


def main():
    args = parse_args(sys.argv[1:])
    root = Path(args.root).expanduser().resolve()
    writable = {}
    for name in args.writable:
        path = (root / Path(name).expanduser()).resolve()
        problem = writable_problem(path, root)
        if problem is not None:
            print(f"{GUARD}: --writable {name} {problem}; every call is blocked until the hook command is fixed", file=sys.stderr)
            return 2
        writable[path] = name
    call = json.load(sys.stdin)
    # AttributeError, so a block, if the input or tool_input is not an object.
    tool_input = call.get("tool_input")
    if tool_input is None:
        tool_input = {}
    cwd = Path(call.get("cwd") or root)
    reason = refusal(call["tool_name"], tool_input, cwd, root, writable)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


def run():
    """main(), with anything that escapes it turned into exit 2: bad arguments
    (argparse exits 2 itself), bad input, and any other error. A broken guard
    must block."""
    try:
        return main()
    except BaseException as error:
        try:
            sys.stderr.write("%s failed, call blocked: %s: %s\n" % (GUARD, type(error).__name__, error))
        except BaseException:
            pass
        return 2


if __name__ == "__main__":
    sys.exit(run())
