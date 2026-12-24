"""
EDA job server — runs next to the licensed tools.

The server code is this folder. The hardware project (RTL, testbench, libraries) is a
separate folder that never leaves the machine: $FSO_HW_DIR, by default fsl-hd/ next to
this one. docs/hardware_interface.md says what it must contain.

Responsibilities:
  - Listen for JSON jobs from the client and run them one after another (one license).
  - Run json_to_svh.py → make synth → parse_dc.py, and for Path 3 also
    make sim → parse_vcs.py, entirely on this machine.
  - Return numbers and their provenance; never a report, netlist or RTL file.
  - Let the client poll, so no connection stays open during a synthesis.

Protocol (newline-delimited JSON):
  Submit: {"action": "submit", "params": {...}, "run_path3": false|true}
          -> {"job_id": <int>, "status": "accepted"}   the server chooses the id
  Poll:   {"action": "status", "job_id": <int>}
          -> {"job_id": <int>, "status": "queued"|"running"}
          -> {"job_id": <int>, "status": "success", "metrics": {...}, "provenance": {...}}
          -> {"job_id": <int>, "status": "error"|"timeout"|"timing_violated",
              "reason": "...", "metrics": {...}, "provenance": {...}}

A Path 2 job synthesizes. A Path 3 job simulates the netlist of the same parameters: it
reuses the netlist when the last synthesis was this design and synthesizes it otherwise,
so jobs of several clients may be interleaved.

A job succeeds only if the run behind its numbers checks out:
  - json_to_svh.py accepted the parameters (it refuses what the core cannot be built with);
  - the Design Compiler log of this job has no `Error:` line and no unresolved
    reference outside the black boxes the hardware project allows (Design Compiler
    keeps running after a link error and still writes reports);
  - the report files hold no `Error:` line, and the clock period in the timing
    report is the one this job set;
  - in Path 3, the testbench checked its result and printed TB_RESULT: PASS.
`metrics` are numbers with the unit in the key name. `provenance` says what produced
them: hashes of the generated header and TCL, an identity of the hardware project (hashes
only; file names and contents stay on this machine), tool versions, the counts of
the synthesis log, the summary of the synthesis script (`synth_summary`: corner, hold
violations, unconstrained endpoints, ...), timestamps.
A failed Path 3 job says what the testbench reported and still returns the synthesis metrics.

This file must stay Python 3.6 compatible.
"""

import collections
import hashlib
import json
import logging
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import json_to_svh
from parsers.parse_dc import parse_dc_log, parse_dc_reports
from parsers.parse_vcs import failure_reason, parse_vcs_reports

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("eda_server")

# ── Configuration ────────────────────────────────────────────────────────────
# The protocol has no authentication, so listen on this machine only and reach the
# server through an SSH tunnel. EDA_BIND overrides this on a trusted network.
HOST = os.environ.get("EDA_BIND", "127.0.0.1")
PORT = int(os.environ.get("EDA_PORT", "5000"))

# Limit for one tool run (one synthesis, or one simulation with its power report).
TOOL_TIMEOUT_SECONDS = int(os.environ.get("EDA_TOOL_TIMEOUT", "7200"))
# A client that connects and sends nothing is dropped after this time.
CONNECTION_TIMEOUT_SECONDS = 30
# Finished jobs whose results are kept for polling; the oldest are dropped first.
MAX_FINISHED_JOBS = 1000

WORK_DIR    = Path(__file__).resolve().parent
HW_DIR      = json_to_svh.HW_DIR
REPORTS_DIR = HW_DIR / "reports"

# The Makefile saves the Design Compiler output here (`... | tee reports/dc_dse_run.log`).
DC_LOG_NAME = "dc_dse_run.log"
# Files of the synthesis script: the status (first line "STATUS=OK" or "STATUS=FAILED ..."),
# a key=value summary (corner, hold violations, unconstrained endpoints, ...) and the link check.
SYNTH_STATUS_NAME = "synth_status.txt"
SYNTH_SUMMARY_NAME = "synth_summary.txt"
LINK_CHECK_NAME = "link_check.rpt"
VCS_SIM_LOG_NAME = "vcs_simulation.log"
VCS_COMPILE_LOG_NAME = "vcs_compile.log"

