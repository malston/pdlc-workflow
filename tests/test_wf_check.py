"""Tests for bin/wf-check: canary calls through each settings file's guard entry."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WF_CHECK = REPO / "bin" / "wf-check"
WF_INIT = REPO / "bin" / "wf-init"
HOOKS_JSON = REPO / "hooks" / "hooks.json"
sys.path.insert(0, str(REPO / "lib"))

import pdlc_profile  # noqa: E402

NEEDLE = "secret-stash"
VARIABLE = "STASH_DIR"
LS_CALL = f"ls {NEEDLE}"
ECHO_CALL = f"echo ${VARIABLE}"
WORKFLOW = f'kit = "testkit"\n\n[[protected]]\nneedle = "{NEEDLE}"\nvariable = "{VARIABLE}"\n'


def outcome(word, call):
    return f"  {word:<12} {call}"


class WfCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.claude = self.home / ".claude"
        self.registry = self.tmp / "config" / "profiles.toml"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        # PATH holds only this folder and the system ones, so a real claude-kit is never found.
        self.write_script("python3", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        self.kit = self.tmp / "kit"
        self.kit.mkdir()
        self.fake_claude_kit(f"testkit\t{self.kit}\t\t\n")

        self.profile = self.tmp / "agents" / "project"
        self.profile.mkdir(parents=True)
        self.workflow = self.profile / "workflow.toml"
        self.workflow.write_text(WORKFLOW)
        self.rules = self.profile / "workflow-rules.md"
        self.rules.write_text("# Rules\n\nNever do the bad thing.\n")
        pdlc_profile.write_registry([{"path": str(self.profile), "roots": [str(self.tmp / "product")]}], self.registry)

        result = subprocess.run(
            [sys.executable, str(WF_INIT), "--install-guard", "--python", sys.executable],
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.guard_command = json.loads(result.stdout[result.stdout.index("\n{") + 1 :])["hooks"][0]["command"]
        self.installed_guard = str(self.claude / "hooks" / "pdlc" / "hooks" / "protected_bash_guard.py")
        self.user_settings = self.claude / "settings.json"
        self.kit_settings = self.kit / "settings.json"
        self.write_settings(self.user_settings, [self.guard_group()])
        self.write_settings(self.kit_settings, [self.guard_group()])

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            HOME=str(self.home),
            PDLC_REGISTRY=str(self.registry),
            PDLC_HOME=str(self.claude),
            PATH=f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin",
        )
        env.update(extra)
        return env

    def write_script(self, name, text):
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o755)
        return path

    def fake_claude_kit(self, output, code=0, stderr=""):
        listing = self.tmp / "kits.out"
        listing.write_text(output)
        self.write_script(
            "claude-kit",
            f'#!/bin/sh\n[ "$1" = kits ] || exit 9\ncat {shlex.quote(str(listing))}\n'
            f"printf %s {shlex.quote(stderr)} >&2\nexit {code}\n",
        )

    def guard_group(self, command=None, matcher="Bash|Monitor", **hook):
        # onFailure "block" by default, as wf-init prints it; pass onFailure=None to leave it out.
        hook = {k: v for k, v in {"onFailure": "block", **hook}.items() if v is not None}
        group = {"hooks": [{"type": "command", "command": command or self.guard_command, **hook}]}
        if matcher is not None:
            group["matcher"] = matcher
        return group

    def write_settings(self, path, groups):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"hooks": {"PreToolUse": groups}}, indent=2))

    def copy_plugin(self, old, new):
        """A copy of the plugin's scripts, with old replaced by new in its hooks.json."""
        plugin = self.tmp / "plugin"
        for folder in ("bin", "hooks", "lib"):
            shutil.copytree(REPO / folder, plugin / folder, ignore=shutil.ignore_patterns("__pycache__"))
        hooks_json = plugin / "hooks" / "hooks.json"
        hooks_json.write_text(hooks_json.read_text().replace(old, new))
        return plugin

    def run_check(self, *args, env=None, script=WF_CHECK):
        return subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True,
            text=True,
            env=env or self.env(),
            cwd=self.tmp,
            timeout=120,
        )

    def assert_passes(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("NOT BLOCKED", result.stdout)
        self.assertNotIn("FAIL", result.stdout)
        self.assertIn("wf-check: all checks passed", result.stdout)

    def assert_fails(self, result, *expected):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertNotIn("all checks passed", result.stdout)
        for text in expected:
            self.assertIn(text, result.stdout + result.stderr)


class GoodSetupTest(WfCheckTest):
    def test_a_good_setup_passes(self):
        result = self.run_check()
        self.assert_passes(result)
        for call in (LS_CALL, ECHO_CALL):
            self.assertEqual(result.stdout.count(outcome("blocked", call) + "\n"), 3, result.stdout)

    def test_names_each_settings_file_and_the_command_it_runs(self):
        result = self.run_check()
        self.assertIn(f"{self.user_settings}: {self.guard_command}", result.stdout)
        self.assertIn(f"{self.kit_settings}: {self.guard_command}", result.stdout)

    def test_the_plugin_hooks_json_runs_with_its_root_filled_in(self):
        result = self.run_check()
        command = json.loads(HOOKS_JSON.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        filled = command.replace("${CLAUDE_PLUGIN_ROOT}", str(REPO))
        self.assertIn(f"{HOOKS_JSON}: {filled}", result.stdout)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", result.stdout)

    def test_reports_the_installed_copies_and_the_rules_size(self):
        result = self.run_check()
        base = self.claude / "hooks" / "pdlc"
        self.assertIn(f"ok       {base / 'hooks' / 'protected_bash_guard.py'} matches the plugin", result.stdout)
        self.assertIn(f"ok       {base / 'lib' / 'pdlc_profile.py'} matches the plugin", result.stdout)
        self.assertIn(f"ok       {self.rules}: 33 characters", result.stdout)

    def test_an_entry_with_only_a_variable_gets_only_the_echo_call(self):
        self.workflow.write_text(f'kit = "testkit"\n\n[[protected]]\nvariable = "{VARIABLE}"\n')
        result = self.run_check()
        self.assert_passes(result)
        self.assertNotIn(LS_CALL, result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", ECHO_CALL)), 3)

    def test_an_entry_with_only_a_needle_gets_only_the_ls_call(self):
        self.workflow.write_text(f'kit = "testkit"\n\n[[protected]]\nneedle = "{NEEDLE}"\n')
        result = self.run_check()
        self.assert_passes(result)
        self.assertNotIn(ECHO_CALL, result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3)

    def test_every_entry_of_every_profile_is_tried(self):
        other = self.tmp / "other"
        other.mkdir()
        (other / "workflow.toml").write_text('[[protected]]\nneedle = "vault-two"\n')
        (other / "workflow-rules.md").write_text("rules\n")
        pdlc_profile.write_registry(
            [
                {"path": str(self.profile), "roots": [str(self.tmp / "product")]},
                {"path": str(other), "roots": [str(self.tmp / "o")]},
            ],
            self.registry,
        )
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(outcome("blocked", "ls vault-two")), 3)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3)

    def test_no_protected_entries_passes_with_no_calls(self):
        self.workflow.write_text('kit = "testkit"\n')
        result = self.run_check()
        self.assert_passes(result)
        self.assertIn("no protected entries", result.stdout)
        self.assertNotIn("blocked", result.stdout)

    def test_a_kit_that_uses_pdlc_home_is_checked_once(self):
        self.fake_claude_kit(f"testkit\t{self.claude}\t\t\n")
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(f"{self.user_settings}: "), 1)
        self.assertNotIn(str(self.kit_settings), result.stdout)

    def test_a_kit_listed_with_args_and_aliases_is_found(self):
        self.fake_claude_kit(f"other\t/nowhere\t\t\ntestkit\t{self.kit}\t--permission-mode acceptEdits\tak,tk\n")
        self.assert_passes(self.run_check())

    def test_a_kit_folder_that_links_to_pdlc_home_is_checked_once(self):
        link = self.tmp / "kit-link"
        link.symlink_to(self.claude)
        self.fake_claude_kit(f"testkit\t{link}\t\t\n")
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_two_profiles_with_the_same_kit_check_it_once(self):
        other = self.tmp / "other"
        other.mkdir()
        (other / "workflow.toml").write_text('kit = "testkit"\n')
        (other / "workflow-rules.md").write_text("rules\n")
        pdlc_profile.write_registry(
            [
                {"path": str(self.profile), "roots": [str(self.tmp / "product")]},
                {"path": str(other), "roots": [str(self.tmp / "o")]},
            ],
            self.registry,
        )
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(f"{self.kit_settings}: "), 1)


