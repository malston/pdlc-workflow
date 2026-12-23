"""wf-names, run as a subprocess from a copy of the plugin whose list is made
with a test key. "zorblax" and "quintor vale" stand in for real names."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

from pdlc_names import CHECK_TEXT, KEY_VARIABLE, digest, hashes_for  # noqa: E402

TEST_KEY = bytes(range(32))
WRONG_KEY = "00" * 32


class WfNamesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.plugin = self.tmp / "plugin"
        for name in ("bin/wf-names", "lib/pdlc_names.py", "lib/pdlc_profile.py"):
            (self.plugin / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / name, self.plugin / name)
        self.list = self.plugin / "lib" / "forbidden-words.hmac"
        self.write_list(*hashes_for(["zorblax", "quintor vale"], TEST_KEY))
        self.config = self.tmp / "config"
        self.config.mkdir()
        self.key_file = self.config / "forbidden-words.key"
        self.key_file.write_text(TEST_KEY.hex() + "\n")
        self.work = self.tmp / "work"
        self.work.mkdir()

    def write_list(self, *hashes):
        self.list.write_text("\n".join([f"check {digest(CHECK_TEXT, TEST_KEY)}", *hashes]) + "\n")

    def write(self, name, data=b"nothing here\n"):
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return name

    def run_names(self, *args, **env):
        clean = {k: v for k, v in os.environ.items() if k != KEY_VARIABLE}
        clean.update(HOME=str(self.tmp / "home"), PDLC_REGISTRY=str(self.config / "profiles.toml"))
        result = subprocess.run([sys.executable, str(self.plugin / "bin" / "wf-names"), *args], cwd=self.work,
                                capture_output=True, text=True, env={**clean, **env}, timeout=60)
        said = (result.stdout + result.stderr).lower()
        for secret in ("zorblax", "quintor", TEST_KEY.hex(), WRONG_KEY):
            self.assertNotIn(secret, said)
        self.assertNotIn("traceback", said)
        return result

    def assert_cannot_check(self, result, *fragments):
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        for fragment in fragments:
            self.assertIn(fragment, result.stderr)


class CheckTest(WfNamesTest):
    def test_passes_clean_files_and_says_how_many_it_read(self):
        result = self.run_names(self.write("a.md"), self.write("b.md", b""))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "wf-names: 2 files checked, no names found\n", ""))

    def test_reports_the_file_and_line_of_each_name(self):
        self.write("a.md", b"ok\nthe Zorblax build\n\nquintor-vale\n")
        result = self.run_names("a.md", self.write("b.md"))
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertEqual(result.stderr, "a.md:2\na.md:4\nwf-names: 2 files checked, names found in 1\n")

    def test_a_path_that_holds_a_name_is_reported_by_position_only(self):
        for name in ("docs/zorblax/x.md", "QuintorVale.txt"):
            with self.subTest(length=len(name)):
                self.write(name, b"ok\nzorblax\n")
                result = self.run_names(self.write("a.md"), name)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, "file 2 of 2: a name in the path (not printed)\nfile 2 of 2, line 2\n"
                                                "wf-names: 2 files checked, names found in 1\n")

    def test_a_name_in_the_path_alone_counts(self):
        result = self.run_names(self.write("zorblax.md"))
        self.assertEqual((result.returncode, result.stderr), (1, "file 1 of 1: a name in the path (not printed)\n"
                                                                 "wf-names: 1 file checked, names found in 1\n"))

    def test_reads_utf16_and_undecodable_files(self):
        for data in ("ok\nzorblax\n".encode("utf-16"), b"\xff\xfeo\0k\0", b"\x89PNG\n\0zorblax\xff"):
            with self.subTest(data=data[:4]):
                expected = 1 if b"z" in data else 0
                self.assertEqual(self.run_names(self.write("a.bin", data)).returncode, expected)

    def test_escapes_control_characters_in_a_path(self):
        result = self.run_names(self.write("a\x1b[2K.md", b"zorblax\n"))
        self.assertIn("a\\x1b[2K.md:1\n", result.stderr)

    def test_a_file_name_that_starts_with_a_dash_needs_a_folder_in_front(self):
        self.write("-a.md", b"zorblax\n")
        self.assertEqual(self.run_names("./-a.md").returncode, 1)
        self.assert_cannot_check(self.run_names("-a.md"), "argument 1", "./")

    def test_an_unknown_option_is_not_repeated(self):
        self.assert_cannot_check(self.run_names(self.write("a.md"), "--zorblax"), "argument 2")


class SymlinkTest(WfNamesTest):
    """Git publishes a link's target path, not the file it points to."""

    HIT = ("notes.md: a name in the link's target path (not printed)\n"
           "wf-names: 1 file checked, names found in 1\n")

    def link(self, name, target):
        (self.work / name).unlink(missing_ok=True)
        (self.work / name).symlink_to(target)
        return name

    def test_a_name_in_the_target_path_counts(self):
        # A file, nothing, a folder, and a path that no longer holds the name once resolved.
        targets = [self.write("zorblax/clean.md"), "gone/zorblax.md", str(self.work / "zorblax"), "zorblax/../" + self.write("clean.md")]
        for target in targets:
            with self.subTest(target=targets.index(target)):
                result = self.run_names(self.link("notes.md", target))
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", self.HIT))

    def test_a_clean_link_to_a_folder_or_to_nothing_passes(self):
        self.write("folder/a.md", b"zorblax\n")
        for target in ("folder", "gone.md", "notes.md"):  # the last one is a loop
            with self.subTest(target=target):
                self.assertEqual(self.run_names(self.link("notes.md", target)).returncode, 0)

    @unittest.skipIf(os.geteuid() == 0, "root can enter any folder")
    def test_a_clean_link_into_a_folder_it_cannot_enter_passes(self):
        self.write("locked/a.md")
        (self.work / "locked").chmod(0)
        self.addCleanup((self.work / "locked").chmod, 0o700)
        self.assertEqual(self.run_names(self.link("notes.md", "locked/a.md")).returncode, 0)

    def test_the_contents_of_the_file_a_link_points_to_are_read_too(self):
        self.write("a.md", b"ok\nzorblax\n")
        result = self.run_names(self.link("notes.md", "a.md"))
        self.assertEqual((result.returncode, result.stderr.splitlines()[0]), (1, "notes.md:2"))

    def test_a_link_whose_own_path_holds_a_name_is_shown_by_position(self):
        result = self.run_names(self.link("zorblax.md", "quintor-vale.md"))
        self.assertEqual((result.returncode, result.stderr), (1, "file 1 of 1: a name in the path (not printed)\n"
                                                                 "file 1 of 1: a name in the link's target path (not printed)\n"
                                                                 "wf-names: 1 file checked, names found in 1\n"))