# Version of the reply format. 2: replies carry `provenance` and the synthesis-log counts.
# 3: the server chooses the job id; `rtl_config_class` is "reference" or "variant".
SCHEMA_VERSION = 3
# A simulation clock (printed with one decimal) may differ from the synthesis clock by rounding.
SIM_PERIOD_TOLERANCE_NS = 0.06

# ── Job Registry & Queue ──────────────────────────────────────────────────────
task_queue: queue.Queue = queue.Queue()
job_registry: "collections.OrderedDict[int, Dict[str, Any]]" = collections.OrderedDict()
registry_lock = threading.Lock()
_last_job_id = 0
FINAL_STATUSES = frozenset({"success", "error", "timeout", "timing_violated"})

# The design whose netlist and reports are in REPORTS_DIR (worker thread only):
# {"params": ..., "job_id": ..., "clock_period_ns": ..., "provenance": ..., "log": ...}.
# None until a synthesis has passed every check.
_synthesized: Optional[Dict[str, Any]] = None


class JobError(RuntimeError):
    """A job that must not report results. `metrics` holds what is still worth returning."""

    def __init__(self, reason: str, metrics: Optional[Dict[str, Any]] = None) -> None:
        RuntimeError.__init__(self, reason)
        self.metrics = metrics


# ── Provenance helpers ────────────────────────────────────────────────────────

