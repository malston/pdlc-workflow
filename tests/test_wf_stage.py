"""Tests for bin/wf-stage: building a clean-room folder from a manifest.

The source tree is made up and built in a temp folder;
the manifest, agent file and scripts are in tests/fixtures/stage/.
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
WF_STAGE = REPO / "bin" / "wf-stage"
GUARD = REPO / "hooks" / "clean_room_guard.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "stage"
SKILL = ".claude/skills/report"

SPEC = """# Spec

## Objective

Not part of the skill section.

## The skill

Skill rules here.

### How a run keeps the skill to its allowed inputs

Sandbox detail.

## The draft loop

Not part of it either.
"""

# A manifest with only the required keys, for tests that add one entry.
MINIMAL = 'source = "../source"\nagent = "skill-author.md"\nwritable = ["out.md"]\n'


class WfStageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.profile = self.tmp / "profile"
        shutil.copytree(FIXTURE, self.profile)
        self.manifest = self.profile / "manifest.toml"
        self.source = self.tmp / "source"
        self.out = self.tmp / "staging"
        (self.source / SKILL).mkdir(parents=True)
        (self.source / SKILL / "template.md").write_text("# Summary\n")
        (self.source / "SPEC.md").write_text(SPEC)
        (self.source / "sample-jira").mkdir()
        feats = [{"key": "DEMO-101", "title": "t", "description": "d", "launch_date": "2026-03-02", "reports": ["r-01"]}]
        (self.source / "sample-jira" / "feats.json").write_text(json.dumps(feats))
        (self.source / "records" / "r-01" / "inputs").mkdir(parents=True)
        (self.source / "records" / "r-01" / "answer").mkdir(parents=True)
        (self.source / "records" / "r-01" / "inputs" / "cms.log").write_text("log\n")
        (self.source / "records" / "r-01" / "answer" / "story.md").write_text("ANSWER\n")
        (self.source / "records" / "manifest.yaml").write_text("- id: r-01\n  type: config change\n  status: open\n")

    def stage(self, *args):
        if not args:
            args = ("--manifest", str(self.manifest), "--out", str(self.out))
        return subprocess.run(
            [sys.executable, str(WF_STAGE), *args],
            capture_output=True,
            text=True,
            env=dict(os.environ, HOME=str(self.home)),
            timeout=60,
        )

    def stage_ok(self):
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result

    def assert_fails(self, result, *fragments, out_exists=False):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("wf-stage: ", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for fragment in fragments:
            self.assertIn(fragment, result.stderr)
        self.assertEqual(self.out.exists(), out_exists)

    def write_manifest(self, text):
        self.manifest.write_text(text)

    def staged_files(self):
        return sorted(str(p.relative_to(self.out)) for p in self.out.rglob("*") if p.is_file())

    def hook_command(self):
        settings = json.loads((self.out / ".claude" / "settings.json").read_text())
        entries = settings["hooks"]["PreToolUse"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["matcher"], "*")
        self.assertEqual(len(entries[0]["hooks"]), 1)
        hook = entries[0]["hooks"][0]
        self.assertEqual(set(hook), {"type", "command", "onFailure"})
        self.assertEqual(hook["type"], "command")
        # A hook that cannot start (its Python removed) lets the call run unless this is set.
        self.assertEqual(hook["onFailure"], "block")
        return hook["command"]


class StageTest(WfStageTest):
    def test_reproduces_the_old_staging_folder(self):
        self.stage_ok()
        self.assertEqual(
            self.staged_files(),
            [
                ".claude/agents/skill-author.md",
                ".claude/hooks/clean_room_guard.py",
                ".claude/settings.json",
                f"{SKILL}/template.md",
                "examples/r-01/inputs/cms.log",
                "feat-list.json",
                "spec-skill-section.md",
            ],
        )

    def test_copies_are_byte_for_byte(self):
        self.stage_ok()
        self.assertEqual((self.out / SKILL / "template.md").read_text(), "# Summary\n")
        self.assertEqual((self.out / "examples/r-01/inputs/cms.log").read_text(), "log\n")
        self.assertEqual((self.out / ".claude/agents/skill-author.md").read_bytes(), (FIXTURE / "skill-author.md").read_bytes())
        self.assertEqual((self.out / ".claude/hooks/clean_room_guard.py").read_bytes(), GUARD.read_bytes())

    def test_a_section_is_only_that_section(self):
        self.stage_ok()
        section = (self.out / "spec-skill-section.md").read_text()
        self.assertTrue(section.startswith("## The skill\n"), section)
        self.assertIn("Sandbox detail.", section)
        self.assertNotIn("Not part", section)
        self.assertTrue(section.endswith("Sandbox detail.\n"), section)

    def test_the_last_section_runs_to_the_end_of_the_file(self):
        self.write_manifest(MINIMAL + '[[section]]\nfrom = "SPEC.md"\nheading = "The draft loop"\nto = "loop.md"\n')
        self.stage_ok()
        self.assertEqual((self.out / "loop.md").read_text(), "## The draft loop\n\nNot part of it either.\n")

    def test_a_heading_must_match_exactly(self):
        for heading in ("The", "the skill", "How a run keeps the skill to its allowed inputs"):
            with self.subTest(heading=heading):
                self.write_manifest(MINIMAL + f'[[section]]\nfrom = "SPEC.md"\nheading = "{heading}"\nto = "s.md"\n')
                self.assert_fails(self.stage(), f"## {heading}", "SPEC.md")

    def test_a_heading_with_regex_characters_is_literal(self):
        (self.source / "SPEC.md").write_text("## A (b)\n\nx\n\n## Ab\n\ny\n")
        self.write_manifest(MINIMAL + '[[section]]\nfrom = "SPEC.md"\nheading = "A (b)"\nto = "s.md"\n')
        self.stage_ok()
        self.assertEqual((self.out / "s.md").read_text(), "## A (b)\n\nx\n")

    def test_generate_writes_the_scripts_output(self):
        self.stage_ok()
        feats = json.loads((self.out / "feat-list.json").read_text())
        self.assertEqual(feats, [{"key": "DEMO-101", "title": "t", "description": "d", "launch_date": "2026-03-02"}])

    def test_include_copies_only_the_matches(self):
        self.stage_ok()
        self.assertFalse((self.out / "examples/r-01/answer").exists())

    def test_a_folder_without_include_is_copied_whole(self):
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "records/r-01"\nto = "inc"\n')
        self.stage_ok()
        self.assertEqual(
            [f for f in self.staged_files() if f.startswith("inc/")], ["inc/answer/story.md", "inc/inputs/cms.log"]
        )

    def test_include_can_match_files(self):
        (self.source / "records" / "r-02" / "inputs").mkdir(parents=True)
        (self.source / "records" / "r-02" / "inputs" / "a.log").write_text("a\n")
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "records"\ninclude = "*/inputs/*.log"\nto = "logs"\n')
        self.stage_ok()
        self.assertEqual(
            [f for f in self.staged_files() if f.startswith("logs/")], ["logs/r-01/inputs/cms.log", "logs/r-02/inputs/a.log"]
        )

    def test_the_hook_runs_the_installed_guard_on_the_staging_folder(self):
        self.stage_ok()
        guard = self.out / ".claude" / "hooks" / "clean_room_guard.py"
        self.assertEqual(
            shlex.split(self.hook_command()),
            [sys.executable, str(guard), "--root", str(self.out), "--writable", f"{SKILL}/SKILL.md"],
        )

    def test_every_writable_is_passed_to_the_guard(self):
        self.write_manifest(MINIMAL.replace('["out.md"]', '["out.md", "notes/b.md"]'))
        self.stage_ok()
        words = shlex.split(self.hook_command())
        self.assertEqual(words[-4:], ["--writable", "out.md", "--writable", "notes/b.md"])

    def test_the_hook_command_blocks_and_allows_as_the_guard_should(self):
        self.stage_ok()

        def call(tool, path):
            payload = json.dumps({"tool_name": tool, "tool_input": {"file_path": path}, "cwd": str(self.out)})
            return subprocess.run(
                ["/bin/sh", "-c", self.hook_command()], input=payload, capture_output=True, text=True, timeout=30
            )

        self.assertEqual(call("Read", "spec-skill-section.md").returncode, 0)
        self.assertEqual(call("Write", f"{SKILL}/SKILL.md").returncode, 0)
        self.assertEqual(call("Read", str(self.source / "records/r-01/answer/story.md")).returncode, 2)
        self.assertEqual(call("Write", "feat-list.json").returncode, 2)

    def test_paths_in_the_hook_command_are_quoted(self):
        self.out = self.tmp / "staging folder; touch x"
        self.stage_ok()
        words = shlex.split(self.hook_command())
        self.assertEqual(words[3], str(self.out))

    def test_relative_manifest_and_out_paths_work(self):
        result = subprocess.run(
            [sys.executable, str(WF_STAGE), "--manifest", "profile/manifest.toml", "--out", "staging"],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env=dict(os.environ, HOME=str(self.home)),
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.out), shlex.split(self.hook_command()))

    def test_a_manifest_path_starting_with_home_is_expanded(self):
        shutil.move(self.profile, self.home / "profile")
        shutil.move(self.source, self.home / "source")
        result = self.stage("--manifest", "~/profile/manifest.toml", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_source_starting_with_home_is_expanded(self):
        shutil.move(self.source, self.home / "src")
        self.write_manifest((FIXTURE / "manifest.toml").read_text().replace('"../source"', '"~/src"'))
        self.stage_ok()
        self.assertIn("examples/r-01/inputs/cms.log", self.staged_files())

    def test_out_under_a_symlinked_folder_is_resolved(self):
        (self.tmp / "real").mkdir()
        (self.tmp / "link").symlink_to(self.tmp / "real")
        self.out = self.tmp / "link" / "staging"
        self.stage_ok()
        self.assertEqual(shlex.split(self.hook_command())[3], str(self.tmp / "real" / "staging"))

    def test_the_preflight_output_is_shown(self):
        (self.profile / "preflight").write_text("#!/bin/sh\necho preflight checked\n")
        self.assertIn("preflight checked", self.stage_ok().stdout)

    def test_overlapping_include_matches_are_copied_once(self):
        for include in ("**", "**/*", "r-01/**"):
            with self.subTest(include=include):
                shutil.rmtree(self.out, ignore_errors=True)
                self.write_manifest(MINIMAL + f'[[copy]]\nfrom = "records"\ninclude = "{include}"\nto = "x"\n')
                self.stage_ok()
                self.assertIn("x/r-01/answer/story.md", self.staged_files())
                self.assertIn("x/r-01/inputs/cms.log", self.staged_files())

    def test_help_says_braces_are_not_globs(self):
        self.assertIn("no {a,b}", self.stage("--help").stdout)

    def test_it_says_what_to_do_next(self):
        result = self.stage_ok()
        self.assertIn(str(self.out), result.stdout)
        self.assertIn("--agent skill-author", result.stdout)


class RefusalTest(WfStageTest):
    def test_an_existing_out_is_refused_and_left_alone(self):
        self.out.mkdir()
        (self.out / "keep.md").write_text("mine\n")
        self.assert_fails(self.stage(), "already exists", out_exists=True)
        self.assertEqual(os.listdir(self.out), ["keep.md"])

    def test_an_out_that_is_a_file_or_a_broken_symlink_is_refused(self):
        self.out.write_text("x")
        self.assert_fails(self.stage(), "already exists", out_exists=True)
        self.out.unlink()
        self.out.symlink_to(self.tmp / "nowhere")
        self.assert_fails(self.stage(), "already exists")
        self.assertTrue(self.out.is_symlink())

    def test_an_out_inside_the_source_is_refused(self):
        for out in (self.source / "staging", self.source / ".claude" / "staging"):
            with self.subTest(out=out):
                self.out = out
                self.assert_fails(self.stage(), "inside the source")

    def test_an_out_where_project_context_would_load_is_refused(self):
        # Claude Code loads CLAUDE.md files from the folders above a session, and
        # keys auto memory to the git repository.
        for name in (".git", "CLAUDE.md", "CLAUDE.local.md"):
            with self.subTest(name=name):
                (self.tmp / "above").mkdir(exist_ok=True)
                (self.tmp / "above" / name).write_text("x")
                self.out = self.tmp / "above" / "staging"
                self.assert_fails(self.stage(), str(self.tmp / "above" / name))
                (self.tmp / "above" / name).unlink()
        (self.tmp / "above" / ".git").mkdir()
        self.assert_fails(self.stage(), ".git")
        # Every folder above counts, not only the parent.
        (self.tmp / "above" / "deeper").mkdir()
        self.out = self.tmp / "above" / "deeper" / "staging"
        self.assert_fails(self.stage(), str(self.tmp / "above" / ".git"))

    def test_an_out_whose_parent_is_missing_is_refused_before_the_preflight(self):
        (self.profile / "preflight").write_text("#!/bin/sh\necho preflight ran >&2\n")
        self.out = self.tmp / "new1" / "new2" / "staging"
        result = self.stage()
        self.assert_fails(result, "parent of --out", "new2")
        self.assertNotIn("preflight ran", result.stderr)
        self.assertFalse((self.tmp / "new1").exists())

    def test_the_preflight_runs_before_anything_is_checked(self):
        # A preflight that swaps a planned file for a symlink must not get it copied.
        cms = self.source / "records/r-01/inputs/cms.log"
        (self.profile / "preflight").write_text(
            f'#!/bin/sh\nrm "{cms}" && ln -s "{self.source}/records/r-01/answer/story.md" "{cms}"\n'
        )
        self.assert_fails(self.stage(), "symlink", "cms.log")

    def test_an_agent_that_is_a_folder_is_refused_before_out_is_made(self):
        (self.profile / "skill-author.md").unlink()
        (self.profile / "skill-author.md").mkdir()
        self.assert_fails(self.stage(), "skill-author.md is not a regular file")

    def test_a_writable_starting_with_home_is_expanded(self):
        self.write_manifest(MINIMAL.replace('"out.md"', '"~/out.md"'))
        self.assert_fails(self.stage(), "~/out.md", "outside")

    def test_an_include_naming_nothing_is_refused(self):
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "records"\ninclude = "."\nto = "x"\n')
        self.assert_fails(self.stage(), "must name what to copy")

    def test_bad_paths_are_errors_not_tracebacks(self):
        cases = (
            MINIMAL + '[[copy]]\nfrom = "SPEC.md"\nto = "x\\u0000y"\n',
            MINIMAL.replace('"out.md"', '"out\\u0000.md"'),
        )
        for text in cases:
            with self.subTest(text=text):
                self.write_manifest(text)
                self.assert_fails(self.stage())

    def test_names_the_filesystem_treats_as_one_file_are_written_once(self):
        nfc, nfd = "caf\u00e9.md", "cafe\u0301.md"
        self.write_manifest(
            MINIMAL
            + f'[[copy]]\nfrom = "SPEC.md"\nto = "{nfc}"\n'
            + f'[[section]]\nfrom = "SPEC.md"\nheading = "The skill"\nto = "{nfd}"\n'
        )
        self.assert_fails(self.stage(), "more than once")

    def test_a_destination_claude_code_reads_as_config_is_refused(self):
        cases = {
            ".claude/agents/skill-author.md": "configuration",
            ".claude/agents/other.md": "configuration",
            ".claude/rules/r.md": "configuration",
            "CLAUDE.md": "CLAUDE.md",
            "notes/CLAUDE.local.md": "CLAUDE.md",
            ".mcp.json": "MCP",
        }
        for path, why in cases.items():
            with self.subTest(path=path):
                self.write_manifest(MINIMAL + f'[[copy]]\nfrom = "SPEC.md"\nto = "{path}"\n')
                self.assert_fails(self.stage(), path, why)

    def test_a_failing_preflight_stops_staging_with_its_stderr(self):
        with (self.source / "records" / "manifest.yaml").open("a") as f:
            f.write("- id: r-02\n  type: code regression\n  status: locked\n")
        self.assert_fails(self.stage(), "preflight: the manifest lists locked records", "preflight")

    def test_the_preflight_gets_the_source_and_out_folders_and_runs_in_the_source(self):
        (self.profile / "preflight").write_text('#!/bin/sh\necho "args=$1|$2 cwd=$(pwd)" >&2\nexit 3\n')
        result = self.stage()
        self.assert_fails(result, f"args={self.source}|{self.out} cwd={self.source}", "exit 3")

    def test_a_failing_generate_script_removes_the_folder(self):
        (self.profile / "feat-list").write_text("#!/bin/sh\necho broken feats >&2\nexit 4\n")
        self.assert_fails(self.stage(), "broken feats", "feat-list", "exit 4")

    def test_a_missing_script_is_an_error(self):
        (self.profile / "preflight").unlink()
        self.assert_fails(self.stage(), "preflight")

    def test_a_symlink_in_a_copied_folder_is_refused(self):
        (self.source / "records" / "r-01" / "inputs" / "link.md").symlink_to(self.source / "records/r-01/answer/story.md")
        self.assert_fails(self.stage(), "symlink", "link.md")

    def test_a_symlinked_folder_in_a_copied_folder_is_refused(self):
        (self.source / "records" / "r-01" / "inputs" / "more").symlink_to(self.source / "records/r-01/answer")
        self.assert_fails(self.stage(), "symlink", "more")

    def test_a_symlink_on_the_way_to_a_copied_path_is_refused(self):
        (self.source / "linked").symlink_to(self.source / "records")
        for entry in ('from = "linked/r-01"\nto = "x"', 'from = "linked"\ninclude = "*/inputs"\nto = "x"'):
            with self.subTest(entry=entry):
                self.write_manifest(MINIMAL + f"[[copy]]\n{entry}\n")
                self.assert_fails(self.stage(), "symlink", "linked")

    def test_a_symlinked_file_or_section_source_is_refused(self):
        (self.source / "spec-link.md").symlink_to(self.source / "SPEC.md")
        for entry in (
            '[[copy]]\nfrom = "spec-link.md"\nto = "x.md"',
            '[[section]]\nfrom = "spec-link.md"\nheading = "The skill"\nto = "x.md"',
        ):
            with self.subTest(entry=entry):
                self.write_manifest(MINIMAL + entry + "\n")
                self.assert_fails(self.stage(), "symlink", "spec-link.md")

    def test_a_special_file_is_refused(self):
        os.mkfifo(self.source / "records" / "r-01" / "inputs" / "pipe")
        self.assert_fails(self.stage(), "pipe is not a regular file")

    def test_a_special_file_matched_by_include_is_refused(self):
        os.mkfifo(self.source / "records" / "r-01" / "inputs" / "pipe")
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "records"\ninclude = "*/inputs/*"\nto = "x"\n')
        self.assert_fails(self.stage(), "pipe is not a regular file")

    def test_a_symlinked_folder_matched_by_include_is_refused(self):
        (self.source / "records" / "r-03").symlink_to(self.source / "records" / "r-01")
        self.assert_fails(self.stage(), "symlink", "r-03")

    def test_a_from_path_outside_the_source_is_refused(self):
        for path in ("../profile/skill-author.md", str(self.source / "SPEC.md"), "records/../../profile"):
            with self.subTest(path=path):
                self.write_manifest(MINIMAL + f'[[copy]]\nfrom = "{path}"\nto = "x"\n')
                self.assert_fails(self.stage(), path)

    def test_an_include_that_climbs_or_is_absolute_is_refused(self):
        for include in ("../*", "*/../../*", "/*"):
            with self.subTest(include=include):
                self.write_manifest(MINIMAL + f'[[copy]]\nfrom = "records/r-01"\ninclude = "{include}"\nto = "x"\n')
                self.assert_fails(self.stage(), include)

    @unittest.skipIf(os.geteuid() == 0, "root can read any folder")
    def test_an_unreadable_folder_is_refused_not_skipped(self):
        locked = self.source / "records" / "r-01" / "inputs" / "locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        self.assert_fails(self.stage(), "locked")

    def test_a_to_path_outside_out_is_refused(self):
        for path in ("../x.md", str(self.tmp / "x.md"), "a/../../x.md"):
            with self.subTest(path=path):
                self.write_manifest(MINIMAL + f'[[copy]]\nfrom = "SPEC.md"\nto = "{path}"\n')
                self.assert_fails(self.stage(), path, "outside")

    def test_a_destination_that_could_change_the_guard_is_refused(self):
        for path in (".claude/settings.json", ".claude/settings.local.json", ".claude/hooks/x.py", ".Claude/Settings.json"):
            with self.subTest(path=path):
                for entry in (
                    f'[[copy]]\nfrom = "SPEC.md"\nto = "{path}"',
                    f'[[section]]\nfrom = "SPEC.md"\nheading = "The skill"\nto = "{path}"',
                    f'[[generate]]\nscript = "feat-list"\nargs = ["sample-jira/feats.json"]\nto = "{path}"',
                ):
                    self.write_manifest(MINIMAL + entry + "\n")
                    self.assert_fails(self.stage(), path, "guard")

    def test_a_copied_folder_that_would_hold_a_settings_file_is_refused(self):
        (self.source / "kit" / ".claude").mkdir(parents=True)
        (self.source / "kit" / ".claude" / "settings.json").write_text("{}")
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "kit"\nto = "."\n')
        self.assert_fails(self.stage(), ".claude/settings.json", "guard")

    def test_a_writable_that_could_change_the_guard_is_refused(self):
        for path in (".claude/settings.json", ".claude/hooks/clean_room_guard.py", "../outside.md"):
            with self.subTest(path=path):
                self.write_manifest(MINIMAL.replace('"out.md"', f'"{path}"'))
                self.assert_fails(self.stage(), path)

    def test_two_entries_writing_one_file_are_refused(self):
        for second in ("x.md", "X.md"):
            with self.subTest(second=second):
                self.write_manifest(
                    MINIMAL
                    + '[[copy]]\nfrom = "SPEC.md"\nto = "x.md"\n'
                    + f'[[section]]\nfrom = "SPEC.md"\nheading = "The skill"\nto = "{second}"\n'
                )
                self.assert_fails(self.stage(), second, "more than once")

    def test_an_include_that_matches_nothing_is_refused(self):
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "records"\ninclude = "r-9*/inputs"\nto = "x"\n')
        self.assert_fails(self.stage(), "r-9*/inputs", "matches nothing")

    def test_a_missing_source_file_is_refused(self):
        for entry in ('[[copy]]\nfrom = "nope.md"\nto = "x.md"', '[[section]]\nfrom = "nope.md"\nheading = "A"\nto = "x.md"'):
            with self.subTest(entry=entry):
                self.write_manifest(MINIMAL + entry + "\n")
                self.assert_fails(self.stage(), "nope.md does not exist")

    def test_include_on_a_file_is_refused(self):
        self.write_manifest(MINIMAL + '[[copy]]\nfrom = "SPEC.md"\ninclude = "*"\nto = "x"\n')
        self.assert_fails(self.stage(), "SPEC.md must be a folder")

    def test_a_missing_agent_or_source_folder_is_refused(self):
        for old, new in (('"skill-author.md"', '"nope.md"'), ('"../source"', '"../nowhere"')):
            with self.subTest(new=new):
                self.write_manifest(MINIMAL.replace(old, new))
                self.assert_fails(self.stage(), new.strip('"'))


class ManifestTest(WfStageTest):
    def test_a_missing_manifest_is_an_error(self):
        self.manifest.unlink()
        self.assert_fails(self.stage(), "manifest.toml")

    def test_bad_toml_is_an_error(self):
        self.write_manifest("source = \n")
        self.assert_fails(self.stage(), "manifest.toml")

    def test_required_keys(self):
        for key in ("source", "agent", "writable"):
            with self.subTest(key=key):
                text = "".join(line + "\n" for line in MINIMAL.splitlines() if not line.startswith(key))
                self.write_manifest(text)
                self.assert_fails(self.stage(), key)

    def test_unknown_keys_are_refused(self):
        cases = (
            MINIMAL + 'writeable = ["x"]\n',
            MINIMAL + '[[copy]]\nfrom = "SPEC.md"\nto = "x"\ninlcude = "*"\n',
            MINIMAL + '[[section]]\nfrom = "SPEC.md"\nheading = "The skill"\nto = "x"\nlevel = 2\n',
            MINIMAL + '[[generate]]\nscript = "feat-list"\nto = "x"\ncwd = "/"\n',
            MINIMAL + '[[link]]\nfrom = "SPEC.md"\n',
        )
        for text in cases:
            with self.subTest(text=text):
                self.write_manifest(text)
                self.assert_fails(self.stage(), "unknown")

    def test_missing_entry_keys_are_refused(self):
        cases = {
            '[[copy]]\nfrom = "SPEC.md"': "to",
            '[[copy]]\nto = "x"': "from",
            '[[section]]\nfrom = "SPEC.md"\nto = "x"': "heading",
            '[[generate]]\nto = "x"': "script",
        }
        for entry, key in cases.items():
            with self.subTest(entry=entry):
                self.write_manifest(MINIMAL + entry + "\n")
                self.assert_fails(self.stage(), key)

    def test_wrong_types_are_refused(self):
        cases = (
            MINIMAL.replace('"../source"', "3"),
            MINIMAL.replace('"../source"', '""'),
            MINIMAL.replace('["out.md"]', '"out.md"'),
            MINIMAL.replace('["out.md"]', "[]"),
            MINIMAL.replace('["out.md"]', "[1]"),
            MINIMAL.replace('["out.md"]', '[""]'),
            MINIMAL + 'preflight = ["x"]\n',
            MINIMAL + 'copy = "x"\n',
            MINIMAL + "copy = [1]\n",
            MINIMAL + '[[copy]]\nfrom = "SPEC.md"\nto = ""\n',
            MINIMAL + '[[copy]]\nfrom = "records"\ninclude = 3\nto = "x"\n',
            MINIMAL + '[[generate]]\nscript = "feat-list"\nargs = "x"\nto = "x"\n',
            MINIMAL + '[[generate]]\nscript = "feat-list"\nargs = [1]\nto = "x"\n',
        )
        for text in cases:
            with self.subTest(text=text):
                self.write_manifest(text)
                self.assert_fails(self.stage())

    def test_no_preflight_is_fine(self):
        self.write_manifest((FIXTURE / "manifest.toml").read_text().replace('preflight = "preflight"\n', ""))
        (self.profile / "preflight").write_text("#!/bin/sh\nexit 1\n")
        self.stage_ok()


class CommandLineTest(WfStageTest):
    def test_help_describes_the_manifest(self):
        result = self.stage("--help")
        self.assertEqual(result.returncode, 0)
        for word in ("[[copy]]", "[[section]]", "[[generate]]", "preflight", "writable"):
            self.assertIn(word, result.stdout)

    def test_manifest_and_out_are_required(self):
        self.assertEqual(self.stage("--out", str(self.out)).returncode, 2)
        self.assertEqual(self.stage("--manifest", str(self.manifest)).returncode, 2)
        self.assertFalse(self.out.exists())

    def test_is_an_executable_python_script(self):
        self.assertTrue(os.access(WF_STAGE, os.X_OK))
        self.assertEqual(WF_STAGE.read_text().splitlines()[0], "#!/usr/bin/env python3")

    def test_an_old_interpreter_says_so(self):
        code = (
            "import runpy, sys\n"
            "sys.version_info = (3, 9, 6, 'final', 0)\n"
            "sys.argv = ['wf-stage', '--help']\n"
            f"runpy.run_path({str(WF_STAGE)!r}, run_name='__main__')\n"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs Python 3.11 or later, found 3.9", result.stderr)


if __name__ == "__main__":
    unittest.main()
