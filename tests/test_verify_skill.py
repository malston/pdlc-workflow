"""The verify skill's runner, run as a subprocess the way an agent runs it.

A full pass needs the real rex, beads and claude-kit, which CI has not got. So
these tests give the runner a PATH that holds git and nothing else, and check
what it does then: which parts still run, what it says about the others, and
what it leaves behind.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILL = Path(".claude/skills/verify")
RUNNER = SKILL / "verify.py"
NEEDS_REX = ("wf-start", "wf-session", "wf-inbox")
# Runs the parts that need git at most, so that a pass can be seen without the other programs.
SOME_PARTS = """
import runpy, sys
verify = runpy.run_path(sys.argv.pop(1))
verify["STEPS"][:] = [step for step in verify["STEPS"] if step.part in ("wf-init", "print_rules.py")]
sys.exit(verify["main"]())
"""
# Interrupts the runner at the moment it starts its first program, before it can note which one it is.
INTERRUPT_A_START = """
import os, runpy, signal, subprocess, sys
verify = runpy.run_path(sys.argv.pop(1))
class Popen(subprocess.Popen):
    def __init__(self, command, **options):
        super().__init__(["sleep", "60"] if options.get("start_new_session") else command, **options)
        if options.get("start_new_session"):
            print("started", self.pid, flush=True)
            os.kill(os.getpid(), signal.SIGINT)
