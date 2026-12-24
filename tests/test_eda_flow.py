"""Tests of the client-server flow, run against fake EDA tools (tests/fake_eda).

They check the plumbing: parameters in, generated files, tool runs, parsed reports,
metrics out. They do not check any synthesis or simulation result.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import hashlib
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

from dse_framework.network.eda_client import _send_and_receive, evaluate_remote  # noqa: E402

RESULTS = json.loads((ROOT / "results" / "dse_merged_p1p2p3.json").read_text())["results"]
PARAMS = RESULTS[0]["params"]                       # the recorded base point: hd_dim 2048, 8 x 8 encoder
OTHER = dict(PARAMS, frequency=int(2.5e8))          # another design

# The hardware project is not in this repository. The fake one holds what the interface asks for
# (docs/hardware_interface.md) and no hardware.
FLOW_CONFIG_TCL = "set fso_allowed_black_boxes {%s}\n"
FLOW_CONFIG_MK = "SIM_TOP := tb_top\nSIM_TB := verilog/tb/tb_top.sv\nSIM_MODELS := cells.v\nSIM_WRAPPERS := verilog/hdl/mem_a.sv\n"
LINK_5 = "Warning: Unable to resolve reference 'cnn_front_end' in 'top'. (LINK-5)\n"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerFlow(unittest.TestCase):
    """Each test starts its own server in a temporary copy of the server files."""

    def start(self, black_boxes="", **env):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copytree(ROOT / "eda_server_scripts", self.dir / "eda_server_scripts",
                        ignore=shutil.ignore_patterns("__pycache__", "synth_dse.tcl"))
        self.hw = self.dir / "hardware"
        for name in ("hdl", "include", "tb"):
            (self.hw / "verilog" / name).mkdir(parents=True)
        (self.hw / "flow_config.tcl").write_text(FLOW_CONFIG_TCL % black_boxes)
        (self.hw / "flow_config.mk").write_text(FLOW_CONFIG_MK)
        self.reports = self.hw / "reports"
        self.port = free_port()
        log = open(self.dir / "server.log", "w")
        self.addCleanup(log.close)
        self.server = server = subprocess.Popen(
            [sys.executable, str(self.dir / "eda_server_scripts" / "eda_server.py")], stdout=log, stderr=log,
            env={**os.environ, "PATH": f"{ROOT / 'tests' / 'fake_eda'}{os.pathsep}{os.environ['PATH']}",
                 "EDA_PORT": str(self.port), "FSO_HW_DIR": str(self.hw), **env})
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        deadline = time.monotonic() + 60       # a loaded machine can take seconds to start Python
        while time.monotonic() < deadline:
            if server.poll() is not None:
                break
            try:
                return self.send({"action": "status", "job_id": 0})
            except OSError:
                time.sleep(0.05)
        log.flush()
        self.fail("server did not start: " + (self.dir / "server.log").read_text()[-2000:])

    def send(self, payload):
        return _send_and_receive("127.0.0.1", self.port, payload, 5)

    def run_job(self, params, path3=False):
        return evaluate_remote(params, "127.0.0.1", self.port, poll_interval=0.05, timeout=120, run_path3=path3)

    def assert_metrics(self, metrics, expected):
        self.assertEqual({key: metrics.get(key) for key in expected}, expected)

    def test_synthesis_then_simulation(self):
        self.start()
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "success", result)
        synthesis = {"area_um2": 2048.5, "timing_slack_ns": 0.5, "clock_period_ns": 5.0,
                     "dynamic_power_mw": 2.5, "leakage_power_mw": 0.5}
        self.assert_metrics(result["metrics"], synthesis)
        self.assert_metrics(result["metrics"], {"synth_log_error_count": 0, "synth_log_warning_count": 1,
                                                "rtl_config_class": "variant", "timing_met": True})
        result = self.run_job(PARAMS, path3=True)
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["metrics"]["execution_cycles"], 1000)
        # The simulation log of the fake tool has no clock period: the synthesis value must survive.
        self.assert_metrics(result["metrics"], synthesis)
        # The testbench checked its prediction and reports where the cycles went.
        self.assert_metrics(result["metrics"], {
            "tb_result": "PASS", "cycles_load_features": 80, "cycles_search": 905, "cycles_predict": 13,
            "cycles_readout": 2, "cycles_compute": 920, "cycles_preload": 132, "cycles_encode": 1544,
            "cycles_load": 1120, "ofifo_words": 65, "hv_bits": 4096})
        # Power with the simulated activity is kept beside the synthesis estimate, not instead of it.
        self.assert_metrics(result["metrics"], {
            "power_source": "saif", "sim_dynamic_power_mw": 8.0, "sim_leakage_power_mw": 0.02,
            "saif_window_cycles": 1004.0, "saif_annotated_nets_pct": 99.5, "saif_annotated_pins_pct": 100.0})
        self.assertNotIn("energy_per_inference_nj", result["metrics"])   # no clock period in the log
        self.assertEqual((self.reports / "initreg.cfg").read_text().splitlines(), [
            "defaultvalue x", "tree tb_top.dut 0 0", "instance tb_top.dut.u_mem.u_macro x"])
        contents = (self.hw / "XX1N00ABC256X32M4DEF_initial.cde").read_text().split()
        self.assertEqual((len(contents), set(contents)), (256, {"00000000"}))

    def test_simulation_clock_and_energy(self):
        self.start(FAKE_VCS="clock")
        self.assertEqual(self.run_job(PARAMS)["status"], "success")
        result = self.run_job(PARAMS, path3=True)
        self.assertEqual(result["status"], "success", result)
        self.assert_metrics(result["metrics"], {"clock_period_ns": 5.0, "sim_clock_period_ns": 5.0})
        # (8.0 + 0.02) mW x 1000 cycles x 5 ns
        self.assertAlmostEqual(result["metrics"]["energy_per_inference_nj"], 40.1, places=6)

    def test_power_without_the_simulated_activity_is_refused(self):
        """Design Compiler reports a power from its default activity when it finds no net in the activity file."""
        for mode, text in (("unmatched", "0.00% of the nets"), ("partial", "50.00% of the nets"),
                           ("uncounted", "report_saif.rpt")):
            with self.subTest(mode=mode):
                self.start(FAKE_VCS="clock", FAKE_SAIF=mode)
                self.assertEqual(self.run_job(PARAMS)["status"], "success")
                result = self.run_job(PARAMS, path3=True)
                self.assertEqual(result["status"], "error", result)
                self.assertIn(text, result["reason"])
                self.assertNotIn("energy_per_inference_nj", result["metrics"])
                self.assertEqual(result["metrics"]["area_um2"], 2048.5)      # the synthesis result stays

    def test_wrong_prediction_fails_the_job(self):
        """VCS exits 0 after $fatal: the verdict is in the log."""
        for mode, text in (("fail", "prediction mismatch"), ("timeout", "TIMEOUT")):
            with self.subTest(mode=mode):
                self.start(FAKE_VCS=mode)
                self.assertEqual(self.run_job(PARAMS)["status"], "success")
                result = self.run_job(PARAMS, path3=True)
                self.assertEqual(result["status"], "error", result)
                self.assertIn("make sim failed", result["reason"])
                self.assertIn(text, (self.reports / "vcs_simulation.log").read_text())
                self.assertNotIn("execution_cycles", result.get("metrics") or {})
                # The reply says what the testbench reported, and keeps the synthesis result.
                self.assertIn(text, result["reason"])
                self.assertEqual(result["metrics"]["area_um2"], 2048.5)

    def test_reply_names_the_corner_of_each_power_number(self):
        """The synthesis estimate and the activity-based power come from different libraries."""
        self.start()
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "success", result)
        self.assert_metrics(result["metrics"], {"operating_condition": "slow"})
        result = self.run_job(PARAMS, path3=True)
        self.assertEqual(result["status"], "success", result)
        self.assert_metrics(result["metrics"], {"operating_condition": "slow",
                                                "power_operating_condition": "typical"})

    def test_summary_of_the_synthesis_script_reaches_the_reply(self):
        self.start()
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "success", result)
        summary = result["provenance"]["synth_summary"]
        self.assertEqual({key: summary.get(key) for key in ("corner", "hold_violating_paths", "unconstrained_endpoints")},
                         {"corner": "ss", "hold_violating_paths": "256", "unconstrained_endpoints": "133"})
        # Instance names of the design stay on the server.
        self.assertNotIn("critical_path_start", summary)
        self.assertNotIn("secret_reg", json.dumps(result))
        simulated = self.run_job(PARAMS, path3=True)
        self.assertEqual(simulated["provenance"]["synth_summary"], summary)

    def test_failed_status_of_the_synthesis_script_fails_the_job(self):
        """The script can end with exit code 0 and a status file that says FAILED."""
        self.start(FAKE_DC_STATUS="STATUS=FAILED the tool issued 1 error message(s) at the end of the run")
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("STATUS=FAILED the tool issued 1 error message(s)", result["reason"])
        self.assertNotIn("execution_cycles", self.run_job(PARAMS, path3=True).get("metrics") or {})

    def test_simulation_without_a_verdict_gives_no_cycle_count(self):
        """A testbench that does not check its result cannot support a number."""
        self.start(FAKE_VCS="legacy")
        result = self.run_job(PARAMS, path3=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("make sim failed", result["reason"])
        self.assertNotIn("execution_cycles", result["metrics"])
        self.assertEqual(result["metrics"]["area_um2"], 2048.5)     # the synthesis result is kept

    def test_every_recorded_design_is_accepted(self):
        self.start()
        for text in sorted({json.dumps(r["params"], sort_keys=True) for r in RESULTS}):
            params = json.loads(text)
            result = self.run_job(params)
            self.assertEqual(result["status"], "success", result)
            self.assertAlmostEqual(result["metrics"]["clock_period_ns"], 1e9 / params["frequency"], places=3)
            self.assertEqual(result["metrics"]["area_um2"], params["hd_dim"] + 0.5)

    def test_link_errors_in_the_synthesis_log_fail_the_job(self):
        """Design Compiler keeps going after a link error and still writes reports."""
        self.start(FAKE_DC="link_error")
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("LINK-3", result["reason"])
        self.assertIn("block_a", result["reason"])
        self.assert_metrics(result["metrics"], {"synth_log_error_count": 3, "synth_log_warning_count": 2})
        self.assertNotIn("area_um2", result["metrics"])
        self.assertTrue((self.reports / "report_area.rpt").exists(), "the fake tool did write reports")
        # The netlist of a failed synthesis is not simulated: the job synthesizes again and fails again.
        result = self.run_job(PARAMS, path3=True)
        self.assertIn("LINK-3", result["reason"])
        self.assertFalse((self.reports / "vcs_simulation.log").exists())

    def test_unresolved_reference_fails_unless_it_is_an_allowed_black_box(self):
        log = Path(tempfile.mkdtemp()) / "dc.log"
        self.addCleanup(shutil.rmtree, str(log.parent))
        log.write_text("                Version T-0000.00 for test\n" + LINK_5)
        self.start(FAKE_DC_LOG=str(log))
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("cnn_front_end in top", result["reason"])

    def test_allowed_black_box_is_counted_but_accepted(self):
        log = Path(tempfile.mkdtemp()) / "dc.log"
        self.addCleanup(shutil.rmtree, str(log.parent))
        log.write_text("                Version T-0000.00 for test\n" + LINK_5)
        self.start(FAKE_DC_LOG=str(log), black_boxes="cnn_front_end")
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "success", result)
        self.assert_metrics(result["metrics"], {"synth_log_error_count": 0, "synth_log_warning_count": 1})
        self.assertEqual(result["provenance"]["synth_log_unresolved_references"], ["cnn_front_end in top"])

    def test_silent_synthesis_log_fails_the_job(self):
        self.start(FAKE_DC="silent")
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("synthesis log is empty", result["reason"])

    def test_errors_inside_a_report_fail_the_job(self):
        self.start(FAKE_DC="report_error")
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("report files", result["reason"])

    def test_reply_carries_provenance(self):
        self.start()
        (self.hw / "verilog" / "hdl" / "secret_block.sv").write_text("CONTENT-MUST-STAY-ON-THE-SERVER\n")
        result = self.run_job(PARAMS)
        self.assertEqual(result["status"], "success", result)
        provenance = result["provenance"]
        header = (self.hw / "verilog" / "include" / "config_macros.svh").read_bytes()
        tcl = (self.dir / "eda_server_scripts" / "dc" / "synth_dse.tcl").read_bytes()
        self.assertEqual(provenance["header_sha256"], hashlib.sha256(header).hexdigest())
        self.assertEqual(provenance["tcl_sha256"], hashlib.sha256(tcl).hexdigest())
        self.assertEqual(provenance["schema_version"], 3)
        self.assertEqual(provenance["rtl_config_class"], "variant")
        self.assertEqual(provenance["rtl_hdl_file_count"], 1)
        self.assertRegex(provenance["rtl_hdl_sha256"], "^[0-9a-f]{64}$")
        self.assertRegex(provenance["server_scripts_sha256"], "^[0-9a-f]{64}$")
        self.assertIn("server_git_commit", provenance)
        self.assertEqual(provenance["tool_versions"]["dc_shell"], "T-0000.00")
        self.assertEqual(provenance["synth_log_error_count"], 0)
        self.assertEqual(provenance["clock_period_ns"], 5.0)
        self.assertEqual(provenance["macros"]["ENC_OUTPUTS_NUM"], 8)
        self.assertIn("inner_dim", provenance["params_without_rtl_effect"])
        for key in ("submitted_at_utc", "started_at_utc", "finished_at_utc"):
            self.assertRegex(provenance[key], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertGreaterEqual(provenance["synth_elapsed_s"], 0)
        text = json.dumps(result)
        self.assertNotIn("CONTENT-MUST-STAY", text)
        self.assertNotIn("secret_block", text)
        self.assertNotIn(str(self.dir), text)
        simulated = self.run_job(PARAMS, path3=True)
        self.assertEqual(simulated["provenance"]["netlist_sha256"], provenance["netlist_sha256"])
        self.assertEqual(simulated["provenance"]["synth_job_id"], provenance["job_id"])
        self.assertGreater(simulated["provenance"]["job_id"], provenance["job_id"])
        self.assertGreaterEqual(simulated["provenance"]["sim_elapsed_s"], 0)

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

    def test_simulation_is_of_its_own_design_when_jobs_interleave(self):
        """Another client's synthesis between Path 2 and Path 3 replaces the netlist on disk."""
        self.start(FAKE_VCS="clock")
        first = self.run_job(PARAMS)
        self.run_job(OTHER)
        result = self.run_job(PARAMS, path3=True)
        self.assertEqual(result["status"], "success", result)
        self.assert_metrics(result["metrics"], {"clock_period_ns": 5.0, "sim_clock_period_ns": 5.0})
        self.assertNotEqual(result["provenance"]["synth_job_id"], first["provenance"]["job_id"])
        # The netlist is now the right one and is reused.
        again = self.run_job(PARAMS, path3=True)
        self.assertEqual(again["provenance"]["synth_job_id"], result["provenance"]["job_id"])

    def test_two_clients_never_share_a_job_id(self):
        self.start()
        ids = [self.send({"action": "submit", "job_id": 0, "params": params})["job_id"] for params in (PARAMS, OTHER)]
        self.assertEqual(len(set(ids)), 2)

    def test_timeout_stops_the_tool_and_not_only_make(self):
        """A synthesis left running holds the license and writes into the reports of the next job."""
        for limit in ("2", "10", "25"):     # on a busy machine the tool may not have started when the time is up
            self.start(FAKE_DC="hang", EDA_TOOL_TIMEOUT=limit)
            result = self.run_job(PARAMS)
            self.assertEqual(result["status"], "timeout", result)
            if (self.reports / "child.pid").exists():
                break
        self.assert_child_ends()

    def test_stopping_the_server_stops_the_tool(self):
        self.start(FAKE_DC="hang")
        self.send({"action": "submit", "params": PARAMS})
        deadline = time.monotonic() + 60
        while not (self.reports / "child.pid").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.server.terminate()
        self.server.wait(timeout=30)
        self.assert_child_ends()

    def assert_child_ends(self):
        """The process that the fake synthesis started is gone."""
        pid = int((self.reports / "child.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            for _ in range(200):
                os.kill(pid, 0)
                time.sleep(0.05)

    def test_malformed_messages_get_an_answer(self):
        self.start()
        for message in ([1, 2], {"action": "submit"}, {"action": "submit", "params": 3}, {"action": "nothing"},
                        {"action": "submit", "params": PARAMS, "run_path3": "false"}, {"action": "status"}):
            self.assertEqual(self.send(message)["status"], "error", message)
        self.assertEqual(self.run_job(PARAMS)["status"], "success")

    def test_shell_commands_in_parameters_are_rejected(self):
        self.start()
        marker = self.dir / "injected"
        for key in ("synth_mode", "top_module"):
            result = self.run_job({**PARAMS, key: f'fast"; touch {marker}; echo "'})
            self.assertEqual(result["status"], "error", result)
            self.assertIn(key, result["reason"])
        self.assertFalse(marker.exists())

    def test_design_the_core_cannot_be_built_with_is_refused(self):
        self.start()
        result = self.run_job({**PARAMS, "encoder_y_dim": 12})
        self.assertEqual(result["status"], "error")
        self.assertIn("must be one of 8, 16, 32", result["reason"])
        self.assertFalse(self.reports.exists(), "a refused design must not start a tool")

    def test_missing_hardware_project_is_named(self):
        self.start()
        (self.hw / "flow_config.mk").unlink()
        self.assertIn("no hardware project", self.run_job(PARAMS)["reason"])


if __name__ == "__main__":
    unittest.main()
