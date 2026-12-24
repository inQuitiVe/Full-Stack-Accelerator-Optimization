"""Tests of the exploration loop: what is proposed, what is measured, and what the optimizer is told.

Most tests replace Ax with a recorder (fake_ax.py). `RealLibraries` runs the loop with Ax and
BoTorch and is skipped where they are not installed; they are in the Docker image of the flow.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import copy
import logging
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workspace"))
sys.path.insert(0, str(ROOT / "tests"))

from dse_framework.core_algorithm import bo_engine  # noqa: E402
from fake_ax import Recorder  # noqa: E402

try:
    import ax  # noqa: F401
    import botorch  # noqa: F401
    HAS_AX = True
except ImportError:
    HAS_AX = False

REFERENCE = {"software_model": {"energy_uj": 200, "timing_us": 400, "area_mm2": 1000},
             "hd_core": {"energy_uj": 1.0, "timing_us": 50, "area_mm2": 0.5}}
SOFTWARE = {"accuracy": 0.9, "energy_uj": 50.0, "timing_us": 100.0, "area_mm2": 500.0}


def hardware_result(**metrics):
    return {"status": "success", "eda_status": "success", "reason": None, "provenance": {"schema_version": 3},
            "server": {"area_um2": 4e5}, "metrics": {"area_mm2": 0.4, "timing_us": 10.0, "energy_uj": 0.25, **metrics}}


class Quiet(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)


class Plan(unittest.TestCase):
    def test_sobol_first_then_botorch(self):
        self.assertEqual(bo_engine.generation_plan(num_sobol=3, num_iterations=5),
                         ["sobol", "sobol", "sobol", "botorch", "botorch"])

    def test_loop_that_never_leaves_sobol_is_an_error(self):
        """10 / 2 were the values of conf/config.yaml until this check existed."""
        for sobol, total in ((10, 2), (5, 5)):
            with self.assertRaisesRegex(ValueError, "never leaves Sobol"):
                bo_engine.generation_plan(sobol, total)
        self.assertEqual(bo_engine.generation_plan(10, 2, allow_sobol_only=True), ["sobol", "sobol"])

    def test_no_iterations_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "num_epochs"):
            bo_engine.generation_plan(num_sobol=3, num_iterations=0)

    def test_committed_config_reaches_botorch(self):
        text = (ROOT / "workspace" / "conf" / "config.yaml").read_text()
        trials, epochs = (int(re.search(r"^\s*%s:\s*(\d+)" % name, text, re.MULTILINE).group(1))
                          for name in ("num_trials", "num_epochs"))
        self.assertIn("botorch", bo_engine.generation_plan(trials, epochs))


class Scale(unittest.TestCase):
    def test_a_value_does_not_depend_on_earlier_values(self):
        """The scale used to be the largest value so far: 100, 200, 300 and 400 all became 1.0."""
        reference = {"energy_uj": 200.0}
        self.assertEqual([bo_engine.scaled({"energy_uj": v}, reference)["energy_uj"] for v in (100, 200, 300, 400)],
                         [0.5, 1.0, 1.5, 2.0])

    def test_accuracy_is_not_scaled(self):
        self.assertEqual(bo_engine.scaled({"accuracy": 0.9}, {"energy_uj": 200.0}), {"accuracy": 0.9})

    def test_each_system_has_its_own_reference(self):
        config = {"reference_point": REFERENCE}
        self.assertEqual(bo_engine.reference_point(config, "software")["area_mm2"], 1000)
        self.assertEqual(bo_engine.reference_point(config, "simulation")["area_mm2"], 0.5)
        self.assertEqual(bo_engine.reference_point(config, "synthesis"), {"area_mm2": 0.5})

    def test_a_missing_reference_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "reference_point.hd_core.energy_uj"):
            bo_engine.reference_point({"reference_point": {"hd_core": {"area_mm2": 1}}}, "simulation")


class Loop(Quiet):
    def explore(self, software, hardware=None, proposals=None, sobol=1, use_path2=False, **options):
        """Run the loop: `software` and `hardware` are lists of results, or exceptions to raise."""
        self.ax = Recorder(proposals or [{"i": i} for i in range(100)])
        self.ax.hypervolume = options.pop("hypervolume", self.ax.hypervolume)
        self.jobs, self.saved = [], []
        software, hardware = iter(software), iter(hardware or [])

        def answer(results):
            result = next(results)
            if isinstance(result, Exception):
                raise result
            return result

        def path1(params, *args, **kwargs):
            return answer(software)

        def evaluate_hardware(params, simulate, **kwargs):
            self.jobs.append((params, simulate))
            return answer(hardware)

        config = {"seed": 42, "params_prop": [],
                  "optimization": {"num_trials": sobol, "num_epochs": options.pop("total"), "acqf": "none",
                                   "constraints": {"accuracy": 0.5}, "reference_point": REFERENCE}}
        with mock.patch.dict(sys.modules, self.ax.modules()), \
                mock.patch.object(bo_engine, "_acquisition_class", lambda name: None):
            return bo_engine.run_bo(config, {}, {}, {}, "", evaluate_path1_fn=path1,
                                    evaluate_hardware_fn=evaluate_hardware, use_path2=use_path2,
                                    process_params_prop_fn=lambda space: [],
                                    save_fn=lambda history: self.saved.append(copy.deepcopy(history)), **options)

    def told(self, trial=0):
        return {name: value for name, (value, _) in self.ax.completed[trial].items()}

    def test_directions_and_reference_point(self):
        self.explore([SOFTWARE] * 2, total=2)
        self.assertEqual({name: o.minimize for name, o in self.ax.objectives.items()},
                         {"accuracy": False, "energy_uj": True, "timing_us": True, "area_mm2": True})
        self.assertEqual({name: o.threshold for name, o in self.ax.objectives.items()},
                         {"accuracy": 0.5, "energy_uj": 1.0, "timing_us": 1.0, "area_mm2": 1.0})

    def test_software_values_are_scaled_by_their_reference(self):
        history = self.explore([SOFTWARE] * 2, total=2)
        self.assertEqual(self.told(), {"accuracy": 0.9, "energy_uj": 0.25, "timing_us": 0.25, "area_mm2": 0.5})
        self.assertEqual(history["energy_uj"], [50.0, 50.0])     # the history keeps the units

    def test_the_noise_is_declared_unknown(self):
        self.explore([SOFTWARE] * 2, total=2)
        self.assertEqual({noise for _, noise in self.ax.completed[0].values()}, {None})

    def test_simulation_takes_every_cost_from_the_hd_core(self):
        history = self.explore([SOFTWARE] * 2, [hardware_result()] * 2, total=2, use_path3=True)
        self.assertEqual(self.told(), {"accuracy": 0.9, "energy_uj": 0.25, "timing_us": 0.2, "area_mm2": 0.8})
        self.assertEqual(self.jobs[0], ({"i": 0, "top_module": "hd_top"}, True))
        self.assertEqual(history["path1"][0]["area_mm2"], 500.0)

    def test_synthesis_has_no_latency_or_energy_objective(self):
        self.explore([SOFTWARE] * 2, [hardware_result(timing_us=None, energy_uj=None)] * 2, total=2, use_path2=True)
        self.assertEqual(self.told(), {"accuracy": 0.9, "area_mm2": 0.8})
        self.assertFalse(self.jobs[0][1])

    def test_a_failed_job_is_a_failed_trial_not_a_software_value(self):
        """The loop used to give the optimizer the energy of the software model, 200 times larger."""
        failed = {"status": "failed", "eda_status": "timing_violated", "reason": "slack -0.1", "metrics": {},
                  "server": {}, "provenance": None}
        history = self.explore([SOFTWARE] * 4, [hardware_result(), failed, hardware_result(energy_uj=None),
                                                RuntimeError("lost")], total=4, use_path3=True)
        self.assertEqual(sorted(self.ax.completed), [0])
        self.assertEqual(self.ax.failed, [1, 2, 3])
        self.assertEqual([f["reason"] for f in history["failed"]],
                         ["timing_violated: slack -0.1", "not measured: energy_uj", "RuntimeError: lost"])

    def test_no_hardware_job_below_the_accuracy_constraint(self):
        low, nan = {**SOFTWARE, "accuracy": 0.49}, {**SOFTWARE, "accuracy": float("nan")}
        history = self.explore([low, nan, ValueError("shape"), SOFTWARE], [hardware_result()], total=4, use_path3=True)
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual([f["stage"] for f in history["failed"]], ["accuracy", "accuracy", "path1"])
        self.assertEqual(len(history["param"]), 1)

    def test_a_design_is_not_tried_twice(self):
        """After a failed trial the data is unchanged and a model can propose the same design again."""
        proposals = [{"i": 0}, {"i": 1}, {"i": 1}, {"i": 0}, {"i": 2}] + [{"i": 9}] * 100
        low = {**SOFTWARE, "accuracy": 0.1}
        history = self.explore([SOFTWARE, low, SOFTWARE, SOFTWARE], proposals=proposals, total=4)
        self.assertEqual([p["i"] for p in history["param"]], [0, 2, 9])
        self.assertEqual([f["param"]["i"] for f in history["failed"]], [1])

    def test_the_model_knows_which_designs_failed(self):
        self.explore([SOFTWARE, {**SOFTWARE, "accuracy": 0.1}, SOFTWARE], total=3)
        self.assertEqual(self.ax.pending[:2], [None, None])
        self.assertEqual(self.ax.pending[2], {name: [{"i": 1}] for name in SOFTWARE})
        copies = {id(designs[0]) for designs in self.ax.pending[2].values()}
        self.assertEqual(len(copies), len(SOFTWARE), "Ax changes them in place")

    def test_a_model_that_repeats_itself_is_replaced_by_sampling(self):
        self.explore([SOFTWARE] * 2, proposals=[{"i": 0}] * 4 + [{"i": 1}], total=2)
        self.assertEqual(self.ax.generators, ["sobol", "botorch", "botorch", "botorch", "sobol"])

    def test_the_loop_ends_when_no_design_is_left(self):
        history = self.explore([SOFTWARE] * 9, proposals=[{"i": 0}] * 500, total=9)
        self.assertEqual(len(history["param"]), 1)

    def test_sampling_goes_on_until_a_trial_succeeds(self):
        low = {**SOFTWARE, "accuracy": 0.1}
        history = self.explore([low, low, SOFTWARE, SOFTWARE], total=4, sobol=1)
        self.assertEqual(self.ax.generators, ["sobol", "sobol", "sobol", "botorch"])
        self.assertEqual(history["generator"], ["sobol", "botorch"])

    def test_an_uncomputed_hypervolume_is_none_not_zero(self):
        history = self.explore([SOFTWARE] * 2, total=2, hypervolume=lambda: 1 / 0)
        self.assertEqual(history["hv"], [None, None])

    def test_the_history_is_saved_after_every_trial(self):
        self.explore([SOFTWARE, {**SOFTWARE, "accuracy": 0.1}, SOFTWARE], total=3)
        self.assertEqual([(len(h["param"]), len(h["failed"])) for h in self.saved], [(1, 0), (1, 1), (2, 1)])
        lengths = {len(self.saved[-1][name]) for name in ("param", "accuracy", "hv", "generator", "path1", "hardware")}
        self.assertEqual(lengths, {2})


@unittest.skipUnless(HAS_AX, "Ax / BoTorch are not installed")
class RealLibraries(Quiet):
    def test_the_model_moves_towards_better_designs_and_never_repeats_one(self):
        """12 designs, those with reram_size 64 fail. Each cost has one best value."""
        calls = []

        def path1(params, *args, **kwargs):
            calls.append((params["hd_dim"], params["reram_size"]))
            size = params["hd_dim"] / 4096.0
            return {"accuracy": 0.1 if params["reram_size"] == 64 else 0.5 + 0.4 * size,
                    "energy_uj": 10.0 + 50.0 * size, "timing_us": 100.0 * size + 1.0,
                    "area_mm2": params["reram_size"] * 3.0}

        config = {
            "seed": 42,
            "optimization": {"num_trials": 4, "num_epochs": 7, "acqf": "qNoisyExpectedHypervolumeImprovement",
                             "constraints": {"accuracy": 0.4}, "reference_point": REFERENCE},
            "params_prop": [
                {"name": "hd_dim", "type": "choice", "value_type": "int", "values": [1024, 2048, 3072, 4096]},
                {"name": "reram_size", "type": "choice", "value_type": "int", "values": [64, 128, 256]},
            ],
        }
        history = bo_engine.run_bo(config, {}, {}, {}, "", evaluate_path1_fn=path1,
                                   process_params_prop_fn=lambda props: [dict(p) for p in props])
        self.assertEqual(len(calls), 7)
        self.assertEqual(len(set(calls)), 7)
        self.assertEqual(len(history["param"]) + len(history["failed"]), 7)
        self.assertLessEqual({p["hd_dim"] for p in history["param"]}, {1024, 2048, 3072, 4096})
        self.assertIn("botorch", history["generator"] + [f["generator"] for f in history["failed"]])
        volumes = [v for v in history["hv"] if v is not None]
        self.assertEqual(volumes, sorted(volumes))
        self.assertGreater(volumes[-1], 0)


if __name__ == "__main__":
    unittest.main()
