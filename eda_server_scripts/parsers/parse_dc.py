"""
parse_dc.py — Design Compiler report and log parser.

Two jobs:

1. `parse_dc_reports(reports_dir)` reads report_area.rpt, report_timing.rpt and
   report_power.rpt and returns the metrics in fixed units.
2. `parse_dc_log(text)` reads the Design Compiler run log and decides whether the
   netlist behind those reports can be trusted. Design Compiler keeps running after
   a link error and still writes reports for the partly linked design, so reports
   that parse are not evidence of a good run.

Returned units (the unit is the suffix of every key):
  area_um2, area_logic_um2, area_macro_blackbox_um2, ...   um^2
  timing_slack_ns, clock_period_ns                         ns (slack >= 0 means met)
  dynamic_power_mw, internal_power_mw, switching_power_mw,
  leakage_power_mw                                         mW

This file runs on the EDA server and must stay Python 3.6 compatible.
"""

import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# The clock whose period the flow sets with create_clock.
PRIMARY_CLOCK = "clk"

# A period read back from the report may differ from the constraint by rounding only
# (reports print two or three decimals).
PERIOD_TOLERANCE_NS = 0.011

_NUM = r"[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"

# ── Unit scaling helpers ──────────────────────────────────────────────────────

_POWER_SCALE = {
    "pw": 1e-9,   # picowatts → mW
    "nw": 1e-6,   # nanowatts → mW
    "uw": 1e-3,   # microwatts → mW
    "mw": 1.0,    # milliwatts (already mW)
    "w":  1e3,    # watts → mW
}  # type: Dict[str, float]


def _scale_power(value, unit):
    # type: (float, str) -> float
    """Convert a power value from the reported unit to mW."""
    key = unit.lower()
    factor = _POWER_SCALE.get(key, _POWER_SCALE.get(key.rstrip("s")))  # "mWs" is read as mW
    if factor is None:
        raise ValueError("Unknown power unit: %r" % unit)
    return value * factor


# ── Messages (Error: / Warning:) in a log or report ───────────────────────────

_MESSAGE_START = re.compile(r"^\s*(Error|Warning):\s*(.*)$")
_MESSAGE_CODE = re.compile(r"\(([A-Z][A-Z0-9_]*-[0-9]+)\)\s*$")
_ANY_START = re.compile(r"^\s*(Error|Warning|Information):")
_UNRESOLVED = re.compile(r"Unable to resolve reference '([^']+)' in '([^']+)'")
_DC_VERSION_BANNER = re.compile(r"^\s*Version\s+(\S+)\s+for\s+\S+", re.MULTILINE)
_DC_VERSION_REPORT = re.compile(r"^Version:\s*(\S+)", re.MULTILINE)


def _messages(text):
    # type: (str) -> List[Tuple[str, str, str]]
    """All `Error:` and `Warning:` messages of a log as (kind, code, text).

    A message can run over several lines; its code, such as (LINK-3), ends the last
    one. A message without a code gets the code "UNCODED".
    """
    lines = text.splitlines()
    found = []  # type: List[Tuple[str, str, str]]
    for index, line in enumerate(lines):
        start = _MESSAGE_START.match(line)
        if not start:
            continue
        kind, message = start.group(1), start.group(2).strip()
        code = _MESSAGE_CODE.search(message)
        follow = index + 1
        while code is None and follow < len(lines) and follow <= index + 4:
            more = lines[follow]
            if not more.strip() or _ANY_START.match(more):
                break
            message += " " + more.strip()
            code = _MESSAGE_CODE.search(message)
            follow += 1
        found.append((kind, code.group(1) if code else "UNCODED", message))
    return found


def _count_by_code(messages, kind):
    # type: (List[Tuple[str, str, str]], str) -> Dict[str, int]
    counts = OrderedDict()  # type: Dict[str, int]
    for message_kind, code, _ in messages:
        if message_kind == kind:
            counts[code] = counts.get(code, 0) + 1
    return dict(counts)


def _format_counts(counts):
    # type: (Dict[str, int]) -> str
    return ", ".join("%s x%d" % (code, n) for code, n in sorted(counts.items()))