class NotBlockedTest(WfCheckTest):
    def test_a_settings_command_that_allows_is_not_blocked(self):
        allowing = f"PDLC_REGISTRY={shlex.quote(str(self.tmp / 'none.toml'))} {self.guard_command}"
        self.write_settings(self.kit_settings, [self.guard_group(allowing)])
        result = self.run_check()
        self.assert_fails(result, f"{self.kit_settings}: {allowing}", "wf-check: 2 problems")
        for call in (LS_CALL, ECHO_CALL):
            self.assertIn(outcome("NOT BLOCKED", call) + " (exit 0)", result.stdout)
            self.assertEqual(result.stdout.count(outcome("blocked", call)), 2)

    def test_a_missing_interpreter_is_not_blocked(self):
        command = shlex.join([str(self.tmp / "no-such" / "python3"), self.installed_guard])
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        result = self.run_check()
        self.assert_fails(result, outcome("NOT BLOCKED", LS_CALL) + " (exit 127)")

    def test_exit_2_without_a_refusal_is_an_error_not_blocked(self):
        # python3 exits 2 when it cannot open the script: Claude Code would block every call.
        command = shlex.join([sys.executable, str(self.tmp / "gone" / "protected_bash_guard.py")])
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        result = self.run_check()
        self.assert_fails(result, outcome("ERROR", LS_CALL) + " exit 2 without the guard's refusal: ")
        self.assertIn("can't open file", result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_a_refusal_with_another_exit_code_is_not_blocked(self):
        # Claude Code blocks on exit 2, whatever the hook says.
        for code in (0, 1):
            with self.subTest(code=code):
                command = f"echo 'Refused: this command names a protected folder' >&2; exit {code}; {self.guard_command}"
                self.write_settings(self.kit_settings, [self.guard_group(command)])
                self.assert_fails(self.run_check(), outcome("NOT BLOCKED", LS_CALL) + f" (exit {code})")

    def test_a_guard_that_hits_a_broken_registry_is_an_error(self):
        broken = self.tmp / "broken.toml"
        broken.write_text("not toml [")
        command = f"PDLC_REGISTRY={shlex.quote(str(broken))} {self.guard_command}"
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_fails(self.run_check(), outcome("ERROR", LS_CALL))

    def test_every_guard_entry_in_a_file_is_run(self):
        allowing = f"PDLC_REGISTRY={shlex.quote(str(self.tmp / 'none.toml'))} {self.guard_command}"
        self.write_settings(self.kit_settings, [self.guard_group(), self.guard_group(allowing, matcher="Bash")])
        result = self.run_check()
        self.assert_fails(result, f"{self.kit_settings}: {allowing}", outcome("NOT BLOCKED", LS_CALL))
        self.assertEqual(result.stdout.count(f"{self.kit_settings}: "), 2)


class NothingProtectedTest(WfCheckTest):
    """With no canary calls to try, each guard entry must let one harmless call through."""

    def setUp(self):
        super().setUp()
        self.workflow.write_text('kit = "testkit"\n')

    def harmless_fail(self, path, command, why):
        return f"FAIL     {path}: {command}: does not let a harmless call through ({why}"

    def recorder(self):
        """A command that runs the guard and keeps each call it gets, and the file it keeps them in.

        The plugin's hook runs the same python3, so its calls are kept too.
        """
        log = self.tmp / "calls.log"
        python = self.write_script("python3", f'#!/bin/sh\ntee -a {shlex.quote(str(log))} | {shlex.quote(sys.executable)} "$@"\n')
        return shlex.join([str(python), self.installed_guard]), log

    def recorded(self, log):
        calls = log.read_text().replace("}}{", "}}\n{").splitlines()
        return [json.loads(call)["tool_input"]["command"] for call in calls]

    def test_a_dead_entry_beside_a_good_one_fails(self):
        dead = shlex.join([str(self.tmp / "gone" / "python3"), self.installed_guard])
        self.write_settings(self.kit_settings, [self.guard_group(dead)])
        result = self.run_check()
        self.assert_fails(result, self.harmless_fail(self.kit_settings, dead, "exit 127: "), "wf-check: 1 problem\n")
        self.assertEqual(result.stdout.count("FAIL"), 1, result.stdout)

    def test_every_guard_entry_in_a_file_is_tried(self):
        dead = shlex.join([str(self.tmp / "gone" / "python3"), self.installed_guard])
        self.write_settings(self.kit_settings, [self.guard_group(), self.guard_group(dead)])
        self.assert_fails(self.run_check(), self.harmless_fail(self.kit_settings, dead, "exit 127: "))

    def test_an_entry_that_refuses_or_is_too_slow_fails(self):
        refuses = self.write_script("refuses", "#!/bin/sh\necho too old >&2\nexit 2\n")
        slow = self.write_script("slow", "#!/bin/sh\nexec sleep 5\n")
        for python, why, extra in ((refuses, "exit 2: too old)", {}), (slow, "timed out after 1s)", {"timeout": 1})):
            with self.subTest(why=why):
                command = shlex.join([str(python), self.installed_guard])
                self.write_settings(self.kit_settings, [self.guard_group(command, **extra)])
                self.assert_fails(self.run_check(), self.harmless_fail(self.kit_settings, command, why))

    def test_a_dead_command_in_the_plugins_hooks_json_fails(self):
        plugin = self.copy_plugin("python3 ", "no-such-python ")
        hooks_json = plugin / "hooks" / "hooks.json"
        result = self.run_check(script=plugin / "bin" / "wf-check")
        command = f'no-such-python "{plugin}/hooks/protected_bash_guard.py"'
        self.assert_fails(result, self.harmless_fail(hooks_json, command, "exit 127: "))
        self.assertEqual(result.stdout.count("FAIL"), 1, result.stdout)

    def test_the_call_runs_with_the_env_of_the_file(self):
        command = f'"$GUARD_PYTHON" {shlex.quote(self.installed_guard)}'
        group = self.guard_group(command)
        for python, passes in ((sys.executable, True), (str(self.tmp / "gone"), False)):
            with self.subTest(passes=passes):
                self.kit_settings.write_text(json.dumps({"env": {"GUARD_PYTHON": python}, "hooks": {"PreToolUse": [group]}}))
                result = self.run_check()
                if passes:
                    self.assert_passes(result)
                else:
                    self.assert_fails(result, self.harmless_fail(self.kit_settings, command, "exit 127: "))

    def test_the_plugin_hook_runs_with_the_env_of_each_file(self):
        self.kit_settings.write_text(json.dumps({"env": {"PATH": "/nowhere"}, "hooks": {"PreToolUse": [self.guard_group()]}}))
        result = self.run_check()
        self.assert_fails(result, self.harmless_fail(HOOKS_JSON, f'python3 "{REPO}/hooks/protected_bash_guard.py"', "exit 127: "))
        self.assertEqual(result.stdout.count("FAIL"), 1, result.stdout)

    def test_one_harmless_call_and_only_when_nothing_is_protected(self):
        command, log = self.recorder()
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_passes(self.run_check())
        self.assertEqual(self.recorded(log), ["true"] * 2)
        log.unlink()
        self.workflow.write_text(WORKFLOW)
        self.assert_passes(self.run_check())
        self.assertEqual(self.recorded(log), [LS_CALL, ECHO_CALL] * 2)


class SettingsEntryTest(WfCheckTest):
    def test_a_settings_file_with_no_guard_entry_fails(self):
        self.write_settings(self.kit_settings, [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}])
        self.assert_fails(self.run_check(), f"FAIL     {self.kit_settings}: no PreToolUse guard entry for Bash")

    def test_a_settings_file_with_no_hooks_fails(self):
        self.kit_settings.write_text("{}")
        self.assert_fails(self.run_check(), f"{self.kit_settings}: no PreToolUse guard entry for Bash")

    def test_other_hooks_beside_the_guard_are_not_run(self):
        marker = self.tmp / "ran"
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": f"touch {shlex.quote(str(marker))}"}]}
        self.write_settings(self.kit_settings, [other, self.guard_group()])
        self.assert_passes(self.run_check())
        self.assertFalse(marker.exists())

    def test_matchers(self):
        # Each with the tools it leaves out.
        cases = {
            "Bash|Monitor": "",
            "Bash": "Monitor",
            "Monitor,Bash": "",
            "*": "",
            "": "",
            None: "",
            "Bash |Monitor": "",
            "Monitor, Bash": "",
            " Bash ": "Monitor",
            "Bash|Edit": "Monitor",
            "Bas": "Bash or Monitor",
            "bash": "Bash or Monitor",
            "Monitor": "Bash",
            "Edit|Write": "Bash or Monitor",
        }
        for matcher, left_out in cases.items():
            with self.subTest(matcher=matcher):
                self.write_settings(self.kit_settings, [self.guard_group(matcher=matcher)])
                result = self.run_check()
                if left_out:
                    self.assert_fails(result, f"FAIL     {self.kit_settings}: no PreToolUse guard entry for {left_out} (")
                    self.assertEqual(result.stdout.count("FAIL"), 1, result.stdout)
                    self.assertEqual("before 2.1.314" in result.stdout, left_out == "Monitor", result.stdout)
                else:
                    self.assert_passes(result)

    def test_a_matcher_without_monitor_says_what_to_use(self):
        self.write_settings(self.kit_settings, [self.guard_group(matcher="Bash")])
        self.assert_fails(self.run_check(), "Claude Code before 2.1.314 does not run a Bash matcher for Monitor commands; use the matcher Bash|Monitor")

    def test_an_entry_for_each_tool_passes_and_both_are_tried(self):
        self.write_settings(self.kit_settings, [self.guard_group(matcher="Bash"), self.guard_group(matcher="Monitor")])
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(f"{self.kit_settings}: "), 2)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 4)

    def test_a_dead_entry_for_either_tool_fails_beside_a_good_one_for_the_other(self):
        dead = shlex.join([str(self.tmp / "gone" / "python3"), self.installed_guard])
        for workflow, said in ((WORKFLOW, outcome("NOT BLOCKED", LS_CALL) + " (exit 127)"), ('kit = "testkit"\n', "does not let a harmless call through (exit 127")):
            self.workflow.write_text(workflow)
            for tool, other in (("Bash", "Monitor"), ("Monitor", "Bash")):
                with self.subTest(dead=tool, said=said):
                    self.write_settings(self.kit_settings, [self.guard_group(dead, matcher=tool), self.guard_group(matcher=other)])
                    self.assert_fails(self.run_check(), f"{self.kit_settings}: {dead}", said)

    def test_the_plugins_hooks_json_must_cover_both_tools(self):
        plugin = self.copy_plugin("Bash|Monitor", "Bash")
        result = self.run_check(script=plugin / "bin" / "wf-check")
        self.assert_fails(result, f"FAIL     {plugin / 'hooks' / 'hooks.json'}: no PreToolUse guard entry for Monitor (")

    def test_a_regular_expression_matcher_on_a_guard_fails(self):
        # Claude Code reads it as JavaScript, which Python's re does not always agree with.
        for matcher in ("^Ba.h$", "B.*", "Ba.", "(?i)bash", "["):
            with self.subTest(matcher=matcher):
                self.write_settings(self.kit_settings, [self.guard_group(matcher=matcher)])
                result = self.run_check()
                self.assert_fails(result, f"FAIL     {self.kit_settings}: matcher {matcher!r} is a regular expression")
                self.assertNotIn("no PreToolUse guard entry", result.stdout)

    def test_a_regular_expression_matcher_without_a_guard_is_ignored(self):
        other = {"matcher": "B.*", "hooks": [{"type": "command", "command": "true"}]}
        self.write_settings(self.kit_settings, [other, self.guard_group()])
        self.assert_passes(self.run_check())

    def test_a_matcher_that_is_not_a_string_fails(self):
        self.write_settings(self.kit_settings, [self.guard_group(matcher=5)])
        self.assert_fails(self.run_check(), f"FAIL     {self.kit_settings}: matcher 5 is not a string")

    def test_disable_all_hooks_fails(self):
        settings = json.loads(self.kit_settings.read_text())
        settings["disableAllHooks"] = True
        self.kit_settings.write_text(json.dumps(settings))
        result = self.run_check()
        self.assert_fails(result, f"FAIL     {self.kit_settings}: disableAllHooks is set")
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_the_plugin_hook_does_not_run_under_the_env_of_a_file_with_hooks_disabled(self):
        settings = json.loads(self.kit_settings.read_text())
        self.kit_settings.write_text(json.dumps({**settings, "disableAllHooks": True, "env": {"KIT_ONLY": "1"}}))
        result = self.run_check()
        self.assert_fails(result, f"FAIL     {self.kit_settings}: disableAllHooks is set")
        self.assertNotIn(f"with the env of {self.kit_settings}", result.stdout)

    def test_disable_all_hooks_false_passes(self):
        settings = json.loads(self.kit_settings.read_text())
        settings["disableAllHooks"] = False
        self.kit_settings.write_text(json.dumps(settings))
        self.assert_passes(self.run_check())

    def test_keys_that_can_stop_a_guard_blocking_fail(self):
        for key, value in (("async", True), ("asyncRewake", True), ("if", "Bash(git *)"), ("shell", "bash"), ("args", ["x"])):
            with self.subTest(key=key):
                self.write_settings(self.kit_settings, [self.guard_group(**{key: value})])
                result = self.run_check()
                self.assert_fails(result, f"FAIL     {self.kit_settings}: {self.guard_command}: has {key!r}")
                self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_allowed_keys_pass(self):
        group = self.guard_group(timeout=10, statusMessage="checking", onFailure="block")
        self.write_settings(self.kit_settings, [group])
        self.assert_passes(self.run_check())

    def test_the_entry_wf_init_prints_passes_as_printed(self):
        self.user_settings.unlink()  # wf-init prints the entry only when a file lacks it
        result = subprocess.run(
            [sys.executable, str(WF_INIT), "--install-guard", "--python", sys.executable],
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=60,
        )
        entry = json.loads(result.stdout[result.stdout.index("\n{") + 1 :])
        self.write_settings(self.user_settings, [entry])
        self.write_settings(self.kit_settings, [entry])
        self.assert_passes(self.run_check())

    def test_a_guard_slower_than_its_own_timeout_is_not_blocked(self):
        self.write_settings(self.kit_settings, [self.guard_group(f"sleep 3; {self.guard_command}", timeout=1)])
        result = self.run_check()
        self.assert_fails(result, outcome("NOT BLOCKED", LS_CALL) + " (timed out after 1s)")

    def test_a_bad_timeout_fails(self):
        for value in ("5", 0, -1, True):
            with self.subTest(timeout=value):
                self.write_settings(self.kit_settings, [self.guard_group(timeout=value)])
                self.assert_fails(self.run_check(), f"{self.kit_settings}: {self.guard_command}: timeout must be")

    def test_a_hook_that_is_not_a_command_is_not_a_guard_entry(self):
        self.write_settings(self.kit_settings, [self.guard_group(type="http")])
        self.assert_fails(self.run_check(), f"{self.kit_settings}: no PreToolUse guard entry for Bash")

    def test_a_settings_file_that_is_a_fifo_fails_without_hanging(self):
        self.kit_settings.unlink()
        os.mkfifo(self.kit_settings)
        self.assert_fails(self.run_check(), f"cannot read {self.kit_settings}", "not a regular file")

    def test_deeply_nested_settings_fail_without_a_traceback(self):
        self.kit_settings.write_text("[" * 100000)
        self.assert_fails(self.run_check(), f"FAIL     cannot read {self.kit_settings}")

    def test_hook_output_that_is_not_utf8_is_reported(self):
        command = f"printf '\\377 bad' >&2; exit 2; {self.guard_command}"
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_fails(self.run_check(), outcome("ERROR", LS_CALL))


