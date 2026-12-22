"""Tests for hooks/clean_room_guard.py, run the way Claude Code runs it: JSON on stdin, exit 2 to block."""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "hooks" / "clean_room_guard.py"
WRITABLE = "out/result.md"


class CleanRoomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.home = base  # ~ is the folder that holds outside.md, outside the root
        self.root = base / "staging"
        (self.root / "inputs").mkdir(parents=True)
        (self.root / "inputs" / "notes.md").write_text("x")
        self.writable = self.root / WRITABLE
        self.writable.parent.mkdir(parents=True)
        self.outside = base / "outside.md"
        self.outside.write_text("secret")

    def run_guard(self, payload, *args, root=None, guard=GUARD):
        if not args:
            args = ("--writable", WRITABLE)
        root_args = () if root is False else ("--root", str(root or self.root))
        return subprocess.run(
            [sys.executable, str(guard), *root_args, *args],
            input=payload if isinstance(payload, str) else json.dumps(payload),
            capture_output=True,
            text=True,
            env=dict(os.environ, HOME=str(self.home)),
            timeout=30,
        )

    def check(self, tool, tool_input, *args, cwd=None):
        """None if the call is allowed, else the refusal on stderr."""
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd or self.root)}
        result = self.run_guard(payload, *args)
        if result.returncode == 0:
            self.assertEqual(result.stderr, "")
            return None
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(result.stderr.strip(), "a refusal must say why")
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr.strip()


class AccessTest(CleanRoomTest):
    def test_read_inside_is_allowed(self):
        self.assertIsNone(self.check("Read", {"file_path": str(self.root / "inputs" / "notes.md")}))

    def test_relative_read_inside_is_allowed(self):
        self.assertIsNone(self.check("Read", {"file_path": "inputs/notes.md"}))

    def test_read_outside_is_refused(self):
        self.assertIsNotNone(self.check("Read", {"file_path": str(self.outside)}))

    def test_dotdot_escape_is_refused(self):
        self.assertIsNotNone(self.check("Read", {"file_path": "../outside.md"}))

    def test_symlink_escape_is_refused(self):
        link = self.root / "inputs" / "link.md"
        link.symlink_to(self.outside)
        self.assertIsNotNone(self.check("Read", {"file_path": str(link)}))

    def test_write_to_the_writable_file_is_allowed(self):
        self.assertIsNone(self.check("Write", {"file_path": str(self.writable)}))
        self.assertIsNone(self.check("Edit", {"file_path": str(self.writable)}))

    def test_write_anywhere_else_is_refused(self):
        self.assertIsNotNone(self.check("Write", {"file_path": str(self.root / "inputs" / "notes.md")}))
        self.assertIsNotNone(self.check("Edit", {"file_path": str(self.root / "template.md")}))
        self.assertIsNotNone(self.check("Write", {"file_path": str(self.outside)}))

    def test_glob_and_grep_outside_are_refused(self):
        self.assertIsNotNone(self.check("Glob", {"pattern": "*.md", "path": str(self.outside.parent)}))
        self.assertIsNotNone(self.check("Glob", {"pattern": str(self.outside.parent) + "/**"}))
        self.assertIsNotNone(self.check("Glob", {"pattern": "../**"}))
        self.assertIsNotNone(self.check("Grep", {"pattern": "x", "path": str(self.outside)}))

    def test_glob_and_grep_inside_are_allowed(self):
        self.assertIsNone(self.check("Glob", {"pattern": "**/*.md"}))
        self.assertIsNone(self.check("Grep", {"pattern": "x", "path": "inputs"}))

    def test_bash_is_refused(self):
        self.assertIsNotNone(self.check("Bash", {"command": "cat ~/.ssh/id_rsa"}))

    def test_web_tools_are_allowed(self):
        self.assertIsNone(self.check("WebFetch", {"url": "https://code.claude.com/docs/en/skills"}))
        self.assertIsNone(self.check("WebSearch", {"query": "claude code skills"}))

    def test_todo_write_is_allowed(self):
        self.assertIsNone(self.check("TodoWrite", {"todos": []}))

    def test_tools_off_the_allow_list_are_refused(self):
        for tool in ["mcp__github__get_file_contents", "Skill", "Agent", "Task", "NotebookEdit", "SomeFutureTool"]:
            with self.subTest(tool=tool):
                self.assertEqual(
                    self.check(tool, {"file_path": str(self.writable)}),
                    f"{tool} is not available in the clean-room session",
                )

    def test_blocks_with_exit_2_and_a_reason(self):
        result = self.run_guard({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}, "cwd": str(self.root)})
        self.assertEqual(result.returncode, 2)
        self.assertIn("outside", result.stderr)

    def test_allows_with_exit_0(self):
        (self.root / "a.md").write_text("x")
        result = self.run_guard({"tool_name": "Read", "tool_input": {"file_path": str(self.root / "a.md")}, "cwd": str(self.root)})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_blocks_an_mcp_tool_with_exit_2(self):
        result = self.run_guard({"tool_name": "mcp__slack__send_message", "tool_input": {}, "cwd": str(self.root)})
        self.assertEqual(result.returncode, 2)
        self.assertIn("mcp__slack__send_message is not available in the clean-room session", result.stderr)

    def test_bad_input_blocks(self):
        result = self.run_guard("not json")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)


