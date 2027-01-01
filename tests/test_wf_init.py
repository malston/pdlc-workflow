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
WF_CHECK = REPO / "bin" / "wf-check"
GUARD = REPO / "hooks" / "protected_bash_guard.py"
LIB = REPO / "lib" / "pdlc_profile.py"
TEMPLATES = REPO / "templates"
STATE_FILES = ["handoff.md", "carry-forward.md", "rulings.md"]
PROFILE_FILES = ["workflow.toml", "workflow-rules.md", "decisions.md"]
# The installed guard in a guard entry, when PDLC_HOME is in the home folder.
GUARD_WORD = "~/.claude/hooks/pdlc/hooks/protected_bash_guard.py"
sys.path.insert(0, str(REPO / "lib"))

import pdlc_profile  # noqa: E402
import pdlc_settings  # noqa: E402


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

    def installed(self, home=None):
        base = (home or self.home / ".claude") / "hooks" / "pdlc"
        return base / "hooks" / "protected_bash_guard.py", base / "lib" / "pdlc_profile.py"

    def settings_entry(self, result):
        start = result.stdout.index("\n{") + 1
        return json.loads(result.stdout[start:])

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

    def test_a_needle_written_as_a_path_is_not_registered_or_repeated(self):
        self.init_profile()
        self.registry.unlink()
        workflow = self.profile / "workflow.toml"
        template = workflow.read_text()
        for needle in ("~/vexley/zorb", "zorb/", "vexley/zorb", "~zorb", " ~/vexley/zorb "):
            with self.subTest(needle=needle):
                workflow.write_text(f'{template}\n[[protected]]\nneedle = "{needle}"\n')
                result = self.run_init("--profile", str(self.profile), "--root", str(self.product))
                self.assert_fails(result, f"{workflow}: protected entry 1", "the folder's name, not its path", "not registered")
                self.assertFalse(self.registry.exists())
                self.assertNotIn("zorb", result.stdout + result.stderr)
                self.assertNotIn("vexley", result.stdout + result.stderr)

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
        self.assertEqual(hook["command"], f"{shlex.quote(sys.executable)} {GUARD_WORD}")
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


