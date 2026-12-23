"""Tests for the plugin's generic agents in agents/.

Why: Claude Code loads agents/*.md as the coordinator, advisor and builder
system prompts. A frontmatter field plugin agents ignore would silently do
nothing, a project fact would leak one project's rules into every project, and
a dropped restart step would leave a session without its profile checks.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "agents"
ROLES = ("coordinator", "advisor", "builder")

# Frontmatter fields from code.claude.com/docs/en/sub-agents.md ("Frontmatter
# reference"), less the four that page says are ignored for plugin subagents:
# hooks, mcpServers, permissionMode and initialPrompt.
SUPPORTED_FIELDS = {
    "name", "description", "tools", "disallowedTools", "model", "maxTurns",
    "autoCompactWindow", "skills", "memory", "background", "omitClaudeMd",
    "effort", "isolation", "color", "experimental",
}

# Words that belong to one project's profile, never to the generic agents.
# Client and codename words are left to test_forbidden_words.py, which checks
# every tracked file and must be the only place that knows them.
PROJECT_WORDS = (
    "ruff", "uv run", "pytest", "~/code/", "SKILL.md", "template.md",
)


def read(role):
    return (AGENTS / f"{role}.md").read_text(encoding="utf-8")


def section(body, heading):
    """The text under a top-level "# heading", up to the next one."""
    start = body.index(f"\n# {heading}\n")
    end = body.find("\n# ", start + 1)
    return body[start:] if end == -1 else body[start:end]


RESTART_HEADING = {
    "coordinator": "Restart procedure",
    "advisor": "Restart procedure",
    "builder": "Before you write code",
}


def split(text):
    """Return (frontmatter fields, body) for a file that starts with ---."""
    lines = text.split("\n")
    if lines[0] != "---":
        raise ValueError("no frontmatter: the file must start with a --- line")
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep or not key or key != key.strip():
            raise ValueError(f"frontmatter line is not 'key: value': {line!r}")
        fields[key] = value.strip()
    return fields, "\n".join(lines[end + 1:])


class FrontmatterTest(unittest.TestCase):
    def test_each_agent_has_name_and_description(self):
        for role in ROLES:
            with self.subTest(role=role):
                fields, body = split(read(role))
                self.assertEqual(fields.get("name"), role)
                self.assertTrue(fields.get("description"))
                self.assertTrue(body.strip())

    def test_uses_only_fields_plugin_agents_support(self):
        for role in ROLES:
            with self.subTest(role=role):
                fields, _ = split(read(role))
                self.assertEqual(set(fields) - SUPPORTED_FIELDS, set())

    def test_only_the_builder_lacks_the_agent_tool(self):
        for role in ROLES:
            with self.subTest(role=role):
                fields, _ = split(read(role))
                tools = {t.strip() for t in fields["tools"].split(",")}
                self.assertIn("Bash", tools)
                if role == "builder":
                    # Task is the Agent tool's old name and still works as an
                    # alias (sub-agents page), so refuse both, bare or Name(...).
                    for tool in tools:
                        self.assertNotRegex(tool, r"^(Agent|Task)\b")
                else:
                    self.assertIn("Agent", tools)

    def test_model_and_effort_take_documented_values(self):
        # Values from the sub-agents page: model is an alias, a full model id
        # or inherit; effort is one of five levels.
        for role in ROLES:
            with self.subTest(role=role):
                fields, _ = split(read(role))
                model = fields["model"]
                self.assertTrue(
                    model in {"sonnet", "opus", "haiku", "fable", "inherit"}
                    or model.startswith("claude-"),
                    model,
                )
                self.assertIn(fields["effort"], {"low", "medium", "high", "xhigh", "max"})

    def test_split_rejects_a_file_without_frontmatter(self):
        with self.assertRaises(ValueError):
            split("# no frontmatter\n")

    def test_split_rejects_a_line_that_is_not_key_value(self):
        with self.assertRaises(ValueError):
            split("---\nname: builder\njust words\n---\nbody\n")


class RestartTest(unittest.TestCase):
    def test_each_restart_procedure_runs_wf_check_and_reads_the_rules(self):
        for role in ROLES:
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("wf-check", section(body, RESTART_HEADING[role]))
                self.assertIn("pdlc: project rules from", body)
                self.assertIn("workflow-rules.md", body)
                self.assertIn("workflow.toml", body)

    def test_each_registry_fallback_covers_worktrees(self):
        for role in ROLES:
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("find the profile in the registry", body)
                self.assertIn("$PDLC_REGISTRY", body)
                self.assertIn("git rev-parse --path-format=absolute --git-common-dir", body)

    def test_the_coordinator_waits_for_the_owner_after_a_restart(self):
        _, body = split(read("coordinator"))
        self.assertIn(
            "Wait for the owner before you send anything to any session.",
            section(body, "Restart procedure"),
        )

    def test_the_coordinator_writes_the_plugin_commit_into_the_handoff(self):
        _, body = split(read("coordinator"))
        self.assertIn("git -C ${CLAUDE_PLUGIN_ROOT} rev-parse --short HEAD", body)
        self.assertIn("handoff.md", body)


class SetupTest(unittest.TestCase):
    """The user guide promises both of these, so the coordinator must be told to do them."""

    def test_the_coordinator_offers_to_set_up_a_project_with_no_profile(self):
        _, body = split(read("coordinator"))
        restart = section(body, "Restart procedure")
        self.assertIn("If no profile covers this folder, tell the owner and offer to set the project up. After their yes, follow steps 3 to 5 of `${CLAUDE_PLUGIN_ROOT}/docs/setup.md`", restart)
        self.assertIn("show them the finished `workflow.toml` and `workflow-rules.md`", restart)
        self.assertIn("Leave anything that names a protected folder to the owner.", restart)

    def test_the_setup_steps_the_coordinator_follows_keep_their_numbers(self):
        steps = re.findall(r"(?m)^#+ ([3-5]\. .*)$", (ROOT / "docs" / "setup.md").read_text())
        self.assertEqual(steps, ["3. Set up each project", "4. Add the Read deny rule by hand", "5. Check"])

    def test_the_coordinator_starts_the_advisor_only_once_it_has_work(self):
        _, body = split(read("coordinator"))
        driving = section(body, "Driving sessions")
        self.assertIn("To start the advisor, when the owner has given you work and no `<session_prefix>-advisor` session is running: `rex new <session_prefix>-advisor -c <product_repo> --keep-open --interactive -- claude-kit <kit> --agent pdlc:advisor --effort high -n <session_prefix>-advisor`.", driving)
        self.assertIn("Then send it `Run your restart procedure.`", driving)


class StartCommandTest(unittest.TestCase):
    def test_every_start_command_passes_effort_high(self):
        # Claude Code 2.1.347 ignores an agent's `effort` frontmatter when it
        # runs as the main session via --agent (seen in a live check), so each
        # start command passes the level itself.
        # Any line naming `--agent pdlc:` counts, in any form (`--agent=`,
        # quoted), so a description must point at the start commands instead.
        names = re.compile(r"--agent[ =][\"']?pdlc:")
        passes = re.compile(r"--agent[ =][\"']?pdlc:\w+[\"']? --effort high\b")
        found = 0
        for path in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), *sorted(AGENTS.glob("*.md"))]:
            for line in path.read_text().splitlines():
                if names.search(line):
                    found += 1
                    with self.subTest(path=path.name, line=line[:60]):
                        self.assertRegex(line, passes)
        # docs/setup.md's coordinator and advisor commands, the user guide's
        # coordinator command, and the coordinator's advisor and builder commands.
        self.assertGreaterEqual(found, 5)


class DoneFileTest(unittest.TestCase):
    def test_the_coordinator_ends_every_prompt_with_a_done_file(self):
        # A screen can read as idle while a session works, so the coordinator
        # watches for a file the session creates whenever it stops. A builder
        # stops to ask before it pushes, so "when you are done" is not enough.
        _, body = split(read("coordinator"))
        driving = section(body, "Driving sessions")
        self.assertIn("- `wf-session wait-for LABEL FILE [MAX_SECONDS]`:", driving)
        line = "Whenever you stop, whether you are done or need an answer, create <state_dir>/reports/<name>.done as your last step, holding one line: done, or your question.`"
        self.assertIn("End every prompt to a session, answers to its questions included, with: `" + line, driving)
        self.assertIn("Use a new `<name>` for each prompt", driving)
        self.assertIn("task-<id>.txt and do that task. " + line, driving)
        self.assertIn("If it exits 2, read the screen with `wf-session tail LABEL` before you wait again.", driving)


class OldPythonTest(unittest.TestCase):
    def test_the_coordinator_restarts_a_builder_the_guard_blocks(self):
        # The guard refuses every Bash call under an old python3, so a builder
        # with the wrong PATH can do nothing until its session is restarted.
        _, body = split(read("coordinator"))
        driving = section(body, "Driving sessions")
        self.assertIn("`python3` is older than 3.11, the session has the wrong PATH. End that session with `rex kill LABEL`.", driving)
        # Step 3 only starts the session; step 4 sends the task.
        self.assertIn("Repeat step 3 with your version manager's launcher before `claude-kit`, for example `mise exec -- claude-kit <kit> ...`, then step 4 with a new `<name>`.", driving)


class RulingsTest(unittest.TestCase):
    """The owner's rulings on who asks, pushes, merges and reviews."""

    def test_the_builder_deals_with_the_session_that_sent_its_prompt(self):
        _, body = split(read("builder"))
        self.assertIn("Ask the session that sent your prompt before you push", body)
        self.assertIn("After the session that sent your prompt says yes, push", body)
        self.assertNotIn("ask the owner before", body.lower())

    def test_each_agent_says_what_the_guard_catches_and_misses(self):
        for role in ("coordinator", "advisor", "builder"):
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("names a protected folder, or expands, assigns or prints its variable (`$VAR`, `VAR=`, `printenv VAR`), in every permission mode", body)
                self.assertIn("It misses other ways to get at the variable's value, such as `env > <file>` or `python3 -c` with `os.environ`; never use any of them.", body)

    def test_only_the_coordinator_merges(self):
        _, coordinator = split(read("coordinator"))
        self.assertIn("--match-head-commit", coordinator)
        self.assertIn("no `--delete-branch` flag", coordinator)
        self.assertIn("Merge only when the owner says to merge that PR.", coordinator)
        self.assertIn("You are the only role that merges.", coordinator)
        exact = {"advisor": "Never merge a PR, even when", "builder": "Never merge a PR."}
        for role, line in exact.items():
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertNotRegex(body, r"gh pr merge [<-]")
                self.assertIn(line, body)

    def test_no_build_session_pushes_main(self):
        _, builder = split(read("builder"))
        self.assertIn("Never push `main`.", builder)
        _, advisor = split(read("advisor"))
        self.assertIn("Build sessions never push to `main`.", advisor)

    def test_the_advisor_mutation_tests_and_the_coordinator_brings_the_count(self):
        _, advisor = split(read("advisor"))
        _, coordinator = split(read("coordinator"))
        self.assertIn("For every code PR (not a docs-only PR), mutation-test", advisor)
        self.assertIn("mutation count", coordinator.lower())

    def test_the_protected_rule_ends_only_when_the_owner_removes_the_entry(self):
        for role in ROLES:
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("removes its `[[protected]]` entry", body)