class CannotCheckTest(WfNamesTest):
    """Exit 2, so that a broken setup never passes as clean."""

    def test_no_files(self):
        self.assert_cannot_check(self.run_names(), "usage")

    def test_a_missing_file_a_folder_and_an_unreadable_file(self):
        self.write("folder/a.md")
        self.write("locked.md")
        (self.work / "locked.md").chmod(0)
        self.addCleanup((self.work / "locked.md").chmod, 0o600)
        self.write("a.md")
        cases = [("gone.md", "No such file"), ("folder", "directory")]
        if os.geteuid() != 0:  # root reads any file
            cases.append(("locked.md", "Permission denied"))
        for name, reason in cases:
            with self.subTest(name=name):
                self.assert_cannot_check(self.run_names("a.md", name), f"cannot read {name}", reason)

    def test_a_missing_file_whose_path_holds_a_name(self):
        self.assert_cannot_check(self.run_names("zorblax.md"), "cannot read file 1 of 1")

    def test_a_file_it_cannot_read_does_not_hide_the_names_in_the_rest(self):
        result = self.run_names("gone.md", self.write("a.md", b"zorblax\n"))
        self.assert_cannot_check(result, "cannot read gone.md", "a.md:1\n", "wf-names: 1 file checked, 1 not read, names found in 1\n")

    def test_a_file_with_a_help_flag_is_not_help(self):
        self.write("a.md", b"zorblax\n")
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                self.assert_cannot_check(self.run_names("a.md", flag), "argument 2")

    def test_a_missing_or_broken_module(self):
        self.write("a.md")
        for name in ("pdlc_names.py", "pdlc_profile.py"):
            path = self.plugin / "lib" / name
            text = path.read_text()
            for damage in (path.unlink, lambda: path.write_text("def (\n")):
                with self.subTest(name=name):
                    damage()
                    self.assert_cannot_check(self.run_names("a.md"), "cannot load")
                    path.write_text(text)

    def test_no_key(self):
        self.key_file.unlink()
        self.assert_cannot_check(self.run_names(self.write("a.md")), KEY_VARIABLE, str(self.key_file))

    def test_an_empty_or_malformed_key_file(self):
        for text in ("", "\n", "not a key\n", TEST_KEY.hex()[:-1], TEST_KEY.hex() + "0", TEST_KEY.hex().upper()):
            with self.subTest(length=len(text)):
                self.key_file.write_text(text)
                self.assert_cannot_check(self.run_names(self.write("a.md")), str(self.key_file))

    def test_a_key_file_that_is_not_text_or_not_readable(self):
        self.key_file.write_bytes(b"\xff\xfe\xff")
        self.assert_cannot_check(self.run_names(self.write("a.md")), str(self.key_file))
        # Reading a pipe that nobody writes to would hang.
        for make in (self.key_file.mkdir, lambda: (self.key_file.rmdir(), os.mkfifo(self.key_file))):
            if self.key_file.is_file():
                self.key_file.unlink()
            make()
            self.assert_cannot_check(self.run_names(self.write("a.md")), f"{self.key_file} is not a regular file")

    def test_a_key_the_list_was_not_made_with(self):
        self.key_file.write_text(WRONG_KEY)
        self.assert_cannot_check(self.run_names(self.write("a.md", b"zorblax\n")), str(self.key_file), "is not the key")

    def test_a_registry_variable_that_is_not_an_absolute_path(self):
        self.assert_cannot_check(self.run_names(self.write("a.md"), PDLC_REGISTRY="profiles.toml"), "PDLC_REGISTRY must be an absolute path")

    def test_an_unexpected_error_gives_only_its_type(self):
        # Its text could hold a line of the file. run_names checks that no name is printed.
        with (self.plugin / "lib" / "pdlc_names.py").open("a") as module:
            module.write('\n\ndef decode(data):\n    raise RuntimeError("zorblax")\n')
        self.assert_cannot_check(self.run_names(self.write("a.md")), "unexpected RuntimeError")

    def test_a_missing_damaged_or_empty_list(self):
        self.write("a.md")
        damages = [
            (self.list.unlink, "forbidden-words.hmac"),
            (lambda: self.list.write_text("not a hash\n"), "64-character hex hash"),
            (lambda: self.list.write_text("ab" * 32 + "\n"), "no check line"),
            (self.write_list, "holds no names"),
        ]
        for damage, message in damages:
            damage()
            with self.subTest(message=message):
                self.assert_cannot_check(self.run_names("a.md"), message)


