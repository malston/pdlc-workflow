"""Step 1 of docs/setup.md links the scripts into ~/bin. Its own command is run here, in a temp home folder.

Each script then runs through its link. It must still find the plugin's other
files, which lie beside the script and not beside the link.
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SETUP = (REPO / "docs" / "setup.md").read_text()
SCRIPTS = sorted(path.name for path in (REPO / "bin").iterdir() if path.is_file() and path.name[0] != ".")
FAKE_REX = f"""#!{sys.executable}
import sys
if sys.argv[1] == "session":
    print('{{"sessions": [{{"session_id": "s", "label": "build"}}]}}')
elif sys.argv[1] == "block":
    print('{{"blocks": [{{"block_id": "b", "flavor": "com.superlogical.terminal.shell"}}]}}')
else:
    print("the screen")
"""


def section(heading):
    return SETUP.split(f"\n## {heading}")[1].split("\n## ")[0]


class LinkCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.clone = self.home / "code" / "pdlc-workflow"
        for name in ("bin", "hooks", "lib", "templates"):
            shutil.copytree(REPO / name, self.clone / name, ignore=shutil.ignore_patterns("__pycache__"))
        programs = self.tmp / "programs"
        programs.mkdir()
        (programs / "rex").write_text(FAKE_REX)
        (programs / "rex").chmod(0o755)
        (programs / "python3").symlink_to(sys.executable)
        self.env = {
            "HOME": str(self.home), "PATH": f"{self.home}/bin:{programs}:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
            "PDLC_HOME": str(self.home / ".claude"), "PDLC_REGISTRY": str(self.home / "profiles.toml"),
        }

    def run_quietly(self, *command):
        """Run a command that must work and say nothing on stderr, and return its output."""
        result = subprocess.run(command, capture_output=True, text=True, env=self.env, cwd=self.home, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        return result.stdout

    def link(self):
        """Run the command from the guide, as its reader does, and return what ~/bin then holds."""
        (command,) = [block for block in re.findall(r"(?ms)^```sh\n(.*?)^```$", section("1. ")) if "ln -s" in block]
        self.assertEqual(len(command.splitlines()), 1)
        self.assertEqual(self.run_quietly("/bin/sh", "-c", command.replace("<pdlc>", "~/code/pdlc-workflow")), "")
        return {path.name: str(path.readlink()) if path.is_symlink() else path.read_text() for path in (self.home / "bin").iterdir()}

    def test_it_links_every_script_and_can_run_again(self):
        self.assertFalse((self.home / "bin").exists())
        links = {name: str(self.clone / "bin" / name) for name in SCRIPTS}
        self.assertEqual(self.link(), links)
        self.assertEqual(self.link(), links)
        (self.clone / "bin" / "wf-later").write_text("#!/bin/sh\necho later\n")
        (self.clone / "bin" / "wf-later").chmod(0o755)
        self.assertEqual(self.link(), {**links, "wf-later": str(self.clone / "bin" / "wf-later")})
        self.assertEqual(self.run_quietly("wf-later"), "later\n")

    def test_it_mends_a_link_to_an_old_clone_and_leaves_other_files_alone(self):
        (self.home / "bin").mkdir()
        (self.home / "bin" / "wf-start").symlink_to(self.tmp / "gone" / "wf-start")
        (self.home / "bin" / "mine").write_text("my own\n")
        found = self.link()
        self.assertEqual(found["wf-start"], str(self.clone / "bin" / "wf-start"))
        self.assertEqual(found["mine"], "my own\n")

    def test_every_script_works_through_its_link(self):
        self.link()
        (self.home / "agent.md").write_text("---\nname: author\n---\n")
        (self.home / "manifest.toml").write_text(f"source = {json.dumps(str(self.clone))}\nagent = \"agent.md\"\nwritable = [\"out.md\"]\n")
        # These reach the plugin's other files only in a real call. The rest load lib/ before they print their help.
        calls = {
            "wf-init": (["--install-guard"], f"installed {self.home}/.claude/hooks/pdlc/lib/pdlc_profile.py"),
            "wf-session": (["tail", "build"], "the screen\n"),
            "wf-stage": (["--manifest", "manifest.toml", "--out", "stage"], "staged "),
        }
        for name in SCRIPTS:
            with self.subTest(script=name):
                args, said = calls.get(name, (["--help"], f"usage: {name} "))
                self.assertIn(said, self.run_quietly(name, *args))


class SetupTextTest(unittest.TestCase):
    def test_no_command_after_the_link_runs_a_script_by_path(self):
        # A computer that has a shared settings.json and not much else may not have the links yet.
        sharing = section("Sharing settings between computers")
        by_path = r"[^\s`]*bin/wf-\w[\w-]*"
        self.assertEqual(set(re.findall(by_path, sharing)), {"<pdlc>/bin/wf-init", "<pdlc>/bin/wf-check"})
        self.assertEqual(re.findall(by_path, SETUP.replace(sharing, "")), [])
        self.assertNotIn("scripts by path", SETUP)

    def test_it_says_that_the_folder_must_be_on_path(self):
        self.assertIn("`~/bin` must be on your PATH", section("1. "))

    def test_upgrades_runs_the_link_command_again(self):
        self.assertIn("Run the link command from [step 1](#1-install-the-plugin-in-every-config-a-role-starts-under) again", section("Upgrades"))


if __name__ == "__main__":
    unittest.main()
