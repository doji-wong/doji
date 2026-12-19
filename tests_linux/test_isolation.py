"""The tests cannot reach the real desktop or the user's files."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

import tests_linux
from doji_linux.branding import config_dir, data_dir
from doji_linux.linux.wayland_device import wayland_socket


class IsolationTests(unittest.TestCase):
    def test_no_session_is_named_and_the_runtime_folder_is_the_tests_own(self) -> None:
        for name in ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DISPLAY"):
            self.assertNotIn(name, os.environ)
        self.assertEqual(os.environ["XDG_RUNTIME_DIR"], tests_linux.RUNTIME_DIR)
        self.assertTrue(Path(tests_linux.RUNTIME_DIR).is_dir())

    def test_the_user_s_own_files_are_out_of_reach(self) -> None:
        for folder in (config_dir(), data_dir()):
            self.assertTrue(folder.is_relative_to(tests_linux.RUNTIME_DIR), folder)

    def test_the_virtual_devices_find_no_compositor(self) -> None:
        self.assertIsNone(wayland_socket())


if __name__ == "__main__":
    unittest.main()
