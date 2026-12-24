"""Tests of the Design Compiler report and log parsers.

The report texts below follow the layout of real L-2016.03 reports; the numbers are made up
unless a comment says otherwise. No design is synthesized here.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eda_server_scripts"))

from parsers import parse_dc  # noqa: E402


def timing_path(group, clock, period, slack, status="MET", launch_clock=None):
    """One path of `report_timing`, in Design Compiler's layout."""
    launch_clock = launch_clock or clock
    return "\n".join([
        "  Startpoint: a_reg (rising edge-triggered flip-flop clocked by %s)" % launch_clock,
        "  Endpoint: b_reg (rising edge-triggered flip-flop clocked by %s)" % clock,
        "  Path Group: %s" % group,
        "  Path Type: max",
        "",
        "  Point                                    Incr       Path",
        "  -----------------------------------------------------------",
        "  clock %s (rise edge)                   0.000      0.000" % launch_clock,
        "  clock network delay (ideal)              0.000      0.000",
        "  a_reg/CP (DFQD1)                         0.000      0.000 r",
        "  data arrival time                                   1.000",
        "",
        "  clock %s (rise edge)                   %.3f      %.3f" % (clock, period, period),
        "  clock network delay (ideal)              0.000      %.3f" % period,
        "  data required time                                  2.000",
        "  -----------------------------------------------------------",
        "  slack (%s)                              %s" % (status, slack),
        "",
    ])


# The clocks, periods and slacks of a real three-clock report: clk 4.0 ns / 0.000,
# clk_io 10.0 ns / 8.30, wclk 10.0 ns / 9.38.
MULTI_CLOCK = (timing_path("clk", "clk", 4.0, "0.000")
               + timing_path("clk_io", "clk_io", 10.0, "8.30")
               + timing_path("wclk", "wclk", 10.0, "9.38"))

# Layout and numbers of the area report of the recorded base point (March 2026).
AREA = """
Number of ports:                         8786
Number of cells:                        82820
Number of macros/black boxes:              11
Number of references:                      29

Combinational area:             101394.898073
Buf/Inv area:                     5249.664173
Noncombinational area:           70448.867217
Macro/Black Box area:           145994.552734
Net Interconnect area:      undefined  (Wire load has zero net area)

Total cell area:                317838.318024
Total area:                 undefined

Information: This design contains black box (unknown) components. (RPT-8)
"""

POWER = """
Version: L-2016.03-SP1
  Cell Internal Power  =  21.6750 mW   (12%)
  Net Switching Power  = 161.4741 mW   (88%)
                         ---------
Total Dynamic Power    = 183.1491 mW  (100%)

Cell Leakage Power     =  25.7226 uW
"""

LINK_ERRORS = """Presto compilation completed successfully.
Error: Width mismatch on port 'dout' of reference to 'block_a' in 'top'. (LINK-3)
Warning: Unable to resolve reference 'block_a' in 'top'. (LINK-5)
Error: Width mismatch on port 'din' of reference to 'block_b' in 'block_c'. (LINK-3)
Error: Unable to match ports of cell u_c/u_b ('block_b') to 'block_b_WIDTH32'. (LINK-25)
Error: Variable 'compile_map_effort' is not an application variable. Using Tcl global variable. (CMD-104)
Warning: Operating condition typical set on design top has different process,
voltage and temperatures parameters than the library. (OPT-998)
Warning:  top.sv:12: Netlist for always_comb block contains a latch. (ELAB-974)
"""

CLEAN_LOG = """FlexNet Licensing checkout error: No such feature exists.
                Version L-2016.03-SP1 for linux64 - Apr 18, 2016
Presto compilation completed successfully.
Warning:  top.sv:12: Netlist for always_comb block contains a latch. (ELAB-974)
Warning: Design 'top' contains 1 high-fanout nets. (TIM-134)
"""


