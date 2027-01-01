"""Tests for bin/wf-pull, with real git, rsync and wf-init between two temp home folders.

A fake ssh runs the command on this machine with the other home folder. The fake
claude-kit lists the kits, and the fake claude prints the sessions of a config folder.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SESSION = "00893aaf-19fa-41d2-8238-13269b9b3ca0"
NEWER = "11111111-19fa-41d2-8238-13269b9b3ca0"

FAKE_SSH = f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
while args[0].startswith("-"):
    args = args[2:]
if args[0] != "other-mac":
    sys.exit("ssh: Could not resolve hostname " + args[0])
other = os.environ["OTHER_HOME"]
env = {{k: v for k, v in os.environ.items() if not k.startswith(("PDLC_", "GIT_"))}}
os.chdir(other)
os.execve("/bin/sh", ["sh", "-c", " ".join(args[1:])], {{**env, "HOME": other, "ON_OTHER": "1"}})
"""

FAKE_KIT = f"""#!{sys.executable}
import os, sys
from pathlib import Path
assert sys.argv[1:] == ["kits"], sys.argv
home = os.environ["HOME"]
kits = Path(home, "kits.conf")  # a line for each kit: its name and its folder in the home folder
if not kits.exists():
    sys.exit("claude-kit: there is no kits.conf")
for line in kits.read_text().splitlines():
    kit, folder = line.split()
    print(f"{{kit}}\\t{{home}}/{{folder}}\\t\\tc{{kit}}")
"""

FAKE_CLAUDE = f"""#!{sys.executable}
import os, sys
from pathlib import Path
assert sys.argv[1:] == ["agents", "--json"], sys.argv
if os.environ.get("CLAUDE_CODE_DISABLE_AGENT_VIEW"):
    sys.exit("'agents' is disabled by CLAUDE_CODE_DISABLE_AGENT_VIEW.")
if os.environ.get("ON_OTHER") and os.environ.get("FAKE_AGENTS_FAIL"):
    sys.exit("agents: fake failure")
running = Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.environ["HOME"] + "/.claude") / "running.json"
print(running.read_text() if running.exists() else "[]")
"""

# Python loads this in wf-pull itself. It sends wf-pull a real signal right after it moved something, so nothing depends on timing.
SIGNALS = """\
import os, signal, sys
if sys.orig_argv[1].endswith("wf-pull"):
    done, count = os.{call}, 0
    def call(*args, **options):
        global count
        done(*args, **options)
        count += 1
        if count in {moments}:
            {before}
            os.kill(os.getpid(), signal.{name})
    os.{call} = call
"""
CLOSED_WINDOW = "ends = os.pipe(); os.close(ends[0]); os.dup2(ends[1], 1); os.dup2(ends[1], 2)"


class WfPullTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.here, self.there = self.tmp / "Users/sam", self.tmp / "Users/samuel"
        tools = self.tmp / "tools"
        tools.mkdir()
        for name, text in (("ssh", FAKE_SSH), ("claude-kit", FAKE_KIT), ("claude", FAKE_CLAUDE)):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        for program in ("git", "rsync"):
            (tools / program).symlink_to(shutil.which(program))
        for home in (self.here, self.there):
            for config in (".claude", ".claude-addy"):
                (home / config / "projects").mkdir(parents=True)
            (home / "kits.conf").write_text("main .claude\naddy .claude-addy\n")
            # After a commit, git's maintenance goes on in the background, and its lock file would come and go in a snapshot.
            (home / ".gitconfig").write_text(
                "[user]\n\tname = Sam\n\temail = sam@example.com\n[init]\n\tdefaultBranch = main\n[maintenance]\n\tauto = false\n"
            )
        self.env = {
            "PATH": f"{tools}:/usr/bin:/bin", "HOME": str(self.here), "OTHER_HOME": str(self.there),
            "TMPDIR": str(self.tmp), "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.hangup = signal.SIG_DFL
        self.repo, self.build = self.there / "code/acme", self.there / "code/acme-build-logo"
        self.new, self.new_build = self.here / "code/acme", self.here / "code/acme-build-logo"
        self.profile, self.new_profile = self.there / ".config/pdlc/acme", self.here / ".config/pdlc/acme"
        self.make_project()

    # The project on the other machine

    def git(self, folder, *args):
        env = {**self.env, "HOME": str(self.there if folder.is_relative_to(self.there) else self.here)}
        return subprocess.run(["git", "-C", str(folder), *args], env=env, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def make_project(self):
        self.write(self.repo / "app.py", "print('hi')\n")
        self.write(self.repo / ".gitignore", ".env\n.venv/\n__pycache__/\n")
        self.git(self.repo, "init", "-q")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "First")
        self.write(self.repo / ".git/info/exclude", "/.claude/advisor\n")
        self.write(self.repo / ".claude/advisor/handoff.md", f"Build in {self.build}\n")
        for name in ("carry-forward.md", "rulings.md"):
            self.write(self.repo / ".claude/advisor" / name, "None.\n")
        self.write(self.repo / ".env", "TOKEN=not-to-be-shown\n")
        self.write(self.repo / ".venv/pyvenv.cfg", f"home = {self.there}/python\n")
        self.git(self.repo, "worktree", "add", "-q", "-b", "logo", str(self.build))
        self.write(self.build / "logo.txt", "ACME\n")
        self.git(self.build, "add", ".")
        self.git(self.build, "commit", "-qm", "Logo")
        self.write(self.build / "app.py", "print('not committed')\n")
        (self.build / ".claude").mkdir()
        (self.build / ".claude/advisor").symlink_to(self.repo / ".claude/advisor")
        self.write(self.profile / "workflow.toml", (
            f'product_repo = "{self.repo}"\nstate_dir = ".claude/advisor"\n'
            f'decision_log = "{self.profile}/decisions.md"\nkit = "addy"\nsession_prefix = "acme"\n'
        ))
        self.write(self.profile / "workflow-rules.md", f"Never edit {self.repo}/app.py by hand.\n")
        self.write(self.profile / "decisions.md", f"Moved {self.repo} on Monday.\n")
        gone = self.there / ".config/pdlc/private"
        self.write(gone / "workflow.toml", 'session_prefix = "private"\n')
        self.register(self.there, (self.profile, self.repo), (gone, self.there / "code/private"))
        self.transcript = self.there / f".claude-addy/projects/{self.encoded(self.repo)}/{SESSION}.jsonl"
        self.write(self.transcript, '{"said": "hello"}\n')
        self.write(self.transcript.with_suffix("") / "tool-results/one.txt", "a long result\n")
        self.log = self.there / ".claude-addy/plugins/data/pdlc-pdlc-local/session-start.log"
        self.write(self.log, "not json\n" + self.entry())

    def encoded(self, path):
        return "".join(c if c.isascii() and c.isalnum() else "-" for c in str(path))

    def entry(self, session=SESSION, time="2026-12-30T10:00:00-0700", **changes):
        return json.dumps({
            "time": time, "source": "startup", "agent_type": "pdlc:coordinator", "cwd": str(self.repo), "session_id": session,
            "session_title": "acme-coordinator", "transcript_path": str(self.transcript.with_name(f"{session}.jsonl")), **changes,
        }) + "\n"

    def converse(self, session=NEWER, time="2026-12-31T10:00:00-0700", config=".claude", **changes):
        """Save a conversation there under another kit, and log it."""
        transcript = self.there / config / "projects" / self.encoded(self.repo) / f"{session}.jsonl"
        self.write(transcript, "newer\n")
        log = self.there / config / "plugins/data/pdlc-pdlc-local/session-start.log"
        self.write(log, (log.read_text() if log.exists() else "") + self.entry(session, time, **{"transcript_path": str(transcript), **changes}))
        return transcript

    def register(self, home, *projects):
        self.write(home / ".config/pdlc/profiles.toml", "".join(
            f'[[profile]]\npath = "{profile}"\nroots = [{", ".join(json.dumps(str(r)) for r in roots)}]\n' for profile, *roots in projects
        ))

    def open_session(self, home, name, cwd, config=".claude-addy"):
        self.write(home / config / "running.json", json.dumps([{"name": name, "cwd": str(cwd), "status": "idle", "sessionId": SESSION}]))

    # Running it

    def pull(self, *args, plugin=REPO, **env):
        command = [sys.executable, str(plugin / "bin/wf-pull"), *(args or ("acme", "--from", "other-mac"))]
        before = self.snapshot(self.there)

        def signals():  # a test run in the background ignores some of them, and wf-pull would inherit that
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            signal.signal(signal.SIGHUP, self.hangup)

        result = subprocess.run(
            command, env={**self.env, **env}, cwd=self.here, capture_output=True, text=True, stdin=subprocess.DEVNULL, preexec_fn=signals
        )
        self.other_is_the_same = self.snapshot(self.there) == before
        return result

    def snapshot(self, folder):
        found = {}
        for path in sorted(folder.rglob("*")):
            name = str(path.relative_to(folder))
            found[name] = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None
        return found

    def assert_moved(self, result):
        self.assertTrue(self.other_is_the_same)
        self.assertIn("Start it with:\n  wf-start acme --resume\n", result.stdout, result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def assert_refused(self, result, *texts):
        """It says why, and changed nothing on either machine."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for text in texts:
            self.assertIn(text, result.stdout + result.stderr)
        self.assertFalse(list(self.here.rglob("*before-pull*")))
        self.assertTrue(self.other_is_the_same)

    def assert_stopped_later(self, result, before, *texts):
        """It copied, and then stopped with everything on this machine as it was."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for text in (*texts, "What was copied so far"):
            self.assertIn(text, result.stderr)
        self.assertEqual(self.without_partials(self.here), before)

    def without_partials(self, folder):
        return {name: content for name, content in self.snapshot(folder).items() if "wf-pull-partial" not in name}

    # Moving

    def test_moves_the_repo_its_worktree_and_what_git_does_not_hold(self):
        result = self.pull()
        self.assert_moved(result)
        self.assertEqual((self.new / ".env").read_text(), "TOKEN=not-to-be-shown\n")
        self.assertIn("acme/.env", result.stdout)
        self.assertNotIn("not-to-be-shown", result.stdout + result.stderr)
        self.assertFalse((self.new / ".venv").exists())
        self.assertIn("tools make them again: .venv", result.stdout)
        self.assertEqual(self.git(self.new, "worktree", "list", "--porcelain").count(str(self.here) + "/"), 2)
        self.assertEqual(self.git(self.new_build, "log", "-1", "--format=%s"), "Logo")
        self.assertEqual(self.git(self.new_build, "status", "--porcelain").split(), ["M", "app.py"])
        self.assertEqual(os.readlink(self.new_build / ".claude/advisor"), str(self.new / ".claude/advisor"))
        self.assertFalse(list(self.here.rglob("*wf-pull-partial*")))

    def test_corrects_the_profile_and_registers_only_this_project(self):
        self.write(self.here / ".config/pdlc/recipes/workflow.toml", 'session_prefix = "recipes"\n')
        self.register(self.here, (self.here / ".config/pdlc/recipes", self.here / "code/recipes"))
        self.assert_moved(self.pull())
        registry = (self.here / ".config/pdlc/profiles.toml").read_text()
        self.assertEqual(registry.count("[[profile]]"), 2)
        self.assertIn(f'path = "{self.new_profile}"\nroots = ["{self.new}"]', registry)
        self.assertNotIn("pdlc/private", registry)
        self.assertNotIn(str(self.there), (self.new_profile / "workflow.toml").read_text())
        self.assertEqual((self.new_profile / "workflow-rules.md").read_text(), f"Never edit {self.new}/app.py by hand.\n")
        self.assertEqual((self.new_profile / "decisions.md").read_text(), f"Moved {self.repo} on Monday.\n")  # history

    def test_wf_start_finds_the_newest_conversation_afterwards(self):
        newer = "11111111-19fa-41d2-8238-13269b9b3ca0"
        self.write(self.transcript.with_name(f"{newer}.jsonl"), "newer\n")
        with self.log.open("a") as log:
            log.write(self.entry(newer, "2026-12-30T11:00:00-0700"))
            log.write(self.entry("22222222-19fa-41d2-8238-13269b9b3ca0", "2026-12-30T12:00:00-0700"))  # its transcript is gone
            log.write(self.entry("33333333-19fa-41d2-8238-13269b9b3ca0", "2026-12-30T13:00:00-0700", agent_type="pdlc:advisor"))
        self.assert_moved(self.pull())
        moved = self.here / ".claude-addy/projects" / self.encoded(self.new)
        self.assertEqual([p.name for p in moved.iterdir()], [f"{newer}.jsonl"])
        logged = (self.here / ".claude-addy/plugins/data/pdlc-pdlc-local/session-start.log").read_text().splitlines()
        self.assertEqual(len(logged), 1)
        self.assertEqual(json.loads(logged[0])["transcript_path"], str(moved / f"{newer}.jsonl"))
        self.assertEqual(json.loads(logged[0])["cwd"], str(self.new))

    def test_copies_what_the_conversation_keeps_beside_it(self):
        self.assert_moved(self.pull())
        moved = self.here / ".claude-addy/projects" / self.encoded(self.new) / SESSION
        self.assertEqual((moved / "tool-results/one.txt").read_text(), "a long result\n")

    def test_a_project_with_no_conversation_starts_fresh(self):
        self.log.unlink()
        result = self.pull()
        self.assertIn("No coordinator conversation was found", result.stdout, result.stderr)
        self.assertIn("Start it with:\n  wf-start acme\n", result.stdout)

    def test_moves_every_root_and_passes_over_one_that_is_gone(self):
        second = self.there / "code/acme-archive"
        self.write(second / "old.txt", "old\n")
        self.register(self.there, (self.profile, self.repo, second, self.there / "code/acme-gone"))
        result = self.pull()
        self.assert_moved(result)
        self.assertEqual((self.here / "code/acme-archive/old.txt").read_text(), "old\n")
        self.assertIn("acme-gone", result.stdout)
        self.assertNotIn("acme-gone", (self.here / ".config/pdlc/profiles.toml").read_text())

    def test_a_worktree_inside_the_repo_works_too(self):
        inner = self.repo / ".claude/worktrees/fix"
        self.git(self.repo, "worktree", "add", "-q", "-b", "fix", str(inner))
        for _ in range(2):  # it is there too, so it does not stop the second pull
            self.assert_moved(self.pull())
        self.assertEqual(self.git(self.new, "-C", ".claude/worktrees/fix", "branch", "--show-current"), "fix")

    def test_a_worktree_outside_the_home_folder_stays_and_is_named(self):
        scratch = self.tmp / "scratch"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(scratch))
        self.assertNotIn("changes that are not committed", self.pull("acme", "--from", "other-mac", "--dry-run").stdout)
        self.write(scratch / "app.py", "changed\n")
        result = self.pull()
        self.assert_moved(result)
        self.assertRegex(result.stdout, f"{scratch}.* changes that are not committed")

    def test_corrects_a_git_setting_that_names_the_old_home(self):
        self.git(self.repo, "config", "core.hooksPath", f"{self.repo}/hooks")
        self.assert_moved(self.pull())
        self.assertEqual(self.git(self.new, "config", "core.hooksPath"), f"{self.new}/hooks")

    def test_changes_only_a_path_that_starts_with_the_home_folder(self):
        """An address on another computer, or a folder on another disk, can hold the same words."""
        there, here = self.there, self.here
        local = {
            "plain": "{}/git/acme.git", "file": "file://{}/git/acme.git", "command": "!{}/bin/tool --root={}/code", "quoted": "sh -c 'cat \"{}/a\"'",
            "list": "/opt/lib:{}/lib:{}/lib64", "listquoted": "/opt/lib:\"{}/lib\"", "gitdirquoted": "gitdir:\"{}/x\" gitdir:'{}/x'",
            "json": '{"root":"{}/x","all":{"{}/a":1,"{}/b":2}}', "jsonescaped": '{\\"root\\":\\"{}/x\\"}', "braces": "cp {{}/a,{}/b} /opt",
            "afterhost": "scp 'host:/a' '{}/a' \"{}/b\"", "aftercomma": "host:'/a',{}/b host:{/a,/b},{}/c host:{/a, b,{}/d",
            "option": "cc -I\"{}/include\"", "inbraces": "env:{HOME={}/x}",
        }
        other = {
            "scp": "git@server:{}/git/acme.git", "scp6": "[::1]:{}/git/acme.git", "ssh": "ssh://other-mac{}/git/acme.git",
            "port": "ssh://sam@other-mac:22{}/git/acme.git", "noport": "ssh://other-mac:{}/git/acme.git", "ssh6": "ssh://[::1]{}/git/acme.git",
            "one": "rsync other-mac:'{}/x' .", "two": 'rsync sam@other-mac:"{}/x" .', "escaped": 'other-mac:\\"{}/x\\"', "variable": "${HOST}:'{}/x'",
            "some": "other-mac:{{}/a,{}/b,/opt,{}/c}", "somequoted": "other-mac:{'{}/a',\"{}/b\"}", "sshquoted": 'ssh://other-mac:"{}/x"',
            "quotedlist": "other-mac:'{{}/a,{}/b}'", "escapedlist": "other-mac:\\{{}/a,{}/b\\}", "nohost": '"root":{}/x',
            "neighbor": "{}-2/git/acme.git", **{f"disk{n}": f"/Volumes/B{end}{{}}/git/acme.git" for n, end in enumerate("1_.@+~%$)}]-")},
        }
        self.git(self.repo, "worktree", "add", "-q", "-b", "plus", str(there / "code/acme+fix"))
        for name, value in {**local, **other}.items():
            self.git(self.repo, "config", f"remote.{name}.url", value.replace("{}", str(there)))
        with (self.profile / "workflow.toml").open("a") as out:
            out.write(f'[commands]\ntest = "rsync other-mac:\\"{there}/x\\" {there}/y"\n')
        for kind in ("gitdir", "gitdir/i"):
            self.git(self.repo, "config", f"includeIf.{kind}:{there}/code/.path", f"{there}/more.conf")
        rules = "Copy {}/a, `{}/b`, **{}/c** and \u201c{}/d\u201d. This one too:\n{}/e\nother-mac:{a,\n{}/f\n"
        self.write(self.profile / "workflow-rules.md", rules.replace("{}", str(there)) + f"Run scp other-mac:{there}/a .\n")
        self.link(self.repo / "backup", f"/Volumes/B{there}/x")
        self.link(self.repo / "spaced", f"/Volumes/My {there}/x")
        self.link(self.repo / "neighbor", f"{there}-2/x")
        for _ in range(2):  # the second pull keeps the first as .before-pull, and corrects its links to itself
            self.assert_moved(self.pull())
            for name, value in {**local, **other}.items():
                with self.subTest(name):
                    home = here if name in local else there
                    self.assertEqual(self.git(self.new, "config", f"remote.{name}.url"), value.replace("{}", str(home)))
            for kind in ("gitdir", "gitdir/i"):
                self.assertEqual(self.git(self.new, "config", f"includeIf.{kind}:{here}/code/.path"), f"{here}/more.conf")
            self.assertEqual(
                (self.new_profile / "workflow-rules.md").read_text(), rules.replace("{}", str(here)) + f"Run scp other-mac:{there}/a .\n"
            )
            self.assertIn(f'test = "rsync other-mac:\\"{there}/x\\" {here}/y"\n', (self.new_profile / "workflow.toml").read_text())
            self.assertEqual(os.readlink(self.new / "backup"), f"/Volumes/B{there}/x")
            self.assertEqual(os.readlink(self.new / "spaced"), f"/Volumes/My {there}/x")
            self.assertEqual(os.readlink(self.new / "neighbor"), f"{there}-2/x")
            self.git(self.new, "config", "remote.mirror.url", f"server:{self.new}/x")
        kept = here / "code/acme.before-pull"
        self.assertEqual(self.git(kept, "config", "remote.mirror.url"), f"server:{self.new}/x")
        self.assertEqual((kept / ".git/worktrees/acme+fix/gitdir").read_text(), f"{here}/code/acme+fix.before-pull/.git\n")

    def link(self, path, target):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)

    def test_a_link_in_git_stays_as_it_is_and_is_named(self):
        self.link(self.repo / "docs/plan", self.there / "code/other/plan")
        self.link(self.repo / "main.py", self.new / "app.py")  # it already names the folder on this machine
        self.git(self.repo, "add", "docs", "main.py")
        self.git(self.repo, "commit", "-qm", "Links")
        self.link(self.build / "shared", "plan")
        self.git(self.build, "add", "shared")
        (self.build / "shared").unlink()
        self.link(self.build / "shared", self.there / "shared")  # a change that is not committed
        self.link(self.repo / "loose", self.there / "code/other")
        for _ in range(2):  # the second pull keeps the first as .before-pull
            result = self.pull()
            self.assert_moved(result)
            self.assertRegex(result.stdout, f"(?s)These links are in git.*{self.new}/docs/plan\n.*{self.new_build}/shared\n")
            self.assertNotIn("main.py", result.stdout)
            self.assertNotIn(f"{self.new}/loose", result.stdout)
        for suffix in ("", ".before-pull"):
            repo, build = (self.here / f"code/{name}{suffix}" for name in ("acme", "acme-build-logo"))
            self.assertEqual(os.readlink(repo / "docs/plan"), f"{self.there}/code/other/plan")
            self.assertEqual(os.readlink(build / "shared"), f"{self.there}/shared")
            self.assertEqual(os.readlink(repo / "loose"), f"{self.here}/code/other")
            self.assertEqual(os.readlink(build / ".claude/advisor"), f"{repo}/.claude/advisor")
            self.assertEqual(self.git(repo, "status", "--porcelain", "-uno"), "")
            self.assertEqual(self.git(build, "status", "--porcelain", "-uno"), self.git(self.build, "status", "--porcelain", "-uno"))

    def save_run(self, saved):
        """Another repo, with everything in it that wf-pull changes or leaves out in the project's own."""
        self.write(saved / "node_modules/x.js", "x\n")
        self.link(saved / "input", self.there / "code/input")
        for args in (["init", "-q"], ["add", "-f", "."], ["commit", "-qm", "Saved"], ["remote", "add", "origin", f"{self.there}/code/x"]):
            self.git(saved, *args)
        self.link(saved / "output", self.there / "code/output")
        self.link(saved / ".git/hooks/pre-push", self.there / "hooks/pre-push")
        self.write(saved / ".venv/pyvenv.cfg", f"home = {self.there}/python\n")
        self.write(saved / ".venv/src/tool/.git", f"gitdir: {self.there}/code/tool/.git/worktrees/tool\n")

    def test_another_repo_inside_the_project_arrives_exactly_as_it_was(self):
        runs = ("runs/one/product", "runs/a [b]*c \\d")
        for run in runs:
            self.save_run(self.repo / run)
        self.write(self.repo / "runs/abc d/node_modules/x.js", "in no other repo\n")
        for _ in range(2):  # the second pull keeps the first as .before-pull
            self.assert_moved(self.pull())
        for place in (self.new, self.here / "code/acme.before-pull"):
            for run in runs:
                with self.subTest(place=place.name, run=run):
                    self.assertEqual(self.snapshot(place / run), self.snapshot(self.repo / run))
            self.assertFalse((place / "runs/abc d/node_modules").exists())

    def test_a_saved_worktree_that_is_there_too_does_not_stop_it_when_its_repo_has_changed(self):
        saved, tree = self.repo / "runs/one", self.repo / "runs/two"
        self.save_run(saved)
        self.git(saved, "worktree", "add", "-q", str(tree))
        self.write(tree / ".git", "gitdir: ../one/.git/worktrees/two\n")  # as git worktree add --relative-paths does
        self.write(saved / ".git/worktrees/two/gitdir", "../../../../two/.git\n")
        self.assert_moved(self.pull())
        self.git(saved, "commit", "-q", "--allow-empty", "-m", "More")
        self.assert_moved(self.pull())

    def test_a_branch_with_the_name_of_a_left_out_folder_arrives(self):
        """Git keeps a file with the name of the branch, and the compare must not pass over it either."""
        inner = self.repo / "tools/lib"  # a root inside another one
        self.git(self.repo, "init", "-q", str(inner))
        self.git(inner, "commit", "-q", "--allow-empty", "-m", "Lib")
        self.register(self.there, (self.profile, self.repo, inner))
        names = ("chore/node_modules", "__pycache__", "node_modules/fix", "fix/fsmonitor--daemon", "fsmonitor--daemon.ipc")
        for repo in (self.repo, inner):
            for name in names:
                commit = self.git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", f"Only on {name}")
                self.git(repo, "branch", name, commit)
                self.git(repo, "tag", name, commit)
        self.write(self.repo / "node_modules/x.js", "x\n")
        self.write(self.repo / ".git/fsmonitor--daemon/cookies/1", "")
        self.assert_moved(self.pull())
        for repo in (self.repo, inner):
            new = self.here / repo.relative_to(self.there)
            refs = self.git(repo, "for-each-ref")
            self.assertEqual(self.git(new, "for-each-ref"), refs)
        self.assertFalse((self.new / "node_modules").exists())
        self.assertFalse((self.new / ".git/fsmonitor--daemon").exists())

    def test_a_worktree_on_a_branch_with_the_name_of_a_left_out_folder_moves_too(self):
        tree = self.there / "code/acme-chore"
        self.git(self.repo, "worktree", "add", "-q", "-b", "chore/node_modules", str(tree))
        self.git(tree, "commit", "-q", "--allow-empty", "-m", "Chore")
        self.assert_moved(self.pull())
        new = self.here / "code/acme-chore"
        self.assertEqual(self.git(new, "log", "-1", "--format=%s", "chore/node_modules"), "Chore")
        self.assertEqual(self.git(new, "status", "--porcelain"), "")

    def test_a_branch_with_such_a_name_that_is_only_here_is_work_of_its_own(self):
        self.assert_moved(self.pull())
        self.git(self.new, "branch", "chore/node_modules", self.git(self.new, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "Only here"))
        before = self.snapshot(self.here)
        self.assert_refused(self.pull(), "only on this machine", "the branch or tag chore/node_modules")
        self.assertEqual(self.snapshot(self.here), before)

    def test_the_compare_sees_a_branch_with_such_a_name_that_did_not_arrive(self):
        for name in ("chore/node_modules", "fix/fsmonitor--daemon"):
            with self.subTest(name):
                self.git(self.repo, "branch", name)
                self.after_rsync(f"rm -f {self.new}.wf-pull-partial/.git/refs/heads/{name}")
                result = self.pull()
                self.assertIn(f"  ./.git/refs/heads/{name}\n", result.stderr)
                self.assertFalse(self.new.exists())

    def branch_like_a_left_out_folder(self, repo):
        self.git(repo, "branch", "chore/node_modules", self.git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "Only on it"))

    def bare_repo(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.git(self.repo, "clone", "-q", "--bare", str(self.repo), str(path))
        self.branch_like_a_left_out_folder(path)
        return path

    def test_every_branch_of_a_bare_repo_arrives(self):
        repo, new = self.bare_repo(self.repo / "runs/x.git"), self.new / "runs/x.git"
        for _ in range(2):
            self.assert_moved(self.pull())
            self.assertEqual(self.snapshot(new), self.snapshot(repo))
            self.assertEqual(self.git(new, "log", "-1", "--format=%s", "chore/node_modules"), "Only on it")

    def test_every_branch_of_a_bare_repo_that_is_a_root_arrives(self):
        repo, new = self.bare_repo(self.there / "code/acme-mirror.git"), self.here / "code/acme-mirror.git"
        self.register(self.there, (self.profile, self.repo, repo))
        self.assert_moved(self.pull())
        self.assertEqual(self.git(new, "for-each-ref"), self.git(repo, "for-each-ref"))
        self.assertEqual(self.git(new, "log", "-1", "--format=%s", "chore/node_modules"), "Only on it")

    def test_every_branch_arrives_when_the_git_data_is_in_another_folder(self):
        """As git init --separate-git-dir makes it: .git is a file that names the folder."""
        self.git(self.repo, "worktree", "remove", "--force", str(self.build))
        data = self.repo / ".bare"
        (self.repo / ".git").rename(data)
        self.branch_like_a_left_out_folder(data)
        self.write(self.repo / "node_modules/x.js", "x\n")
        for path in ("./.bare", data):
            with self.subTest(path):
                shutil.rmtree(self.here / "code", ignore_errors=True)
                self.write(self.repo / ".git", f"gitdir: {path}\n")
                for _ in range(2):
                    self.assert_moved(self.pull())
                    self.assertEqual(self.git(self.new, "for-each-ref"), self.git(self.repo, "for-each-ref"))
                    self.assertEqual(self.git(self.new, "log", "-1", "--format=%s", "chore/node_modules"), "Only on it")
                    self.assertFalse((self.new / "node_modules").exists())

    def test_the_compare_and_the_look_for_own_work_see_such_a_branch_in_a_bare_repo(self):
        self.bare_repo(self.repo / "runs/x.git")
        branch = "runs/x.git/refs/heads/chore/node_modules"
        self.after_rsync(f"rm -f {self.new}.wf-pull-partial/{branch}")
        self.assertIn(f"  ./{branch}\n", self.pull().stderr)
        self.after_rsync(":")
        self.assert_moved(self.pull())
        self.write(self.new / f"{branch}-2/node_modules", (self.new / branch).read_text())
        before = self.snapshot(self.here)
        self.assert_refused(self.pull(), "only on this machine", f"the file ./{branch}-2/node_modules")
        self.assertEqual(self.snapshot(self.here), before)
        shutil.rmtree(self.new / f"{branch}-2")
        self.bare_repo(self.new / "runs/mine.git")  # one that is only here
        self.assert_refused(self.pull(), "only on this machine", "the file ./runs/mine.git/")

    def test_a_folder_that_only_looks_like_a_bare_repo_is_none(self):
        for name in ("HEAD", "refs/x", "objects/x", "node_modules/x.js"):
            self.write(self.repo / "docs/like.git" / name, "no commit\n")
        self.assert_moved(self.pull())
        self.assertTrue((self.new / "docs/like.git/HEAD").exists())
        self.assertFalse((self.new / "docs/like.git/node_modules").exists())

    def test_a_repo_that_git_cannot_read_is_copied_whole(self):
        """Such as one of a newer git. It is not sure then that nothing in it is a branch."""
        bare = self.bare_repo(self.repo / "runs/x.git")
        self.write(bare / "config", "[core]\n\trepositoryformatversion = 99\n")
        self.assert_moved(self.pull())
        self.assertEqual(self.snapshot(self.new / "runs/x.git"), self.snapshot(bare))

    def test_names_a_bare_repo_in_a_folder_that_it_leaves_out(self):
        self.bare_repo(self.repo / ".venv/x.git")
        result = self.pull()
        self.assert_moved(result)
        self.assertRegex(result.stdout, f"(?s)Not copied, since they are in such a folder.*{self.repo}/.venv/x.git\n")

    def test_a_saved_run_arrives_whole_when_its_folder_is_a_link_there(self):
        disk, archive = self.there / "disk/archive", self.there / "code/archive"
        self.save_run(disk / "one")
        self.write(disk / "one/node_modules/new.js", "not committed\n")
        bare = self.bare_repo(disk / "x.git")
        self.link(archive, disk)
        self.register(self.there, (self.profile, self.repo, archive))
        for _ in range(2):
            self.assert_moved(self.pull())
            new = self.here / "code/archive/one"
            self.assertEqual((new / "node_modules/new.js").read_text(), "not committed\n")
            self.assertTrue((new / ".venv/pyvenv.cfg").exists())
            self.assertEqual(self.snapshot(new), self.snapshot(disk / "one"))
            self.assertEqual(self.snapshot(new.with_name("x.git")), self.snapshot(bare))

    def test_never_changes_the_git_file_of_a_worktree_that_is_not_the_projects(self):
        saved = "runs/one/plugin/.git"
        self.write(self.repo / saved, f"gitdir: {self.there}/code/x/.git/worktrees/plugin\n")
        for _ in range(2):
            self.assert_moved(self.pull())
            self.assertEqual((self.new / saved).read_bytes(), (self.repo / saved).read_bytes())

    def test_names_a_repo_in_a_folder_that_it_leaves_out(self):
        self.write(self.repo / ".venv/src/tool/a.py", "a\n")
        self.git(self.repo / ".venv/src/tool", "init", "-q")
        result = self.pull()
        self.assert_moved(result)
        self.assertFalse((self.new / ".venv").exists())
        self.assertRegex(result.stdout, f"(?s)Not copied.*{self.repo}/.venv/src/tool\n")
        self.assertNotIn(".venv/src/tool/", result.stdout)  # it is named once

    def test_names_a_schedule_that_still_runs_there(self):
        self.write(self.there / "Library/LaunchAgents/com.acme.check.plist", f"<string>{self.repo}/run.sh</string>\n")
        result = self.pull()
        self.assert_moved(result)
        self.assertIn("com.acme.check.plist", result.stdout)

    def test_a_problem_wf_check_finds_comes_before_the_start_command(self):
        result = self.pull()  # the guard is not installed in this home folder
        self.assertEqual(result.returncode, 1)
        self.assertLess(result.stdout.index("run `wf-init --install-guard`"), result.stdout.index("Start it with:"))

    def test_dry_run_copies_nothing(self):
        before = self.snapshot(self.here)
        result = self.pull("acme", "--from", "other-mac", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.new_build), result.stdout)
        self.assertEqual(self.snapshot(self.here), before)

    # A folder that is already here

    def clone_here(self):
        self.new.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", str(self.repo), str(self.new)], check=True, env=self.env)

    def test_keeps_an_older_copy_beside_the_new_one(self):
        self.clone_here()
        old = self.snapshot(self.new)
        self.write(self.here / "code/acme.before-pull/keep.txt", "from an earlier pull\n")
        self.assert_moved(self.pull())
        self.assertEqual(self.snapshot(self.here / "code/acme.before-pull-2"), old)
        self.assertTrue((self.here / "code/acme.before-pull/keep.txt").exists())
        self.assertTrue((self.new / ".claude/advisor/handoff.md").exists())

    def test_stops_for_work_that_is_only_here(self):
        def commit():
            self.write(self.new / "app.py", "print('here')\n")
            self.git(self.new, "commit", "-qam", "Only here")
            self.git(self.new, "checkout", "-q", "-b", "side")

        def detach():
            self.git(self.new, "checkout", "-q", "--detach")
            self.write(self.new / "app.py", "print('here')\n")
            self.git(self.new, "commit", "-qam", "Only here")
            for branch in self.git(self.new, "branch", "--format=%(refname:short)").splitlines():
                if not branch.startswith("("):
                    self.git(self.new, "branch", "-D", branch)

        def stash():
            self.write(self.new / "app.py", "print('stashed')\n")
            self.git(self.new, "stash")

        def hide():
            self.git(self.new, "update-index", "--skip-worktree", "app.py")
            self.write(self.new / "app.py", "print('hidden')\n")

        def stage():
            old = (self.new / "app.py").read_text()
            self.write(self.new / "app.py", "print('staged')\n")
            self.git(self.new, "add", "app.py")
            self.write(self.new / "app.py", old)

        def inner():
            self.write(self.new / "inner/a.txt", "mine\n")
            for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "Inner"]):
                subprocess.run(["git", "-C", str(self.new / "inner"), *args], check=True, env=self.env)

        def submodule():
            self.git(self.here, "clone", "-q", str(self.repo), str(self.here / "code/lib"))
            self.git(self.new, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.here / "code/lib"), "lib")
            self.git(self.new / "lib", "commit", "-q", "--allow-empty", "-m", "Only here")

        def quoted():
            self.write(self.new / '"a"', "mine\n")
            self.write(self.new / "a", "print('hi')\n")  # the repo there has this content

        def commit_in_saved_run():
            shutil.copytree(self.repo / "runs/one", self.new / "runs/one", symlinks=True)
            self.git(self.new / "runs/one", "commit", "-q", "--allow-empty", "-m", "Only here")

        def commit_in_left_out_folder():
            self.git(self.new, "init", "-q", ".venv/src/tool")
            self.git(self.new / ".venv/src/tool", "commit", "-q", "--allow-empty", "-m", "Only here")

        def tool(name):
            repo = "runs/one" if name.startswith("runs") else "other"
            self.git(self.new, "init", "-q", repo)
            self.write(self.new / (name if name.startswith("runs") else f"other/{name}"), "mine\n")

        self.save_run(self.repo / "runs/one")
        cases = {
            "commits": (commit, "the branch or tag main"),
            "changes": (lambda: self.write(self.new / "app.py", "print('here')\n"), "app.py"),
            "stash": (stash, "stash"),
            "ignored file": (lambda: self.write(self.new / ".env", "TOKEN=other\n"), ".env"),
            "new file": (lambda: self.write(self.new / "notes.md", "mine\n"), "notes.md"),
            "quoted name": (lambda: self.write(self.new / 'my "notes".md', "mine\n"), 'my "notes".md'),
            "name in quotes": (quoted, 'the file ./"a"'),
            "accented name": (lambda: self.write(self.new / "cafe\u0301.md", "mine\n"), "cafe\u0301.md"),
            "hidden change": (hide, "app.py"),
            "staged only": (stage, "the staged file app.py"),
            "link": (lambda: (self.new / "link").symlink_to("somewhere"), "the link ./link"),
            "repo inside": (inner, "inner"),
            "commit in a submodule": (submodule, "the branch or tag main"),
            "commit in a saved run that is there too": (commit_in_saved_run, "the branch or tag main"),
            "commit in a repo in a folder that is left out": (commit_in_left_out_folder, "the branch or tag main"),
            "folder of a tool in a repo inside": (lambda: tool("node_modules/a.js"), "node_modules/a.js"),
            "folder of a tool in a repo that is there too": (lambda: tool("runs/one/.venv/a.py"), "runs/one/.venv/a.py"),
            "folder of a tool where only the other one has a repo": (lambda: self.write(self.new / "runs/one/.venv/a.py", "mine\n"), "runs/one/.venv/a.py"),
            "broken git": (lambda: (self.new / ".git/index").write_text("broken"), "git cannot read"),
            "commit on no branch": (detach, "the commit it is on"),
            "worktree": (lambda: self.git(self.new, "worktree", "add", "-q", "--detach", str(self.here / "code/mine")), "code/mine"),
        }
        for name, (change, shown) in cases.items():
            with self.subTest(name):
                shutil.rmtree(self.here / "code", ignore_errors=True)
                self.clone_here()
                change()
                before = self.snapshot(self.here)
                self.assert_refused(self.pull(), "on this machine", shown)
                self.assertEqual(self.snapshot(self.here), before)

    NOTES = ("handoff.md", "carry-forward.md", "rulings.md")

    def test_a_note_that_wf_init_made_here_does_not_stop_the_next_pull(self):
        for missing in (("rulings.md",), self.NOTES):
            with self.subTest(missing):
                shutil.rmtree(self.here / "code", ignore_errors=True)
                for name in missing:
                    (self.repo / ".claude/advisor" / name).unlink(missing_ok=True)
                self.assert_moved(self.pull())
                for name in missing:
                    self.assertEqual((self.new / ".claude/advisor" / name).read_text(), (REPO / "templates" / name).read_text())
                self.assert_moved(self.pull())

    def test_a_note_that_wf_init_made_through_a_link_does_not_stop_the_next_pull(self):
        (self.repo / ".claude/advisor/rulings.md").unlink()
        (self.repo / ".claude/advisor").rename(self.repo / "notes")
        self.link(self.repo / ".claude/advisor", "../notes")
        self.assert_moved(self.pull())
        self.assertTrue((self.new / "notes/rulings.md").exists())
        self.assert_moved(self.pull())

    def test_a_note_that_wf_init_made_before_it_failed_does_not_stop_the_next_pull(self):
        (self.repo / ".claude/advisor/rulings.md").unlink()
        registry = self.here / "registry"  # it can be read and locked, but not written
        for name in ("profiles.toml", "profiles.toml.lock"):
            self.write(registry / name, "")
        self.link(self.here / ".config/pdlc/profiles.toml", registry / "profiles.toml")
        registry.chmod(0o500)
        self.addCleanup(registry.chmod, 0o700)
        result = self.pull()
        self.assertIn("cannot write", result.stderr)
        self.assertIn("Still missing: the entry in the registry", result.stderr)
        self.assertTrue((self.new / ".claude/advisor/rulings.md").exists())
        registry.chmod(0o700)
        self.assert_moved(self.pull())

    def test_stops_for_a_note_here_that_is_not_as_wf_init_made_it_or_is_in_another_place(self):
        (self.repo / ".claude/advisor/rulings.md").unlink()
        self.assert_moved(self.pull())
        template = (REPO / "templates/rulings.md").read_text()
        cases = {
            ".claude/advisor/rulings.md": template + "One more line.\n",
            ".claude/advisor/carry-forward.md": template,
            ".claude/advisor/plan.md": template,
            ".claude/advisor/decisions.md": (REPO / "templates/decisions.md").read_text(),
            ".claude/advisor/old/rulings.md": template,
            "rulings.md": template,
        }
        for name, text in cases.items():
            with self.subTest(name):
                path = self.new / name
                was = path.read_text() if path.exists() else None
                self.write(path, text)
                before = self.snapshot(self.here)
                self.assert_refused(self.pull(), "only on this machine", f"the file ./{name}")
                self.assertEqual(self.snapshot(self.here), before)
                path.unlink() if was is None else path.write_text(was)
        self.assert_moved(self.pull())

    def test_names_a_worktree_inside_the_project_that_is_only_here(self):
        """Its files and branches can all be there, so naming those would not be true."""
        self.assert_moved(self.pull())
        for name in ("fix", "logo-2"):
            self.git(self.new, "worktree", "add", "-q", "--detach", str(self.new / ".claude/worktrees" / name))
        before = self.snapshot(self.here)
        for work in ("none", "a new file"):
            with self.subTest(work):
                result = self.pull()
                shown = result.stderr.split(f"wf-pull: {self.new} has work that is only on this machine:\n")[1].split("\nNo project was changed.")[0].splitlines()
                self.assertEqual(sorted(shown), [f"  the worktree {self.new}/.claude/worktrees/{name}" for name in ("fix", "logo-2")])
                self.assertEqual(self.snapshot(self.here), before)
                self.write(self.new / ".claude/worktrees/fix/mine.txt", "mine\n")
                before = self.snapshot(self.here)

    def test_stops_when_the_repo_there_cannot_be_read(self):
        self.clone_here()
        self.write(self.new / "app.py", "print('here')\n")
        self.git(self.new, "commit", "-qam", "Only here")
        (self.repo / ".git/HEAD").write_text("broken\n")
        self.assert_refused(self.pull(), "other-mac")

    def test_a_file_whose_content_is_in_an_older_commit_there_is_no_work_of_its_own(self):
        self.clone_here()
        self.write(self.repo / "app.py", "print('newer')\n")
        self.git(self.repo, "commit", "-qam", "Newer")
        self.assert_moved(self.pull())
        self.assertEqual((self.here / "code/acme.before-pull/app.py").read_text(), "print('hi')\n")

    def test_stops_for_a_link_or_a_file_in_the_way(self):
        self.new.parent.mkdir()
        for make in (lambda: self.new.symlink_to(self.here), lambda: self.new.write_text("a file\n")):
            make()
            self.assert_refused(self.pull(), "is a link or a file")
            self.new.unlink()

    def test_a_kept_worktree_goes_on_with_its_kept_repo(self):
        self.assert_moved(self.pull())
        self.assert_moved(self.pull())
        kept, kept_build = self.here / "code/acme.before-pull", self.here / "code/acme-build-logo.before-pull"
        self.git(kept_build, "commit", "-qam", "In the kept one")
        self.assertEqual(self.git(kept, "log", "-1", "--format=%s", "logo"), "In the kept one")
        self.assertEqual(self.git(self.new, "log", "-1", "--format=%s", "logo"), "Logo")

    # A folder above the project is a link here

    def link_code_here(self):
        (self.here / "disk").mkdir()
        (self.here / "code").symlink_to(self.here / "disk")

    def test_finds_a_session_here_by_its_real_folder_and_through_a_link(self):
        self.link_code_here()
        for folder in ("disk", "code"):
            with self.subTest(folder):
                self.open_session(self.here, "evals-build", self.here / folder / "acme/src")
                self.assert_refused(self.pull(), "open on this machine", "evals-build")

    def assert_kept_worktree_has_its_kept_repo(self):
        kept, kept_build = self.here / "disk/acme.before-pull", self.here / "disk/acme-build-logo.before-pull"
        self.git(kept_build, "commit", "-q", "--allow-empty", "-m", "In the kept one")
        self.assertEqual(self.git(kept, "log", "-1", "--format=%s", "logo"), "In the kept one")
        self.assertEqual(self.git(self.here / "disk/acme", "log", "-1", "--format=%s", "logo"), "Logo")

    def test_a_worktree_of_an_earlier_pull_keeps_its_repo_when_code_is_a_link(self):
        self.link_code_here()
        for _ in range(2):
            self.assert_moved(self.pull())
        self.assert_kept_worktree_has_its_kept_repo()

    def test_a_worktree_that_git_made_here_keeps_its_repo_when_code_is_a_link(self):
        self.link_code_here()
        self.clone_here()
        self.git(self.new, "worktree", "add", "-q", str(self.new_build), "logo")
        self.assertIn("/disk/", (self.new_build / ".git").read_text())
        self.assert_moved(self.pull())
        self.assert_kept_worktree_has_its_kept_repo()

    # A stop while the folders change place

    def clone_with_worktree(self):
        """A repo and a worktree here, so that wf-pull renames four folders: two out of the way, and two in place."""
        self.clone_here()
        self.git(self.new, "worktree", "add", "-q", str(self.new_build), "logo")
        self.link(self.new_build / ".claude/advisor", self.new / ".claude/advisor")
        self.write(self.repo / ".git/info/exclude", "/.claude/advisor\n")
        self.link(self.build / "own", self.new / "app.py")
        self.link(self.new_build / "own", self.new / "app.py")

    def send(self, name, *moments, call="rename", before="pass"):
        """Send wf-pull this signal right after each of these calls that move something, counted from 1."""
        self.write(self.tmp / "hook/sitecustomize.py", SIGNALS.format(name=name, moments=moments, call=call, before=before))
        self.env["PYTHONPATH"] = str(self.tmp / "hook")

    def test_puts_everything_back_after_a_signal_in_the_middle(self):
        self.clone_with_worktree()
        before = self.snapshot(self.here / "code")
        cases = [("SIGINT", 1), ("SIGTERM", 2), ("SIGHUP", 3), ("SIGTERM", 4), ("SIGINT", 3, 4, 5)]
        for name, *moments in cases:
            with self.subTest(name, moments=moments):  # a second signal comes on the way back
                self.send(name, *moments)
                result = self.pull()
                self.assertEqual(result.returncode, 1)
                self.assertIn("the folders were put back as they were, since this went wrong: it was stopped", result.stderr)
                self.assertEqual(self.without_partials(self.here / "code"), before)
                self.assertFalse((self.here / ".config/pdlc/profiles.toml").exists())

    def test_puts_everything_back_when_the_window_is_closed(self):
        self.clone_with_worktree()
        before = self.snapshot(self.here / "code")
        self.send("SIGHUP", 3, before=CLOSED_WINDOW)
        self.assertNotEqual(self.pull().returncode, 0)
        self.assertEqual(self.without_partials(self.here / "code"), before)

    def test_goes_on_after_a_closed_window_when_nohup_started_it(self):
        self.hangup = signal.SIG_IGN
        self.send("SIGHUP", 1)
        self.assert_moved(self.pull())

    def test_reads_the_other_machine_before_the_first_folder_changes_place(self):
        self.clone_here()
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if os.path.exists("{self.new}.before-pull"):
    sys.exit("ssh: it runs while the folders are half done")
