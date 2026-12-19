import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from doji_linux import branding


class LegacyDirectoryMigrationTests(unittest.TestCase):
    def test_old_aspi_config_moves_to_doji(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "aspi"
            legacy.mkdir()
            (legacy / "settings.json").write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                target = branding.config_dir()
            self.assertEqual(target, Path(tmp) / "doji")
            self.assertTrue((target / "settings.json").is_file())
            self.assertFalse(legacy.exists())

    def test_existing_doji_config_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "aspi").mkdir()
            (Path(tmp) / "doji").mkdir()
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp}):
                branding.data_dir()
            self.assertTrue((Path(tmp) / "aspi").is_dir())


if __name__ == "__main__":
    unittest.main()
