"""Tests for bin/wf-start, with a fake rex and claude-kit on PATH that record their arguments.

The real rex needs the Rex app, so the fake serves a session list from a file
and logs every call. The registry, profiles and product repos are temp folders.
"""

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
WF_START = REPO / "bin" / "wf-start"

FAKE_REX = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["rex", *args]) + "\\n")
if os.environ.get("FAKE_REX_FAIL") and os.environ["FAKE_REX_FAIL"] in " ".join(args):
    sys.exit("Error: fake failure")
if "-b" in args and "-s" not in args:  # the real rex looks for the block only in one session
    sys.exit("Error: block target " + args[args.index("-b") + 1] + " not found")
if args[:2] == ["session", "ls"]:
    print(Path(os.environ["FAKE_REX_SESSIONS"]).read_text())
elif args[:2] == ["client", "ls"]:
    print(Path(os.environ["FAKE_REX_CLIENTS"]).read_text())
elif args[0] == "whoami":
    # The real rex leaves session_id out when REX_BLOCK names a block that is gone.
    print(json.dumps({{"session_id": "session:me"}} if os.environ["REX_BLOCK"] == "block:mine" else {{"pid": 1}}))
elif args[0] == "new":
    print(json.dumps({{"session_id": "session:new", "initial_windows": [{{"window_id": "window:1", "block_ids": ["block:new"]}}]}}))
elif args[:2] == ["window", "new"]:
    print(json.dumps({{"window_id": "window:2", "block_ids": ["block:window"]}}))
elif args[0] == "split":
    print(json.dumps({{"anchor_id": "block:mine", "block_ids": ["block:split"]}}))
"""

FAKE_KIT = f"""#!{sys.executable}
import json, os, sys
if sys.argv[1:] == ["kits"]:
    print("main\\t/home/.claude\\t\\tc\\naddy\\t/home/.claude-addy\\t\\tcadd")
    sys.exit(os.environ.get("FAKE_KITS_FAIL"))
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["claude-kit", os.getcwd(), *sys.argv[1:]]) + "\\n")
"""

FAKE_PS = f"""#!{sys.executable}
import json, os, sys
if os.environ.get("FAKE_PS_FAIL"):
    sys.exit("ps: fake failure")
assert sys.argv[1:4] == ["-o", "comm=", "-p"], sys.argv
found = json.loads(os.environ["FAKE_PS"]).get(sys.argv[4])
print(found) if found else sys.exit(1)
"""

# As Rex 1.0.1 lists them. The Mac app opens a second client with no info, and
# an app on another Mac, connected over ssh, shows the unix transport as well.
REX_APP = "/Applications/Rex.app/Contents/MacOS/Rex"
REX_CLI = "/Applications/Rex Server.app/Contents/MacOS/rex"
PROCESSES = {"11": REX_APP, "12": REX_APP, "21": "sshd-session: someone", "31": REX_CLI}
APP = {"client_id": "client:app", "info": {"kind": "app"}, "principal": {"transport": "unix", "pid": 11}}
NO_INFO = {"client_id": "client:none", "principal": {"transport": "unix", "pid": 11}}
SSH_MAC = {"client_id": "client:ssh", "info": {"kind": "app"}, "principal": {"transport": "unix", "pid": 21}}
PHONE = {"client_id": "client:phone", "info": {"kind": "app"}, "principal": {"transport": "tailscale"}}
CLI = {"client_id": "client:cli", "info": {"kind": "cli"}, "principal": {"transport": "unix", "pid": 31}}
FIRST_MESSAGE = "Run your restart procedure."


class WfStartBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.write_tool("rex", FAKE_REX)
        self.write_tool("claude-kit", FAKE_KIT)
        self.write_tool("ps", FAKE_PS)
        self.log = self.tmp / "calls.log"
        self.registry = self.tmp / "profiles.toml"
        self.sessions = self.tmp / "sessions.json"
        self.set_sessions(("other", "session:other"))
        self.clients = self.tmp / "clients.json"
        self.set_clients(NO_INFO, APP, CLI)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "PDLC_REGISTRY": str(self.registry),
            "FAKE_LOG": str(self.log),
            "FAKE_REX_SESSIONS": str(self.sessions),
            "FAKE_REX_CLIENTS": str(self.clients),
            "FAKE_PS": json.dumps(PROCESSES),
        }
        self.add_project("coderay")

    def write_tool(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def set_sessions(self, *pairs):
        self.sessions.write_text(json.dumps({"sessions": [{"label": label, "session_id": sid} for label, sid in pairs]}))

    def set_clients(self, *clients):
        self.clients.write_text(json.dumps({"clients": clients}))

    def add_project(self, folder, prefix=None, kit="addy", profile=None):
        repo = self.tmp / "code" / folder
        repo.mkdir(parents=True)
        home = self.tmp / "profiles" / (profile or folder)
        home.mkdir(parents=True)
        (home / "workflow.toml").write_text(
            f'product_repo = {json.dumps(str(repo))}\nkit = "{kit}"\nsession_prefix = "{prefix or folder}"\n'
        )
        with self.registry.open("a") as out:
            out.write(f"[[profile]]\npath = {json.dumps(str(home))}\nroots = [{json.dumps(str(repo))}]\n")
        return repo

    def start(self, *args, cwd=None, in_rex=False, **env):
        full = {**self.env, **env, **({"REX_BLOCK": "block:mine"} if in_rex else {})}
        return subprocess.run(
            [sys.executable, str(WF_START), *args], capture_output=True, text=True, env=full, cwd=cwd or self.tmp, timeout=60
        )

    def calls(self, *start):
        """The logged calls that begin with these words."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [c for c in map(json.loads, lines) if c[: len(start)] == list(start)]

    def changes(self):
        """The calls that open, type into, rename or switch anything."""
        reads = (["rex", "session", "ls"], ["rex", "client", "ls"], ["rex", "whoami"])
        return [c for c in self.calls() if not any(c[: len(r)] == r for r in reads)]

    def assert_ok(self, result):
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)

    def assert_refused(self, result, *texts):
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue(result.stderr.startswith("wf-start: "), result.stderr)
        for text in texts:
            self.assertIn(text, result.stderr)
        self.assertEqual(self.changes(), [])

    def command(self, name="coderay", kit="addy", message=FIRST_MESSAGE):
        words = ["claude-kit", kit, "--agent", "pdlc:coordinator", "--effort", "high", "-n", f"{name}-coordinator"]
        return words + ([message] if message else [])

    def assert_typed(self, session, block, command):
        (call,) = self.calls("rex", "send")
        self.assertEqual(call[:7], ["rex", "send", "-s", session, "-b", block, "--"])
        self.assertEqual(call[7][-1], "\r")
        self.assertEqual(shlex.split(call[7][:-1]), command)


