"""
bo_engine.py — the design-space exploration loop.

One iteration:
  1. A generator (Sobol, then BoTorch) proposes a design that was not tried before.
  2. Path 1 evaluates the software model. Accuracy below the constraint ends the trial.
  3. With hardware enabled, the EDA server synthesizes the HD core (Path 2) or also
     simulates one inference on its netlist (Path 3). A failed job ends the trial.
  4. The objective values go to the optimizer.

Which values are objectives is fixed for the whole run (see OBJECTIVES). Path 1 and the
HD core are two systems, 427 mm^2 and 0.4 mm^2 large, so a trial never takes a value of one
in place of a value the other did not deliver: such a trial fails.
"""

from __future__ import annotations

import logging
import warnings
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

# PyTorch, Ax and BoTorch are imported inside the functions that need them, so that the
# plain-Python parts of this module can be tested on a machine without them.
if TYPE_CHECKING:
    from ax.service.ax_client import AxClient
    from omegaconf import DictConfig

logger = logging.getLogger(__name__)

# Logger for the software model; WARNING suppresses its per-layer messages.
_sim_logger = logging.getLogger("dse_framework.sim")
_sim_logger.setLevel(logging.WARNING)

# ── Objectives ────────────────────────────────────────────────────────────────
# {evaluation: {objective: path that measures it}}. Synthesis alone has no cycle count,
# hence no latency or energy, so these two are not objectives of a synthesis-only run.
OBJECTIVES: Dict[str, Dict[str, str]] = {
    "software": {"accuracy": "path1", "energy_uj": "path1", "timing_us": "path1", "area_mm2": "path1"},
    "synthesis": {"accuracy": "path1", "area_mm2": "path2"},
    "simulation": {"accuracy": "path1", "energy_uj": "path3", "timing_us": "path3", "area_mm2": "path3"},
}

# How often a generator is asked for a design that was not tried before. Fitting the model
# takes seconds to minutes, so after a few repetitions a quasi-random design is taken instead.
MAX_PROPOSALS = {"sobol": 200, "botorch": 3}


def evaluation_mode(use_path2: bool, use_path3: bool) -> str:
    """Path 3 contains the synthesis of Path 2, so asking for Path 3 alone is enough."""
    return "simulation" if use_path3 else "synthesis" if use_path2 else "software"


def reference_point(opt_cfg: Dict[str, Any], mode: str) -> Dict[str, float]:
    """
    The largest value of interest of each cost objective, in its own unit.

    Costs are divided by it, and it is the reference point of the hypervolume. It is a
    constant of the run: a scale that follows the largest value seen so far gives the same
    design different values in different iterations, and the optimizer would compare them.
    """
    system = "software_model" if mode == "software" else "hd_core"
    values = (opt_cfg.get("reference_point") or {}).get(system) or {}
    out = {}
    for name in OBJECTIVES[mode]:
        if name == "accuracy":
            continue
        if name not in values or float(values[name]) <= 0:
            raise ValueError(f"optimization.reference_point.{system}.{name} must be a positive number.")
        out[name] = float(values[name])
    return out


def scaled(values: Dict[str, float], reference: Dict[str, float]) -> Dict[str, float]:
    """Accuracy as it is; every cost divided by its reference. Values above 1 are kept."""
    return {name: float(v) / reference[name] if name in reference else float(v) for name, v in values.items()}


# ── Which generator proposes which trial ──────────────────────────────────────

def generation_plan(num_sobol: int, num_iterations: int, allow_sobol_only: bool = False) -> List[str]:
    """
    The generator of every iteration: "sobol" for the first `num_sobol`, then "botorch".

    `optimization.num_epochs` is the total number of iterations and
    `optimization.num_trials` the number of Sobol iterations among them (the meaning
    these two names have in HDnn-PIM-Opt). With num_epochs <= num_trials the loop
    ends before the first model-based proposal: that is a quasi-random sweep, not a
    Bayesian optimization, and it is refused unless `allow_sobol_only` says it is
    intended (config: optimization.allow_sobol_only: true).
    """
    num_sobol, num_iterations = int(num_sobol), int(num_iterations)
    if num_iterations <= 0:
        raise ValueError(f"optimization.num_epochs must be positive; got {num_iterations}.")
    if num_sobol < 0:
        raise ValueError(f"optimization.num_trials must not be negative; got {num_sobol}.")
    if num_iterations <= num_sobol and not allow_sobol_only:
        raise ValueError(
            f"The optimization never leaves Sobol sampling: num_epochs={num_iterations} iterations in total, "
            f"of which the first num_trials={num_sobol} are Sobol. Set optimization.num_epochs above "
            "optimization.num_trials to reach BoTorch, or set optimization.allow_sobol_only=true "
            "if a quasi-random sweep is what you want."
        )
    return ["sobol" if i < num_sobol else "botorch" for i in range(num_iterations)]


def signature(param: Dict[str, Any]) -> Tuple[Tuple[str, Any], ...]:
    return tuple(sorted(param.items()))


