"""The speed benchmark runs offline: no program is started, and its page names every request it measured."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parent.parent / "script" / "bench_speed.py"


def load():
    spec = importlib.util.spec_from_file_location("bench_speed", SCRIPT)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules["bench_speed"] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


class BenchSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bench = load()
        cls.result = cls.bench.measure(2)

    def test_every_request_is_measured_and_the_page_names_it(self) -> None:
        page = self.bench.markdown(self.result)
        for group in ("instant", "tiers", "screen"):
            self.assertTrue(self.result[group], group)
        for values in (*self.result["instant"].values(), *self.result["tiers"].values(), *self.result["screen"].values()):
            self.assertEqual(len(values), 2)
            self.assertTrue(all(v >= 0 for v in values))
        for name in (*self.result["instant"], *self.result["screen"]):
            self.assertIn(name, page)

    def test_a_program_that_starts_stops_the_run(self) -> None:
        with patch.object(self.bench, "instant_runs", lambda *a: subprocess.Popen(["true"])):
            with self.assertRaises(RuntimeError):
                self.bench.measure(2)


if __name__ == "__main__":
    unittest.main()