class Timing(unittest.TestCase):
    def test_period_is_the_main_clock_not_the_longest_clock(self):
        out = parse_dc._parse_timing(MULTI_CLOCK)
        self.assertEqual(out["clock_period_ns"], 4.0)
        self.assertEqual(out["clock_period_by_clock_ns"], {"clk": 4.0, "clk_io": 10.0, "wclk": 10.0})

    def test_slack_is_reported_for_every_path_group(self):
        out = parse_dc._parse_timing(MULTI_CLOCK)
        self.assertEqual(out["timing_slack_by_group_ns"], {"clk": 0.0, "clk_io": 8.3, "wclk": 9.38})

    def test_slack_is_the_worst_group_wherever_it_is_listed(self):
        text = (timing_path("clk_io", "clk_io", 10.0, "8.30") + timing_path("clk", "clk", 4.0, "0.50")
                + timing_path("wclk", "wclk", 10.0, "-0.20", status="VIOLATED"))
        out = parse_dc._parse_timing(text)
        self.assertEqual(out["timing_slack_ns"], -0.2)
        self.assertEqual(out["timing_worst_group"], "wclk")
        self.assertFalse(out["timing_met"])
        self.assertEqual(out["clock_period_ns"], 4.0)

    def test_constraint_period_wins_over_the_report(self):
        out = parse_dc._parse_timing(timing_path("clk", "clk", 3.33, "0.10"), constrained_period_ns=3.3333)
        self.assertEqual(out["clock_period_ns"], 3.3333)
        self.assertEqual(out["clock_period_source"], "constraint")
        self.assertEqual(out["report_clock_period_ns"], 3.33)

    def test_report_of_another_clock_period_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "does not match the constraint"):
            parse_dc._parse_timing(timing_path("clk", "clk", 5.0, "1.12"), constrained_period_ns=4.0)

    def test_violation_that_rounds_to_zero_is_a_violation(self):
        text = timing_path("clk", "clk", 5.0, "0.00", status="VIOLATED: increase significant digits")
        out = parse_dc._parse_timing(text)
        self.assertFalse(out["timing_met"])
        self.assertLessEqual(out["timing_slack_ns"], 0.0)

    def test_cross_clock_path_gives_no_period(self):
        text = timing_path("wclk", "wclk", 10.0, "2.00", launch_clock="clk")
        out = parse_dc._parse_timing(text)
        self.assertIsNone(out["clock_period_ns"])
        self.assertEqual(out["timing_slack_ns"], 2.0)

    def test_report_without_a_constrained_path_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "slack"):
            parse_dc._parse_timing("  Startpoint: a\n  (Path is unconstrained)\n")

    def test_minimal_report_still_parses(self):
        out = parse_dc._parse_timing("slack (MET) 1.0")
        self.assertEqual(out["timing_slack_ns"], 1.0)
        self.assertTrue(out["timing_met"])


class AreaAndPower(unittest.TestCase):
    def test_area_is_split_into_logic_and_macros(self):
        out = parse_dc._parse_area_breakdown(AREA)
        self.assertAlmostEqual(out["area_um2"], 317838.318024)
        self.assertAlmostEqual(out["area_macro_blackbox_um2"], 145994.552734)
        self.assertAlmostEqual(out["area_logic_um2"], 101394.898073 + 70448.867217)
        self.assertAlmostEqual(out["area_logic_um2"] + out["area_macro_blackbox_um2"], out["area_um2"], places=3)
        self.assertEqual(out["num_macros_blackboxes"], 11)
        self.assertEqual(out["num_cells"], 82820)
        self.assertTrue(out["area_report_has_unknown_black_boxes"])

    def test_area_without_a_breakdown_leaves_the_parts_empty(self):
        out = parse_dc._parse_area_breakdown("Total cell area:   2048.5\n")
        self.assertEqual(out["area_um2"], 2048.5)
        self.assertIsNone(out["area_macro_blackbox_um2"])
        self.assertIsNone(out["area_logic_um2"])
        self.assertIsNone(out["num_macros_blackboxes"])

    def test_power_is_split_into_internal_and_switching(self):
        out = parse_dc._parse_power(POWER)
        self.assertAlmostEqual(out["dynamic_power_mw"], 183.1491)
        self.assertAlmostEqual(out["internal_power_mw"], 21.6750)
        self.assertAlmostEqual(out["switching_power_mw"], 161.4741)
        self.assertAlmostEqual(out["leakage_power_mw"], 0.0257226)

    def test_power_in_scientific_notation(self):
        out = parse_dc._parse_power("Total Dynamic Power = 1.5e+03 uW\nCell Leakage Power = 2.5e-01 mW\n")
        self.assertAlmostEqual(out["dynamic_power_mw"], 1.5)
        self.assertAlmostEqual(out["leakage_power_mw"], 0.25)
        self.assertIsNone(out["internal_power_mw"])


