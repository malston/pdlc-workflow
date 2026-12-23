"""Keeps client and codename words out of this repo.

The words live only as keyed hashes (HMAC-SHA256) in lib/forbidden-words.hmac,
one per line: a single word, or two words joined by one space. The key is
not in the repo: tests read it from PDLC_FORBIDDEN_WORDS_KEY (64 hex
characters), so nobody can confirm a guessed word by hashing it. Every
tracked text file is lowercased and split into tokens on anything that is
not a letter or digit, so a hyphen-joined or two-word name meets its pair
hash.
"""

import hashlib
import hmac
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from forbidden_words import CHECK_TEXT, KEY_VARIABLE, check_repo, digest, hashes_for, key_matches, load_key, load_list, report, scan_repo, scan_text

REPO = Path(__file__).resolve().parent.parent
HASH_FILE = REPO / "lib" / "forbidden-words.hmac"
SCRIPT = REPO / "tests" / "forbidden_words.py"
SCANNER = REPO / "lib" / "pdlc_names.py"
# A test key; the real one never appears in the repo.
TEST_KEY = bytes(range(32))
# Set by .github/workflows/ci.yml: "true" when the PR comes from a fork, which gets no secrets.
FORK_VARIABLE = "PDLC_FORK_PR"


def mac(text, key=TEST_KEY):
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


class ScanTextTest(unittest.TestCase):
    # "zorblax" and "quintor vale" stand in for real names.
    hashes = {mac("zorblax"), mac("quintor vale")}

    def test_finds_a_single_word_in_any_case(self):
        self.assertEqual(scan_text("ok\nthe Zorblax build\n", self.hashes, TEST_KEY), [2])

    def test_finds_a_two_word_name(self):
        self.assertEqual(scan_text("built by quintor vale today", self.hashes, TEST_KEY), [1])

    def test_finds_a_hyphen_joined_name(self):
        self.assertEqual(scan_text("see quintor-vale.md", self.hashes, TEST_KEY), [1])

    def test_finds_a_name_split_across_lines(self):
        self.assertEqual(scan_text("quintor\nvale", self.hashes, TEST_KEY), [2])

    def test_finds_a_word_inside_a_path(self):
        self.assertEqual(scan_text("~/code/zorblax_repo/x", self.hashes, TEST_KEY), [1])

    def test_ignores_partial_words(self):
        self.assertEqual(scan_text("zorblaxian quintor valen", self.hashes, TEST_KEY), [])

    def test_reports_each_line_once(self):
        self.assertEqual(scan_text("zorblax zorblax\nzorblax", self.hashes, TEST_KEY), [1, 2])

    def test_finds_a_word_inside_camel_case(self):
        self.assertEqual(scan_text("class ZorblaxClient:", self.hashes, TEST_KEY), [1])

    def test_finds_a_pair_in_camel_case(self):
        self.assertEqual(scan_text("QuintorVale", self.hashes, TEST_KEY), [1])

    def test_finds_a_word_with_a_digit_suffix(self):
        self.assertEqual(scan_text("zorblax2 and v3zorblax", self.hashes, TEST_KEY), [1])

    def test_finds_a_run_together_pair(self):
        self.assertEqual(scan_text("quintorvale", hashes_for(["quintor vale"], TEST_KEY), TEST_KEY), [1])

    def test_finds_a_word_in_nfkc_compatible_form(self):
        fullwidth = "".join(chr(ord(c) + 0xFEE0) for c in "zorblax")
        self.assertEqual(scan_text(f"see {fullwidth}", self.hashes, TEST_KEY), [1])

    def test_finds_a_word_with_a_zero_width_space_inside(self):
        self.assertEqual(scan_text("zorb\u200blax", self.hashes, TEST_KEY), [1])

    def test_finds_a_word_with_a_soft_hyphen_inside(self):
        self.assertEqual(scan_text("zorb\u00adlax", self.hashes, TEST_KEY), [1])

    def test_finds_a_word_with_any_format_character_inside(self):
        for mark in ["\u200e", "\u200f", "\u180e", "\u2066"]:
            with self.subTest(mark=hex(ord(mark))):
                self.assertEqual(scan_text(f"zorb{mark}lax", self.hashes, TEST_KEY), [1])

    def test_finds_all_caps_run_into_lowercase(self):
        self.assertEqual(scan_text("ZORBLAXclient", self.hashes, TEST_KEY), [1])


