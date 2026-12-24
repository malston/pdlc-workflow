"""Tests for bin/wf-init: profile setup, registry entries, and the user-level guard install."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WF_INIT = REPO / "bin" / "wf-init"
GUARD = REPO / "hooks" / "protected_bash_guard.py"
LIB = REPO / "lib" / "pdlc_profile.py"
TEMPLATES = REPO / "templates"
STATE_FILES = ["handoff.md", "carry-forward.md", "rulings.md"]
PROFILE_FILES = ["workflow.toml", "workflow-rules.md", "decisions.md"]
sys.path.insert(0, str(REPO / "lib"))

import pdlc_profile  # noqa: E402


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t", *args], cwd=cwd, check=True, capture_output=True
    )


def bash_call(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(extra)
    return env


class WfInitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.registry = self.tmp / "config" / "profiles.toml"
        self.product = self.tmp / "product"
        self.agents = self.tmp / "agents"
        for repo in (self.product, self.agents):
            repo.mkdir()
            git(repo, "init", "-q")
        self.profile = self.agents / "project"

    def env(self, **extra):
        return clean_env(
            HOME=str(self.home), PDLC_REGISTRY=str(self.registry), PDLC_HOME=str(self.home / ".claude"), **extra
        )

    def run_init(self, *args, cwd=None, env=None):
        return subprocess.run(
            [sys.executable, str(WF_INIT), *args],
            capture_output=True,
            text=True,
            env=env or self.env(),
            cwd=cwd or self.tmp,
            timeout=60,
        )

    def init_profile(self, *roots):
        roots = roots or (self.product, self.agents)
        args = ["--profile", str(self.profile)]
        for root in roots:
            args += ["--root", str(root)]
        result = self.run_init(*args)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(result.stderr, "")
        return result

    def assert_fails(self, result, *fragments):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stderr.startswith("wf-init: "), result.stderr)
        for fragment in fragments:
            self.assertIn(fragment, result.stderr)

    def workflow(self):
        return tomllib.loads((self.profile / "workflow.toml").read_text())

    def exclude_lines(self, repo):
        return (repo / ".git" / "info" / "exclude").read_text().splitlines()

    def run_guard(self, command):
        return subprocess.run(
            [sys.executable, str(GUARD)],
            input=bash_call(command),
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=60,
        )


class ProfileTest(WfInitTest):
    def test_creates_the_profile_files_from_the_templates(self):
        self.init_profile()
        for name in ["workflow-rules.md", "decisions.md"]:
            self.assertEqual((self.profile / name).read_text(), (TEMPLATES / name).read_text())
        self.assertTrue((self.profile / "workflow.toml").is_file())

    def test_fills_in_product_repo_and_decision_log(self):
        self.init_profile()
        workflow = self.workflow()
        self.assertEqual(workflow["product_repo"], str(self.product))
        self.assertEqual(workflow["decision_log"], str(self.profile / "decisions.md"))
        self.assertEqual(workflow["state_dir"], ".claude/advisor")
        self.assertEqual(workflow["commands"]["test"], "")

    def test_the_new_profile_loads_and_protects_nothing(self):
        self.init_profile()
        profiles = pdlc_profile.load_registry(self.registry)
        self.assertEqual(profiles, [pdlc_profile.Profile(self.profile, (self.product, self.agents))])
        self.assertEqual(pdlc_profile.protected_entries(profiles), [])
        self.assertEqual(self.run_guard("git status").returncode, 0)

    def test_creates_the_state_files_in_the_product_repo(self):
        self.init_profile()
        for name in STATE_FILES:
            self.assertEqual(
                (self.product / ".claude" / "advisor" / name).read_text(), (TEMPLATES / name).read_text()
            )
        self.assertFalse((self.agents / ".claude").exists())

    def test_the_templates_state_the_logging_rule(self):
        handoff = (TEMPLATES / "handoff.md").read_text()
        self.assertIn("Current state only", handoff)
        self.assertIn("never append", handoff)
        self.assertIn("handoff-archive-YYYY-MM-DD.md", handoff)
        decisions = (TEMPLATES / "decisions.md").read_text()
        self.assertIn("Real decisions and the owner's rulings that span tasks", decisions)
        self.assertIn("Never record merges, branch deletions or cleanup", decisions)

    def test_the_decision_log_template_has_the_coordinators_entry_format(self):
        coordinator = (REPO / "agents" / "coordinator.md").read_text()
        self.assertIn("one bullet each: `- HH:MM`", coordinator)
        self.assertIn("the newest is at the bottom", coordinator)
        decisions = (TEMPLATES / "decisions.md").read_text()
        self.assertRegex(decisions, r"(?m)^- HH:MM Context\. Decision\. Why\.$")
        self.assertNotIn("### ", decisions)
        self.assertIn("newest at the bottom", decisions)

    def test_excludes_the_state_dir_once_in_each_git_root(self):
        self.init_profile()
        self.init_profile()
        for repo in (self.product, self.agents):
            self.assertEqual(self.exclude_lines(repo).count("/.claude/advisor"), 1)

    def test_git_ignores_the_state_dir_and_a_builder_worktrees_link_to_it(self):
        # The coordinator links the state folder into each builder worktree. Git
        # does not count a link as a folder, so a line ending in "/" misses it.
        self.init_profile()
        self.assert_git_ignores_the_state_dir_and_its_link()

    def test_a_rerun_fixes_a_project_set_up_with_the_folder_only_line(self):
        exclude = self.product / ".git" / "info" / "exclude"
        exclude.write_text("/.claude/advisor/\n")  # what wf-init wrote before
        self.init_profile()
        self.assertEqual(exclude.read_text(), "/.claude/advisor/\n/.claude/advisor\n")
        self.assert_git_ignores_the_state_dir_and_its_link()

    def assert_git_ignores_the_state_dir_and_its_link(self):
        git(self.product, "commit", "-q", "--allow-empty", "-m", "first")
        worktree = self.tmp / "builder"
        git(self.product, "worktree", "add", "-q", "--detach", str(worktree))
        (worktree / ".claude").mkdir()
        (worktree / ".claude" / "advisor").symlink_to(self.product / ".claude" / "advisor")
        for checkout in (self.product, worktree):
            status = subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=all"],
                cwd=checkout,
                capture_output=True,
                text=True,
                env=clean_env(),
            )
            self.assertEqual((status.returncode, status.stdout), (0, ""), checkout)

    def test_keeps_the_lines_already_in_an_exclude_file(self):
        exclude = self.product / ".git" / "info" / "exclude"
        exclude.write_text("*.log")  # no final newline
        self.init_profile()
        self.assertEqual(exclude.read_text(), "*.log\n/.claude/advisor\n")

    def test_a_rerun_changes_nothing(self):
        self.init_profile()
        created = [self.profile / n for n in PROFILE_FILES] + [
            self.product / ".claude" / "advisor" / n for n in STATE_FILES
        ]
        for path in created:
            if path.name != "workflow.toml":
                path.write_text("mine\n")
        before = {p: p.read_bytes() for p in created + [self.registry]}
        excludes = [self.exclude_lines(r) for r in (self.product, self.agents)]
        result = self.init_profile()
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual([self.exclude_lines(r) for r in (self.product, self.agents)], excludes)
        self.assertNotIn("created", result.stdout)

    def test_a_rerun_uses_an_edited_state_dir(self):
        self.init_profile()
        workflow = self.profile / "workflow.toml"
        workflow.write_text(workflow.read_text().replace('".claude/advisor"', '".pm/state"'))
        self.init_profile()
        self.assertTrue((self.product / ".pm" / "state" / "handoff.md").is_file())
        self.assertIn("/.pm/state", self.exclude_lines(self.product))

    def test_a_rerun_with_other_roots_updates_the_entry(self):
        self.init_profile()
        self.init_profile(self.product)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [{"path": str(self.profile), "roots": [str(self.product)]}])

    def test_a_rerun_updates_an_entry_written_with_tilde(self):
        (self.home / "agents-link").symlink_to(self.agents)
        self.profile.mkdir()
        pdlc_profile.write_registry([{"path": "~/agents-link/project", "roots": ["/old"]}], self.registry)
        result = self.init_profile(self.product)
        self.assertIn(f"updated {self.profile}", result.stdout)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [{"path": str(self.profile), "roots": [str(self.product)]}])

    def test_keeps_other_registry_entries(self):
        other = self.tmp / "other-profile"
        other.mkdir()
        (other / "workflow.toml").write_text("")
        pdlc_profile.write_registry([{"path": str(other), "roots": ["~/elsewhere"]}], self.registry)
        self.init_profile()
        self.assertEqual(
            pdlc_profile.read_registry(self.registry),
            [
                {"path": str(other), "roots": ["~/elsewhere"]},
                {"path": str(self.profile), "roots": [str(self.product), str(self.agents)]},
            ],
        )

    def test_relative_paths_are_resolved_from_the_working_folder(self):
        result = self.run_init("--profile", "agents/project", "--root", "product", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [{"path": str(self.profile), "roots": [str(self.product)]}])

    def test_a_worktree_root_excludes_in_the_main_repo(self):
        git(self.product, "commit", "-q", "--allow-empty", "-m", "first")
        worktree = self.tmp / "product-wt"
        git(self.product, "worktree", "add", "-q", str(worktree))
        self.init_profile(worktree)
        self.assertIn("/.claude/advisor", self.exclude_lines(self.product))
        self.assertTrue((worktree / ".claude" / "advisor" / "handoff.md").is_file())

    def test_a_root_that_is_not_a_git_repo_is_skipped(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        result = self.init_profile(self.product, plain)
        self.assertIn(f"skipped {plain}: not a git repo", result.stdout)
        self.assertFalse((plain / ".git").exists())

    def test_a_missing_root_is_an_error_and_changes_nothing(self):
        result = self.run_init("--profile", str(self.profile), "--root", str(self.tmp / "nope"))
        self.assert_fails(result, str(self.tmp / "nope"))
        self.assertFalse(self.profile.exists())
        self.assertFalse(self.registry.exists())

    def test_a_broken_registry_is_an_error_and_changes_nothing(self):
        self.registry.parent.mkdir()
        self.registry.write_text("not toml [")
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "cannot parse")
        self.assertFalse(self.profile.exists())

    def test_a_broken_workflow_is_not_registered(self):
        self.profile.mkdir()
        (self.profile / "workflow.toml").write_text("not toml [")
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "cannot parse", "not registered")
        self.assertFalse(self.registry.exists())
        self.assertEqual((self.profile / "workflow.toml").read_text(), "not toml [")

    def test_a_bad_protected_entry_is_not_registered(self):
        self.init_profile()
        self.registry.unlink()
        workflow = self.profile / "workflow.toml"
        workflow.write_text(workflow.read_text() + '\n[[protected]]\nneedle = ""\n')
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "needle must be", "not registered")
        self.assertFalse(self.registry.exists())

    def test_a_state_dir_outside_the_product_repo_is_not_registered(self):
        self.init_profile()
        self.registry.unlink()
        workflow = self.profile / "workflow.toml"
        template = workflow.read_text()
        for bad in ['"/abs/state"', '"../state"', '"a/../../state"', "3", '"*"', '"a\\nb"', '"a b"', '"[x]"', '""']:
            with self.subTest(state_dir=bad):
                workflow.write_text(template.replace('".claude/advisor"', bad))
                result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
                self.assert_fails(result, "state_dir", "not registered")
                self.assertFalse(self.registry.exists())

    def test_a_bad_product_repo_is_not_registered(self):
        self.init_profile()
        self.registry.unlink()
        workflow = self.profile / "workflow.toml"
        template = workflow.read_text()
        line = f"product_repo = {pdlc_profile.toml_string(str(self.product))}"
        # "product" exists from the run's working folder, so only the absolute check refuses it.
        for bad in ['"product"', '"relative/repo"', "3", pdlc_profile.toml_string(str(self.tmp / "nope"))]:
            with self.subTest(product_repo=bad):
                workflow.write_text(template.replace(line, f"product_repo = {bad}"))
                result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
                self.assert_fails(result, "product_repo", "not registered")
                self.assertFalse(self.registry.exists())

    def test_a_broken_workflow_of_a_registered_profile_says_the_guard_blocks(self):
        self.init_profile()
        (self.profile / "workflow.toml").write_text("not toml [")
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "cannot parse", "is registered", "blocks every Bash call", f"wf-init --remove {self.profile}")
        self.assertNotIn("not registered", result.stderr)

    def test_a_registry_with_wrong_types_is_a_one_line_error(self):
        self.registry.parent.mkdir()
        self.registry.write_text('[[profile]]\npath = 5\nroots = ["/r"]\n')
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "path must be a string")
        self.assertNotIn("Traceback", result.stderr)

    def test_an_exclude_file_that_is_not_utf8_is_a_one_line_error(self):
        (self.product / ".git" / "info" / "exclude").write_bytes(b"caf\xe9\n")
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "not UTF-8")
        self.assertNotIn("Traceback", result.stderr)

    def test_a_profile_folder_under_a_file_is_a_one_line_error(self):
        blocker = self.tmp / "blocker"
        blocker.write_text("")
        result = self.run_init("--profile", str(blocker / "project"), "--root", str(self.product))
        self.assert_fails(result)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.registry.exists())

    def test_a_subfolder_root_excludes_its_own_state_dir(self):
        mono = self.tmp / "mono"
        sub = mono / "services" / "prod"
        sub.mkdir(parents=True)
        git(mono, "init", "-q")
        self.init_profile(sub)
        self.assertIn("/services/prod/.claude/advisor", self.exclude_lines(mono))
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=mono, capture_output=True, text=True, env=clean_env()
        )
        self.assertEqual(status.stdout, "")

    def test_pattern_characters_in_a_subfolder_name_are_escaped(self):
        # Unescaped, each line would hide the sibling, or miss the root's own state files.
        cases = [("svc*1", "svc-other-1"), ("svc?1", "svcX1"), ("svc[1]", "svc1"), ("svc\\1", "svc1")]
        for number, (name, sibling) in enumerate(cases):
            with self.subTest(folder=name):
                mono = self.tmp / f"mono{number}"
                for folder in (mono / name, mono / sibling):
                    (folder / ".claude" / "advisor").mkdir(parents=True)
                (mono / sibling / ".claude" / "advisor" / "keep.md").write_text("tracked elsewhere\n")
                git(mono, "init", "-q")
                self.init_profile(mono / name)
                escaped = "".join("\\" + char if char in "\\*?[" else char for char in name)
                self.assertIn(f"/{escaped}/.claude/advisor", self.exclude_lines(mono))
                status = subprocess.run(
                    ["git", "status", "--porcelain", "--untracked-files=all"],
                    cwd=mono,
                    capture_output=True,
                    text=True,
                    env=clean_env(),
                )
                self.assertEqual(status.stdout, f"?? {sibling}/.claude/advisor/keep.md\n")

    def test_state_files_follow_an_edited_product_repo_and_are_excluded_there(self):
        self.init_profile()
        other = self.tmp / "other-repo"
        other.mkdir()
        git(other, "init", "-q")
        workflow = self.profile / "workflow.toml"
        workflow.write_text(
            workflow.read_text().replace(
                f"product_repo = {pdlc_profile.toml_string(str(self.product))}",
                f"product_repo = {pdlc_profile.toml_string(str(other))}",
            )
        )
        self.init_profile()
        self.assertTrue((other / ".claude" / "advisor" / "handoff.md").is_file())
        self.assertIn("/.claude/advisor", self.exclude_lines(other))

    def test_git_variables_from_the_environment_are_ignored(self):
        result = self.run_init(
            "--profile", str(self.profile), "--root", str(self.product), env=self.env(GIT_DIR=str(self.agents / ".git"))
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/.claude/advisor", self.exclude_lines(self.product))
        self.assertFalse((self.agents / ".git" / "info" / "exclude").read_text().count("/.claude/advisor"))

    def test_an_updated_entry_keeps_its_place(self):
        first, last = self.tmp / "first", self.tmp / "last"
        for folder in (first, last):
            folder.mkdir()
            (folder / "workflow.toml").write_text("")
        self.profile.mkdir()
        pdlc_profile.write_registry(
            [
                {"path": str(first), "roots": ["/a"]},
                {"path": str(self.profile), "roots": ["/old"]},
                {"path": str(last), "roots": ["/b"]},
            ],
            self.registry,
        )
        self.init_profile(self.product)
        self.assertEqual(
            [e["path"] for e in pdlc_profile.read_registry(self.registry)], [str(first), str(self.profile), str(last)]
        )

    def test_concurrent_runs_keep_every_entry_and_one_exclude_line(self):
        profiles = [self.agents / f"project-{n}" for n in range(8)]
        runs = [
            subprocess.Popen(
                [sys.executable, str(WF_INIT), "--profile", str(p), "--root", str(self.product)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.env(),
                cwd=self.tmp,
            )
            for p in profiles
        ]
        for run in runs:
            out, err = run.communicate(timeout=120)
            self.assertEqual(run.returncode, 0, err)
        self.assertEqual(
            sorted(e["path"] for e in pdlc_profile.read_registry(self.registry)), sorted(str(p) for p in profiles)
        )
        self.assertEqual(self.exclude_lines(self.product).count("/.claude/advisor"), 1)

    def test_another_broken_entry_is_reported_after_registering(self):
        gone = self.tmp / "gone"
        pdlc_profile.write_registry([{"path": str(gone), "roots": ["/x"]}], self.registry)
        result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
        self.assert_fails(result, "blocks every Bash call", f"wf-init --remove {gone}")
        self.assertEqual(len(pdlc_profile.read_registry(self.registry)), 2)


class RemoveTest(WfInitTest):
    def test_removes_the_entry_and_keeps_the_others(self):
        other = self.tmp / "other-profile"
        other.mkdir()
        (other / "workflow.toml").write_text("")
        pdlc_profile.write_registry([{"path": str(other), "roots": ["/x"]}], self.registry)
        self.init_profile(self.product)
        result = self.run_init("--remove", str(self.profile))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"removed {self.profile} from {self.registry}", result.stdout)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [{"path": str(other), "roots": ["/x"]}])

    def test_removing_a_profile_whose_folder_is_gone_unblocks_the_guard(self):
        self.init_profile()
        shutil.rmtree(self.profile)
        blocked = self.run_guard("git status")
        self.assertEqual(blocked.returncode, 2)
        self.assertIn(f"wf-init --remove {self.profile}", blocked.stderr)
        result = self.run_init("--remove", str(self.profile))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.run_guard("git status").returncode, 0)

    def test_matches_through_a_symlink_and_tilde(self):
        self.init_profile()
        (self.home / "agents-link").symlink_to(self.agents)
        result = self.run_init("--remove", "~/agents-link/project")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [])

    def test_matches_an_entry_written_with_tilde_and_a_symlink(self):
        self.profile.mkdir()
        (self.home / "agents-link").symlink_to(self.agents)
        pdlc_profile.write_registry([{"path": "~/agents-link/project", "roots": ["/x"]}], self.registry)
        result = self.run_init("--remove", str(self.profile))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [])

    def test_remove_waits_for_the_registry_lock(self):
        self.init_profile()
        import fcntl

        lock = self.registry.with_name("profiles.toml.lock")
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            run = subprocess.Popen(
                [sys.executable, str(WF_INIT), "--remove", str(self.profile)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=self.env(),
                cwd=self.tmp,
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                run.wait(timeout=1)
            self.assertEqual(len(pdlc_profile.read_registry(self.registry)), 1)
        out, err = run.communicate(timeout=60)
        self.assertEqual(run.returncode, 0, err)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [])

    def test_an_unregistered_folder_says_so(self):
        self.init_profile()
        result = self.run_init("--remove", str(self.tmp / "other"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{self.tmp / 'other'} is not registered in {self.registry}", result.stdout)
        self.assertEqual(len(pdlc_profile.read_registry(self.registry)), 1)

    def test_no_registry_says_so(self):
        result = self.run_init("--remove", str(self.profile))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("is not registered", result.stdout)
        self.assertFalse(self.registry.exists())

    def test_a_broken_registry_is_an_error(self):
        self.registry.parent.mkdir()
        self.registry.write_text("not toml [")
        self.assert_fails(self.run_init("--remove", str(self.profile)), "cannot parse")


class InstallGuardTest(WfInitTest):
    def installed(self, home=None):
        base = (home or self.home / ".claude") / "hooks" / "pdlc"
        return base / "hooks" / "protected_bash_guard.py", base / "lib" / "pdlc_profile.py"

    def settings_entry(self, result):
        start = result.stdout.index("\n{") + 1
        return json.loads(result.stdout[start:])

    def fake_python(self, version, folder="bin"):
        path = self.tmp / folder / "python3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\necho {version}\n")
        path.chmod(0o755)
        return path

    def test_copies_the_guard_and_lib_byte_for_byte(self):
        result = self.run_init("--install-guard")
        self.assertEqual(result.returncode, 0, result.stderr)
        guard, lib = self.installed()
        self.assertEqual(guard.read_bytes(), GUARD.read_bytes())
        self.assertEqual(lib.read_bytes(), LIB.read_bytes())

    def test_home_defaults_to_dot_claude(self):
        env = self.env()
        del env["PDLC_HOME"]
        result = self.run_init("--install-guard", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.installed(self.home / ".claude")[0].is_file())

    def test_prints_a_settings_entry_with_an_absolute_python(self):
        result = self.run_init("--install-guard")
        entry = self.settings_entry(result)
        self.assertEqual(entry["matcher"], "Bash|Monitor")
        [hook] = entry["hooks"]
        self.assertEqual(hook["type"], "command")
        self.assertEqual(shlex.split(hook["command"]), [sys.executable, str(self.installed()[0])])
        self.assertIn('"PreToolUse"', result.stdout)

    def test_the_entry_blocks_when_the_hook_cannot_start(self):
        # Without onFailure "block", Claude Code lets the call run when the interpreter is gone.
        [hook] = self.settings_entry(self.run_init("--install-guard"))["hooks"]
        self.assertEqual(hook["onFailure"], "block")
        self.assertEqual(set(hook), {"type", "command", "onFailure"})

    def test_names_the_settings_file_in_pdlc_home(self):
        other = self.tmp / "other-claude"
        env = self.env()
        env["PDLC_HOME"] = str(other)
        result = self.run_init("--install-guard", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'under "hooks" in {other / "settings.json"}\n', result.stdout)
        self.assertNotIn("~/.claude", result.stdout)

    def test_the_printed_command_runs_the_installed_guard(self):
        self.init_profile()
        workflow = self.profile / "workflow.toml"
        workflow.write_text(workflow.read_text() + '\n[[protected]]\nneedle = "vault-x"\nvariable = "VAULT_X"\n')
        command = self.settings_entry(self.run_init("--install-guard"))["hooks"][0]["command"]
        for call, code in [("ls vault-x", 2), ("echo $VAULT_X", 2), ("git status", 0)]:
            with self.subTest(call=call):
                result = subprocess.run(
                    command, shell=True, input=bash_call(call), capture_output=True, text=True, env=self.env(), timeout=60
                )
                self.assertEqual(result.returncode, code, result.stderr)

    def test_python_is_version_checked_before_anything_is_copied(self):
        old = self.fake_python("3.9")
        result = self.run_init("--install-guard", "--python", str(old))
        self.assert_fails(result, "3.11", "3.9", str(old))
        self.assertFalse(self.installed()[0].exists())

    def test_a_missing_python_is_an_error(self):
        self.assert_fails(self.run_init("--install-guard", "--python", str(self.tmp / "nope")), str(self.tmp / "nope"))

    def test_a_bare_python_name_becomes_an_absolute_path(self):
        fake = self.fake_python("3.12")
        env = self.env(PATH=f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
        result = self.run_init("--install-guard", "--python", "python3", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(shlex.split(self.settings_entry(result)["hooks"][0]["command"])[0], str(fake))

    def test_a_relative_python_path_becomes_absolute(self):
        fake = self.fake_python("3.12")
        result = self.run_init("--install-guard", "--python", "bin/python3", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(shlex.split(self.settings_entry(result)["hooks"][0]["command"])[0], str(fake))

    def test_a_relative_pdlc_home_is_an_error(self):
        env = self.env()
        env["PDLC_HOME"] = "relative/home"
        result = self.run_init("--install-guard", env=env)
        self.assert_fails(result, "PDLC_HOME")
        self.assertFalse((self.tmp / "relative").exists())

    def test_a_python_path_with_spaces_is_quoted(self):
        fake = self.fake_python("3.13", folder="dir with space")
        result = self.run_init("--install-guard", "--python", str(fake))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(shlex.split(self.settings_entry(result)["hooks"][0]["command"])[0], str(fake))

    def test_a_rerun_replaces_read_only_copies(self):
        self.run_init("--install-guard")
        guard, lib = self.installed()
        for path in (guard, lib):
            path.write_text("old\n")
            path.chmod(0o444)
        result = self.run_init("--install-guard")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(guard.read_bytes(), GUARD.read_bytes())
        self.assertEqual(lib.read_bytes(), LIB.read_bytes())

    def test_a_rerun_replaces_old_copies(self):
        self.run_init("--install-guard")
        guard, lib = self.installed()
        guard.write_text("old\n")
        lib.write_text("old\n")
        self.assertEqual(self.run_init("--install-guard").returncode, 0)
        self.assertEqual(guard.read_bytes(), GUARD.read_bytes())
        self.assertEqual(lib.read_bytes(), LIB.read_bytes())


class CommandLineTest(WfInitTest):
    def test_help_names_every_mode_and_variable(self):
        result = self.run_init("--help")
        self.assertEqual(result.returncode, 0)
        for word in ["--profile", "--root", "--install-guard", "--python", "--remove", "PDLC_REGISTRY", "PDLC_HOME"]:
            self.assertIn(word, result.stdout)
        for word in ["$PDLC_HOME/settings.json", 'onFailure "block"']:
            self.assertIn(word, result.stdout)

    def test_needs_exactly_one_mode(self):
        for args in [[], ["--install-guard", "--remove", "/x"]]:
            with self.subTest(args=args):
                self.assertEqual(self.run_init(*args).returncode, 2)

    def test_no_arguments_point_a_new_project_to_wf_start(self):
        result = self.run_init()
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("one of the arguments --profile --install-guard --remove is required", result.stderr)
        self.assertIn("To set up a new project, run `wf-start --kit <kit>` in its folder.", result.stderr)

    def test_other_wrong_arguments_do_not_mention_wf_start(self):
        for args in (["--root", "/x"], ["--python", "/x"], ["--profile", "/x"], ["--nope"]):
            with self.subTest(args=args):
                result = self.run_init(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertNotIn("wf-start", result.stderr)

    def test_profile_needs_a_root(self):
        self.assertEqual(self.run_init("--profile", str(self.profile)).returncode, 2)

    def test_root_and_python_belong_to_their_modes(self):
        self.assertEqual(self.run_init("--remove", "/x", "--root", "/y").returncode, 2)
        self.assertEqual(self.run_init("--remove", "/x", "--python", "/y").returncode, 2)

    def test_is_an_executable_python_script(self):
        self.assertTrue(os.access(WF_INIT, os.X_OK))
        self.assertEqual(WF_INIT.read_text().splitlines()[0], "#!/usr/bin/env python3")

    def test_an_old_interpreter_says_so(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            "sys.argv = ['wf-init', '--help']\n"
            f"runpy.run_path({str(WF_INIT)!r}, run_name='__main__')\n"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs Python 3.11 or later, found 3.9", result.stderr)


if __name__ == "__main__":
    unittest.main()
