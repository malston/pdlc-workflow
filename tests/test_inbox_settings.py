"""Tests for lib/pdlc_inbox.py, which reads inbox.toml for wf-inbox and wf-start."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))
import pdlc_inbox  # noqa: E402
import pdlc_profile  # noqa: E402

NEEDED = 'kit = "addy"\ntasks = "~/hub"\n'


class SettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"HOME": str(self.tmp), "PDLC_REGISTRY": str(self.tmp / "config" / "profiles.toml")})
        env.start()
        self.addCleanup(env.stop)
        (self.tmp / "config").mkdir()
        self.path = self.tmp / "config" / "inbox.toml"

    def load(self, text):
        self.path.write_text(text)
        return pdlc_inbox.load_settings()

    def assert_refused(self, text, *words):
        with self.assertRaises(pdlc_profile.ProfileError) as caught:
            self.load(text)
        for word in (str(self.path), *words):
            self.assertIn(word, str(caught.exception))

    def test_sits_beside_the_registry(self):
        self.assertEqual(pdlc_inbox.settings_path(), self.path)
        with mock.patch.dict(os.environ):
            del os.environ["PDLC_REGISTRY"]
            self.assertEqual(pdlc_inbox.settings_path(), self.tmp / ".config" / "pdlc" / "inbox.toml")

    def test_only_kit_and_tasks_are_needed(self):
        settings = self.load(NEEDED)
        self.assertEqual((settings.kit, settings.tasks), ("addy", self.tmp / "hub"))
        self.assertEqual((settings.open_screens, settings.closed_folders, settings.closed_labels, settings.may_compare), ((), (), (), ()))
        self.assert_refused('kit = "addy"\n', "`tasks` is missing")
        self.assert_refused('tasks = "~/hub"\n', "`kit` is missing")

    def test_the_closed_list_holds_labels_and_folders(self):
        settings = self.load(NEEDED + 'closed = ["acme-notes", "~/private", "/x/y/"]\nopen_screens = ["~/notes"]\nmay_compare = ["VAULT_ONE"]\n')
        self.assertEqual(settings.closed_labels, ("acme-notes",))
        self.assertEqual(settings.closed_folders, (self.tmp / "private", Path("/x/y")))
        self.assertEqual(settings.closed_missing, (2, 3))
        self.assertEqual(settings.open_screens, (self.tmp / "notes",))
        self.assertEqual(settings.may_compare, ("VAULT_ONE",))

    def test_a_folder_on_a_list_is_followed_to_where_it_leads(self):
        (self.tmp / "real").mkdir()
        (self.tmp / "link").symlink_to(self.tmp / "real")
        settings = self.load(NEEDED + 'closed = ["~/link"]\nopen_screens = ["~/link"]\n')
        self.assertEqual((settings.closed_folders, settings.open_screens), ((self.tmp / "real",), (self.tmp / "real",)))
        self.assertEqual(settings.closed_missing, ())

    def test_an_unknown_key_is_refused(self):
        self.assert_refused(NEEDED + 'closd = ["acme-notes"]\n', "unknown key 'closd'", "closed")

    def test_a_wrong_value_is_refused(self):
        for line, words in (
            ("closed = 7", "`closed` must be a list of strings"),
            ("closed = [7]", "`closed` must be a list of strings"),
            ('closed = "acme"', "`closed` must be a list of strings"),
            ('closed = [""]', "`closed` has an empty entry"),
            ('closed = ["x", "code/acme"]', "closed entry 2 is neither a label nor the full path of a folder"),
            ('open_screens = ["~/x", "notes"]', "open_screens entry 2 is not the full path of a folder"),
            ('closed = ["~nobody-here/x"]', "closed entry 1 is not the full path of a folder"),
            ('closed = ["x", "acme-notes "]', "closed entry 2 has spaces around it"),
            ('closed = [" ~/private"]', "closed entry 1 has spaces around it"),
            ('closed = ["acme-notes\\t"]', "closed entry 1 has spaces around it"),
            ('open_screens = ["~/notes "]', "open_screens entry 1 has spaces around it"),
            ('closed = ["acme\\u200bnotes"]', "closed entry 1 has a character that does not show"),
            ('may_compare = ["VAULT_ONE", "$VAULT"]', "may_compare entry 2 is not the name of a variable"),
        ):
            with self.subTest(line=line):
                self.assert_refused(NEEDED + line + "\n", words)
        for text in ('kit = 7\ntasks = "~/hub"\n', 'kit = ""\ntasks = "~/hub"\n', 'kit = "-x"\ntasks = "~/hub"\n'):
            with self.subTest(text=text):
                self.assert_refused(text, "`kit` must be the name of a kit")
        self.assert_refused('kit = "addy"\ntasks = "hub"\n', "tasks is not the full path of a folder")
        self.assert_refused('kit = "addy"\ntasks = 7\n', "tasks is not the full path of a folder")

    def test_an_entry_that_is_refused_is_not_repeated(self):
        # It could be the path of a protected folder, put here by mistake.
        for key, entry in (
            ("may_compare", "/x/vault-place"), ("may_compare", "VAULT_ONE=/x/vault-place"),
            ("closed", "x/vault-place"), ("closed", "/x/vault-place "), ("closed", "~nobody-here/vault-place"), ("closed", "/x/vault-place\\u0000"),
            ("open_screens", "x/vault-place"), ("open_screens", "/x/vault-place "), ("open_screens", "~nobody-here/vault-place"),
        ):  # fmt: skip
            with self.subTest(key=key, entry=entry), self.assertRaises(pdlc_profile.ProfileError) as caught:
                self.load(NEEDED + f'{key} = ["{entry}"]\n')
            self.assertIn(f"{key} entry 1", str(caught.exception))
            self.assertNotIn("vault-place", str(caught.exception))

    def test_text_that_is_not_toml_is_refused_with_its_line(self):
        self.assert_refused("kit = \n", "line 1")

    def test_a_missing_file_says_what_to_put_in_it(self):
        with self.assertRaises(pdlc_profile.ProfileError) as caught:
            pdlc_inbox.load_settings()
        for word in (str(self.path), 'kit = "<kit>"', 'tasks = "<folder of your beads task list>"', "docs/setup.md"):
            self.assertIn(word, str(caught.exception))
        # Which variables may be compared is the owner's decision, so no message suggests one.
        self.assertNotIn("may_compare", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