class WfStartTest(WfStartBase):
    # Which project

    def test_a_name_opens_a_session_types_the_command_and_goes_there(self):
        result = self.start("coderay")
        self.assert_ok(result)
        repo = str(self.tmp / "code" / "coderay")
        self.assertEqual(self.calls("rex", "new"), [["rex", "new", "coderay-coordinator", "-c", repo, "--json"]])
        self.assert_typed("session:new", "block:new", self.command())
        self.assertEqual(
            self.calls("rex", "-C"), [["rex", "-C", "client:app", "do", "session.select", "session_id=session:new"]]
        )
        self.assertEqual(self.changes(), self.calls("rex", "new") + self.calls("rex", "send") + self.calls("rex", "-C"))
        self.assertEqual(result.stdout, "Started coderay-coordinator in a new Rex session, coderay-coordinator.\n")

    def test_with_no_project_uses_the_one_the_current_folder_is_in(self):
        inside = self.tmp / "code" / "coderay" / "src" / "deep"
        inside.mkdir(parents=True)
        self.assert_ok(self.start(cwd=inside))
        self.assertEqual(self.calls("rex", "new")[0][2:5], ["coderay-coordinator", "-c", str(self.tmp / "code" / "coderay")])

    def test_a_folder_works_too(self):
        self.assert_ok(self.start("code/coderay"))
        self.assertEqual(self.calls("rex", "new")[0][2], "coderay-coordinator")

    def test_a_project_answers_to_its_folder_its_profile_and_its_prefix(self):
        self.add_project("homelab", prefix="holocron", kit="main", profile="holocron-connector")
        for name in ("homelab", "holocron", "holocron-connector"):
            with self.subTest(name=name):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start(name))
                self.assertEqual(
                    self.calls("rex", "new")[0][2:5], ["holocron-coordinator", "-c", str(self.tmp / "code" / "homelab")]
                )
                self.assert_typed("session:new", "block:new", self.command("holocron", "main"))

    def test_a_registered_name_wins_over_a_folder_of_that_name_here(self):
        (self.tmp / "coderay").mkdir()
        self.assert_ok(self.start("coderay"))
        self.assertEqual(self.calls("rex", "new")[0][4], str(self.tmp / "code" / "coderay"))

    def test_the_first_root_names_and_places_a_project_with_several(self):
        self.add_project("homelab", prefix="holocron", profile="connector")
        (self.tmp / "code" / "notes").mkdir()
        entry = f"roots = [{json.dumps(str(self.tmp / 'code' / 'homelab'))}"
        self.registry.write_text(self.registry.read_text().replace(entry, f"{entry}, {json.dumps(str(self.tmp / 'code' / 'notes'))}"))
        workflow = self.tmp / "profiles" / "connector" / "workflow.toml"
        workflow.write_text('kit = "main"\nsession_prefix = "holocron"\n')  # no product_repo
        for args, cwd in ((["homelab"], None), ([], self.tmp / "code" / "notes")):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start(*args, cwd=cwd))
                self.assertEqual(self.calls("rex", "new")[0][4], str(self.tmp / "code" / "homelab"))
        self.add_project("other", prefix="homelab")
        self.log.unlink()
        self.assert_refused(self.start("homelab"), "code/homelab", "code/other")

    def test_a_name_two_projects_share_is_refused(self):
        self.add_project("other", prefix="coderay")
        self.assert_refused(self.start("coderay"), "more than one project", "code/coderay", "code/other")

    def test_an_unknown_name_is_refused_and_lists_the_known_ones(self):
        self.add_project("homelab", prefix="holocron")
        self.assert_refused(self.start("nope"), "nope", "Projects that are set up: coderay, holocron, homelab.")

    def test_an_unknown_name_says_how_to_set_up_a_new_project(self):
        self.assert_refused(self.start("nope"), "To set up a new one, run `wf-start --kit <kit>` in its folder.")

    def test_another_projects_broken_profile_does_not_get_in_the_way(self):
        self.add_project("broken")
        (self.tmp / "profiles" / "broken" / "workflow.toml").write_text("not toml")
        self.assert_ok(self.start("coderay"))
        self.log.unlink()
        self.assert_refused(self.start("broken"), "workflow.toml")

    def test_a_broken_registry_is_one_line_not_a_traceback(self):
        self.registry.write_text("not toml")
        self.assert_refused(self.start("coderay"), "profiles.toml")

    def test_a_missing_product_repo_is_refused(self):
        (self.tmp / "code" / "coderay").rmdir()
        self.assert_refused(self.start("coderay"), "product_repo", "code/coderay")

    def test_product_repo_comes_before_the_first_root_and_may_start_with_a_tilde(self):
        real = self.tmp / "elsewhere"
        real.mkdir()
        workflow = self.tmp / "profiles" / "coderay" / "workflow.toml"
        workflow.write_text('product_repo = "~/elsewhere"\nkit = "addy"\nsession_prefix = "coderay"\n')
        self.assert_ok(self.start("coderay"))
        self.assertEqual(self.calls("rex", "new")[0][4], str(real))

    def test_a_product_repo_that_is_not_a_full_path_is_refused(self):
        workflow = self.tmp / "profiles" / "coderay" / "workflow.toml"
        for repo in ("code/coderay", "~nosuchuser/x", "/a\\u0000b"):
            with self.subTest(repo=repo):
                workflow.write_text(f'product_repo = "{repo}"\nkit = "addy"\nsession_prefix = "coderay"\n')
                self.assert_refused(self.start("coderay"), "product_repo", "is not the full path")

    def test_a_path_with_an_unknown_user_is_refused(self):
        self.assert_refused(self.start("~nosuchuser/x"), "~nosuchuser/x")

    def test_a_name_that_rex_would_read_as_an_option_is_refused(self):
        self.add_project("odd", prefix="-x")
        self.assert_refused(self.start("odd"), "-x", "dash")
        new = self.tmp / "code" / "-y"
        new.mkdir()
        self.assert_refused(self.start("--kit", "addy", cwd=new), "-y", "dash")
        self.assert_refused(self.start("--kit", "addy", cwd="/"), "no name")

    def test_a_name_may_start_with_a_dot(self):
        repo = self.add_project(".dotfiles")
        self.assert_ok(self.start(".dotfiles"))
        self.assertEqual(self.calls("rex", "new")[0][2:5], [".dotfiles-coordinator", "-c", str(repo)])

    def test_a_linked_product_repo_is_known_by_its_real_name(self):
        repo = self.add_project("homelab", prefix="holocron")
        link = self.tmp / "link"
        link.symlink_to(repo)
        workflow = self.tmp / "profiles" / "homelab" / "workflow.toml"
        workflow.write_text(f'product_repo = "{link}"\nkit = "main"\nsession_prefix = "holocron"\n')
        self.set_sessions(("homelab-coordinator", "session:open"))
        self.assertIn("homelab-coordinator is already open", self.start("holocron").stdout)

    def test_a_path_that_cannot_be_followed_is_refused(self):
        loop = self.tmp / "loop"
        loop.symlink_to(loop)
        self.assert_refused(self.start("./loop"), "loop")
        closed = self.tmp / "closed"
        closed.mkdir()
        closed.chmod(0o000)
        self.addCleanup(closed.chmod, 0o755)
        self.assert_refused(self.start("closed/inside"), "closed/inside")

    def test_a_deleted_current_folder_is_refused(self):
        gone = self.tmp / "gone"
        gone.mkdir()
        script = f"cd {shlex.quote(str(gone))} && rmdir {shlex.quote(str(gone))} && exec {shlex.quote(sys.executable)} {shlex.quote(str(WF_START))}"
        result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=self.env, timeout=60)
        self.assert_refused(result, "current folder")

    def test_inside_a_profile_folder_uses_that_profile(self):
        # Projects can share a second root, such as the repo that holds their profiles.
        shared = self.tmp / "profiles"
        self.add_project("beta")
        self.registry.write_text(self.registry.read_text().replace('"]', f'", {json.dumps(str(shared))}]'))
        self.assert_ok(self.start(cwd=shared / "beta"))
        self.assertEqual(self.calls("rex", "new")[0][2], "beta-coordinator")
        self.log.unlink()
        (shared / "beta" / "notes").mkdir()
        self.assert_ok(self.start(cwd=shared / "beta" / "notes"))
        self.assertEqual(self.calls("rex", "new")[0][2], "beta-coordinator")
        self.log.unlink()
        self.assert_ok(self.start(cwd=self.tmp / "code" / "beta"))  # its own repo is not shared
        self.assertEqual(self.calls("rex", "new")[0][2], "beta-coordinator")
        self.log.unlink()
        self.assert_refused(self.start(cwd=shared), "more than one project", "code/coderay", "code/beta")

    # A project that is not set up yet

    def test_a_new_folder_with_a_registered_projects_name_is_refused(self):
        moved = self.tmp / "moved" / "coderay"
        moved.mkdir(parents=True)
        self.assert_refused(self.start("--kit", "addy", cwd=moved), "coderay", "code/coderay", "docs/setup.md")
        self.add_project("homelab", prefix="holocron")
        moved = self.tmp / "moved" / "homelab"
        moved.mkdir()
        self.assert_refused(self.start("--kit", "addy", cwd=moved), "homelab", "code/homelab", "docs/setup.md")

    def test_a_new_project_works_without_git(self):
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        self.assert_ok(self.start("--kit", "addy", cwd=new, PATH=str(self.bin)))
        self.assertEqual(self.calls("rex", "new")[0][2:5], ["recipes-coordinator", "-c", str(new)])

    def test_an_unknown_kit_is_refused_and_lists_the_known_ones(self):
        for kit in ("ady", "add"):
            with self.subTest(kit=kit):
                self.assert_refused(self.start("coderay", "--kit", kit), f"kit called {kit}.", "main, addy")
        self.add_project("old", kit="gone")
        self.assert_refused(self.start("old"), "gone", "old/workflow.toml")

    def test_a_failed_kit_list_is_reported(self):
        self.assert_refused(self.start("coderay", FAKE_KITS_FAIL="no kits.conf"), "claude-kit kits", "no kits.conf")

    def test_a_failed_kit_list_is_reported_when_a_new_project_has_no_kit(self):
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        with_kit = self.start("--kit", "addy", cwd=new, FAKE_KITS_FAIL="no kits.conf")
        without = self.start(cwd=new, FAKE_KITS_FAIL="no kits.conf")
        self.assert_refused(without, "`claude-kit kits` failed: no kits.conf")
        self.assertEqual(without.stderr, with_kit.stderr)

    def test_a_new_project_with_no_kits_to_choose_from_says_so(self):
        self.write_tool("claude-kit", "#!/bin/sh\n")
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        self.assert_refused(self.start(cwd=new), "Your kits: none.")

    def test_a_half_filled_profile_is_named_after_its_repo_not_its_profile_folder(self):
        self.add_project("half", prefix="<prefix>", kit="<kit>", profile="half-profile")
        self.assert_ok(self.start("half", "--kit", "addy"))
        self.assert_typed("session:new", "block:new", self.command("half"))

    def test_a_new_project_needs_a_kit_and_is_named_after_its_folder(self):
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        self.assert_refused(
            self.start(cwd=new), "recipes is not set up yet", "run `wf-start --kit <kit>` in its folder", "Your kits: main, addy."
        )
        self.assert_ok(self.start("--kit", "addy", cwd=new))
        self.assertEqual(self.calls("rex", "new"), [["rex", "new", "recipes-coordinator", "-c", str(new), "--json"]])
        self.assert_typed("session:new", "block:new", self.command("recipes"))

    def test_a_new_project_in_a_subfolder_of_a_repo_starts_at_the_top(self):
        new = self.tmp / "code" / "recipes"
        (new / "src").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(new)], check=True)
        self.assert_ok(self.start("--kit", "addy", cwd=new / "src"))
        self.assertEqual(self.calls("rex", "new")[0][2:5], ["recipes-coordinator", "-c", str(new)])

    def test_git_variables_for_another_repo_are_ignored(self):
        new, other = self.tmp / "code" / "recipes", self.tmp / "code" / "other"
        for repo in (new, other):
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
        self.assert_ok(self.start("--kit", "addy", cwd=new, GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other)))
        self.assertEqual(self.calls("rex", "new")[0][2], "recipes-coordinator")

    def test_works_with_no_registry_at_all(self):
        self.registry.unlink()
        self.assert_ok(self.start("code/coderay", "--kit", "addy"))
        self.assert_typed("session:new", "block:new", self.command())

    def test_a_half_filled_profile_counts_as_not_set_up(self):
        repo = self.add_project("half", prefix="<prefix>", kit="<kit>")
        self.assert_refused(
            self.start(cwd=repo), "half is not set up yet", "run `wf-start --kit <kit>` in its folder", "Your kits: main, addy."
        )
        self.assert_ok(self.start("--kit", "addy", cwd=repo))
        self.assert_typed("session:new", "block:new", self.command("half"))

    def test_kit_overrides_the_profiles(self):
        self.assert_ok(self.start("coderay", "--kit", "main"))
        self.assert_typed("session:new", "block:new", self.command(kit="main"))

    # Where it opens

    def test_window_opens_a_tab_in_this_session(self):
        for flag in ("--window", "--tab", "-w"):
            with self.subTest(flag=flag):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start("coderay", flag, in_rex=True))
                repo = str(self.tmp / "code" / "coderay")
                self.assertEqual(
                    self.calls("rex", "window"),
                    [["rex", "window", "new", "coderay-coordinator", "-s", "session:me", "-c", repo, "--json"]],
                )
                self.assert_typed("session:me", "block:window", self.command())
                self.assertEqual(self.calls("rex", "new") + self.calls("rex", "-C") + self.calls("rex", "session", "rename"), [])

    def test_split_opens_a_pane_beside_this_one(self):
        for side in ("right", "left", "above", "below"):
            with self.subTest(side=side):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start("coderay", "--split", side, in_rex=True))
                repo = str(self.tmp / "code" / "coderay")
                self.assertEqual(
                    self.calls("rex", "split"), [["rex", "split", "-s", "session:me", "-b", "block:mine", "--split", side, "-c", repo, "--json"]]
                )
                self.assert_typed("session:me", "block:split", self.command())

    def test_window_split_and_here_need_a_live_rex_terminal(self):
        # Outside Rex, --here would run a coordinator with no session to name,
        # so the next wf-start would start a second one.
        for flags in (["--window"], ["--split", "right"], ["--here"]):
            with self.subTest(flags=flags):
                self.assert_refused(self.start("coderay", *flags), "inside Rex")
                self.assert_refused(self.start("coderay", *flags, REX_BLOCK="block:gone"), "inside Rex")

    def test_a_new_session_does_not_need_a_live_rex_terminal(self):
        self.assert_ok(self.start("coderay", REX_BLOCK="block:gone"))
        self.assertEqual(len(self.calls("rex", "new")), 1)

    def test_here_renames_this_session_and_runs_the_command_in_the_project(self):
        self.assert_ok(self.start("coderay", "--here", in_rex=True))
        self.assertEqual(
            self.changes(),
            [
                ["rex", "session", "rename", "session:me", "coderay-coordinator"],
                ["claude-kit", str(self.tmp / "code" / "coderay"), *self.command()[1:]],
            ],
        )

    def test_here_starts_again_in_a_session_that_already_has_the_name(self):
        self.set_sessions(("coderay-coordinator", "session:me"))
        self.assert_ok(self.start("coderay", "--here", in_rex=True))
        self.assertEqual([c[0] for c in self.changes()], ["claude-kit"])

    def test_here_keeps_the_name_of_another_roles_session(self):
        for label in ("alpha-coordinator", "coderay-advisor", "alpha-build-task-7"):
            with self.subTest(label=label):
                self.log.unlink(missing_ok=True)
                self.set_sessions((label, "session:me"))
                self.assert_ok(self.start("coderay", "--here", in_rex=True))
                self.assertEqual([c[0] for c in self.changes()], ["claude-kit"])

    def test_here_changes_nothing_when_it_cannot_enter_the_folder(self):
        repo = self.tmp / "code" / "coderay"
        repo.chmod(0o000)
        self.addCleanup(repo.chmod, 0o755)
        self.assert_refused(self.start("coderay", "--here", in_rex=True), "code/coderay")

    def test_only_one_place_at_a_time(self):
        result = self.start("coderay", "--here", "--window", in_rex=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not allowed with", result.stderr)
        self.assertEqual(self.calls(), [])

    # Already open

    def test_a_coordinator_that_is_already_open_is_shown_not_started_twice(self):
        self.set_sessions(("coderay-coordinator", "session:open"))
        for flags in ([], ["--window"], ["--split", "right"]):
            with self.subTest(flags=flags):
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", *flags, in_rex=True)
                self.assert_ok(result)
                self.assertEqual(
                    self.changes(), [["rex", "-C", "client:app", "do", "session.select", "session_id=session:open"]]
                )
                self.assertIn("already open", result.stdout)
                self.assertIn("`wf-start coderay --here`", result.stdout)

    def test_only_the_exact_name_counts_as_open(self):
        self.set_sessions(("coderay-coordinator-old", "session:a"), ("my-coderay-coordinator", "session:b"))
        self.assert_ok(self.start("coderay"))
        self.assertEqual(len(self.calls("rex", "new")), 1)

    def test_a_session_named_before_setup_chose_another_prefix_counts_as_open(self):
        # A project's first session is named after its folder. The prefix is
        # chosen during setup, and the coordinator never renames its session.
        self.add_project("homelab", prefix="holocron")
        self.set_sessions(("homelab-coordinator", "session:open"))
        result = self.start("holocron")
        self.assert_ok(result)
        self.assertIn("homelab-coordinator is already open", result.stdout)
        self.assertEqual(self.calls("rex", "new"), [])
        self.assertEqual(self.calls("rex", "-C")[0][-1], "session_id=session:open")

    def test_another_projects_session_with_this_folders_name_does_not_count(self):
        self.add_project("shared", prefix="mine")
        self.add_project("elsewhere", prefix="shared")
        self.set_sessions(("shared-coordinator", "session:open"))
        self.assert_ok(self.start("mine"))
        self.assertEqual(self.calls("rex", "new")[0][2], "mine-coordinator")

    def test_two_repos_with_one_folder_name_are_never_mixed_up(self):
        self.add_project("a/app", prefix="a-app", profile="a-app")
        self.add_project("b/app", prefix="b-app", profile="b-app")
        self.set_sessions(("app-coordinator", "session:unclear"))
        self.assert_ok(self.start("b-app"))
        self.assertEqual(self.calls("rex", "new")[0][2], "b-app-coordinator")
        self.log.unlink()
        self.assert_ok(self.start("b-app", "--here", in_rex=True))
        self.assertEqual([c[0] for c in self.changes()], ["rex", "claude-kit"])

    def test_a_prefix_two_projects_use_is_refused(self):
        self.add_project("b/coderay", prefix="<prefix>", profile="second")  # half set up, so named after its folder
        self.assert_refused(self.start(cwd=self.tmp / "code" / "coderay"), "session_prefix", "code/b/coderay")
        self.add_project("third", prefix="coderay")
        for name in ("second", "third"):
            with self.subTest(name=name):
                self.assert_refused(self.start(name), "session_prefix", "coderay")

    def test_a_dry_run_does_not_switch_to_an_open_session(self):
        self.set_sessions(("coderay-coordinator", "session:open"))
        self.assert_ok(self.start("coderay", "--dry-run"))
        self.assertEqual(self.changes(), [])

    def test_the_way_to_start_again_repeats_what_the_profile_does_not_know(self):
        new = self.tmp / "code" / "my recipes"
        new.mkdir()
        self.set_sessions(("coderay-coordinator", "session:a"), ("my recipes-coordinator", "session:b"))
        self.assertIn("`wf-start coderay --here --kit main`", self.start("coderay", "--kit", "main").stdout)
        self.assertIn(f"`wf-start '{new}' --here --kit addy`", self.start("--kit", "addy", cwd=new).stdout)

    def test_here_refuses_when_another_session_is_the_coordinator(self):
        self.set_sessions(("coderay-coordinator", "session:open"))
        self.assert_refused(self.start("coderay", "--here", in_rex=True), "already open", "`rex kill coderay-coordinator`")
        self.add_project("homelab", prefix="holocron")
        self.set_sessions(("homelab-coordinator", "session:open"))
        self.assert_refused(self.start("holocron", "--here", in_rex=True), "already open", "`rex kill homelab-coordinator`")

    # The first message

    def test_prompt_replaces_the_first_message(self):
        message = "Run your restart procedure, then tell me what's next; cost < $5 & \"done\"?"
        self.assert_ok(self.start("coderay", "--prompt", message))
        self.assert_typed("session:new", "block:new", self.command(message=message))

    def test_an_empty_prompt_sends_no_first_message(self):
        self.assert_ok(self.start("coderay", "--prompt", ""))
        self.assert_typed("session:new", "block:new", self.command(message=None))

    def test_a_prompt_that_starts_with_a_dash_is_refused(self):
        self.assert_refused(self.start("coderay", "--prompt=--version"), "--prompt")

    def test_a_prompt_with_a_line_break_or_control_character_is_refused(self):
        for message in ("one\ntwo", "tab\there", "\x1b[A"):
            with self.subTest(message=message):
                self.assert_refused(self.start("coderay", "--prompt", message), "one line")

    def test_a_prompt_too_long_to_type_is_refused(self):
        # A terminal can drop the end of a line of over 1,024 bytes typed before the shell is ready.
        self.assert_refused(self.start("coderay", "--prompt", "x" * 950), "too long")
        self.assert_ok(self.start("coderay", "--prompt", "x" * 700))
        self.assert_ok(self.start("coderay", "--here", "--prompt", "x" * 950, in_rex=True))

    # Going there, dry runs and failures

    def test_empty_lists_from_rex_are_not_a_crash(self):
        self.sessions.write_text('{"sessions": null}')
        self.clients.write_text('{"clients": null}')
        result = self.start("coderay")
        self.assert_ok(result)
        self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

    def test_says_where_to_go_when_it_cannot_switch_the_app(self):
        no_principal = {"client_id": "client:old", "info": {"kind": "app"}}
        gone = {**APP, "client_id": "client:gone", "principal": {"transport": "unix", "pid": 99}}
        second = {**APP, "client_id": "client:two", "principal": {"transport": "unix", "pid": 12}}
        relayed = {**APP, "client_id": "client:relayed", "principal": {"transport": "unix", "pid": 31}}
        for clients in ([CLI], [PHONE], [SSH_MAC], [no_principal], [gone], [relayed], [APP, second]):
            with self.subTest(clients=[c["client_id"] for c in clients]):
                self.log.unlink(missing_ok=True)
                self.set_clients(*clients)
                result = self.start("coderay")
                self.assert_ok(result)
                self.assertEqual(self.calls("rex", "-C"), [])
                self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

    def test_a_failed_ps_is_not_a_failed_start(self):
        result = self.start("coderay", FAKE_PS_FAIL="1")
        self.assert_ok(result)
        self.assertEqual(self.calls("rex", "-C"), [])
        self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

    def test_a_missing_ps_is_not_a_failed_start(self):
        # A PATH with no ps: only the fakes, and the git that finding a project needs.
        (self.bin / "ps").unlink()
        (self.bin / "git").symlink_to(shutil.which("git"))
        result = self.start("coderay", PATH=str(self.bin))
        self.assert_ok(result)
        self.assertEqual(self.calls("rex", "-C"), [])
        self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

    def test_switches_the_app_on_this_machine_and_no_other(self):
        for clients in ([APP, PHONE], [PHONE, APP], [APP, SSH_MAC], [SSH_MAC, APP], [NO_INFO, PHONE, SSH_MAC, APP]):
            with self.subTest(clients=[c["client_id"] for c in clients]):
                self.log.unlink(missing_ok=True)
                self.set_clients(*clients)
                result = self.start("coderay")
                self.assert_ok(result)
                self.assertEqual(
                    self.calls("rex", "-C"),
                    [["rex", "-C", "client:app", "do", "session.select", "session_id=session:new"]],
                )
                self.assertNotIn("Go to", result.stdout)

    def test_a_failed_switch_is_not_a_failed_start(self):
        result = self.start("coderay", FAKE_REX_FAIL="session.select")
        self.assert_ok(result)
        self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

    def test_dry_run_shows_the_plan_and_changes_nothing(self):
        for flags in ([], ["--window"], ["--split", "below"], ["--here"]):
            with self.subTest(flags=flags):
                result = self.start("coderay", "--dry-run", *flags, in_rex=True)
                self.assert_ok(result)
                self.assertIn(shlex.join(self.command()), result.stdout)
                self.assertIn(str(self.tmp / "code" / "coderay"), result.stdout)
                self.assertEqual(self.changes(), [])

    def test_a_rex_failure_is_reported_in_its_own_words(self):
        result = self.start("coderay", FAKE_REX_FAIL="new coderay")
        self.assertEqual(result.returncode, 1)
        self.assertIn("wf-start: rex new failed: Error: fake failure", result.stderr)
        self.assertEqual(self.calls("rex", "send"), [])

    def test_a_command_that_could_not_be_typed_says_how_to_try_again(self):
        result = self.start("coderay", FAKE_REX_FAIL="send -s")
        self.assertEqual(result.returncode, 1)
        self.assertIn("rex kill coderay-coordinator", result.stderr)
        result = self.start("coderay", "--window", in_rex=True, FAKE_REX_FAIL="send -s")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("rex kill", result.stderr)

    def test_unreadable_rex_output_is_one_line_not_a_traceback(self):
        self.sessions.write_text("not json")
        self.assert_refused(self.start("coderay"), "cannot read what rex session printed")

    def test_a_missing_tool_is_named(self):
        for tool in ("claude-kit", "rex"):
            with self.subTest(tool=tool):
                text = (self.bin / tool).read_text()
                (self.bin / tool).unlink()
                self.assert_refused(self.start("coderay"), tool, "PATH")
                self.write_tool(tool, text)

    def test_runs_through_a_link_on_path(self):
        link = self.bin / "wf-start"
        link.symlink_to(WF_START)
        result = subprocess.run([sys.executable, str(link), "coderay", "-n"], capture_output=True, text=True, env=self.env, cwd=self.tmp)
        self.assert_ok(result)

    def test_help_names_every_option(self):
        result = self.start("--help")
        self.assert_ok(result)
        for option in ("--window", "--split", "--here", "--kit", "--prompt", "--dry-run", "--inbox", "--expert"):
            self.assertIn(option, result.stdout)

    def help_text(self):
        """What --help prints, on one line, since it wraps to the width of the terminal."""
        result = self.start("--help")
        self.assert_ok(result)
        return " ".join(result.stdout.split())

    def test_help_says_that_the_expert_and_the_inbox_start_alone(self):
        text = self.help_text()
        for words in (
            "--inbox start only the inbox, which covers every project; an open coordinator stays open",
            "--expert SUBJECT start only the project's expert, on this subject; an open coordinator stays open",
            "With --inbox and no PROJECT, wf-start opens only the inbox:",
            "With --expert SUBJECT, wf-start opens only an expert on that subject for the project,",
        ):
            with self.subTest(words=words):
                self.assertIn(words, text)

    def test_help_says_that_an_open_coordinator_keeps_its_job(self):
        text = self.help_text()
        self.assertIn(
            "The inbox and the expert do not replace a coordinator. One that is open stays open and keeps its job, "
            "wherever they open: in a session of their own, or with --window, --split or --here.",
            text,
        )
        for words in ("instead of a coordinator", "opens the inbox instead"):
            with self.subTest(words=words):
                self.assertNotIn(words, text)


class InboxTest(WfStartBase):
    """wf-start --inbox, which starts the inbox agent the way it starts a coordinator."""

    COMMAND = ["claude-kit", "addy", "--agent", "pdlc:inbox", "--effort", "high", "-n", "inbox", "What needs me?"]

    def setUp(self):
        super().setUp()
        # In a folder of its own, as ~/.config/pdlc is, with the registry beside it.
        self.config = self.tmp / "config"
        self.config.mkdir()
        self.registry = self.registry.rename(self.config / "profiles.toml")
        self.env["PDLC_REGISTRY"] = str(self.registry)
        self.set_inbox('kit = "addy"\ntasks = "~/hub"\n')

    def set_inbox(self, text):
        (self.config / "inbox.toml").write_text(text)

    def test_opens_a_session_in_the_settings_folder_and_types_the_command(self):
        result = self.start("--inbox", cwd=self.tmp / "code" / "coderay")
        self.assert_ok(result)
        self.assertEqual(self.calls("rex", "new"), [["rex", "new", "inbox", "-c", str(self.config), "--json"]])
        self.assert_typed("session:new", "block:new", self.COMMAND)
        self.assertEqual(self.calls("rex", "-C")[0][-1], "session_id=session:new")
        self.assertEqual(result.stdout, "Started inbox in a new Rex session, inbox.\n")

    def test_goes_to_the_session_that_is_already_open(self):
        self.set_sessions(("inbox-coordinator", "session:project"), ("inbox", "session:inbox"))
        result = self.start("--inbox")
        self.assert_ok(result)
        self.assertEqual(self.changes(), [["rex", "-C", "client:app", "do", "session.select", "session_id=session:inbox"]])
        self.assertEqual(result.stdout, "inbox is already open. If Claude has quit there, run `wf-start --inbox --here` in it.\n")

    def test_here_starts_it_in_this_terminal(self):
        self.assert_ok(self.start("--inbox", "--here", in_rex=True))
        self.assertEqual(self.calls("rex", "session", "rename"), [["rex", "session", "rename", "session:me", "inbox"]])
        self.assertEqual(self.calls("claude-kit"), [["claude-kit", str(self.config), *self.COMMAND[1:]]])

    def test_a_project_beside_it_is_refused(self):
        self.assert_refused(self.start("--inbox", "coderay"), "--inbox covers every project, so leave out coderay")

    def test_with_no_settings_it_says_what_to_put_in_them(self):
        (self.config / "inbox.toml").unlink()
        self.assert_refused(self.start("--inbox"), str(self.config / "inbox.toml"), 'kit = "<kit>"', "tasks = ")

    def test_broken_settings_are_refused(self):
        self.set_inbox('kit = "addy"\ntasks = "~/hub"\nclosd = []\n')
        self.assert_refused(self.start("--inbox"), "unknown key 'closd'")

    def test_an_unknown_kit_is_refused_and_names_the_file(self):
        self.set_inbox('kit = "nope"\ntasks = "~/hub"\n')
        self.assert_refused(self.start("--inbox"), "there is no kit called nope", str(self.config / "inbox.toml"))

    def test_kit_and_prompt_can_be_given(self):
        self.assert_ok(self.start("--inbox", "--kit", "main", "--prompt", "What about coderay?"))
        self.assert_typed("session:new", "block:new", ["claude-kit", "main", *self.COMMAND[2:-1], "What about coderay?"])

    def test_an_empty_prompt_sends_no_message(self):
        self.assert_ok(self.start("--inbox", "--prompt", ""))
        self.assert_typed("session:new", "block:new", self.COMMAND[:-1])

    def test_a_broken_registry_does_not_stop_it(self):
        # The inbox is then the place that says so.
        self.registry.write_text("[[profile]\n")
        self.assert_ok(self.start("--inbox"))

    def test_dry_run_changes_nothing(self):
        result = self.start("--inbox", "--dry-run")
        self.assert_ok(result)
        self.assertEqual(result.stdout, f"Where:  a new Rex session, inbox\nFolder: {self.config}\nRuns:   {shlex.join(self.COMMAND)}\n")
        self.assertEqual(self.changes(), [])


class ExpertTest(WfStartBase):
    """wf-start --expert SUBJECT, which starts the expert on one subject for a project that is set up."""

    SUBJECT = "grading essays"
    LIST = "List the decisions this subject will bring up in this project, the ones that matter soonest first, with the usual practice for each."

    def expert(self, subject=SUBJECT, question=None, name="coderay", kit="addy"):
        """The command that wf-start types for the expert."""
        message = f"Subject: {subject}. " + (f"Question: {question}" if question else self.LIST)
        return ["claude-kit", kit, "--agent", "pdlc:expert", "--effort", "high", "-n", f"{name}-expert", message]

    def set_workflow(self, text, project="coderay"):
        (self.tmp / "profiles" / project / "workflow.toml").write_text(text)

    def test_opens_a_session_in_the_product_repo_and_asks_for_the_list(self):
        repo = str(self.tmp / "code" / "coderay")
        result = self.start("coderay", "--expert", self.SUBJECT)
        self.assert_ok(result)
        self.assertEqual(self.calls("rex", "new"), [["rex", "new", "coderay-expert", "-c", repo, "--json"]])
        self.assert_typed("session:new", "block:new", self.expert())
        self.assertEqual(self.calls("rex", "-C")[0][-1], "session_id=session:new")
        self.assertEqual(
            result.stdout, "Started coderay-expert in a new Rex session, coderay-expert. Project: coderay. Subject: grading essays.\n"
        )

    def test_prompt_asks_that_question_and_keeps_the_subject(self):
        self.assert_ok(self.start("coderay", "--expert", self.SUBJECT, "--prompt", "How many graders?"))
        self.assert_typed("session:new", "block:new", self.expert(question="How many graders?"))

    def test_an_empty_prompt_still_sends_the_subject_and_asks_for_the_list(self):
        for prompt in ("", "  "):
            with self.subTest(prompt=prompt):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start("coderay", "--expert", self.SUBJECT, "--prompt", prompt))
                self.assert_typed("session:new", "block:new", self.expert())

    def test_the_shell_gets_any_subject_as_text(self):
        for subject in ("it's hard", 'the "gold" set', "cost in $HOME", "a `date` b", "one; two", "this & that", "$(touch x) | y > z", "r\u00e9sum\u00e9s \u65e5\u672c", "what? *", "wow! !!"):
            with self.subTest(subject=subject):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start("coderay", "--expert", subject))
                self.assert_typed("session:new", "block:new", self.expert(subject))
                # What a real shell makes of the typed line, not only shlex.
                typed = self.calls("rex", "send")[0][7][:-1]
                run = subprocess.run(["/bin/sh", "-c", typed], capture_output=True, text=True, env=self.env, cwd=self.tmp)
                self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "", ""))
                self.assertEqual(self.calls("claude-kit")[0][2:], self.expert(subject)[1:])

    def test_spaces_around_the_subject_are_dropped(self):
        self.assert_ok(self.start("coderay", "--expert", "  grading essays "))
        self.assert_typed("session:new", "block:new", self.expert())

    def test_a_subject_that_says_nothing_or_cannot_be_typed_is_refused(self):
        for subject, why in (
            ("", "needs a subject"), ("   ", "needs a subject"), ("-x", "dash"), (" --prompt", "dash"),
            ("one\ntwo", "one line"), ("tab\there", "one line"), ("back\rhere", "one line"), ("\x1b[A", "one line"), ("a\x7f", "one line"), ("end\n", "one line"),
        ):
            with self.subTest(subject=subject):
                self.assert_refused(self.start("coderay", f"--expert={subject}"), "--expert", why)

    def test_a_missing_subject_names_the_option(self):
        for args in (["--expert"], ["--expert", "-x"]):
            with self.subTest(args=args):
                result = self.start("coderay", *args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--expert", result.stderr)
                self.assertEqual(self.calls(), [])

    def test_a_command_too_long_to_type_names_the_option_to_shorten(self):
        long = "\u65e5" * 300  # 900 bytes, though only 300 characters
        result = self.start("coderay", "--expert", long)
        self.assert_refused(result, "--expert is too long")
        self.assertNotIn("--prompt", result.stderr)
        self.assert_refused(self.start("coderay", "--expert", "x" * 400, "--prompt", "y" * 600), "--expert and --prompt together are too long")
        self.assert_refused(self.start("coderay", "--prompt", "x" * 950), "wf-start: --prompt is too long")
        self.assert_ok(self.start("coderay", "--expert", long, "--here", in_rex=True))

    def test_window_split_and_kit_work_as_for_a_coordinator(self):
        repo = str(self.tmp / "code" / "coderay")
        self.assert_ok(self.start("coderay", "--expert", self.SUBJECT, "--window", "--kit", "main", in_rex=True))
        self.assertEqual(self.calls("rex", "window"), [["rex", "window", "new", "coderay-expert", "-s", "session:me", "-c", repo, "--json"]])
        self.assert_typed("session:me", "block:window", self.expert(kit="main"))
        self.log.unlink()
        self.assert_ok(self.start("coderay", "--expert", self.SUBJECT, "--split", "right", in_rex=True))
        self.assert_typed("session:me", "block:split", self.expert())

    def test_here_names_this_session_after_the_expert(self):
        self.assert_ok(self.start("coderay", "--expert", self.SUBJECT, "--here", in_rex=True))
        repo = str(self.tmp / "code" / "coderay")
        self.assertEqual(
            self.changes(),
            [["rex", "session", "rename", "session:me", "coderay-expert"], ["claude-kit", repo, *self.expert()[1:]]],
        )

    def test_here_never_renames_a_roles_session(self):
        for label, args in (
            ("coderay-expert", ["--expert", self.SUBJECT]),
            ("coderay-coordinator", ["--expert", self.SUBJECT]),
            ("alpha-build-task-7", ["--expert", self.SUBJECT]),
            ("coderay-expert", []),  # a coordinator started where the expert was
        ):
            with self.subTest(label=label, args=args):
                self.log.unlink(missing_ok=True)
                self.set_sessions((label, "session:me"))
                self.assert_ok(self.start("coderay", *args, "--here", in_rex=True))
                self.assertEqual([c[0] for c in self.changes()], ["claude-kit"])

    def test_an_open_expert_is_shown_and_told_nothing(self):
        self.set_sessions(("coderay-coordinator", "session:c"), ("coderay-expert", "session:open"))
        for flags in ([], ["--window"], ["--split", "right"]):
            with self.subTest(flags=flags):
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", "--expert", self.SUBJECT, *flags, in_rex=True)
                self.assert_ok(result)
                self.assertEqual(self.changes(), [["rex", "-C", "client:app", "do", "session.select", "session_id=session:open"]])
                self.assertEqual(
                    result.stdout,
                    "coderay-expert is already open, so your subject was not sent: grading essays. Name it in that session. "
                    "If Claude has quit there, run `wf-start coderay --expert 'grading essays' --here` in it.\n",
                )

    def test_the_way_to_start_again_works_when_pasted(self):
        subject, question = "it's $HOME; `x`", "what's \"enough\"?"
        for extra in ([], ["--kit", "main"], ["--prompt", question], ["--kit", "main", "--prompt", question]):
            with self.subTest(extra=extra):
                self.set_sessions(("coderay-expert", "session:me"))
                result = self.start("coderay", "--expert", subject, *extra)
                self.assert_ok(result)
                pasted = result.stdout[result.stdout.index("run `") + 5 : result.stdout.rindex("` in it.")]
                self.log.unlink()
                words = shlex.split(pasted)
                self.assertEqual(words[0], "wf-start")
                self.assert_ok(self.start(*words[1:], in_rex=True))
                expected = self.expert(subject, question if question in extra else None, kit="main" if "main" in extra else "addy")
                self.assertEqual(self.calls("claude-kit"), [["claude-kit", str(self.tmp / "code" / "coderay"), *expected[1:]]])

    def test_here_refuses_when_another_session_is_the_expert(self):
        self.set_sessions(("coderay-expert", "session:open"))
        self.assert_refused(self.start("coderay", "--expert", self.SUBJECT, "--here", in_rex=True), "`rex kill coderay-expert`")

    def test_the_expert_and_the_coordinator_are_not_taken_for_each_other(self):
        self.add_project("homelab", prefix="holocron")
        for open_now, args, opened in (
            ("holocron-coordinator", ["holocron", "--expert", self.SUBJECT], "holocron-expert"),
            ("homelab-coordinator", ["holocron", "--expert", self.SUBJECT], "holocron-expert"),
            ("holocron-expert", ["holocron"], "holocron-coordinator"),
            ("homelab-expert", ["holocron"], "holocron-coordinator"),
        ):
            with self.subTest(open=open_now, args=args):
                self.log.unlink(missing_ok=True)
                self.set_sessions((open_now, "session:open"))
                self.assert_ok(self.start(*args))
                self.assertEqual(self.calls("rex", "new")[0][2], opened)

    def test_a_prefix_that_ends_in_expert(self):
        # The session coderay-expert is coderay's expert, not a role of the project coderay-expert.
        self.add_project("coderay-expert")
        self.set_sessions(("coderay-expert", "session:open"))
        for args, opened in ((["--expert", self.SUBJECT], "coderay-expert-expert"), ([], "coderay-expert-coordinator")):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start("coderay-expert", *args))
                self.assertEqual(self.calls("rex", "new")[0][2], opened)

    def test_here_still_names_a_session_called_after_its_own_project(self):
        self.add_project("wine-expert")
        self.set_sessions(("wine-expert", "session:me"))
        self.assert_ok(self.start("wine-expert", "--here", in_rex=True))
        self.assertEqual(self.calls("rex", "session", "rename"), [["rex", "session", "rename", "session:me", "wine-expert-coordinator"]])

    def test_here_leaves_the_other_roles_names_alone_even_when_a_project_has_one(self):
        # wine-advisor can be the advisor of a project called wine.
        for name in ("wine-advisor", "wine-coordinator", "wine-build-task-7", "wine-expert-advisor"):
            with self.subTest(name=name):
                self.log.unlink(missing_ok=True)
                self.add_project(name)
                self.set_sessions((name, "session:me"))
                self.assert_ok(self.start(name, "--here", in_rex=True))
                self.assertEqual([c[0] for c in self.changes()], ["claude-kit"])

    def test_here_names_a_session_that_only_holds_the_word(self):
        for label in ("team-expert-notes", "teamexpert", "expert"):
            with self.subTest(label=label):
                self.log.unlink(missing_ok=True)
                self.set_sessions((label, "session:me"))
                self.assert_ok(self.start("coderay", "--expert", self.SUBJECT, "--here", in_rex=True))
                self.assertEqual(self.calls("rex", "session", "rename"), [["rex", "session", "rename", "session:me", "coderay-expert"]])

    def test_here_goes_by_the_prefix_and_not_by_the_folders_name(self):
        # The folder's name is no reason: wine-expert is the expert of the project wine.
        self.add_project("wine-expert", prefix="wine")
        self.add_project("cellar", prefix="beer-expert")
        self.set_sessions(("wine-expert", "session:me"))
        self.assert_ok(self.start("wine", "--here", in_rex=True))
        self.assertEqual(self.calls("rex", "session", "rename"), [])
        self.set_sessions(("beer-expert", "session:me"))
        self.assert_ok(self.start("cellar", "--here", in_rex=True))
        self.assertEqual(self.calls("rex", "session", "rename"), [["rex", "session", "rename", "session:me", "beer-expert-coordinator"]])

    def test_a_filled_in_value_may_hold_a_bracket(self):
        repo = str(self.tmp / "code" / "coderay")
        self.set_workflow(f'owner = "Robin <robin@example.com>"\nproduct_repo = {json.dumps(repo)}\nkit = "addy"\nsession_prefix = "coderay"\n')
        self.assert_ok(self.start("coderay", "--expert", self.SUBJECT))
        self.assertEqual(self.calls("rex", "new")[0][2], "coderay-expert")

    def test_a_project_that_is_not_set_up_is_refused_even_with_a_kit(self):
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        half = self.add_project("half", prefix="<prefix>", kit="<kit>")
        owner = self.add_project("ownerless")
        self.set_workflow(f'owner = "<owner>"\nproduct_repo = {json.dumps(str(owner))}\nkit = "addy"\nsession_prefix = "ownerless"\n', "ownerless")
        for repo in (new, half, owner):
            for kit in ([], ["--kit", "addy"]):
                with self.subTest(repo=repo.name, kit=kit):
                    self.assert_refused(
                        self.start("--expert", self.SUBJECT, *kit, cwd=repo),
                        f"{repo.name} is not set up yet", "run `wf-start --kit <kit>` in its folder", self.SUBJECT,
                    )

    def test_inbox_beside_it_is_refused(self):
        self.assert_refused(self.start("--inbox", "--expert", self.SUBJECT), "--inbox", "--expert")

    def test_a_project_given_as_the_subject_shows(self):
        # The current folder's project is started, on the subject "coderay".
        repo = self.add_project("beta")
        result = self.start("--expert", "coderay", "--dry-run", cwd=repo)
        self.assert_ok(result)
        self.assertEqual(
            result.stdout,
            f"Project: beta\nSubject: coderay\nWhere:  a new Rex session, beta-expert\nFolder: {repo}\nRuns:   {shlex.join(self.expert('coderay', name='beta'))}\n",
        )
        self.assertEqual(self.changes(), [])
        result = self.start("--expert", "coderay", cwd=repo)
        self.assert_ok(result)
        self.assertIn("Project: beta. Subject: coderay.", result.stdout)
        plain = self.tmp / "code" / "plain"
        plain.mkdir()
        self.log.unlink()
        self.assert_refused(self.start("--expert", "coderay", "--dry-run", cwd=plain), "plain is not set up yet", "the subject coderay")


if __name__ == "__main__":
    unittest.main()
