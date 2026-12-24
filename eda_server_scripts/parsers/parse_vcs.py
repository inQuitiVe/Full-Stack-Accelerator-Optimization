"""
parse_vcs.py — parser of the Path 3 simulation log and, when present, of the
activity-based power report.

Files read in `reports_dir/`:
  vcs_simulation.log     stdout of ./simv (written by `make sim`)
  report_power_saif.rpt  optional: Design Compiler report_power after read_saif
  report_saif.rpt        with report_power_saif.rpt: Design Compiler report_saif (annotation coverage)

Lines of the testbench that are parsed (docs/hardware_interface.md):
  TB_CONFIG hv_length=4096 hv_seg_width=64 hv_words=64 classes=10 ... clk_period_ns=5.000
  TB_CYCLES HAM_SEG            total=1616 instructions=4
  TB_PREDICTION label=3 margin=982 word=... expected_label=3 expected_margin=982
  TB_OFIFO words_total=65 query_words=64 prediction_words=1
  TB_WINDOW start_ns=... stop_ns=... cycles=1715.0 inferences=1
    INFERENCE CYCLES    : 1711  (first feature word accepted -> prediction word on oFIFO)
    COMPUTE CYCLES      : 1631  (HAM_SEG + PRED + READ_BUF, feature loading excluded)
    Clock period        = 5.000 ns
  TB_ERROR: <reason>
  TB_RESULT: PASS | FAIL

Returned keys (the first four are the ones the server and client have always read):
  execution_cycles       int    one inference: first feature word accepted -> prediction word out
  total_sim_time_ps      int | None
  clock_period_ns        float | None
  equivalent_latency_us  float | None
  tb_result              "PASS"
  cycles_search, cycles_predict, cycles_readout, cycles_load_features
                         parts of execution_cycles (HAM_SEG, PRED, READ_BUF of the
                         prediction, feature words pushed during the inference)
  cycles_compute         cycles_search + cycles_predict + cycles_readout
  cycles_preload         ENC_PRELOAD, one-time setup
  cycles_encode          ENC_SEG, the encode-only pass (not part of an inference:
                         HAM_SEG encodes again)
  cycles_load            setup data: weights, class hypervectors, configuration
                         words, read-back of the query
  cycles_per_instruction {name: {"total": int, "instructions": int}}
  hv_bits, hv_seg_width, num_classes, ofifo_words, prediction_words,
  predicted_label, predicted_margin, activity_window_cycles
When report_power_saif.rpt exists:
  power_source "saif", dynamic_power_mw, leakage_power_mw, saif_window_cycles,
  energy_per_inference_nj, power_operating_condition (the library corner in the
  report header, e.g. "tt1p1v25c"), and from report_saif.rpt
  saif_annotated_nets_pct and saif_annotated_pins_pct

A log that reports a failure is an error, not a result: TB_RESULT: FAIL, no
TB_RESULT line, a TB_ERROR line, a timeout or watchdog message, or cycle parts that
do not add up raise ValueError. So does a power report without the simulated activity.
"""

import re
from pathlib import Path
from typing import Any, Dict, Optional