subprocess.Popen = Popen
sys.exit(verify["main"]())
"""


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="v")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.path = self.tmp / "path"
        self.path.mkdir()
        (self.path / "git").symlink_to(shutil.which("git"))
        self.temp = self.tmp / "t"  # where the runner makes its folder
        self.temp.mkdir()
        self.env = {"PATH": str(self.path), "HOME": str(self.tmp / "home"), "TMPDIR": str(self.temp)}

    def verify(self, *args, repo=REPO, code=None):
        command = [sys.executable, *(["-c", code] if code else []), str(repo / RUNNER), *args]
        return subprocess.run(command, capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=120)

    def copy_repo(self):
        repo = self.tmp / "copy"
        for name in ("bin", "hooks", "lib", "templates", SKILL):
            shutil.copytree(REPO / name, repo / name, ignore=shutil.ignore_patterns("__pycache__"))
        return repo

    def break_part(self, repo, name, old, new):
        path = repo / name
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))

    def assert_nothing_left(self):
        self.assertEqual(list(self.temp.iterdir()), [])


class SkillFileTest(unittest.TestCase):
    def setUp(self):
        self.text = (REPO / SKILL / "SKILL.md").read_text(encoding="utf-8")

    def test_claude_can_start_it(self):
        front = re.match(r"---\n(.*?)\n---\n", self.text, re.S)[1]
        keys = dict(re.findall(r"^([\w-]+): *(.*)$", front, re.M))
        self.assertEqual(keys["name"], "verify")
        self.assertTrue(keys["description"])
        self.assertNotIn("disable-model-invocation", keys)

    def test_it_gives_the_command(self):
        self.assertIn(f"\npython3 {RUNNER}\n", self.text)

    def test_every_script_and_hook_is_run_or_named_as_not_covered(self):
        parts = {p.name for folder in ("bin", "hooks") for p in (REPO / folder).iterdir() if p.is_file() and p.name[0] != "."}
        self.assertIn("wf-start", parts)
        listed = subprocess.run([sys.executable, str(REPO / RUNNER), "--list"], capture_output=True, text=True, timeout=60)
        run = set(listed.stdout.split("\n"))
        not_covered = self.text.split("\n## Not covered\n")[1].split("\n## ")[0]
        for part in sorted(parts):
            with self.subTest(part=part):
                self.assertTrue(part in run or f"`{part}`" in not_covered, f"{part} is not in the verify skill")
                self.assertIn(f"`{part}`", self.text)


class ResultTest(VerifyTest):
    def test_a_missing_program_is_named_and_is_no_pass(self):
        result = self.verify()
        self.assertEqual((result.returncode, result.stderr), (2, ""), result.stdout)
        for part in NEEDS_REX:
            self.assertRegex(result.stdout, rf"(?m)^NOT RUN +{part}: .*\brex\b.* not on PATH")
        self.assertRegex(result.stdout, r"(?m)^NOT RUN +wf-check: claude-kit is not on PATH")
        self.assertRegex(result.stdout, r"(?m)^NOT RUN +wf-inbox: .*\bbeads\b")
        self.assertRegex(result.stdout, r"(?m)^INCOMPLETE: ")
        self.assertNotIn("PASSED", result.stdout)
        for part in ("wf-init", "wf-names", "wf-stage", "print_rules.py", "clean_room_guard.py"):
            self.assertRegex(result.stdout, rf"(?m)^ok +{re.escape(part)}$")

    def test_a_wrong_result_fails_and_shows_what_came(self):
        repo = self.copy_repo()
        self.break_part(repo, "bin/wf-stage", "already exists; pick another", "is there; pick another")
        result = self.verify(repo=repo)
        self.assertEqual((result.returncode, result.stderr), (1, ""), result.stdout)
        failure = result.stdout.split("FAILED   wf-stage\n")[1]
        self.assertRegex(failure, r"command: +wf-stage --manifest ")
        self.assertRegex(failure, r'expected: the text ".*already exists"\n')
        self.assertRegex(failure, r"got: +exit 1\n")
        self.assertIn("is there; pick another", failure)
        self.assertRegex(result.stdout, r"(?m)^FAILED: wf-stage$")
        self.assertNotIn("PASSED", result.stdout)

    def test_a_wrong_exit_code_fails(self):
        repo = self.copy_repo()
        self.break_part(repo, "hooks/print_rules.py", "    emit(output)\n    return 0\n", "    emit(output)\n    return 3\n")
        result = self.verify(repo=repo)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stdout, r"(?m)^FAILED   print_rules.py\n(?s:.*?)expected: exit 0\n(?s:.*?)got: +exit 3\n")

    def test_a_script_that_is_gone_fails(self):
        repo = self.copy_repo()
        (repo / "bin/wf-names").unlink()
        result = self.verify(repo=repo)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stdout, r"(?m)^FAILED: wf-names$")

    def test_what_builds_on_a_failed_part_is_not_run(self):
        repo = self.copy_repo()
        self.break_part(repo, "bin/wf-init", 'say(f"created {dest}")', 'say(f"made {dest}")')
        result = self.verify(repo=repo)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stdout, r"(?m)^NOT RUN +print_rules.py: wf-init did not pass")
        self.assertRegex(result.stdout, r"(?m)^FAILED: wf-init$")

    def test_verbose_shows_each_command_and_its_output(self):
        short, full = self.verify(), self.verify("--verbose")
        self.assertNotIn("wf-names: 1 file checked, no names found", short.stdout)
        self.assertIn("wf-names: 1 file checked, no names found", full.stdout)
        self.assertRegex(full.stdout, r"(?m)^\$ wf-init --install-guard$")


class RightCodeTest(VerifyTest):
    def git(self, repo, *args):
        clean = {**self.env, "GIT_CONFIG_NOSYSTEM": "1"}
        settings = ["-c", "user.name=Sam", "-c", "user.email=sam@example.com"]
        command = ["git", "-C", str(repo), *settings, *args]
        return subprocess.run(command, capture_output=True, text=True, env=clean, check=True, timeout=60).stdout.strip()

    def test_it_names_the_checkout_and_the_commit(self):
        repo = self.copy_repo()
        self.assertRegex(self.verify(repo=repo, code=SOME_PARTS).stdout, rf"(?m)^checkout {re.escape(str(repo))}\ncommit   not known")
        self.git(repo, "init", "-q")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "one")
        commit = self.git(repo, "rev-parse", "HEAD")
        self.assertRegex(self.verify(repo=repo, code=SOME_PARTS).stdout, rf"(?m)^commit   {commit}, no uncommitted changes$")
        (repo / "bin/new").write_text("x\n")
        self.assertRegex(self.verify(repo=repo, code=SOME_PARTS).stdout, rf"(?m)^commit   {commit}, with uncommitted changes$")

    def test_other_wf_commands_on_path_are_not_run(self):
        mark = self.tmp / "decoy-ran"
        for script in (REPO / "bin").iterdir():
            decoy = self.path / script.name
            decoy.write_text(f"#!/bin/sh\n: > {mark}\nexit 9\n")
            decoy.chmod(0o755)
        result = self.verify()
        self.assertRegex(result.stdout, r"(?m)^ok +wf-init$")
        self.assertRegex(result.stdout, r"(?m)^ok +wf-names$")
        self.assertFalse(mark.exists())


class NothingRealTest(VerifyTest):
    def snapshot(self, folder):
        found = {}
        for path in sorted(folder.rglob("*")):
            stat = path.stat()
            found[str(path)] = (stat.st_mode, stat.st_mtime_ns, path.read_bytes() if path.is_file() else None)
        return found

    def test_the_callers_folders_are_neither_read_nor_changed(self):
        decoy = self.tmp / "decoy"
        text = "decoyword = this is no valid file\n"
        for name in (".claude/settings.json", ".claude.json", ".claude/kits/kits.conf", ".config/pdlc/profiles.toml",
                     ".config/pdlc/inbox.toml", ".config/pdlc/forbidden-words.key", ".gitconfig"):
            path = decoy / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        before = self.snapshot(decoy)
        self.env |= {
            "HOME": str(decoy),
            "PDLC_HOME": str(decoy / ".claude"),
            "PDLC_REGISTRY": str(decoy / ".config/pdlc/profiles.toml"),
            "CLAUDE_CONFIG_DIR": str(decoy / ".claude"),
            "PDLC_FORBIDDEN_WORDS_KEY": "decoyword",
            "REX_SERVER": f"unix://{decoy}/rex.sock",
        }
        result = self.verify("--verbose")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertRegex(result.stdout, r"(?m)^ok +wf-init$")
        self.assertNotIn("decoy", result.stdout + result.stderr)
        self.assertEqual(self.snapshot(decoy), before)

    def test_the_checkout_is_not_changed(self):
        repo = self.copy_repo()
        before = self.snapshot(repo)
        self.verify(repo=repo)
        self.assertEqual(self.snapshot(repo), before)


class CleanupTest(VerifyTest):
    def test_nothing_is_left_after_a_pass(self):
        result = self.verify(code=SOME_PARTS)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        self.assertRegex(result.stdout, r"(?m)^PASSED: ")
        self.assert_nothing_left()

    def test_nothing_is_left_after_a_failure_or_an_incomplete_run(self):
        repo = self.copy_repo()
        self.assertEqual(self.verify(repo=repo).returncode, 2)
        self.assert_nothing_left()
        self.break_part(repo, "bin/wf-stage", "return 0\n", "return 4\n")
        self.assertEqual(self.verify(repo=repo).returncode, 1)
        self.assert_nothing_left()

    def test_nothing_is_left_after_an_interrupt(self):
        repo = self.copy_repo()
        # Hangs in the middle, with a child of its own, and says where.
        self.break_part(repo, "bin/wf-names", "def run():\n", "def run():\n"
                        "    import subprocess\n"
                        f"    open({str(self.tmp / 'pids')!r}, 'w').write(f'{{os.getpid()}} {{subprocess.Popen([\"sleep\", \"60\"]).pid}} ')\n"
                        "    subprocess.run(['sleep', '60'])\n")
        for number, name in ((signal.SIGINT, "Ctrl-C"), (signal.SIGTERM, "a kill")):
            with self.subTest(name=name):
                pids = self.tmp / "pids"
                process = subprocess.Popen([sys.executable, str(repo / RUNNER)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, env=self.env, cwd=self.tmp)
                try:
                    self.wait_until(lambda: pids.exists() and pids.read_text().endswith(" "))
                    self.assertEqual(len(list(self.temp.iterdir())), 1)
                    process.send_signal(number)
                    out, err = process.communicate(timeout=30)
                finally:
                    process.kill()
                self.assertEqual((process.returncode, err), (130, ""), out)
                self.assertIn("INTERRUPTED", out)
                self.assertNotIn("PASSED", out)
                self.assert_nothing_left()
                for pid in pids.read_text().split():
                    self.wait_until(lambda: self.is_gone(int(pid)))
                pids.unlink()

    def test_an_interrupt_while_a_program_starts_still_stops_it(self):
        result = self.verify(code=INTERRUPT_A_START)
        self.assertEqual((result.returncode, result.stderr), (130, ""), result.stdout)
        (pid,) = re.findall(r"^started (\d+)$", result.stdout, re.M)
        try:
            self.assertTrue(self.is_gone(int(pid)), "the program still runs")
        finally:
            if not self.is_gone(int(pid)):
                os.kill(int(pid), signal.SIGKILL)
        self.assert_nothing_left()

    def test_keep_leaves_a_folder_to_work_in_until_it_is_cleaned(self):
        result = self.verify("--keep")
        self.assertEqual(result.returncode, 2, result.stdout)
        (folder,) = self.temp.iterdir()
        self.assertIn(f"{folder}/run ", result.stdout)
        self.assertIn(f"{folder}/clean\n", result.stdout)
        self.assertIn("--dry-run", result.stdout.split("KEPT")[1])
        inside = subprocess.run([folder / "run", "sh", "-c", 'command -v wf-init; echo "$HOME $PDLC_REGISTRY"; wf-init --remove nosuch'],
                                capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "SECRET": "x"}, timeout=60)
        self.assertEqual((inside.returncode, inside.stderr), (0, ""))
        lines = inside.stdout.splitlines()
        self.assertEqual(lines[0], str(REPO / "bin/wf-init"))
        self.assertEqual(lines[1], f"{folder}/home {folder}/home/.config/pdlc/profiles.toml")
        self.assertIn("is not registered in", lines[2])
        subprocess.run([folder / "clean"], check=True, env={"PATH": "/usr/bin:/bin"}, timeout=60)
        self.assert_nothing_left()

    def wait_until(self, condition):
        end = time.monotonic() + 30
        while not condition():
            self.assertLess(time.monotonic(), end, "waited too long")
            time.sleep(0.05)

    def is_gone(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False


if __name__ == "__main__":
    unittest.main()
