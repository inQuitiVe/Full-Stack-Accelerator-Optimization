"""Rebuild results/summary.csv from the recorded runs in results/dse_merged_p1p2p3.json.

Usage: python3 scripts/summarize_results.py

Repeated runs of the same parameters are listed once, under the first run's number.
Latency and energy are recomputed here, because the recorded `energy_uj` field came
from an older version of the code that was 1000 times too large:

    latency_us = cycles * clock_ns / 1000
    energy_uj  = dynamic_power_mw * latency_us / 1000      (mW * us = nJ)

About 2,060 of the cycles in every run are fixed waits in the testbench, so cycles,
latency and energy do not describe the hardware (see docs/reference.md).
"""
import csv
import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1] / "results"
COLUMNS = ["run", "group", "hd_dim", "inner_dim", "reram_size", "out_channels_1", "kernel_size_1",
           "out_channels_2", "kernel_size_2", "frequency_mhz", "synthesis_flags", "accuracy",
           "area_um2", "slack_ns", "dynamic_power_mw", "cycles", "latency_us", "energy_uj"]
OFF = ("false", "none")


def flags(params):
    """The synthesis options that are switched on, with the effort level first."""
    names = [k for k in params if k.startswith(("enable_", "compile_", "max_area", "dp_smartgen"))]
    on = [k if params[k] == "true" else f"{k}={params[k]}" for k in names if params[k] not in OFF]
    return " ".join([params["syn_map_effort"]] + on)


def main():
    rows, seen = [], set()
    for r in json.loads((RESULTS / "dse_merged_p1p2p3.json").read_text())["results"]:
        p = r["params"]
        key = json.dumps(p, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        latency = r["p3_execution_cycles"] * r["p2_clock_period_ns"] / 1000
        rows.append([r["dp"], r["group"], p["hd_dim"], p["inner_dim"], p["reram_size"], p["out_channels_1"], p["kernel_size_1"],
                     p["out_channels_2"], p["kernel_size_2"], p["frequency"] // 1_000_000,
                     flags(p), f"{r['accuracy']:.4f}", f"{r['p2_area_um2']:.0f}", f"{r['p2_timing_slack_ns']:.2f}",
                     f"{r['p2_dynamic_power_mw']:.1f}", r["p3_execution_cycles"], f"{latency:.2f}",
                     f"{r['p2_dynamic_power_mw'] * latency / 1000:.3f}"])
    with open(RESULTS / "summary.csv", "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print(f"{len(rows)} designs written to results/summary.csv")


if __name__ == "__main__":
    main()
