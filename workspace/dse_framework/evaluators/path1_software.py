"""
path1_software.py — Path 1 Software Simulation Evaluator.

Wraps the existing `sim/` module (CiMLoop + Timeloop) and standardises its
output into the canonical metrics format used by the BO engine.

Canonical output (raw, before normalisation):
  {
    "accuracy":        float,  # 0.0 ~ 1.0
    "energy_uj":       float,  # uJ, digital logic + RRAM
    "timing_us":       float,  # us, digital logic, then RRAM
    "area_mm2":        float,  # mm^2, digital logic + RRAM
    "frequency_hz_requested", "frequency_hz_used", "frequency_clamped":
                       the software model is not run below PATH1_MIN_FREQUENCY_HZ;
                       a lower request is evaluated at the floor and the result says so
  }

Scope: a CNN and an encoder in digital logic (Timeloop) and the class search in RRAM
(CiMLoop). The HD core of Paths 2 and 3 is another system: it has no CNN and searches
its own class memory. The two sets of numbers are not added.

The accuracy is the accuracy of this software model, whose encoder is one random
projection over all features. The HD core encodes in segments with shared weights and
takes unsigned 8-bit features; its accuracy is lower (results/README.md).
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Dict

logger = logging.getLogger(__name__)

# Lowest clock frequency passed to Timeloop / CiMLoop. A request below it is evaluated
# at this value; the result reports both (`frequency_hz_requested`, `frequency_hz_used`).
PATH1_MIN_FREQUENCY_HZ = int(2e8)   # 200 MHz

# The software model divides energy, delay and area by this constant
# (sim/metrics: _normalize(x) = x / BASE); multiply to get uJ, us and mm^2 back.
_SIM_NORMALIZATION_BASE = 3000.0

# Ensure the workspace/HDnn-PIM-Opt directory is on sys.path so we can import sim/
_WORKSPACE_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
_HDNN_ROOT = os.path.join(_WORKSPACE_ROOT, "HDnn-PIM-Opt")
if _HDNN_ROOT not in sys.path:
    sys.path.insert(0, _HDNN_ROOT)


def evaluate_path1(
    params: Dict[str, Any],
    data_args: Dict[str, Any],
    training_args: Dict[str, Any],
    hardware_args: Dict[str, Any],
    cwd: str,
    logger_override=None,
    evaluator_logger=None,
) -> Dict[str, float]:
    """
    Run the full Path 1 software simulation for a single parameter configuration.

    Args:
        params:         BO parameter dict (hd_dim, reram_size, cnn_x_dim_1, etc.)
        data_args:      Dataset config (dataset name, batch sizes, etc.)
        training_args:  Training hyperparameters (epochs, lr, devices, etc.)
        hardware_args:  Hardware config flags (type="cimloop", cnn=True, etc.)
        cwd:            Absolute path to the HDnn-PIM-Opt working directory.
        logger_override: Optional logger for [Path1] result output; defaults to module logger.
        evaluator_logger: Optional logger for sim/Evaluator internals (e.g. image size).
                         If WARNING, suppresses verbose sim logs.

    Returns:
        Canonical metrics dict with raw (un-normalised) values.

    Raises:
        RuntimeError:   If the simulation fails or returns unexpected shapes.
    """
    _log = logger_override or logger
    _eval_log = evaluator_logger if evaluator_logger is not None else _log

    try:
        from sim.evaluator import Evaluator
    except ImportError as exc:
        raise RuntimeError(
            f"Cannot import sim.evaluator. Ensure HDnn-PIM-Opt is on sys.path.\n"
            f"Attempted path: {_HDNN_ROOT}\nOriginal error: {exc}"
        ) from exc

    # ── Clock frequency: required; not run below the floor, and the result says what was used ──
    if "frequency" not in params:
        raise ValueError("params has no 'frequency' (Hz): Path 1 does not assume a clock.")
    frequency_requested = int(params["frequency"])
    if frequency_requested <= 0:
        raise ValueError(f"frequency must be positive; got {params['frequency']!r}.")
    frequency_used = max(frequency_requested, PATH1_MIN_FREQUENCY_HZ)
    if frequency_used != frequency_requested:
        _log.warning(
            f"[Path1] frequency={frequency_requested} Hz is below the floor of "
            f"{PATH1_MIN_FREQUENCY_HZ/1e6:.0f} MHz: evaluated at {frequency_used} Hz "
            "(reported as frequency_clamped)."
        )
        params = dict(params)
        params["frequency"] = frequency_used
    _log.info(f"[Path1] Passing params to Evaluator (frequency={frequency_used} Hz = {frequency_used/1e6:.0f} MHz)")

    evaluator = Evaluator(data_args, training_args, hardware_args, cwd, _eval_log)

    # The Evaluator.evaluate() API expects a list (one item per GPU worker)
    results = evaluator.evaluate([params], _eval_log)

    if not results:
        raise RuntimeError("Evaluator returned empty results list.")

    result = results[0]
    # result format: {"accuracy": (value, sem), "power": (value, sem),
    #                 "performance": (value, sem), "area": (value, sem)}
    # Note: sim/metrics/cimloop uses _normalize(x) = x/BASE (BASE=3000) for power,
    #       performance, area. We must denormalize to get raw units (uJ, us, mm²).
    _BASE = _SIM_NORMALIZATION_BASE

    accuracy: float = result["accuracy"][0]
    energy_uj: float = result["power"][0] * _BASE
    timing_us: float = result["performance"][0] * _BASE
    area_mm2: float = result["area"][0] * _BASE

    _log.info(
        f"[Path1] accuracy={accuracy:.4f}, energy={energy_uj:.3f}uJ, "
        f"timing={timing_us:.3f}us, area={area_mm2:.4f}mm^2"
    )

    return {
        "accuracy": accuracy,
        "energy_uj": energy_uj,
        "timing_us": timing_us,
        "area_mm2": area_mm2,
        "frequency_hz_requested": frequency_requested,
        "frequency_hz_used": frequency_used,
        "frequency_clamped": frequency_used != frequency_requested,
    }
