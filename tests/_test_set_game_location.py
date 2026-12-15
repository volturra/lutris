import os
from unittest import TestCase, skipIf

from lutris.gui.dialogs.set_game_location import MOVE_ACTION, SetLocationDialog
from lutris.util.test_config import setup_test_environment

setup_test_environment()


@skipIf(not os.environ.get("DISPLAY"), "SetLocationDialog needs a DISPLAY")
class SetLocationDialogTest(TestCase):
    def make_dialog(self, path):
        dialog = SetLocationDialog(default_path=path)
        self.addCleanup(dialog.destroy)
        dialog.action = MOVE_ACTION
        dialog._update_ok_button()
        return dialog

    def test_home_and_trailing_slash_are_normalized(self):
        dialog = self.make_dialog("~/Games/")
        self.assertEqual(dialog.new_location, os.path.join(os.path.expanduser("~"), "Games"))
        self.assertTrue(dialog._ok_button.get_sensitive())

    def test_relative_path_cannot_be_chosen(self):
        dialog = self.make_dialog("Games")
        self.assertFalse(dialog._ok_button.get_sensitive())