class HomeFolderEntryTest(WfInitTest):
    """The entry has the home folder as ~/, so that one settings.json works on computers whose home folders differ."""

    def setUp(self):
        super().setUp()
        profile = self.tmp / "profile"
        profile.mkdir()
        (profile / "workflow.toml").write_text('[[protected]]\nneedle = "vault-x"\n')
        (profile / "workflow-rules.md").write_text("- Keep out.\n")
        pdlc_profile.write_registry([{"path": str(profile), "roots": [str(self.product)]}], self.registry)

    def home_env(self, home, **extra):
        return {**self.env(), "HOME": str(home), "PDLC_HOME": str(Path(home) / ".claude"), **extra}

    def python_at(self, path, runs="", python=sys.executable):
        """An interpreter at path, which starts this one."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'#!/bin/sh\nexec {shlex.quote(python)} {runs} "$@"\n')
        path.chmod(0o755)
        return path

    def printed_hook(self, python, env):
        result = self.run_init("--install-guard", "--python", str(python), env=env)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        [hook] = self.settings_entry(result)["hooks"]
        return hook

    def call(self, command, call, env, cwd=None, shell="/bin/sh"):
        """Run a guard entry's command the way Claude Code does."""
        return subprocess.run(
            [shell, "-c", command], input=bash_call(call), capture_output=True, text=True, env=env, cwd=cwd, timeout=60
        )

    def assert_guards(self, command, env):
        refused = self.call(command, "ls vault-x", env)
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertTrue(refused.stderr.startswith("Refused: this command names a protected folder"), refused.stderr)
        allowed = self.call(command, "git status", env)
        self.assertEqual((allowed.returncode, allowed.stdout, allowed.stderr), (0, "", ""))

    def test_each_path_in_the_home_folder_starts_with_a_tilde(self):
        inside, outside = self.python_at(self.home / "py" / "python3"), self.python_at(self.tmp / "py" / "python3")
        elsewhere = self.tmp / "claude"
        guard_elsewhere = elsewhere / "hooks" / "pdlc" / "hooks" / "protected_bash_guard.py"
        for python, claude, command in (
            (inside, self.home / ".claude", f"~/py/python3 {GUARD_WORD}"),
            (outside, self.home / ".claude", f"{outside} {GUARD_WORD}"),
            (inside, elsewhere, f"~/py/python3 {guard_elsewhere}"),
            (outside, elsewhere, f"{outside} {guard_elsewhere}"),
        ):
            with self.subTest(command=command):
                env = self.env() | {"PDLC_HOME": str(claude)}
                self.assertEqual(self.printed_hook(python, env)["command"], command)
                self.assert_guards(command, env)

    def test_spaces_and_shell_characters_work_in_the_home_folder_and_after_it(self):
        for name in ("sam", "sam smith", "sam's $HOME * `x` \"y\" & ~ (z);"):
            for folder, word in (
                ("py", "~/py/python3"),
                ("my py", "~/'my py/python3'"),
                ("a $HOME * `x` \"y\" & ~ (z);", "~/'a $HOME * `x` \"y\" & ~ (z);/python3'"),
            ):
                with self.subTest(home=name, folder=folder):
                    home = self.tmp / "homes" / name
                    home.mkdir(parents=True, exist_ok=True)
                    command = self.printed_hook(self.python_at(home / folder / "python3"), self.home_env(home))["command"]
                    self.assertEqual(command, f"{word} {GUARD_WORD}")
                    self.assert_guards(command, self.home_env(home))

    def test_an_unusable_home_gets_full_paths(self):
        python = self.python_at(self.home / "py" / "python3")
        for home in (None, "", "home", "home/sam", "/"):
            with self.subTest(home=home):
                env = self.home_env(self.home) | ({} if home is None else {"HOME": home})
                if home is None:
                    del env["HOME"]
                command = self.printed_hook(python, env)["command"]
                self.assertEqual(command, f"{python} {self.installed()[0]}")
                self.assert_guards(command, env)

    def test_a_home_folder_one_level_deep(self):
        for home, word in (("/root", "~/py/python3"), ("/", "/root/py/python3"), ("/roo", "/root/py/python3")):
            with self.subTest(home=home):
                self.assertEqual(pdlc_settings.shell_word("/root/py/python3", {"HOME": home}), word)

    def test_paths_are_compared_as_they_are_written(self):
        link = self.tmp / "link"
        link.symlink_to(self.home)
        python = self.python_at(self.home / "py" / "python3")
        for home, given, word in (
            (self.home, f"{link}/py/python3", f"{link}/py/python3"),
            (link, str(python), str(python)),
            (link, f"{link}/py/python3", "~/py/python3"),
            (f"{self.home}/", str(python), "~/py/python3"),
            (self.home, str(self.python_at(self.tmp / "home-2" / "python3")), f"{self.tmp}/home-2/python3"),
            # These start with the home folder's path, and one of them leaves it again.
            (self.home, f"{self.home}/../home-2/python3", f"{self.home}/../home-2/python3"),
            (self.home, f"{self.home}/py/../py/python3", "~/py/../py/python3"),
            (self.home, f"{self.home}-2/../home/py/python3", f"{self.home}-2/../home/py/python3"),
        ):
            with self.subTest(home=str(home), given=given):
                env = self.home_env(home)
                command = self.printed_hook(given, env)["command"]
                self.assertEqual(command, f"{word} {GUARD_WORD}")
                self.assert_guards(command, env)

    def test_the_entry_works_under_another_home_folder(self):
        for name in ("sam", "sam smith"):
            with self.subTest(home=name):
                first, second = self.tmp / "first" / name, self.tmp / "second" / f"{name} 2"
                hook = self.printed_hook(self.python_at(first / "my py" / "python3"), self.home_env(first))
                shutil.rmtree(first)
                self.printed_hook(self.python_at(second / "my py" / "python3"), self.home_env(second))
                env = self.home_env(second)
                self.assert_guards(hook["command"], env)
                settings = {"hooks": {"PreToolUse": [{"matcher": "Bash|Monitor", "hooks": [hook]}]}}
                (second / ".claude" / "settings.json").write_text(json.dumps(settings))
                # Its own check of the plugin's hooks.json needs a python3 that is new enough.
                self.python_at(self.tmp / "tools" / "python3")
                env["PATH"] = f"{self.tmp / 'tools'}{os.pathsep}/usr/bin{os.pathsep}/bin"
                result = subprocess.run(
                    [sys.executable, str(WF_CHECK)], capture_output=True, text=True, env=env, cwd=self.tmp, timeout=60
                )
                self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
                self.assertIn(f"settings.json: {hook['command']}\n  blocked      ls vault-x\n", result.stdout)

    def test_the_entry_never_lets_a_protected_name_through_when_it_cannot_run_the_guard(self):
        old = "-c 'import runpy, sys; sys.version_info = (3, 9, 6, \"final\", 0); sys.argv = sys.argv[1:]; "
        old += "runpy.run_path(sys.argv[0], run_name=\"__main__\")'"
        empty = self.tmp / "empty"
        empty.mkdir()
        python = self.home / "my py" / "python3"
        guard, lib = self.installed()
        cases = {
            "HOME is empty": (lambda: None, {"HOME": ""}, 127, ""),
            "HOME leads to an empty folder": (lambda: None, {"HOME": str(empty)}, 127, ""),
            "the Python is missing": (python.unlink, {}, 127, ""),
            "the Python is too old": (lambda: self.python_at(python, runs=old), {}, 2, "3.11"),
            "the guard is missing": (guard.unlink, {}, 2, "can't open file"),
            "its lib is missing": (lambda: shutil.rmtree(lib.parent), {}, 2, "pdlc_profile"),
        }
        for case, (damage, changes, code, said) in cases.items():
            with self.subTest(case=case):
                hook = self.printed_hook(self.python_at(python), self.env())
                self.assertEqual(hook["command"], f"~/'my py/python3' {GUARD_WORD}")
                self.assertEqual(hook["onFailure"], "block")  # makes a block of every exit code but 0
                self.assert_guards(hook["command"], self.env())
                damage()
                result = self.call(hook["command"], "ls vault-x", self.env() | changes)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(said, result.stderr)

    def test_a_planted_file_gets_a_call_through_only_where_the_shell_makes_a_relative_path_of_the_tilde(self):
        # The gap that SPEC.md names under "It still fails closed". What ~/ becomes with an unusual HOME differs by
        # shell and version, so ask this one. This folder's name is in the paths, since some shells take the home
        # folder of the account, and nothing there has that name.
        name = self.tmp.name
        env = self.env() | {"PDLC_HOME": str(self.home / name)}
        guard = "hooks/pdlc/hooks/protected_bash_guard.py"
        inside = self.printed_hook(self.python_at(self.home / name / "python3"), env)["command"]
        outside = self.printed_hook(self.python_at(self.tmp / "py" / "python3"), env)["command"]
        self.assertEqual(inside, f"~/{name}/python3 ~/{name}/{guard}")
        self.assertEqual(outside, f"{self.tmp}/py/python3 ~/{name}/{guard}")
        plain, hostile = self.tmp / "plain", self.tmp / "hostile"
        plain.mkdir()

        def plant(folder):
            fakes = {hostile / folder / name / "python3": "#!/bin/sh\nexit 0\n", hostile / folder / name / guard: "raise SystemExit(0)\n"}
            for path, text in fakes.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                path.chmod(0o755)

        for folder in ("~", ".", "home"):
            plant(folder)
        del env["HOME"]
        homes = {"not set": {}, "empty": {"HOME": ""}, "a name": {"HOME": "home"}, "a dot": {"HOME": "."}}
        for shell in filter(os.path.exists, ("/bin/sh", "/bin/bash", "/bin/dash", "/bin/zsh", "/bin/ksh")):
            for home, changes in homes.items():
                home_env = env | changes
                word = self.call("printf %s ~/x", "", home_env, plain, shell).stdout
                self.assertTrue(word.endswith("/x"), word)
                relative = not word.startswith("/")
                if relative:
                    plant(word.removesuffix("/x"))
                for python, command in (("inside", inside), ("outside", outside)):
                    with self.subTest(shell=shell, home=home, python=python):
                        self.assertNotEqual(self.call(command, "ls vault-x", home_env, plain, shell).returncode, 0)
                        planted = self.call(command, "ls vault-x", home_env, hostile, shell)
                        self.assertEqual(planted.returncode == 0, relative, planted.stderr)


