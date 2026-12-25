"""Tests for hooks/inbox_guard.py, which limits the inbox agent to wf-inbox.

It runs for every Bash and Monitor call in every session that has the plugin, so
these cover both sides: what the inbox agent may not do, and that nobody else
notices the guard.
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "hooks" / "inbox_guard.py"
REFUSED = "Refused: the inbox agent is read-only."


def call(command, agent="pdlc:inbox", tool="Bash", options={}, **more):
    return json.dumps({"tool_name": tool, "tool_input": {"command": command, **options}, "agent_type": agent, **more})


class InboxGuardTest(unittest.TestCase):
    """Runs the guard as Claude Code does: JSON on stdin, exit code and stderr out."""

    def run_guard(self, payload, guard=GUARD, args=()):
        return subprocess.run([sys.executable, *args, str(guard)], input=payload, capture_output=True, text=True)

    def assert_blocked(self, result, *texts):
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for text in texts:
            self.assertIn(text, result.stderr)

    def assert_silent(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    # The inbox agent

    def test_the_inbox_agent_may_run_wf_inbox(self):
        for command in ("wf-inbox", "wf-inbox --help", "wf-inbox acme", "wf-inbox Acme_app-2.0", "wf-inbox 7"):
            with self.subTest(command=command):
                result = self.run_guard(call(command))
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                # Without this, Claude Code asks the owner about each run in manual mode.
                answer = json.loads(result.stdout)["hookSpecificOutput"]
                self.assertEqual((answer["hookEventName"], answer["permissionDecision"]), ("PreToolUse", "allow"))

    def test_the_inbox_agent_may_not_leave_the_sandbox_or_run_in_the_background(self):
        for option in ("dangerouslyDisableSandbox", "run_in_background"):
            for value in (True, "true", "false", 1, [False], {}):
                with self.subTest(option=option, value=value):
                    self.assert_blocked(self.run_guard(call("wf-inbox", options={option: value})), REFUSED, option)
            for value in (False, None):
                with self.subTest(option=option, value=value):
                    result = self.run_guard(call("wf-inbox acme", options={option: value, "description": "Read the report", "timeout": 60000}))
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    self.assertIn('"allow"', result.stdout)
            with self.subTest(option=option, agent=None):
                self.assert_silent(self.run_guard(call("ls", agent=None, options={option: True})))

    def test_a_subagent_is_held_to_the_same(self):
        self.assertEqual(self.run_guard(call("wf-inbox", agent_id="a1")).returncode, 0)
        self.assert_blocked(self.run_guard(call("ls", agent_id="a1")), REFUSED)

    def test_the_inbox_agent_may_run_nothing_else(self):
        for command in (
            "", " ", "ls", "rex send -s x hi", "wf-session send acme hi", "wf-start acme",
            " wf-inbox", "wf-inbox ", "wf-inbox  acme", "\twf-inbox", "wf-inbox\tacme", "wf-inbox acme ",
            "wf-inbox;", "wf-inbox; ls", "wf-inbox ;ls", "wf-inbox&", "wf-inbox & ls", "wf-inbox && ls", "wf-inbox || ls",
            "wf-inbox | cat", "wf-inbox|cat", "wf-inbox >", "wf-inbox > f", "wf-inbox>f", "wf-inbox 2>&1", "wf-inbox < f",
            "wf-inbox\n", "wf-inbox\nls", "\nwf-inbox", "wf-inbox acme\n", "wf-inbox\r", "wf-inbox\rls", "wf-inbox acme\rls",
            "wf-inbox\x0bls", "wf-inbox\u2028ls", "wf-inbox\u00a0acme", "wf-inbox\x00",
            "wf-inbox $(ls)", "wf-inbox `ls`", "wf-inbox $HOME", "wf-inbox ${HOME}", "wf-inbox <(ls)", "wf-inbox a$(ls)",
            "/tmp/wf-inbox", "./wf-inbox", "~/bin/wf-inbox", "bin/wf-inbox", "command wf-inbox", "exec wf-inbox", "A=1 wf-inbox", "PATH=/tmp wf-inbox",
            "wf-inbox a b", "wf-inbox acme --help", "wf-inbox --help acme", "wf-inbox -h", "wf-inbox --version", "wf-inbox -x", "wf-inbox --",
            "wf-inbox .", "wf-inbox ..", "wf-inbox ../x", "wf-inbox a/b", "wf-inbox ~", "wf-inbox *", "wf-inbox a*", "wf-inbox ?", "wf-inbox [a]",
            "wf-inbox {a,b}", "wf-inbox !!", "wf-inbox #x", "wf-inbox a=b", "wf-inbox =ls", "wf-inbox 'acme'", 'wf-inbox "acme"', "wf-inbox a\\", "wf-inbox caf\u00e9", "wf-inbox \u0661",
            "wf-inboxx", "wf-inbox-2", "xwf-inbox", "WF-INBOX", "wf-inbo", "eval wf-inbox", "'wf-inbox'", "wf\\-inbox",
        ):  # fmt: skip
            with self.subTest(command=command):
                self.assert_blocked(self.run_guard(call(command)), REFUSED)

    def test_the_inbox_agent_may_not_use_monitor_or_any_other_tool(self):
        # Monitor can open a WebSocket too, with no command at all.
        for tool in ("Monitor", "PowerShell", "Read", "", None):
            with self.subTest(tool=tool):
                self.assert_blocked(self.run_guard(call("wf-inbox", tool=tool)), REFUSED)
        self.assert_blocked(self.run_guard(json.dumps({"tool_name": "Monitor", "tool_input": {"ws": {"url": "wss://example.com"}}, "agent_type": "pdlc:inbox"})), REFUSED)

    def test_a_call_from_the_inbox_agent_with_no_command_is_blocked(self):
        for more in ({}, {"tool_input": None}, {"tool_input": {}}, {"tool_input": "wf-inbox"}, {"tool_input": {"command": None}}, {"tool_input": {"command": ["wf-inbox"]}}, {"tool_input": {"command": 7}}):
            with self.subTest(more=more):
                self.assert_blocked(self.run_guard(json.dumps({"tool_name": "Bash", "agent_type": "pdlc:inbox", **more})), "")

    # Everyone else

    def test_every_other_session_and_agent_is_let_through_in_silence(self):
        for agent in (None, "", "inbox", "other:inbox", "pdlc:coordinator", "pdlc:inbox2", "pdlc:inbox:x", "Explore", "general-purpose"):
            for tool, command in (("Bash", "ls; rm -rf x | cat > y"), ("Bash", "wf-inbox | cat"), ("Monitor", "tail -f x")):
                with self.subTest(agent=agent, tool=tool, command=command):
                    self.assert_silent(self.run_guard(call(command, agent=agent, tool=tool)))

    def test_a_session_with_no_agent_type_is_let_through(self):
        for payload in ({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": None}, {}):
            with self.subTest(payload=payload):
                self.assert_silent(self.run_guard(json.dumps(payload)))

    # Fail closed

    def test_input_that_cannot_be_read_blocks(self):
        for payload in ("", "not json", "[]", "null", "7", '"pdlc:inbox"', '{"agent_type": "pdlc:inbox"', '{"agent_type": ["pdlc:inbox"]}', '{"agent_type": {"name": "pdlc:inbox"}}', '{"agent_type": 7}', '{"agent_type": []}', '{"agent_type": false}', '{"agent_type": 0}', '{"agent_type": {}}'):
            with self.subTest(payload=payload):
                self.assert_blocked(self.run_guard(payload), "inbox guard failed, call blocked")

    def test_input_that_is_not_utf8_blocks(self):
        result = subprocess.run([sys.executable, str(GUARD)], input=b'{"agent_type": "\xff"}', capture_output=True, env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8:strict"})
        self.assertEqual((result.returncode, result.stdout), (2, b""))

    def test_an_old_interpreter_blocks(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            f"runpy.run_path({str(GUARD)!r}, run_name='__main__')\n"
        )
        result = subprocess.run([sys.executable, "-c", code], input=call("wf-inbox"), capture_output=True, text=True)
        self.assert_blocked(result, "Python 3.11", "3.9")

    def test_a_failed_import_blocks(self):
        for source in ("raise ImportError('simulated')\n", "raise SystemExit(0)\n", "raise KeyboardInterrupt\n"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as folder:
                shutil.copy(GUARD, folder)
                (Path(folder) / "json.py").write_text(source)  # Python looks in the script's own folder first
                self.assert_blocked(self.run_guard(call("wf-inbox"), Path(folder) / GUARD.name), "inbox guard failed to load, call blocked")

    def test_an_exit_from_inside_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(GUARD, folder)
            for body in ("raise SystemExit(0)", "raise KeyboardInterrupt", "raise MemoryError", "return []"):
                with self.subTest(body=body):
                    (Path(folder) / "json.py").write_text(f"def load(stream):\n    {body}\n")
                    self.assert_blocked(self.run_guard(call("ls"), Path(folder) / GUARD.name), "inbox guard failed, call blocked")

    def test_top_level_syntax_parses_as_python_3_7(self):
        ast.parse(GUARD.read_text(), feature_version=(3, 7))


class HooksJsonTest(unittest.TestCase):
    def test_is_registered_for_bash_and_monitor_and_blocks_when_it_cannot_start(self):
        hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]
        [(matcher, hook)] = [(e["matcher"], h) for e in hooks["PreToolUse"] for h in e["hooks"] if "inbox_guard.py" in h["command"]]
        self.assertEqual(matcher, "Bash|Monitor")
        self.assertEqual(hook, {"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/inbox_guard.py"', "onFailure": "block"})


class SameNamesTest(unittest.TestCase):
    def test_the_guard_names_the_agent_as_claude_code_does(self):
        # <plugin name>:<agent name>, so a renamed plugin or agent must not leave it unguarded.
        plugin = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text())["name"]
        agent = re.search(r"^name: (.+)$", (REPO / "agents" / "inbox.md").read_text(), re.MULTILINE)[1]
        self.assertIn(f'AGENT = "{plugin}:{agent}"\n', GUARD.read_text())

    def test_the_guard_and_the_script_take_the_same_project_names(self):
        name = re.search(r'PROJECT = re\.compile\(r"(.+)"\)', (REPO / "bin" / "wf-inbox").read_text())[1]
        self.assertIn(f"(?:--help|{name})", GUARD.read_text())


if __name__ == "__main__":
    unittest.main()