def parse_dc_log(log_text, allowed_black_boxes=()):
    # type: (str, Iterable[str]) -> Dict[str, Any]
    """
    Read a Design Compiler run log and say whether the run can be trusted.

    The run is rejected (`synth_log_ok` False, cause in `synth_log_reason`) when the log
      - is empty,
      - has an `Error:` line (link and elaboration errors such as LINK-3, LINK-25,
        ELAB-*, but also CMD-* errors: an option that Design Compiler rejected was
        not applied), or
      - has an unresolved reference (LINK-5) that is not in `allowed_black_boxes`.
    """
    allowed = frozenset(allowed_black_boxes)

    messages = _messages(log_text)
    errors = _count_by_code(messages, "Error")
    warnings = _count_by_code(messages, "Warning")

    unresolved = []  # type: List[str]
    unexpected = []  # type: List[str]
    for kind, code, message in messages:
        match = _UNRESOLVED.search(message)
        if not match:
            continue
        label = "%s in %s" % (match.group(1), match.group(2))
        if label not in unresolved:
            unresolved.append(label)
        if match.group(1) not in allowed and label not in unexpected:
            unexpected.append(label)

    first_errors = []  # type: List[str]
    for kind, code, message in messages:
        if kind == "Error" and message not in first_errors:
            first_errors.append(message)

    reasons = []  # type: List[str]
    if not log_text.strip():
        reasons.append("the synthesis log is empty")
    if errors:
        reasons.append("%d Error line(s) in the synthesis log [%s]; first: %s" % (
            sum(errors.values()), _format_counts(errors), first_errors[0][:300]))
    if unexpected:
        reasons.append("unresolved reference(s) that are not allowed black boxes: %s" % ", ".join(sorted(unexpected)))

    version = _DC_VERSION_BANNER.search(log_text)
    return {
        "synth_log_ok": not reasons,
        "synth_log_reason": "; ".join(reasons) if reasons else None,
        "synth_log_error_count": sum(errors.values()),
        "synth_log_warning_count": sum(warnings.values()),
        "synth_log_errors_by_code": errors,
        "synth_log_warnings_by_code": warnings,
        "synth_log_unresolved_references": sorted(unresolved),
        "synth_log_unexpected_unresolved_references": sorted(unexpected),
        "synth_log_first_errors": first_errors[:5],
        "dc_version": version.group(1) if version else None,
    }


# ── Individual report parsers ─────────────────────────────────────────────────

def _field(report_text, label, as_int=False):
    # type: (str, str, bool) -> Optional[float]
    """The number after `label:` at the start of a line, or None ("undefined" is None)."""
    match = re.search(r"^\s*" + re.escape(label) + r":\s+(" + _NUM + r")\s*$",
                      report_text, re.IGNORECASE | re.MULTILINE)
    if not match:
        return None
    return int(float(match.group(1))) if as_int else float(match.group(1))


def _parse_area_breakdown(report_text):
    # type: (str) -> Dict[str, Any]
    """
    Total cell area and its parts, in um^2.

    `area_logic_um2` is combinational + noncombinational area (standard cells;
    buffers and inverters are part of the combinational area). Macros and black
    boxes are reported apart, because a missing or unlinked block changes the total
    without any change in the logic. A part that the report does not list is None.
    """
    total = _field(report_text, "Total cell area")
    comb = _field(report_text, "Combinational area")
    noncomb = _field(report_text, "Noncombinational area")
    macro = _field(report_text, "Macro/Black Box area")
    if total is None and None not in (comb, noncomb, macro):
        total = comb + noncomb + macro
    if total is None:
        snippet = report_text[:1500]
        raise ValueError(
            "Could not find 'Total cell area' in area report. "
            "Ensure DC synthesis completed successfully. "
            "Report preview:\n---\n%s\n---" % (snippet or "(empty file)")
        )
    return {
        "area_um2": total,
        "area_combinational_um2": comb,
        "area_noncombinational_um2": noncomb,
        "area_buf_inv_um2": _field(report_text, "Buf/Inv area"),
        "area_macro_blackbox_um2": macro,
        "area_logic_um2": comb + noncomb if comb is not None and noncomb is not None else None,
        "num_cells": _field(report_text, "Number of cells", as_int=True),
        "num_macros_blackboxes": _field(report_text, "Number of macros/black boxes", as_int=True),
        "area_report_has_unknown_black_boxes": "(RPT-8)" in report_text,
    }


def _parse_area(report_text):
    # type: (str) -> float
    """Total cell area in um^2."""
    return _parse_area_breakdown(report_text)["area_um2"]