class HashesForTest(unittest.TestCase):
    def test_a_word_gives_its_own_hash(self):
        self.assertEqual(hashes_for(["Zorblax"], TEST_KEY), {mac("zorblax")})

    def test_a_pair_gives_the_spaced_and_run_together_hashes(self):
        self.assertEqual(hashes_for(["Quintor  Vale"], TEST_KEY), {mac("quintor vale"), mac("quintorvale")})

    def test_refuses_more_than_two_words(self):
        with self.assertRaisesRegex(ValueError, "one or two words"):
            hashes_for(["a b c"], TEST_KEY)


class DigestTest(unittest.TestCase):
    def test_is_the_hmac_sha256_of_the_text(self):
        self.assertEqual(digest("zorblax", TEST_KEY), mac("zorblax"))

    def test_a_different_key_gives_a_different_digest(self):
        self.assertNotEqual(digest("zorblax", TEST_KEY), digest("zorblax", bytes(32)))

    def test_is_not_the_plain_sha256(self):
        self.assertNotEqual(digest("zorblax", TEST_KEY), hashlib.sha256(b"zorblax").hexdigest())


class LoadKeyTest(unittest.TestCase):
    def test_unset_gives_none(self):
        self.assertIsNone(load_key({}))

    def test_empty_gives_none(self):
        self.assertIsNone(load_key({KEY_VARIABLE: ""}))

    def test_reads_64_hex_characters(self):
        self.assertEqual(load_key({KEY_VARIABLE: TEST_KEY.hex()}), TEST_KEY)

    def test_ignores_surrounding_whitespace(self):
        self.assertEqual(load_key({KEY_VARIABLE: f"  {TEST_KEY.hex()}\n"}), TEST_KEY)

    def test_refuses_a_short_key(self):
        with self.assertRaisesRegex(ValueError, KEY_VARIABLE):
            load_key({KEY_VARIABLE: "ab" * 16})

    def test_refuses_a_key_that_is_not_hex(self):
        with self.assertRaisesRegex(ValueError, KEY_VARIABLE):
            load_key({KEY_VARIABLE: "zz" * 32})


class LoadListTest(unittest.TestCase):
    def write(self, text):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "h.hmac"
        path.write_text(text)
        return path

    def test_reads_the_check_line_and_hashes_skipping_comments_and_blanks(self):
        path = self.write(f"# comment\ncheck {mac(CHECK_TEXT)}\n\n{mac('a')}\n  {mac('b')}  \n")
        self.assertEqual(load_list(path), (mac(CHECK_TEXT), {mac("a"), mac("b")}))

    def test_refuses_a_line_that_is_not_a_hash(self):
        path = self.write(f"check {mac(CHECK_TEXT)}\nzorblax\n")
        with self.assertRaisesRegex(ValueError, "line 2"):
            load_list(path)

    def test_refuses_a_list_without_a_check_line(self):
        path = self.write(f"{mac('a')}\n")
        with self.assertRaisesRegex(ValueError, "check line"):
            load_list(path)

    def test_refuses_two_check_lines(self):
        path = self.write(f"check {mac(CHECK_TEXT)}\ncheck {mac(CHECK_TEXT)}\n")
        with self.assertRaisesRegex(ValueError, "line 2"):
            load_list(path)

    def test_the_repo_list_has_entries(self):
        self.assertGreater(len(load_list(HASH_FILE)[1]), 0)

    def test_the_plain_sha256_list_is_gone(self):
        self.assertFalse((REPO / "tests" / "forbidden-words.sha256").exists())