class EscapeTest(CleanRoomTest):
    def test_a_home_path_is_expanded_and_refused(self):
        self.assertIsNotNone(self.check("Read", {"file_path": "~/outside.md"}))
        self.assertIsNotNone(self.check("Grep", {"pattern": "x", "path": "~"}))

    def test_the_folder_itself_is_inside(self):
        self.assertIsNone(self.check("Glob", {"pattern": "*.md", "path": str(self.root)}))
        self.assertIsNone(self.check("Grep", {"pattern": "x", "path": "."}))

    def test_a_home_glob_is_refused(self):
        self.assertIsNotNone(self.check("Glob", {"pattern": "~/**"}))

    def test_a_dotdot_after_a_wildcard_is_refused(self):
        for pattern in ("*/../../outside.md", "inputs/*/../../../**", str(self.root) + "/*/../../outside.md"):
            with self.subTest(pattern=pattern):
                self.assertIsNotNone(self.check("Glob", {"pattern": pattern}))

    def test_a_dotdot_after_any_wildcard_is_refused_even_when_it_stays_inside(self):
        for pattern in ("inputs/*/../notes.md", "inputs/?/../notes.md", "inputs/[n]*/../notes.md", "inputs/[n]/../notes.md"):
            with self.subTest(pattern=pattern):
                self.assertIsNotNone(self.check("Glob", {"pattern": pattern}))

    def test_a_home_wildcard_glob_is_refused(self):
        self.assertIsNotNone(self.check("Glob", {"pattern": "~*"}))

    def test_braces_and_backslashes_that_could_climb_are_refused(self):
        for pattern in ("{..,x}/outside.md", "{" + str(self.outside.parent) + ",x}/outside.md", "\\../outside.md", "inputs/{a,..}/x"):
            with self.subTest(pattern=pattern):
                self.assertIsNotNone(self.check("Glob", {"pattern": pattern}))

    def test_plain_braces_are_allowed(self):
        self.assertIsNone(self.check("Glob", {"pattern": "**/*.{md,txt}"}))

    def test_glob_and_grep_with_no_path_search_the_cwd(self):
        outside = self.home
        self.assertIsNotNone(self.check("Grep", {"pattern": "secret"}, cwd=outside))
        self.assertIsNotNone(self.check("Glob", {"pattern": "*.md"}, cwd=outside))
        self.assertIsNotNone(self.check("Grep", {"pattern": "secret", "path": ""}, cwd=outside))
        self.assertIsNone(self.check("Grep", {"pattern": "secret"}, cwd=self.root / "inputs"))

    def test_a_pattern_of_only_wildcards_and_dotdot_is_refused(self):
        self.assertIsNotNone(self.check("Glob", {"pattern": "*/../../**"}))

    def test_a_relative_pattern_is_checked_from_the_glob_path(self):
        # From cwd inputs/, ../outside.md would stay inside; Glob applies it from path.
        refusal = self.check("Glob", {"pattern": "../outside.md", "path": str(self.root)}, cwd=self.root / "inputs")
        self.assertIsNotNone(refusal)
        self.assertIsNone(self.check("Glob", {"pattern": "../notes.md", "path": "inputs/x"}))

    def test_a_root_given_through_a_symlink_works(self):
        link = self.root.parent / "staging-link"
        link.symlink_to(self.root)
        payload = {"tool_name": "Read", "tool_input": {"file_path": str(self.root / "inputs" / "notes.md")}}
        result = self.run_guard(payload, "--writable", WRITABLE, root=link)
        self.assertEqual(result.returncode, 0, result.stderr)


