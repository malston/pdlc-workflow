"""Tests for hooks/print_rules.py, the SessionStart hook that prints a profile's rules."""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "hooks" / "print_rules.py"
SOURCES = ["startup", "resume", "clear", "compact", "fork"]
BUG = "; this is a pdlc bug and the project rules were not loaded; report this line.\n"


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.profile = self.tmp / "profile"
        self.profile.mkdir()
        (self.profile / "workflow.toml").write_text('owner = "Mark"\n')
        self.rules = self.profile / "workflow-rules.md"
        self.rules.write_text("# Rules\n\nNever touch the archive.\n")
        self.registry = self.tmp / "profiles.toml"
        self.registry.write_text(f'[[profile]]\npath = "{self.profile}"\nroots = ["{self.repo}"]\n')
        self.data = self.tmp / "data"

    def run_hook(self, payload, data=None, **extra_env):
        env = dict(os.environ, PDLC_REGISTRY=str(self.registry), HOME=str(self.tmp), **extra_env)
        env.pop("CLAUDE_PLUGIN_DATA", None)
        if data is not None:
            env["CLAUDE_PLUGIN_DATA"] = str(data)
        result = subprocess.run(
            [sys.executable, str(HOOK)],
            input=payload.encode("utf-8"),
            capture_output=True,
            env=env,
            timeout=30,
        )
        result.stdout = result.stdout.decode("utf-8")
        result.stderr = result.stderr.decode("utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("Traceback", result.stdout)
        return result.stdout

    def start(self, cwd, source="startup", **extra):
        call = {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": str(cwd), "source": source}
        call.update(extra)
        return json.dumps(call)

    def expected(self):
        return f"pdlc: project rules from {self.rules}\n\n" + self.rules.read_text(encoding="utf-8")


class PrintRulesTest(HookTest):
    def test_prints_the_rules_for_every_source(self):
        for source in SOURCES:
            with self.subTest(source=source):
                self.assertEqual(self.run_hook(self.start(self.repo, source)), self.expected())

    def test_prints_the_rules_from_a_subfolder(self):
        sub = self.repo / "src"
        sub.mkdir()
        self.assertEqual(self.run_hook(self.start(sub)), self.expected())

    def test_prints_nothing_outside_every_profile(self):
        other = self.tmp / "other"
        other.mkdir()
        self.assertEqual(self.run_hook(self.start(other)), "")

    def test_prints_nothing_with_no_registry(self):
        self.registry.unlink()
        self.assertEqual(self.run_hook(self.start(self.repo)), "")

    def test_prints_rules_of_exactly_9000_characters(self):
        self.rules.write_text("x" * 8999 + "\n")
        self.assertEqual(self.run_hook(self.start(self.repo)), self.expected())

    def test_over_9000_characters_prints_one_line_instead(self):
        self.rules.write_text("x" * 9000 + "\n")
        out = self.run_hook(self.start(self.repo))
        self.assertEqual(out.count("\n"), 1)
        self.assertIn(str(self.rules), out)
        self.assertIn("9,001 characters", out)
        self.assertIn("over the 9,000 this hook prints", out)
        self.assertIn("read it in full before anything else", out)
        self.assertNotIn("xxx", out)

    def test_counts_characters_not_bytes(self):
        self.rules.write_text("\u00e9" * 8999 + "\n")  # 9,000 characters, 17,999 bytes
        self.assertEqual(self.run_hook(self.start(self.repo)), self.expected())

    def test_adds_a_final_newline_when_missing(self):
        self.rules.write_text("no newline")
        self.assertEqual(self.run_hook(self.start(self.repo)), f"pdlc: project rules from {self.rules}\n\nno newline\n")

    def test_a_broken_registry_prints_the_fix_line(self):
        shutil.rmtree(self.profile)
        out = self.run_hook(self.start(self.repo))
        self.assertEqual(out.count("\n"), 1)
        self.assertIn(f"run `wf-init --remove {self.profile}` from a plain terminal", out)

    def test_a_malformed_registry_prints_file_and_line(self):
        self.registry.write_text('[[profile]]\npath = "unclosed\n')
        out = self.run_hook(self.start(self.repo))
        self.assertIn(str(self.registry), out)
        self.assertIn("line 2", out)

    def test_missing_rules_file_prints_one_line(self):
        self.rules.unlink()
        out = self.run_hook(self.start(self.repo))
        self.assertEqual(out.count("\n"), 1)
        self.assertIn(f"cannot read {self.rules}", out)

    def test_bad_input_prints_one_line(self):
        for payload in ["not json", "[]", '{"source": "startup"}']:
            with self.subTest(payload=payload):
                out = self.run_hook(payload)
                self.assertEqual(out.count("\n"), 1)
                self.assertTrue(out.startswith("pdlc: print_rules failed: "), out)
                self.assertTrue(out.endswith(BUG), out)

    def test_a_cwd_that_is_not_a_string_prints_one_line(self):
        out = self.run_hook('{"cwd": 3}')
        self.assertEqual(out, "pdlc: folder must be a string, got 3\n")

    def run_with_lib(self, lib_source):
        """Run a copy of the hook whose lib/pdlc_profile.py is lib_source; return its one line."""
        hooks = self.tmp / "plugin" / "hooks"
        lib = self.tmp / "plugin" / "lib"
        hooks.mkdir(parents=True, exist_ok=True)
        lib.mkdir(exist_ok=True)
        shutil.copy(HOOK, hooks)
        (lib / "pdlc_profile.py").write_text(lib_source)
        env = dict(os.environ, PDLC_REGISTRY=str(self.registry), HOME=str(self.tmp))
        result = subprocess.run(
            [sys.executable, "-B", str(hooks / HOOK.name)],
            input=self.start(self.repo),
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.count("\n"), 1, result.stdout)
        return result.stdout

    def test_an_import_failure_prints_one_line(self):
        cases = {
            "ImportError: simulated": "raise ImportError('simulated')\n",
            "SyntaxError: ": "def\n",
            "SystemExit: 3": "raise SystemExit(3)\n",
            "ImportError: two lines": "raise ImportError('two\\nlines')\n",
        }
        for error, source in cases.items():
            with self.subTest(error=error):
                out = self.run_with_lib(source)
                self.assertTrue(out.startswith("pdlc: print_rules failed to load: " + error), out)
                lib = self.tmp / "plugin" / "lib"
                self.assertTrue(
                    out.endswith(f"; check that {lib}/pdlc_profile.py exists and loads with {sys.executable}.\n"), out
                )

    def test_a_failure_while_running_prints_one_line(self):
        lib = (
            "class ProfileError(Exception):\n    pass\n"
            "def find_profile(folder, profiles):\n    return None\n"
            "def load_registry():\n    raise %s\n"
        )
        cases = {
            "SystemExit(3)": "pdlc: print_rules failed: SystemExit: 3" + BUG,
            "KeyboardInterrupt()": "pdlc: print_rules failed: KeyboardInterrupt: " + BUG,
            "ProfileError('first\\nsecond')": "pdlc: first second\n",
            "ValueError('first\\nsecond')": "pdlc: print_rules failed: ValueError: first second" + BUG,
        }
        for raised, expected in cases.items():
            with self.subTest(raised=raised):
                self.assertEqual(self.run_with_lib(lib % raised), expected)

    def test_a_profile_error_that_is_not_an_exception_class_prints_one_line(self):
        lib = "ProfileError = None\ndef load_registry():\n    raise ValueError('boom')\n"
        self.assertEqual(self.run_with_lib(lib), "pdlc: print_rules failed: TypeError: catching classes that do not inherit from BaseException is not allowed" + BUG)

    def test_a_rules_file_that_is_not_a_regular_file_prints_one_line(self):
        self.rules.unlink()
        os.mkfifo(self.rules)
        self.assertEqual(self.run_hook(self.start(self.repo)), f"pdlc: cannot read {self.rules}: not a regular file\n")
        self.rules.unlink()
        self.rules.symlink_to("/dev/zero")
        self.assertEqual(self.run_hook(self.start(self.repo)), f"pdlc: cannot read {self.rules}: not a regular file\n")

    def test_rules_symlinked_to_a_regular_file_print(self):
        target = self.tmp / "shared-rules.md"
        target.write_text("# Shared rules\n")
        self.rules.unlink()
        self.rules.symlink_to(target)
        self.assertEqual(self.run_hook(self.start(self.repo)), self.expected())

    def test_rules_that_are_not_utf8_print_one_line(self):
        self.rules.write_bytes(b"caf\xe9\n")
        out = self.run_hook(self.start(self.repo))
        self.assertTrue(out.startswith(f"pdlc: cannot read {self.rules}: 'utf-8' codec can't decode"), out)
        self.assertEqual(out.count("\n"), 1)

    def test_prints_utf8_whatever_the_locale(self):
        self.rules.write_text("caf\u00e9 \U0001f600\n", encoding="utf-8")
        for env in ({"LC_ALL": "en_US.ISO8859-1"}, {"PYTHONIOENCODING": "latin-1"}, {"LC_ALL": "C", "PYTHONUTF8": "0"}):
            with self.subTest(env=env):
                self.assertEqual(self.run_hook(self.start(self.repo), **env), self.expected())

    def test_an_old_interpreter_prints_one_line(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n"
        )
        env = dict(os.environ, PDLC_REGISTRY=str(self.registry), HOME=str(self.tmp))
        result = subprocess.run(
            [sys.executable, "-c", code], input=self.start(self.repo), capture_output=True, text=True, env=env, timeout=30
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            result.stdout,
            "pdlc: print_rules needs Python 3.11 or later, found 3.9, so the project rules were not loaded. "
            "Put a Python 3.11+ python3 first on Claude Code's PATH.\n",
        )

    def test_top_level_syntax_parses_as_python_3_7(self):
        ast.parse(HOOK.read_text(), feature_version=(3, 7))


class LogTest(HookTest):
    """The hook logs source and agent_type so a live check can see it fired."""

    def log_lines(self):
        return [json.loads(line) for line in (self.data / "session-start.log").read_text().splitlines()]

    def test_logs_source_and_agent_type(self):
        self.run_hook(self.start(self.repo, "compact", agent_type="pdlc:coordinator"), data=self.data)
        self.run_hook(self.start(self.repo, "resume"), data=self.data)
        lines = self.log_lines()
        self.assertEqual([(e["source"], e["agent_type"]) for e in lines], [("compact", "pdlc:coordinator"), ("resume", None)])
        self.assertEqual(lines[0]["cwd"], str(self.repo))
        self.assertIn("time", lines[0])

    def test_logs_what_wf_start_needs_to_resume_the_conversation(self):
        found = {"session_id": "00893aaf-19fa-41d2-8238-13269b9b3ca0", "session_title": "coderay-expert", "transcript_path": "/x/t.jsonl"}
        out = self.run_hook(self.start(self.repo, "clear", agent_type="pdlc:expert", **found), data=self.data)
        self.assertEqual(out, self.expected())
        (line,) = self.log_lines()
        self.assertEqual({key: line[key] for key in found}, found)
        self.assertEqual((line["source"], line["agent_type"], line["cwd"]), ("clear", "pdlc:expert", str(self.repo)))

    def test_a_field_the_session_does_not_have_is_logged_as_null(self):
        out = self.run_hook(json.dumps({"cwd": str(self.repo)}), data=self.data)
        self.assertEqual(out, self.expected())
        (line,) = self.log_lines()
        self.assertEqual({key for key, value in line.items() if value is None}, {"source", "agent_type", "session_id", "session_title", "transcript_path"})

    def test_logs_outside_a_profile_too(self):
        other = self.tmp / "other"
        other.mkdir()
        self.run_hook(self.start(other), data=self.data)
        self.assertEqual(len(self.log_lines()), 1)

    def test_no_data_folder_means_no_log(self):
        self.run_hook(self.start(self.repo))
        self.assertFalse(self.data.exists())

    def test_logs_with_a_broken_registry_too(self):
        self.registry.write_text("not toml [")
        out = self.run_hook(self.start(self.repo), data=self.data)
        self.assertTrue(out.startswith("pdlc: cannot parse"), out)
        self.assertEqual(len(self.log_lines()), 1)

    def test_a_log_that_is_a_fifo_does_not_hang(self):
        self.data.mkdir()
        os.mkfifo(self.data / "session-start.log")
        self.assertEqual(self.run_hook(self.start(self.repo), data=self.data), self.expected())

    def test_an_unwritable_log_still_prints_the_rules(self):
        self.data.write_text("a file where the folder should be")
        self.assertEqual(self.run_hook(self.start(self.repo), data=self.data), self.expected())


class HooksJsonTest(unittest.TestCase):
    def test_registers_print_rules_for_every_session_start_source(self):
        hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]
        self.assertEqual(
            hooks["SessionStart"],
            [
                {
                    "matcher": "|".join(SOURCES),
                    "hooks": [{"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/print_rules.py"'}],
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
