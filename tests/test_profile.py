"""Tests for lib/pdlc_profile.py: the registry, profile lookup and protected entries."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

import pdlc_profile  # noqa: E402
from pdlc_profile import (  # noqa: E402
    ProfileError,
    find_profile,
    load_registry,
    load_workflow,
    protected_entries,
    registry_path,
)


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


class TempTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.registry = self.tmp / "profiles.toml"

    def make_profile(self, name, workflow=""):
        folder = self.tmp / name
        folder.mkdir()
        (folder / "workflow.toml").write_text(workflow)
        return folder

    def write_registry(self, entries):
        text = ""
        for path, roots in entries:
            text += "[[profile]]\n"
            text += f'path = "{path}"\n'
            text += "roots = [" + ", ".join(f'"{r}"' for r in roots) + "]\n"
        self.registry.write_text(text)
        return load_registry(self.registry)


class RegistryPathTest(unittest.TestCase):
    def test_reads_the_environment_variable(self):
        with mock.patch.dict(os.environ, {"PDLC_REGISTRY": "/x/profiles.toml"}):
            self.assertEqual(registry_path(), Path("/x/profiles.toml"))

    def test_defaults_to_the_user_config_folder(self):
        env = {k: v for k, v in os.environ.items() if k != "PDLC_REGISTRY"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(registry_path(), Path.home() / ".config/pdlc/profiles.toml")

    def test_an_empty_variable_means_the_default(self):
        with mock.patch.dict(os.environ, {"PDLC_REGISTRY": ""}):
            self.assertEqual(registry_path(), Path.home() / ".config/pdlc/profiles.toml")

    def test_a_relative_variable_is_an_error(self):
        # A hook's cwd changes from call to call, so a relative path would too.
        with mock.patch.dict(os.environ, {"PDLC_REGISTRY": "profiles.toml"}):
            with self.assertRaises(ProfileError) as caught:
                registry_path()
        self.assertIn("PDLC_REGISTRY", str(caught.exception))


class GuardHomeTest(unittest.TestCase):
    def test_reads_the_environment_variable(self):
        with mock.patch.dict(os.environ, {"PDLC_HOME": "/x/claude"}):
            self.assertEqual(pdlc_profile.pdlc_home(), Path("/x/claude"))
            self.assertEqual(pdlc_profile.guard_install_dir(), Path("/x/claude/hooks/pdlc"))

    def test_defaults_to_the_user_claude_folder(self):
        env = {k: v for k, v in os.environ.items() if k != "PDLC_HOME"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(pdlc_profile.pdlc_home(), Path.home() / ".claude")

    def test_an_empty_variable_means_the_default(self):
        with mock.patch.dict(os.environ, {"PDLC_HOME": ""}):
            self.assertEqual(pdlc_profile.pdlc_home(), Path.home() / ".claude")

    def test_a_relative_variable_is_an_error(self):
        with mock.patch.dict(os.environ, {"PDLC_HOME": "relative/home"}):
            with self.assertRaises(ProfileError) as caught:
                pdlc_profile.pdlc_home()
        self.assertIn("PDLC_HOME", str(caught.exception))

    def test_the_guard_files_are_the_guard_and_this_module(self):
        for folder, name in pdlc_profile.GUARD_FILES:
            self.assertTrue((Path(pdlc_profile.__file__).parent.parent / folder / name).is_file())
        self.assertEqual([name for _, name in pdlc_profile.GUARD_FILES], ["protected_bash_guard.py", "pdlc_profile.py"])


class LoadRegistryTest(TempTest):
    def test_no_registry_means_no_profiles(self):
        self.assertEqual(load_registry(self.tmp / "absent.toml"), [])

    def test_uses_registry_path_when_none_is_given(self):
        folder = self.make_profile("p")
        self.write_registry([(folder, [self.tmp / "repo"])])
        with mock.patch.dict(os.environ, {"PDLC_REGISTRY": str(self.registry)}):
            self.assertEqual([p.path for p in load_registry()], [folder])

    def test_expands_the_home_folder(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            folder = self.make_profile("p")
            profiles = self.write_registry([("~/p", ["~/repo"])])
        self.assertEqual(profiles[0].path, folder)
        self.assertEqual(profiles[0].roots, (self.tmp / "repo",))

    def test_missing_profile_folder_names_the_fix(self):
        gone = self.tmp / "gone"
        with self.assertRaises(ProfileError) as caught:
            self.write_registry([(gone, [self.tmp / "repo"])])
        message = str(caught.exception)
        self.assertIn(
            f"Restore {gone}, or run `wf-init --remove {gone}` from a plain terminal to unregister it.", message
        )
        self.assertIn(str(self.registry), message)

    def test_malformed_registry_names_file_and_line(self):
        self.registry.write_text('[[profile]]\npath = "unclosed\n')
        with self.assertRaises(ProfileError) as caught:
            load_registry(self.registry)
        message = str(caught.exception)
        self.assertIn(str(self.registry), message)
        self.assertIn("line 2", message)

    def test_unreadable_registry_names_the_file(self):
        self.registry.mkdir()
        with self.assertRaises(ProfileError) as caught:
            load_registry(self.registry)
        self.assertIn(f"cannot read {self.registry}", str(caught.exception))

    def assert_registry_error(self, path=None):
        path = self.registry if path is None else path
        with self.assertRaises(ProfileError) as caught:
            load_registry(path)
        self.assertIn(str(path), str(caught.exception))

    def test_a_dangling_symlink_registry_is_an_error(self):
        self.registry.symlink_to(self.tmp / "absent.toml")
        self.assert_registry_error()

    def test_a_symlink_loop_registry_is_an_error(self):
        self.registry.symlink_to(self.registry)
        self.assert_registry_error()

    @unittest.skipIf(os.geteuid() == 0, "root ignores folder permissions")
    def test_a_registry_in_an_unreadable_folder_is_an_error(self):
        locked = self.tmp / "locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        self.assert_registry_error(locked / "profiles.toml")

    def test_a_registry_under_a_file_is_an_error(self):
        afile = self.tmp / "afile"
        afile.write_text("")
        self.assert_registry_error(afile / "profiles.toml")

    def test_invalid_utf8_registry_is_an_error(self):
        self.registry.write_bytes(b'[[profile]]\npath = "\xff"\n')
        self.assert_registry_error()

    def test_a_profile_path_that_is_a_file_says_so(self):
        afile = self.tmp / "afile"
        afile.write_text("")
        with self.assertRaises(ProfileError) as caught:
            self.write_registry([(afile, [self.tmp / "repo"])])
        self.assertIn(f"{afile} is not a folder", str(caught.exception))

    def test_a_fifo_or_device_registry_is_an_error_not_a_hang(self):
        # A hook that hangs times out, and a timed-out hook lets the call run.
        fifo = self.tmp / "fifo.toml"
        os.mkfifo(fifo)
        for path in [fifo, Path("/dev/zero")]:
            with self.subTest(path=path):
                with self.assertRaises(ProfileError) as caught:
                    load_registry(path)
                self.assertIn("not a regular file", str(caught.exception))

    def test_a_fifo_workflow_is_an_error_not_a_hang(self):
        folder = self.make_profile("p")
        profiles = self.write_registry([(folder, [self.tmp / "repo"])])
        (folder / "workflow.toml").unlink()
        os.mkfifo(folder / "workflow.toml")
        with self.assertRaises(ProfileError) as caught:
            load_workflow(profiles[0])
        self.assertIn("not a regular file", str(caught.exception))

    def test_paths_that_cannot_be_expanded_or_resolved_are_errors(self):
        folder = self.make_profile("p")
        cases = {
            "unknown user in path": '[[profile]]\npath = "~nosuchuser_pdlc/x"\nroots = ["/r"]\n',
            "unknown user in root": f'[[profile]]\npath = "{folder}"\nroots = ["~nosuchuser_pdlc/r"]\n',
            "NUL in path": '[[profile]]\npath = "/a\\u0000b"\nroots = ["/r"]\n',
            "NUL in root": f'[[profile]]\npath = "{folder}"\nroots = ["/a\\u0000b"]\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.registry.write_text(text)
                self.assert_registry_error()

    def test_a_symlink_loop_root_loads_or_raises_profile_error(self):
        # Python 3.11 raises RuntimeError resolving a loop; later versions do not.
        folder = self.make_profile("p")
        loop = self.tmp / "loop"
        loop.symlink_to(loop)
        self.registry.write_text(f'[[profile]]\npath = "{folder}"\nroots = ["{loop}"]\n')
        try:
            load_registry(self.registry)
        except ProfileError as error:
            self.assertIn(str(self.registry), str(error))

    def test_rejects_bad_entries(self):
        folder = self.make_profile("p")
        cases = {
            "profile is not a list": 'profile = "x"\n',
            "no path": '[[profile]]\nroots = ["/r"]\n',
            "path not a string": '[[profile]]\npath = 3\nroots = ["/r"]\n',
            "relative path": '[[profile]]\npath = "p"\nroots = ["/r"]\n',
            "no roots": f'[[profile]]\npath = "{folder}"\n',
            "empty roots": f'[[profile]]\npath = "{folder}"\nroots = []\n',
            "relative root": f'[[profile]]\npath = "{folder}"\nroots = ["r"]\n',
            "root not a string": f'[[profile]]\npath = "{folder}"\nroots = [1]\n',
            "unknown key": f'[[profile]]\npath = "{folder}"\nroots = ["/r"]\nroot = "/r"\n',
            "unknown top-level key": "profiles = []\n",
            "profile entry not a table": "profile = [1]\n",
            "empty profile table": "[[profile]]\n",
            "roots not a list": f'[[profile]]\npath = "{folder}"\nroots = "/r"\n',
            "roots a number": f'[[profile]]\npath = "{folder}"\nroots = 3\n',
            "profile a number": "profile = 3\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.registry.write_text(text)
                with self.assertRaises(ProfileError) as caught:
                    load_registry(self.registry)
                self.assertIn(str(self.registry), str(caught.exception))


class RegistryEditTest(TempTest):
    """read_registry and write_registry, which wf-init uses to add and remove entries."""

    def test_read_registry_returns_entries_as_written(self):
        # A missing profile folder is fine here: wf-init --remove must still work.
        self.registry.write_text('[[profile]]\npath = "~/gone"\nroots = ["~/code/x", "/abs"]\n')
        self.assertEqual(
            pdlc_profile.read_registry(self.registry), [{"path": "~/gone", "roots": ["~/code/x", "/abs"]}]
        )

    def test_read_registry_with_no_file_is_empty(self):
        self.assertEqual(pdlc_profile.read_registry(self.tmp / "none.toml"), [])

    def test_read_registry_uses_registry_path_when_none_is_given(self):
        self.registry.write_text('[[profile]]\npath = "/p"\nroots = ["/r"]\n')
        with mock.patch.dict(os.environ, {"PDLC_REGISTRY": str(self.registry)}):
            self.assertEqual(pdlc_profile.read_registry(), [{"path": "/p", "roots": ["/r"]}])

    def test_read_registry_checks_the_shape(self):
        cases = {
            "unknown key": '[[profile]]\npath = "/p"\nroots = ["/r"]\nextra = 1\n',
            "no path": '[[profile]]\nroots = ["/r"]\n',
            "empty roots": '[[profile]]\npath = "/p"\nroots = []\n',
            "not tables": 'profile = "x"\n',
            "unknown top-level key": 'profiles = []\n',
            "unparseable": "[[profile]\n",
            "path not a string": '[[profile]]\npath = 5\nroots = ["/r"]\n',
            "root not a string": '[[profile]]\npath = "/p"\nroots = ["/r", 5]\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.registry.write_text(text)
                with self.assertRaises(ProfileError):
                    pdlc_profile.read_registry(self.registry)

    def test_write_registry_round_trips_odd_characters(self):
        entries = [
            {"path": '/odd "quoted" \\ path\twith\nlines \xe9 \U0001f600 \x7f', "roots": ["/r1", "/r 2"]},
            {"path": "~/plain", "roots": ["~/code/a"]},
        ]
        pdlc_profile.write_registry(entries, self.registry)
        self.assertEqual(pdlc_profile.read_registry(self.registry), entries)

    def test_a_written_registry_loads(self):
        folder = self.make_profile("p")
        root = self.tmp / "root"
        root.mkdir()
        pdlc_profile.write_registry([{"path": str(folder), "roots": [str(root)]}], self.registry)
        self.assertEqual(load_registry(self.registry), [pdlc_profile.Profile(folder, (root,))])

    def test_write_registry_creates_the_folder_and_leaves_no_temp_file(self):
        registry = self.tmp / "config" / "pdlc" / "profiles.toml"
        pdlc_profile.write_registry([{"path": "/p", "roots": ["/r"]}], registry)
        self.assertEqual(os.listdir(registry.parent), ["profiles.toml"])

    def test_write_registry_writes_an_empty_list(self):
        pdlc_profile.write_registry([], self.registry)
        self.assertEqual(pdlc_profile.read_registry(self.registry), [])

    def test_write_registry_follows_a_symlinked_registry(self):
        target = self.tmp / "dotfiles" / "profiles.toml"
        target.parent.mkdir()
        target.write_text("")
        self.registry.symlink_to(target)
        pdlc_profile.write_registry([{"path": "/p", "roots": ["/r"]}], self.registry)
        self.assertTrue(self.registry.is_symlink())
        self.assertEqual(pdlc_profile.read_registry(target), [{"path": "/p", "roots": ["/r"]}])

    def test_write_registry_uses_registry_path_when_none_is_given(self):
        with mock.patch.dict(os.environ, {"PDLC_REGISTRY": str(self.registry)}):
            pdlc_profile.write_registry([{"path": "/p", "roots": ["/r"]}])
        self.assertEqual(pdlc_profile.read_registry(self.registry), [{"path": "/p", "roots": ["/r"]}])

    def test_a_failed_write_is_a_profile_error(self):
        blocker = self.tmp / "file"
        blocker.write_text("")
        with self.assertRaises(ProfileError) as caught:
            pdlc_profile.write_registry([{"path": "/p", "roots": ["/r"]}], blocker / "profiles.toml")
        self.assertIn("cannot write", str(caught.exception))

    def test_an_unwritable_path_is_a_profile_error_and_leaves_no_temp_file(self):
        folder = self.tmp / "reg"
        folder.mkdir()
        with self.assertRaises(ProfileError):
            pdlc_profile.write_registry([{"path": "/p" + chr(0xDCFF), "roots": ["/r"]}], folder / "profiles.toml")
        self.assertEqual(os.listdir(folder), [])

    def test_the_registry_lock_is_exclusive(self):
        import fcntl

        with pdlc_profile.registry_lock(self.registry):
            lock = self.registry.with_name("profiles.toml.lock")
            with open(lock, "a") as other:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with open(lock, "a") as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_the_registry_lock_sits_beside_a_symlinked_registrys_target(self):
        target = self.tmp / "dotfiles" / "profiles.toml"
        target.parent.mkdir()
        self.registry.symlink_to(target)
        with pdlc_profile.registry_lock(self.registry):
            self.assertTrue((target.parent / "profiles.toml.lock").exists())

    def test_toml_string_parses_back(self):
        import tomllib

        for value in ["", "plain", 'a "q"', "back\\slash", "\x00\x01\x1f\x7f", "tab\tnew\nline", "\xe9\U0001f600"]:
            with self.subTest(value=value):
                self.assertEqual(tomllib.loads("v = " + pdlc_profile.toml_string(value))["v"], value)


class FindProfileTest(TempTest):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.folder = self.make_profile("p")

    def test_finds_the_profile_from_its_root(self):
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertEqual(find_profile(self.repo, profiles).path, self.folder)

    def test_finds_the_profile_from_a_subfolder(self):
        sub = self.repo / "a" / "b"
        sub.mkdir(parents=True)
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertEqual(find_profile(sub, profiles).path, self.folder)

    def test_accepts_a_string_folder(self):
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertEqual(find_profile(str(self.repo), profiles).path, self.folder)

    def test_unregistered_folder_has_no_profile(self):
        other = self.tmp / "other"
        other.mkdir()
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertIsNone(find_profile(other, profiles))

    def test_a_sibling_with_a_longer_name_does_not_match(self):
        sibling = self.tmp / "repo2"
        sibling.mkdir()
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertIsNone(find_profile(sibling, profiles))

    def test_no_profiles_means_no_profile(self):
        self.assertIsNone(find_profile(self.repo, []))

    def test_longest_root_wins_when_roots_overlap(self):
        inner = self.repo / "inner"
        inner.mkdir()
        other = self.make_profile("q")
        profiles = self.write_registry([(self.folder, [self.repo]), (other, [inner])])
        self.assertEqual(find_profile(inner / "x", profiles).path, other)
        self.assertEqual(find_profile(self.repo / "y", profiles).path, self.folder)

    def test_longest_root_wins_whatever_the_order(self):
        inner = self.repo / "inner"
        inner.mkdir()
        other = self.make_profile("q")
        profiles = self.write_registry([(other, [inner]), (self.folder, [self.repo])])
        self.assertEqual(find_profile(inner, profiles).path, other)

    def test_first_listed_wins_on_a_tie(self):
        other = self.make_profile("q")
        profiles = self.write_registry([(other, [self.repo]), (self.folder, [self.repo])])
        self.assertEqual(find_profile(self.repo, profiles).path, other)

    def test_a_git_folder_under_a_root_does_not_match_its_checkout(self):
        # A repo made with --separate-git-dir keeps its git folder elsewhere;
        # only a main checkout's own .git folder points back to a checkout.
        checkout = self.tmp / "elsewhere"
        checkout.mkdir()
        git(checkout, "init", "-q", f"--separate-git-dir={self.repo / 'store'}")
        git(checkout, "commit", "-q", "--allow-empty", "-m", "start")
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertIsNone(find_profile(checkout, profiles))

    def test_a_worktree_finds_its_main_checkouts_profile(self):
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "start")
        worktree = self.tmp / "build-1"
        git(self.repo, "worktree", "add", "-q", "--detach", str(worktree))
        (worktree / "src").mkdir()
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertEqual(find_profile(worktree, profiles).path, self.folder)
        self.assertEqual(find_profile(worktree / "src", profiles).path, self.folder)

    def test_a_worktree_of_an_unregistered_repo_has_no_profile(self):
        other = self.tmp / "other"
        other.mkdir()
        git(other, "init", "-q")
        git(other, "commit", "-q", "--allow-empty", "-m", "start")
        worktree = self.tmp / "other-wt"
        git(other, "worktree", "add", "-q", "--detach", str(worktree))
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertIsNone(find_profile(worktree, profiles))

    def test_a_missing_folder_has_no_profile(self):
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertIsNone(find_profile(self.tmp / "nowhere", profiles))

    def test_a_root_registered_through_a_symlink_matches_the_real_folder(self):
        link = self.tmp / "link"
        link.symlink_to(self.repo)
        profiles = self.write_registry([(self.folder, [link])])
        self.assertEqual(find_profile(self.repo / "sub", profiles).path, self.folder)

    def test_a_folder_reached_through_a_symlink_matches(self):
        link = self.tmp / "link"
        link.symlink_to(self.repo)
        profiles = self.write_registry([(self.folder, [self.repo])])
        self.assertEqual(find_profile(link, profiles).path, self.folder)
        self.assertEqual(find_profile(str(link) + "/", profiles).path, self.folder)

    def test_expands_the_home_folder_in_the_folder(self):
        profiles = self.write_registry([(self.folder, [self.repo])])
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.assertEqual(find_profile("~/repo", profiles).path, self.folder)

    def test_git_variables_from_the_environment_are_ignored(self):
        git(self.repo, "init", "-q")
        other = self.tmp / "other"
        other.mkdir()
        git(other, "init", "-q")
        profiles = self.write_registry([(self.folder, [self.repo])])
        cases = {
            "GIT_DIR": {"GIT_DIR": str(self.repo / ".git")},
            "GIT_COMMON_DIR": {"GIT_COMMON_DIR": str(self.repo / ".git")},
            "GIT_WORK_TREE": {"GIT_DIR": str(self.repo / ".git"), "GIT_WORK_TREE": str(self.repo)},
        }
        for name, variables in cases.items():
            with self.subTest(name), mock.patch.dict(os.environ, variables):
                self.assertIsNone(find_profile(other, profiles))

    def test_a_folder_that_cannot_be_resolved_is_an_error(self):
        profiles = self.write_registry([(self.folder, [self.repo])])
        for folder in ["/a\x00b", "~nosuchuser_pdlc/x", "relative/folder", None, 3]:
            with self.subTest(folder=folder):
                with self.assertRaises(ProfileError):
                    find_profile(folder, profiles)

    def test_no_git_on_path_means_no_worktree_match(self):
        other = self.tmp / "other"
        other.mkdir()
        profiles = self.write_registry([(self.folder, [self.repo])])
        with mock.patch.dict(os.environ, {"PATH": str(self.tmp / "empty")}):
            self.assertIsNone(find_profile(other, profiles))


class LoadWorkflowTest(TempTest):
    def test_loads_workflow_toml(self):
        folder = self.make_profile("p", 'owner = "Mark"\n[commands]\ntest = "make test"\n')
        profiles = self.write_registry([(folder, [self.tmp / "repo"])])
        workflow = load_workflow(profiles[0])
        self.assertEqual(workflow["owner"], "Mark")
        self.assertEqual(workflow["commands"], {"test": "make test"})

    def test_malformed_workflow_names_file_and_line(self):
        folder = self.make_profile("p", 'owner = "Mark"\nkit = \n')
        profiles = self.write_registry([(folder, [self.tmp / "repo"])])
        with self.assertRaises(ProfileError) as caught:
            load_workflow(profiles[0])
        message = str(caught.exception)
        self.assertIn(str(folder / "workflow.toml"), message)
        self.assertIn("line 2", message)

    def test_missing_workflow_names_the_file(self):
        folder = self.make_profile("p")
        (folder / "workflow.toml").unlink()
        profiles = self.write_registry([(folder, [self.tmp / "repo"])])
        with self.assertRaises(ProfileError) as caught:
            load_workflow(profiles[0])
        self.assertIn(f"cannot read {folder / 'workflow.toml'}", str(caught.exception))

    def test_accepts_every_key_the_spec_lists(self):
        folder = self.make_profile(
            "p",
            'owner = "Mark"\nproduct_repo = "~/code/x"\nspec_files = ["SPEC.md"]\n'
            'state_dir = ".claude/advisor"\ndecision_log = "~/d.md"\nkit = "work"\n'
            'session_prefix = "acme"\n[commands]\ntest = "make test"\n'
            '[owner_only]\ntask_tags = ["[Approver]"]\n[no_session]\ntask_tags = ["[Keeper]"]\n'
            '[[protected]]\nneedle = "vault"\n',
        )
        profiles = self.write_registry([(folder, [self.tmp / "repo"])])
        self.assertEqual(load_workflow(profiles[0])["kit"], "work")

    def test_rejects_an_unknown_top_level_key(self):
        # A misspelled [[protected]] would otherwise load with nothing protected.
        for text in ['[[protect]]\nneedle = "vault"\n', '[[Protected]]\nneedle = "vault"\n', 'owners = "Mark"\n']:
            with self.subTest(text=text):
                folder = self.tmp / "p"
                shutil.rmtree(folder, ignore_errors=True)
                self.make_profile("p", text)
                profiles = self.write_registry([(folder, [self.tmp / "repo"])])
                with self.assertRaises(ProfileError) as caught:
                    load_workflow(profiles[0])
                self.assertIn(str(folder / "workflow.toml"), str(caught.exception))


class ProtectedEntriesTest(TempTest):
    def test_lists_entries_from_every_profile(self):
        a = self.make_profile(
            "a", '[[protected]]\nneedle = "secret-a"\nvariable = "A_DIR"\nmessage = "Ask."\n'
        )
        b = self.make_profile("b", '[[protected]]\nneedle = "secret-b"\n')
        c = self.make_profile("c", 'owner = "Mark"\n')
        profiles = self.write_registry(
            [(a, [self.tmp / "ra"]), (b, [self.tmp / "rb"]), (c, [self.tmp / "rc"])]
        )
        entries = protected_entries(profiles)
        self.assertEqual(
            [(e.needle, e.variable, e.message, e.source) for e in entries],
            [
                ("secret-a", "A_DIR", "Ask.", a / "workflow.toml"),
                ("secret-b", None, "", b / "workflow.toml"),
            ],
        )

    def test_no_profiles_means_no_entries(self):
        self.assertEqual(protected_entries([]), [])

    def test_a_variable_alone_is_allowed(self):
        a = self.make_profile("a", '[[protected]]\nvariable = "A_DIR"\n')
        profiles = self.write_registry([(a, [self.tmp / "ra"])])
        self.assertEqual(protected_entries(profiles)[0].variable, "A_DIR")

    def test_malformed_workflow_in_any_profile_raises(self):
        a = self.make_profile("a", '[[protected]]\nneedle = "secret-a"\n')
        b = self.make_profile("b", "[[protected]\n")
        profiles = self.write_registry([(a, [self.tmp / "ra"]), (b, [self.tmp / "rb"])])
        with self.assertRaises(ProfileError) as caught:
            protected_entries(profiles)
        self.assertIn(str(b / "workflow.toml"), str(caught.exception))

    def test_rejects_bad_entries(self):
        # A typo or a wrong type must not leave a folder quietly unprotected.
        cases = {
            "not a list": 'protected = "x"\n',
            "a number": "protected = 3\n",
            "neither needle nor variable": '[[protected]]\nmessage = "m"\n',
            "empty needle": '[[protected]]\nneedle = ""\n',
            "needle not a string": "[[protected]]\nneedle = 1\n",
            "variable not a name": '[[protected]]\nvariable = "A-DIR"\n',
            "variable starts with a digit": '[[protected]]\nvariable = "1DIR"\n',
            "message not a string": '[[protected]]\nneedle = "s"\nmessage = 2\n',
            "misspelled key": '[[protected]]\nneedle = "s"\nvarible = "A_DIR"\n',
            "entry not a table": "protected = [1]\n",
            "variable not a string": "[[protected]]\nvariable = 1\n",
            "whitespace needle": '[[protected]]\nneedle = " "\n',
            "tab and newline needle": '[[protected]]\nneedle = "\\t\\n"\n',
            "padded needle": '[[protected]]\nneedle = "vault "\n',
            "leading space needle": '[[protected]]\nneedle = " vault"\n',
            "invisible needle": '[[protected]]\nneedle = "\\u200b"\n',
            "invisible inside a needle": '[[protected]]\nneedle = "va\\u200bult"\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                folder = self.tmp / name.replace(" ", "-")
                folder.mkdir()
                (folder / "workflow.toml").write_text(text)
                profiles = self.write_registry([(folder, [self.tmp / "r"])])
                with self.assertRaises(ProfileError) as caught:
                    protected_entries(profiles)
                self.assertIn(str(folder / "workflow.toml"), str(caught.exception))


    def test_refuses_a_path_as_a_needle_and_does_not_repeat_it(self):
        paths = ["zorb/", "/zorb", "vexley/zorb", "~/vexley/zorb", "~zorb", "~", "/", " ~/vexley/zorb ", " ~zorb", "\tzorb/\n", "vexley/zo\u200brb"]
        for number, path in enumerate(paths):
            with self.subTest(path=ascii(path)):
                folder = self.make_profile(
                    f"p{number}",
                    f'[[protected]]\nneedle = "plain"\n[[protected]]\nneedle = {pdlc_profile.toml_string(path)}\nvariable = "A_DIR"\n',
                )
                profiles = self.write_registry([(folder, [self.tmp / "r"])])
                with self.assertRaises(ProfileError) as caught:
                    protected_entries(profiles)
                self.assertEqual(
                    str(caught.exception),
                    f"{folder / 'workflow.toml'}: protected entry 2: needle must be the folder's name, not its path: "
                    "no / in it and no ~ at the start",
                )

    def test_a_folder_name_with_odd_characters_is_a_needle(self):
        for name in ("a~x", "zorb~", ".zorb", "a b", "<folder-name>", "a\\b"):
            with self.subTest(name=name):
                shutil.rmtree(self.tmp / "p", ignore_errors=True)
                folder = self.make_profile("p", f"[[protected]]\nneedle = {pdlc_profile.toml_string(name)}\n")
                self.assertEqual(protected_entries(self.write_registry([(folder, [self.tmp / "r"])]))[0].needle, name)


class ImportRuleTest(unittest.TestCase):
    """Every caller adds <its own folder>/../lib to sys.path, nothing more."""

    CALLER = pdlc_profile.IMPORT_RULE + "\nprint(pdlc_profile.__file__)\n"

    def run_caller(self, hooks_dir):
        hooks_dir.mkdir(parents=True)
        lib_dir = hooks_dir.parent / "lib"
        lib_dir.mkdir()
        shutil.copy(REPO / "lib" / "pdlc_profile.py", lib_dir)
        (hooks_dir / "caller.py").write_text(self.CALLER)
        result = subprocess.run(
            [sys.executable, "-I", str(hooks_dir / "caller.py")],
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 0)
        return Path(result.stdout.strip()).resolve()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_imports_from_the_plugin_layout(self):
        found = self.run_caller(self.tmp / "plugin" / "hooks")
        self.assertEqual(found, self.tmp / "plugin" / "lib" / "pdlc_profile.py")

    def test_imports_from_the_installed_layout(self):
        hooks = self.tmp / "home" / ".claude" / "hooks" / "pdlc" / "hooks"
        found = self.run_caller(hooks)
        self.assertEqual(found, hooks.parent / "lib" / "pdlc_profile.py")


if __name__ == "__main__":
    unittest.main()