def first_untried(propose: Callable[[int], Dict[str, Any]], tried: set, attempts: int) -> Optional[Dict[str, Any]]:
    """
    The first of `attempts` proposals that is not in `tried`, or None.

    A repeated design costs hours and says nothing about another design. Without this check
    a failed trial blocks the search: the data has not changed, so the model proposes the
    same design again.
    """
    for attempt in range(attempts):
        param = propose(attempt)
        if signature(param) not in tried:
            return param
    return None


def _acquisition_class(acqf_name: str):
    """The BoTorch acquisition class named in the config, or None with a warning."""
    try:
        from sim.flow.acqfManagerFactory import acqf_factory
        return acqf_factory(acqf_name)
    except Exception as exc:
        logger.warning(
            "optimization.acqf=%r could not be resolved (%s): BoTorch runs with Ax's default "
            "acquisition function.", acqf_name, exc)
        return None


# ── Ax experiment setup ───────────────────────────────────────────────────────

def _build_ax_client(params_prop: List[Dict[str, Any]], objectives: List[str], accuracy_threshold: float) -> AxClient:
    """An Ax experiment with these objectives. The loop attaches the trials itself (generation_plan)."""
    from ax.service.ax_client import AxClient, ObjectiveProperties

    for p in params_prop:
        if p.get("type") == "choice":
            p.setdefault("is_ordered", p.get("value_type") == "int")

    cli = AxClient(verbose_logging=False)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*sort_values.*", module="ax.core.parameter")
        cli.create_experiment(
            parameters=params_prop,
            objectives={
                name: ObjectiveProperties(minimize=False, threshold=accuracy_threshold) if name == "accuracy"
                else ObjectiveProperties(minimize=True, threshold=1.0)
                for name in objectives
            },
        )
    return cli


# ── Main loop ─────────────────────────────────────────────────────────────────