other = os.environ""", 1))
        self.assert_moved(self.pull())

    # A failure after the folders are in place

    def assert_half_done(self, result, *missing):
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("Start it with", result.stdout)
        self.assertIn(
            f"The project's folders are in place:\n  {self.new}\n  {self.new_build}\n"
            f"The ones that were here before are kept:\n  {self.new}.before-pull\n"
            f"Still missing: {', '.join(missing)}.\n", result.stderr
        )
        self.assertIn("Nothing protects the project on this machine until it is registered", result.stderr)
        self.assertIn("Run wf-pull again to finish it.", result.stderr)

    def test_says_what_is_true_when_the_project_cannot_be_registered(self):
        self.clone_here()
        lock = self.here / ".config/pdlc/profiles.toml.lock"
        lock.mkdir(parents=True)
        result = self.pull()
        self.assert_half_done(result, "the entry in the registry", "a run of wf-check")
        self.assertIn("cannot lock", result.stderr)
        self.assertNotIn("nothing was put in place", result.stderr)
        lock.rmdir()
        self.assert_moved(self.pull())
        self.assertTrue((self.new_profile / "workflow.toml").exists())
        self.assertIn(str(self.new_profile), (self.here / ".config/pdlc/profiles.toml").read_text())

    def test_says_what_is_true_after_a_signal_when_the_folders_are_in_place(self):
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            with self.subTest(name):
                shutil.rmtree(self.here / "code", ignore_errors=True)
                self.clone_here()
                self.send(name, 1, 2, call="replace")  # the first is the transcript
                result = self.pull()
                self.assert_half_done(result, "the profile", "the entry in the registry", "a run of wf-check")
                self.assertIn("wf-pull: it was stopped.", result.stderr)

    def test_does_not_say_that_nothing_protects_a_project_that_is_registered(self):
        self.assert_moved(self.pull())
        self.send("SIGTERM", 1, call="replace")
        result = self.pull()
        self.assertIn("Still missing: the profile", result.stderr)
        self.assertNotIn("Nothing protects", result.stderr)

    def test_says_that_nothing_protects_a_new_root_that_is_not_registered(self):
        self.assert_moved(self.pull())
        second = self.there / "code/acme-notes"
        self.write(second / "a.txt", "a\n")
        self.register(self.there, (self.profile, self.repo, second))
        lock = self.here / ".config/pdlc/profiles.toml.lock"
        lock.unlink()
        lock.mkdir()
        result = self.pull()
        self.assertIn("Still missing: the entry in the registry", result.stderr)
        self.assertIn("Nothing protects the project on this machine until it is registered", result.stderr)

    def test_a_closed_output_does_not_leave_the_project_half_done(self):
        self.clone_here()  # so that it has a kept folder to name before the last steps
        self.send("SIGWINCH", 1, before=CLOSED_WINDOW)  # a signal that does nothing
        self.pull()
        self.assertIn(str(self.new_profile), (self.here / ".config/pdlc/profiles.toml").read_text())

    def test_changes_nothing_here_when_the_files_beside_the_conversation_cannot_be_fetched(self):
        self.assert_moved(self.pull())
        self.write(self.repo / "new.txt", "new\n")
        self.write(self.transcript.with_suffix("") / "tool-results/two.txt", "another result\n")
        before = self.snapshot(self.here)
        tool = self.tmp / "tools/rsync"
        tool.unlink()
        tool.write_text(f"#!/bin/sh\ncase \"$*\" in *{SESSION}/*) echo 'connection lost' >&2; exit 12;; esac\nexec {shutil.which('rsync')} \"$@\"\n")
        tool.chmod(0o755)
        self.assert_stopped_later(self.pull(), before, "rsync failed, and nothing was put in place: connection lost")

    # What changes here while it copies

    def test_looks_for_open_sessions_last(self):
        self.clone_here()
        self.write(self.repo / "app.py", "print('newer')\n")
        self.git(self.repo, "commit", "-qam", "Newer")
        before, running = self.snapshot(self.here / "code"), self.here / ".claude-addy/running.json"
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "cat-file --batch-check" in " ".join(args) and os.path.exists("{self.new}.wf-pull-partial/app.py"):
    open("{running}", "w").write('[{{"name": "acme-coordinator", "cwd": "/"}}]')
other = os.environ""", 1))
        self.assertIn("open on this machine", self.pull().stderr)
        self.assertTrue(running.exists())
        self.assertEqual(self.without_partials(self.here / "code"), before)

    def test_looks_again_for_everything_else_after_the_copy(self):
        other = self.here / ".config/pdlc/acme-old"
        self.make_profile(other, "acme")
        entry = f'[[profile]]\npath = "{other}"\nroots = ["{self.new}"]\n'
        sealed = '[[protected]]\nneedle = "acme-sealed"\nmessage = "ask"\n'
        self.write(self.here / "entry", entry)
        self.write(self.here / "wine", f'[[profile]]\npath = "{self.new_profile}"\nroots = ["{self.here}/code/wine"]\n')
        self.write(self.here / "sealed", sealed)
        cases = {
            "work of its own": (f"echo mine > {self.new}/mine.txt", "mine.txt"),
            "a registered root": (f"cp {self.here}/entry {self.here}/.config/pdlc/profiles.toml", "already belongs to another profile"),
            "the profile of another project": (
                f"mkdir -p {self.new_profile}; touch {self.new_profile}/workflow.toml; cp {self.here}/wine {self.here}/.config/pdlc/profiles.toml",
                "may be the profile of another project",
            ),
            "a protected folder": (f"mkdir -p {self.new_profile}; cp {self.here}/sealed {self.new_profile}/workflow.toml", "protects a folder"),
        }
        for name, (script, shown) in cases.items():
            with self.subTest(name):
                shutil.rmtree(self.here / "code", ignore_errors=True)
                shutil.rmtree(self.new_profile, ignore_errors=True)
                (self.here / ".config/pdlc/profiles.toml").unlink(missing_ok=True)
                self.clone_here()
                self.after_rsync(f'case "$*" in *.jsonl*) {script};; esac')
                result = self.pull()
                self.assertIn(shown, result.stderr)
                self.assertNotIn("othing was copied", result.stderr)
                self.assertIn(f"Copying {self.new}", result.stdout)
                self.assertFalse(Path(f"{self.new}.before-pull").exists())

    def test_says_what_is_true_when_the_last_look_for_sessions_fails(self):
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "agents --json" in " ".join(args) and os.path.exists("{self.new}.wf-pull-partial/app.py"):
    sys.exit("ssh: connection lost")