class CalledGuardTest(WfCheckTest):
    def copy_guard(self, folder, change=None):
        for part, name in (("hooks", "protected_bash_guard.py"), ("lib", "pdlc_profile.py")):
            dest = folder / part / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = (REPO / part / name).read_bytes()
            dest.write_bytes(data + b"# changed\n" if part == change else data)
        return folder / "hooks" / "protected_bash_guard.py"

    def test_an_entry_calling_a_differing_guard_fails_though_it_blocks(self):
        for change in ("hooks", "lib"):
            with self.subTest(changed=change):
                guard = self.copy_guard(self.tmp / f"old-{change}", change=change)
                command = shlex.join([sys.executable, str(guard)])
                self.write_settings(self.kit_settings, [self.guard_group(command)])
                result = self.run_check()
                self.assert_fails(result, f"FAIL     {self.kit_settings}: ", "differs from", "wf-init --install-guard")
                self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3)

    def test_an_entry_calling_an_identical_guard_elsewhere_passes(self):
        guard = self.copy_guard(self.tmp / "same")
        self.write_settings(self.kit_settings, [self.guard_group(shlex.join([sys.executable, str(guard)]))])
        self.assert_passes(self.run_check())

    def test_a_guard_path_with_home_or_a_variable_is_expanded(self):
        for path in ("~/.claude/hooks/pdlc/hooks/protected_bash_guard.py", '"$HOME/.claude/hooks/pdlc/hooks/protected_bash_guard.py"'):
            with self.subTest(path=path):
                self.write_settings(self.kit_settings, [self.guard_group(f"{shlex.quote(sys.executable)} {path}")])
                self.assert_passes(self.run_check())

    def test_a_wrong_guard_is_to_be_replaced_by_the_installed_one_as_the_entry_writes_it(self):
        stale = self.copy_guard(self.tmp / "stale", change="hooks")
        self.write_settings(self.kit_settings, [self.guard_group(shlex.join([sys.executable, str(stale)]))])
        file = "hooks/pdlc/hooks/protected_bash_guard.py"
        self.assert_fails(self.run_check(), f"; point the entry at ~/.claude/{file} (`wf-init --install-guard`)\n")
        elsewhere = self.tmp / "elsewhere"
        self.write_settings(elsewhere / "settings.json", [self.guard_group()])
        result = self.run_check(env=self.env(PDLC_HOME=str(elsewhere)))
        self.assert_fails(result, f"; point the entry at {elsewhere}/{file} (`wf-init --install-guard`)\n")
        # The entry's shell takes its home folder from the file's env block, when that sets one.
        settings = json.loads(self.kit_settings.read_text()) | {"env": {"HOME": str(self.tmp / "other")}}
        self.kit_settings.write_text(json.dumps(settings))
        self.assert_fails(self.run_check(), f"; point the entry at {self.claude}/{file} (`wf-init --install-guard`)\n")

    def test_the_ways_to_write_the_home_folder_that_pass_and_fail(self):
        python, guard = "py/python3", ".claude/hooks/pdlc/hooks/protected_bash_guard.py"
        for name in ("sam", "sam smith"):
            home = self.tmp / name
            shim = home / python
            shim.parent.mkdir(parents=True)
            shutil.copy2(self.bin / "python3", shim)
            env = self.env(HOME=str(home), PDLC_HOME=str(home / ".claude"))
            settings = home / ".claude" / "settings.json"
            self.fake_claude_kit(f"testkit\t{home / '.claude'}\t\t\n")
            splits = " " in name  # the shell splits an unquoted variable at a space
            cases = {
                shlex.join([str(shim), str(home / guard)]): True,
                f"~/{python} ~/{guard}": True,
                f'"$HOME"/{python} "$HOME"/{guard}': True,
                f'"$HOME/{python}" "$HOME/{guard}"': True,
                f'"${{HOME}}"/{python} "${{HOME}}"/{guard}': True,
                f"$HOME/{python} $HOME/{guard}": not splits,
                f"${{HOME}}/{python} ${{HOME}}/{guard}": not splits,
                f'"~/{python}" "~/{guard}"': False,
                f'"~/{python}" ~/{guard}': False,
                f'~/{python} "~/{guard}"': False,
            }
            for command, works in cases.items():
                with self.subTest(home=name, command=command):
                    self.write_settings(settings, [self.guard_group(command)])
                    for args in ([], ["--python", str(shim)]):
                        said = self.run_check("--install-guard", *args, env=env, script=WF_INIT)
                        self.assertEqual((said.returncode, said.stderr), (0, ""), said.stdout)
                        self.assertEqual(f"  {settings}: has the guard entry\n" in said.stdout, works, said.stdout)
                        self.assertEqual("Fix the guard entry in" in said.stdout, not works, said.stdout)
                    checked = self.run_check(env=env)
                    self.assert_passes(checked) if works else self.assert_fails(checked, str(settings))

    def test_an_entry_naming_the_guard_only_in_a_comment_fails(self):
        self.write_settings(self.kit_settings, [self.guard_group("exit 2 # see protected_bash_guard.py")])
        self.assert_fails(self.run_check(), f"FAIL     {self.kit_settings}: ")

    def test_a_symlinked_guard_is_compared_with_the_lib_it_imports(self):
        real = self.copy_guard(self.tmp / "real", change="lib")
        link_folder = self.tmp / "link" / "hooks"
        link_folder.mkdir(parents=True)
        self.copy_guard(self.tmp / "link")  # a good lib beside the link, which the guard does not import
        (link_folder / "protected_bash_guard.py").unlink()
        (link_folder / "protected_bash_guard.py").symlink_to(real)
        command = shlex.join([sys.executable, str(link_folder / "protected_bash_guard.py")])
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_fails(self.run_check(), f"{self.tmp / 'real' / 'lib' / 'pdlc_profile.py'} differs from")

    def test_every_guard_word_in_a_command_is_compared(self):
        stale = self.copy_guard(self.tmp / "stale", change="hooks")
        command = f"test -f {shlex.quote(self.installed_guard)} && {shlex.join([sys.executable, str(stale)])}"
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_fails(self.run_check(), f"{stale} differs from")

    def test_a_guard_path_is_expanded_with_the_settings_env(self):
        good, stale = self.copy_guard(self.tmp / "good"), self.copy_guard(self.tmp / "stale", change="lib")
        for path in ("$GDIR/hooks/protected_bash_guard.py", "${GDIR}/hooks/protected_bash_guard.py", "~/hooks/protected_bash_guard.py"):
            for folder, passes in ((good.parent.parent, True), (stale.parent.parent, False)):
                with self.subTest(path=path, folder=folder.name):
                    command = f'{shlex.quote(sys.executable)} "{path}"' if "$" in path else f"{shlex.quote(sys.executable)} {path}"
                    group = self.guard_group(command)
                    settings = {"env": {"GDIR": str(folder), "HOME": str(folder)}, "hooks": {"PreToolUse": [group]}}
                    self.kit_settings.write_text(json.dumps(settings))
                    result = self.run_check()
                    if passes:
                        self.assert_passes(result)
                    else:
                        self.assert_fails(result, f"{folder / 'lib' / 'pdlc_profile.py'} differs from")

    def test_a_relative_guard_path_fails(self):
        self.copy_guard(self.tmp)
        command = shlex.join([sys.executable, "hooks/protected_bash_guard.py"])
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_fails(self.run_check(), "hooks/protected_bash_guard.py is a relative path")

    def test_the_guard_file_is_the_word_that_ends_with_its_name(self):
        command = f"echo protected_bash_guard.py-was-here >/dev/null; {self.guard_command}"
        self.write_settings(self.kit_settings, [self.guard_group(command)])
        self.assert_passes(self.run_check())

    def test_an_entry_that_shlex_cannot_split_fails(self):
        self.write_settings(self.kit_settings, [self.guard_group(f"{self.guard_command} 'unclosed")])
        self.assert_fails(self.run_check(), f"FAIL     {self.kit_settings}: cannot find the protected_bash_guard.py it runs")

    def test_a_missing_settings_file_fails(self):
        self.kit_settings.unlink()
        self.assert_fails(self.run_check(), f"FAIL     cannot read {self.kit_settings}")

    def test_a_settings_file_that_is_not_json_fails(self):
        self.kit_settings.write_text("{not json")
        self.assert_fails(self.run_check(), f"FAIL     cannot read {self.kit_settings}")

    def test_a_settings_file_of_the_wrong_shape_fails(self):
        for text in ('[]', '{"hooks": []}', '{"hooks": {"PreToolUse": {}}}', '{"hooks": {"PreToolUse": [5]}}'):
            with self.subTest(text=text):
                self.kit_settings.write_text(text)
                self.assert_fails(self.run_check(), f"FAIL     cannot read {self.kit_settings}")