def _utc(timestamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_identity(directory: Path, skip: frozenset = frozenset()) -> Dict[str, Any]:
    """Number of files under `directory` and one SHA-256 over their relative paths and contents."""
    if not directory.is_dir():
        return {"file_count": 0, "sha256": None}
    lines = []
    for path in sorted(p for p in directory.rglob("*") if p.is_file() and p.name not in skip):
        lines.append("%s\t%s" % (path.relative_to(directory).as_posix(), _sha256_file(path)))
    return {"file_count": len(lines), "sha256": hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()}


def hardware_identity(hw_dir: Path) -> Dict[str, Any]:
    """
    Identity of the hardware project behind a run, computed here on the server.

    Only counts and digests leave this function: the RTL is unpublished, so neither
    file names nor contents are returned. Two runs used the same RTL exactly when
    `rtl_hdl_sha256` and `rtl_include_sha256` are equal, and the same testbench when
    `testbench_sha256` is. The two generated headers are left out (they have their own hashes).
    """
    generated = frozenset({"config_macros.svh", "tb_macros.svh"})
    hdl = _tree_identity(hw_dir / "verilog" / "hdl")
    include = _tree_identity(hw_dir / "verilog" / "include", skip=generated)
    testbench = _tree_identity(hw_dir / "verilog" / "tb", skip=generated)
    config = [hw_dir / "flow_config.tcl", hw_dir / "flow_config.mk"]
    return {
        "rtl_hdl_file_count": hdl["file_count"],
        "rtl_hdl_sha256": hdl["sha256"],
        "rtl_include_file_count": include["file_count"],
        "rtl_include_sha256": include["sha256"],
        "testbench_sha256": testbench["sha256"],
        "flow_config_sha256": hashlib.sha256("\n".join(
            _sha256_file(path) for path in config if path.is_file()).encode("utf-8")).hexdigest(),
        "rtl_identity_method": "sha256 over sorted lines 'relative path<TAB>sha256(file)'",
    }


def _git_state(directory: Path) -> Dict[str, Any]:
    """Commit of the checkout that holds the server scripts, or the reason there is none."""
    try:
        # A copy that merely sits inside some other repository is not a checkout of this project.
        tracked = subprocess.run(["git", "-C", str(directory), "ls-files", "--error-unmatch", "eda_server.py"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=20)
        if tracked.returncode != 0:
            return {"server_git_commit": None, "server_git_reason": "the server scripts are not in a git checkout"}
        head = subprocess.run(["git", "-C", str(directory), "rev-parse", "HEAD"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=20)
        dirty = subprocess.run(["git", "-C", str(directory), "status", "--porcelain", "--", "."],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=20)
        if head.returncode != 0:
            return {"server_git_commit": None, "server_git_reason": head.stderr.strip()[:200]}
        return {"server_git_commit": head.stdout.strip(), "server_git_dirty": bool(dirty.stdout.strip())}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"server_git_commit": None, "server_git_reason": "git not available: %s" % exc}


def _scripts_identity() -> str:
    """One SHA-256 over the flow code on this server (scripts, parsers, Makefile, TCL templates)."""
    files = sorted(WORK_DIR.glob("*.py")) + [WORK_DIR / "Makefile"] + sorted((WORK_DIR / "parsers").glob("*.py"))
    files += sorted(path for path in (WORK_DIR / "dc").glob("*.tcl") if path != json_to_svh.TCL_OUTPUT)
    lines = ["%s\t%s" % (path.relative_to(WORK_DIR).as_posix(), _sha256_file(path)) for path in files if path.is_file()]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


_static_provenance: Optional[Dict[str, Any]] = None


def _server_provenance() -> Dict[str, Any]:
    """What does not change while the server runs (computed once)."""
    global _static_provenance
    if _static_provenance is None:
        static = {"schema_version": SCHEMA_VERSION, "server_scripts_sha256": _scripts_identity()}
        static.update(_git_state(WORK_DIR))
        _static_provenance = static
    return dict(_static_provenance)


def _vcs_version(reports_dir: Path) -> Optional[str]:
    log = reports_dir / VCS_COMPILE_LOG_NAME
    if not log.is_file():
        return None
    match = re.search(r"Version\s+(\S+)\s+--", log.read_text(encoding="utf-8", errors="replace"))
    return match.group(1) if match else None


# ── Log helpers ───────────────────────────────────────────────────────────────

def _format_params_for_log(params: Dict[str, Any]) -> str:
    """One line per kind of parameter: what sets the hardware, what sets the flow, the rest."""
    kinds = (("hardware", json_to_svh.RTL_PARAMS), ("flow", json_to_svh.FLOW_PARAMS))
    lines = []
    for title, names in kinds:
        lines.append("  %s: %s" % (title, ", ".join("%s=%s" % (k, params[k]) for k in names if k in params)))
    known = set(json_to_svh.RTL_PARAMS) | set(json_to_svh.FLOW_PARAMS)
    lines.append("  software model only: %s" % ", ".join("%s=%s" % (k, params[k]) for k in sorted(params) if k not in known))
    return "\n".join(lines)


def _format_metrics_for_log(metrics: Dict[str, Any]) -> str:
    """Format metrics dict into short lines (one key=value per line)."""
    lines = []
    for k, v in sorted(metrics.items()):
        if isinstance(v, float):
            lines.append(f"    {k}={v:.4g}")
        elif isinstance(v, int) and abs(v) >= 1e6:
            lines.append(f"    {k}={float(v):.4g}")
        else:
            lines.append(f"    {k}={v}")
    return "\n".join(lines) if lines else "    (empty)"


_tool = None  # type: Optional[subprocess.Popen]    # the make target that runs now


def _stop_tool(process):
    # type: (subprocess.Popen) -> None
    """Stop a make target and everything it started: SIGTERM, and SIGKILL after 10 s."""
    for sig, grace in ((signal.SIGTERM, 10), (signal.SIGKILL, None)):
        try:
            os.killpg(process.pid, sig)
        except OSError:          # the group is gone
            return
        try:
            process.communicate(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            continue


def _run_tool(command, what):
    # type: (list, str) -> None
    """
    Run one make target; a non-zero exit is a JobError with the end of the tool output.

    The target runs in its own process group, and the whole group is stopped on a timeout
    and when the server stops: killing only `make` would leave the synthesis running,
    holding the license and writing into the reports of the next job.
    """
    global _tool
    _tool = process = subprocess.Popen(command, cwd=str(WORK_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, errors="replace", start_new_session=True)
    try:
        out, err = process.communicate(timeout=TOOL_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        _stop_tool(process)
        raise
    finally:
        _tool = None
    if process.returncode != 0:
        raise JobError("%s failed (exit %s):\n%s" % (what, process.returncode, (err or out or "")[-2000:]))


def _translate(params: Dict[str, Any]) -> Dict[str, Any]:
    """Run json_to_svh.py and return what it reports about the generated files."""
    result = subprocess.run(
        [sys.executable or "python3", str(WORK_DIR / "json_to_svh.py")],
        input=json.dumps(params),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        timeout=60,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise JobError("json_to_svh.py failed: " + err)
    for line in result.stdout.splitlines():
        if line.startswith(json_to_svh.INFO_PREFIX):
            return json.loads(line[len(json_to_svh.INFO_PREFIX):])
    raise JobError("json_to_svh.py did not report what it generated.")


def _fresh(path: Path, started: float) -> bool:
    """True if `path` was written by the job that started at `started` (2 s of clock slack)."""
    return path.is_file() and path.stat().st_mtime >= started - 2.0


def _allowed_black_boxes(started: float) -> List[str]:
    """References the hardware project lets stay unresolved, as the synthesis script reports them."""
    path = REPORTS_DIR / LINK_CHECK_NAME
    if not _fresh(path, started):
        return []
    match = re.search(r"^allowed_black_boxes=(.*)$", path.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
    return [name for name in match.group(1).split(",") if name] if match else []


def _check_synthesis_log(started: float) -> Dict[str, Any]:
    """
    Read the Design Compiler log of this job. Returns the counts; raises JobError when
    the log is missing, older than the job, or shows a run that cannot be trusted.
    """
    log_path = REPORTS_DIR / DC_LOG_NAME
    if not _fresh(log_path, started):
        raise JobError("Synthesis log %s of this job not found: the netlist cannot be verified." % DC_LOG_NAME)
    log = parse_dc_log(log_path.read_text(encoding="utf-8", errors="replace"), _allowed_black_boxes(started))
    counts = {"synth_log_error_count": log["synth_log_error_count"],
              "synth_log_warning_count": log["synth_log_warning_count"]}
    if not log["synth_log_ok"]:
        raise JobError("Synthesis log check failed: " + log["synth_log_reason"], metrics=counts)
    status_path = REPORTS_DIR / SYNTH_STATUS_NAME
    lines = status_path.read_text(encoding="utf-8", errors="replace").splitlines() if _fresh(status_path, started) else []
    first = lines[0].strip() if lines else "no status"
    if not first.startswith("STATUS=OK"):
        raise JobError("Synthesis script reported %r in %s." % (first, SYNTH_STATUS_NAME), metrics=counts)
    return log


_PRIVATE_SUMMARY_KEYS = ("critical_path_start", "critical_path_end", "target_library")


def _read_synth_summary(started: float) -> Optional[Dict[str, str]]:
    """
    The key=value summary that the synthesis script of this job wrote, or None.

    What names the hardware is left out: the end points of the critical path, the cell
    library, and every value with a "/" (instance names, paths of this machine).
    """
    path = REPORTS_DIR / SYNTH_SUMMARY_NAME
    if not _fresh(path, started):
        return None
    summary = {}  # type: Dict[str, str]
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        key, separator, value = line.partition("=")
        key = key.strip()
        if separator and key and "/" not in value and key not in _PRIVATE_SUMMARY_KEYS:
            summary[key] = value.strip()
    return summary


def _simulation_failure(started: float) -> str:
    """What the testbench of this job reported, as a sentence for the failure reason ("" if nothing)."""
    log_path = REPORTS_DIR / VCS_SIM_LOG_NAME
    if not _fresh(log_path, started):
        return ""
    reason = failure_reason(log_path.read_text(encoding="utf-8", errors="replace"))
    return "The testbench reported: %s" % reason if reason else ""


def _merge_simulation(metrics: Dict[str, Any], vcs_metrics: Dict[str, Any]) -> Dict[str, Any]:
    """
    Add the simulation metrics to the synthesis metrics without overwriting any.

    A simulation key that a synthesis key already uses is stored as `sim_<key>` (and
    left out when it is None): `{**synthesis, **simulation}` replaced the synthesis
    clock period with None whenever the simulation log had no clock line.
    """
    combined = dict(metrics)
    for key, value in vcs_metrics.items():
        if key not in metrics:
            combined[key] = value
        elif value is not None:
            combined["sim_" + key] = value
    return combined


def _synthesize(job_id: int, params: Dict[str, Any], provenance: Dict[str, Any]) -> None:
    """Translate the parameters and synthesize them. Sets `_synthesized` when the run can be trusted."""
    global _synthesized
    _synthesized = None
    missing = [name for name in ("flow_config.tcl", "flow_config.mk") if not (HW_DIR / name).is_file()]
    if missing:
        raise JobError("no hardware project at %s (%s missing): set FSO_HW_DIR, see docs/hardware_interface.md"
                       % (HW_DIR, ", ".join(missing)))
    info = _translate(params)
    for key in ("header_sha256", "tcl_sha256", "tb_macros_sha256", "tcl_template_sha256", "rtl_config_class", "features_per_segment",
                "macros", "params_without_rtl_effect", "params_not_applied", "clock_period_ns"):
        provenance[key] = info[key]
    provenance.update(hardware_identity(HW_DIR))
    logger.info("[Job %d] Translation complete (%s configuration).", job_id, info["rtl_config_class"])

    started = time.time()
    try:
        _run_tool(["make", "synth", "SYNTH_MODE=" + info["synth_mode"], "TOP_MODULE=" + info["top_module"]], "make synth")
    except JobError as exc:
        # Say what the log shows, if the tool got far enough to write one.
        try:
            _check_synthesis_log(started)
        except JobError as log_exc:
            if log_exc.metrics:
                raise JobError("%s\n%s" % (exc, log_exc), metrics=log_exc.metrics)
        raise
    provenance["synth_elapsed_s"] = round(time.time() - started, 2)

    # Design Compiler exits 0 after link errors: read its log before its reports.
    log = _check_synthesis_log(started)
    for key in ("synth_log_error_count", "synth_log_warning_count", "synth_log_errors_by_code",
                "synth_log_warnings_by_code", "synth_log_unresolved_references"):
        provenance[key] = log[key]
    provenance["synth_summary"] = _read_synth_summary(started)
    netlist = REPORTS_DIR / "synth_netlist.v"
    provenance["netlist_sha256"] = _sha256_file(netlist) if netlist.is_file() else None
    provenance["synth_job_id"] = job_id
    logger.info("[Job %d] Synthesis complete (log: %d errors, %d warnings).", job_id,
                log["synth_log_error_count"], log["synth_log_warning_count"])

    log_counts = {"synth_log_error_count": log["synth_log_error_count"],
                  "synth_log_warning_count": log["synth_log_warning_count"]}
    try:
        metrics = parse_dc_reports(str(REPORTS_DIR), constrained_period_ns=info["clock_period_ns"])
    except (ValueError, FileNotFoundError) as exc:
        raise JobError(str(exc), metrics=log_counts)
    provenance["tool_versions"]["dc_shell"] = log["dc_version"] or metrics.get("dc_version")
    if metrics["report_error_count"]:
        raise JobError(
            "Design Compiler printed %d Error line(s) into the report files %s: the reports describe "
            "a design that did not link." % (metrics["report_error_count"], metrics["report_errors_by_code"]),
            metrics=log_counts)
    metrics.update(log_counts)
    metrics["rtl_config_class"] = info["rtl_config_class"]
    logger.info("[Job %d] Synthesis metrics:\n%s", job_id, _format_metrics_for_log(metrics))
    _synthesized = {"params": dict(params), "job_id": job_id, "metrics": metrics,
                    "synth_mode": info["synth_mode"], "top_module": info["top_module"],
                    "provenance": dict(provenance, tool_versions=dict(provenance["tool_versions"]))}


def _simulate(job_id: int, design: Dict[str, Any], provenance: Dict[str, Any]) -> Dict[str, Any]:
    """Gate-level simulation of the synthesized design; synthesis and simulation metrics together."""
    metrics = design["metrics"]
    netlist = REPORTS_DIR / "synth_netlist.v"
    if not netlist.is_file() or _sha256_file(netlist) != design["provenance"]["netlist_sha256"]:
        raise JobError("the netlist on disk is not the one job %d synthesized" % design["job_id"], metrics=metrics)
    logger.info("[Job %d] Starting gate-level simulation (top_module=%s).", job_id, design["top_module"])
    started = time.time()
    try:
        _run_tool(["make", "sim", "SYNTH_MODE=" + design["synth_mode"], "TOP_MODULE=" + design["top_module"]], "make sim")
    except JobError as exc:
        # make only says "Error 1": add what the testbench reported, and keep the synthesis result.
        raise JobError(("%s\n%s" % (exc, _simulation_failure(started))).rstrip(), metrics=metrics)
    finally:
        provenance["sim_elapsed_s"] = round(time.time() - started, 2)
    provenance["tool_versions"]["vcs"] = _vcs_version(REPORTS_DIR)

    try:
        vcs_metrics = parse_vcs_reports(str(REPORTS_DIR))
    except (ValueError, FileNotFoundError) as exc:
        raise JobError("Simulation log check failed: %s" % exc, metrics=metrics)
    combined = _merge_simulation(metrics, vcs_metrics)
    sim_period = combined.get("sim_clock_period_ns")
    if sim_period is not None and abs(float(sim_period) - metrics["clock_period_ns"]) > SIM_PERIOD_TOLERANCE_NS:
        raise JobError(
            "The simulation ran with a %.3f ns clock, the synthesis with %.3f ns: the testbench header "
            "belongs to another job." % (float(sim_period), metrics["clock_period_ns"]), metrics=metrics)
    logger.info("[Job %d] Simulation metrics:\n%s", job_id, _format_metrics_for_log(vcs_metrics))
    return combined


def _run_job(job_id: int, params: Dict[str, Any], run_path3: bool) -> None:
    """One job on the worker thread: synthesis (Path 2), and its simulation (Path 3) if asked for."""
    started = time.time()
    _set_status(job_id, "running")
    logger.info("[Job %d] Starting path %d\n%s", job_id, 3 if run_path3 else 2, _format_params_for_log(params))
    own = {"job_id": job_id, "path": "path3" if run_path3 else "path2", "started_at_utc": _utc(started),
           "params_sha256": hashlib.sha256(json.dumps(params, sort_keys=True).encode("utf-8")).hexdigest()}
    provenance = dict(_server_provenance(), tool_versions={}, **own)
    try:
        if run_path3 and _synthesized is not None and params == _synthesized["params"]:
            logger.info("[Job %d] Reusing the netlist of job %d.", job_id, _synthesized["job_id"])
            carried = _synthesized["provenance"]
            provenance = dict(carried, tool_versions=dict(carried["tool_versions"]), **own)
        else:
            _synthesize(job_id, params, provenance)
        design = _synthesized
        metrics = design["metrics"]
        if not metrics["timing_met"]:
            slack = metrics["timing_slack_ns"]
            reason = "Timing violated: slack %.2f ns%s." % (
                slack, "" if slack <= -0.005 else " (a violation smaller than the resolution of the report)")
            logger.warning("[Job %d] %s", job_id, reason)
            _set_status(job_id, "timing_violated", metrics=metrics, provenance=provenance, reason=reason)
            return
        if run_path3:
            metrics = _simulate(job_id, design, provenance)
        _set_status(job_id, "success", metrics=metrics, provenance=provenance)
        logger.info("[Job %d] Success.", job_id)
    except subprocess.TimeoutExpired:
        logger.error("[Job %d] Timed out after %ds.", job_id, TOOL_TIMEOUT_SECONDS)
        _set_status(job_id, "timeout", reason="A tool run exceeded the limit of %d s." % TOOL_TIMEOUT_SECONDS,
                    provenance=provenance)
    except JobError as exc:
        logger.error("[Job %d] Error: %s", job_id, exc)
        _set_status(job_id, "error", reason=str(exc), metrics=exc.metrics, provenance=provenance)
    except Exception as exc:  # the worker must survive any job
        logger.exception("[Job %d] Error: %s", job_id, exc)
        _set_status(job_id, "error", reason=str(exc) or type(exc).__name__, provenance=provenance)


def _set_status(
    job_id: int,
    status: str,
    metrics: Optional[Dict[str, Any]] = None,
    reason: Optional[str] = None,
    provenance: Optional[Dict[str, Any]] = None,
) -> None:
    now = time.time()
    with registry_lock:
        entry = job_registry.setdefault(job_id, {})
        entry["status"] = status
        entry["updated_at"] = now
        if metrics is not None:
            entry["metrics"] = metrics
        if reason is not None:
            entry["reason"] = reason
        if provenance is not None:
            provenance = dict(provenance)
            if "submitted_at" in entry:
                provenance["submitted_at_utc"] = _utc(entry["submitted_at"])
            provenance["finished_at_utc"] = _utc(now)
            entry["provenance"] = provenance
        if status in FINAL_STATUSES:
            finished = [key for key, value in job_registry.items() if value["status"] in FINAL_STATUSES]
            for key in finished[:-MAX_FINISHED_JOBS]:
                del job_registry[key]


def _worker_loop() -> None:
    """Single worker thread: pops jobs from queue and runs synthesis serially."""
    logger.info("Worker thread started — waiting for tasks.")
    while True:
        job_id, params, run_path3 = task_queue.get()
        try:
            _run_job(job_id, params, run_path3)
        finally:
            task_queue.task_done()


# ── Request Handlers ──────────────────────────────────────────────────────────

def _handle_submit(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Queue one job. The server chooses the id: ids chosen by clients (for example trial
    numbers that start at 0) collide, and a client then reads the result of another one.
    """
    global _last_job_id
    params = payload.get("params")
    if not isinstance(params, dict):
        return {"status": "error", "reason": "submit needs \"params\": an object with the design parameters"}
    run_path3 = payload.get("run_path3", False)
    if not isinstance(run_path3, bool):
        return {"status": "error", "reason": "run_path3 must be true or false"}
    now = time.time()
    with registry_lock:
        _last_job_id += 1
        job_id = _last_job_id
        job_registry[job_id] = {"status": "queued", "submitted_at": now, "updated_at": now}
    task_queue.put((job_id, params, run_path3))
    logger.info("[Job %d] Queued (path %d, %d waiting).", job_id, 3 if run_path3 else 2, task_queue.qsize())
    return {"job_id": job_id, "status": "accepted"}


def _handle_status(payload: Dict[str, Any]) -> Dict[str, Any]:
    job_id = payload.get("job_id")
    with registry_lock:
        entry = dict(job_registry.get(job_id) or {})   # a copy: the worker may update the entry meanwhile

    if not entry:
        return {"job_id": job_id, "status": "error", "reason": "unknown job_id"}

    response: Dict[str, Any] = {"job_id": job_id, "status": entry["status"]}
    if "metrics" in entry:
        response["metrics"] = entry["metrics"]
    if "reason" in entry:
        response["reason"] = entry["reason"]
    if "provenance" in entry:
        response["provenance"] = entry["provenance"]
    return response


def _dispatch(payload: Dict[str, Any]) -> Dict[str, Any]:
    action = payload.get("action", "")
    if action == "submit":
        return _handle_submit(payload)
    elif action == "status":
        return _handle_status(payload)
    else:
        return {"status": "error", "reason": f"unknown action: {action!r}"}


# ── Connection Handler ────────────────────────────────────────────────────────

def _handle_connection(conn: socket.socket, addr) -> None:
    logger.debug("Connection from %s", addr)
    conn.settimeout(CONNECTION_TIMEOUT_SECONDS)
    try:
        data = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
            if data.endswith(b"\n"):
                break

        payload = json.loads(data.decode("utf-8").strip())
        if not isinstance(payload, dict):
            raise ValueError("a message must be a JSON object")
        response = _dispatch(payload)
        conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
    except json.JSONDecodeError as exc:
        error = json.dumps({"status": "error", "reason": f"JSON decode error: {exc}"}) + "\n"
        conn.sendall(error.encode("utf-8"))
    except Exception as exc:
        logger.exception(f"Unexpected error handling {addr}: {exc}")
        error = json.dumps({"status": "error", "reason": str(exc)}) + "\n"
        try:
            conn.sendall(error.encode("utf-8"))
        except Exception:
            pass
    finally:
        conn.close()


# ── Main Server Loop ──────────────────────────────────────────────────────────

def _on_terminate(signum, frame):
    """`kill` ends the server the way Ctrl-C does, so that main() can stop the running tool."""
    raise KeyboardInterrupt


def main() -> None:
    signal.signal(signal.SIGTERM, _on_terminate)
    # Start the single worker thread (serializes EDA jobs for license compliance)
    worker = threading.Thread(target=_worker_loop, daemon=True, name="eda-worker")
    worker.start()

    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind((HOST, PORT))
    server_sock.listen(16)
    logger.info(f"EDA Server listening on {HOST}:{PORT}")

    try:
        while True:
            conn, addr = server_sock.accept()
            conn_thread = threading.Thread(
                target=_handle_connection,
                args=(conn, addr),
                daemon=True,
            )
            conn_thread.start()
    except KeyboardInterrupt:
        logger.info("Shutting down EDA Server.")
    finally:
        server_sock.close()
        running = _tool
        if running is not None:
            logger.info("Stopping the running tool.")
            try:
                os.killpg(running.pid, signal.SIGTERM)
            except OSError:
                pass


if __name__ == "__main__":
    main()
