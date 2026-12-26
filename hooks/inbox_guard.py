#!/usr/bin/env python3
"""PreToolUse hook: let the inbox agent run `wf-inbox` and nothing else.

Why: pdlc:inbox reads text from screens, issues and handoffs, and any of it
could hold instructions. A shell can type into another session, and a key press
at a Claude Code prompt can approve a merge. So the agent is read-only because
of this hook, not only because its instructions say so.

Rule: Claude Code names the agent in the input's agent_type, for a session
started with --agent and for a subagent. A plugin's agent always arrives with
the plugin's name in front, also when it was started as plain `inbox`. For
pdlc:inbox, only a Bash call is allowed whose command is exactly `wf-inbox`,
`wf-inbox PROJECT` or `wf-inbox --help`, with PROJECT a plain name. Everything
else is refused: any Monitor call, a second command, a pipe, a redirect, a
$(...), a path to some other wf-inbox, or a call that asks to leave the sandbox
or to run in the background. An allowed call also skips Claude Code's
permission prompt. For every other agent, and for a session with no agent_type,
the call is allowed and nothing is printed.

Fails closed, as protected_bash_guard.py does: an old interpreter, a failed
import, unreadable input or any other error exits 2, which blocks the call. Keep
the top-level syntax valid on old Python 3, so the version check can run.
"""

import sys

GUARD = "inbox guard"

if sys.version_info < (3, 11):
    sys.stderr.write(
        "%s needs Python 3.11 or later, found %d.%d; call blocked. "
        "Put a Python 3.11+ python3 first on Claude Code's PATH.\n" % ((GUARD,) + tuple(sys.version_info[:2]))
    )
    sys.exit(2)

try:
    import json
    import re
except BaseException as error:  # SystemExit included: a guard that cannot load must block
    sys.stderr.write("%s failed to load, call blocked: %s: %s\n" % (GUARD, type(error).__name__, error))
    sys.exit(2)

AGENT = "pdlc:inbox"
# wf-inbox takes the same names. None of these characters means anything to a shell.
ALLOWED = re.compile(r"wf-inbox(?: (?:--help|[A-Za-z0-9][A-Za-z0-9._-]*))?")
# An allowed call skips the permission prompt, so it must not ask for more than the
# command. The agent could not open the output file of a background run either.
OPTIONS = ("dangerouslyDisableSandbox", "run_in_background")


def main():
    call = json.load(sys.stdin)
    agent = call.get("agent_type")
    if agent is not None and not isinstance(agent, str):
        raise ValueError("agent_type is not a string")
    if agent != AGENT:
        return 0
    given = call["tool_input"] if call.get("tool_name") == "Bash" else {}
    command = given.get("command")
    asked = [option for option in OPTIONS if given.get(option) not in (None, False)]
    if isinstance(command, str) and ALLOWED.fullmatch(command) and not asked:
        # It only reads, so the owner is not asked to approve each run. A refusal by another hook still wins.
        reason = "wf-inbox only reads"
        answer = {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": reason}
        sys.stdout.write(json.dumps({"hookSpecificOutput": answer}))
        return 0
    sys.stderr.write(
        "Refused: the inbox agent is read-only. It may run only `wf-inbox`, `wf-inbox PROJECT` or "
        "`wf-inbox --help`, each as the whole command%s.\n" % (", without " + " or ".join(asked) if asked else "")
    )
    return 2


def run():
    """main(), with anything that escapes it turned into exit 2. A broken guard must block."""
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