class KeyMatchesTest(unittest.TestCase):
    def test_the_key_that_made_the_check_line_matches(self):
        self.assertTrue(key_matches(mac(CHECK_TEXT), TEST_KEY))

    def test_another_key_does_not_match(self):
        self.assertFalse(key_matches(mac(CHECK_TEXT), bytes(32)))


class TempRepoTest(unittest.TestCase):
    """A temp git repo and a list made with TEST_KEY."""

    hashes = {mac("zorblax"), mac("quintor vale")}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git("init", "-q")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def stage(self, name, data):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.git("add", "--", name)
        return path

    def write_list(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "h.hmac"
        path.write_text(f"check {mac(CHECK_TEXT)}\n" + "".join(f"{h}\n" for h in self.hashes))
        return path


class ScanRepoTest(TempRepoTest):
    """scan_repo on a temp git repo: it reads what is staged, not the working copy."""

    def scan(self):
        return scan_repo(self.repo, self.hashes, TEST_KEY)

    def test_a_clean_repo_has_no_hits(self):
        self.stage("a.md", b"nothing here\n")
        self.assertEqual(self.scan(), [])

    def test_finds_a_word_a_pair_and_a_hyphen_joined_pair(self):
        self.stage("a.md", b"ok\nzorblax\n")
        self.stage("b.md", b"by quintor vale\n")
        self.stage("c.md", b"see quintor-vale.md\n")
        self.assertEqual(self.scan(), ["a.md:2", "b.md:1", "c.md:1"])

    def test_finds_a_word_in_a_latin_1_file(self):
        self.stage("a.md", b"caf\xe9 zorblax na\xefve\n")
        self.assertEqual(self.scan(), ["a.md:1"])

    def test_finds_a_word_in_a_file_with_one_bad_byte(self):
        self.stage("a.md", b"zorblax\n\xff\n")
        self.assertEqual(self.scan(), ["a.md:1"])

    def test_finds_a_word_in_a_utf_16_file(self):
        self.stage("a.md", "ok\nzorblax\n".encode("utf-16"))
        self.assertEqual(self.scan(), ["a.md:2"])

    def test_finds_a_word_in_a_file_name(self):
        self.stage("docs/zorblax.md", b"clean\n")
        self.assertEqual(self.scan(), ["docs/zorblax.md:path"])

    def test_finds_a_word_in_a_folder_name(self):
        self.stage("zorblax/a.md", b"clean\n")
        self.assertEqual(self.scan(), ["zorblax/a.md:path"])

    def test_reads_staged_content_after_the_working_copy_is_cleaned(self):
        self.stage("a.md", b"zorblax\n").write_bytes(b"clean\n")
        self.assertEqual(self.scan(), ["a.md:1"])

    def test_reads_staged_content_after_the_file_is_deleted(self):
        self.stage("a.md", b"zorblax\n").unlink()
        self.assertEqual(self.scan(), ["a.md:1"])

    def test_ignores_untracked_files(self):
        self.stage("a.md", b"clean\n")
        (self.repo / "b.md").write_bytes(b"zorblax\n")
        self.assertEqual(self.scan(), [])

    def test_check_repo_passes_a_clean_repo(self):
        self.stage("a.md", b"nothing here\n")
        self.assertIsNone(check_repo(self.repo, self.write_list(), TEST_KEY))

    def test_check_repo_reports_a_planted_word(self):
        self.stage("a.md", b"ok\nzorblax\n")
        self.assertEqual(check_repo(self.repo, self.write_list(), TEST_KEY), "forbidden-word hits (1): a.md:2")

    def test_check_repo_refuses_a_wrong_key_rather_than_pass_a_dirty_repo(self):
        self.stage("a.md", b"zorblax\n")
        self.assertEqual(check_repo(self.repo, self.write_list(), bytes(32)), f"{KEY_VARIABLE} is not the key h.hmac was made with")

    def test_escapes_control_characters_in_a_file_name(self):
        # A raw escape code in a name could blank the line that reports it.
        self.stage("a\x1b[2K.md", b"zorblax\n")
        self.assertEqual(self.scan(), ["a\\x1b[2K.md:1"])


class ScanCommitTest(TempRepoTest):
    """`--scan COMMIT` from a repo holding the script and a list made with TEST_KEY."""

    def setUp(self):
        super().setUp()
        self.stage("tests/forbidden_words.py", SCRIPT.read_bytes())
        # The scanner's docstring uses the sample words, which the scan would flag.
        self.stage("lib/pdlc_names.py", re.sub(rb"(?i)zorblax|quintorvale", b"sample", SCANNER.read_bytes()))
        self.stage("lib/forbidden-words.hmac", self.write_list().read_bytes())
        self.main = self.commit()

    def commit(self):
        self.git("-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "--allow-empty", "-m", "c")
        return self.sha("HEAD")

    def sha(self, name):
        return subprocess.run(["git", "-C", str(self.repo), "rev-parse", name], check=True, capture_output=True, text=True).stdout.strip()

    def pr(self, *files):
        """A commit holding `files`, with main checked out again, as after a fetch."""
        for name, data in files:
            self.stage(name, data)
        sha = self.commit()
        self.git("reset", "-q", "--hard", self.main)
        return sha

    def run_scan(self, *args, key=TEST_KEY.hex(), **env):
        return subprocess.run([sys.executable, str(self.repo / "tests" / SCRIPT.name), "--scan", *args], cwd="/",
                              capture_output=True, text=True, env={**os.environ, KEY_VARIABLE: key, **env})

    def test_passes_a_clean_commit_and_names_what_it_read(self):
        sha = self.pr(("a.md", b"nothing here\n"))
        self.git("fetch", "-q", str(self.repo), sha)
        result = self.run_scan("FETCH_HEAD")  # prints the commit itself, for --match-head-commit
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, f"no forbidden words in the 4 files of {sha}\n", ""))

    def test_fails_on_a_word_in_the_commit_that_is_not_checked_out(self):
        sha = self.pr(("docs/a.md", b"ok\nzorblax\n"))
        result = self.run_scan(sha)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "forbidden-word hits (1): docs/a.md:2\n"))

    def test_reads_a_fetched_pr(self):
        sha = self.pr(("a.md", b"zorblax\n"))
        self.git("fetch", "-q", str(self.repo), sha)
        self.assertEqual(self.run_scan("FETCH_HEAD").stderr, "forbidden-word hits (1): a.md:1\n")

    def test_uses_the_list_and_code_of_the_checkout_not_the_commit(self):
        sha = self.pr(("tests/forbidden_words.py", b"raise SystemExit(0)\n"), ("lib/pdlc_names.py", b"raise SystemExit(0)\n"),
                      ("lib/forbidden-words.hmac", f"check {mac(CHECK_TEXT)}\n".encode()), ("a.md", b"zorblax\n"))
        result = self.run_scan(sha)
        self.assertEqual((result.returncode, result.stderr), (1, "forbidden-word hits (1): a.md:1\n"))

    def test_reads_unusual_file_names_as_the_staged_scan_does(self):
        # git can print such names quoted, which would break up the word.
        for name in ("quintor\u2013vale", "\uff3aorblax", "zor\u200bblax", "zor\u00adblax", "a\tzorblax", "a\nzorblax", "\u00e9 zorblax"):
            with self.subTest(name=ascii(name)):
                sha = self.pr((name, b"clean\n"))
                result = self.run_scan(sha)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn("forbidden-word hits (1)", result.stderr)

    def test_does_not_count_a_submodule_as_a_file_it_read(self):
        self.git("rm", "-q", "-r", ".")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{self.main},sub")
        only = self.commit()
        self.stage("a.md", b"clean\n")
        both = self.commit()
        self.git("reset", "-q", "--hard", self.main)
        self.assertIn("--scan needs one commit that holds files", self.run_scan(only).stderr)
        self.assertEqual(self.run_scan(both).stdout, f"no forbidden words in the 1 files of {both}\n")

    def test_a_damaged_or_missing_list_is_an_error_without_a_traceback(self):
        sha = self.pr(("a.md", b"clean\n"))
        path = self.repo / "lib" / "forbidden-words.hmac"
        for damage, message in ((lambda: path.write_text("not a hash\n"), "expected a 64-character hex hash"),
                                (path.unlink, "forbidden-words.hmac")):
            damage()
            with self.subTest(message=message):
                result = self.run_scan(sha)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_a_replace_ref_does_not_hide_a_word(self):
        sha = self.pr(("a.md", b"zorblax\n"))
        self.stage("b.md", b"clean\n")
        self.git("replace", self.sha(f"{sha}:a.md"), self.sha(":b.md"))
        self.assertEqual(self.run_scan(sha).returncode, 1)

    def test_git_variables_do_not_point_it_at_another_repo(self):
        sha = self.pr(("a.md", b"zorblax\n"))
        self.assertEqual(self.run_scan(sha, GIT_DIR="/nowhere").stderr, "forbidden-word hits (1): a.md:1\n")

    def test_refuses_a_wrong_key(self):
        result = self.run_scan(self.pr(("a.md", b"zorblax\n")), key="00" * 32)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("is not the key", result.stderr)

    def test_refuses_anything_that_is_not_one_commit_with_files(self):
        self.git("rm", "-q", "-r", ".")
        empty = self.commit()
        self.git("reset", "-q", "--hard", self.main)
        for args in ([], ["HEAD", "x"], ["nope"], ["--all"], [""], [str(self.repo)], ["HEAD:tests"], [empty]):
            with self.subTest(args=args):
                result = self.run_scan(*args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn("--scan needs one commit that holds files", result.stderr)
                self.assertNotIn("Traceback", result.stderr)


class CommandLineTest(unittest.TestCase):
    """The script prints the hashes to append for a word, run the way a person runs it."""

    def run_script(self, env, *args):
        clean = {k: v for k, v in os.environ.items() if k not in (KEY_VARIABLE, "CI")}
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env={**clean, **env})

    def test_prints_the_keyed_hashes_for_a_word(self):
        result = self.run_script({KEY_VARIABLE: TEST_KEY.hex()}, "Zorblax")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, mac("zorblax") + "\n", ""))

    def test_prints_the_check_line(self):
        result = self.run_script({KEY_VARIABLE: TEST_KEY.hex()}, "--check")
        self.assertEqual((result.returncode, result.stdout), (0, f"check {mac(CHECK_TEXT)}\n"))

    def test_an_option_it_does_not_know_is_an_error_not_a_word(self):
        # A slip such as --scan=X must not exit 0 as if it had scanned.
        for args in (["--scan=HEAD"], ["HEAD", "--scan"], ["--chekc"], ["--check", "x"]):
            with self.subTest(args=args):
                result = self.run_script({KEY_VARIABLE: TEST_KEY.hex()}, *args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn("usage", result.stderr)

    def test_without_a_key_says_so_and_exits_1(self):
        result = self.run_script({}, "Zorblax")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn(KEY_VARIABLE, result.stderr)

    def test_with_a_malformed_key_says_so_and_exits_1(self):
        result = self.run_script({KEY_VARIABLE: "not-hex"}, "Zorblax")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("64 lowercase hex characters", result.stderr)


class RepoTest(unittest.TestCase):
    """Scans this repo with the real key. Without the key it skips locally and
    for a fork's PR, and fails in any other CI run."""

    def test_no_tracked_file_holds_a_forbidden_word(self):
        key = load_key(os.environ)
        if key is None:
            if os.environ.get("CI") == "true" and os.environ.get(FORK_VARIABLE) != "true":
                self.fail(f"{KEY_VARIABLE} is not set in CI; add it as an Actions secret")
            self.skipTest(f"set {KEY_VARIABLE} to run the forbidden-words scan")
        problem = check_repo(REPO, HASH_FILE, key)
        if problem:
            self.fail(problem)


class WorkflowTest(unittest.TestCase):
    """GitHub evaluates ci.yml, so these hold the lines RepoTest depends on."""

    def test_ci_passes_the_key_and_the_fork_flag_and_warns_on_a_skip(self):
        text = (REPO / ".github" / "workflows" / "ci.yml").read_text()
        for line in (f"          {KEY_VARIABLE}: ${{{{ secrets.{KEY_VARIABLE} }}}}\n",
                     f"          {FORK_VARIABLE}: ${{{{ github.event.pull_request.head.repo.fork }}}}\n",
                     '      - if: github.event.pull_request.head.repo.fork\n        run: echo "::warning title=Forbidden-words scan skipped::',
                     "\npermissions:\n  contents: read\n", "\n  pull_request:\n"):
            with self.subTest(line=line):
                self.assertIn(line, text)
        self.assertNotIn("pull_request_target", text)


class ReportTest(unittest.TestCase):
    """The failure message names content hits by file and line but never prints
    a path that holds a forbidden word, since CI logs can be read by others."""

    def test_lists_content_hits_by_file_and_line(self):
        self.assertEqual(report(["README.md:4", "a/b.py:10"]), "forbidden-word hits (2): README.md:4, a/b.py:10")

    def test_never_prints_a_path_that_holds_a_word(self):
        message = report(["docs/zorblax/x.md:path", "docs/zorblax/x.md:3", "README.md:4"])
        self.assertNotIn("zorblax", message)
        self.assertEqual(message, "forbidden-word hits (3): README.md:4; 2 in or under a path that holds a word (not printed)")

    def test_counts_a_single_hidden_hit(self):
        self.assertEqual(report(["zorblax.md:path", "README.md:4"]),
                         "forbidden-word hits (2): README.md:4; 1 in or under a path that holds a word (not printed)")

    def test_hides_a_path_with_a_colon_in_it(self):
        message = report(["a:zorblax.md:path", "a:zorblax.md:3"])
        self.assertNotIn("zorblax", message)
        self.assertEqual(message, "forbidden-word hits (2): 2 in or under a path that holds a word (not printed)")


class RepoTestWithoutKeyTest(unittest.TestCase):
    """RepoTest run as a subprocess with no key or a wrong one: a skip without
    a key locally or in CI for a fork's PR, a failure without one in any other
    CI run, and a failure with a wrong key."""

    def run_repo_test(self, env):
        clean = {k: v for k, v in os.environ.items() if k not in (KEY_VARIABLE, FORK_VARIABLE, "CI")}
        return subprocess.run(
            [sys.executable, "-m", "unittest", "test_forbidden_words.RepoTest"],
            cwd=REPO / "tests", capture_output=True, text=True, env={**clean, **env})

    def test_skips_without_a_key_outside_ci(self):
        result = self.run_repo_test({})
        self.assertEqual(result.returncode, 0)
        self.assertIn("skipped=1", result.stderr)

    def test_fails_without_a_key_in_ci(self):
        # The workflow sets the variable to "false" for a PR from this repo and "" for a push.
        for fork in ({}, {FORK_VARIABLE: ""}, {FORK_VARIABLE: "false"}):
            with self.subTest(fork=fork):
                result = self.run_repo_test({"CI": "true", **fork})
                self.assertEqual(result.returncode, 1)
                self.assertIn("not set in CI", result.stderr)

    def test_skips_without_a_key_in_ci_for_a_pr_from_a_fork(self):
        result = self.run_repo_test({"CI": "true", FORK_VARIABLE: "true"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped=1", result.stderr)

    def test_a_fork_does_not_skip_a_scan_that_has_a_key(self):
        result = self.run_repo_test({"CI": "true", FORK_VARIABLE: "true", KEY_VARIABLE: "00" * 32})
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not the key", result.stderr)

    def test_fails_with_a_wrong_key(self):
        # All zeros is a valid key that the list was not made with.
        result = self.run_repo_test({KEY_VARIABLE: "00" * 32})
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not the key", result.stderr)


if __name__ == "__main__":
    unittest.main()
