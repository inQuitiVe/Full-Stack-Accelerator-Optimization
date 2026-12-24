"""Tests of the experiment list, of run_experiments.py and of the provenance in its records.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import contextlib
import io
import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workspace"))
sys.path.insert(0, str(ROOT / "eda_server_scripts"))

import json_to_svh  # noqa: E402
import run_experiments as rx  # noqa: E402
from dse_framework import provenance  # noqa: E402

CONFIG = {"seed": 7, "data": {"dataset": "mnist"}, "training": {"cnn_epochs": 1}, "hardware": {"type": "cimloop"}}
SOFTWARE = {"accuracy": 0.9, "energy_uj": 50.0, "timing_us": 100.0, "area_mm2": 500.0}


def hardware_result(status="success", eda_status="success", reason=None):
    return {"status": status, "eda_status": eda_status, "reason": reason, "scope": "hd_top", "sources": {}, "reasons": {},
            "metrics": {"area_mm2": 0.4, "timing_us": 5.0, "energy_uj": 0.16}, "server": {"area_um2": 4e5},
            "provenance": {"schema_version": 3, "netlist_sha256": "ab"}}


class ExperimentList(unittest.TestCase):
    def test_every_design_can_be_built(self):
        for name in rx.experiments.SETS:
            for design in rx.designs([name]):
                json_to_svh._derive_macros(design["params"])

    def test_every_change_is_a_parameter_of_the_hardware_or_of_the_synthesis(self):
        """Otherwise a set would evaluate the same circuit several times."""
        known = set(json_to_svh.RTL_PARAMS) | set(json_to_svh.FLOW_PARAMS)
        for name, (about, changes) in rx.experiments.SETS.items():
            self.assertTrue(about)
            for change in changes:
                self.assertLessEqual(set(change), known, name)

    def test_a_set_has_no_design_twice(self):
        for name, (_, changes) in rx.experiments.SETS.items():
            self.assertEqual(len(rx.designs([name])), len(changes), name)

    def test_the_frequency_set_has_different_frequencies(self):
        self.assertEqual(len({d["params"]["frequency"] for d in rx.designs(["frequency"])}), 7)

    def test_a_design_of_several_sets_is_evaluated_once(self):
        found = [d for d in rx.designs(["reference", "encoder", "frequency"]) if "reference" in d["sets"]]
        self.assertEqual([d["sets"] for d in found], [["reference", "encoder", "frequency"]])

    def test_unknown_set(self):
        with self.assertRaisesRegex(ValueError, "available: reference"):
            rx.designs(["frequenzy"])


class Run(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = os.path.join(tmp.name, "out.json")
        self.seeds, self.jobs = [], []

    def run_designs(self, params, paths, software=None, hardware=None, config=CONFIG, **options):
        def path1(p, data, *args, **kwargs):
            self.assertEqual(data["seed"], config["seed"])
            return dict((software or (lambda p: SOFTWARE))(p))

        def evaluate(p, simulate, **kwargs):
            self.jobs.append((p, simulate))
            return (hardware or (lambda p: hardware_result()))(p)

        return rx.run([{"sets": ["t"], "params": p} for p in params], paths, config, self.output,
                      path1=path1, hardware=evaluate, set_seed=self.seeds.append, **options)

    def stored(self):
        with open(self.output, encoding="utf-8") as f:
            return json.load(f)

    def test_the_two_systems_stay_apart(self):
        record = self.run_designs([{"a": 1}], [1, 3])[0]
        self.assertEqual(record["software"]["area_mm2"], 500.0)
        self.assertEqual(record["hardware"]["metrics"]["area_mm2"], 0.4)
        self.assertNotIn("area_mm2", record)

    def test_hardware_only_does_not_run_the_software_model(self):
        record = self.run_designs([{"a": 1}], [2], software=lambda p: self.fail("Path 1 ran"))[0]
        self.assertIsNone(record["software"])
        self.assertEqual(self.jobs, [({"a": 1}, False)])

    def test_below_the_threshold_there_is_no_hardware_job(self):
        for accuracy in (0.4, float("nan")):
            record = self.run_designs([{"a": 1}], [1, 3], software=lambda p: {**SOFTWARE, "accuracy": accuracy},
                                      accuracy_threshold=0.5)[0]
            self.assertEqual(record["status"], "below_accuracy_threshold")
        self.assertEqual(self.jobs, [])

    def test_failures_keep_their_reason_and_the_run_goes_on(self):
        def hardware(p):
            if p["a"] == 1:
                return hardware_result("failed", "timing_violated", "slack -0.1 ns")
            if p["a"] == 2:
                raise RuntimeError("lost")
            return hardware_result()
        records = self.run_designs([{"a": 1}, {"a": 2}, {"a": 3}], [3], hardware=hardware)
        self.assertEqual([(r["status"], r["reason"]) for r in records],
                         [("hardware_failed", "timing_violated: slack -0.1 ns"), ("hardware_failed", "RuntimeError: lost"),
                          ("success", None)])

    def test_an_interrupted_run_keeps_what_it_has_and_can_be_resumed(self):
        def interrupted(p):
            if p["a"] == 2:
                raise KeyboardInterrupt
            return hardware_result()
        with self.assertRaises(KeyboardInterrupt):
            self.run_designs([{"a": 1}, {"a": 2}, {"a": 3}], [3], hardware=interrupted)
        self.assertEqual([r["params"] for r in self.stored()["results"]], [{"a": 1}])
        self.assertFalse(self.stored()["meta"]["finished"])
        self.jobs = []
        self.run_designs([{"a": 1}, {"a": 2}, {"a": 3}], [3], resume=True)
        self.assertEqual([p["a"] for p, _ in self.jobs], [2, 3])
        self.assertEqual(sorted(r["params"]["a"] for r in self.stored()["results"]), [1, 2, 3])
        self.assertTrue(self.stored()["meta"]["finished"])

    def test_resume_repeats_a_failed_design(self):
        self.run_designs([{"a": 1}], [3], hardware=lambda p: hardware_result("failed", "error", "x"))
        self.jobs = []
        records = self.run_designs([{"a": 1}], [3], resume=True)
        self.assertEqual((len(self.jobs), [r["status"] for r in records]), (1, ["success"]))

    def test_resume_refuses_results_of_other_settings(self):
        """Otherwise one file holds designs trained in different ways, under the settings of the last run."""
        self.run_designs([{"a": 1}], [1])
        before = self.stored()
        for change, name in (({"seed": 8}, "seed"), ({"training": {"cnn_epochs": 10}}, "training"),
                             ({"data": {"dataset": "cifar10"}}, "data"), ({"hardware": {"type": "timeloop"}}, "hardware")):
            with self.subTest(setting=name):
                with self.assertRaisesRegex(ValueError, r"other settings \(%s\)" % name):
                    self.run_designs([{"a": 1}, {"a": 2}], [1], config={**CONFIG, **change}, resume=True,
                                     software=lambda p: self.fail("a design was evaluated"))
                self.assertEqual(self.stored(), before)

    def test_resume_refuses_results_of_other_paths(self):
        self.run_designs([{"a": 1}], [2])
        before = self.stored()
        with self.assertRaisesRegex(ValueError, r"other settings \(paths\)"):
            self.run_designs([{"a": 1}], [3], resume=True)
        self.assertEqual(self.stored(), before)

    def test_resume_of_hardware_results_ignores_the_training_settings(self):
        """Paths 2 and 3 train nothing, and the command line gives them no settings."""
        self.run_designs([{"a": 1}], [3])
        self.jobs = []
        self.run_designs([{"a": 1}, {"a": 2}], [3], config={}, resume=True)
        self.assertEqual([p["a"] for p, _ in self.jobs], [2])

    def test_every_design_is_trained_with_the_same_seed(self):
        self.run_designs([{"a": 1}, {"a": 2}], [1])
        self.assertEqual(self.seeds, [7, 7])

    def test_a_record_says_where_it_came_from(self):
        record = self.run_designs([{"a": 1}], [3])[0]
        self.assertEqual(record["schema_version"], 3)
        self.assertEqual(record["provenance"]["server"]["netlist_sha256"], "ab")
        self.assertEqual(record["provenance"]["seed"], 7)
        self.assertIn("record_started_at_utc", record["provenance"])


class CommandLine(unittest.TestCase):
    def test_path_3_contains_path_2(self):
        self.assertEqual(rx.parse_paths("1,2,3"), [1, 3])
        self.assertEqual(rx.parse_paths("2"), [2])

    def test_unknown_paths_are_refused(self):
        for text in ("", "4", "one"):
            with self.assertRaises(rx.argparse.ArgumentTypeError):
                rx.parse_paths(text)


    def test_a_refused_resume_is_a_usage_error(self):
        """The command ends with the reason, not with a traceback."""
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "out.json")
            rx.write_results(output, {}, [{"params": {"a": 1}, "paths": [2], "status": "success", "provenance": {}}])
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as stop:
                rx.main(["--set", "reference", "--paths", "3", "--resume", "-o", output])
            self.assertEqual(stop.exception.code, 2)
            self.assertIn("other settings (paths)", errors.getvalue())


class Commit(unittest.TestCase):
    def test_commit_from_the_environment_when_git_is_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"FSO_GIT_COMMIT": "abc123"}):
                state = provenance.git_state(Path(tmp))
            self.assertEqual(state["repo_git_commit"], "abc123")
            self.assertIn("FSO_GIT_COMMIT", state["repo_git_commit_source"])

    def test_a_missing_commit_is_stated_not_invented(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"FSO_GIT_COMMIT": ""}):
            state = provenance.git_state(Path(tmp))
        self.assertIsNone(state["repo_git_commit"])
        self.assertIn("no git checkout", state["repo_git_reason"])


if __name__ == "__main__":
    unittest.main()
