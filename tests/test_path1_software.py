"""Tests of the Path 1 wrapper with a stand-in for the software model (sim.evaluator).

They check what the wrapper passes on and what it reports, not the model.
Needs PyTorch for the import of the wrapper; skipped without it.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import logging
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workspace"))

try:
    import torch  # noqa: F401
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

BASE = 3000.0   # the software model divides its three cost metrics by this constant


class FakeEvaluator:
    """Stand-in for sim.evaluator.Evaluator of the pinned HDnn-PIM-Opt."""
    seen = []

    def __init__(self, *args):
        pass

    def evaluate(self, params_list, logger):
        FakeEvaluator.seen.append(dict(params_list[0]))
        return [{"accuracy": (0.9, 0.0), "power": (66.0 / BASE, 0.0), "performance": (186.0 / BASE, 0.0),
                 "area": (427.8 / BASE, 0.0)}]


@unittest.skipUnless(HAS_TORCH, "PyTorch is not installed")
class Path1(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        FakeEvaluator.seen = []
        fake = types.ModuleType("sim.evaluator")
        fake.Evaluator = FakeEvaluator
        package = types.ModuleType("sim")
        package.evaluator = fake
        patcher = mock.patch.dict(sys.modules, {"sim": package, "sim.evaluator": fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        from dse_framework.evaluators import path1_software
        self.path1 = path1_software

    def evaluate(self, **params):
        return self.path1.evaluate_path1(params, {}, {}, {}, "")

    def test_values_are_scaled_back_to_their_units(self):
        out = self.evaluate(frequency=int(3e8), hd_dim=4096)
        self.assertAlmostEqual(out["energy_uj"], 66.0)
        self.assertAlmostEqual(out["timing_us"], 186.0)
        self.assertAlmostEqual(out["area_mm2"], 427.8)
        self.assertEqual(out["frequency_hz_requested"], int(3e8))
        self.assertEqual(out["frequency_hz_used"], int(3e8))
        self.assertFalse(out["frequency_clamped"])

    def test_frequency_floor_is_reported_not_hidden(self):
        out = self.evaluate(frequency=int(1e8), hd_dim=4096)
        self.assertEqual(FakeEvaluator.seen[0]["frequency"], self.path1.PATH1_MIN_FREQUENCY_HZ)
        self.assertEqual(out["frequency_hz_requested"], int(1e8))
        self.assertEqual(out["frequency_hz_used"], self.path1.PATH1_MIN_FREQUENCY_HZ)
        self.assertTrue(out["frequency_clamped"])

    def test_missing_frequency_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "frequency"):
            self.evaluate(hd_dim=4096)
        self.assertEqual(FakeEvaluator.seen, [])

    def test_the_costs_are_returned_in_their_units(self):
        out = self.evaluate(frequency=int(2e8), hd_dim=4096)
        for key, value in (("energy_uj", 66.0), ("timing_us", 186.0), ("area_mm2", 427.8)):
            self.assertAlmostEqual(out[key], value, msg=key)


if __name__ == "__main__":
    unittest.main()
