"""Tests for bin/wf-start, with a fake rex, claude-kit and claude on PATH that record their arguments.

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
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
from shell_terminal import ASKS, ShellTerminal  # noqa: E402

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
elif args[:2] == ["block", "call"]:
    calls = [json.loads(line)[1:] for line in Path(os.environ["FAKE_LOG"]).read_text().splitlines()]
    reading = sum(call[:2] == ["block", "call"] for call in calls)
    part = 2 if any(call[0] == "capture" for call in calls) else 1  # it reads the screen between the two
    if os.environ.get("FAKE_REX_NO_READING") in (f"reading {{reading}}", f"part {{part}}"):
        sys.exit("Error: request timed out")
    print(os.environ["FAKE_REX_PROCESS"])
elif args[0] == "capture":
    print("Last login: today\\n\\nSource it? ")
"""

FAKE_KIT = f"""#!{sys.executable}
import json, os, sys
if sys.argv[1:] == ["kits"]:
    home = os.environ["HOME"]
    print(f"main\\t{{home}}/.claude\\t\\tc\\naddy\\t{{home}}/.claude-addy\\t\\tcadd")
    sys.exit(os.environ.get("FAKE_KITS_FAIL"))
if os.environ.get("CLAUDE_CODE_DISABLE_AGENT_VIEW") != "1":
    sys.exit("claude-kit: this session could be moved to the background")
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["claude-kit", os.getcwd(), *sys.argv[1:]]) + "\\n")
"""

# Logs the config folder it was given, and prints the sessions that are running. With agent view
# turned off, the real one refuses `agents --json` and `stop` like this (seen in 2.1.358).
FAKE_CLAUDE = f"""#!{sys.executable}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["claude", os.environ.get("CLAUDE_CONFIG_DIR"), *sys.argv[1:]]) + "\\n")
if os.environ.get("CLAUDE_CODE_DISABLE_AGENT_VIEW") == "1":
    sys.exit(f"'{{sys.argv[1]}}' is disabled by CLAUDE_CODE_DISABLE_AGENT_VIEW.")
print(os.environ.get("FAKE_AGENTS", "[]"))
sys.exit(os.environ.get("FAKE_AGENTS_FAIL") or int(os.environ.get("FAKE_AGENTS_EXIT", 0)))
"""

