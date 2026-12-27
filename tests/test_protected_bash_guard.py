"""Tests for hooks/protected_bash_guard.py.

The first class covers one protected entry, supplied through a temp registry.
"""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "hooks" / "protected_bash_guard.py"

ACME_ENTRY = """
[[protected]]
needle = "acme-sealed"
variable = "ACME_SEALED_DIR"
message = "Run `uv run acme validate` to check the folder without opening it."
"""


def bash_call(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


class GuardTest(unittest.TestCase):
    """Runs the guard as Claude Code does: JSON on stdin, exit code and stderr out."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.registry = self.tmp / "profiles.toml"
        self.profiles = []

    def add_profile(self, name, workflow):
        folder = self.tmp / name
        folder.mkdir()
        (folder / "workflow.toml").write_text(workflow)
        self.profiles.append(folder)
        self.write_registry()
        return folder

    def write_registry(self):
        text = "".join(
            f'[[profile]]\npath = "{p}"\nroots = ["{self.tmp / ("root-" + p.name)}"]\n' for p in self.profiles
        )
        self.registry.write_text(text)

    def run_guard(self, payload, guard=GUARD):
        env = dict(os.environ, PDLC_REGISTRY=str(self.registry), HOME=str(self.tmp))
        return subprocess.run(
            [sys.executable, str(guard)], input=payload, capture_output=True, text=True, env=env
        )

    def assert_blocked(self, result, *texts):
        self.assertEqual(result.returncode, 2, result.stderr)
        for text in texts:
            self.assertIn(text, result.stderr)

    def assert_allowed(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, "")


class OneEntryTest(GuardTest):
    def setUp(self):
        super().setUp()
        self.add_profile("acme", ACME_ENTRY)

    def test_blocks_a_command_naming_the_sealed_folder(self):
        result = self.run_guard(bash_call("ls ~/.acme-sealed"))
        self.assert_blocked(result, "protected folder", "uv run acme validate")

    def test_blocks_any_spelling_that_contains_the_name(self):
        for command in [
            "cat /Users/someone/.acme-sealed/records/manifest.yaml",
            "ACME_SEALED_DIR=/tmp/x uv run acme run",
            "find ~ -path '*ACME-SEALED*'",
            'ls "$ACME_SEALED_DIR"',
            "cat ${ACME_SEALED_DIR}/records/manifest.yaml",
            "export ACME_SEALED_DIR=/tmp/y",
        ]:
            with self.subTest(command=command):
                self.assertEqual(self.run_guard(bash_call(command)).returncode, 2)

    def test_allows_ordinary_commands(self):
        for command in [
            "uv run acme validate",
            "git status",
            "ls records/r-01/inputs",
            "grep -rn ACME_SEALED_DIR src/",
            "git log --oneline -- src/acme/sealed.py",
        ]:
            with self.subTest(command=command):
                self.assert_allowed(self.run_guard(bash_call(command)))

    def test_ignores_other_tools(self):
        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/x/.acme-sealed/a"}})
        self.assertEqual(self.run_guard(payload).returncode, 0)

    def test_bad_input_blocks(self):
        self.assert_blocked(self.run_guard("not json"), "blocked")


class InputShapeTest(GuardTest):
    def setUp(self):
        super().setUp()
        self.add_profile("acme", ACME_ENTRY)

    def test_odd_payloads_block(self):
        for payload in ["[]", '"Bash"', "null", '{"tool_name": "Bash", "tool_input": "ls"}']:
            with self.subTest(payload=payload):
                self.assert_blocked(self.run_guard(payload), "blocked")

    def test_a_bash_call_with_no_input_is_allowed(self):
        for payload in ['{"tool_name": "Bash"}', '{"tool_name": "Bash", "tool_input": null}']:
            with self.subTest(payload=payload):
                self.assert_allowed(self.run_guard(payload))

    def test_the_variable_in_braces_with_a_default_blocks(self):
        self.assertEqual(self.run_guard(bash_call("ls ${ACME_SEALED_DIR:-/x}")).returncode, 2)

    def test_the_variable_in_any_case_blocks(self):
        # Stricter than the shell, which treats it as another variable.
        self.assertEqual(self.run_guard(bash_call("echo $acme_sealed_dir")).returncode, 2)

    def test_tools_other_than_bash_and_monitor_are_ignored_whatever_their_input(self):
        for tool in ["Grep", "Glob", "Write", "Read"]:
            with self.subTest(tool=tool):
                payload = json.dumps({"tool_name": tool, "tool_input": {"command": "ls ~/.acme-sealed"}})
                self.assert_allowed(self.run_guard(payload))

    def test_monitor_commands_are_checked_like_bash(self):
        # Monitor runs a shell command too; its input has the same `command` field.
        blocked = json.dumps({"tool_name": "Monitor", "tool_input": {"command": "tail -f ~/.acme-sealed/x"}})
        self.assert_blocked(self.run_guard(blocked), "protected folder")
        allowed = json.dumps({"tool_name": "Monitor", "tool_input": {"command": "tail -f run.log"}})
        self.assert_allowed(self.run_guard(allowed))

    def test_other_reads_and_sets_of_the_variable_block(self):
        for command in [
            "echo ${#ACME_SEALED_DIR}",
            "echo ${!ACME_SEALED_DIR}",
            "ACME_SEALED_DIR+=/x uv run acme run",
        ]:
            with self.subTest(command=command):
                self.assertEqual(self.run_guard(bash_call(command)).returncode, 2)

    def test_printing_the_variable_blocks(self):
        for command in [
            "printenv ACME_SEALED_DIR",
            'ls "$(printenv ACME_SEALED_DIR)"',
            "ls `printenv ACME_SEALED_DIR`",
            "/usr/bin/printenv ACME_SEALED_DIR",
            "printenv HOME 'ACME_SEALED_DIR'",
            "printenv \\\n  ACME_SEALED_DIR",
            "printenv 2>&1 | grep ACME_SEALED_DIR",
            "env printenv ACME_SEALED_DIR | cat",
            "PRINTENV acme_sealed_dir",
            "env | grep ACME_SEALED_DIR",
            "env|grep ACME_SEALED_DIR",
            "ENV | grep ACME_SEALED_DIR",
            "/usr/bin/env -0 2>&1 | tr '\\0' '\\n' | grep ACME_SEALED_DIR",
            'ls "$(env | grep ACME_SEALED_DIR | cut -d= -f2)"',
            "env " + "A=1 " * 40 + "| grep ACME_SEALED_DIR",
            "env \\\n  | grep ACME_SEALED_DIR",
            "{ env; } | grep ACME_SEALED_DIR",
            "set | grep ACME_SEALED_DIR",
            "set 2>&1 | grep ACME_SEALED_DIR",
            "set \\\n  | grep ACME_SEALED_DIR",
            "(set) | grep ACME_SEALED_DIR",
            "export | grep ACME_SEALED_DIR",
            "declare | grep ACME_SEALED_DIR",
            "declare -x | grep ACME_SEALED_DIR",
            "typeset | grep ACME_SEALED_DIR",
            "readonly | grep ACME_SEALED_DIR",
            "declare -p ACME_SEALED_DIR",
            "declare -x -p ACME_SEALED_DIR",
            "declare  -p ACME_SEALED_DIR",
            "declare -x -r -p ACME_SEALED_DIR",
            "declare -px ACME_SEALED_DIR",
            "export -p ACME_SEALED_DIR",
            "readonly -p ACME_SEALED_DIR",
            "typeset -xp ACME_SEALED_DIR",
            "export -p | grep ACME_SEALED_DIR",
            "readonly -p | grep ACME_SEALED_DIR",
        ]:
            with self.subTest(command=command):
                self.assert_blocked(self.run_guard(bash_call(command)), "protected folder", "uses $ACME_SEALED_DIR")

    def test_commands_that_print_no_protected_variable_are_allowed(self):
        for command in [
            "printenv",
            "printenv HOME",
            "printenv ACME_SEALED_DIRS",
            "printenv MY_ACME_SEALED_DIR",
            "printenvs ACME_SEALED_DIR",
            "myprintenv ACME_SEALED_DIR",
            "export -n ACME_SEALED_DIR",
            "my-declare -p ACME_SEALED_DIR",
            "env; ls | grep ACME_SEALED_DIR",
            "./setup | grep ACME_SEALED_DIR",
            "docker run --env A=1 img | grep ACME_SEALED_DIR",
            "cat myenv | grep ACME_SEALED_DIR",
            "ls | envsubst | grep ACME_SEALED_DIR",
            "export A=1 && cat notes.txt | grep ACME_SEALED_DIR",
            "set -e; cat notes.txt | grep ACME_SEALED_DIR",
            "env | sort",
            "env | grep HOME",
            "grep -rn printenv src/",
            "grep -rn ACME_SEALED_DIR src/env/",
            "env -u ACME_SEALED_DIR uv run acme validate | tail -5",
            "cat > x.py <<'EOF'\n#!/usr/bin/env python3\nNAME = 'ACME_SEALED_DIR'\nEOF",
            "cat > x.sh <<'EOF'\n#!/usr/bin/env bash\nls | wc -l\n# ACME_SEALED_DIR\nEOF",
            "set -eo pipefail\ngrep -rn ACME_SEALED_DIR src/ | wc -l",
            "mkdir -p out && grep -rn ACME_SEALED_DIR src/",
            "cat config.env | grep ACME_SEALED_DIR",
        ]:
            with self.subTest(command=command):
                self.assert_allowed(self.run_guard(bash_call(command)))

    def test_a_long_command_is_checked_quickly(self):
        # A guard that runs past the hook timeout could let the call through.
        for word in ("env ", "printenv ", "declare -x ", "declare -", "export -", "-x ", "set ", "set -a ", "env\\\n", "       "):
            with self.subTest(word=word):
                start = time.monotonic()
                self.assert_allowed(self.run_guard(bash_call("declare " + word * 50_000)))
                self.assertLess(time.monotonic() - start, 10)

    def test_a_longer_variable_name_is_allowed(self):
        self.assert_allowed(self.run_guard(bash_call("echo $ACME_SEALED_DIRS")))
        self.assert_allowed(self.run_guard(bash_call("echo ${#ACME_SEALED_DIRS}")))

    def test_needles_match_by_casefold(self):
        self.add_profile("other", '[[protected]]\nneedle = "stra\\u00dfe-vault"\n')
        self.assertEqual(self.run_guard(bash_call("ls /x/STRASSE-VAULT")).returncode, 2)

    def test_commands_match_by_casefold(self):
        self.add_profile("other", '[[protected]]\nneedle = "strasse-vault"\n')
        self.assertEqual(self.run_guard(bash_call("ls /x/STRA\u00dfE-VAULT")).returncode, 2)


class ProfilesTest(GuardTest):
    def test_no_registry_allows_everything(self):
        self.assert_allowed(self.run_guard(bash_call("ls ~/.acme-sealed")))

    def test_profiles_without_protected_entries_allow_everything(self):
        self.add_profile("plain", 'owner = "Mark"\n')
        self.assert_allowed(self.run_guard(bash_call("ls ~/.acme-sealed")))

    def test_an_empty_registry_allows_everything(self):
        self.registry.write_text("")
        self.assert_allowed(self.run_guard(bash_call("ls anything")))

    def test_entries_from_every_profile_block(self):
        self.add_profile("one", '[[protected]]\nneedle = "vault-one"\nmessage = "Ask about one."\n')
        self.add_profile("two", '[[protected]]\nvariable = "VAULT_TWO"\nmessage = "Ask about two."\n')
        self.assert_blocked(self.run_guard(bash_call("ls /x/Vault-One")), "Ask about one.")
        self.assert_blocked(self.run_guard(bash_call("cat $VAULT_TWO/a")), "Ask about two.")
        self.assert_allowed(self.run_guard(bash_call("grep VAULT_TWO src/")))

    def test_the_refusal_names_the_profile_file(self):
        folder = self.add_profile("one", '[[protected]]\nneedle = "vault-one"\n')
        result = self.run_guard(bash_call("ls vault-one"))
        self.assert_blocked(result, str(folder / "workflow.toml"))


class FailClosedTest(GuardTest):
    """A broken registry or profile blocks every Bash call and names the fix."""

    def test_missing_profile_folder_blocks_with_the_fix(self):
        folder = self.add_profile("gone", ACME_ENTRY)
        shutil.rmtree(folder)
        result = self.run_guard(bash_call("git status"))
        self.assert_blocked(
            result, f"Restore {folder}, or run `wf-init --remove {folder}` from a plain terminal to unregister it."
        )

    def test_a_needle_written_as_a_path_blocks_and_is_not_repeated(self):
        folder = self.add_profile("one", "")
        for needle in ("~/vexley/zorb", "/vexley/zorb", "zorb/", "vexley/zorb", "~zorb", " ~/vexley/zorb "):
            (folder / "workflow.toml").write_text(f'[[protected]]\nneedle = "{needle}"\n')
            for tool in ("Bash", "Monitor"):
                with self.subTest(needle=needle, tool=tool):
                    result = self.run_guard(json.dumps({"tool_name": tool, "tool_input": {"command": "git status"}}))
                    self.assert_blocked(result, f"{folder / 'workflow.toml'}: protected entry 1", "the folder's name, not its path", "Every Bash call is blocked")
                    self.assertNotIn("zorb", result.stderr)
                    self.assertNotIn("vexley", result.stderr)

    def test_malformed_registry_blocks_naming_file_and_line(self):
        self.registry.write_text('[[profile]]\npath = "unclosed\n')
        result = self.run_guard(bash_call("git status"))
        self.assert_blocked(result, str(self.registry), "line 2")

    def test_malformed_workflow_blocks_naming_file_and_line(self):
        folder = self.add_profile("bad", 'owner = "Mark"\n[[protected]\n')
        result = self.run_guard(bash_call("git status"))
        self.assert_blocked(result, str(folder / "workflow.toml"), "line 2")

    def test_invalid_protected_entry_blocks(self):
        folder = self.add_profile("bad", '[[protected]]\nneedel = "vault"\n')
        result = self.run_guard(bash_call("git status"))
        self.assert_blocked(result, str(folder / "workflow.toml"))

    def test_unreadable_registry_blocks(self):
        self.registry.mkdir()
        self.assert_blocked(self.run_guard(bash_call("git status")), str(self.registry))

    def test_the_block_says_every_call_is_blocked(self):
        self.registry.write_text("[[profile]\n")
        self.assert_blocked(self.run_guard(bash_call("git status")), "Every Bash call is blocked")

    def test_other_tools_are_ignored_even_when_the_registry_is_broken(self):
        self.registry.write_text("[[profile]\n")
        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/x"}})
        self.assertEqual(self.run_guard(payload).returncode, 0)


class InterpreterTest(GuardTest):
    """Only exit 2 blocks, so every startup failure must turn into exit 2."""

    def copy_layout(self, profile_source):
        hooks = self.tmp / "plugin" / "hooks"
        lib = self.tmp / "plugin" / "lib"
        hooks.mkdir(parents=True)
        lib.mkdir()
        shutil.copy(GUARD, hooks)
        if profile_source is not None:
            (lib / "pdlc_profile.py").write_text(profile_source)
        return hooks / GUARD.name

    def test_an_import_error_in_pdlc_profile_blocks(self):
        guard = self.copy_layout("raise ImportError('simulated')\n")
        self.assert_blocked(self.run_guard(bash_call("git status"), guard), "blocked", "simulated")

    def test_a_missing_pdlc_profile_blocks(self):
        guard = self.copy_layout(None)
        self.assert_blocked(self.run_guard(bash_call("git status"), guard), "blocked")

    def test_a_system_exit_during_import_blocks(self):
        guard = self.copy_layout("raise SystemExit(0)\n")
        self.assert_blocked(self.run_guard(bash_call("git status"), guard), "blocked")

    def test_a_pdlc_profile_without_profile_error_blocks(self):
        # `except pdlc_profile.ProfileError` itself raises when the name is
        # missing or not an exception class; that must still exit 2.
        stub = "def load_registry():\n    raise OSError('stub')\n"
        exits = "def __getattr__(name):\n    raise SystemExit(0)\n"
        for source in [stub, stub + "ProfileError = None\n", stub + exits]:
            with self.subTest(source=source):
                shutil.rmtree(self.tmp / "plugin", ignore_errors=True)
                guard = self.copy_layout(source)
                self.assert_blocked(self.run_guard(bash_call("git status"), guard), "blocked")

    def test_the_real_pdlc_profile_loads_from_a_layout_copy(self):
        guard = self.copy_layout((REPO / "lib" / "pdlc_profile.py").read_text())
        self.assert_allowed(self.run_guard(bash_call("git status"), guard))

    def test_an_old_interpreter_blocks(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            f"runpy.run_path({str(GUARD)!r}, run_name='__main__')\n"
        )
        env = dict(os.environ, PDLC_REGISTRY=str(self.registry), HOME=str(self.tmp))
        result = subprocess.run(
            [sys.executable, "-c", code], input=bash_call("git status"), capture_output=True, text=True, env=env
        )
        self.assert_blocked(result, "Python 3.11", "3.9")

    def test_top_level_syntax_parses_as_python_3_7(self):
        # The oldest grammar ast can check; f-strings and annotations from
        # newer releases would stop an old interpreter before the version check.
        ast.parse(GUARD.read_text(), feature_version=(3, 7))


class HooksJsonTest(unittest.TestCase):
    def test_registers_the_guard_for_bash_and_monitor(self):
        hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]
        entries = [e for e in hooks["PreToolUse"] if e.get("matcher") == "Bash|Monitor"]
        commands = [h["command"] for e in entries for h in e["hooks"] if h["type"] == "command"]
        # inbox_guard.py runs for the same tools; test_inbox_guard.py covers it.
        self.assertEqual(commands, [f'python3 "${{CLAUDE_PLUGIN_ROOT}}/hooks/{name}.py"' for name in ("protected_bash_guard", "inbox_guard")])

    def test_the_guard_blocks_when_it_cannot_start(self):
        # A bare python3 that cannot start is a non-blocking error unless onFailure is "block".
        hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]
        [hook] = [h for e in hooks["PreToolUse"] for h in e["hooks"] if "protected_bash_guard.py" in h["command"]]
        self.assertEqual(hook["onFailure"], "block")


if __name__ == "__main__":
    unittest.main()
