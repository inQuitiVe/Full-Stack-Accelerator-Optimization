"""Every number the report text uses, computed from the result files.

compute() returns {key: {"text": ..., "value": ..., "source": ...}}. build.py writes it
to generated/numbers.json and, as LaTeX macros, to generated/numbers.tex. The text
calls a number with \\N{key}; a key that does not exist stops the build.
"""
from __future__ import annotations

import statistics
from typing import Any, Dict

from lib import data as D

DS = "results/design_space.json"
SW = "results/software_model/"
MA = "results/march_2026/"
REC = "results/dse_merged_p1p2p3.json"


CYCLE_PARAMS = ("hd_dim", "encoder_x_dim", "encoder_y_dim", "num_features")


def cycles(hd_dim: int, encoder_x_dim: int, encoder_y_dim: int, num_features: int) -> float:
    """
    Cycles of one inference with ten classes, for segments of up to 32 features.
    words: 64-bit words of the hypervector; g: 8-feature words per segment.
    """
    words = hd_dim / 64
    g = max(1, num_features / (8 * words))
    passes = 8 / encoder_x_dim * 32 / encoder_y_dim
    per_word = {8: 23, 4: 25, 2: 32}[encoder_x_dim]
    return 15 + words * (3.5 + 32 / encoder_y_dim * per_word + (g - 1) * (1.25 + passes))


