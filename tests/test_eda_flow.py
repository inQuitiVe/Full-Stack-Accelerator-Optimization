"""Tests of the client-server flow, run against fake EDA tools (tests/fake_eda).

They check the plumbing: parameters in, generated files, tool runs, parsed reports,
metrics out. They do not check any synthesis or simulation result.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workspace"))

from dse_framework.evaluators.path2_hardware import _stitch_metrics  # noqa: E402
from dse_framework.network.eda_client import _send_and_receive, evaluate_remote  # noqa: E402

RESULTS = json.loads((ROOT / "results" / "dse_merged_p1p2p3.json").read_text())["results"]
PARAMS = RESULTS[0]["params"]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerFlow(unittest.TestCase):
    """Each test starts its own server in a temporary copy of the server files."""

    def start(self, **env):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copytree(ROOT / "eda_server_scripts", self.dir / "eda_server_scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        # The hardware project is not in this repository; the fake tools need only its folders and file names.
        for name in ("include", "tb"):
            (self.dir / "fsl-hd" / "verilog" / name).mkdir(parents=True)
        for name in ("tb_core_timing.sv", "tb_hd_top_timing.sv"):
            (self.dir / "fsl-hd" / "verilog" / "tb" / name).touch()
        self.reports = self.dir / "fsl-hd" / "reports"
        self.port, self.job = free_port(), 0
        log = open(self.dir / "server.log", "w")
        self.addCleanup(log.close)
        server = subprocess.Popen(
            [sys.executable, str(self.dir / "eda_server_scripts" / "eda_server.py")], stdout=log, stderr=log,
            env={**os.environ, "PATH": f"{ROOT / 'tests' / 'fake_eda'}{os.pathsep}{os.environ['PATH']}",
                 "EDA_PORT": str(self.port), **env})
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        for _ in range(100):
            try:
                return self.send({"action": "status", "job_id": 0})
            except OSError:
                time.sleep(0.05)
        self.fail("server did not start")

    def send(self, payload):
        return _send_and_receive("127.0.0.1", self.port, payload, 5)

    def run_job(self, params, path3=False):
        self.job += 1
        return evaluate_remote(params, self.job, "127.0.0.1", self.port, poll_interval=0.05, timeout=30, run_path3=path3)

    def test_synthesis_then_simulation(self):
        self.start()
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["metrics"], {"area_um2": 2048.5, "timing_slack_ns": 0.5, "clock_period_ns": 5.0,
                                             "dynamic_power_mw": 2.5, "leakage_power_mw": 0.5})
        result = self.run_job(PARAMS, path3=True)
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["metrics"]["execution_cycles"], 1000)

    def test_every_recorded_design_is_accepted(self):
        self.start()
        unique = {json.dumps(r["params"], sort_keys=True) for r in RESULTS}
        for text in unique:
            params = json.loads(text)
            result = self.run_job(params)
            self.assertEqual(result["status"], "success", result)
            self.assertAlmostEqual(result["metrics"]["clock_period_ns"], 1e9 / params["frequency"], places=3)
            self.assertEqual(result["metrics"]["area_um2"], params["hd_dim"] + 0.5)

    def test_failed_synthesis_does_not_return_old_reports(self):
        self.start(FAKE_DC="crash")
        self.reports.mkdir()
        for name, text in {"report_area.rpt": "Total cell area: 1.0", "report_timing.rpt": "slack (MET) 1.0",
                           "report_power.rpt": "Total Dynamic Power = 1.0 mW\nCell Leakage Power = 1.0 mW"}.items():
            (self.reports / name).write_text(text)
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("make synth failed", result["reason"])

    def test_timing_violation_stops_the_flow(self):
        self.start(FAKE_DC="violated")
        self.assertEqual(self.run_job(PARAMS)["status"], "timing_violated")

    def test_failed_simulation_is_an_error(self):
        self.start(FAKE_VCS="crash")
        self.assertEqual(self.run_job(PARAMS)["status"], "success")
        self.assertIn("make sim failed", self.run_job(PARAMS, path3=True)["reason"])

    def test_simulation_needs_the_same_design(self):
        self.start()
        self.assertIn("run Path 2", self.run_job(PARAMS, path3=True)["reason"])
        self.run_job(PARAMS)
        self.assertIn("run Path 2", self.run_job({**PARAMS, "hd_dim": 4096}, path3=True)["reason"])

    def test_shell_commands_in_parameters_are_rejected(self):
        self.start()
        marker = self.dir / "injected"
        for key in ("synth_mode", "top_module"):
            result = self.run_job({**PARAMS, key: f'fast"; touch {marker}; echo "'})
            self.assertEqual(result["status"], "error", result)
            self.assertIn("invalid synth_mode", result["reason"])
        self.assertFalse(marker.exists())

    def test_invalid_design_is_rejected(self):
        self.start()
        self.assertIn("too large", self.run_job({**PARAMS, "hd_dim": 8192})["reason"])


class Units(unittest.TestCase):
    def test_energy_is_in_microjoules(self):
        asic = {"clock_period_ns": 5.0, "dynamic_power_mw": 100.0, "leakage_power_mw": 0.0, "area_um2": 1e6}
        rram = {"rram_energy_uj": 0.0, "rram_delay_us": 0.0, "rram_area_mm2": 0.0}
        # 100 mW for 2000 cycles of 5 ns = 100 mW * 10 us = 1 uJ
        out = _stitch_metrics(asic, rram, execution_cycles=2000)
        self.assertAlmostEqual(out["energy_uj"], 1.0)
        self.assertAlmostEqual(out["timing_us"], 10.0)
        self.assertAlmostEqual(out["area_mm2"], 1.0)


if __name__ == "__main__":
    unittest.main()