class WritableTest(CleanRoomTest):
    def test_two_writable_files_are_both_allowed(self):
        args = ("--writable", WRITABLE, "--writable", "inputs/notes.md")
        self.assertIsNone(self.check("Write", {"file_path": str(self.writable)}, *args))
        self.assertIsNone(self.check("Edit", {"file_path": "inputs/notes.md"}, *args))

    def test_a_file_not_listed_is_refused_and_the_message_names_the_listed_ones(self):
        args = ("--writable", WRITABLE, "--writable", "inputs/notes.md")
        refusal = self.check("Write", {"file_path": str(self.root / "template.md")}, *args)
        self.assertEqual(refusal, f"Write may only change {WRITABLE}, inputs/notes.md")

    def test_a_writable_path_is_relative_to_the_root_not_the_cwd(self):
        elsewhere = self.root / "inputs"
        self.assertIsNone(self.check("Write", {"file_path": str(self.writable)}, cwd=elsewhere))
        self.assertIsNotNone(self.check("Write", {"file_path": str(elsewhere / WRITABLE)}, cwd=elsewhere))

    def test_an_absolute_writable_path_inside_the_root_is_allowed(self):
        self.assertIsNone(self.check("Write", {"file_path": WRITABLE}, "--writable", str(self.writable)))

    def test_a_writable_path_outside_the_root_blocks_every_call(self):
        for writable in (str(self.outside), "../outside.md"):
            with self.subTest(writable=writable):
                refusal = self.check("Read", {"file_path": "inputs/notes.md"}, "--writable", writable)
                self.assertIn("outside", refusal)
                self.assertIn("--writable", refusal)

    def assert_every_call_blocked(self, cases):
        """Each --writable in cases, mapped to the reason it must give, blocks a plain read."""
        for writable, why in cases.items():
            with self.subTest(writable=writable):
                refusal = self.check("Read", {"file_path": "inputs/notes.md"}, "--writable", writable)
                self.assertIn(f"--writable {writable}", refusal)
                self.assertIn(why, refusal)

    def test_a_writable_guard_hook_or_settings_file_blocks_every_call(self):
        self.assert_every_call_blocked({
            ".claude/hooks/clean_room_guard.py": "own guard",
            ".claude/hooks/other.py": "own guard",
            ".claude/hooks": "own guard",
            ".claude/settings.json": "own guard",
            ".claude/settings.local.json": "own guard",
        })

    def test_the_letter_case_of_a_guard_hook_or_settings_file_does_not_matter(self):
        # macOS and Windows filesystems ignore case, so these are the real files there.
        self.assert_every_call_blocked({
            ".claude/Settings.json": "own guard",
            ".CLAUDE/settings.json": "own guard",
            ".claude/HOOKS/x.py": "own guard",
            ".Claude/hooks/clean_room_guard.py": "own guard",
            # A long s, which casefold() (unlike lower()) turns into s, as APFS does.
            ".claude/\u017fettings.json": "own guard",
            ".Claude/Skills": "own guard",
            "CLAUDE.MD": "CLAUDE.md",
            ".MCP.json": "MCP",
        })

    def test_a_claude_folder_that_is_a_symlink_is_followed(self):
        real = self.root / "real"
        (real / "hooks").mkdir(parents=True)
        (self.root / ".claude").symlink_to(real)
        self.assert_every_call_blocked({
            "real/settings.json": "own guard",
            "real/hooks/x.py": "own guard",
        })

    def test_the_guard_script_itself_cannot_be_writable_wherever_it_lives(self):
        copy = self.root / "tools" / "guard.py"
        copy.parent.mkdir()
        copy.write_text(GUARD.read_text())
        payload = {"tool_name": "Read", "tool_input": {"file_path": "inputs/notes.md"}}
        link = self.root / "tools" / "link.py"
        link.symlink_to(copy)
        for writable, guard in (("tools/guard.py", copy), ("tools/Guard.PY", copy), ("tools/guard.py", link)):
            with self.subTest(writable=writable, guard=guard.name):
                result = self.run_guard(payload, "--writable", writable, guard=guard)
                self.assertEqual(result.returncode, 2)
                self.assertIn("own guard", result.stderr)

    def test_only_skills_can_be_writable_under_claude(self):
        # Claude Code reads the rest of .claude/ as configuration: an agent file
        # can add hooks and MCP servers, and is re-read when it changes.
        self.assert_every_call_blocked({
            ".claude/agents/skill-author.md": "own guard",
            ".claude/rules/r.md": "own guard",
            ".claude/CLAUDE.md": "own guard",
            ".claude/notes.json": "own guard",
            ".claude/skills": "own guard",
            ".claude": "own guard",
        })
        for skill in (".claude/skills/draft/SKILL.md", ".claude/skills/draft/notes/x.md"):
            with self.subTest(skill=skill):
                self.assertIsNone(self.check("Write", {"file_path": skill}, "--writable", skill))

    def test_claude_md_files_and_the_mcp_config_cannot_be_writable(self):
        self.assert_every_call_blocked({
            "CLAUDE.md": "can import files from outside",
            "CLAUDE.local.md": "can import files from outside",
            "notes/CLAUDE.md": "can import files from outside",
            "notes/claude.local.md": "can import files from outside",
            ".mcp.json": "MCP servers",
        })

    def test_files_that_only_look_like_config_can_be_writable(self):
        for name in ("notes/.mcp.json", "notes/skills/x.md", "claude.md.txt", "out/settings.json", "out/hooks/x.py"):
            with self.subTest(name=name):
                self.assertIsNone(self.check("Write", {"file_path": name}, "--writable", name))

    def test_a_root_starting_with_home_is_expanded(self):
        payload = {"tool_name": "Read", "tool_input": {"file_path": str(self.root / "inputs" / "notes.md")}}
        result = self.run_guard(payload, "--writable", WRITABLE, root="~/staging")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_no_writable_blocks_every_call(self):
        result = self.run_guard({"tool_name": "Read", "tool_input": {"file_path": "inputs/notes.md"}}, "--root", str(self.root), root=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--writable", result.stderr)

    def test_no_root_blocks_every_call(self):
        result = self.run_guard({"tool_name": "Read", "tool_input": {"file_path": "inputs/notes.md"}}, "--writable", WRITABLE, root=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--root", result.stderr)

    def test_an_empty_file_path_is_refused(self):
        self.assertIsNotNone(self.check("Write", {}))
        self.assertIsNotNone(self.check("Write", {"file_path": ""}))


class FailClosedTest(CleanRoomTest):
    def test_bad_tool_input_blocks(self):
        payloads = (
            {"tool_name": "Read", "tool_input": "x"},
            {"tool_name": "Read", "tool_input": []},
            {"tool_name": "Read", "tool_input": 0},
            {"tool_name": "Read", "tool_input": ""},
            {"tool_input": {}},
            [1],
            {"tool_name": "Read", "tool_input": {"file_path": 5}},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                result = self.run_guard(payload)
                self.assertEqual(result.returncode, 2)
                self.assertIn("clean-room guard", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_no_tool_input_is_read_as_empty(self):
        for payload in ({"tool_name": "TodoWrite"}, {"tool_name": "TodoWrite", "tool_input": None}):
            with self.subTest(payload=payload):
                self.assertEqual(self.run_guard(payload).returncode, 0)
        result = self.run_guard({"tool_name": "Write", "tool_input": None})
        self.assertEqual(result.returncode, 2)
        self.assertIn("may only change", result.stderr)

    def test_help_blocks(self):
        result = self.run_guard({"tool_name": "Read", "tool_input": {}}, "--writable", WRITABLE, "--help")
        self.assertEqual(result.returncode, 2)

    def test_an_import_that_exits_blocks(self):
        shadow = Path(self.tmp.name) / "shadow"
        shadow.mkdir()
        (shadow / "argparse.py").write_text("raise SystemExit(0)\n")
        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "inputs/notes.md"}})
        result = subprocess.run(
            [sys.executable, str(GUARD), "--root", str(self.root), "--writable", WRITABLE],
            input=payload,
            capture_output=True,
            text=True,
            env=dict(os.environ, PYTHONPATH=str(shadow), HOME=str(self.home)),
            timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("failed to load", result.stderr)

    def test_no_cwd_means_the_root(self):
        result = self.run_guard({"tool_name": "Read", "tool_input": {"file_path": "inputs/notes.md"}})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_old_interpreter_blocks(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            f"sys.argv = ['clean_room_guard.py', '--root', {str(self.root)!r}, '--writable', {WRITABLE!r}]\n"
            f"runpy.run_path({str(GUARD)!r}, run_name='__main__')\n"
        )
        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "inputs/notes.md"}})
        result = subprocess.run([sys.executable, "-c", code], input=payload, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Python 3.11", result.stderr)
        self.assertIn("3.9", result.stderr)

    def test_top_level_syntax_parses_as_python_3_7(self):
        ast.parse(GUARD.read_text(), feature_version=(3, 7))

    def test_is_an_executable_python_script(self):
        self.assertTrue(os.access(GUARD, os.X_OK))
        self.assertEqual(GUARD.read_text().splitlines()[0], "#!/usr/bin/env python3")


if __name__ == "__main__":
    unittest.main()