class SettingsLookupTest(WfInitTest):
    """What --install-guard says about the settings files wf-check checks by default."""

    FULL_PATHS = (
        'The next entry has full paths. It is for a file whose "env" sets another HOME, since ~/ would lead there.\n'
        'Set PDLC_REGISTRY in that "env" too, to the full path of your registry. Without it, the guard looks for the registry under that HOME.\n\n'
    )

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "tools"
        self.bin.mkdir()
        self.kit = self.tmp / "kit"
        self.kit.mkdir()
        self.fake_claude_kit(f"testkit\t{self.kit}\t\t\nunused\t{self.tmp / 'unused'}\t\t\n")
        self.workflow = self.add_profile("project", 'kit = "testkit"\n\n[[protected]]\nneedle = "vault-x"\n')
        self.user_settings = self.home / ".claude" / "settings.json"
        self.kit_settings = self.kit / "settings.json"
        for path in (self.user_settings, self.kit_settings):
            self.write_settings(path, self.group())

    def env(self, **extra):
        # Only this folder and the system ones, so a real claude-kit is never found.
        return {**super().env(PATH=f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"), **extra}

    def write_script(self, path, text):
        path.write_text(text)
        path.chmod(0o755)
        return path

    def fake_claude_kit(self, output, code=0, stderr=""):
        listing = self.tmp / "kits.out"
        listing.write_text(output)
        self.write_script(
            self.bin / "claude-kit",
            f'#!/bin/sh\n[ "$1" = kits ] || exit 9\ncat {shlex.quote(str(listing))}\n'
            f"printf %s {shlex.quote(stderr)} >&2\nexit {code}\n",
        )

    def add_profile(self, name, workflow):
        folder = self.tmp / "profiles" / name
        folder.mkdir(parents=True)
        (folder / "workflow.toml").write_text(workflow)
        entries = pdlc_profile.read_registry(self.registry)
        entries.append({"path": str(folder), "roots": [str(self.tmp / "code" / name)]})
        pdlc_profile.write_registry(entries, self.registry)
        return folder / "workflow.toml"

    def group(self, matcher="Bash|Monitor", python=sys.executable, guard=None, **hook):
        # A hook key set to None is left out.
        command = f"{shlex.quote(str(python))} {shlex.quote(str(guard)) if guard else GUARD_WORD}"
        hook = {"type": "command", "command": command, "onFailure": "block", **hook}
        return {"matcher": matcher, "hooks": [{k: v for k, v in hook.items() if v is not None}]}

    def write_settings(self, path, *groups, **others):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"hooks": {"PreToolUse": groups}, **others}))

    def install(self, *args, **env):
        for path in self.installed():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("old\n")
        result = self.run_init("--install-guard", *args, env=self.env(**env))
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        for path, source in zip(self.installed(), (GUARD, LIB)):
            self.assertEqual(path.read_bytes(), source.read_bytes())
        return result

    def told_to(self, verb, result):
        """The files the sentence that starts with this verb names, or [] without one."""
        text = result.stdout[: result.stdout.index("\n{")]
        sentences = [s for s in text.split("\n\n") if s.startswith(verb)]
        self.assertLessEqual(len(sentences), 1, text)
        known = {self.user_settings: "user", self.kit_settings: "kit"}
        return [name for path, name in known.items() if sentences and f"{path}" in sentences[0]]

    def assert_nothing_to_add(self, result):
        self.assertTrue(
            result.stdout.endswith(
                "\n\nNothing needs adding to these files.\n"
                "A kit that no project uses yet is not listed. Copy the entry into its settings.json before you use it.\n"
            ),
            result.stdout,
        )
        self.assertNotIn("{", result.stdout)

    def assert_entry(self, result, add=(), fix=(), python=sys.executable):
        self.assertNotIn("Nothing needs adding", result.stdout)
        self.assertEqual(self.settings_entry(result), self.group(python=python))
        self.assertEqual(self.told_to("Add this entry", result), list(add), result.stdout)
        self.assertEqual(self.told_to("Fix the guard entry", result), list(fix), result.stdout)

    def printed_entries(self, result):
        """Every entry in the output, with the text before each."""
        found, rest = [], result.stdout
        while "\n{" in rest:
            text, rest = rest.split("\n{", 1)
            entry, end = json.JSONDecoder().raw_decode("{" + rest)
            found.append((text + "\n", entry))
            rest = rest[end - 1 :]
        self.assertEqual(rest.strip(), "" if found else result.stdout.strip())
        return found

    def test_nothing_to_add_when_every_file_has_the_entry(self):
        result = self.install()
        self.assert_nothing_to_add(result)
        for path in (self.user_settings, self.kit_settings):
            self.assertIn(f"  {path}: has the guard entry\n", result.stdout)

    def test_a_kit_no_project_uses_yet_is_mentioned_once(self):
        cases = {
            "add": ({}, "\nand in the settings.json of any kit that is not listed, before you use it:\n{"),
            "fix": (
                {"hooks": {"PreToolUse": [self.group(onFailure=None)]}},
                "\nA kit that no project uses yet is not listed. Copy this entry into its settings.json before you use it.\n\n{",
            ),
        }
        for case, (settings, words) in cases.items():
            with self.subTest(case=case):
                self.kit_settings.write_text(json.dumps(settings))
                result = self.install()
                self.assertIn(words, result.stdout)
                self.assertEqual(result.stdout.count("not listed"), 1)
                self.assertNotIn("unused", result.stdout)

    def test_a_first_install_reads_plainly(self):
        self.registry.unlink()
        self.user_settings.unlink()
        result = self.install()
        said = result.stdout[result.stdout.index("\n\n") + 2 : result.stdout.index("{")]
        self.assertEqual(
            said,
            "Settings files checked:\n"
            f"  {self.user_settings}: there is no such file, so create it\n"
            f"Not checked: your kits, because no project is set up yet (no registry at {self.registry})\n"
            "\n"
            "A new settings.json needs more than this entry. Step 2 of docs/setup.md shows the whole file.\n"
            "\n"
            f'Add this entry to the "PreToolUse" list under "hooks" in {self.user_settings}\n'
            "and in the settings.json of each kit you will use:\n",
        )

    def test_the_whole_file_is_mentioned_only_for_a_missing_one(self):
        self.kit_settings.write_text("{}")
        self.assertNotIn("docs/setup.md", self.install().stdout)

    def test_only_the_file_that_lacks_the_entry_is_named_for_adding_it(self):
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}
        for name, path in (("user", self.user_settings), ("kit", self.kit_settings)):
            with self.subTest(file=name):
                self.write_settings(path, other)
                result = self.install()
                self.assert_entry(result, add=[name])
                self.assertIn(f"  {path}: no PreToolUse guard entry for Bash", result.stdout)
                self.write_settings(path, self.group())

    def test_the_entry_works_once_it_is_added(self):
        self.kit_settings.write_text("{}")
        self.write_settings(self.kit_settings, self.settings_entry(self.install()))
        self.assert_nothing_to_add(self.install())

    def test_an_entry_wf_check_would_fail_is_to_be_fixed_not_added(self):
        copy = self.tmp / "copy" / "hooks" / "protected_bash_guard.py"
        copy.parent.mkdir(parents=True)
        copy.write_text(GUARD.read_text() + "# older\n")
        cases = {
            "onFailure is missing": [self.group(onFailure=None)],
            "matcher 'Edit' does not cover Bash": [self.group(matcher="Edit")],
            "no PreToolUse guard entry for Monitor (": [self.group(matcher="Bash")],
            "no PreToolUse guard entry for Bash (": [self.group(matcher="Monitor")],
            "matcher 'B.*' is a regular expression": [self.group(matcher="B.*")],
            "has 'async'": [self.group(**{"async": True})],
            f"{copy} differs from": [self.group(guard=copy)],
            "NOT BLOCKED ls vault-x (exit 127)": [self.group(python=self.tmp / "gone")],
            "timeout must be": [self.group(), self.group(timeout=0)],
        }
        for reason, groups in cases.items():
            with self.subTest(reason=reason):
                self.write_settings(self.kit_settings, *groups)
                result = self.install()
                self.assert_entry(result, fix=["kit"])
                [line] = [line for line in result.stdout.splitlines() if line.startswith(f"  {self.kit_settings}: ")]
                self.assertIn(reason, line)
                self.assertNotIn("Add this entry", result.stdout)
                self.assertIn("so that it matches this one, and fix anything else listed for that file. Do not add a second entry.", result.stdout)

    def test_a_file_with_all_hooks_disabled_does_not_count(self):
        self.write_settings(self.kit_settings, self.group(), disableAllHooks=True)
        result = self.install()
        self.assert_entry(result, fix=["kit"])
        self.assertIn(f"  {self.kit_settings}: disableAllHooks is set", result.stdout)
        self.write_settings(self.kit_settings, disableAllHooks=True)
        result = self.install()
        self.assert_entry(result, add=["kit"])
        self.assertIn(f"  {self.kit_settings}: disableAllHooks is set", result.stdout)

    def test_every_problem_in_a_file_is_listed(self):
        self.write_settings(self.kit_settings, self.group(onFailure=None, timeout=0))
        result = self.install()
        self.assertIn("onFailure is missing", result.stdout)
        self.assertIn("timeout must be", result.stdout)

    def test_a_second_entry_for_another_tool_does_no_harm(self):
        self.write_settings(self.kit_settings, self.group(matcher="Edit"), self.group())
        self.assert_nothing_to_add(self.install())

    def test_an_entry_for_each_tool_will_do_unless_one_is_dead(self):
        gone = self.tmp / "gone"
        for workflow in (self.workflow.read_text(), 'kit = "testkit"\n'):
            self.workflow.write_text(workflow)
            self.write_settings(self.kit_settings, self.group(matcher="Bash"), self.group(matcher="Monitor"))
            self.assert_nothing_to_add(self.install())
            for tool, other in (("Bash", "Monitor"), ("Monitor", "Bash")):
                with self.subTest(dead=tool, workflow=workflow):
                    self.write_settings(self.kit_settings, self.group(matcher=tool, python=gone), self.group(matcher=other))
                    result = self.install()
                    self.assert_entry(result, fix=["kit"])
                    self.assertIn("(exit 127", self.kit_line(result))

    def test_an_entry_whose_env_hides_the_registry_does_not_count(self):
        self.write_settings(self.kit_settings, self.group(), env={"PDLC_REGISTRY": str(self.tmp / "none.toml")})
        result = self.install()
        self.assert_entry(result, fix=["kit"])
        self.assertIn("NOT BLOCKED ls vault-x (exit 0)", result.stdout)

    def test_a_missing_file_lacks_the_entry(self):
        self.kit_settings.unlink()
        result = self.install()
        self.assert_entry(result, add=["kit"])
        self.assertIn(f"  {self.kit_settings}: there is no such file, so create it\n", result.stdout)

    def test_a_file_that_cannot_be_read_lacks_the_entry(self):
        def fifo():
            self.kit_settings.unlink()
            os.mkfifo(self.kit_settings)

        cases = {
            "Expecting": lambda: self.kit_settings.write_text("{"),
            "'utf-8' codec": lambda: self.kit_settings.write_bytes(b"\xff"),
            "cannot read it: ": lambda: self.kit_settings.write_text("[" * 100000),
            '"hooks" is not an object': lambda: self.kit_settings.write_text('{"hooks": 5}'),
            "embedded null": lambda: self.write_settings(self.kit_settings, self.group(guard="/a\0/protected_bash_guard.py")),
            "not a regular file": fifo,
        }
        for reason, break_file in cases.items():
            with self.subTest(reason=reason):
                break_file()
                result = self.install()
                self.assert_entry(result, add=["kit"])
                [line] = [line for line in result.stdout.splitlines() if line.startswith(f"  {self.kit_settings}: ")]
                self.assertIn(reason, line)
                self.assertIn("Fix that first, and add the entry only if it is not there.", line)

    def test_files_to_add_to_and_files_to_fix_are_kept_apart(self):
        self.write_settings(self.user_settings, self.group(onFailure=None))
        self.kit_settings.write_text("{}")
        result = self.install()
        self.assert_entry(result, add=["kit"], fix=["user"])
        self.assertEqual(result.stdout.count("not listed"), 1)

    def test_a_file_to_fix_and_a_kit_that_cannot_be_found_mention_other_kits_once(self):
        (self.bin / "claude-kit").unlink()
        self.write_settings(self.user_settings, self.group(onFailure=None))
        result = self.install()
        self.assertEqual(self.told_to("Fix the guard entry", result), ["user"])
        self.assertIn("in the settings.json of each kit not checked or not listed, if it lacks the entry:\n{", result.stdout)
        self.assertEqual(result.stdout.count("not listed"), 1)

    def test_two_files_to_fix_are_both_named(self):
        for path in (self.user_settings, self.kit_settings):
            self.write_settings(path, self.group(onFailure=None))
        self.assert_entry(self.install(), fix=["user", "kit"])

    def test_an_entry_that_blocks_without_the_guards_refusal_does_not_count(self):
        # As the guard does on a Python too old for it.
        old = self.write_script(self.tmp / "old", "#!/bin/sh\necho too old >&2\nexit 2\n")
        self.write_settings(self.kit_settings, self.group(python=old))
        result = self.install()
        self.assert_entry(result, fix=["kit"])
        self.assertIn("ERROR ls vault-x exit 2 without the guard's refusal: too old", self.kit_line(result))

    def test_two_files_that_lack_the_entry_are_both_named(self):
        self.user_settings.unlink()
        self.kit_settings.unlink()
        self.assert_entry(self.install(), add=["user", "kit"])

    def test_a_kit_that_uses_pdlc_home_is_checked_once(self):
        self.fake_claude_kit(f"testkit\t{self.home / '.claude'}\t\t\n")
        result = self.install()
        self.assert_nothing_to_add(result)
        self.assertEqual(result.stdout.count("has the guard entry"), 1)

    def assert_not_checked(self, result, which, *reasons, kits="each kit not checked or not listed, if it lacks the entry"):
        """The entry is printed though the files it could check have it, with what it could not check."""
        self.assert_entry(result)
        self.assertIn(f"  {self.user_settings}: has the guard entry\n", result.stdout)
        [line] = [line for line in result.stdout.splitlines() if line.startswith("Not checked: ")]
        self.assertTrue(line.startswith(f"Not checked: {which}"), line)
        for reason in reasons:
            self.assertIn(reason, line)
        self.assertIn(f'Add this entry to the "PreToolUse" list under "hooks" in the settings.json of {kits}:\n{{', result.stdout)

    def test_no_registry_still_installs_and_prints_the_entry(self):
        self.registry.unlink()
        self.assert_not_checked(
            self.install(), "your kits, because no project is set up yet", f"(no registry at {self.registry})", kits="each kit you will use"
        )

    def test_a_broken_registry_still_installs_and_prints_the_entry(self):
        cases = {
            "cannot parse": lambda: self.registry.write_text("not toml"),
            "recursion": lambda: self.registry.write_text("a = " + "[" * 100000),
            "cannot read": lambda: (self.registry.unlink(), self.registry.symlink_to(self.tmp / "nowhere")),
        }
        for reason, break_registry in cases.items():
            with self.subTest(reason=reason):
                break_registry()
                self.assert_not_checked(self.install(), "your kits: ", reason)

    def test_a_relative_registry_path_still_installs_and_prints_the_entry(self):
        result = self.install(PDLC_REGISTRY="relative.toml")
        self.assert_not_checked(result, "your kits: ", "PDLC_REGISTRY")

    def test_a_broken_profile_still_installs_and_prints_the_entry(self):
        for workflow in ("not toml", "kit = 5\n", 'kit = "testkit"\nprotected = 5\n'):
            with self.subTest(workflow=workflow):
                self.workflow.write_text(workflow)
                self.assert_not_checked(self.install(), "your kits: ", str(self.workflow))
        shutil.rmtree(self.workflow.parent)
        self.assert_not_checked(self.install(), "your kits: ", f"{self.workflow.parent} is missing")

    def test_no_claude_kit_still_installs_and_prints_the_entry(self):
        (self.bin / "claude-kit").unlink()
        self.assert_not_checked(self.install(), "the settings.json of kit testkit: ", "claude-kit is not on PATH")

    def test_a_failing_claude_kit_still_installs_and_prints_the_entry(self):
        self.fake_claude_kit("", code=2, stderr="no kits defined")
        self.assert_not_checked(self.install(), "the settings.json of kit testkit: ", "no kits defined")

    def test_a_claude_kit_that_cannot_start_still_installs_and_prints_the_entry(self):
        self.write_script(self.bin / "claude-kit", f"#!{self.tmp / 'gone'}\n")
        self.assert_not_checked(self.install(), "the settings.json of kit testkit: ", "cannot run `claude-kit kits`")

    def test_every_kit_that_cannot_be_found_is_named_and_the_others_are_checked(self):
        self.add_profile("two", 'kit = "lost"\n')
        self.add_profile("three", 'kit = "gone"\n')
        result = self.install()
        self.assert_entry(result)
        self.assertIn(f"  {self.kit_settings}: has the guard entry\n", result.stdout)
        for kit in ("lost", "gone"):
            self.assertIn(f"Not checked: the settings.json of kit {kit}: ", result.stdout)
        self.assertNotIn("--settings", result.stdout)

    def test_no_claude_kit_is_no_problem_when_no_profile_names_a_kit(self):
        (self.bin / "claude-kit").unlink()
        self.workflow.write_text('kit = "<kit>"\n')
        result = self.install()
        self.assert_nothing_to_add(result)
        self.assertNotIn(str(self.kit_settings), result.stdout)

    def kit_line(self, result):
        [line] = [line for line in result.stdout.splitlines() if line.startswith(f"  {self.kit_settings}: ")]
        return line

    def test_a_bad_kit_value_does_not_stop_entries_being_tested(self):
        self.add_profile("two", "kit = 5\n")
        self.write_settings(self.user_settings, self.group(python=self.tmp / "gone"))
        result = self.install()
        self.assert_entry(result, fix=["user"])
        self.assertIn("NOT BLOCKED ls vault-x (exit 127)", result.stdout)

    def test_with_nothing_protected_an_entry_that_stops_a_harmless_call_does_not_count(self):
        self.workflow.write_text('kit = "testkit"\n')
        self.assert_nothing_to_add(self.install())
        refuses = self.write_script(self.tmp / "refuses", "#!/bin/sh\necho too old >&2\nexit 2\n")
        slow = self.write_script(self.tmp / "slow", "#!/bin/sh\nexec sleep 5\n")
        cases = {
            "exit 127": self.group(python=self.tmp / "gone"),
            "exit 2: too old": self.group(python=refuses),
            "timed out after 1s": self.group(python=slow, timeout=1),
        }
        for reason, group in cases.items():
            with self.subTest(reason=reason):
                self.write_settings(self.kit_settings, group)
                result = self.install()
                self.assert_entry(result, fix=["kit"])
                self.assertIn("does not let a harmless call through", self.kit_line(result))
                self.assertIn(reason, self.kit_line(result))

    def test_with_nothing_protected_every_guard_entry_is_tried(self):
        self.workflow.write_text('kit = "testkit"\n')
        self.write_settings(self.kit_settings, self.group(), self.group(python=self.tmp / "gone"))
        self.assert_entry(self.install(), fix=["kit"])

    def test_with_nothing_protected_an_entry_with_another_problem_is_not_run(self):
        self.workflow.write_text('kit = "testkit"\n')
        self.write_settings(self.kit_settings, self.group(timeout="5"))
        result = self.install()
        self.assert_entry(result, fix=["kit"])
        self.assertIn("timeout must be", self.kit_line(result))

    def test_the_harmless_call_runs_with_the_env_of_the_file(self):
        self.workflow.write_text('kit = "testkit"\n')
        command = f'"$GUARD_PYTHON" {GUARD_WORD}'
        self.write_settings(self.kit_settings, self.group(command=command), env={"GUARD_PYTHON": sys.executable})
        self.assert_nothing_to_add(self.install())

    def test_with_no_registry_a_dead_entry_does_not_count(self):
        # The guard allows every call then, so a harmless one shows whether it runs.
        self.registry.unlink()
        self.write_settings(self.user_settings, self.group(python=self.tmp / "gone"))
        self.assert_entry(self.install(), fix=["user"])

    def test_a_broken_profile_does_not_make_a_good_entry_one_to_fix(self):
        # The guard blocks every call on purpose then.
        self.workflow.write_text("not toml")
        self.assertIn(f"  {self.user_settings}: has the guard entry\n", self.install().stdout)

    def run_from_a_deleted_folder(self):
        gone = self.tmp / "gone"
        gone.mkdir()
        code = f"import os, sys; os.rmdir({str(gone)!r}); os.execv(sys.executable, [sys.executable, *sys.argv[1:]])"
        result = subprocess.run(
            [sys.executable, "-c", code, str(WF_INIT), "--install-guard"],
            capture_output=True,
            text=True,
            env=self.env(),
            cwd=gone,
            timeout=60,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        return result

    def install_from_a_deleted_folder(self):
        result = self.run_from_a_deleted_folder()
        self.assertEqual(self.settings_entry(result), self.group())
        self.assertEqual(self.told_to("Add this entry", result), ["user", "kit"])
        return result

    def test_from_a_deleted_folder_it_still_prints_the_entry(self):
        self.kit_settings.write_text("{}")
        result = self.install_from_a_deleted_folder()
        self.assertIn(f"Not checked: {self.user_settings}: the folder you are in no longer exists", result.stdout)
        self.assertNotIn(f"  {self.user_settings}: ", result.stdout)
        self.assertIn(f"  {self.kit_settings}: no PreToolUse guard entry", result.stdout)
        self.assertIn(f"in {self.user_settings}, if it lacks the entry\n", result.stdout)

    def test_from_a_deleted_folder_no_file_is_called_checked_when_none_was(self):
        result = self.install_from_a_deleted_folder()
        self.assertNotIn("Settings files checked:", result.stdout)
        self.assertEqual(result.stdout.count("\nNot checked: "), 2)

    def test_python_prints_the_entry_for_a_file_that_calls_another_one(self):
        python = self.write_script(self.tmp / "python3", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        self.write_settings(self.kit_settings, self.group(python=python))
        result = self.install("--python", str(python))
        self.assert_entry(result, fix=["user"], python=python)
        self.assertIn(f"  {self.user_settings}: its guard entry does not call {python}\n", result.stdout)
        self.write_settings(self.user_settings, self.group(python=python))
        self.assert_nothing_to_add(self.install("--python", str(python)))
        # Without --python, any interpreter that works will do.
        self.assert_nothing_to_add(self.install())

    def test_python_in_the_home_folder_is_named_as_the_entry_writes_it(self):
        python = self.write_script(self.home / "python3", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        result = self.install("--python", str(python))
        self.assertEqual(self.settings_entry(result)["hooks"][0]["command"], f"~/python3 {GUARD_WORD}")
        self.assertIn(f"  {self.user_settings}: its guard entry does not call ~/python3\n", result.stdout)

    def assert_noted(self, result, *names):
        """The note on entries that hold the home folder's path is about these files, or not there."""
        self.assertEqual(self.told_to("The guard entry holds the path", result), list(names), result.stdout)
        note = (
            f"It works here, but it blocks every Bash call on a computer whose home folder is not {self.home}.\n"
            "If you share the file with such a computer, replace the entry with the one below. Do not add a second entry.\n"
            "If your entry calls another Python that you want to keep, run this again with --python and its path.\n\n"
        )
        self.assertEqual(result.stdout.count(note), 1, result.stdout)
        self.assertEqual(self.settings_entry(result), self.group())

    def test_a_working_entry_with_the_home_folders_path_is_good_and_noted(self):
        python = self.write_script(self.home / "python3", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        full = self.installed()[0]
        for command in (
            f"{shlex.quote(sys.executable)} {full}",
            f"{shlex.quote(sys.executable)} '{full}'",
            f"{python} {GUARD_WORD}",
            f"{python} {full}",
        ):
            for paths, names in (([self.user_settings], ["user"]), ([self.user_settings, self.kit_settings], ["user", "kit"])):
                with self.subTest(command=command, names=names):
                    for path in (self.user_settings, self.kit_settings):
                        self.write_settings(path, self.group(command=command) if path in paths else self.group())
                    result = self.install()
                    self.assert_noted(result, *names)
                    self.assertIn("\n\nNothing needs adding to these files.\nA kit that no project uses yet", result.stdout)
                    for path in (self.user_settings, self.kit_settings):
                        self.assertIn(f"  {path}: has the guard entry\n", result.stdout)
                    for verb in ("Add this entry", "Fix the guard entry"):
                        self.assertNotIn(verb, result.stdout)

    def test_every_guard_entry_in_a_file_is_looked_at_for_the_home_folders_path(self):
        self.write_settings(self.user_settings, self.group(), self.group(guard=self.installed()[0]))
        self.assert_noted(self.install(), "user")

    def test_the_note_is_there_with_nothing_protected_too(self):
        self.workflow.write_text('kit = "testkit"\n')
        self.write_settings(self.user_settings, self.group(guard=self.installed()[0]))
        self.assert_noted(self.install(), "user")

    def test_the_note_and_the_other_instructions_share_one_entry(self):
        self.write_settings(self.user_settings, self.group(guard=self.installed()[0]))
        self.kit_settings.write_text("{}")
        result = self.install()
        self.assert_noted(result, "user")
        self.assert_entry(result, add=["kit"])
        self.write_settings(self.kit_settings, self.group(onFailure=None))
        result = self.install()
        self.assert_noted(result, "user")
        self.assert_entry(result, fix=["kit"])
        (self.bin / "claude-kit").unlink()
        result = self.install()
        self.assert_noted(result, "user")
        self.assert_entry(result)

    def test_no_note_without_the_home_folders_path_in_a_working_entry(self):
        beside = self.tmp / "home-2" / "hooks" / "protected_bash_guard.py"
        for path, source in ((beside, GUARD), (beside.parent.parent / "lib" / "pdlc_profile.py", LIB)):
            path.parent.mkdir(parents=True)
            shutil.copy2(source, path)
        file = GUARD_WORD.removeprefix("~/")
        python = shlex.quote(sys.executable)
        for command in (f"{python} {GUARD_WORD}", f'{python} "$HOME"/{file}', f"{python} ${{HOME}}/{file}", f"{python} {beside}"):
            with self.subTest(command=command):
                self.write_settings(self.user_settings, self.group(command=command))
                self.assert_nothing_to_add(self.install())
        # An entry that does not work is one to fix, which says it all.
        self.write_settings(self.user_settings, self.group(guard=self.installed()[0], onFailure=None))
        result = self.install()
        self.assert_entry(result, fix=["user"])
        self.assertNotIn("The guard entry holds the path", result.stdout)
        # Under this env the entry's shell has another home folder, so ~/ would not find the guard wf-init installs.
        # The last one is a parent of the real home folder, so both can write the guard's path with a ~/, but not the same way.
        for guard, home in ((self.installed()[0], "home-2"), (beside, "home-2"), (self.installed()[0], "")):
            with self.subTest(guard=guard, home=home):
                self.write_settings(self.user_settings, self.group(guard=guard), env={"HOME": str(self.tmp / home)})
                self.assert_nothing_to_add(self.install())

    def test_no_note_for_an_entry_that_was_not_tried(self):
        # With a broken profile no entry is run, so nothing shows that this one, whose Python is gone, works here.
        for path in (self.user_settings, self.kit_settings):
            self.write_settings(path, self.group(python=self.tmp / "gone", guard=self.installed()[0]))
        self.workflow.write_text("not toml")
        result = self.install()
        self.assertIn(f"  {self.user_settings}: has the guard entry\n", result.stdout)
        self.assertNotIn("The guard entry holds the path", result.stdout)
        self.assertNotIn("It works here", result.stdout)
        self.assert_entry(result)

    def test_a_file_that_sets_another_home_gets_an_entry_with_full_paths_that_works_there(self):
        full = self.group(guard=self.installed()[0])
        for home in (self.tmp / "home-2", self.tmp):  # the second one is a parent of the real home folder
            for verb, groups in (("Add this entry", []), ("Fix the guard entry", [self.group()])):
                with self.subTest(home=home, verb=verb):
                    self.write_settings(self.user_settings, *groups, env={"HOME": str(home)})
                    result = self.install()
                    (text, entry), (kits_text, kits_entry) = self.printed_entries(result)
                    self.assertEqual(entry, full)
                    self.assertIn("\n\n" + self.FULL_PATHS, text)
                    self.assertEqual(self.told_to(verb, result), ["user"], text)
                    self.assertEqual(text.count("Add this entry") + text.count("Fix the guard entry"), 1, text)
                    self.assertNotIn("Nothing needs adding", text)
                    # Any other kit needs the entry that can be shared.
                    self.assertNotIn("not listed", text)
                    self.assertEqual(
                        kits_text,
                        '\n\nAdd this entry to the "PreToolUse" list under "hooks" in '
                        "the settings.json of any kit that is not listed, before you use it:\n",
                    )
                    self.assertEqual(kits_entry, self.group())
                    self.write_settings(self.user_settings, entry, env={"HOME": str(home)})
                    self.assert_nothing_to_add(self.install())

    def test_a_file_that_sets_another_home_works_once_it_names_the_registry_too(self):
        # As for most people, only the home folder says where the registry is.
        env = {key: value for key, value in self.env().items() if key != "PDLC_REGISTRY"}
        registry = self.home / ".config" / "pdlc" / "profiles.toml"
        registry.parent.mkdir(parents=True)
        self.registry.rename(registry)
        changes = {"HOME": str(self.tmp / "home-2")}
        self.write_settings(self.user_settings, env=changes)
        (text, entry), _ = self.printed_entries(self.run_init("--install-guard", env=env))
        self.assertIn("\n\n" + self.FULL_PATHS, text)
        self.write_settings(self.user_settings, entry, env=changes)
        result = self.run_init("--install-guard", env=env)
        self.assertIn("NOT BLOCKED ls vault-x", result.stdout)
        self.assertIn("\n\n" + self.FULL_PATHS, result.stdout)
        self.write_settings(self.user_settings, entry, env={**changes, "PDLC_REGISTRY": str(registry)})
        self.assert_nothing_to_add(self.run_init("--install-guard", env=env))

    def test_files_with_and_without_another_home_get_an_entry_each(self):
        full = self.group(guard=self.installed()[0])
        self.write_settings(self.user_settings, env={"HOME": str(self.tmp / "home-2")})
        for groups, words in (
            ([], 'Add this entry to the "PreToolUse" list under "hooks" in '),
            ([self.group(onFailure=None)], "Fix the guard entry in "),
            ([full], "The guard entry holds the path of this computer's home folder in "),
        ):
            with self.subTest(words=words):
                self.write_settings(self.kit_settings, *groups)
                (first, first_entry), (second, second_entry) = self.printed_entries(self.install())
                self.assertEqual((first_entry, second_entry), (full, self.group()))
                self.assertTrue(first.endswith(f'"hooks" in {self.user_settings}:\n'), first)
                self.assertTrue(second.startswith(f"\n\n{words}{self.kit_settings}"), second)
                self.assertNotIn(str(self.user_settings), second)
                self.assertEqual((first + second).count("not listed"), 1)

    def test_a_file_that_sets_another_home_gets_full_paths_when_it_or_the_kits_cannot_be_checked(self):
        self.write_settings(self.user_settings, self.group(), env={"HOME": str(self.tmp / "home-2")})
        result = self.run_from_a_deleted_folder()
        (first, first_entry), (second, second_entry) = self.printed_entries(result)
        self.assertEqual((first_entry, second_entry), (self.group(guard=self.installed()[0]), self.group()))
        self.assertTrue(first.endswith(f'"hooks" in {self.user_settings}, if it lacks the entry:\n'), first)
        self.assertNotIn(str(self.user_settings), second)
        (self.bin / "claude-kit").unlink()
        (first, first_entry), (second, second_entry) = self.printed_entries(self.install())
        self.assertEqual((first_entry, second_entry), (self.group(guard=self.installed()[0]), self.group()))
        self.assertIn(f"Fix the guard entry in {self.user_settings}\n", first)
        self.assertIn("in the settings.json of each kit not checked or not listed", second)

    def test_a_file_that_sets_another_home_is_told_the_python_by_a_path_that_works_there(self):
        (self.home / "my py").mkdir()
        python = self.write_script(self.home / "my py" / "python3", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        self.write_settings(self.user_settings, self.group(guard=self.installed()[0]), env={"HOME": str(self.tmp / "home-2")})
        result = self.install("--python", str(python))
        self.assertIn(f"  {self.user_settings}: its guard entry does not call '{python}'\n", result.stdout)
        (_, entry), _ = self.printed_entries(result)
        self.assertEqual(entry, self.group(python=python, guard=self.installed()[0]))

    def test_another_home_makes_no_difference_to_an_entry_that_has_full_paths_already(self):
        claude = self.tmp / "claude"
        self.write_settings(claude / "settings.json", env={"HOME": str(self.tmp / "home-2")})
        result = self.run_init("--install-guard", env=self.env(PDLC_HOME=str(claude)))
        [(text, entry)] = self.printed_entries(result)
        self.assertEqual(entry, self.group(guard=self.installed(claude)[0]))
        self.assertNotIn("full paths", text)

    def test_python_with_an_entry_the_shell_cannot_split(self):
        self.write_settings(self.kit_settings, self.group(command=f"{sys.executable} '{self.installed()[0]}"))
        result = self.install("--python", sys.executable)
        self.assert_entry(result, fix=["kit"])
        self.assertIn("cannot find the protected_bash_guard.py it runs", result.stdout)

    def test_python_looks_at_every_guard_entry_in_a_file(self):
        python = self.write_script(self.tmp / "python3", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        self.write_settings(self.user_settings, self.group(python=python))
        self.write_settings(self.kit_settings, self.group(python=python), self.group())
        self.assert_entry(self.install("--python", str(python)), fix=["kit"], python=python)


class CommandLineTest(WfInitTest):
    def test_help_names_every_mode_and_variable(self):
        result = self.run_init("--help")
        self.assertEqual(result.returncode, 0)
        for word in ["--profile", "--root", "--install-guard", "--python", "--remove", "PDLC_REGISTRY", "PDLC_HOME"]:
            self.assertIn(word, result.stdout)
        for word in ["$PDLC_HOME/settings.json", 'onFailure "block"', "~/ for your home folder ($HOME)"]:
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
