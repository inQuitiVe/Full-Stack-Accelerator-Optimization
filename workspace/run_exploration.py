"""
run_exploration.py — multi-objective exploration of the search space in conf/params_prop/.

  python3 run_exploration.py                            # software model
  python3 run_exploration.py --path2 --eda-host HOST    # accuracy, and area of the synthesized HD core
  python3 run_exploration.py --path3 --eda-host HOST    # accuracy, and area, latency and energy of the HD core

--path3 contains the synthesis of --path2. The objectives of each mode are listed in
dse_framework/core_algorithm/bo_engine.py. Settings are Hydra overrides, for example
optimization.num_epochs=20. The result goes to dse_results.json in the Hydra output folder.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import hydra
from omegaconf import DictConfig, OmegaConf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("run_exploration")

# Suppress Ax verbose logs before any Ax code runs
for _ax_name in ("ax", "ax.service", "ax.service.utils", "ax.service.utils.instantiation", "ax.core", "ax.core.experiment"):
    logging.getLogger(_ax_name).setLevel(logging.WARNING)

# This script lives inside workspace/; use its directory as the workspace root.
_WORKSPACE = os.path.dirname(os.path.abspath(__file__))
_HDNN_ROOT = os.path.join(_WORKSPACE, "HDnn-PIM-Opt")
for _p in [_WORKSPACE, _HDNN_ROOT]:
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _parse_args():
    """
    Parse custom CLI flags and strip them from sys.argv so Hydra does not
    see unrecognised arguments.  Must be called before @hydra.main runs.
    """
    parser = argparse.ArgumentParser(description="HDnn-PIM DSE Framework", add_help=False)
    parser.add_argument(
        "--path2",
        action="store_true",
        help="Synthesize every design on the EDA server",
    )
    parser.add_argument(
        "--path3",
        action="store_true",
        help="Synthesize every design and simulate its netlist on the EDA server",
    )
    parser.add_argument(
        "--top-module",
        default="hd_top",
        help="top module to synthesize (default: hd_top); the hardware project defines which exist",
    )
    parser.add_argument(
        "--eda-host",
        type=str,
        default="EDA_SERVER_IP",
        help="EDA Server hostname or IP address",
    )
    parser.add_argument(
        "--eda-port",
        type=int,
        default=5000,
        help="EDA Server TCP port",
    )
    args, remaining = parser.parse_known_args()
    # Leave only the script name + Hydra-compatible args in sys.argv
    sys.argv = [sys.argv[0]] + remaining
    return args


# Parse and strip our custom flags before Hydra initialises.
_CLI_ARGS = _parse_args()


@hydra.main(version_base=None, config_path="conf", config_name="config")
def main(cfg: DictConfig) -> None:
    from dse_framework.core_algorithm.bo_engine import evaluation_mode, run_bo
    from dse_framework.provenance import run_provenance

    args = _CLI_ARGS

    logger.info("=" * 60)
    logger.info("Full-Stack Accelerator DSE Framework")
    logger.info(f"  Evaluation: {evaluation_mode(args.path2, args.path3)}")
    if args.path2 or args.path3:
        logger.info(f"  Top Module:   {args.top_module}")
        logger.info(f"  EDA Server:   {args.eda_host}:{args.eda_port}")
    logger.info("=" * 60)

    # Suppress noisy third-party loggers; keep our framework at INFO for key messages
    logging.getLogger().setLevel(logging.WARNING)
    for _name in ("run_exploration", "dse_framework"):
        logging.getLogger(_name).setLevel(logging.INFO)

    data_args, training_args, hardware_args = (
        OmegaConf.to_container(cfg[section], resolve=True) for section in ("data", "training", "hardware"))
    meta = {
        "provenance": run_provenance(os.path.dirname(_WORKSPACE), {
            "seed": int(cfg["seed"]), "data": data_args, "training": training_args, "hardware": hardware_args}),
        "optimization": OmegaConf.to_container(cfg["optimization"], resolve=True),
        "evaluation": evaluation_mode(args.path2, args.path3),
        "top_module": args.top_module,
        "units": "the unit is the suffix of each field name: _uj, _us, _ns, _mm2, _um2, _mw",
    }
    output_file = os.path.join(os.getcwd(), "dse_results.json")

    def save(history) -> None:
        """Rewrite the result file; called after every trial."""
        with open(output_file + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"meta": meta, **history}, f, indent=2)
        os.replace(output_file + ".tmp", output_file)

    history = run_bo(
        args=cfg,
        data_args=data_args,
        training_args=training_args,
        hardware_args=hardware_args,
        cwd=_HDNN_ROOT,
        use_path2=args.path2,
        use_path3=args.path3,
        top_module=args.top_module,
        eda_host=args.eda_host,
        eda_port=args.eda_port,
        save_fn=save,
    )
    logger.info(f"{len(history['param'])} designs evaluated, {len(history['failed'])} failed: {output_file}")


if __name__ == "__main__":
    main()