_PATH_GROUP = re.compile(r"^\s*Path Group:\s*(\S+)")
_STARTPOINT = re.compile(r"^\s*Startpoint:")
_CLOCK_EDGE = re.compile(r"^\s*clock\s+(\S+)\s+\((rise|fall)\s+edge\)\s+(" + _NUM + r")\s+(" + _NUM + r")")
_SLACK = re.compile(r"^\s*slack\s+\((MET|VIOLATED)[^)]*\)\s+(" + _NUM + r")", re.IGNORECASE)
UNGROUPED = "(no path group)"


def _path_period(edges):
    # type: (List[Tuple[str, str, float]]) -> Optional[Tuple[str, float]]
    """(clock, period) of one path, from its launch and capture clock edges.

    Only a path launched and captured by the same clock gives a period: one period
    for same-edge paths, half a period for rise-to-fall paths.
    """
    if len(edges) < 2:
        return None
    (launch_clock, launch_edge, launch_time), (capture_clock, capture_edge, capture_time) = edges[0], edges[-1]
    if launch_clock != capture_clock or capture_time <= launch_time:
        return None
    span = capture_time - launch_time
    return capture_clock, round(span if launch_edge == capture_edge else 2.0 * span, 6)


def _parse_timing(report_text, constrained_period_ns=None, primary_clock=PRIMARY_CLOCK):
    # type: (str, Optional[float], str) -> Dict[str, Any]
    """
    Slack per path group and the clock period.

    `timing_slack_ns` is the worst slack over all path groups, wherever the group is
    listed in the report. `clock_period_ns` is, in this order: the constraint the
    flow set (`constrained_period_ns`), the period of the main clock read from the
    report, or None. It is never the longest clock of a multi-clock design.

    Raises ValueError when the report has no slack line, or when the main clock in
    the report has another period than the constraint (the report then belongs to
    another run).
    """
    paths = []  # type: List[Dict[str, Any]]
    current = None  # type: Optional[Dict[str, Any]]

    def path():
        # type: () -> Dict[str, Any]
        return {"group": UNGROUPED, "edges": []}

    for line in report_text.splitlines():
        if _STARTPOINT.match(line):
            current = path()
            continue
        group = _PATH_GROUP.match(line)
        if group:
            current = current or path()
            current["group"] = group.group(1)
            continue
        edge = _CLOCK_EDGE.match(line)
        if edge:
            current = current or path()
            current["edges"].append((edge.group(1), edge.group(2), float(edge.group(4))))
            continue
        slack = _SLACK.match(line)
        if slack:
            current = current or path()
            violated = slack.group(1).upper() == "VIOLATED"
            value = float(slack.group(2))
            current["slack"] = -abs(value) if violated else value
            current["met"] = not violated
            paths.append(current)
            current = None

    if not paths:
        raise ValueError(
            "Could not find timing slack in timing report "
            "(no 'slack (MET)' or 'slack (VIOLATED)' line; an unconstrained design has none)."
        )

    slack_by_group = OrderedDict()  # type: Dict[str, float]
    met = True
    worst = paths[0]
    period_by_clock = OrderedDict()  # type: Dict[str, float]
    for item in paths:
        group = item["group"]
        if group not in slack_by_group or item["slack"] < slack_by_group[group]:
            slack_by_group[group] = item["slack"]
        met = met and item["met"]
        if (item["slack"], item["met"]) < (worst["slack"], worst["met"]):
            worst = item
        period = _path_period(item["edges"])
        if period and period[0] not in period_by_clock:
            period_by_clock[period[0]] = period[1]

    if primary_clock in period_by_clock:
        report_period = period_by_clock[primary_clock]  # type: Optional[float]
    elif len(period_by_clock) == 1 and len(slack_by_group) == 1:
        report_period = list(period_by_clock.values())[0]
    else:
        report_period = None

    if constrained_period_ns is not None:
        constrained_period_ns = float(constrained_period_ns)
        if report_period is not None and abs(report_period - constrained_period_ns) > PERIOD_TOLERANCE_NS:
            raise ValueError(
                "Clock period in the timing report (%.4f ns) does not match the constraint "
                "of this job (%.4f ns): the report belongs to another run." % (report_period, constrained_period_ns)
            )
        period_ns, source = constrained_period_ns, "constraint"  # type: Tuple[Optional[float], Optional[str]]
    elif report_period is not None:
        period_ns, source = report_period, "timing_report"
    else:
        period_ns, source = None, None

    return {
        "timing_slack_ns": worst["slack"],
        "timing_met": met,
        "timing_worst_group": worst["group"],
        "timing_slack_by_group_ns": dict(slack_by_group),
        "clock_period_ns": period_ns,
        "clock_period_source": source,
        "report_clock_period_ns": report_period,
        "clock_period_by_clock_ns": dict(period_by_clock),
    }