_FAILURE_PATTERNS = [
    re.compile(r"^TB_RESULT:\s*FAIL", re.MULTILINE),
    re.compile(r"^TB_ERROR:.*$", re.MULTILINE),
    # messages of the earlier testbenches
    re.compile(r"^\[WATCHDOG\].*$", re.MULTILINE),
    re.compile(r"^\[WARN\].*timeout.*$", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^.*\bTIMEOUT\b.*$", re.MULTILINE),
]

# Total of the instruction kind -> returned key. Kinds mapped to the same key are summed.
_CYCLE_KEYS = {
    "ENC_PRELOAD": "cycles_preload",
    "ENC_SEG": "cycles_encode",
    "HAM_SEG": "cycles_search",
    "PRED": "cycles_predict",
    "READ_RESULT": "cycles_readout",
    "LOAD_FEATURES": "cycles_load_features",
    "LOAD_WEIGHTS": "cycles_load",
    "LOAD_FEATURES_ENC": "cycles_load",
    "LOAD_CLASSES": "cycles_load",
    "LOAD_CONFIG": "cycles_load",
    "READ_QUERY": "cycles_load",
}

_POWER_UNITS_TO_MW = {"W": 1e3, "mW": 1.0, "uW": 1e-3, "nW": 1e-6, "pW": 1e-9}


def _search_number(pattern: str, text: str, cast=float):
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return None
    try:
        return cast(match.group(1))
    except ValueError:
        return None


def _key_values(line: str) -> Dict[str, str]:
    return dict(re.findall(r"(\w+)=(\S+)", line))


def failure_reason(log_text: str) -> Optional[str]:
    """First line that reports a failure, preferring the testbench's own reason."""
    error = re.search(r"^TB_ERROR:\s*(.*)$", log_text, re.MULTILINE)
    if error:
        return error.group(1).strip()
    for pattern in _FAILURE_PATTERNS:
        match = pattern.search(log_text)
        if match:
            return match.group(0).strip()
    return None


def _parse_vcs_log(log_text: str) -> Dict[str, Any]:
    reason = failure_reason(log_text)
    if reason is not None:
        raise ValueError("The testbench reported a failure: %s" % reason)

    if not re.search(r"^TB_RESULT:\s*PASS\b", log_text, re.MULTILINE):
        raise ValueError("The testbench did not check its result (no TB_RESULT: PASS line), so its cycle count "
                         "is not used.")
    cycles = _search_number(r"INFERENCE CYCLES\s*:\s*([0-9]+)", log_text, int)
    if cycles is None:
        raise ValueError("No cycle count in the simulation log: expected 'INFERENCE CYCLES : <N>'.")

    metrics: Dict[str, Any] = {
        "execution_cycles": cycles,
        "total_sim_time_ps": _search_number(r"Total sim time\s*=\s*([0-9]+)", log_text, int),
        "clock_period_ns": _search_number(r"Clock period\s*=\s*([0-9]*\.?[0-9]+)\s*ns", log_text),
        "equivalent_latency_us": _search_number(r"Equivalent latency\s*=\s*([0-9]*\.?[0-9]+)\s*us", log_text),
        "tb_result": "PASS",
    }

    per_instruction: Dict[str, Dict[str, int]] = {}
    for name, total, count in re.findall(r"^TB_CYCLES\s+(\w+)\s+total=(\d+)\s+instructions=(\d+)", log_text, re.MULTILINE):
        per_instruction[name] = {"total": int(total), "instructions": int(count)}
    if per_instruction:
        metrics["cycles_per_instruction"] = per_instruction
        for name, key in _CYCLE_KEYS.items():
            if name in per_instruction:
                metrics[key] = metrics.get(key, 0) + per_instruction[name]["total"]
        parts = [metrics.get(k) for k in ("cycles_search", "cycles_predict", "cycles_readout")]
        if None not in parts:
            metrics["cycles_compute"] = sum(parts)
            if "cycles_load_features" in metrics and sum(parts) + metrics["cycles_load_features"] != cycles:
                raise ValueError(
                    "Cycle counts do not add up: inference %d, but features %d + search %d + predict %d + readout %d."
                    % (cycles, metrics["cycles_load_features"], parts[0], parts[1], parts[2])
                )

    config = re.search(r"^TB_CONFIG\s+(.*)$", log_text, re.MULTILINE)
    if config:
        values = _key_values(config.group(1))
        for source, key in (("hv_length", "hv_bits"), ("hv_seg_width", "hv_seg_width"), ("classes", "num_classes")):
            if source in values:
                metrics[key] = int(values[source])
    prediction = re.search(r"^TB_PREDICTION\s+(.*)$", log_text, re.MULTILINE)
    if prediction:
        values = _key_values(prediction.group(1))
        metrics["predicted_label"] = int(values["label"])
        metrics["predicted_margin"] = int(values["margin"])
    ofifo = re.search(r"^TB_OFIFO\s+(.*)$", log_text, re.MULTILINE)
    if ofifo:
        values = _key_values(ofifo.group(1))
        metrics["ofifo_words"] = int(values["words_total"])
        metrics["prediction_words"] = int(values["prediction_words"])
    window = re.search(r"^TB_WINDOW\s+(.*)$", log_text, re.MULTILINE)
    if window:
        values = _key_values(window.group(1))
        metrics["activity_window_cycles"] = float(values["cycles"])
        metrics["activity_window_inferences"] = int(values["inferences"])
    return metrics


def _power_mw(label: str, report_text: str) -> Optional[float]:
    match = re.search(label + r"\s*=\s*([0-9.eE+-]+)\s*([munp]?W)", report_text)
    if not match:
        return None
    return float(match.group(1)) * _POWER_UNITS_TO_MW[match.group(2)]


# A net without simulated activity gets the tool's default activity, and the report does not say so.
# The simulated netlist is the reported one, so nearly every net and pin must be found. The limit is
# high because the activity file of another design still matched 97% of the nets, at twice the power.
MIN_ANNOTATED_PCT = 99.0


def _parse_saif_power(reports_path: Path, metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Power of the netlist with the simulated activity annotated (Design Compiler report_power)."""
    report = reports_path / "report_power_saif.rpt"
    if not report.exists():
        return {}
    text = report.read_text(encoding="utf-8", errors="replace")
    dynamic = _power_mw(r"Total Dynamic Power", text)
    leakage = _power_mw(r"Cell Leakage Power", text)
    if dynamic is None or leakage is None:
        raise ValueError("Could not read the power values in %s." % report)
    power: Dict[str, Any] = {"power_source": "saif", "dynamic_power_mw": dynamic, "leakage_power_mw": leakage}
    # The corner of this power number. It is the typical corner of dc/netlist_setup.tcl,
    # not the corner of the synthesis: the two power values of a reply are not at the same voltage.
    condition = re.search(r"^Operating Conditions:\s*(\S+)", text, re.MULTILINE)
    if condition:
        power["power_operating_condition"] = condition.group(1)
    if "activity_window_cycles" in metrics:
        power["saif_window_cycles"] = metrics["activity_window_cycles"]
    if metrics.get("clock_period_ns") is not None:
        # mW * ns = pJ
        power["energy_per_inference_nj"] = (
            (dynamic + leakage) * metrics["execution_cycles"] * metrics["clock_period_ns"] / 1000.0
        )
    # report_saif -hier:  " Nets   144864(100.00%)   0(0.00%)   0(0.00%)   144864"
    # first percentage = objects whose activity was read from the SAIF file
    coverage = reports_path / "report_saif.rpt"
    text = coverage.read_text(encoding="utf-8", errors="replace") if coverage.exists() else ""
    for kind in ("nets", "pins"):
        row = re.search(r"^\s*%s\s+\d+\(\s*([0-9.]+)%%\)" % kind, text, re.MULTILINE | re.IGNORECASE)
        if row is None:
            raise ValueError("%s does not say how many %s have simulated activity, so the power is not used."
                             % (coverage.name, kind))
        annotated = float(row.group(1))
        if annotated < MIN_ANNOTATED_PCT:
            raise ValueError("Only %.2f%% of the %s have simulated activity (%g%% needed), so the power is not used."
                             % (annotated, kind, MIN_ANNOTATED_PCT))
        power["saif_annotated_%s_pct" % kind] = annotated
    return power


def parse_vcs_reports(reports_dir: str) -> Dict[str, Any]:
    """
    Parse the simulation log in `reports_dir` and, when present, the activity-based power report.

    Raises:
        FileNotFoundError: vcs_simulation.log is missing.
        ValueError:        the log reports a failure, has no cycle count, or its parts do not add up,
                           or the power report does not rest on the simulated activity.
    """
    reports_path = Path(reports_dir)
    vcs_log = reports_path / "vcs_simulation.log"
    if not vcs_log.exists():
        raise FileNotFoundError(
            "Expected report not found: %s\nEnsure 'make sim' completed successfully." % vcs_log
        )
    metrics = _parse_vcs_log(vcs_log.read_text(encoding="utf-8", errors="replace"))
    metrics.update(_parse_saif_power(reports_path, metrics))
    return metrics
