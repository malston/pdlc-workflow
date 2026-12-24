"""Tests for bin/wf-start, with a fake rex and claude-kit on PATH that record their arguments.

The real rex needs the Rex app, so the fake serves a session list from a file
and logs every call. The registry, profiles and product repos are temp folders.
"""

import json
import os
import shlex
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
    print(json.dumps({{"session_id": "session:me"}}))
elif args[0] == "new":
    print(json.dumps({{"session_id": "session:new", "initial_windows": [{{"window_id": "window:1", "block_ids": ["block:new"]}}]}}))
elif args[:2] == ["window", "new"]:
    print(json.dumps({{"window_id": "window:2", "block_ids": ["block:window"]}}))
elif args[0] == "split":
    print(json.dumps({{"anchor_id": "block:mine", "block_ids": ["block:split"]}}))
"""

FAKE_KIT = f"""#!{sys.executable}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["claude-kit", os.getcwd(), *sys.argv[1:]]) + "\\n")
"""

APP = {"client_id": "client:app", "info": {"kind": "app"}}
CLI = {"client_id": "client:cli", "info": {"kind": "cli"}}
FIRST_MESSAGE = "Run your restart procedure."


class WfStartTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.write_tool("rex", FAKE_REX)
        self.write_tool("claude-kit", FAKE_KIT)
        self.log = self.tmp / "calls.log"
        self.registry = self.tmp / "profiles.toml"
        self.sessions = self.tmp / "sessions.json"
        self.set_sessions(("other", "session:other"))
        self.clients = self.tmp / "clients.json"
        self.clients.write_text(json.dumps([{"client_id": "client:none"}, APP, CLI]))
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "PDLC_REGISTRY": str(self.registry),
            "FAKE_LOG": str(self.log),
            "FAKE_REX_SESSIONS": str(self.sessions),
            "FAKE_REX_CLIENTS": str(self.clients),
        }
        self.add_project("coderay")

    def write_tool(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def set_sessions(self, *pairs):
        # The real rex wraps this list, but prints the client list bare.
        self.sessions.write_text(json.dumps({"sessions": [{"label": label, "session_id": sid} for label, sid in pairs]}))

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
        self.assert_refused(self.start("nope"), "nope", "coderay", "holocron")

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

    # A project that is not set up yet

    def test_a_new_project_needs_a_kit_and_is_named_after_its_folder(self):
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        self.assert_refused(self.start(cwd=new), "--kit", "recipes")
        self.assert_ok(self.start("--kit", "addy", cwd=new))
        self.assertEqual(self.calls("rex", "new"), [["rex", "new", "recipes-coordinator", "-c", str(new), "--json"]])
        self.assert_typed("session:new", "block:new", self.command("recipes"))

    def test_a_new_project_in_a_subfolder_of_a_repo_starts_at_the_top(self):
        new = self.tmp / "code" / "recipes"
        (new / "src").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(new)], check=True)
        self.assert_ok(self.start("--kit", "addy", cwd=new / "src"))
        self.assertEqual(self.calls("rex", "new")[0][2:5], ["recipes-coordinator", "-c", str(new)])

    def test_works_with_no_registry_at_all(self):
        self.registry.unlink()
        self.assert_ok(self.start("code/coderay", "--kit", "addy"))
        self.assert_typed("session:new", "block:new", self.command())

    def test_a_half_filled_profile_counts_as_not_set_up(self):
        repo = self.add_project("half", prefix="<prefix>", kit="<kit>")
        self.assert_refused(self.start(cwd=repo), "--kit", "half")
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

    def test_window_and_split_need_a_rex_terminal(self):
        self.assert_refused(self.start("coderay", "--window"), "inside Rex")
        self.assert_refused(self.start("coderay", "--split", "right"), "inside Rex")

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

    def test_here_works_outside_rex(self):
        self.assert_ok(self.start("coderay", "--here"))
        self.assertEqual([c[0] for c in self.changes()], ["claude-kit"])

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
                self.assertIn("wf-start --here", result.stdout)

    def test_reads_a_bare_session_list_too(self):
        self.sessions.write_text(json.dumps([{"label": "coderay-coordinator", "session_id": "session:open"}]))
        result = self.start("coderay")
        self.assert_ok(result)
        self.assertIn("already open", result.stdout)

    def test_here_refuses_when_another_session_is_the_coordinator(self):
        self.set_sessions(("coderay-coordinator", "session:open"))
        self.assert_refused(self.start("coderay", "--here", in_rex=True), "already open")
        self.assert_refused(self.start("coderay", "--here"), "already open")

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

    # Going there, dry runs and failures

    def test_says_where_to_go_when_it_cannot_switch_the_app(self):
        for clients in ([CLI], [APP, {**APP, "client_id": "client:two"}]):
            with self.subTest(clients=len(clients)):
                self.log.unlink(missing_ok=True)
                self.clients.write_text(json.dumps(clients))
                result = self.start("coderay")
                self.assert_ok(result)
                self.assertEqual(self.calls("rex", "-C"), [])
                self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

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
        for option in ("--window", "--split", "--here", "--kit", "--prompt", "--dry-run"):
            self.assertIn(option, result.stdout)


if __name__ == "__main__":
    unittest.main()