class Reports(unittest.TestCase):
    def write(self, area=AREA, timing=MULTI_CLOCK, power=POWER):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, text in (("report_area.rpt", area), ("report_timing.rpt", timing), ("report_power.rpt", power)):
            (Path(tmp.name) / name).write_text(text)
        return tmp.name

    def test_all_reports_together(self):
        out = parse_dc.parse_dc_reports(self.write(), constrained_period_ns=4.0)
        self.assertEqual(out["clock_period_ns"], 4.0)
        self.assertEqual(out["timing_slack_ns"], 0.0)
        self.assertEqual(out["report_error_count"], 0)
        self.assertEqual(out["dc_version"], "L-2016.03-SP1")
        for key in ("area_um2", "dynamic_power_mw", "leakage_power_mw", "timing_slack_by_group_ns",
                    "area_logic_um2", "area_macro_blackbox_um2", "internal_power_mw", "switching_power_mw"):
            self.assertIn(key, out)

    def test_operating_condition_of_the_power_report(self):
        power = "Operating Conditions: slow   Library: slow_lib\n" + POWER
        self.assertEqual(parse_dc.parse_dc_reports(self.write(power=power))["operating_condition"], "slow")
        if "Operating Conditions" not in POWER + AREA + MULTI_CLOCK:
            self.assertIsNone(parse_dc.parse_dc_reports(self.write())["operating_condition"])

    def test_errors_printed_into_a_report_are_counted(self):
        # The area report of the recorded base point starts with these lines.
        area = ("Error: Width mismatch on port 'dout' of reference to 'block_a' in 'top'. (LINK-3)\n"
                "Warning: Unable to resolve reference 'block_a' in 'top'. (LINK-5)\n" + AREA)
        out = parse_dc.parse_dc_reports(self.write(area=area))
        self.assertEqual(out["report_error_count"], 1)
        self.assertEqual(out["report_errors_by_code"], {"LINK-3": 1})


class SynthesisLog(unittest.TestCase):
    def test_link_errors_fail_the_check(self):
        out = parse_dc.parse_dc_log(LINK_ERRORS)
        self.assertFalse(out["synth_log_ok"])
        self.assertEqual(out["synth_log_error_count"], 4)
        self.assertEqual(out["synth_log_errors_by_code"], {"LINK-3": 2, "LINK-25": 1, "CMD-104": 1})
        self.assertEqual(out["synth_log_warning_count"], 3)
        self.assertEqual(out["synth_log_warnings_by_code"], {"LINK-5": 1, "OPT-998": 1, "ELAB-974": 1})
        self.assertEqual(out["synth_log_unresolved_references"], ["block_a in top"])
        self.assertIn("LINK-3", out["synth_log_reason"])
        self.assertIn("block_a", out["synth_log_reason"])

    def test_clean_log_passes_and_reports_the_tool_version(self):
        out = parse_dc.parse_dc_log(CLEAN_LOG)
        self.assertTrue(out["synth_log_ok"], out)
        self.assertEqual(out["synth_log_error_count"], 0)
        self.assertEqual(out["synth_log_warning_count"], 2)
        self.assertEqual(out["dc_version"], "L-2016.03-SP1")

    def test_unresolved_reference_fails_unless_it_is_an_allowed_black_box(self):
        log = CLEAN_LOG + "Warning: Unable to resolve reference 'block_x' in 'top'. (LINK-5)\n"
        self.assertFalse(parse_dc.parse_dc_log(log)["synth_log_ok"])
        self.assertFalse(parse_dc.parse_dc_log(log, allowed_black_boxes=("block_y",))["synth_log_ok"])
        allowed = parse_dc.parse_dc_log(log, allowed_black_boxes=("block_x",))
        self.assertTrue(allowed["synth_log_ok"])
        self.assertEqual(allowed["synth_log_unresolved_references"], ["block_x in top"])
        self.assertEqual(allowed["synth_log_unexpected_unresolved_references"], [])

    def test_error_without_a_code_still_fails(self):
        out = parse_dc.parse_dc_log("Error: unknown command 'foo'\n")
        self.assertFalse(out["synth_log_ok"])
        self.assertEqual(out["synth_log_errors_by_code"], {"UNCODED": 1})

    def test_empty_log_fails(self):
        self.assertFalse(parse_dc.parse_dc_log("")["synth_log_ok"])


if __name__ == "__main__":
    unittest.main()