other = os.environ""", 1))
        before = self.snapshot(self.here / "code")
        result = self.pull()
        self.assertIn("cannot tell which sessions are open on other-mac, so nothing was put in place", result.stderr)
        self.assertIn("ssh: connection lost", result.stderr)
        self.assertEqual(self.without_partials(self.here / "code"), before)

    def test_puts_everything_back_when_git_does_not_work_in_the_copy(self):
        self.assert_moved(self.pull())
        far = self.tmp / "far"
        self.write(self.repo / "app.py", "print('newer')\n")
        self.git(self.repo, "commit", "-qam", "Newer")
        (self.repo / ".git/objects").rename(far)
        (self.repo / ".git/objects/pack").mkdir(parents=True)
        self.write(self.repo / ".git/objects/info/alternates", f"{self.there}/far\n")
        far.rename(self.there / "far")  # a repo that borrows from a folder which is not moved
        before = self.snapshot(self.here)
        self.assert_stopped_later(self.pull(), before, "put back as they were")
        self.assertEqual(self.git(self.new_build, "log", "-1", "--format=%s"), "Logo")

    def after_rsync(self, script):
        """Run a shell script after each copy, with the arguments of rsync."""
        tool = self.tmp / "tools/rsync"
        tool.unlink(missing_ok=True)
        tool.write_text(f'#!/bin/sh\n{shutil.which("rsync")} "$@" || exit\n[ "$ON_OTHER" ] || {{ {script}\n}}\n')
        tool.chmod(0o755)

    def test_stops_when_a_file_there_changes_during_the_copy(self):
        self.after_rsync(f'echo "# more" >> {self.repo}/app.py')
        result = self.pull()
        self.assertIn("changed while it was copied", result.stderr)
        self.assertFalse(self.new.exists())

    def test_stops_when_something_there_changes_after_it_was_copied(self):
        """The profile is copied first, then the repo, its worktree and the conversation."""
        newer = "11111111-19fa-41d2-8238-13269b9b3ca0"
        self.write(self.tmp / "newer", self.entry(newer, "2026-12-30T11:00:00-0700"))
        self.write(self.tmp / "again", self.entry(time="2026-12-30T11:00:00-0700"))
        begins = f"cp {self.transcript} {self.transcript.with_name(newer)}.jsonl; cat {self.tmp}/newer >> {self.log}"
        repo, tree, conversation = "*/code/acme/*", "*/acme-build-logo/*", f"*{SESSION}.jsonl*"
        cases = {
            "a note that git ignores": (tree, f"echo later >> {self.repo}/.claude/advisor/handoff.md", [self.repo, "  ./.claude/advisor/handoff.md"]),
            "a new note": (tree, f"echo later > {self.repo}/.claude/advisor/plan.md", [self.repo, "  ./.claude/advisor/plan.md"]),
            "a note that is gone": (tree, f"rm {self.repo}/.claude/advisor/rulings.md", [self.repo, "  ./.claude/advisor/rulings.md"]),
            "a file in the last folder": (conversation, f"echo later > {self.build}/plan.md", [self.build, "  ./plan.md"]),
            "a commit": (conversation, f"HOME={self.there} git -C {self.build} commit -q --allow-empty -m Later", [self.repo, "refs/heads/logo"]),
            "the profile": (repo, f"echo later >> {self.profile}/decisions.md", [self.profile, "  ./decisions.md"]),
            "the conversation": (conversation, f"echo later >> {self.transcript}", [f"conversation {SESSION} went on"]),
            "the conversation, opened again": (conversation, f"cat {self.tmp}/again >> {self.log}", [f"conversation {SESSION} went on"]),
            "a newer conversation": (repo, begins, [f"conversation {newer} is now the newest one"]),
            "a newer conversation, at the end": (conversation, begins, [f"conversation {newer} is now the newest one"]),
            "no conversation any more": (conversation, f"rm {self.log}", [f"conversation {SESSION} is gone"]),
        }
        self.clone_here()
        shutil.copytree(self.there, self.tmp / "saved", symlinks=True)
        before = self.files_here()
        for name, (after, script, shown) in cases.items():
            with self.subTest(name):
                self.after_rsync(f'case "$*" in {after}) {script};; esac')
                self.assert_changed_there(before, *shown)
            shutil.rmtree(self.there)
            shutil.copytree(self.tmp / "saved", self.there, symlinks=True)
        self.after_rsync(":")
        self.assert_moved(self.pull())  # the next run goes on from what was copied

    def after_the_profile(self, script):
        """Run a shell script there after the first copy, when the list of folders has been read and the repo is still to come."""
        self.after_rsync(f'case "$*" in *{self.profile}/*) export HOME={self.there}; {script};; esac')

    def test_stops_when_a_worktree_begins_there_during_the_copy(self):
        inside, outside = self.there / "code/acme-job", self.tmp / "scratch"
        self.clone_here()
        before = self.files_here()
        for tree in (inside, outside):
            with self.subTest(tree.name):
                self.after_the_profile(f"git -C {self.repo} worktree add -q -b {tree.name} {tree}; echo later > {tree}/new.txt")
                result = self.assert_changed_there(before, f"  {tree}\n")
                self.assertEqual(result.stderr.count(f"  {tree}\n"), 1)
                self.assertNotIn(f"  {self.repo}\n", result.stderr)
        self.after_rsync(":")
        result = self.pull()
        self.assert_moved(result)
        self.assertEqual((self.here / "code/acme-job/new.txt").read_text(), "later\n")
        self.assertIn(f"Not copied: the worktree {outside}", result.stdout)

    def test_stops_when_a_saved_run_begins_there_during_the_copy(self):
        """Its .venv is left out until wf-pull knows that it is another repo. One in a .venv is not copied, and has to be named."""
        run, tool = self.repo / "runs/late", self.repo / ".venv/src/tool"
        self.save_run(self.repo / "runs/one")
        self.git(self.repo / ".venv", "init", "-q", "old")
        self.clone_here()
        before = self.files_here()
        for repo in (run, tool):
            with self.subTest(repo.name):
                self.after_the_profile(f"git init -q {repo}; mkdir {repo}/.venv; echo later > {repo}/.venv/x")
                result = self.assert_changed_there(before, f"  {repo}\n")
                self.assertEqual(result.stderr.count(f"{self.repo}/"), 1)  # the repos that it knew are not named
        self.after_rsync(":")
        result = self.pull()
        self.assert_moved(result)
        self.assertEqual(self.snapshot(self.new / "runs/late"), self.snapshot(run))
        self.assertEqual((self.new / "runs/late/.venv/x").read_text(), "later\n")
        self.assertRegex(result.stdout, f"(?s)Not copied, since they are in such a folder.*{tool}\n")

    def test_stops_when_one_begins_in_any_folder_of_the_project_there(self):
        archive = self.there / "code/archive"
        self.git(self.there, "clone", "-q", str(self.repo), str(archive))
        self.register(self.there, (self.profile, archive))  # the product repo is no root
        before = self.files_here()
        for folder in (self.repo, archive):
            tree, run = self.there / f"code/{folder.name}-job", folder / "runs/late"
            for new, script in ((tree, f"git -C {folder} worktree add -q -b job {tree}"), (run, f"git init -q {run}")):
                with self.subTest(new.relative_to(self.there)):
                    self.after_the_profile(script)
                    self.assert_changed_there(before, f"  {new}\n")

    def test_stops_when_a_first_conversation_begins_there_during_the_copy(self):
        self.log.rename(self.tmp / "log")
        before = self.files_here()
        self.after_rsync(f'case "$*" in */code/acme/*) cp {self.tmp}/log {self.log};; esac')
        self.assert_changed_there(before, f"conversation {SESSION} is now the newest one")

    def test_a_note_that_changes_there_during_a_second_pull_is_not_called_work_of_this_machine(self):
        """The note here is the old one then, and its owner must not be told to copy it over the new one."""
        self.assert_moved(self.pull())
        before = self.files_here()
        self.after_rsync(f'case "$*" in */acme-build-logo/*) echo later >> {self.repo}/.claude/advisor/handoff.md;; esac')
        result = self.assert_changed_there(before, self.repo, "  ./.claude/advisor/handoff.md")
        self.assertNotIn("only on this machine", result.stderr)

    def files_here(self):
        return {name: content for name, content in self.without_partials(self.here).items() if content is not None}

    def assert_changed_there(self, before, *shown):
        result = self.pull()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        for text in (*shown, "other-mac", "so nothing was put in place. Run wf-pull again.", "What was copied so far"):
            self.assertIn(str(text), result.stderr)
        self.assertEqual(self.files_here(), before)
        return result

    def test_stops_when_a_file_beside_the_conversation_changes_after_all_is_copied(self):
        """The script of status() runs after the last copy."""
        beside = self.transcript.with_suffix("")
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "status --porcelain" in " ".join(args):
    open("{beside}/tool-results/one.txt", "a").write("later")
other = os.environ""", 1))
        self.assert_changed_there(self.files_here(), beside, "  ./tool-results/one.txt")

    def test_changes_nothing_when_it_cannot_read_everything_there_again(self):
        ssh, copied = self.tmp / "tools/ssh", self.tmp / "copied"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "status --porcelain" in " ".join(args) and os.path.exists("{self.new}.wf-pull-partial"):
    open("{copied}", "w")
