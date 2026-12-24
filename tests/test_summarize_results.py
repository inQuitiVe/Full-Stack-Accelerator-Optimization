"""Tests of scripts/summarize_results.py: what each kind of record may show in a table.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import summarize_results as sr  # noqa: E402

RECORDED = ROOT / "results" / "dse_merged_p1p2p3.json"


def record(status="success", **changes):
    """A record as run_experiments.py writes it."""
    out = {
        "schema_version": 3, "status": status, "reason": None, "sets": ["reference", "encoder"], "software": None,
        "params": {"hd_dim": 4096, "encoder_x_dim": 8, "encoder_y_dim": 32, "frequency": 200000000},
        "hardware": {"metrics": {"area_mm2": 0.4, "timing_us": 5.0, "energy_uj": 0.16},
                     "server": {"timing_slack_ns": 0.01, "execution_cycles": 1000, "sim_dynamic_power_mw": 30.0,
                                "sim_leakage_power_mw": 2.0}},
    }
    return {**out, **changes}


class March2026(unittest.TestCase):
    def setUp(self):
        self.columns, self.rows = sr.table(json.loads(RECORDED.read_text())["results"])

    def test_one_row_per_design(self):
        self.assertEqual(len(self.rows), 20)      # 36 records, 20 different designs
        self.assertEqual({row["record_status"] for row in self.rows}, {sr.LEGACY})

    def test_no_latency_and_no_energy(self):
        self.assertEqual({(row["latency_us"], row["energy_uj"]) for row in self.rows}, {("", "")})

    def test_recorded_values_are_kept(self):
        self.assertEqual([self.rows[0][c] for c in ("area_um2", "dynamic_power_mw", "cycles")], ["317838", "183.1", "2398"])

    def test_the_designs_that_did_not_link_are_marked(self):
        marks = [row["netlist"] for row in self.rows]
        self.assertEqual((marks.count("complete"), marks.count("unresolved cells")), (5, 15))

    def test_the_table_in_the_repository_is_up_to_date(self):
        with open(ROOT / "results" / "summary.csv", newline="", encoding="utf-8") as f:
            stored = list(csv.DictReader(f))
        self.assertEqual(stored, [{k: str(v) for k, v in row.items()} for row in self.rows])


class NewRecords(unittest.TestCase):
    def test_numbers_of_a_successful_design(self):
        row = sr.table([record()])[1][0]
        self.assertEqual([row[c] for c in ("sets", "area_mm2", "cycles", "latency_us", "energy_uj", "frequency_mhz")],
                         ["reference encoder", "0.4000", "1000", "5.000", "0.1600", "200"])

    def test_a_failed_design_shows_its_reason_and_no_numbers(self):
        row = sr.table([record("hardware_failed", reason="timing_violated: slack -0.1 ns")])[1][0]
        self.assertEqual((row["area_mm2"], row["cycles"], row["energy_uj"]), ("", "", ""))
        self.assertIn("slack -0.1", row["reason"])

    def test_the_software_model_has_its_own_columns(self):
        row = sr.table([record(software={"accuracy": 0.9, "energy_uj": 50.0, "timing_us": 100.0, "area_mm2": 500.0})])[1][0]
        self.assertEqual((row["software_area_mm2"], row["area_mm2"]), ("500.0", "0.4000"))

    def test_kinds_are_not_mixed(self):
        for records in ([record(), {"dp": 1}], [record(schema_version=2)]):
            with self.assertRaisesRegex(ValueError, "schema version"):
                sr.table(records)


class CommandLine(unittest.TestCase):
    def test_writes_where_it_is_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "in.json", Path(tmp) / "out.csv"
            source.write_text(json.dumps({"results": [record()]}))
            sr.main(["--input", str(source), "--output", str(target)])
            with open(target, newline="") as f:
                self.assertEqual(csv.DictReader(f).fieldnames, sr.COLUMNS)


if __name__ == "__main__":
    unittest.main()