def _power(report_text, label, required):
    # type: (str, str, bool) -> Optional[float]
    match = re.search(re.escape(label) + r"\s+=\s+(" + _NUM + r")\s*([a-zA-Z]+)", report_text, re.IGNORECASE)
    if not match:
        if required:
            raise ValueError("Could not find '%s' in power report." % label)
        return None
    return _scale_power(float(match.group(1)), match.group(2))


def _parse_power(report_text):
    # type: (str) -> Dict[str, Optional[float]]
    """
    Dynamic power with its internal and switching parts, and leakage power, in mW.

    Example lines:
      Cell Internal Power  =  21.6750 mW   (12%)
      Net Switching Power  = 161.4741 mW   (88%)
      Total Dynamic Power  = 183.1491 mW  (100%)
      Cell Leakage Power   =  25.7226 uW
    """
    return {
        "dynamic_power_mw": _power(report_text, "Total Dynamic Power", required=True),
        "leakage_power_mw": _power(report_text, "Cell Leakage Power", required=True),
        "internal_power_mw": _power(report_text, "Cell Internal Power", required=False),
        "switching_power_mw": _power(report_text, "Net Switching Power", required=False),
    }


# Header line of report_power and report_timing:
#   Operating Conditions: ssg0p99v125c   Library: <library name>
_OPERATING_CONDITION = re.compile(r"^Operating Conditions:\s*(\S+)", re.MULTILINE)


# ── Public API ────────────────────────────────────────────────────────────────

def parse_dc_reports(reports_dir, constrained_period_ns=None, primary_clock=PRIMARY_CLOCK):
    # type: (str, Optional[float], str) -> Dict[str, Any]
    """
    Parse the three DC report files in `reports_dir`.

    Args:
        constrained_period_ns: the clock period this job set with create_clock. When
            given it is returned as `clock_period_ns`, and a report whose main clock
            has another period is rejected.

    Returns the five keys of the first version of this parser
        area_um2, timing_slack_ns, clock_period_ns, dynamic_power_mw, leakage_power_mw
    plus the slack per path group, the area and power breakdowns, and
        report_error_count / report_warning_count / report_errors_by_code:
            `Error:` and `Warning:` lines that Design Compiler printed into the
            report files themselves (they do not reach the run log).
        dc_version: the tool version in the report header, if any.
        operating_condition: the library corner named in the power (or timing) report
            header, e.g. "ssg0p99v125c"; None if the reports do not name one.

    Raises:
        FileNotFoundError  if a required report file is missing.
        ValueError         if a required field cannot be extracted from the report.
    """
    reports_path = Path(reports_dir)
    texts = OrderedDict()  # type: Dict[str, str]
    for name in ("report_area.rpt", "report_timing.rpt", "report_power.rpt"):
        report = reports_path / name
        if not report.exists():
            raise FileNotFoundError("Expected DC report not found: %s" % report)
        texts[name] = report.read_text(encoding="utf-8", errors="replace")

    metrics = {}  # type: Dict[str, Any]
    metrics.update(_parse_area_breakdown(texts["report_area.rpt"]))
    metrics.update(_parse_timing(texts["report_timing.rpt"], constrained_period_ns, primary_clock))
    metrics.update(_parse_power(texts["report_power.rpt"]))

    messages = []  # type: List[Tuple[str, str, str]]
    for text in texts.values():
        messages.extend(_messages(text))
    errors = _count_by_code(messages, "Error")
    warnings = _count_by_code(messages, "Warning")
    metrics["report_error_count"] = sum(errors.values())
    metrics["report_warning_count"] = sum(warnings.values())
    metrics["report_errors_by_code"] = errors

    version = None
    for text in texts.values():
        match = _DC_VERSION_REPORT.search(text)
        if match:
            version = match.group(1)
            break
    metrics["dc_version"] = version

    # The library corner the power and timing numbers belong to, e.g. "ssg0p99v125c".
    condition = None
    for name in ("report_power.rpt", "report_timing.rpt"):
        match = _OPERATING_CONDITION.search(texts[name])
        if match:
            condition = match.group(1)
            break
    metrics["operating_condition"] = condition
    return metrics