FAKE_PS = f"""#!{sys.executable}
import json, os, sys
if os.environ.get("FAKE_PS_FAIL"):
    sys.exit("ps: fake failure")
if sys.argv[1:3] == ["-o", "tty="]:
    os.execv("/bin/ps", ["ps", *sys.argv[1:]])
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
AGENT_VIEW_OFF = ["env", "CLAUDE_CODE_DISABLE_AGENT_VIEW=1"]


class WfStartBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # At its prompt, so that a start does not wait. A test about the wait opens its own.
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.ready_shell = ShellTerminal(folder.name)
        cls.addClassCleanup(cls.ready_shell.close)
        cls.ready_shell.read_until("ready> ")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.write_tool("rex", FAKE_REX)
        self.write_tool("claude-kit", FAKE_KIT)
        self.write_tool("claude", FAKE_CLAUDE)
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
            "FAKE_REX_PROCESS": self.ready_shell.as_json(),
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
        reads = (["rex", "session", "ls"], ["rex", "client", "ls"], ["rex", "whoami"], ["rex", "block", "call"], ["rex", "capture"], ["claude"])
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
        """The claude-kit command for the coordinator, without the variable in front."""
        words = ["claude-kit", kit, "--agent", "pdlc:coordinator", "--effort", "high", "-n", f"{name}-coordinator"]
        return words + ([message] if message else [])

    def assert_typed(self, session, block, command):
        (call,) = self.calls("rex", "send")
        self.assertEqual(call[:7], ["rex", "send", "-s", session, "-b", block, "--"])
        self.assertEqual(call[7][-1], "\r")
        self.assertEqual(shlex.split(call[7][:-1]), [*AGENT_VIEW_OFF, *command])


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

    def open_shell(self, startup=""):
        folder = self.tmp / "shell"
        folder.mkdir(exist_ok=True)
        terminal = ShellTerminal(folder, startup=startup)
        self.addCleanup(terminal.close)
        return terminal

    def test_types_when_the_shell_is_at_its_prompt(self):
        shell = self.open_shell("sleep 1")
        result = self.start("coderay", FAKE_REX_PROCESS=shell.as_json())
        self.assert_ok(result)
        self.assert_typed("session:new", "block:new", self.command())
        self.assertEqual(self.calls("rex", "block", "call")[0], ["rex", "block", "call", "-s", "session:new", "-b", "block:new", "process"])
        self.assertEqual(result.stdout, "Started coderay-coordinator in a new Rex session, coderay-coordinator.\n")

    def test_shows_a_shell_that_asks_something_and_types_after_the_answer(self):
        shell = self.open_shell(ASKS["bash"])
        shell.read_until("Source it? ")
        threading.Timer(4, shell.type, ["n"]).start()  # it shows the screen after 1 of the 12 seconds
        result = self.start("coderay", FAKE_REX_PROCESS=shell.as_json(), PDLC_PROMPT_SECONDS="12")
        self.assert_ok(result)
        self.assertIn("and wf-start goes on. Its screen ends with:\n  Last login: today\n  Source it?\n", result.stdout)
        self.assertEqual([call[1] for call in self.changes()], ["new", "-C", "send", "-C"])
        self.assert_typed("session:new", "block:new", self.command())

    def test_a_failed_capture_does_not_end_the_start(self):
        shell = self.open_shell(ASKS["bash"])
        shell.read_until("Source it? ")
        threading.Timer(2, shell.type, ["n"]).start()
        result = self.start("coderay", FAKE_REX_PROCESS=shell.as_json(), FAKE_REX_FAIL="capture", PDLC_PROMPT_SECONDS="12")
        self.assert_ok(result)
        self.assertEqual(
            result.stdout,
            "wf-start cannot tell yet that the shell is at its prompt, so it waits. If the shell asks something, answer it there, and wf-start goes on.\n"
            "Started coderay-coordinator in a new Rex session, coderay-coordinator.\n",
        )
        self.assertEqual([call[1] for call in self.changes()], ["new", "-C", "send", "-C"])
        self.assert_typed("session:new", "block:new", self.command())

    def test_a_bad_number_of_seconds_is_refused_before_anything_opens(self):
        for seconds in ("abc", "", "0", "-1", "nan", "inf"):
            for place in ([], ["--window"], ["--split", "left"]):
                with self.subTest(seconds=seconds, place=place):
                    result = self.start("coderay", *place, in_rex=True, PDLC_PROMPT_SECONDS=seconds)
                    self.assert_refused(result)
                    self.assertEqual(result.stderr, f"wf-start: PDLC_PROMPT_SECONDS must be a number of seconds above 0, not {seconds!r}.\n")

    def test_types_nothing_when_the_answer_does_not_come(self):
        shell = self.open_shell(ASKS["bash"])
        shell.read_until("Source it? ")
        for place in ([], ["--window"], ["--split", "left"]):
            with self.subTest(place):
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", *place, "--kit", "main", in_rex=True, FAKE_REX_PROCESS=shell.as_json(), PDLC_PROMPT_SECONDS="1")
                self.assertEqual(result.returncode, 1)
                self.assertIn("nothing was typed", result.stderr)
                self.assertIn("\n  wf-start coderay --here --kit main\n", result.stderr)
                self.assertEqual(self.calls("rex", "send"), [])
                self.assertEqual(len(self.calls("rex", "-C")), 0 if place else 1)  # a tab or pane beside this one shows already

    def test_types_nothing_when_a_reading_fails_while_the_shell_asks(self):
        shell = self.open_shell(ASKS["bash"])
        shell.read_until("Source it? ")
        for failed in ("reading 1", "reading 2", "part 1", "part 2"):
            with self.subTest(failed):
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", FAKE_REX_PROCESS=shell.as_json(), FAKE_REX_NO_READING=failed, PDLC_PROMPT_SECONDS="1")
                self.assertEqual(self.calls("rex", "send"), [])
                self.assertEqual(result.returncode, 1)
                self.assertIn("nothing was typed", result.stderr)
                self.assertGreaterEqual(len(self.calls("rex", "block", "call")), 3)

    def test_types_in_the_end_when_rex_can_never_say(self):
        for cannot_say in ({"FAKE_REX_FAIL": "block call"}, {"FAKE_REX_PROCESS": "{}"}, {"FAKE_REX_PROCESS": "not JSON"}):
            with self.subTest(cannot_say):
                self.log.unlink(missing_ok=True)
                began = time.monotonic()
                result = self.start("coderay", **cannot_say, PDLC_PROMPT_SECONDS="1")
                self.assertGreaterEqual(time.monotonic() - began, 1)
                self.assert_ok(result)
                self.assert_typed("session:new", "block:new", self.command())
                # The shell may well be at its prompt, so it must not say that it is not.
                self.assertTrue(result.stdout.startswith("wf-start cannot tell yet that the shell is at its prompt, so it waits."), result.stdout)

    def test_the_command_to_go_on_with_keeps_what_was_asked(self):
        shell = self.open_shell(ASKS["bash"])
        shell.read_until("Source it? ")
        result = self.start("--expert", "color contrast", "-p", "Why?", cwd=self.tmp / "code/coderay", FAKE_REX_PROCESS=shell.as_json(), PDLC_PROMPT_SECONDS="1")
        self.assertIn("\n  wf-start coderay --expert 'color contrast' --here --prompt 'Why?'\n", result.stderr)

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

    def test_a_copied_project_is_told_about_the_other_machine_before_a_new_setup(self):
        copied = self.tmp / "code" / "recipes"
        notes = copied / ".claude/advisor/handoff.md"
        notes.parent.mkdir(parents=True)
        notes.write_text("# Handoff\n")
        result = self.start(cwd=copied)
        self.assert_refused(result, "not set up on this machine", str(notes), "`wf-pull recipes --from HOST`", "Your kits: main, addy.")
        self.assertLess(result.stderr.index("wf-pull"), result.stderr.index("wf-start --kit"))
        self.assert_ok(self.start("--kit", "addy", cwd=copied))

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

    def test_the_length_of_the_whole_typed_line_counts(self):
        room = 1000 - len(shlex.join([*AGENT_VIEW_OFF, *self.command(message="x")])) + 1
        self.assert_refused(self.start("coderay", "--prompt", "x" * (room + 1)), "too long")
        self.assert_ok(self.start("coderay", "--prompt", "x" * room))
        self.assertEqual(len(self.calls("rex", "send")[0][7][:-1]), 1000)

    def test_a_prompt_too_long_to_type_is_refused_before_it_looks_for_an_open_session(self):
        self.set_sessions(("coderay-coordinator", "session:open"))
        self.assert_refused(self.start("coderay", "--prompt", "x" * 950), "too long")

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
        result = self.start("coderay", FAKE_PS_FAIL="1", FAKE_REX_PROCESS="{}", PDLC_PROMPT_SECONDS="0.1")
        self.assert_ok(result)
        self.assertEqual(self.calls("rex", "-C"), [])
        self.assertIn("Go to coderay-coordinator in Rex", result.stdout)

    def test_a_missing_ps_is_not_a_failed_start(self):
        # A PATH with no ps: only the fakes, and the git that finding a project needs.
        (self.bin / "ps").unlink()
        (self.bin / "git").symlink_to(shutil.which("git"))
        result = self.start("coderay", PATH=str(self.bin), FAKE_REX_PROCESS="{}", PDLC_PROMPT_SECONDS="0.1")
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

    def test_what_a_dry_run_shows_works_when_pasted(self):
        shown = self.start("coderay", "--dry-run").stdout.split("Runs:   ")[1]
        subprocess.run(["/bin/sh", "-c", shown], check=True, env=self.env, cwd=self.tmp, timeout=60)
        self.assertEqual(self.calls("claude-kit"), [["claude-kit", str(self.tmp), *self.command()[1:]]])

    def test_dry_run_shows_the_plan_and_changes_nothing(self):
        for flags in ([], ["--window"], ["--split", "below"], ["--here"]):
            with self.subTest(flags=flags):
                result = self.start("coderay", "--dry-run", *flags, in_rex=True)
                self.assert_ok(result)
                self.assertIn(f"\nRuns:   {shlex.join([*AGENT_VIEW_OFF, *self.command()])}\n", result.stdout)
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
        for option in ("--window", "--split", "--here", "--kit", "--prompt", "--dry-run", "--inbox", "--expert", "--resume"):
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
            "--expert [SUBJECT] start only the project's expert, on this subject; an open coordinator stays open",
            "With --inbox and no PROJECT, wf-start opens only the inbox:",
            "With --expert SUBJECT, wf-start opens only an expert on that subject for the project,",
        ):
            with self.subTest(words=words):
                self.assertIn(words, text)

    def test_help_says_that_a_role_stays_in_front(self):
        self.assertIn("In a session that wf-start starts, the left arrow and /bg do nothing.", self.help_text())

    def test_help_says_when_to_resume(self):
        text = self.help_text()
        for words in (
            "wf-start coderay --resume go on with the last conversation, after a pdlc update",
            "wf-start coderay --expert --resume the same for the expert",
            "Use it after a pdlc update.", "start fresh, since a resumed conversation is as full as before",
            "It never opens a conversation that is still open.",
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
        self.assertEqual(result.stdout, f"Where:  a new Rex session, inbox\nFolder: {self.config}\nRuns:   {shlex.join([*AGENT_VIEW_OFF, *self.COMMAND])}\n")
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
            f"Project: beta\nSubject: coderay\nWhere:  a new Rex session, beta-expert\nFolder: {repo}\nRuns:   {shlex.join([*AGENT_VIEW_OFF, *self.expert('coderay', name='beta')])}\n",
        )
        self.assertEqual(self.changes(), [])
        result = self.start("--expert", "coderay", cwd=repo)
        self.assert_ok(result)
        self.assertIn("Project: beta. Subject: coderay.", result.stdout)
        plain = self.tmp / "code" / "plain"
        plain.mkdir()
        self.log.unlink()
        self.assert_refused(self.start("--expert", "coderay", "--dry-run", cwd=plain), "plain is not set up yet", "the subject coderay")


ONE, TWO, THREE = (f"{n}0893aaf-19fa-41d2-8238-13269b9b3ca0" for n in (1, 2, 3))


class ResumeTest(WfStartBase):
    """wf-start --resume, which restarts a role with its last conversation."""

    def record(self, session, time="2026-12-28T10:00:00+0100", role="coordinator", title=None, kit=".claude-addy", data="pdlc-pdlc-local", gone=False, **other):
        """Log one session start, as hooks/print_rules.py does, and make its transcript."""
        transcript = self.tmp / kit / "projects" / f"{session}.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        if not gone:
            transcript.write_text("{}\n")
        entry = {
            "time": time, "source": "startup", "agent_type": f"pdlc:{role}", "cwd": "/work/coderay",
            "session_id": session, "session_title": title or f"coderay-{role}", "transcript_path": str(transcript),
        }
        self.write_log(json.dumps({**entry, **other}), kit, data)

    def write_log(self, line, kit=".claude-addy", data="pdlc-pdlc-local"):
        log = self.tmp / kit / "plugins" / "data" / data / "session-start.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as out:
            out.write(line + "\n")

    def resumed(self, session, role="coordinator", message=None, name="coderay", kit="addy"):
        """The command that wf-start types to resume a conversation."""
        message = FIRST_MESSAGE if message is None and role == "coordinator" else message
        words = ["claude-kit", kit, "--resume", session, "--agent", f"pdlc:{role}", "--effort", "high"]
        return words + ["--system-prompt-snapshot", "off", "-n", f"{name}-{role}"] + ([message] if message else [])

    def assert_resumes(self, session, *args, role="coordinator", name="coderay", kit="addy", **env):
        """wf-start with these arguments types the command that resumes this session."""
        self.log.unlink(missing_ok=True)
        result = self.start(*args, "--resume", **env)
        self.assert_ok(result)
        self.assert_typed("session:new", "block:new", self.resumed(session, role, name=name, kit=kit))
        return result

    def assert_none_found(self, *args, **options):
        self.log.unlink(missing_ok=True)
        result = self.start(*args, "--resume", **options)
        self.assert_refused(result, "no saved conversation was found")
        return result

    # What it runs

    def test_restarts_the_coordinator_with_its_last_conversation(self):
        self.record(ONE)
        result = self.start("coderay", "--resume")
        self.assert_ok(result)
        repo = str(self.tmp / "code" / "coderay")
        self.assertEqual(self.calls("rex", "new"), [["rex", "new", "coderay-coordinator", "-c", repo, "--json"]])
        self.assert_typed("session:new", "block:new", self.resumed(ONE))
        self.assertEqual(self.calls("rex", "-C")[0][-1], "session_id=session:new")

    def test_restarts_the_expert_and_sends_nothing(self):
        self.record(ONE)
        self.record(TWO, role="expert")
        for args in (["coderay", "--expert", "--resume"], ["--expert", "--resume", "coderay"], ["--resume", "--expert", "--", "coderay"]):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                self.assert_ok(self.start(*args))
                self.assertEqual(self.calls("rex", "new")[0][2], "coderay-expert")
                self.assert_typed("session:new", "block:new", self.resumed(TWO, "expert"))

    def test_works_in_a_tab_a_pane_and_this_terminal(self):
        for role, flags in (("coordinator", []), ("expert", ["--expert"])):
            self.record(ONE, role=role)
            for place, block in ((["--window"], "block:window"), (["--split", "right"], "block:split")):
                with self.subTest(role=role, place=place):
                    self.log.unlink(missing_ok=True)
                    self.assert_ok(self.start("coderay", *flags, "--resume", *place, in_rex=True))
                    self.assert_typed("session:me", block, self.resumed(ONE, role))
            with self.subTest(role=role, place="--here"):
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", *flags, "--resume", "--here", in_rex=True)
                self.assert_ok(result)
                repo = str(self.tmp / "code" / "coderay")
                self.assertEqual(self.calls("claude-kit"), [["claude-kit", repo, *self.resumed(ONE, role)[1:]]])
                self.assertIn("2026-12-28", result.stdout)  # not lost when claude-kit takes over the process

    def test_dry_run_shows_the_conversation_and_changes_nothing(self):
        self.record(ONE, role="expert", cwd="/work/old-name")
        result = self.start("coderay", "--expert", "--resume", "--dry-run", TZ="UTC")
        self.assert_ok(result)
        self.assertEqual(
            result.stdout,
            "Takes:  the conversation of coderay-expert logged in /work/old-name on 2026-12-28 at 09:00\n"
            f"Where:  a new Rex session, coderay-expert\nFolder: {self.tmp / 'code' / 'coderay'}\nRuns:   {shlex.join([*AGENT_VIEW_OFF, *self.resumed(ONE, 'expert')])}\n",
        )
        self.assertEqual(self.changes(), [])

    def test_says_which_conversation_it_takes_before_it_starts(self):
        self.record(ONE)
        result = self.start("coderay", "--resume", TZ="UTC")
        self.assertEqual(
            result.stdout,
            "Takes the conversation of coderay-coordinator logged in /work/coderay on 2026-12-28 at 09:00.\n"
            "Resumed coderay-coordinator in a new Rex session, coderay-coordinator.\n",
        )
        result = self.start("coderay", "--resume", TZ="UTC", FAKE_REX_FAIL="new coderay")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Takes the conversation of coderay-coordinator", result.stdout)

    def test_prompt_replaces_the_message_and_an_empty_one_sends_none(self):
        self.record(ONE)
        self.record(ONE, role="expert")
        for role, flags in (("coordinator", []), ("expert", ["--expert"])):
            for prompt in ("What's next?", ""):
                with self.subTest(role=role, prompt=prompt):
                    self.log.unlink(missing_ok=True)
                    self.assert_ok(self.start("coderay", *flags, "--resume", "--prompt", prompt))
                    self.assert_typed("session:new", "block:new", self.resumed(ONE, role, prompt))
        self.log.unlink()
        self.assert_refused(self.start("coderay", "--resume", "--prompt=-x"), "--prompt", "dash")
        self.assert_refused(self.start("coderay", "--expert", "--resume", "--prompt", "x" * 950), "wf-start: --prompt is too long")

    def test_a_subject_beside_it_is_refused(self):
        self.record(ONE, role="expert")
        for args in (["coderay", "--expert", "color contrast"], ["--expert", "coderay"], ["coderay", "--expert="]):
            with self.subTest(args=args):
                self.assert_refused(self.start(*args, "--resume"), "already has its subject", "`wf-start PROJECT --expert --resume`")

    def test_the_inbox_is_refused_with_the_reason(self):
        for args in (["--inbox"], ["--inbox", "coderay"]):
            with self.subTest(args=args):
                self.assert_refused(self.start(*args, "--resume"), "--inbox", "reads everything again", "`wf-start --inbox`")
        self.assert_refused(self.start("--inbox", "--expert", "--resume"), "two different agents")

    def test_expert_without_it_still_needs_a_subject(self):
        for args in (["--expert"], ["--expert", "--dry-run"]):
            with self.subTest(args=args):
                result = self.start("coderay", *args)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("wf-start: error: argument --expert: expected a subject", result.stderr)
                self.assertEqual(self.calls(), [])

    def test_a_fresh_start_looks_for_no_conversation(self):
        self.record(ONE)
        (self.bin / "claude").unlink()
        self.assert_ok(self.start("coderay"))
        self.assert_typed("session:new", "block:new", self.command())

    def test_an_expert_of_a_project_that_is_not_set_up_is_refused(self):
        new = self.tmp / "code" / "recipes"
        new.mkdir()
        result = self.start("--expert", "--resume", "--kit", "addy", cwd=new)
        self.assert_refused(result, "recipes is not set up yet", "So nothing was started.")

    # Which conversation

    def test_takes_the_newest_by_time_and_not_by_place_in_the_log(self):
        self.record(ONE, "2026-12-28T09:00:00+0000")
        self.record(TWO, "2026-12-28T10:00:00+0000")
        self.record(ONE, "2026-12-28T11:00:00+0000", source="resume")  # the older one was resumed last
        self.assert_resumes(ONE, "coderay")
        self.record(THREE, "2026-12-28T10:30:00+0000")
        self.assert_resumes(ONE, "coderay")

    def test_compares_times_across_time_zones(self):
        self.record(ONE, "2026-12-28T09:00:00-0500")  # 14:00 in UTC
        self.record(TWO, "2026-12-28T13:00:00+0100")  # 12:00 in UTC
        self.assert_resumes(ONE, "coderay")

    def test_of_two_in_the_same_second_the_last_one_logged_counts(self):
        self.record(ONE)
        self.record(TWO, source="clear")
        self.assert_resumes(TWO, "coderay")

    def test_reads_every_data_folder_of_the_plugin(self):
        for first, second in ((ONE, TWO), (TWO, ONE)):
            with self.subTest(newest=first):
                shutil.rmtree(self.tmp / ".claude-addy", ignore_errors=True)
                self.record(first, "2026-12-28T12:00:00+0000", data="pdlc-inline")
                self.record(second, "2026-12-28T11:00:00+0000")
                self.assert_resumes(first, "coderay")
                self.record(second, "2026-12-28T13:00:00+0000")
                self.assert_resumes(second, "coderay")
        self.record(THREE, "2026-12-28T14:00:00+0000", data="other-plugin")
        self.assert_resumes(ONE, "coderay")

    def test_never_reads_another_kits_log(self):
        self.record(ONE, kit=".claude")
        self.assert_none_found("coderay")
        self.record(TWO, "2026-12-27T10:00:00+0000")
        self.assert_resumes(TWO, "coderay")
        self.assert_resumes(ONE, "coderay", "--kit", "main", kit="main")

    def test_skips_a_conversation_whose_transcript_is_gone(self):
        self.record(ONE, "2026-12-28T09:00:00+0000")
        self.record(TWO, "2026-12-28T10:00:00+0000", gone=True)
        self.record(THREE, "2026-12-28T11:00:00+0000", transcript_path=str(self.tmp))  # a folder is no transcript
        self.assert_resumes(ONE, "coderay")

    def test_skips_other_agents_that_carry_the_name(self):
        self.record(ONE, "2026-12-28T09:00:00+0000")
        for agent in ("pdlc:advisor", "pdlc:expert", "coordinator", "pdlc:coordinator2", None):
            self.record(TWO, "2026-12-28T10:00:00+0000", agent_type=agent)
        self.assert_resumes(ONE, "coderay")

    def test_takes_one_that_was_moved_to_the_background(self):
        # Claude Code gives it a new id, and the hook gets `fork` and no agent.
        # It numbers the name when another background session has it already.
        self.record(ONE, "2026-12-28T09:00:00+0000")
        for title in ("coderay-coordinator", "coderay-coordinator (2)", "coderay-coordinator (13)"):
            with self.subTest(title=title):
                self.record(ONE, "2026-12-28T10:00:00+0000", source="resume")
                self.record(TWO, "2026-12-28T10:00:00+0000", source="fork", agent_type=None, title=title)
                self.assert_resumes(TWO, "coderay")
        # Resumed from there, it has its agent and its plain name again.
        self.record(TWO, "2026-12-28T11:00:00+0000", source="resume")
        self.assert_resumes(TWO, "coderay")
        self.record(THREE, "2026-12-28T12:00:00+0000", role="expert", source="fork", agent_type=None)
        self.assert_resumes(TWO, "coderay")
        self.assert_resumes(THREE, "coderay", "--expert", role="expert")

    def test_takes_the_one_after_a_clear_in_the_background(self):
        # It has a new id again, and the hook gets `clear` and still no agent.
        self.record(ONE, "2026-12-28T09:00:00+0000")
        self.record(TWO, "2026-12-28T10:00:00+0000", source="fork", agent_type=None)
        for title in ("coderay-coordinator", "coderay-coordinator (2)"):
            with self.subTest(title=title):
                self.record(TWO, "2026-12-28T11:00:00+0000", source="fork", agent_type=None)
                self.record(THREE, "2026-12-28T11:00:00+0000", source="clear", agent_type=None, title=title)
                self.assert_resumes(THREE, "coderay")

    def test_skips_a_background_session_that_is_not_the_roles(self):
        self.record(ONE, "2026-12-28T09:00:00+0000")
        others = [{"agent_type": agent} for agent in ("pdlc:advisor", "pdlc:expert", "claude")]
        others += [{"agent_type": None, "session_title": title} for title in (None, "coderay-expert", "coderay-advisor", "other-coordinator")]
        for other in others:
            for source in ("fork", "clear"):
                self.record(TWO, "2026-12-28T10:00:00+0000", **{"source": source, **other})
        for source in ("startup", "resume", "compact", None, ["clear"]):
            self.record(TWO, "2026-12-28T10:00:00+0000", source=source, agent_type=None)
        self.assert_resumes(ONE, "coderay")

    def test_finds_a_transcript_that_moved_to_another_project_folder(self):
        # /cd moves it, and no hook runs after that.
        self.record(ONE, "2026-12-28T09:00:00+0000")
        self.record(TWO, "2026-12-28T10:00:00+0000", gone=True, source="fork", agent_type=None)
        projects = self.tmp / ".claude-addy" / "projects"
        for wrong in (f"-work-new/{THREE}.jsonl", f"-work-new/{TWO}.jsonl.bak", f"-work-new/{TWO}/subagents/{TWO}.jsonl", f"../../.claude/projects/-work-new/{TWO}.jsonl"):
            (projects / wrong).parent.mkdir(parents=True, exist_ok=True)
            (projects / wrong).write_text("{}\n")
        (projects / "-a-folder" / f"{TWO}.jsonl").mkdir(parents=True)
        self.assert_resumes(ONE, "coderay")
        (projects / "-work-new" / f"{TWO}.jsonl").write_text("{}\n")
        self.assert_resumes(TWO, "coderay")

    def test_goes_by_the_exact_name(self):
        self.record(ONE, "2026-12-28T09:00:00+0000")
        for title in ("coderay-2-coordinator", "coderay-coordinator-old", "my-coderay-coordinator", "Coderay-coordinator", ["coderay-coordinator"],
                      "coderay-coordinator-fizzy-squid", "coderay (2)-coordinator", "coderay-coordinator (2) old", "coderay-coordinator (x)", "coderay-coordinator(2)", "coderay-coordinator (2)\n"):
            self.record(TWO, "2026-12-28T10:00:00+0000", title=title)
        self.assert_resumes(ONE, "coderay")

    def test_a_prefix_that_ends_in_a_roles_name(self):
        self.add_project("coderay-expert")
        self.add_project("coderay-coordinator")
        self.record(ONE, role="expert")  # coderay's expert, and no role of the project coderay-expert
        self.record(TWO)
        for project in ("coderay-expert", "coderay-coordinator"):
            for flags in ([], ["--expert"]):
                with self.subTest(project=project, flags=flags):
                    self.assert_none_found(project, *flags)
        self.record(THREE, title="coderay-expert-coordinator")
        self.assert_resumes(THREE, "coderay-expert", name="coderay-expert")
        self.assert_resumes(TWO, "coderay")

    def test_takes_the_labels_that_count_as_the_coordinators_session(self):
        self.add_project("homelab", prefix="holocron")
        self.record(ONE, title="homelab-coordinator")  # named before setup chose the prefix
        self.assert_resumes(ONE, "holocron", name="holocron")
        self.add_project("other", prefix="homelab")  # now it could be either one's
        self.assert_none_found("holocron")
        self.record(TWO, role="expert", title="homelab-expert")
        self.assert_none_found("holocron", "--expert")

    def test_the_folder_it_was_in_does_not_matter(self):
        for folder in ("/gone/old-name", None):
            with self.subTest(folder=folder):
                self.record(ONE, cwd=folder)
                self.assert_resumes(ONE, "coderay")

    def test_an_entry_without_a_folder_is_named_by_its_time(self):
        self.record(ONE, cwd=None)
        result = self.start("coderay", "--resume", "--dry-run", TZ="UTC")
        self.assert_ok(result)
        self.assertTrue(result.stdout.startswith("Takes:  the conversation of coderay-coordinator logged on 2026-12-28 at 09:00\n"), result.stdout)

    def test_lines_it_cannot_use_are_no_errors(self):
        old = {"time": "2026-12-29T10:00:00+0100", "source": "startup", "agent_type": "pdlc:coordinator", "cwd": "/work/coderay"}
        for line in (json.dumps(old), "", "not json", "[]", "3", "null", '{"time": "2026', "\u00e9\u2028"):
            self.write_log(line)
        self.assert_none_found("coderay")
        self.record(ONE)
        for time in (None, 3, "", "yesterday", "2026-12-29T10:00:00"):
            self.record(TWO, time)
        for session in (None, 3, "", "-x", f"-{TWO}", f"{TWO}\n", f"{{{TWO}}}", TWO.replace("-", ""), "--version"):
            self.record(TWO, "2026-12-29T10:00:00+0100", session_id=session)
        for path in (None, 1, "", "/a\0b"):
            self.record(TWO, "2026-12-29T10:00:00+0100", transcript_path=path)
        self.assert_resumes(ONE, "coderay")

    def test_a_log_that_is_not_text_or_not_a_file(self):
        self.record(ONE)
        with (self.tmp / ".claude-addy/plugins/data/pdlc-pdlc-local/session-start.log").open("ab") as log:
            log.write(b"\xff\xfe\n")
        folder = self.tmp / ".claude-addy/plugins/data/pdlc-inline"
        folder.mkdir()
        os.mkfifo(folder / "session-start.log")
        self.assert_resumes(ONE, "coderay")

    def test_a_log_it_may_not_read_is_named(self):
        # What it holds could be newer, so taking one from another log would be a guess.
        self.record(ONE)
        self.record(TWO, data="pdlc-inline")
        log = self.tmp / ".claude-addy/plugins/data/pdlc-inline/session-start.log"
        log.chmod(0o000)
        self.addCleanup(log.chmod, 0o644)
        self.assert_refused(self.start("coderay", "--resume"), f"cannot read {log}")

    # None found

    def test_when_it_finds_none_it_says_what_to_run(self):
        repo = self.tmp / "code" / "coderay"
        result = self.start("coderay", "--resume")
        self.assert_refused(result)
        pick = "--resume --agent pdlc:{0} --effort high --system-prompt-snapshot off -n coderay-{0}"
        self.assertEqual(
            result.stderr,
            "wf-start: no saved conversation was found for the coordinator of coderay under the kit addy, so nothing was started. "
            "wf-start knows only those started, resumed, cleared or compacted since this version of pdlc.\n"
            "If the coordinator is still open in a tab, use it there. Either command below could open a second one.\n"
            "For a fresh start, run:\n  wf-start coderay\n"
            "To pick a conversation from Claude Code's own list, run this. In the list, Ctrl+A shows every project.\n"
            f"  cd {repo} && env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit addy {pick.format('coordinator')}\n",
        )
        result = self.start("coderay", "--expert", "--resume", "--kit", "main")
        self.assert_refused(result, "the expert of coderay under the kit main", "\nIf the expert is still open in a tab,", '\n  wf-start coderay --expert "SUBJECT" --kit main\n')
        self.assertIn(f"\n  cd {repo} && env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit main {pick.format('expert')}\n", result.stderr)

    def test_the_commands_it_gives_work_when_pasted(self):
        new = self.tmp / "code" / "it's new"
        new.mkdir()
        result = self.start("--resume", "--here", "--kit", "main", cwd=new, in_rex=True)
        self.assert_refused(result)
        fresh, pick = (line.strip() for line in result.stderr.splitlines() if line.startswith("  "))
        words = shlex.split(fresh)
        self.assertEqual(words[0], "wf-start")
        self.assert_ok(self.start(*words[1:], in_rex=True))
        self.assertEqual(self.calls("claude-kit")[0][1:], [str(new), *self.command("it's new", "main")[1:]])
        self.log.unlink()
        subprocess.run(["/bin/sh", "-c", pick], check=True, env=self.env, cwd=self.tmp, timeout=60)
        (call,) = self.calls("claude-kit")
        self.assertEqual(call[1:6], [str(new), "main", "--resume", "--agent", "pdlc:coordinator"])

    def test_the_fresh_start_it_gives_opens_in_the_same_place(self):
        for place in (["--window"], ["--split", "left"], ["--here"]):
            with self.subTest(place=place):
                result = self.start("coderay", "--resume", *place, in_rex=True)
                self.assert_refused(result, f"\n  wf-start coderay {' '.join(place)}\n")

    def test_the_fresh_start_it_gives_keeps_a_given_prompt(self):
        for prompt, quoted in (("it's next", """'it'"'"'s next'"""), ("", "''")):
            with self.subTest(prompt=prompt):
                result = self.start("coderay", "--resume", "--kit", "main", "--prompt", prompt)
                self.assert_refused(result, f"\n  wf-start coderay --kit main --prompt {quoted}\n")
                self.assertNotIn(quoted, result.stderr.split("Claude Code's own list")[1])
        result = self.start("coderay", "--expert", "--resume", "--prompt", "Why?")
        self.assert_refused(result, "\n  wf-start coderay --expert \"SUBJECT\" --prompt 'Why?'\n")

    def test_a_dry_run_that_finds_none_fails_too(self):
        self.assert_none_found("coderay", "--dry-run")

    # None found under this kit, but one under another

    def test_a_conversation_under_another_kit_is_named_with_both_ways_to_go_on(self):
        self.record(ONE, kit=".claude")
        result = self.assert_none_found("coderay")
        when = f"{datetime.fromisoformat('2026-12-28T10:00:00+01:00').astimezone():%Y-%m-%d at %H:%M}"
        self.assertIn(
            "\nIf the coordinator is still open in a tab, use it there. Any command below could open a second one.\n"
            f"The kit main has the conversation of coderay-coordinator logged in /work/coderay on {when}.\n"
            "To go on with it under main, run:\n  wf-start coderay --resume --kit main\n"
            "To go on with a copy under addy, quit it and run this. The copy's history goes to the Claude account of addy.\n"
            f"  env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit move addy {ONE} --agent pdlc:coordinator --effort high "
            "--system-prompt-snapshot off -n coderay-coordinator 'Run your restart procedure.'\n"
            "For a fresh start, run:\n  wf-start coderay\n",
            result.stderr,
        )

    def test_the_commands_for_another_kit_work_when_pasted(self):
        self.record(ONE, kit=".claude")
        self.record(TWO, kit=".claude", role="expert")
        ask = "it's `x`"
        for role, flags, session, prompt, sent in (
            ("coordinator", [], ONE, [], [FIRST_MESSAGE]), ("coordinator", [], ONE, ["--prompt", ask], [ask]),
            ("coordinator", [], ONE, ["--prompt", ""], []), ("expert", ["--expert"], TWO, [], []),
        ):
            with self.subTest(role=role, prompt=prompt):
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", *flags, "--resume", "--here", *prompt, in_rex=True)
                self.assert_refused(result)
                there, copy = [line.strip() for line in result.stderr.splitlines() if line.startswith("  ")][:2]
                self.log.unlink()
                self.assert_ok(self.start(*shlex.split(there)[1:], in_rex=True))
                (call,) = self.calls("claude-kit")
                self.assertEqual(call[2:5], ["main", "--resume", session])
                self.assertEqual(call[call.index("-n") + 2:], sent)
                self.log.unlink()
                subprocess.run(["/bin/sh", "-c", copy], check=True, env=self.env, cwd=self.tmp, timeout=60)
                (call,) = self.calls("claude-kit")
                self.assertEqual(call[2:7], ["move", "addy", session, "--agent", f"pdlc:{role}"])
                self.assertEqual(call[call.index("-n") + 1:], [f"coderay-{role}", *sent])

    def test_the_newest_conversation_of_the_other_kits_is_the_one_named(self):
        self.write_tool("claude-kit", FAKE_KIT.replace("\\tcadd", "\\tcadd\\nthird\\t{home}/.claude-third\\t\\t"))
        self.record(TWO, time="2026-12-29T10:00:00+0100", kit=".claude")
        self.record(ONE, time="2026-12-28T10:00:00+0100", kit=".claude-third")
        result = self.assert_none_found("coderay")
        self.assertIn(f"claude-kit move addy {TWO} ", result.stderr)
        self.assertNotIn(ONE, result.stderr)

    def test_a_kit_with_the_same_config_folder_is_not_another_one(self):
        # Its log is the one just searched, so a match there would be a bug, and `move` would refuse.
        self.write_tool("claude-kit", FAKE_KIT.replace("{home}/.claude\\t\\tc", "{home}/.claude-addy\\t\\tc"))
        self.record(ONE, role="expert")
        self.assertNotIn("claude-kit move", self.assert_none_found("coderay").stderr)

    def test_only_this_role_counts_under_another_kit(self):
        self.record(ONE, kit=".claude", role="expert")
        self.record(TWO, kit=".claude", title="holocron-coordinator")
        self.assertNotIn("claude-kit move", self.assert_none_found("coderay").stderr)

    def test_one_under_this_kit_is_taken_even_if_another_kit_has_a_newer_one(self):
        self.record(ONE)
        self.record(TWO, time="2026-12-29T10:00:00+0100", kit=".claude")
        self.assertNotIn("claude-kit move", self.assert_resumes(ONE, "coderay").stderr)

    def test_another_kits_log_that_it_may_not_read_does_not_hide_the_rest(self):
        self.record(ONE, kit=".claude")
        log = self.tmp / ".claude/plugins/data/pdlc-pdlc-local/session-start.log"
        log.chmod(0o000)
        self.addCleanup(log.chmod, 0o644)
        self.assertIn("\n  wf-start coderay\n", self.assert_none_found("coderay").stderr)

    # Still open

    def test_an_open_rex_session_is_shown_and_the_printed_command_works(self):
        self.record(ONE)
        self.record(TWO, role="expert")
        for role, flags, session in (("coordinator", [], ONE), ("expert", ["--expert"], TWO)):
            for extra, message in (([], None), (["--kit", "addy"], None), (["--prompt", "it's `x`"], "it's `x`"), (["--prompt", ""], "")):
                with self.subTest(role=role, extra=extra):
                    self.log.unlink(missing_ok=True)
                    self.set_sessions((f"coderay-{role}", "session:me"))
                    result = self.start("coderay", *flags, "--resume", *extra)
                    self.assert_ok(result)
                    self.assertEqual(self.changes(), [["rex", "-C", "client:app", "do", "session.select", "session_id=session:me"]])
                    before, after = f"coderay-{role} is already open. If Claude has quit there, run `", "` in it.\n"
                    self.assertTrue(result.stdout.startswith(before) and result.stdout.endswith(after), result.stdout)
                    words = shlex.split(result.stdout[len(before) : -len(after)])
                    self.assertEqual(words[0], "wf-start")
                    self.assertIn("--resume", words)
                    self.assertIn("--here", words)
                    self.log.unlink()
                    self.assert_ok(self.start(*words[1:], in_rex=True))
                    self.assertEqual(self.calls("claude-kit")[0][2:], self.resumed(session, role, message)[1:])

    def test_here_refuses_when_another_rex_session_has_the_role(self):
        self.record(ONE)
        self.set_sessions(("coderay-coordinator", "session:open"))
        self.assert_refused(self.start("coderay", "--resume", "--here", in_rex=True), "`rex kill coderay-coordinator`")

    def test_a_conversation_claude_code_lists_as_running_is_not_opened_twice(self):
        self.record(ONE)
        running = [{"sessionId": TWO, "name": "other"}, {"name": "no id yet"}, {"sessionId": ONE, "name": "my tab", "kind": "interactive"}]
        for flags in ([], ["--window"], ["--here"], ["--dry-run"]):
            with self.subTest(flags=flags):
                result = self.start("coderay", "--resume", *flags, in_rex=True, FAKE_AGENTS=json.dumps(running))
                self.assert_refused(result, "wf-start: the conversation of coderay-coordinator logged in /work/coderay", "still open", "my tab", "`/exit`")
        nameless = self.start("coderay", "--resume", FAKE_AGENTS=json.dumps([{"sessionId": ONE}]))
        self.assert_refused(nameless, "still open, under the name coderay-coordinator. Quit it there with `/exit` first.")

    def test_one_that_runs_in_the_background_is_stopped_and_not_quit(self):
        # There, /exit only detaches and leaves it running (agent-view.md).
        self.record(ONE)
        self.record(TWO, kit=".claude")
        session = {"sessionId": ONE, "name": "my tab", "kind": "background", "id": "7c5dcf5d"}
        result = self.start("coderay", "--resume", FAKE_AGENTS=json.dumps([session]), CLAUDE_CONFIG_DIR="/elsewhere")
        self.assert_refused(result, "still open", "under the name my tab", "in the background", "`/stop`")
        self.assertNotIn("/exit", result.stderr)
        on_main = self.start("coderay", "--resume", "--kit", "main", FAKE_AGENTS=json.dumps([{**session, "sessionId": TWO}]), CLAUDE_CONFIG_DIR="/elsewhere")
        self.assert_refused(on_main, "in the background")
        for refusal, config in ((result, f"{self.tmp}/.claude-addy"), (on_main, None)):
            with self.subTest(config=config):
                (command,) = [part for part in refusal.stderr.split("`")[1::2] if " stop " in part]
                self.log.unlink()
                subprocess.run(["/bin/sh", "-c", command], check=True, capture_output=True, env={**self.env, "CLAUDE_CONFIG_DIR": "/elsewhere"}, timeout=60)
                self.assertEqual(self.calls("claude"), [["claude", config, "stop", "7c5dcf5d"]])
        own = self.start("coderay", "--resume", FAKE_AGENTS=json.dumps([session]), CLAUDE_BIN=str(self.bin / "claude"))
        self.assert_refused(own, f"`env CLAUDE_CONFIG_DIR={self.tmp}/.claude-addy {self.bin}/claude stop 7c5dcf5d`")
        del session["id"]
        result = self.start("coderay", "--resume", FAKE_AGENTS=json.dumps([session]))
        self.assert_refused(result, "in the background. Stop it first, with `/stop` inside it.")
        self.assertNotIn("None", result.stderr)

    def test_the_role_running_in_another_conversation_stops_it_too(self):
        # One moved to the background before anything was said has no transcript, so the log cannot lead to it.
        self.record(ONE)
        self.record(TWO, "2026-12-28T11:00:00+0100", gone=True, source="fork", agent_type=None)
        moved = {"sessionId": TWO, "kind": "background", "id": "7c5dcf5d"}
        for name in ("coderay-coordinator", "coderay-coordinator (2)"):
            for flags in ([], ["--window"], ["--here"], ["--dry-run"]):
                with self.subTest(name=name, flags=flags):
                    result = self.start("coderay", "--resume", *flags, in_rex=True, FAKE_AGENTS=json.dumps([{"sessionId": THREE, "name": "other", "id": "0ther"}, {**moved, "name": name}]))
                    self.assert_refused(result, f"another conversation of coderay-coordinator is still open, under the name {name}. It runs in the background.", " stop 7c5dcf5d`")
                    self.assertNotIn("logged in", result.stderr)  # that is the older one, which is closed
        for session in ({"name": "coderay-coordinator"}, {"sessionId": TWO, "name": "coderay-coordinator", "kind": "interactive"}):
            with self.subTest(session=session):
                result = self.start("coderay", "--resume", FAKE_AGENTS=json.dumps([session]))
                self.assert_refused(result, "another conversation of coderay-coordinator is still open", "Quit it there with `/exit` first.")

    def test_the_folders_name_counts_for_a_running_session_too(self):
        self.add_project("homelab", prefix="holocron")
        self.record(ONE, title="holocron-coordinator")
        running = json.dumps([{"sessionId": TWO, "name": "homelab-coordinator"}])
        self.assert_refused(self.start("holocron", "--resume", FAKE_AGENTS=running), "still open, under the name homelab-coordinator")

    def test_other_running_sessions_do_not_stop_it(self):
        self.record(ONE)
        self.record(THREE, role="expert")
        names = ["other", "coderay-advisor", "coderay-2-coordinator", "acme-coordinator", "coderay-coordinator-fizzy-squid", None, 3, ["coderay-coordinator"]]
        running = [{"sessionId": TWO, "name": name} for name in names] + [{"sessionId": TWO}]
        self.assert_resumes(ONE, "coderay", FAKE_AGENTS=json.dumps([*running, {"sessionId": THREE, "name": "coderay-expert"}]))
        self.assert_resumes(THREE, "coderay", "--expert", role="expert", FAKE_AGENTS=json.dumps([*running, {"sessionId": ONE, "name": "coderay-coordinator"}]))

    def test_when_it_cannot_tell_it_starts_nothing(self):
        self.record(ONE)
        cases = (
            {"FAKE_AGENTS": "", "FAKE_AGENTS_FAIL": "'claude agents --json' is disabled"},
            {"FAKE_AGENTS_FAIL": "failed after a good list"},
            {"FAKE_AGENTS": "not json"}, {"FAKE_AGENTS": ""}, {"FAKE_AGENTS": "{}"}, {"FAKE_AGENTS": "null"}, {"FAKE_AGENTS": '["x"]'},
        )
        for env in cases:
            with self.subTest(env=env):
                result = self.start("coderay", "--resume", **env)
                self.assert_refused(result, "cannot tell whether", "still open", "`claude agents --json`", f"{self.tmp}/.claude-addy", env.get("FAKE_AGENTS_FAIL", ""))
        said = self.start("coderay", "--resume", FAKE_AGENTS="disabled by a setting", FAKE_AGENTS_EXIT="1")
        self.assert_refused(said, f"failed for the config folder {self.tmp}/.claude-addy: disabled by a setting\n")
        silent = self.start("coderay", "--resume", FAKE_AGENTS="", FAKE_AGENTS_EXIT="3")
        self.assert_refused(silent, f"failed for the config folder {self.tmp}/.claude-addy: exit 3\n")
        (self.bin / "claude").unlink()
        self.assert_refused(self.start("coderay", "--resume"), "cannot tell whether", "`claude agents --json`")

    def test_works_from_a_shell_that_has_agent_view_turned_off(self):
        # The shell commands of a role have the variable, and pass it on.
        self.record(ONE)
        off = {"CLAUDE_CODE_DISABLE_AGENT_VIEW": "1"}
        self.assert_resumes(ONE, "coderay", **off)
        self.log.unlink()
        self.assert_ok(self.start("coderay", "--resume", "--here", in_rex=True, **off))
        self.assertEqual(self.calls("claude-kit")[0][2:], self.resumed(ONE)[1:])
        running = json.dumps([{"sessionId": ONE, "name": "coderay-coordinator"}])
        self.log.unlink()
        self.assert_refused(self.start("coderay", "--resume", FAKE_AGENTS=running, **off), "is still open")
        disabled = self.start("coderay", "--resume", FAKE_AGENTS_FAIL="disabled by the 'disableAgentView' setting", **off)
        self.assert_refused(disabled, "cannot tell whether", "disabled by the 'disableAgentView' setting")

    def test_the_command_that_stops_it_works_in_such_a_shell_too(self):
        self.record(ONE)
        self.record(TWO, kit=".claude")
        off = {"CLAUDE_CODE_DISABLE_AGENT_VIEW": "1"}
        for session, kit, config in ((ONE, "addy", f"{self.tmp}/.claude-addy"), (TWO, "main", None)):
            with self.subTest(kit=kit):
                running = json.dumps([{"sessionId": session, "name": "coderay-coordinator", "kind": "background", "id": "7c5dcf5d"}])
                self.log.unlink(missing_ok=True)
                result = self.start("coderay", "--resume", "--kit", kit, FAKE_AGENTS=running, **off)
                self.assert_refused(result, "in the background")
                (command,) = [part for part in result.stderr.split("`")[1::2] if " stop " in part]
                self.log.unlink()
                subprocess.run(["/bin/sh", "-c", command], check=True, capture_output=True, env={**self.env, **off}, timeout=60)
                self.assertEqual(self.calls("claude"), [["claude", config, "stop", "7c5dcf5d"]])

    def test_asks_claude_code_the_way_claude_kit_would_run_it(self):
        self.record(ONE)
        self.record(TWO, kit=".claude")
        self.assert_resumes(ONE, "coderay", CLAUDE_CONFIG_DIR="/elsewhere", CLAUDE_BIN="")
        self.assertEqual(self.calls("claude"), [["claude", f"{self.tmp}/.claude-addy", "agents", "--json"]])
        self.assert_resumes(TWO, "coderay", "--kit", "main", kit="main", CLAUDE_CONFIG_DIR="/elsewhere")
        self.assertEqual(self.calls("claude"), [["claude", None, "agents", "--json"]])
        (self.bin / "claude").rename(self.tmp / "my claude")
        self.assert_resumes(ONE, "coderay", CLAUDE_BIN=str(self.tmp / "my claude"))
        self.assertEqual(len(self.calls("claude")), 1)


if __name__ == "__main__":
    unittest.main()