class KeyTest(WfNamesTest):
    def test_the_variable_comes_before_the_file(self):
        self.key_file.write_text(WRONG_KEY)
        self.assertEqual(self.run_names(self.write("a.md"), **{KEY_VARIABLE: TEST_KEY.hex()}).returncode, 0)

    def test_a_wrong_key_in_the_variable_does_not_fall_back_to_the_file(self):
        for value in (WRONG_KEY, "zz"):
            with self.subTest(length=len(value)):
                self.assert_cannot_check(self.run_names(self.write("a.md"), **{KEY_VARIABLE: value}), KEY_VARIABLE)

    def test_an_empty_variable_falls_back_to_the_file(self):
        self.assertEqual(self.run_names(self.write("a.md"), **{KEY_VARIABLE: ""}).returncode, 0)

    def test_the_key_file_is_in_home_config_without_a_registry_variable(self):
        folder = self.tmp / "home" / ".config" / "pdlc"
        folder.mkdir(parents=True)
        self.key_file.rename(folder / "forbidden-words.key")
        self.assertEqual(self.run_names(self.write("a.md"), PDLC_REGISTRY="").returncode, 0)


class HelpTest(WfNamesTest):
    def test_help_gives_the_exit_codes_and_what_it_misses(self):
        for flag in ("-h", "--help"):
            result = self.run_names(flag)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            for text in ("Exit 0", "Exit 1", "Exit 2", "plurals", "UTF-32", "link", "forbidden-words.key", KEY_VARIABLE):
                self.assertIn(text, result.stdout)


class InstalledTest(unittest.TestCase):
    def test_the_script_is_executable(self):
        self.assertTrue(os.access(REPO / "bin" / "wf-names", os.X_OK))


if __name__ == "__main__":
    unittest.main()