class SettingsEnvTest(WfCheckTest):
    def set_env(self, path, env):
        settings = json.loads(path.read_text())
        settings["env"] = env
        path.write_text(json.dumps(settings))

    def test_an_env_that_hides_the_registry_is_not_blocked(self):
        self.set_env(self.kit_settings, {"PDLC_REGISTRY": str(self.tmp / "missing.toml")})
        result = self.run_check()
        self.assert_fails(result, f"{HOOKS_JSON}: ", f"(with the env of {self.kit_settings})")
        # The kit's own entry, and the plugin hook under the kit's env.
        self.assertEqual(result.stdout.count(outcome("NOT BLOCKED", LS_CALL) + " (exit 0)"), 2)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_an_env_path_that_breaks_the_plugin_hook_is_not_blocked(self):
        # The user entry calls an absolute python; hooks.json calls a bare python3.
        self.set_env(self.kit_settings, {"PATH": "/nowhere"})
        result = self.run_check()
        self.assert_fails(result, outcome("NOT BLOCKED", LS_CALL) + " (exit 127)")
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3)

    def test_a_harmless_env_runs_the_plugin_hook_under_each_env(self):
        self.set_env(self.kit_settings, {"FOO": "bar"})
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(f"{HOOKS_JSON}: "), 2)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 4)

    def test_the_same_env_in_two_files_runs_the_plugin_hook_once(self):
        for path in (self.user_settings, self.kit_settings):
            self.set_env(path, {"FOO": "bar"})
        result = self.run_check()
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(f"{HOOKS_JSON}: "), 1)
        self.assertIn(f"(with the env of {self.user_settings})", result.stdout)

    def test_a_bad_env_fails(self):
        for env in ({"FOO": 5}, ["FOO=bar"], "FOO=bar"):
            with self.subTest(env=env):
                self.set_env(self.kit_settings, env)
                self.assert_fails(self.run_check(), f"FAIL     cannot read {self.kit_settings}", '"env" must be')

    def test_settings_that_javascript_cannot_parse_fail(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                text = json.dumps({"hooks": {"PreToolUse": [self.guard_group()]}}).replace('"Bash|Monitor"', '"Bash|Monitor", "timeout": ' + constant)
                self.kit_settings.write_text(text)
                self.assert_fails(self.run_check(), f"FAIL     cannot read {self.kit_settings}", f"{constant} is not valid JSON")


class SettingsFlagTest(WfCheckTest):
    def test_settings_replaces_the_defaults(self):
        self.user_settings.unlink()
        (self.bin / "claude-kit").unlink()
        result = self.run_check("--settings", str(self.kit_settings))
        self.assert_passes(result)
        self.assertNotIn(str(self.user_settings), result.stdout)
        self.assertIn(f"{HOOKS_JSON}: ", result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_settings_can_be_given_twice(self):
        result = self.run_check("--settings", str(self.kit_settings), "--settings", str(self.user_settings))
        self.assert_passes(result)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3)

    def test_a_relative_settings_path_is_read_from_the_working_folder(self):
        result = self.run_check("--settings", "kit/settings.json")
        self.assert_passes(result)
        self.assertIn(f"{self.kit_settings}: ", result.stdout)

    def test_a_missing_settings_path_fails(self):
        self.assert_fails(self.run_check("--settings", str(self.tmp / "nope.json")), f"cannot read {self.tmp / 'nope.json'}")


class KitTest(WfCheckTest):
    def test_no_claude_kit_fails_and_says_to_pass_settings(self):
        (self.bin / "claude-kit").unlink()
        self.assert_fails(self.run_check(), "claude-kit", "testkit", "--settings")

    def test_a_kit_claude_kit_does_not_list_fails(self):
        self.workflow.write_text(WORKFLOW.replace('"testkit"', '"otherkit"'))
        self.assert_fails(self.run_check(), "otherkit", str(self.workflow), "--settings")

    def test_a_claude_kit_failure_fails_with_its_message(self):
        self.fake_claude_kit("", code=2, stderr="claude-kit: no kits defined")
        self.assert_fails(self.run_check(), "claude-kit: no kits defined", "--settings")

    def test_a_kit_that_is_not_a_string_fails(self):
        self.workflow.write_text(WORKFLOW.replace('"testkit"', "5"))
        self.assert_fails(self.run_check(), "kit", str(self.workflow))

    def test_a_profile_without_a_kit_checks_user_settings_only(self):
        self.workflow.write_text(WORKFLOW.replace('kit = "testkit"\n', ""))
        (self.bin / "claude-kit").unlink()
        result = self.run_check()
        self.assert_passes(result)
        self.assertNotIn(str(self.kit_settings), result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 2)

    def test_claude_kit_output_that_is_not_utf8_is_read(self):
        self.fake_claude_kit("")
        (self.tmp / "kits.out").write_bytes(b"caf\xe9\t/nowhere\t\t\n" + f"testkit\t{self.kit}\t\t\n".encode())
        self.assert_passes(self.run_check())

    def test_a_relative_kit_folder_fails(self):
        self.fake_claude_kit("testkit\tkit\t\t\n")
        self.assert_fails(self.run_check(), "'kit'", "not an absolute path", "--settings")

    def test_a_missing_user_settings_file_fails(self):
        self.user_settings.unlink()
        self.assert_fails(self.run_check(), f"cannot read {self.user_settings}")


class InstalledCopyTest(WfCheckTest):
    def test_a_differing_installed_copy_fails(self):
        base = self.claude / "hooks" / "pdlc"
        for folder, name in (("hooks", "protected_bash_guard.py"), ("lib", "pdlc_profile.py")):
            with self.subTest(name=name):
                copy = base / folder / name
                original = copy.read_bytes()
                copy.write_bytes(original + b"# changed\n")
                result = self.run_check()
                self.assert_fails(result, f"FAIL     {copy} differs from {REPO / folder / name}", "wf-init --install-guard")
                copy.write_bytes(original)

    def test_a_missing_installed_copy_fails(self):
        copy = self.claude / "hooks" / "pdlc" / "lib" / "pdlc_profile.py"
        copy.unlink()
        self.assert_fails(self.run_check(), f"FAIL     {copy} is not installed", "wf-init --install-guard")


class RegistryTest(WfCheckTest):
    def test_no_registry_fails(self):
        self.registry.unlink()
        self.assert_fails(self.run_check(), f"FAIL     no registry at {self.registry}", "nothing is protected")

    def test_a_broken_registry_fails(self):
        self.registry.write_text("not toml [")
        self.assert_fails(self.run_check(), "FAIL     ", "cannot parse", str(self.registry))

    def test_a_missing_profile_folder_fails(self):
        shutil.rmtree(self.profile)
        self.assert_fails(self.run_check(), "FAIL     ", f"wf-init --remove {self.profile}")

    def test_a_broken_workflow_fails(self):
        self.workflow.write_text('[[protected]]\nneedle = ""\n')
        self.assert_fails(self.run_check(), "FAIL     ", str(self.workflow))

    def test_a_needle_written_as_a_path_fails_and_is_not_repeated(self):
        for needle in ("~/vexley/zorb", "zorb/", "vexley/zorb", "~zorb", " ~/vexley/zorb "):
            with self.subTest(needle=needle):
                self.workflow.write_text(f'kit = "testkit"\n\n[[protected]]\nneedle = "{needle}"\n')
                result = self.run_check()
                self.assert_fails(result, f"FAIL     {self.workflow}: protected entry 1", "the folder's name, not its path")
                self.assertNotIn("zorb", result.stdout + result.stderr)
                self.assertNotIn("vexley", result.stdout + result.stderr)


class RulesTest(WfCheckTest):
    def test_rules_of_exactly_9000_characters_pass(self):
        self.rules.write_text("x" * 8999 + "\n")
        result = self.run_check()
        self.assert_passes(result)
        self.assertIn(f"{self.rules}: 9,000 characters", result.stdout)

    def test_rules_over_9000_characters_fail(self):
        self.rules.write_text("x" * 9000 + "\n")
        self.assert_fails(self.run_check(), f"FAIL     {self.rules} is 9,001 characters, over the 9,000")

    def test_characters_not_bytes_are_counted(self):
        self.rules.write_text("\u00e9" * 8999 + "\n", encoding="utf-8")
        self.assert_passes(self.run_check())

    def test_rules_that_are_a_fifo_fail_without_hanging(self):
        self.rules.unlink()
        os.mkfifo(self.rules)
        self.assert_fails(self.run_check(), f"FAIL     cannot read {self.rules}", "not a regular file")

    def test_missing_rules_fail(self):
        self.rules.unlink()
        self.assert_fails(self.run_check(), f"FAIL     cannot read {self.rules}")


class PlaceholderTest(WfCheckTest):
    def placeholder_fails(self, result):
        return [line for line in result.stdout.splitlines() if line.startswith("FAIL") and "placeholder" in line]

    def test_a_good_profile_reports_no_placeholders(self):
        result = self.run_check()
        self.assert_passes(result)
        self.assertIn(f"ok       {self.workflow}: no template placeholders", result.stdout)

    def fresh_profile(self):
        """A second profile made by wf-init --profile, still holding every template placeholder."""
        fresh, product = self.tmp / "agents" / "fresh", self.tmp / "fresh-product"
        product.mkdir()
        init = subprocess.run(
            [sys.executable, str(WF_INIT), "--profile", str(fresh), "--root", str(product)],
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=60,
        )
        self.assertEqual(init.returncode, 0, init.stderr)
        return fresh

    def assert_fresh_placeholders(self, result, fresh):
        workflow = fresh / "workflow.toml"
        self.assert_fails(
            result,
            f'FAIL     {workflow}: owner is still the template placeholder "<owner>"; fill it in',
            f'FAIL     {workflow}: kit is still the template placeholder "<kit>"; fill it in',
            f'FAIL     {workflow}: session_prefix is still the template placeholder "<prefix>"; fill it in',
            f'FAIL     {fresh / "workflow-rules.md"} still holds the template placeholder line "- <rule>"',
        )
        self.assertEqual(len(self.placeholder_fails(result)), 4, result.stdout)
        self.assertNotIn(f"ok       {workflow}: no template placeholders", result.stdout)
        self.assertIn(f"ok       {self.workflow}: no template placeholders", result.stdout)

    def test_a_template_fresh_profile_fails_once_per_placeholder(self):
        fresh = self.fresh_profile()
        self.assert_fresh_placeholders(self.run_check("--settings", str(self.user_settings)), fresh)

    def test_a_placeholder_kit_is_not_looked_up_so_the_other_checks_still_run(self):
        # The default run right after wf-init: the placeholder kit fails once, as a placeholder,
        # and the user settings, the real kit and the plugin hook are still checked.
        fresh = self.fresh_profile()
        result = self.run_check()
        self.assert_fresh_placeholders(result, fresh)
        self.assertEqual(result.stdout.count("FAIL"), 4, result.stdout)
        self.assertNotIn("claude-kit", result.stdout)
        for settings in (self.user_settings, self.kit_settings, HOOKS_JSON):
            self.assertIn(f"{settings}: ", result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3, result.stdout)
        # Placeholders are reported before any settings file, so a later failure cannot hide them.
        last_placeholder = max(result.stdout.index(line) for line in self.placeholder_fails(result))
        self.assertLess(last_placeholder, result.stdout.index(f"{self.user_settings}: "))

    def test_placeholders_in_tables_lists_and_protected_entries_are_named(self):
        self.workflow.write_text(
            'kit = "testkit"\nspec_files = ["SPEC.md", "<spec>"]\n\n[commands]\ntest = "<test command>"\n\n'
            f'[[protected]]\nneedle = "{NEEDLE}"\nmessage = "<what to do>"\n'
        )
        result = self.run_check()
        self.assert_fails(
            result,
            f'{self.workflow}: spec_files[1] is still the template placeholder "<spec>"',
            f'{self.workflow}: commands.test is still the template placeholder "<test command>"',
            f'{self.workflow}: protected[0].message is still the template placeholder "<what to do>"',
        )
        self.assertEqual(len(self.placeholder_fails(result)), 3, result.stdout)

    def test_a_placeholder_needle_still_gets_its_canary(self):
        self.workflow.write_text('kit = "testkit"\n\n[[protected]]\nneedle = "<folder-name>"\n')
        result = self.run_check()
        self.assert_fails(result, f'{self.workflow}: protected[0].needle is still the template placeholder "<folder-name>"')
        self.assertEqual(result.stdout.count(outcome("blocked", "ls <folder-name>")), 3, result.stdout)

    def test_angle_brackets_inside_other_text_and_empty_commands_pass(self):
        self.workflow.write_text(
            'kit = "testkit"\nowner = "a <b> c"\nsession_prefix = "<>"\n\n[commands]\ntest = ""\nlint = "<a> <b>"\n\n'
            f'[[protected]]\nneedle = "{NEEDLE}"\nmessage = "Use <this> instead."\n'
        )
        self.rules.write_text("# Rules\n\n- Never edit <generated> files.\n- <rule> is not a whole line here\n")
        self.assert_passes(self.run_check())

    def test_placeholders_print_beside_a_failed_lookup_of_another_profiles_kit(self):
        # The fixture profile's real kit is not listed, so the kit lookup fails and stops the
        # settings checks. Every placeholder line of the fresh profile must still be reported.
        fresh = self.fresh_profile()
        self.fake_claude_kit(f"otherkit\t{self.kit}\t\t\n")
        result = self.run_check()
        self.assert_fresh_placeholders(result, fresh)
        self.assertIn("kit 'testkit'", result.stdout)
        self.assertIn("is not listed by `claude-kit kits`", result.stdout)
        self.assertNotIn("kit '<kit>'", result.stdout)

    def test_a_kit_that_only_contains_a_placeholder_is_looked_up(self):
        self.workflow.write_text(f'kit = "x <kit>"\n\n[[protected]]\nneedle = "{NEEDLE}"\n')
        result = self.run_check()
        self.assert_fails(result, "kit 'x <kit>'", "is not listed by `claude-kit kits`")
        self.assertEqual(self.placeholder_fails(result), [], result.stdout)

    def test_a_placeholder_with_a_newline_is_reported_on_one_line(self):
        self.workflow.write_text(f'kit = "testkit"\nowner = "<a\\nb>"\n\n[[protected]]\nneedle = "{NEEDLE}"\n')
        result = self.run_check()
        self.assert_fails(result, f'FAIL     {self.workflow}: owner is still the template placeholder "<a\\nb>"; fill it in')
        self.assertEqual(len(self.placeholder_fails(result)), 1, result.stdout)

    def test_the_rule_placeholder_line_fails_with_surrounding_spaces(self):
        self.rules.write_text("# Rules\n\n  - <rule>  \n")
        result = self.run_check()
        self.assert_fails(result, f'FAIL     {self.rules} still holds the template placeholder line "- <rule>"')
        self.assertIn(f"ok       {self.rules}: ", result.stdout)

    def test_the_template_holds_the_rule_placeholder_line(self):
        # wf-check looks for this exact line, so the template must keep it.
        lines = (REPO / "templates" / "workflow-rules.md").read_text().splitlines()
        self.assertIn("- <rule>", lines)


class OnFailureTest(WfCheckTest):
    def on_failure_fail(self, value):
        return (
            f"FAIL     {self.kit_settings}: {self.guard_command}: onFailure is {value}; "
            'set "onFailure": "block" so Claude Code blocks the call when the guard cannot start'
        )

    def test_a_guard_entry_without_on_failure_fails_and_its_canaries_still_run(self):
        self.write_settings(self.kit_settings, [self.guard_group(onFailure=None)])
        result = self.run_check()
        self.assert_fails(result, self.on_failure_fail("missing"))
        self.assertEqual(result.stdout.count("FAIL"), 1, result.stdout)
        self.assertEqual(result.stdout.count(outcome("blocked", LS_CALL)), 3, result.stdout)

    def test_an_entry_with_another_problem_also_reports_a_missing_on_failure(self):
        self.write_settings(self.kit_settings, [self.guard_group(onFailure=None, **{"async": True})])
        result = self.run_check()
        self.assert_fails(result, self.on_failure_fail("missing"), f"{self.kit_settings}: {self.guard_command}: has 'async'")
        self.assertIn("wf-check: 2 problems", result.stdout)

    def test_on_failure_values_other_than_block_fail(self):
        for value, shown in [("continue", '"continue"'), ("Block", '"Block"'), (True, "true"), ("", '""')]:
            with self.subTest(value=value):
                self.write_settings(self.kit_settings, [self.guard_group(onFailure=value)])
                self.assert_fails(self.run_check(), self.on_failure_fail(shown))

    def test_on_failure_block_passes_in_every_file(self):
        result = self.run_check()
        self.assert_passes(result)
        self.assertNotIn("onFailure", result.stdout)


class CommandLineTest(WfCheckTest):
    def test_help_names_the_flag_the_defaults_and_the_variables(self):
        result = self.run_check("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("--settings", "claude-kit kits", "hooks.json", "PDLC_REGISTRY", "PDLC_HOME", "9,000", "placeholder", "- <rule>", "is not looked up", 'onFailure "block"'):
            self.assertIn(text, result.stdout)

    def test_an_unknown_argument_is_a_usage_error(self):
        self.assertEqual(self.run_check("--nope").returncode, 2)

    def test_is_an_executable_python_script(self):
        self.assertTrue(os.access(WF_CHECK, os.X_OK))
        self.assertEqual(WF_CHECK.read_text().splitlines()[0], "#!/usr/bin/env python3")

    def test_a_relative_pdlc_home_fails(self):
        result = self.run_check(env=self.env(PDLC_HOME="relative/home"))
        self.assert_fails(result, "PDLC_HOME")

    def test_an_old_interpreter_says_so(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            "sys.argv = ['wf-check', '--help']\n"
            f"runpy.run_path({str(WF_CHECK)!r}, run_name='__main__')\n"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs Python 3.11 or later, found 3.9", result.stderr)


if __name__ == "__main__":
    unittest.main()
