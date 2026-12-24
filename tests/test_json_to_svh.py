"""Tests of eda_server_scripts/json_to_svh.py: which hardware a job builds, and what is refused.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "eda_server_scripts" / "json_to_svh.py"
sys.path.insert(0, str(SCRIPT.parent))

import json_to_svh  # noqa: E402

REFERENCE = {"hd_dim": 4096, "encoder_x_dim": 8, "encoder_y_dim": 32, "frequency": 200000000}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)

    def translate(self, **changes):
        return json_to_svh.translate({**REFERENCE, **changes}, out_dir=self.out)

    def refused(self, reason, **changes):
        with self.assertRaisesRegex(ValueError, reason):
            self.translate(**changes)
        self.assertEqual(list(self.out.iterdir()), [], "a refused job must not write files")


class Mapping(Case):
    def test_the_defaults_are_the_reference_configuration(self):
        info = self.translate()
        self.assertEqual(info["macros"], json_to_svh.REFERENCE_CONFIG)
        self.assertEqual(info["rtl_config_class"], "reference")

    def test_each_parameter_changes_its_own_macro(self):
        for change, macro, value in (({"encoder_x_dim": 4}, "ENC_INPUTS_NUM", 4),
                                     ({"encoder_y_dim": 8}, "ENC_OUTPUTS_NUM", 8),
                                     ({"hd_dim": 2048}, "HV_LENGTH", 2048),
                                     ({"class_slots": 16}, "CLASS_SLOTS", 16),
                                     ({"class_mem_words": 1024}, "CLASS_MEM_WORDS", 1024),
                                     ({"enable_training": "false"}, "TRAIN_ENABLE", 0)):
            info = self.translate(**change)
            self.assertEqual(info["macros"], {**json_to_svh.REFERENCE_CONFIG, macro: value}, change)
            self.assertEqual(info["rtl_config_class"], "variant")

    def test_header_contains_every_macro(self):
        info = self.translate(hd_dim=1024)
        header = (self.out / "config_macros.svh").read_text()
        for name, value in info["macros"].items():
            self.assertIn("`define %s %d\n" % (name, value), header)

    def test_num_classes_sizes_the_class_memory(self):
        """Classes lie 16 words apart, in blocks of 1024 bits: 10 classes of 4096 bits need 640 words."""
        for hd_dim, words in ((4096, 1024), (2048, 512), (1024, 256)):
            macros = self.translate(num_classes=10, hd_dim=hd_dim)["macros"]
            self.assertEqual((macros["CLASS_SLOTS"], macros["CLASS_MEM_WORDS"]), (16, words), hd_dim)
        self.assertEqual(json_to_svh.class_words(10, 4096), 640)

    def test_num_classes_reaches_the_testbench(self):
        self.translate(num_classes=26)
        self.assertIn("`define TB_NUM_CLASSES  26\n", (self.out / "tb_macros.svh").read_text())

    def test_a_shorter_hypervector_encodes_the_same_features_in_longer_segments(self):
        for hd_dim, segment, log2 in ((4096, 8, 0), (2048, 16, 1), (1024, 32, 2), (512, 64, 3)):
            info = self.translate(hd_dim=hd_dim, num_features=512)
            text = (self.out / "tb_macros.svh").read_text()
            self.assertEqual(info["features_per_segment"], segment)
            self.assertEqual(info["params_without_rtl_effect"], [])
            self.assertEqual("`define TB_FEAT_LOG2  %d\n" % log2 in text, log2 > 0, text)
            self.assertEqual("`define TB_TRUNC_SHIFT  %d\n" % log2 in text, log2 > 0, text)
        self.assertEqual(self.translate(hd_dim=1024)["features_per_segment"], 8)
        with self.assertRaisesRegex(ValueError, "between 1 and 1024 for hd_dim 1024"):
            self.translate(hd_dim=1024, num_features=1025)

    def test_parameters_of_the_software_model_are_reported_as_without_effect(self):
        info = self.translate(inner_dim=1024, reram_size=128, kernel_size_1=5)
        self.assertEqual(info["params_without_rtl_effect"], ["inner_dim", "kernel_size_1", "reram_size"])
        self.assertEqual(info["header_sha256"], self.translate()["header_sha256"])


class Refused(Case):
    def test_values_the_core_cannot_be_built_with(self):
        self.refused("encoder_x_dim .*one of 2, 4, 8; got 16", encoder_x_dim=16)
        self.refused("encoder_y_dim .*one of 8, 16, 32; got 12", encoder_y_dim=12)
        self.refused("multiple of 64", hd_dim=4000)
        self.refused("between 64 and 8128", hd_dim=8192)
        self.refused("class_slots must be one of", class_slots=20)

    def test_sizes_that_do_not_hold_the_task(self):
        self.refused("smaller than num_classes", num_classes=26, class_slots=16)
        self.refused("need 640 words", num_classes=10, class_mem_words=512)
        self.refused("need 8192 words", num_classes=128, hd_dim=4096)
        self.refused("num_classes must be between", num_classes=1)

    def test_values_are_not_rounded(self):
        for bad in (2048.5, "abc", True, None):
            self.refused("hd_dim must be an integer", hd_dim=bad)

    def test_required_parameters(self):
        for name, reason in (("hd_dim", "Missing parameter"), ("encoder_x_dim", "Missing parameter"),
                             ("frequency", "No default clock")):
            params = dict(REFERENCE)
            del params[name]
            with self.assertRaisesRegex(ValueError, reason):
                json_to_svh.translate(params, out_dir=self.out)

    def test_flow_settings(self):
        self.refused("frequency must be positive", frequency=0)
        self.refused("synth_mode must be one of", synth_mode="fastest")
        self.refused("top_module must be a module name", top_module="hd_top; rm -rf x")
        self.refused("syn_opt_effort must be one of", syn_opt_effort="extreme")
        self.refused("dp_smartgen_strategy must be one of", dp_smartgen_strategy="power")

    def test_a_switch_is_on_or_off(self):
        """It used to be off for every text it did not know, so a typing error went unnoticed."""
        self.refused("enable_retime must be true or false; got 'ture'", enable_retime="ture")
        self.refused("enable_training must be true or false", enable_training="none")
        for on, off in ((True, False), ("true", "false"), (1, 0), ("Yes", "no")):
            self.assertEqual(self.translate(enable_training=on)["macros"]["TRAIN_ENABLE"], 1)
            self.assertEqual(self.translate(enable_training=off)["macros"]["TRAIN_ENABLE"], 0)


class Synthesis(Case):
    def script(self, **changes):
        info = self.translate(**changes)
        return info, (self.out / "synth_dse.tcl").read_text()

    def test_clock_top_module_and_mode(self):
        info, tcl = self.script(frequency=300000000, synth_mode="slow")
        self.assertEqual(info["clock_period_ns"], 3.3333)
        self.assertIn("3.3333", tcl)
        self.assertNotIn("PLACEHOLDER", tcl)
        self.assertIn("`define TB_CLK_PERIOD_NS  3.3333", (self.out / "tb_macros.svh").read_text())

    def test_switches_become_options(self):
        for name, text in (("enable_clock_gating", "insert_clock_gating"), ("enable_retime", "compile_ultra -retime"),
                           ("compile_ultra_gate_clock", "compile_ultra -gate_clock"),
                           ("compile_exact_map", "compile_ultra -exact_map"),
                           ("compile_no_autoungroup", "compile_ultra -no_autoungroup")):
            self.assertIn(text, self.script(**{name: "true"})[1], name)
            self.assertNotIn(text, self.script()[1], name)

    def test_datapath_strategy_uses_the_option_the_tool_accepts(self):
        self.assertIn("set_dp_smartgen_options -optimize_for speed", self.script(dp_smartgen_strategy="timing")[1])
        self.assertIn("set_dp_smartgen_options -optimize_for area", self.script(dp_smartgen_strategy="area")[1])
        self.assertNotIn("set_dp_smartgen_options", self.script(dp_smartgen_strategy="none")[1])

    def test_switches_the_tool_ignores_are_reported(self):
        ignored = json_to_svh._OPTIONS_IGNORED_BY_TOOL
        info, _ = self.script(**{name: "true" for name in ignored})
        self.assertEqual(set(info["params_not_applied"]), set(ignored) | {"syn_map_effort"})
        self.assertEqual(set(self.script()[0]["params_not_applied"]), {"syn_map_effort"})

    def test_effort_is_not_written_as_an_application_variable(self):
        tcl = self.script(syn_map_effort="high")[1]
        self.assertIn("\nset syn_map_effort high\n", tcl)
        self.assertIn("\nset syn_opt_effort low\n", tcl, "a job without options gets no extra pass")
        self.assertNotIn("compile_map_effort", tcl)


class Files(Case):
    def test_hashes_are_those_of_the_files(self):
        info = self.translate()
        for name, key in (("config_macros.svh", "header_sha256"), ("synth_dse.tcl", "tcl_sha256"),
                          ("tb_macros.svh", "tb_macros_sha256")):
            self.assertEqual(hashlib.sha256((self.out / name).read_bytes()).hexdigest(), info[key])

    def test_the_hardware_project_is_found_through_the_environment(self):
        code = "import json_to_svh as j; print(j.SVH_OUTPUT); print(j.TB_MACROS_OUTPUT)"
        run = subprocess.run([sys.executable, "-c", code], cwd=str(SCRIPT.parent), stdout=subprocess.PIPE,
                             universal_newlines=True, env={**os.environ, "FSO_HW_DIR": str(self.out)})
        hardware = self.out.resolve()
        self.assertEqual(run.stdout.split(), [str(hardware / "verilog" / "include" / "config_macros.svh"),
                                              str(hardware / "verilog" / "tb" / "tb_macros.svh")])

    def test_output_folder_from_the_environment(self):
        with mock.patch.dict(os.environ, {"FSO_GEN_DIR": str(self.out)}):
            json_to_svh.translate(REFERENCE)
        self.assertTrue((self.out / "config_macros.svh").exists())


class CommandLine(Case):
    def run_script(self, text):
        return subprocess.run([sys.executable, str(SCRIPT), "--out-dir", str(self.out)], input=text,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def test_prints_one_machine_readable_line(self):
        run = self.run_script(json.dumps(REFERENCE))
        self.assertEqual(run.returncode, 0, run.stderr)
        lines = [line for line in run.stdout.splitlines() if line.startswith(json_to_svh.INFO_PREFIX)]
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0][len(json_to_svh.INFO_PREFIX):])["macros"], json_to_svh.REFERENCE_CONFIG)

    def test_refusal_is_a_non_zero_exit_with_the_reason(self):
        for text, reason in ((json.dumps({**REFERENCE, "hd_dim": 100}), "multiple of 64"), ("", "No JSON"), ("{", "Invalid JSON")):
            run = self.run_script(text)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(reason, run.stderr)


if __name__ == "__main__":
    unittest.main()