class SafetyTest(unittest.TestCase):
    """Rules whose loss would let a session cross a line the owner holds."""

    def test_writing_protected_names_is_never_a_way_around_the_guard(self):
        for role in ROLES:
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("never use it to read the folder or to get around the guard", body)

    def test_each_agent_states_what_a_read_deny_rule_covers(self):
        # code.claude.com/docs/en/permissions.md: a Read deny rule also blocks
        # the Edit and Write tools on the same path.
        for role in ROLES:
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("A Read deny rule blocks the Read, Edit and Write tools on that path", body)
                self.assertNotIn("blocks only the Read tool", body)

    def test_coordinator_and_advisor_never_sign_off_for_the_owner(self):
        for role in ("coordinator", "advisor"):
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("Never sign off for the owner.", body)

    def test_the_coordinator_keeps_the_context_rule(self):
        _, body = split(read("coordinator"))
        self.assertIn("When the window is 70% full, start no new step", body)

    def test_each_agent_asks_one_question_at_a_time(self):
        for role in ROLES:
            with self.subTest(role=role):
                _, body = split(read(role))
                self.assertIn("One question at a time, with your recommendation first.", body)


class TextTest(unittest.TestCase):
    def test_no_project_facts(self):
        for role in ROLES:
            text = read(role)
            for word in PROJECT_WORDS:
                with self.subTest(role=role, word=word):
                    self.assertNotIn(word.lower(), text.lower())

    def test_no_owner_name_or_pronouns(self):
        for role in ROLES:
            with self.subTest(role=role):
                text = read(role)
                self.assertIsNone(re.search(r"\bMark\b", text))
                self.assertIsNone(re.search(r"\b(he|him|his)\b", text, re.IGNORECASE))

    def test_ascii_and_no_em_dashes(self):
        for role in ROLES:
            with self.subTest(role=role):
                text = read(role)
                self.assertTrue(text.isascii())
                self.assertNotIn("\u2014", text)


if __name__ == "__main__":
    unittest.main()
