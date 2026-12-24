"""The one place where the report build reads data.

Every figure and every number of the text goes through the functions below, and every
function reads a file under <repo>/results/ (results/README.md says how each was made).
"""
from __future__ import annotations

import csv
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parents[2]
RESULTS = REPO / "results"
sys.path.insert(0, str(REPO / "workspace"))

from experiments import BASE, SETS, SIZED  # noqa: E402  (the designs that were run)

# Relative paths (from the repo root) of every file a loader has opened in this run.
USED_FILES: List[str] = []


class Missing(Exception):
    """A design that the experiment list names and the result file does not hold yet."""


def _open(name: str):
    path = RESULTS / name
    rel = str(path.relative_to(REPO))
    if rel not in USED_FILES:
        USED_FILES.append(rel)
    return open(path, encoding="utf-8")


def _number(text):
    """A CSV field as int, float or the string itself; '' becomes None."""
    if text in (None, ""):
        return None
    try:
        value = float(text)
    except ValueError:
        return text
    return int(value) if value.is_integer() and "." not in text and "e" not in text.lower() else value


@lru_cache(maxsize=None)
def table(name: str) -> List[Dict[str, Any]]:
    """results/<name>.csv as a list of rows with typed fields."""
    with _open(name + ".csv") as f:
        return [{key: _number(value) for key, value in row.items()} for row in csv.DictReader(f)]


# ── The hardware design space ────────────────────────────────────────────────

BLOCKS = ("encoder", "search", "training", "memories", "controller")


def _signature(params: Dict[str, Any]) -> str:
    return json.dumps(params, sort_keys=True)


@lru_cache(maxsize=None)
def _records() -> Dict[str, Dict[str, Any]]:
    with _open("design_space.json") as f:
        records = json.load(f)["results"]
    blocks: Dict[int, Dict[str, Dict[str, float]]] = {}
    for row in table("design_space_blocks"):
        blocks.setdefault(row["record"], {})[row["block"]] = row
    out = {}
    for number, r in enumerate(records):
        server, metrics = r["hardware"]["server"], r["hardware"]["metrics"]
        ok = r["status"] == "success"
        out[_signature(r["params"])] = {
            "ok": ok, "reason": r["reason"], "params": r["params"], "sets": r["sets"],
            "mhz": r["params"]["frequency"] / 1e6,
            "area_um2": server.get("area_um2"), "logic_um2": server.get("area_logic_um2"),
            "macro_um2": server.get("area_macro_blackbox_um2"), "slack_ns": server.get("timing_slack_ns"),
            "vectorless_mw": server.get("dynamic_power_mw"),
            "unconstrained": int(r["provenance"]["server"]["synth_summary"]["unconstrained_endpoints"]),
            # measured in the simulation, so only for a design that passed every check
            "cycles": server.get("execution_cycles") if ok else None,
            "dynamic_mw": server.get("sim_dynamic_power_mw") if ok else None,
            "leakage_mw": server.get("sim_leakage_power_mw") if ok else None,
            "latency_us": metrics["timing_us"],
            "energy_nj": None if metrics["energy_uj"] is None else 1000 * metrics["energy_uj"],
            "blocks": blocks.get(number, {}),
        }
    return out


def design(**change) -> Dict[str, Any]:
    """The measured design with the parameters BASE plus `change`."""
    found = _records().get(_signature({**BASE, **change}))
    if found is None:
        raise Missing(", ".join(f"{k}={v}" for k, v in change.items()) or "reference")
    return found


def sized(**change) -> Dict[str, Any]:
    """The same for the configuration sized for a 10-class task."""
    return design(**{**SIZED, **change})


def experiment(name: str) -> List[Dict[str, Any]]:
    """The measured designs of one experiment set, in the order of workspace/experiments.py."""
    return [design(**change) for change in SETS[name][1]]


def all_designs() -> List[Dict[str, Any]]:
    return list(_records().values())


# ── Software model and the campaign of March 2026 ────────────────────────────

def software_sweep() -> Dict[str, Dict[str, Any]]:
    return {r["tag"]: r for r in table("software_model/ppa_sweep")}


def software_corrections() -> Dict[str, Dict[str, Any]]:
    return {r["tag"]: r for r in table("software_model/ppa_model_experiments")}


def seed_variance() -> List[Dict[str, Any]]:
    """Accuracy over training seeds at the training setting of the March 2026 records."""
    return [r for r in table("software_model/seed_variance") if r["setting"] == "cnn1/hd1/tests1"]


def encoder_accuracy(encoder: str) -> Dict[int, List[float]]:
    """{hypervector bits: accuracy after retraining, one value per seed}"""
    out: Dict[int, List[float]] = {}
    for r in table("software_model/encoder_accuracy"):
        if r["encoder"] == encoder:
            out.setdefault(r["hypervector_bits"], []).append(r["accuracy_retrained"])
    return dict(sorted(out.items()))


@lru_cache(maxsize=None)
def march_runs() -> List[Dict[str, Any]]:
    with _open("dse_merged_p1p2p3.json") as f:
        return json.load(f)["results"]