def compute() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}

    def put(key, value, text, source):
        assert key not in out, key
        out[key] = {"text": text, "value": value, "source": source}

    def integer(key, v, source=DS):
        put(key, int(round(v)), f"{int(round(v)):,}", source)

    def fixed(key, v, digits, source=DS):
        put(key, v, f"{v:,.{digits}f}", source)

    def less_pct(key, new, old, digits=0, source=DS):
        """How much lower `new` is than `old`, in percent (positive)."""
        assert new < old, key
        fixed(key, 100 * (1 - new / old), digits, source)

    def ratio(key, a, b, digits=1, source=DS):
        assert a > b, key
        fixed(key, a / b, digits, source)

    def describe(name, d):
        integer(f"{name}.area", d["area_um2"])
        fixed(f"{name}.area_mm2", d["area_um2"] / 1e6, 3)
        fixed(f"{name}.slack", d["slack_ns"], 2)
        if d["ok"]:
            integer(f"{name}.cycles", d["cycles"])
            fixed(f"{name}.latency", d["latency_us"], 2)
            fixed(f"{name}.power", d["dynamic_mw"] + d["leakage_mw"], 1)
            fixed(f"{name}.energy", d["energy_nj"], 1)
            integer(f"{name}.energy0", d["energy_nj"])

    # ── the reference configuration ──────────────────────────────────────────
    ref, sized = D.design(), D.sized()
    small = D.sized(hd_dim=1024, encoder_x_dim=4, encoder_y_dim=8)
    describe("ref", ref)
    describe("sized", sized)
    describe("small", small)
    fixed("ref.leakage", ref["leakage_mw"], 3)
    fixed("ref.macro_pct", 100 * ref["macro_um2"] / ref["area_um2"], 0)
    for block in D.BLOCKS:
        fixed(f"ref.{block}.area_pct", 100 * ref["blocks"][block]["area_um2"] / ref["area_um2"], 0)
        fixed(f"ref.{block}.power_pct", 100 * ref["blocks"][block]["power_mw"] / ref["blocks"]["total"]["power_mw"], 0)

    # the parameterized RTL at the reference sizes against the original RTL
    orig = [r for r in D.table("original_rtl") if r["frequency_mhz"] == 200 and r["clock_gating"] == "false"][0]
    OR = DS + "; results/original_rtl.csv"
    assert orig["execution_cycles"] == ref["cycles"]
    integer("orig.area", orig["area_um2"], OR)
    fixed("orig.energy", orig["energy_per_inference_nj"], 1, OR)
    fixed("orig.area_diff_pct", 100 * abs(ref["area_um2"] / orig["area_um2"] - 1), 2, OR)
    fixed("orig.energy_diff_pct", 100 * abs(ref["energy_nj"] / orig["energy_per_inference_nj"] - 1), 2, OR)

    # ── the whole design space ───────────────────────────────────────────────
    designs = D.all_designs()
    passed = [d for d in designs if d["ok"]]
    assert all(d["reason"].startswith("timing_violated") for d in designs if not d["ok"])
    integer("space.designs", len(designs))
    integer("space.passed", len(passed))
    integer("space.failed", len(designs) - len(passed))
    plain = [d["unconstrained"] for d in passed if d["params"]["enable_clock_gating"] == "false"]
    integer("space.unconstrained_min", min(plain))
    integer("space.unconstrained_max", max(plain))
    fixed("space.area_min", min(d["area_um2"] for d in passed) / 1e6, 3)
    fixed("space.area_max", max(d["area_um2"] for d in passed) / 1e6, 3)
    integer("space.energy_min", min(d["energy_nj"] for d in passed))
    integer("space.energy_max", max(d["energy_nj"] for d in passed))

    # ── capacity: what a 10-class task does not use ──────────────────────────
    for name, change in (("notrain", {"enable_training": "false"}), ("slots64", {"class_slots": 64}),
                         ("slots32", {"class_slots": 32}), ("slots16", {"class_slots": 16}),
                         ("mem1024", {"class_mem_words": 1024})):
        d = D.design(**change)
        fixed(f"cap.{name}.area_pct", 100 * (1 - d["area_um2"] / ref["area_um2"]), 0)
        fixed(f"cap.{name}.energy_pct", 100 * (1 - d["energy_nj"] / ref["energy_nj"]), 0)
    less_pct("cap.all.area_pct", sized["area_um2"], ref["area_um2"])
    less_pct("cap.all.energy_pct", sized["energy_nj"], ref["energy_nj"])
    assert sized["cycles"] == ref["cycles"]            # the text says "the same cycles"
    ratio("small.area_ratio", ref["area_um2"], small["area_um2"])
    ratio("small.energy_ratio", ref["energy_nj"], small["energy_nj"])

    # ── cycles: the equation of the text, checked on every design ─────────────
    for d in passed:
        assert abs(d["cycles"] - cycles(**{k: d["params"][k] for k in CYCLE_PARAMS})) < 1, (d["params"], d["cycles"])
    RV = "results/rtl_verification.csv"
    checks = [r for r in D.table("rtl_verification") if r["rtl"] == "parameterized" and r["words_checked"]]
    good = [r for r in checks if r["result"] == "PASS"]
    assert len(checks) - len(good) == 1 and all(r["words_wrong"] == 0 for r in good)     # the one with an injected error
    integer("rtl.runs", len(good), RV)
    integer("rtl.words", sum(r["words_checked"] for r in good), RV)

    # ── encoder size and hypervector length ──────────────────────────────────
    encoders = ((8, 32), (8, 16), (8, 8), (4, 32), (4, 16), (4, 8), (2, 32), (2, 8))
    for x, y in encoders:
        describe(f"enc.{x}x{y}", D.design(encoder_x_dim=x, encoder_y_dim=y))
    for bits in (4096, 2048, 1024):
        for x, y in ((8, 32), (8, 16), (8, 8), (4, 8)):
            describe(f"sz.{bits}.{x}x{y}", D.sized(hd_dim=bits, encoder_x_dim=x, encoder_y_dim=y))
    narrow = D.design(encoder_x_dim=4)
    less_pct("enc.narrow.area_pct", narrow["area_um2"], ref["area_um2"])
    less_pct("enc.narrow.energy_pct", narrow["energy_nj"], ref["energy_nj"])
    fixed("enc.narrow.cycles_pct", 100 * (narrow["cycles"] / ref["cycles"] - 1), 0)
    big, least = D.sized(), D.sized(encoder_x_dim=4, encoder_y_dim=8)
    less_pct("enc.area_saved_pct", least["area_um2"], big["area_um2"])
    ratio("enc.cycles_ratio", least["cycles"], big["cycles"])
    ratio("enc.energy_ratio", least["energy_nj"], big["energy_nj"])
    short = D.sized(hd_dim=1024)
    less_pct("len.area_saved_pct", short["area_um2"], big["area_um2"])
    less_pct("len.cycles_saved_pct", short["cycles"], big["cycles"])
    less_pct("len.energy_saved_pct", short["energy_nj"], big["energy_nj"])

    # ── clock frequency and clock gating ─────────────────────────────────────
    for name, get, mhzs in (("ref", D.design, (100, 200, 250, 300, 350)), ("sized", D.sized, (100, 200, 250, 300, 350, 400, 450))):
        rows = {mhz: get(frequency=mhz * 1_000_000) for mhz in mhzs}
        met = [mhz for mhz, d in rows.items() if d["ok"]]
        integer(f"clk.{name}.max_met", max(met))
        integer(f"clk.{name}.energy_min", min(rows[m]["energy_nj"] for m in met))
        integer(f"clk.{name}.energy_max", max(rows[m]["energy_nj"] for m in met))
        areas = [rows[m]["area_um2"] for m in met]
        fixed(f"clk.{name}.area_span_pct", 100 * (max(areas) / min(areas) - 1), 1)
        missed = [mhz for mhz, d in rows.items() if not d["ok"]]
        if missed:
            integer(f"clk.{name}.first_missed", min(missed))
            fixed(f"clk.{name}.first_missed_slack", -rows[min(missed)]["slack_ns"], 2)
    for name, base in (("ref", {}), ("sized", D.SIZED), ("sized2048", {**D.SIZED, "hd_dim": 2048})):
        plain, gated = D.design(**base, enable_clock_gating="false"), D.design(**base, enable_clock_gating="true")
        describe(f"cg.{name}", gated)
        less_pct(f"cg.{name}.energy_pct", gated["energy_nj"], plain["energy_nj"])
        less_pct(f"cg.{name}.vectorless_pct", gated["vectorless_mw"], plain["vectorless_mw"])

    # ── accuracy ─────────────────────────────────────────────────────────────
    EA = SW + "encoder_accuracy.csv"
    soft, clip, shift = (D.encoder_accuracy(k) for k in ("software", "hardware_clipped", "hardware_shifted"))
    for bits in soft:
        for name, acc in (("soft", soft), ("clip", clip), ("shift", shift)):
            fixed(f"acc.{name}.{bits}", 100 * statistics.mean(acc[bits]), 1, EA)
    integer("acc.seeds", len(soft[3200]), EA)
    integer("acc.features", 400, EA)
    # segments of 8 and 32 features, as at 4,096 and 1,024 bits with the 512 features of the hardware runs
    fixed("acc.len_cost", 100 * (statistics.mean(clip[3200]) - statistics.mean(clip[832])), 0, EA)
    gap = [100 * (statistics.mean(soft[b]) - statistics.mean(clip[b])) for b in soft]
    fixed("acc.clip_gap_min", min(gap), 1, EA)
    fixed("acc.clip_gap_max", max(gap), 1, EA)
    gap = [100 * (statistics.mean(soft[b]) - statistics.mean(shift[b])) for b in soft]
    fixed("acc.shift_gap_min", min(gap), 1, EA)
    fixed("acc.shift_gap_max", max(gap), 1, EA)
    sv = D.seed_variance()
    SV = SW + "seed_variance.csv"
    integer("seed.designs", len(sv), SV)
    integer("seed.seeds", sv[0]["n_seeds"], SV)
    fixed("seed.std_min", 100 * min(r["std"] for r in sv), 1, SV)
    fixed("seed.std_max", 100 * max(r["std"] for r in sv), 1, SV)
    fixed("seed.mean_span", 100 * (max(r["mean"] for r in sv) - min(r["mean"] for r in sv)), 1, SV)

    # ── software model ───────────────────────────────────────────────────────
    PS = SW + "ppa_sweep.csv"
    sweep = D.software_sweep()
    b = sweep["rec_dp1"]
    integer("model.points", len(sweep), PS)
    integer("model.area_raw", b["area_mm2"], PS)
    fixed("model.area_corr", b["corr_area_mm2"], 1, PS)
    integer("model.macros", b["rram_macros_modelled"], PS)
    integer("model.macros_used", b["rram_macros_used"], PS)
    integer("model.delay_raw", b["delay_us"], PS)
    integer("model.delay_corr", b["corr_delay_us"], PS)
    fixed("model.energy", b["energy_uj"], 1, PS)
    fixed("model.dram_pct", 100 * b["dram_share_of_energy"], 0, PS)
    ME = SW + "ppa_model_experiments.csv"
    m = D.software_corrections()["m_all"]
    fixed("model.all.area", m["area_mm2"], 1, ME)
    integer("model.all.delay", m["delay_us"], ME)
    fixed("model.all.energy", m["energy_uj"], 1, ME)

    # ── synthesis switches and the campaign of March 2026 ────────────────────
    SWT = MA + "synthesis_switches.csv"
    single = [r for r in D.table("march_2026/synthesis_switches") if r["kind"] == "single"]
    integer("sw.single", len(single), SWT)
    integer("sw.no_effect", sum(r["identical_to_baseline"] == 1 for r in single), SWT)
    moved = [abs(r["area_logic_vs_baseline_pct"]) for r in single]
    fixed("sw.area_max_pct", max(moved), 1, SWT)
    runs, classes = D.march_runs(), D.table("march_2026/netlist_class")
    integer("march.runs", len(runs), REC)
    integer("march.designs", len(classes), MA + "netlist_class.csv")
    integer("march.incomplete", sum(r["netlist_class"] != "C" for r in classes), MA + "netlist_class.csv")
    cyc = [r for r in D.table("march_2026/recorded_test_cycles") if r["hd_dim"] == 4096 and r["inner_dim"] == 1024][0]
    integer("march.cycles", cyc["total_cycles"], MA + "recorded_test_cycles.csv")
    integer("march.words_out", cyc["ofifo_words"], MA + "recorded_test_cycles.csv")
    return out


def to_tex(numbers: Dict[str, Dict[str, Any]]) -> str:
    lines = ["% Generated by report/build.py from the files under results/. Do not edit.",
             "\\makeatletter"]
    for key in sorted(numbers):
        lines.append(f"\\expandafter\\def\\csname num@{key}\\endcsname{{{numbers[key]['text']}}}")
    lines.append("\\makeatother")
    return "\n".join(lines) + "\n"
