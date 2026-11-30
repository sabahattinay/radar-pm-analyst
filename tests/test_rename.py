"""Rename to Radar: the data folder of the earlier public release (%LOCALAPPDATA%\\Clearance) moves once to
%LOCALAPPDATA%\\Radar."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import preflight


class DataFolderMoveTests(unittest.TestCase):
    def setUp(self):
        self.local = tempfile.mkdtemp(prefix="pf-local-", dir=os.path.join(os.path.dirname(__file__), "..", ".test-tmp")
                                      if os.path.isdir(os.path.join(os.path.dirname(__file__), "..", ".test-tmp")) else None)
        self.addCleanup(shutil.rmtree, self.local, True)
        env = {k: v for k, v in os.environ.items() if k != "PREFLIGHT_HOME"}
        env["LOCALAPPDATA"] = self.local
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, preflight, "MIGRATED", None)
        self.old = os.path.join(self.local, "Clearance")
        self.new = os.path.join(self.local, "Radar")

    def _old_data(self):
        os.makedirs(os.path.join(self.old, "notes", "images"))
        with open(os.path.join(self.old, "preflight.db"), "w") as f:
            f.write("db")
        with open(os.path.join(self.old, "notes", "images", "a.webp"), "w") as f:
            f.write("img")

    def test_old_folder_is_moved_once(self):
        self._old_data()
        self.assertEqual(preflight._user_dir(), self.new)
        self.assertFalse(os.path.exists(self.old))
        with open(os.path.join(self.new, "preflight.db")) as f:
            self.assertEqual(f.read(), "db")
        self.assertTrue(os.path.isfile(os.path.join(self.new, "notes", "images", "a.webp")))
        self.assertEqual(preflight.MIGRATED, (self.old, self.new))
        self.assertEqual(preflight._user_dir(), self.new)  # second start: nothing to move

    def test_fresh_install_uses_the_new_folder(self):
        self.assertEqual(preflight._user_dir(), self.new)
        self.assertFalse(os.path.exists(self.old))

    def test_both_folders_new_wins_old_untouched(self):
        self._old_data()
        os.makedirs(self.new)
        self.assertEqual(preflight._user_dir(), self.new)
        self.assertTrue(os.path.isfile(os.path.join(self.old, "preflight.db")))  # never merged or deleted

    def test_old_folder_in_use_is_kept_for_now(self):
        self._old_data()
        with mock.patch("os.rename", side_effect=PermissionError("in use")):
            self.assertEqual(preflight._user_dir(), self.old)
        self.assertTrue(os.path.isdir(self.old))
        self.assertEqual(preflight._user_dir(), self.new)  # the next start moves it

    def test_names(self):
        self.assertEqual((preflight.APP_NAME, preflight.DATA_NAME, preflight.LEGACY_NAME), ("Radar", "Radar", "Clearance"))

    def test_tests_and_demo_override(self):
        self._old_data()
        with mock.patch.dict(os.environ, {"PREFLIGHT_HOME": os.path.join(self.local, "home")}):
            self.assertEqual(preflight._user_dir(), os.path.join(self.local, "home"))
        self.assertTrue(os.path.isdir(self.old))  # an override never moves the real folder
