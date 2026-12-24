"""
run_experiments.py — evaluate a fixed list of designs and write one record per design.

  python3 run_experiments.py --list                                   # the experiment sets
  python3 run_experiments.py --set encoder --paths 3 --eda-host HOST  # hardware only
  python3 run_experiments.py --set reference --paths 1,3 --eda-host HOST   # software model and hardware

Paths:
  1  software model: accuracy, and energy, latency and area of a CNN + HD system (container)
  2  synthesis of the HD core on the EDA server: area, slack
  3  synthesis and gate-level simulation of the HD core: also cycles, power, energy

The sets are in experiments.py. A design that several sets contain is evaluated once.
Paths 2 and 3 need only Python and a connection to the EDA server; Path 1 needs the container.

The output file is rewritten after every design, so an interrupted run keeps what it has;
--resume skips the designs that are already in the file with a final result. It refuses a file
whose results were made with other settings.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import sys
import time
from typing import Any, Callable, Dict, List, Optional

_WORKSPACE = os.path.dirname(os.path.abspath(__file__))
_HDNN_ROOT = os.path.join(_WORKSPACE, "HDnn-PIM-Opt")
for _p in (_WORKSPACE, _HDNN_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import experiments  # noqa: E402
from dse_framework.provenance import SCHEMA_VERSION, record_provenance, run_provenance, utc_now  # noqa: E402

logger = logging.getLogger("run_experiments")

UNITS = "the unit is the suffix of each field name: _uj, _us, _ns, _mm2, _um2, _mw, _s, _hz"


# ── Experiment list ───────────────────────────────────────────────────────────

def load_config() -> Dict[str, Any]:
    """Seed and settings of the software model, from conf/config.yaml."""
    from omegaconf import OmegaConf
    full = OmegaConf.to_container(OmegaConf.load(os.path.join(_WORKSPACE, "conf", "config.yaml")), resolve=True)
    return {"seed": int(full["seed"]), **{key: full[key] for key in ("data", "training", "hardware")}}


def signature(params: Dict[str, Any]) -> str:
    return json.dumps(params, sort_keys=True)


def designs(names: List[str]) -> List[Dict[str, Any]]:
    """[{"sets": [...], "params": {...}}] of the named sets, every distinct design once."""
    found: Dict[str, Dict[str, Any]] = {}
    for name in names:
        if name not in experiments.SETS:
            raise ValueError(f"unknown experiment set {name!r}; available: {', '.join(experiments.SETS)}")
        for change in experiments.SETS[name][1]:
            params = {**experiments.BASE, **change}
            entry = found.setdefault(signature(params), {"sets": [], "params": params})
            if name not in entry["sets"]:
                entry["sets"].append(name)
    return list(found.values())


# ── One design ────────────────────────────────────────────────────────────────

def evaluate_design(
    params: Dict[str, Any],
    paths: List[int],
    config: Dict[str, Any],
    run_info: Dict[str, Any],
    eda_host: str,
    eda_port: int,
    accuracy_threshold: float,
    path1: Callable,
    hardware: Callable,
) -> Dict[str, Any]:
    """
    The record of one design. `software` holds the numbers of Path 1, `hardware` those of the
    EDA server. They describe two systems and are not combined (evaluators/hardware.py).

    status: "success" | "path1_error" | "below_accuracy_threshold" | "hardware_failed"
    """
    record: Dict[str, Any] = {"schema_version": SCHEMA_VERSION, "params": dict(params), "paths": list(paths),
                              "status": "success", "reason": None, "software": None, "hardware": None,
                              "elapsed_s": {}, "provenance": record_provenance(run_info)}
    if 1 in paths:
        started = time.monotonic()
        try:
            record["software"] = path1(params, {**config["data"], "seed": config["seed"]}, config["training"],
                                       config["hardware"], _HDNN_ROOT, logger_override=logger)
        except Exception as exc:
            logger.exception("Path 1 failed")
            return dict(record, status="path1_error", reason=f"{type(exc).__name__}: {exc}")
        finally:
            record["elapsed_s"]["software"] = round(time.monotonic() - started, 1)
        # "not >=" also stops nan, the accuracy of a run without training or tests.
        if accuracy_threshold > 0 and not record["software"]["accuracy"] >= accuracy_threshold:
            return dict(record, status="below_accuracy_threshold",
                        reason=f"accuracy {record['software']['accuracy']:.4f}, threshold {accuracy_threshold:.4f}")
    if 2 in paths or 3 in paths:
        started = time.monotonic()
        try:
            result = hardware(params, simulate=3 in paths, eda_host=eda_host, eda_port=eda_port)
        except Exception as exc:
            logger.exception("hardware evaluation failed")
            return dict(record, status="hardware_failed", reason=f"{type(exc).__name__}: {exc}")
        record["elapsed_s"]["hardware"] = round(time.monotonic() - started, 1)
        record["provenance"]["server"] = result.pop("provenance", None)
        record["hardware"] = result
        if result["status"] != "success":
            return dict(record, status="hardware_failed", reason=f"{result['eda_status']}: {result['reason']}")
    return record


def summary_line(record: Dict[str, Any]) -> str:
    parts = [record["status"]]
    if record["reason"]:
        parts.append(record["reason"][:200])
    if record["software"]:
        parts.append("software: accuracy={accuracy:.4f} energy={energy_uj:.2f}uJ latency={timing_us:.1f}us "
                     "area={area_mm2:.1f}mm2".format(**record["software"]))
    if record["hardware"] and record["status"] == "success":
        metrics = record["hardware"]["metrics"]
        parts.append("HD core: " + " ".join(f"{k}={'n/a' if v is None else format(v, '.4g')}" for k, v in metrics.items()))
    return " | ".join(parts)


# ── The run ───────────────────────────────────────────────────────────────────

def write_results(path: str, meta: Dict[str, Any], records: List[Dict[str, Any]]) -> None:
    """Write the file completely or not at all: an interrupt must not leave half a file."""
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "results": records}, f, indent=2)
    os.replace(temporary, path)


class OtherSettings(ValueError):
    """The output file holds results that must not be mixed with those of this run."""


def changed_settings(record: Dict[str, Any], paths: List[int], config: Dict[str, Any]) -> List[str]:
    """Names of the settings in which a stored record differs from this run.

    The seed and the settings of the software model count only when Path 1 runs.
    """
    if record["paths"] != paths:
        return ["paths"]
    if 1 not in paths:
        return []
    provenance = record.get("provenance") or {}
    saved = {"seed": provenance.get("seed"), **(provenance.get("training_config") or {})}
    current = json.loads(json.dumps(config))        # as the file stores it
    return [name for name in ("seed", "data", "training", "hardware") if saved.get(name) != current.get(name)]


def run(
    selected: List[Dict[str, Any]],
    paths: List[int],
    config: Dict[str, Any],
    output: str,
    eda_host: str = "EDA_SERVER_IP",
    eda_port: int = 5000,
    accuracy_threshold: float = 0.0,
    resume: bool = False,
    path1: Optional[Callable] = None,
    hardware: Optional[Callable] = None,
    set_seed: Optional[Callable[[int], None]] = None,
) -> List[Dict[str, Any]]:
    """Evaluate the designs in order and keep `output` up to date. The callables are replaced in the tests."""
    if 1 in paths and path1 is None:
        from dse_framework.evaluators.path1_software import evaluate_path1 as path1
    if 1 in paths and set_seed is None:
        from dse_framework.utils import set_seed
    if hardware is None:
        from dse_framework.evaluators.hardware import evaluate_hardware as hardware

    records: List[Dict[str, Any]] = []
    if resume and os.path.exists(output):
        with open(output, encoding="utf-8") as f:
            records = [r for r in json.load(f)["results"] if r["status"] == "success"]
    for record in records:
        changed = changed_settings(record, paths, config)
        if changed:
            raise OtherSettings(f"{output} holds results of other settings ({', '.join(changed)}): use another --output")
    done = {signature(r["params"]) for r in records}

    run_info = run_provenance(os.path.dirname(_WORKSPACE), copy.deepcopy(config))
    meta = {"schema_version": SCHEMA_VERSION, "paths": paths, "units": UNITS, "provenance": run_info,
            "designs_total": len(selected), "finished": False}
    for number, design in enumerate(selected, 1):
        if signature(design["params"]) in done:
            logger.info("[%d/%d] already in %s", number, len(selected), output)
            continue
        logger.info("[%d/%d] %s", number, len(selected), ", ".join(design["sets"]))
        if 1 in paths:
            set_seed(config["seed"])
        record = evaluate_design(design["params"], paths, config, run_info, eda_host, eda_port,
                                 accuracy_threshold, path1, hardware)
        record["sets"] = design["sets"]
        records.append(record)
        logger.info("[%d/%d] %s", number, len(selected), summary_line(record))
        write_results(output, meta, records)
    write_results(output, dict(meta, finished=True, finished_at_utc=utc_now()), records)
    return records


def parse_paths(text: str) -> List[int]:
    try:
        paths = sorted({int(item) for item in text.split(",")})
    except ValueError:
        paths = []
    if not paths or not set(paths) <= {1, 2, 3}:
        raise argparse.ArgumentTypeError("--paths takes 1, 2, 3 or a list such as 1,3")
    return [p for p in paths if not (p == 2 and 3 in paths)]    # Path 3 contains the synthesis


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the designs of experiments.py")
    parser.add_argument("--set", dest="sets", action="append", metavar="NAME",
                        help="experiment set; may be repeated (default: all)")
    parser.add_argument("--paths", type=parse_paths, default=[1], help="1, 2, 3 or a list such as 1,3 (default: 1)")
    parser.add_argument("--list", action="store_true", help="print the sets and stop")
    parser.add_argument("--eda-host", default=os.environ.get("EDA_HOST", "127.0.0.1"),
                        help="EDA server (default: $EDA_HOST, else 127.0.0.1, an SSH tunnel)")
    parser.add_argument("--eda-port", type=int, default=5000)
    parser.add_argument("--accuracy-threshold", type=float, default=0.0,
                        help="with Path 1: no hardware job below this accuracy (default: 0, every design)")
    parser.add_argument("--resume", action="store_true", help="skip designs that are already in the output file")
    parser.add_argument("-o", "--output", default="experiments.json")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    if args.list:
        for name, (about, changes) in experiments.SETS.items():
            print(f"{name:15s} {len(changes):3d} designs  {about}")
        return 0
    try:
        selected = designs(args.sets or list(experiments.SETS))
    except ValueError as exc:
        parser.error(str(exc))
    config = load_config() if 1 in args.paths else {}
    if os.path.exists(args.output) and not args.resume:
        parser.error(f"{args.output} exists: use --resume to continue it, or another --output")
    try:
        records = run(selected, args.paths, config, args.output, args.eda_host, args.eda_port,
                      args.accuracy_threshold, args.resume)
    except OtherSettings as exc:
        parser.error(str(exc))
    failed = [r for r in records if r["status"] != "success"]
    logger.info("%d designs, %d failed; %s", len(records), len(failed), args.output)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