if "cksum {{}} +" in " ".join(args) and os.path.exists("{copied}"):
    sys.exit("ssh: connection lost")
other = os.environ""", 1))
        before = self.files_here()
        self.assertIn("a command on other-mac failed: ssh: connection lost", self.pull().stderr)
        self.assertEqual(self.files_here(), before)

    def test_looks_for_open_sessions_after_it_has_read_everything_there_again(self):
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "session-start.log" in " ".join(args) and os.path.exists("{self.new}.wf-pull-partial/app.py"):
    open("{self.there}/.claude-addy/running.json", "w").write('[{{"name": "acme-coordinator", "cwd": "/"}}]')
other = os.environ""", 1))
        self.assertIn("still open on other-mac", self.pull().stderr)
        self.assertFalse(self.new.exists())

    def test_puts_everything_back_when_git_shows_other_changes_in_the_copy(self):
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(self.repo / ".venv/tree"))  # in a folder that is left out
        self.clone_here()
        before = self.snapshot(self.here / "code")
        result = self.pull()
        for text in ("put back as they were", "git shows other changes", f"{SESSION}.jsonl.wf-pull-partial"):
            self.assertIn(text, result.stderr)
        self.assertEqual(self.without_partials(self.here / "code"), before)

    def test_stops_when_git_cannot_tell_what_has_changed_there(self):
        self.after_rsync(f'case "$*" in *.jsonl*) echo broken > {self.repo}/.git/index;; esac')
        result = self.pull()
        self.assertIn("a command on other-mac failed", result.stderr)
        self.assertFalse(self.new.exists())

    def test_a_signal_during_the_copy_stops_it(self):
        for name in ("INT", "TERM", "HUP"):
            with self.subTest(name):
                self.after_rsync(f"kill -{name} $PPID")
                result = self.pull()
                self.assertEqual(result.returncode, 1)
                self.assertIn("wf-pull: stopped\nWhat was copied so far", result.stderr)
                self.assertFalse(self.new.exists())

    # Git settings that make git write in the repo there

    def test_does_not_refresh_the_index_there(self):
        os.utime(self.repo / "app.py", (1, 1))  # the same content with another time, which a plain git status notes
        self.assert_moved(self.pull())

    def test_starts_no_file_monitor_there(self):
        monitor = self.there / "monitor"
        self.write(monitor, f"#!/bin/sh\necho ran >> {self.there}/monitor.log\n")
        monitor.chmod(0o755)
        self.git(self.repo, "config", "core.fsmonitor", str(monitor))
        self.clone_here()
        self.assert_moved(self.pull())
        self.assertFalse((self.there / "monitor.log").exists())

    def test_fetches_nothing_into_a_partial_clone_there(self):
        self.write(self.repo / "app.py", "print('newer')\n")
        self.git(self.repo, "commit", "-qam", "Newer")
        self.git(self.repo, "worktree", "remove", "--force", str(self.build))
        whole = self.there / "code/whole"
        self.repo.rename(whole)
        self.git(whole, "config", "uploadpack.allowFilter", "true")
        self.git(whole, "clone", "-q", "--filter=blob:none", f"file://{whole}", str(self.repo))
        subprocess.run(["git", "clone", "-q", str(whole), str(self.new)], check=True, env=self.env)
        self.git(self.new, "reset", "-q", "--hard", "HEAD~1")
        self.assert_refused(self.pull(), "only on this machine", "app.py")  # the old content is not in the repo there
        self.git(self.new, "reset", "-q", "--hard", "origin/main")
        self.assert_moved(self.pull())

    def test_a_git_folder_in_the_environment_changes_nothing(self):
        self.clone_here()
        self.assert_moved(self.pull(GIT_DIR=str(self.tmp / "nowhere"), GIT_WORK_TREE=str(self.tmp)))

    def test_a_link_whose_old_target_is_in_a_commit_there_is_no_work_of_its_own(self):
        for target in ("one", "two"):
            (self.repo / "link").unlink(missing_ok=True)
            (self.repo / "link").symlink_to(target)
            self.git(self.repo, "add", "link")
            self.git(self.repo, "commit", "-qm", target)
            if target == "one":
                self.clone_here()
        self.assert_moved(self.pull())
        self.assertEqual(os.readlink(self.new / "link"), "two")

    def test_refuses_one_folder_that_is_named_twice(self):
        alias = self.there / "code/alias"
        alias.symlink_to(self.repo)
        self.register(self.there, (self.profile, self.repo, alias))
        self.assert_refused(self.pull(), "are one folder on other-mac")

    def test_a_second_pull_does_not_log_the_conversation_twice(self):
        for _ in range(2):
            self.assert_moved(self.pull())
        log = self.here / ".claude-addy/plugins/data/pdlc-pdlc-local/session-start.log"
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_other_ignore_rules_on_this_machine_do_not_stop_it(self):
        self.write(self.there / ".config/git/ignore", "**/.claude/settings.local.json\n")
        self.write(self.repo / ".claude/settings.local.json", "{}\n")
        self.assert_moved(self.pull())

    def test_copies_a_folder_that_tools_make_when_git_holds_it(self):
        self.write(self.repo / "node_modules/keep.js", "keep\n")
        self.git(self.repo, "add", "node_modules")
        self.git(self.repo, "commit", "-qm", "Keep")
        self.assert_moved(self.pull())
        self.assertEqual((self.new / "node_modules/keep.js").read_text(), "keep\n")

    def test_a_copy_with_the_same_size_and_time_but_other_content_is_repaired(self):
        partial = self.here / "code/acme.wf-pull-partial/app.py"
        self.write(partial, "print('HI')\n")
        found = (self.repo / "app.py").stat()
        os.utime(partial, ns=(found.st_atime_ns, found.st_mtime_ns))
        self.assert_moved(self.pull())
        self.assertEqual((self.new / "app.py").read_text(), "print('hi')\n")

    def test_stops_for_a_plain_folder_with_other_files(self):
        self.write(self.new / "mine.txt", "mine\n")
        self.assert_refused(self.pull(), "only on this machine", "mine.txt")

    def test_replaces_a_profile_and_keeps_the_old_one(self):
        self.write(self.new_profile / "workflow.toml", f'product_repo = "{self.new}"\n')
        self.write(self.new_profile / "extra.md", "mine\n")
        result = self.pull()
        self.assert_moved(result)
        self.assertIn('session_prefix = "acme"', (self.new_profile / "workflow.toml").read_text())
        kept = self.new_profile.with_name("acme.before-pull")
        self.assertEqual((kept / "workflow.toml").read_text(), f'product_repo = "{self.new}"\n')
        self.assertTrue((self.new_profile / "extra.md").exists())
        self.assertIn(str(kept), result.stdout)

    def test_keeps_a_file_in_a_profile_subfolder_that_it_replaces(self):
        self.write(self.profile / "notes/a.md", "there\n")
        self.assert_moved(self.pull())
        self.write(self.new_profile / "notes/a.md", "edited here\n")
        self.assert_moved(self.pull())
        self.assertEqual((self.new_profile / "notes/a.md").read_text(), "there\n")
        self.assertEqual((self.new_profile.with_name("acme.before-pull") / "notes/a.md").read_text(), "edited here\n")

    def test_never_writes_through_a_link_in_the_profile(self):
        shared = self.here / "dotfiles/notes"
        self.write(shared / "a.md", "mine\n")
        self.write(self.new_profile / "workflow.toml", f'product_repo = "{self.new}"\n')
        self.write(self.profile / "notes/a.md", "there\n")
        self.write(self.profile / "notes/deep/b.md", "there\n")
        for folder, target in (("notes", shared), ("notes/deep", shared)):
            with self.subTest(folder):
                self.link(self.new_profile / folder, target)
                before = self.without_partials(self.here)
                self.assert_stopped_later(self.pull(), before, f"{self.new_profile}/{folder} is a link")
                (self.new_profile / folder).unlink()

    def test_stops_when_a_file_and_a_folder_in_the_profile_have_one_name(self):
        self.write(self.new_profile / "workflow.toml", f'product_repo = "{self.new}"\n')
        for here, there in (("notes", "notes/a.md"), ("notes/a.md", "notes")):
            with self.subTest(here):
                self.write(self.profile / there, "there\n")
                self.write(self.new_profile / here, "here\n")
                before = self.without_partials(self.here)
                result = self.pull()
                for profile in (self.profile, self.new_profile):
                    (profile / "notes").rename(self.tmp / f"{profile.parents[2].name}-{here.count('/')}")
                self.assertIn(f"{self.new_profile}/notes is a ", result.stderr)
                self.assertIn("no project was changed", result.stderr)
                self.assertNotIn("Copying", result.stdout)
                self.assertEqual(before.keys() - self.without_partials(self.here).keys(), {n for n in before if "/notes" in n})

    def test_stops_when_the_place_of_the_profile_is_not_a_folder(self):
        self.new_profile.parent.mkdir(parents=True)
        for name, make in (("a file", lambda: self.new_profile.write_text("mine\n")), ("a link", lambda: self.new_profile.symlink_to("gone"))):
            with self.subTest(name):
                make()
                before = self.without_partials(self.here)
                result = self.pull()
                self.assert_stopped_later(result, before, f"{self.new_profile} is not a folder", "no project was changed")
                self.assertNotIn("Copying", result.stdout)
                self.new_profile.unlink()

    def test_refuses_a_folder_that_holds_a_registered_profile(self):
        self.clone_here()
        held = self.new / "profiles/recipes"
        self.write(held / "workflow.toml", 'session_prefix = "recipes"\n')
        self.register(self.here, (held, self.here / "code/recipes"))
        self.assert_refused(self.pull(), "a profile that is registered on this machine")

    # Other projects in the registry of this machine

    def assert_registry_stops_it(self, *shown):
        """It stops before it copies anything, also with --dry-run, and changes nothing."""
        before = self.snapshot(self.here)
        for args in ((), ("acme", "--from", "other-mac", "--dry-run")):
            with self.subTest(args=args):
                self.assert_refused(self.pull(*args), *map(str, shown))
                self.assertEqual(self.snapshot(self.here), before)

    def make_profile(self, folder, prefix):
        self.write(folder / "workflow.toml", f'session_prefix = "{prefix}"\n')
        self.write(folder / "workflow-rules.md", f"Rules of {prefix}\n")

    def test_never_replaces_the_profile_of_another_project(self):
        self.make_profile(self.new_profile, "wine")
        self.register(self.here, (self.new_profile, self.here / "code/acme", self.here / "code/wine"))
        self.assert_registry_stops_it(self.new_profile, self.here / "code/wine")

    def test_never_replaces_the_profile_of_another_project_that_is_registered_through_a_link(self):
        self.make_profile(self.new_profile, "wine")
        self.link(self.here / "profiles", self.here / ".config/pdlc")
        self.register(self.here, (self.here / "profiles/acme", self.here / "code/wine"))
        self.assert_registry_stops_it(self.new_profile, self.here / "code/wine")

    def test_a_second_pull_can_bring_a_new_root_and_lose_an_old_one(self):
        self.link_code_here()  # so the registry here can name the roots in two ways
        old, new = self.there / "code/acme-old", self.there / "code/acme-new"
        for root in (old, new):
            self.write(root / "a.txt", "a\n")
        self.register(self.there, (self.profile, self.repo, old))
        self.assert_moved(self.pull())
        self.register(self.here, (self.new_profile, self.new, self.here / "code/acme-old"))
        shutil.rmtree(old)  # its root is still in the registry there
        self.register(self.there, (self.profile, self.repo, old, new))
        self.assert_moved(self.pull())
        registry = (self.here / ".config/pdlc/profiles.toml").read_text()
        self.assertIn(f'roots = ["{self.here}/disk/acme", "{self.here}/disk/acme-new"]', registry)

    def test_stops_when_a_root_belongs_to_another_profile_here(self):
        second = self.there / "code/acme-notes"
        self.write(second / "a.txt", "a\n")
        self.register(self.there, (self.profile, self.repo, second))
        other = self.here / ".config/pdlc/acme-old"
        self.make_profile(other, "acme")
        self.link(self.here / "linked", self.here / "code")
        for root in ("code/acme", "code/acme-notes", "linked/acme-notes"):
            with self.subTest(root):
                self.register(self.here, (other, self.here / "code/wine", self.here / root))
                self.assert_registry_stops_it(other, self.here / root.replace("linked", "code"))

    def test_a_profile_for_a_folder_above_or_inside_the_root_does_not_stop_it(self):
        for name in ("above", "inside"):
            self.make_profile(self.here / ".config/pdlc" / name, name)
        self.register(self.here, *(
            (self.here / ".config/pdlc" / name, root) for name, root in (("above", self.here / "code"), ("inside", self.new / "runs"))
        ))
        self.assert_moved(self.pull())

    def test_registers_every_root(self):
        second = self.there / "code/acme-notes"
        self.write(second / "a.txt", "a\n")
        self.register(self.there, (self.profile, self.repo, second))
        self.assert_moved(self.pull())
        registry = (self.here / ".config/pdlc/profiles.toml").read_text()
        self.assertIn(f'path = "{self.new_profile}"\nroots = ["{self.new}", "{self.here}/code/acme-notes"]', registry)

    def test_a_linked_rules_file_never_changes_what_it_points_to(self):
        (self.profile / "workflow-rules.md").unlink()
        (self.profile / "workflow-rules.md").symlink_to("../shared.md")
        shared = self.here / ".config/pdlc/shared.md"
        self.write(shared, f"{self.there}/code\n")
        self.assertIn("is a link", self.pull().stderr)
        self.assertEqual(shared.read_text(), f"{self.there}/code\n")

    def test_never_drops_a_protected_folder(self):
        self.write(self.new_profile / "workflow.toml", '[[protected]]\nneedle = "acme-sealed"\nmessage = "ask"\n')
        result = self.pull()
        self.assert_refused(result, "protects a folder")
        self.assertFalse(list(self.here.rglob("*wf-pull-partial*")))
        self.assertNotIn("acme-sealed", result.stdout + result.stderr)

    def protect(self, profile, needle):
        with (profile / "workflow.toml").open("a") as out:
            out.write(f'[[protected]]\nneedle = "{needle}"\nmessage = "ask"\n')

    def test_never_drops_a_protected_folder_when_the_other_profile_has_another_one(self):
        self.protect(self.profile, "acme-vault")
        self.write(self.new_profile / "workflow.toml", "")
        self.protect(self.new_profile, "acme-sealed")
        result = self.pull()
        self.assert_refused(result, "protects a folder")
        self.assertNotIn("acme-sealed", result.stdout + result.stderr)

    def test_says_which_deny_rules_to_add_for_a_protected_folder(self):
        self.protect(self.profile, "acme-sealed")
        result = self.pull()
        self.assert_moved(result)
        self.assertIn("Read deny rule", result.stdout)
        self.assertNotIn("kept folder", result.stdout)

    def test_says_that_a_kept_folder_may_hold_a_protected_one(self):
        kept = "a kept folder may hold a copy of it"
        self.clone_here()
        result = self.pull()
        self.assert_moved(result)
        self.assertNotIn(kept, result.stdout)
        self.protect(self.profile, "acme-sealed")
        self.write(self.repo / "acme-sealed/x.txt", "sealed\n")
        for _ in range(2):
            result = self.pull()
        self.assert_moved(result)
        self.assertTrue((self.here / "code/acme.before-pull-3/acme-sealed").exists())
        self.assertRegex(result.stdout, f"(?s){kept}.*Read deny rule names the old place.*step 4.*plain terminal:\n  {self.new}.before-pull-3\n")
        self.assertLess(result.stdout.index(kept), result.stdout.index("Not copied"))
        self.assertNotIn("acme-sealed", result.stdout.split("wf-check found")[0])  # wf-check names what it tried

    def test_a_second_pull_after_work_here_does_not_lose_the_conversation(self):
        self.assert_moved(self.pull())
        moved = self.here / ".claude-addy/projects" / self.encoded(self.new) / f"{SESSION}.jsonl"
        with moved.open("a") as out:
            out.write('{"said": "more, here"}\n')
        self.assert_moved(self.pull())
        self.assertIn("more, here", moved.read_text())
        with self.transcript.open("a") as out:
            out.write('{"said": "more, there"}\n')
        before = self.snapshot(self.here)
        self.assert_stopped_later(self.pull(), {n: v for n, v in before.items()}, "went on in both places")
        self.assertIn("more, here", moved.read_text())
        logged = (self.here / ".claude-addy/plugins/data/pdlc-pdlc-local/session-start.log").read_text().splitlines()
        self.assertEqual(len(logged), 1)

    def test_keeps_a_file_beside_the_conversation_that_it_replaces(self):
        self.assert_moved(self.pull())
        moved = self.here / ".claude-addy/projects" / self.encoded(self.new)
        results = moved / SESSION / "tool-results"
        self.write(results / "one.txt", "a result from here\n")
        self.write(results / "mine.txt", "only here\n")
        result = self.pull()
        self.assert_moved(result)
        self.assertEqual((results / "one.txt").read_text(), "a long result\n")
        self.assertEqual((results / "one.txt.before-pull").read_text(), "a result from here\n")
        self.assertIn(f"Kept the file that was here as {results}/one.txt.before-pull.", result.stdout)
        self.assertEqual((results / "mine.txt").read_text(), "only here\n")
        self.assertFalse(list(self.here.rglob("*wf-pull-partial*")))

    def test_the_files_of_a_longer_conversation_here_stay(self):
        self.assert_moved(self.pull())
        moved = self.here / ".claude-addy/projects" / self.encoded(self.new)
        with (moved / f"{SESSION}.jsonl").open("a") as out:
            out.write('{"said": "more, here"}\n')
        results = moved / SESSION / "tool-results"
        self.write(results / "one.txt", "a result from here\n")
        self.write(self.transcript.with_suffix("") / "tool-results/two.txt", "only there\n")
        self.assert_moved(self.pull())
        self.assertEqual({path.name: path.read_text() for path in results.iterdir()}, {"one.txt": "a result from here\n", "two.txt": "only there\n"})

    # Refusing

    def test_stops_while_a_session_is_open_there_and_gives_the_message_to_paste(self):
        cases = {"by name": ("acme-advisor", self.there), "by folder": ("evals-build", self.build / "src")}
        for case, (name, cwd) in cases.items():
            for config in (".claude", ".claude-addy"):
                with self.subTest(case, config=config):
                    self.open_session(self.there, name, cwd, config)
                    self.assert_refused(self.pull(), name, "Prepare for the transfer", str(self.new), "handoff.md")
                    (self.there / config / "running.json").unlink()

    def test_finds_a_session_in_a_worktree_outside_the_home_folder_there(self):
        scratch = self.tmp / "scratch"
        self.git(self.repo, "worktree", "add", "-q", "-b", "fix", str(scratch))
        self.open_session(self.there, "fix-login", scratch)
        self.assert_refused(self.pull(), "still open on other-mac", f"fix-login, in {scratch}")

    def test_finds_a_session_there_in_a_folder_that_is_reached_through_a_link(self):
        disk, archive = self.there / "disk/archive", self.there / "code/archive"
        self.write(disk / "a.txt", "a\n")
        self.link(archive, disk)
        self.link(self.there / "shortcut", disk)
        self.register(self.there, (self.profile, self.repo, archive))
        for cwd in (disk, archive, self.there / "shortcut", disk / "deleted", archive / "deleted"):
            with self.subTest(cwd=cwd.relative_to(self.there)):
                self.open_session(self.there, "logo-notes", cwd)
                self.assert_refused(self.pull(), "still open on other-mac", f"logo-notes, in {cwd}")
        self.open_session(self.there, "logo-notes", self.there / "disk/archive-2")
        self.assert_moved(self.pull())

    def test_a_session_of_another_project_does_not_stop_it(self):
        self.open_session(self.there, "acmeville-advisor", self.there / "code/acme-other")
        self.assert_moved(self.pull())

    def test_works_from_a_role_s_shell(self):
        self.assert_moved(self.pull(CLAUDE_CODE_DISABLE_AGENT_VIEW="1"))

    def test_stops_when_a_session_opens_during_the_copy(self):
        for home, shown in ((self.there, "still open on other-mac"), (self.here, "open on this machine")):
            with self.subTest(shown):
                running = home / ".claude-addy/running.json"
                opened = json.dumps([{"name": "acme-coordinator", "cwd": "/"}])
                tool = self.tmp / "tools/rsync"
                tool.unlink()
                tool.write_text(f"#!/bin/sh\n[ -n \"$ON_OTHER\" ] || echo '{opened}' > {running}\nexec {shutil.which('rsync')} \"$@\"\n")
                tool.chmod(0o755)
                result = self.pull()
                self.assertIn(shown, result.stderr)
                self.assertFalse(self.new.exists())
                running.unlink()

    def move_kit(self, home, folder):
        """Keep the files of the kit addy in another folder of one computer."""
        (home / folder).parent.mkdir(parents=True, exist_ok=True)
        (home / ".claude-addy").rename(home / folder)
        self.write(home / "kits.conf", f"main .claude\naddy {folder}\n")

    def test_finds_a_session_in_the_folder_each_computer_has_for_the_kit(self):
        self.move_kit(self.there, ".kits/addy")
        self.move_kit(self.here, "kits/my-addy")
        for home, folder in ((self.there, ".kits/addy"), (self.here, "kits/my-addy")):
            with self.subTest(folder):
                self.open_session(home, "acme-coordinator", self.repo, folder)
                self.assert_refused(self.pull(), "acme-coordinator")
                (home / folder / "running.json").unlink()

    def test_finds_a_session_under_a_kit_that_is_not_the_projects(self):
        for home in (self.here, self.there):
            with self.subTest(home.name):
                self.write(home / "kits.conf", "main .claude\naddy .claude-addy\nother .kits/other\n")
                (home / ".kits/other/projects").mkdir(parents=True)
                self.open_session(home, "acme-advisor", self.repo, ".kits/other")
                self.assert_refused(self.pull(), "acme-advisor")
                (home / ".kits/other/running.json").unlink()

    def test_finds_a_session_in_a_config_folder_that_is_no_kit(self):
        for home in (self.here, self.there):
            with self.subTest(home.name):
                (home / ".claude-old/projects").mkdir(parents=True)
                self.open_session(home, "acme-advisor", self.repo, ".claude-old")
                self.assert_refused(self.pull(), "acme-advisor")
                shutil.rmtree(home / ".claude-old")

    def test_finds_the_conversation_in_the_folder_the_kit_has_there(self):
        self.move_kit(self.there, ".kits/addy")
        self.log = self.there / ".kits/addy/plugins/data/pdlc-pdlc-local/session-start.log"
        self.assert_moved(self.pull())
        moved = self.here / ".claude-addy/projects" / self.encoded(self.new)
        self.assertEqual((moved / f"{SESSION}.jsonl").read_text(), '{"said": "hello"}\n')
        self.assertEqual((moved / SESSION / "tool-results/one.txt").read_text(), "a long result\n")

    # A newer conversation under another kit there

    DRY_RUN = ("acme", "--from", "other-mac", "--dry-run")

    def under_another_kit(self, *older, kit="main", session=NEWER, day="2026-12-31", done="Nothing was closed or moved."):
        """The whole message, with UTC as the time zone. `older` is what it says of the project's own kit, and the first way to go on."""
        found, way = older or (
            f"the conversation of acme-coordinator logged in {self.repo} on 2026-12-30 at 17:00",
            "To go on with the older one, start it there once more, so that it is the newest. Then quit it with /exit:\n  wf-start acme --resume\n",
        )
        return (
            "wf-pull: the coordinator's newest conversation on other-mac is not under addy, the project's own kit. "
            f"Only you can say which one to go on with. {done}\n"
            f"  under {kit}: the conversation of acme-coordinator logged in {self.repo} on {day} at 17:00\n"
            f"  under addy: {found}\n"
            "Choose one of these ways. For each, first quit the coordinator on other-mac with /exit if it is open, and run the command there.\n"
            f"{way}"
            f'To go on with the newer one under {kit}, set kit = "{kit}" in {self.profile}/workflow.toml there.\n'
            "To go on with a copy of the newer one under addy, run this. It sends the whole conversation to the Claude account of addy. "
            "Then quit it with /exit:\n"
            f"  env CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude-kit move addy {session} --agent pdlc:coordinator --effort high "
            "--system-prompt-snapshot off -n acme-coordinator 'Run your restart procedure.'\n"
            "Then run wf-pull again.\n"
        )

    NONE = ("no conversation was found", "To start a fresh one, run this. Then quit it with /exit:\n  wf-start acme\n")

    def assert_names_both(self, message):
        """With and without --dry-run, and in each order of the kits: this message, and nothing else."""
        kits = (self.there / "kits.conf").read_text().splitlines()
        for order in (kits, kits[::-1]):
            self.write(self.there / "kits.conf", "\n".join(order) + "\n")
            for args in ((), self.DRY_RUN):
                with self.subTest(order=order, args=args):
                    before = self.snapshot(self.here)
                    result = self.pull(*args, TZ="UTC")
                    self.assert_refused(result)
                    self.assertEqual((result.stdout, result.stderr), ("", message))
                    self.assertEqual(self.snapshot(self.here), before)

    def test_stops_when_the_newest_conversation_is_under_another_kit(self):
        self.converse()
        self.assert_names_both(self.under_another_kit())

    def test_stops_when_only_another_kit_has_a_conversation(self):
        self.converse()
        self.log.unlink()
        self.assert_names_both(self.under_another_kit(*self.NONE))

    def test_a_conversation_under_another_kit_comes_before_the_message_to_paste(self):
        self.converse()
        self.open_session(self.there, "acme-coordinator", self.repo, ".claude")
        self.assert_names_both(self.under_another_kit())

    def test_names_the_newest_of_two_other_kits(self):
        third = "22222222-19fa-41d2-8238-13269b9b3ca0"
        self.write(self.there / "kits.conf", "main .claude\naddy .claude-addy\nthird .kits/third\n")
        self.converse()
        self.converse(third, "2027-01-01T10:00:00-0700", ".kits/third")
        self.assert_names_both(self.under_another_kit(kit="third", session=third, day="2027-01-01"))

    def test_quotes_the_commands_for_the_shell(self):
        workflow = self.profile / "workflow.toml"
        workflow.write_text(workflow.read_text().replace('"acme"', '"my acme"'))
        self.converse(session_title="my acme-coordinator")
        stderr = self.pull("my acme", "--from", "other-mac").stderr
        self.assertIn("\n  wf-start 'my acme' --resume\n", stderr)
        self.assertIn(" -n 'my acme-coordinator' 'Run your", stderr)

    def assert_moves_as_today(self, today, *kits):
        """In each order of the kits, what a dry run prints is the same as with no other conversation there."""
        kits = kits or ("main .claude", "addy .claude-addy")
        for order in (kits, kits[::-1]):
            self.write(self.there / "kits.conf", "\n".join(order) + "\n")
            with self.subTest(order=order):
                result = self.pull(*self.DRY_RUN)
                self.assertEqual((result.returncode, result.stdout, result.stderr), today)
                self.assertTrue(self.other_is_the_same)

    def dry_run(self):
        result = self.pull(*self.DRY_RUN)
        self.assertIn("the conversation of acme-coordinator", result.stdout)
        return result.returncode, result.stdout, result.stderr

    def assert_moves_the_one_of_the_project(self):
        self.assert_moved(self.pull())
        self.assertEqual([path.name for path in self.here.rglob("*.jsonl")], [f"{SESSION}.jsonl"])

    def test_moves_an_older_conversation_that_was_resumed_there_again(self):
        with self.log.open("a") as log:
            log.write(self.entry(time="2027-01-01T09:00:00-0700", source="resume"))
        today = self.dry_run()
        self.converse()
        self.assert_moves_as_today(today)
        self.assert_moves_the_one_of_the_project()

    def test_of_two_conversations_with_one_time_the_one_of_the_projects_kit_wins(self):
        today = self.dry_run()
        self.converse(time="2026-12-30T17:00:00+0000")
        self.assert_moves_as_today(today)

    def test_what_does_not_count_under_another_kit(self):
        today = self.dry_run()
        self.converse().unlink()
        self.converse("22222222-19fa-41d2-8238-13269b9b3ca0", agent_type="pdlc:advisor")
        self.converse("33333333-19fa-41d2-8238-13269b9b3ca0", session_title="wine-coordinator")
        self.assert_moves_as_today(today)
        self.assert_moves_the_one_of_the_project()

    def test_two_kits_with_one_folder_count_as_one(self):
        today = self.dry_run()
        (self.there / ".claude-link").symlink_to(self.there / ".claude-addy")
        self.assert_moves_as_today(today, "again .claude-addy", "addy .claude-addy", "link .claude-link")

    def test_a_start_that_is_logged_while_it_looks_is_not_under_another_kit(self):
        """It reads the log of the project's own kit once in each look."""
        self.write(self.tmp / "again", self.entry(time="2026-12-31T10:00:00-0700", source="compact"))
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "session-start.log" in " ".join(args):
    args.append("; cat {self.tmp}/again >> {self.log}")
