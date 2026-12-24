"""
hardware.py — Path 2 (synthesis) and Path 3 (gate-level simulation) of the HD core.

One call is one job on the EDA server. A Path 3 job synthesizes the design, simulates
the netlist and measures power from the simulated activity; a Path 2 job stops after
the synthesis.

What the numbers mean:
  - They describe the synthesized block alone (`scope`). The software model of Path 1
    describes another system: a CNN, an encoder and a class search in RRAM. The HD core
    searches its own class memory, so nothing of Path 1 is added here; a sum of both
    would count the class search twice and leave the CNN out.
  - A number that was not measured stays None, and `reasons` says why. Synthesis alone
    has no cycle count, so it gives neither latency nor energy.

    latency (us) = cycles of one inference x clock period (ns) / 1000
    energy (uJ)  = power from simulated activity (mW) x latency (us) / 1000
    area (mm^2)  = cell and macro area of the synthesis (um^2) / 1e6
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from dse_framework.network.eda_client import EDAClientError, evaluate_remote

logger = logging.getLogger(__name__)

# Version of the server's reply format this client reads.
SERVER_SCHEMA_VERSION = 3

NO_SIMULATION = "synthesis gives no cycle count: latency and energy need the simulation (Path 3)"
NO_ACTIVITY_POWER = "the server reported no power from simulated activity"


def latency_us(cycles: float, clock_period_ns: float) -> float:
    """cycles x ns = ns; / 1000 = us."""
    return cycles * clock_period_ns * 1e-3


def energy_uj(power_mw: float, time_us: float) -> float:
    """1 mW x 1 us = 1 nJ; / 1000 = uJ."""
    return power_mw * time_us * 1e-3


def evaluate_hardware(
    params: Dict[str, Any],
    simulate: bool = True,
    eda_host: str = "EDA_SERVER_IP",
    eda_port: int = 5000,
) -> Dict[str, Any]:
    """
    Synthesize a design and, with `simulate`, run and measure one inference on its netlist.

    Returns:
        status        "success", or "failed" with `reason`
        eda_status    the server's status: "success", "error", "timeout",
                      "timing_violated", or "network_error"
        metrics       {"area_mm2", "timing_us", "energy_uj"}; None where not measured
        reasons       {metric: why it is None}
        sources       {metric: what it was computed from}
        scope         the synthesized top module
        server        every number the server returned, also for a failed job
        provenance    hashes and tool versions the server reported
    """
    result: Dict[str, Any] = {
        "status": "failed", "eda_status": None, "reason": None,
        "metrics": {"area_mm2": None, "timing_us": None, "energy_uj": None},
        "reasons": {}, "sources": {}, "scope": params.get("top_module", "hd_top"),
        "server": {}, "provenance": None,
    }
    try:
        reply = evaluate_remote(params, host=eda_host, port=eda_port, run_path3=simulate)
    except EDAClientError as exc:
        logger.error("EDA server: %s", exc)
        return dict(result, eda_status="network_error", reason=str(exc))

    server = reply.get("metrics") or {}
    result.update(eda_status=reply.get("status"), server=server, provenance=reply.get("provenance"))
    if reply.get("status") != "success":
        logger.warning("EDA server: %s — %s", reply.get("status"), reply.get("reason", ""))
        return dict(result, reason=reply.get("reason", ""))
    version = (reply.get("provenance") or {}).get("schema_version")
    if version != SERVER_SCHEMA_VERSION:
        return dict(result, reason="the server's reply format is version %r, this client reads version %d"
                                   % (version, SERVER_SCHEMA_VERSION))

    metrics, reasons, sources = result["metrics"], result["reasons"], result["sources"]
    metrics["area_mm2"] = server["area_um2"] / 1e6
    sources["area_mm2"] = "synthesis (report_area)"
    if not simulate:
        reasons["timing_us"] = reasons["energy_uj"] = NO_SIMULATION
    else:
        # The server refuses a simulation whose testbench did not report PASS.
        metrics["timing_us"] = latency_us(server["execution_cycles"], server["clock_period_ns"])
        sources["timing_us"] = "simulated cycles x synthesis clock period"
        if server.get("power_source") == "saif":
            power_mw = server["sim_dynamic_power_mw"] + server["sim_leakage_power_mw"]
            metrics["energy_uj"] = energy_uj(power_mw, metrics["timing_us"])
            sources["energy_uj"] = "power from simulated activity x latency"
        else:
            reasons["energy_uj"] = NO_ACTIVITY_POWER
    result["status"] = "success"
    return result
