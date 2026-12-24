"""Tests of the client side of Paths 2 and 3: units, what stays empty, and which replies are refused.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workspace"))

from dse_framework.evaluators import hardware  # noqa: E402
from dse_framework.network.eda_client import EDAClientError  # noqa: E402

SYNTHESIS = {"area_um2": 400000.0, "timing_slack_ns": 0.01, "clock_period_ns": 5.0, "dynamic_power_mw": 150.0}
SIMULATION = {"execution_cycles": 1000, "power_source": "saif", "sim_dynamic_power_mw": 30.0, "sim_leakage_power_mw": 2.0}


def reply(metrics, status="success", version=3, **more):
    return {"status": status, "metrics": metrics, "provenance": {"schema_version": version}, **more}


class Hardware(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def evaluate(self, answer, simulate=True, params=None):
        side = answer if isinstance(answer, Exception) else None
        with mock.patch.object(hardware, "evaluate_remote", return_value=answer, side_effect=side) as self.remote:
            return hardware.evaluate_hardware(params or {"hd_dim": 4096}, simulate, "host", 1)

    def test_units_by_hand(self):
        """1000 cycles of 5 ns are 5 us; 32 mW for 5 us are 160 nJ = 0.16 uJ; 400,000 um^2 are 0.4 mm^2."""
        out = self.evaluate(reply({**SYNTHESIS, **SIMULATION}))
        self.assertEqual(out["status"], "success")
        self.assertAlmostEqual(out["metrics"]["timing_us"], 5.0)
        self.assertAlmostEqual(out["metrics"]["energy_uj"], 0.16)
        self.assertAlmostEqual(out["metrics"]["area_mm2"], 0.4)

    def test_synthesis_alone_gives_neither_latency_nor_energy(self):
        out = self.evaluate(reply(SYNTHESIS), simulate=False)
        self.assertEqual(out["metrics"], {"area_mm2": 0.4, "timing_us": None, "energy_uj": None})
        self.assertEqual(set(out["reasons"]), {"timing_us", "energy_uj"})
        self.assertFalse(self.remote.call_args[1]["run_path3"])

    def test_without_simulated_activity_there_is_no_energy(self):
        """The power of the synthesis report assumes a switching rate, so it is not used instead."""
        out = self.evaluate(reply({**SYNTHESIS, "execution_cycles": 1000, "power_source": None}))
        self.assertAlmostEqual(out["metrics"]["timing_us"], 5.0)
        self.assertIsNone(out["metrics"]["energy_uj"])
        self.assertIn("energy_uj", out["reasons"])

    def test_a_failed_job_has_a_reason_and_no_metrics(self):
        out = self.evaluate(reply(SYNTHESIS, status="timing_violated", reason="slack -0.1 ns"))
        self.assertEqual((out["status"], out["eda_status"], out["reason"]), ("failed", "timing_violated", "slack -0.1 ns"))
        self.assertEqual(set(out["metrics"].values()), {None})
        self.assertEqual(out["server"]["area_um2"], 400000.0)

    def test_an_unreachable_server_is_a_failure_not_a_crash(self):
        out = self.evaluate(EDAClientError("no answer"))
        self.assertEqual((out["status"], out["eda_status"], out["reason"]), ("failed", "network_error", "no answer"))

    def test_another_reply_format_is_refused(self):
        out = self.evaluate(reply({**SYNTHESIS, **SIMULATION}, version=2))
        self.assertEqual(out["status"], "failed")
        self.assertIn("version 2", out["reason"])

    def test_the_parameters_reach_the_server_unchanged(self):
        params = {"hd_dim": 1024, "top_module": "other"}
        out = self.evaluate(reply(SYNTHESIS), simulate=False, params=params)
        self.assertEqual(self.remote.call_args[0][0], params)
        self.assertEqual(out["scope"], "other")


if __name__ == "__main__":
    unittest.main()
