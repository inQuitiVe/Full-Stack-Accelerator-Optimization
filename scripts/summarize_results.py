"""Build a summary table (CSV) from a result file.

Usage: python3 scripts/summarize_results.py [--input FILE] [--output FILE]
Default: results/dse_merged_p1p2p3.json -> results/summary.csv

Two kinds of files exist, and each has its own table:

  Files of workspace/run_experiments.py (schema 3): one row per design with the numbers of the
  HD core and, if Path 1 ran, those of the software model. Failed designs keep their reason.

  The March 2026 file (no schema version), recorded before the flow checked anything. Its
  testbench never read an output, and about 2,060 of the recorded cycles are fixed waits.
  Area, slack and power are listed as recorded; latency and energy stay empty, because nothing
  supports them (the recorded `energy_uj` is also in nJ). `netlist` says whether the recorded
  design linked: the parameter mapping of that time gave memories and ports of the wrong width
  for 15 of the 20 designs, and their area and power belong to an incomplete circuit.
"""
import argparse
import csv
import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1] / "results"

LEGACY_COLUMNS = ["run", "group", "hd_dim", "inner_dim", "reram_size", "out_channels_1", "kernel_size_1",
                  "out_channels_2", "kernel_size_2", "frequency_mhz", "synthesis_flags", "accuracy",
                  "area_um2", "slack_ns", "dynamic_power_mw", "cycles", "latency_us", "energy_uj",
                  "record_status", "netlist"]
COLUMNS = ["sets", "status", "hd_dim", "encoder_x_dim", "encoder_y_dim", "num_classes", "class_slots",
           "class_mem_words", "enable_training", "num_features", "frequency_mhz", "clock_gating",
           "area_mm2", "slack_ns", "cycles", "latency_us", "dynamic_power_mw", "leakage_power_mw", "energy_uj",
           "software_accuracy", "software_energy_uj", "software_latency_us", "software_area_mm2", "reason"]
LEGACY = "legacy: unverified"


def _fmt(value, spec):
    return "" if value is None else format(value, spec)


# ── March 2026 records ────────────────────────────────────────────────────────

def flags(params):
    """The synthesis options that are switched on, with the effort level first."""
    names = [k for k in params if k.startswith(("enable_", "compile_", "max_area", "dp_smartgen"))]
    on = [k if params[k] == "true" else f"{k}={params[k]}" for k in names if params[k] not in ("false", "none")]
    return " ".join([str(params.get("syn_map_effort", ""))] + on).strip()


def legacy_netlist(params):
    """Whether the design linked: only a 64-bit segment and inner_dim 1024 fitted the RTL of that time."""
    segment = params["hd_dim"] // (params["encoder_x_dim"] * params["encoder_y_dim"])
    return "complete" if segment == 64 and params["inner_dim"] == 1024 else "unresolved cells"


def summarize_legacy(records):
    """One row per distinct parameter set, under the number of its first run."""
    rows, seen = [], set()
    for r in records:
        p = r["params"]
        key = json.dumps(p, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "run": r["dp"], "group": r["group"],
            "hd_dim": p["hd_dim"], "inner_dim": p["inner_dim"], "reram_size": p["reram_size"],
            "out_channels_1": p["out_channels_1"], "kernel_size_1": p["kernel_size_1"],
            "out_channels_2": p["out_channels_2"], "kernel_size_2": p["kernel_size_2"],
            "frequency_mhz": int(p["frequency"]) // 1_000_000,
            "synthesis_flags": flags(p),
            "accuracy": _fmt(r.get("accuracy"), ".4f"),
            "area_um2": _fmt(r.get("p2_area_um2"), ".0f"),
            "slack_ns": _fmt(r.get("p2_timing_slack_ns"), ".2f"),
            "dynamic_power_mw": _fmt(r.get("p2_dynamic_power_mw"), ".1f"),
            "cycles": _fmt(r.get("p3_execution_cycles"), "d"),
            "latency_us": "", "energy_uj": "",
            "record_status": LEGACY, "netlist": legacy_netlist(p),
        })
    return rows


# ── Records of run_experiments.py ─────────────────────────────────────────────

def summarize(records):
    """One row per record. A number appears only if the record's status is "success"."""
    rows = []
    for r in records:
        p, ok = r["params"], r["status"] == "success"
        server = ((r.get("hardware") or {}).get("server") or {}) if ok else {}
        metrics = ((r.get("hardware") or {}).get("metrics") or {}) if ok else {}
        software = r.get("software") or {}
        rows.append({
            "sets": " ".join(r.get("sets", [])), "status": r["status"],
            **{name: p.get(name, "") for name in ("hd_dim", "encoder_x_dim", "encoder_y_dim", "num_classes",
                                                  "class_slots", "class_mem_words", "enable_training", "num_features")},
            "frequency_mhz": format(float(p["frequency"]) / 1e6, "g"),
            "clock_gating": p.get("enable_clock_gating", "false"),
            "area_mm2": _fmt(metrics.get("area_mm2"), ".4f"),
            "slack_ns": _fmt(server.get("timing_slack_ns"), ".2f"),
            "cycles": _fmt(server.get("execution_cycles"), "d"),
            "latency_us": _fmt(metrics.get("timing_us"), ".3f"),
            "dynamic_power_mw": _fmt(server.get("sim_dynamic_power_mw"), ".2f"),
            "leakage_power_mw": _fmt(server.get("sim_leakage_power_mw"), ".3f"),
            "energy_uj": _fmt(metrics.get("energy_uj"), ".4f"),
            "software_accuracy": _fmt(software.get("accuracy"), ".4f"),
            "software_energy_uj": _fmt(software.get("energy_uj"), ".2f"),
            "software_latency_us": _fmt(software.get("timing_us"), ".1f"),
            "software_area_mm2": _fmt(software.get("area_mm2"), ".1f"),
            "reason": r.get("reason") or "",
        })
    return rows


def table(records):
    """(columns, rows) for the kind of records in the file; a mixed file is an error."""
    versions = {int(r.get("schema_version") or 0) for r in records}
    if versions == {0}:
        return LEGACY_COLUMNS, summarize_legacy(records)
    if versions == {3}:
        return COLUMNS, summarize(records)
    raise ValueError(f"cannot summarize records of schema version(s) {sorted(versions)}: expected 3, or none (March 2026)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", default=str(RESULTS / "dse_merged_p1p2p3.json"))
    parser.add_argument("--output", default=str(RESULTS / "summary.csv"))
    args = parser.parse_args(argv)

    columns, rows = table(json.loads(Path(args.input).read_text(encoding="utf-8"))["results"])
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} designs written to {args.output}")


if __name__ == "__main__":
    main()