def run_bo(
    args: DictConfig,
    data_args: Dict[str, Any],
    training_args: Dict[str, Any],
    hardware_args: Dict[str, Any],
    cwd: str,
    use_path2: bool = False,
    use_path3: bool = False,
    top_module: str = "hd_top",
    eda_host: str = "EDA_SERVER_IP",
    eda_port: int = 5000,
    evaluate_path1_fn: Optional[Callable] = None,
    evaluate_hardware_fn: Optional[Callable] = None,
    process_params_prop_fn: Optional[Callable] = None,
    save_fn: Optional[Callable[[Dict[str, List]], None]] = None,
) -> Dict[str, List]:
    """
    Run the exploration loop.

    Args:
        args:           Hydra config with the sections optimization and params_prop.
        data_args, training_args, hardware_args: settings of the software model.
        cwd:            HDnn-PIM-Opt working directory.
        use_path2:      synthesize every design that passes the accuracy constraint.
        use_path3:      also simulate it (contains Path 2).
        top_module:     top module the EDA server synthesizes.
        save_fn:        called with the history after every trial, so that an interrupted run keeps it.
        other *_fn:     replacements of the evaluators and of the parameter-space reader (tests).

    Returns:
        A dict of equally long lists, one entry per completed trial: `param`, the objective
        values, `hv` (hypervolume so far; None if it could not be computed), `generator`,
        `path1` (all numbers of the software model), `hardware` (all numbers of the server or
        None) and `provenance`. `failed` lists the trials that gave no objective values:
        {"param", "generator", "stage", "reason"}.

    Raises:
        ValueError: the configured loop would never leave Sobol sampling, or a reference
                    value is missing.
    """
    opt_cfg = args["optimization"]
    accuracy_threshold = float((opt_cfg.get("constraints") or {}).get("accuracy", 0.0))
    mode = evaluation_mode(use_path2, use_path3)
    objectives = list(OBJECTIVES[mode])
    # Checked before the heavy imports: a misconfigured loop stops at once.
    plan = generation_plan(opt_cfg["num_trials"], opt_cfg["num_epochs"], bool(opt_cfg.get("allow_sobol_only", False)))
    reference = reference_point(opt_cfg, mode)
    seed = int(args["seed"])

    import torch
    from ax.core.observation import ObservationFeatures
    from ax.modelbridge import Models
    from ax.modelbridge.modelbridge_utils import observed_hypervolume
    from tqdm import tqdm

    from dse_framework.utils import set_seed
    if process_params_prop_fn is None:
        from sim.flow.utils import process_params_prop as process_params_prop_fn
    if evaluate_path1_fn is None:
        from dse_framework.evaluators.path1_software import evaluate_path1 as evaluate_path1_fn
    if evaluate_hardware_fn is None:
        from dse_framework.evaluators.hardware import evaluate_hardware as evaluate_hardware_fn

    params_prop = process_params_prop_fn(args["params_prop"])
    tunable = {p["name"] for p in params_prop if p.get("type") != "fixed"}
    set_seed(seed)
    cli = _build_ax_client(params_prop, objectives, accuracy_threshold)
    botorch_kwargs: Dict[str, Any] = {"torch_device": torch.device("cpu")}
    acquisition = _acquisition_class(opt_cfg["acqf"])
    if acquisition is not None:
        botorch_kwargs["botorch_acqf_class"] = acquisition

    history: Dict[str, List] = {name: [] for name in objectives}
    history.update({name: [] for name in ("param", "hv", "generator", "path1", "hardware", "provenance", "failed")})
    tried: set = set()
    sobol_points = 0

    def propose(generator: str, attempt: int) -> Dict[str, Any]:
        nonlocal sobol_points
        data = cli.experiment.fetch_data()
        if generator == "sobol":
            # A Sobol generator is built for every point; `init_position` makes it return the next one.
            model = Models.SOBOL(experiment=cli.experiment, data=data, seed=seed, init_position=sobol_points)
            sobol_points += 1
            return model.gen(1).arms[0].parameters
        set_seed(seed + len(tried) + attempt)
        model = Models.BOTORCH_MODULAR(experiment=cli.experiment, data=data, **botorch_kwargs)
        # Failed designs have no data. As pending points they give the acquisition function no
        # reason to propose them, or designs next to them, again.
        # Ax rewrites the objects it is given, so every objective gets its own copies.
        pending = {name: [ObservationFeatures(parameters=dict(entry["param"])) for entry in history["failed"]]
                   for name in objectives} if history["failed"] else None
        return model.gen(1, pending_observations=pending).arms[0].parameters

    def next_design(generator: str) -> Optional[Dict[str, Any]]:
        return first_untried(lambda attempt: propose(generator, attempt), tried, MAX_PROPOSALS[generator])

    for iteration in tqdm(range(len(plan)), desc="BO Iterations"):
        # The model needs data: as long as no trial has completed, sampling goes on.
        generator = plan[iteration] if history["param"] else "sobol"
        param = next_design(generator)
        if param is None and generator == "botorch":
            generator = "sobol"
            param = next_design(generator)
        if param is None:
            logger.warning("No untried design found: stopping after %d designs.", len(tried))
            break
        tried.add(signature(param))
        _, trial_idx = cli.attach_trial(param)
        logger.info("[Trial %d] %s: %s", trial_idx, generator,
                    ", ".join(f"{k}={v}" for k, v in sorted(param.items()) if k in tunable))

        def fail(stage: str, reason: str) -> None:
            logger.warning("[Trial %d] failed at %s: %s", trial_idx, stage, reason)
            cli.log_trial_failure(trial_idx)
            history["failed"].append({"param": param, "generator": generator, "stage": stage, "reason": reason})
            if save_fn:
                save_fn(history)

        # ── Path 1: software model ───────────────────────────────────────────
        set_seed(seed)   # the same training seed for every design
        try:
            path1 = evaluate_path1_fn(param, {**data_args, "seed": seed}, training_args, hardware_args, cwd,
                                      logger_override=logger, evaluator_logger=_sim_logger)
        except Exception as exc:
            fail("path1", f"{type(exc).__name__}: {exc}")
            continue
        if not path1["accuracy"] >= accuracy_threshold:   # also true for nan
            fail("accuracy", f"accuracy {path1['accuracy']:.4f} is below {accuracy_threshold:.4f}")
            continue

        # ── Path 2 / Path 3: the HD core on the EDA server ───────────────────
        hardware = None
        measured = dict(path1)
        if mode != "software":
            try:
                hardware = evaluate_hardware_fn({**param, "top_module": top_module}, simulate=use_path3,
                                                eda_host=eda_host, eda_port=eda_port)
            except Exception as exc:
                fail("hardware", f"{type(exc).__name__}: {exc}")
                continue
            if hardware["status"] != "success":
                fail("hardware", f"{hardware['eda_status']}: {hardware['reason']}")
                continue
            measured = {"accuracy": path1["accuracy"], **hardware["metrics"]}
        values = {name: measured.get(name) for name in objectives}
        missing = [name for name, value in values.items() if value is None]
        if missing:
            fail("hardware", f"not measured: {', '.join(missing)}")
            continue

        # ── Report ───────────────────────────────────────────────────────────
        # Standard error None = unknown: the accuracy of one design varies by 2 to 5 points
        # with the training seed, so it must not be declared noise-free. Ax accepts known and
        # unknown noise only for all objectives together.
        cli.complete_trial(trial_idx, raw_data={k: (v, None) for k, v in scaled(values, reference).items()})
        for name, value in values.items():
            history[name].append(value)
        history["param"].append(param)
        history["generator"].append(generator)
        history["path1"].append(path1)
        history["hardware"].append(hardware and hardware["server"])
        history["provenance"].append(hardware and hardware["provenance"])
        try:
            hv = observed_hypervolume(Models.BOTORCH_MODULAR(experiment=cli.experiment,
                                                             data=cli.experiment.fetch_data(), **botorch_kwargs))
        except Exception as exc:
            logger.warning("[Trial %d] hypervolume not computed: %s", trial_idx, exc)
            hv = None
        history["hv"].append(hv)
        if save_fn:
            save_fn(history)
        logger.info("[Trial %d] %s, HV=%s", trial_idx, ", ".join(f"{k}={v:.4g}" for k, v in values.items()), hv)

    return history