other = os.environ""", 1))
        result = self.pull(*self.DRY_RUN, TZ="UTC")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("on 2026-12-31 at 17:00", result.stdout)

    def test_a_kit_there_that_cannot_be_read_does_not_stop_the_move(self):
        """Its log has no read access while a command runs there, and gets it back, since `pull` reads every file too."""
        today = self.dry_run()
        self.converse()
        log = self.there / ".claude/plugins/data/pdlc-pdlc-local/session-start.log"
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "session-start.log" in " ".join(args):
    args = [args[0], "chmod 0 {log};", *args[1:], "; said=$?; chmod 600 {log}; exit $said"]
other = os.environ""", 1))
        self.assert_moves_as_today(today, "main .claude", "addy .claude-addy", "gone .kits/gone")
        self.assert_moves_the_one_of_the_project()

    def test_a_lost_connection_while_it_looks_under_another_kit_stops_it(self):
        ssh = self.tmp / "tools/ssh"
        ssh.write_text(ssh.read_text().replace("other = os.environ", f"""if "session-start.log" in " ".join(args) and " ".join(args).endswith("{self.there}/.claude"):
    sys.exit("ssh: connection lost")
other = os.environ""", 1))
        self.assert_refused(self.pull(), "a command on other-mac failed: ssh: connection lost")

    def begins_later(self, change):
        """A shell command that puts in place there what `change` writes under the kit main."""
        saved, kit = self.tmp / "later", self.there / ".claude"
        shutil.copytree(kit, self.tmp / "before", symlinks=True)
        change()
        kit.rename(saved)
        (self.tmp / "before").rename(kit)
        return f"cp -R {saved}/. {kit}"

    def test_stops_when_a_newer_one_begins_under_another_kit_during_the_copy(self):
        begins = self.begins_later(self.converse)
        before = self.files_here()
        self.after_rsync(f'case "$*" in *{SESSION}.jsonl*) {begins};; esac')
        result = self.pull(TZ="UTC")
        self.assertEqual(result.returncode, 1)
        self.assertIn(self.under_another_kit() + "What was copied so far is here", result.stderr)
        self.assertIn(f"Copying {self.new}\n", result.stdout)
        self.assertEqual(self.files_here(), before)

    def test_stops_when_it_cannot_tell_where_the_kits_are_there(self):
        kits = self.there / "kits.conf"
        cases = {
            "fails": (kits.unlink, ["`claude-kit kits` failed on other-mac", "there is no kits.conf"]),
            "no such kit": (lambda: kits.write_text("main .claude\n"), ["no kit called addy on other-mac", "main"]),
            "no such folder": (lambda: kits.write_text("main .claude\naddy .kits/addy\n"), [f"{self.there}/.kits/addy on other-mac", "no such folder"]),
        }
        for name, (change, shown) in cases.items():
            with self.subTest(name):
                change()
                before = self.snapshot(self.here)
                self.assert_refused(self.pull(), *shown)
                self.assertEqual(self.snapshot(self.here), before)

    def hide_kit_tool_there(self):
        """The other computer has no claude-kit on the PATH that ssh gives a command."""
        ssh, tool = self.tmp / "tools/ssh", self.tmp / "tools-here/claude-kit"
        tool.parent.mkdir()
        (self.tmp / "tools/claude-kit").rename(tool)
        self.env["PATH"] = f"{tool.parent}:{self.env['PATH']}"
        ssh.write_text(ssh.read_text().replace("os.chdir(other)", f"env['PATH'] = env['PATH'].removeprefix('{tool.parent}:')\nos.chdir(other)"))
        return tool

    def test_says_where_it_looked_when_claude_kit_is_not_found_there(self):
        self.hide_kit_tool_there()
        self.assert_refused(self.pull(), "cannot find claude-kit on other-mac", "~/bin", "~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")

    def test_finds_claude_kit_in_the_bin_folders_there(self):
        tool = self.hide_kit_tool_there()
        for folder in ("bin", ".local/bin"):
            with self.subTest(folder):
                (self.there / folder).mkdir(parents=True)
                shutil.copy2(tool, self.there / folder)
                self.assert_moved(self.pull())
                shutil.rmtree(self.there / folder)

    def test_a_background_session_with_no_process_is_not_open_unless_it_is_working(self):
        entry = {"name": "acme-coordinator", "cwd": str(self.repo), "kind": "background"}
        for changes, moves in (({"state": "blocked", "pid": 7}, False), ({"state": "working"}, False), ({"state": "blocked"}, True)):
            with self.subTest(changes):
                self.write(self.there / ".claude-addy/running.json", json.dumps([{**entry, **changes}]))
                result = self.pull()
                self.assert_moved(result) if moves else self.assert_refused(result, "still open on other-mac")

    def test_stops_while_a_session_is_open_here(self):
        self.open_session(self.here, "acme-coordinator", self.new)
        self.assert_refused(self.pull(), "acme-coordinator", "on this machine")

    def test_stops_when_it_cannot_tell_what_is_open(self):
        self.assert_refused(self.pull(FAKE_AGENTS_FAIL="1"), "cannot tell", "agents: fake failure")

    def test_refuses_the_folder_the_plugin_runs_from(self):
        plugin = self.new
        shutil.copytree(REPO / "bin", plugin / "bin")
        shutil.copytree(REPO / "lib", plugin / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        self.assert_refused(self.pull(plugin=plugin), "pdlc runs from")

    def test_refuses_the_task_list_through_a_link_too(self):
        (self.here / "disk").mkdir()
        (self.here / "code").symlink_to(self.here / "disk")
        self.write(self.here / ".config/pdlc/inbox.toml", f'kit = "main"\ntasks = "{self.here}/disk/acme"\n')
        self.assert_refused(self.pull(), "task list")

    def test_refuses_the_task_list_when_its_path_goes_through_a_link(self):
        self.link(self.here / "lists", self.here / "code")
        self.write(self.here / ".config/pdlc/inbox.toml", 'kit = "main"\ntasks = "~/lists/acme"\n')
        self.assert_refused(self.pull(), "task list")

    def test_refuses_the_folder_with_the_task_list(self):
        self.write(self.here / ".config/pdlc/inbox.toml", 'kit = "main"\ntasks = "~/code/acme"\n')
        self.assert_refused(self.pull(), "task list")

    def test_stops_when_both_are_the_same_computer(self):
        """As when someone runs it on the old computer by mistake, and that one can reach itself with ssh."""
        self.here = self.there
        self.env["HOME"] = str(self.there)
        for args in (["acme"], ["acme", "--dry-run"], ["no-such-project"]):
            with self.subTest(args):
                before = self.snapshot(self.there)
                self.assert_refused(self.pull(*args, "--from", "other-mac"), "other-mac is this machine", "Nothing was changed")
                self.assertEqual(self.snapshot(self.there), before)

    def test_text_that_a_shell_prints_there_does_not_make_it_the_same_computer(self):
        """As a startup file can, also an empty line. wf-pull cannot read what comes after it, so it says so in one line."""
        ssh = self.tmp / "tools/ssh"
        plain = ssh.read_text()
        before = self.snapshot(self.here)
        for text in ("Welcome to other-mac", "# yes", "", " ", "yes\nyes"):
            for args in ((), ("acme", "--from", "other-mac", "--dry-run")):
                with self.subTest(text, args=args):
                    ssh.write_text(plain.replace("other = os.environ", f"print({text!r}, flush=True)\nother = os.environ", 1))
                    result = self.pull(*args)
                    self.assert_refused(result)
                    self.assertRegex(result.stderr, r"\Awf-pull: other-mac prints text of its own .* Nothing was changed\. .*\n\Z")
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(self.snapshot(self.here), before)

    def test_a_signal_never_leaves_the_file_it_looked_for_behind(self):
        """The signal comes right before wf-pull deletes the file."""
        self.write(self.tmp / "hook/sitecustomize.py", """\
import os, signal, sys
def hook(event, args):
    if event == "os.remove" and ".wf-pull-" in str(args[0]):
        os.kill(os.getpid(), signal.SIGINT)
if sys.orig_argv[1].endswith("wf-pull"):
    sys.addaudithook(hook)
""")
        before = self.snapshot(self.here)
        result = self.pull(PYTHONPATH=str(self.tmp / "hook"))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "wf-pull: stopped\n"))
        self.assertEqual(self.snapshot(self.here), before)

    def test_stops_when_the_product_repo_is_outside_the_home_folder_and_is_no_root(self):
        """It is no worktree that can stay: the project cannot work without it."""
        vault = self.tmp / "vault/acme"
        self.git(self.there, "clone", "-q", str(self.repo), str(vault))
        workflow = self.profile / "workflow.toml"
        workflow.write_text(workflow.read_text().replace(f'product_repo = "{self.repo}"', f'product_repo = "{vault}"'))
        before = self.snapshot(self.here)
        for conversation in ("a conversation", "none"):
            for args in ((), ("acme", "--from", "other-mac", "--dry-run")):
                with self.subTest(conversation, args=args):
                    result = self.pull(*args)
                    self.assert_refused(result, f"{vault} on other-mac is outside the home folder there, so it has no place here")
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(self.snapshot(self.here), before)
            self.log.unlink(missing_ok=True)

    def test_refuses_what_it_cannot_move_safely(self):
        def workflow(old, new):
            path = self.profile / "workflow.toml"
            path.write_text(path.read_text().replace(old, new))

        cases = {
            "unknown project": (lambda: None, ["nope", "--from", "other-mac"], "Projects there: acme, private"),
            "unknown host": (lambda: None, ["acme", "--from", "nowhere"], "Could not resolve hostname nowhere"),
            "host with a command": (lambda: None, ["acme", "--from", "other-mac;ls"], "not the name of a machine"),
            "host like an option": (lambda: None, ["acme", "--from=-oProxyCommand=x"], "not the name of a machine"),
            "kit that is not here": (lambda: workflow('"addy"', '"other"'), [], "no kit called other"),
            "no state folder": (lambda: workflow('state_dir = ".claude/advisor"\n', ""), [], "workflow.toml has no state_dir yet"),
            "bad profile": (lambda: workflow('"addy"', '"addy"\nbogus = 1'), [], "unknown key 'bogus'"),
            "root outside home": (lambda: self.register(self.there, (self.profile, self.tmp / "acme")), [], "outside the home folder there, so it has no place"),
            "part of a repo": (lambda: self.register(self.there, (self.profile, self.repo, self.repo / ".claude")), [], "only a part of a git repo"),
            "profile inside the project": (lambda: self.register(self.there, (self.profile, self.repo, self.profile.parent)), [],
                                           "is inside a folder of the project"),
            "odd path": (lambda: self.register(self.there, (self.profile, self.there / "code/a b")), [], "takes only letters"),
            "no registry": (lambda: (self.there / ".config/pdlc/profiles.toml").unlink(), [], "no pdlc projects"),
        }
        shutil.copytree(self.profile.parent, self.tmp / "saved")
        for folder in (self.tmp / "acme", self.there / "code/a b"):
            folder.mkdir()
        for name, (change, args, shown) in cases.items():
            with self.subTest(name):
                shutil.rmtree(self.profile.parent)
                shutil.copytree(self.tmp / "saved", self.profile.parent)
                change()
                self.assert_refused(self.pull(*args), shown)
                self.assertFalse(self.new.parent.exists())

    def test_a_copy_that_was_cut_short_goes_on(self):
        partial = self.here / "code/acme.wf-pull-partial"
        self.write(partial / "app.py", "half\n")
        self.write(partial / "gone.txt", "no longer there\n")
        self.assert_moved(self.pull())
        self.assertEqual((self.new / "app.py").read_text(), "print('hi')\n")
        self.assertFalse((self.new / "gone.txt").exists())


if __name__ == "__main__":
    unittest.main()
