# -*- coding: utf-8 -*-
"""
json_to_svh.py — Server-side parameter translation script.

Reads a JSON parameter dictionary (from stdin or function call) and:
  1. Maps the parameters to the build macros of the HD core and refuses a value the
     core cannot be built with, naming the allowed ones.
  2. Writes `config_macros.svh` with the build macros.
  3. Writes `synth_dse.tcl` from dc/synth_template.tcl: clock period from
     `frequency`, top module, synthesis strategy flags.
  4. Writes `tb_macros.svh` with what Path 3 simulates: clock period, classes, features.
  5. Returns (and prints as one JSON line) what it generated: macro values, the
     parameters without effect, the SHA-256 of each generated file.

The hardware project is not part of this repository (docs/hardware_interface.md says
what it must contain). Its folder is $FSO_HW_DIR, by default fsl-hd/ next to this one.

Where the files go:
  default (what the Makefile reads):
    $FSO_HW_DIR/verilog/include/config_macros.svh
    ./dc/synth_dse.tcl
    $FSO_HW_DIR/verilog/tb/tb_macros.svh
  with `--out-dir DIR` (or the environment variable FSO_GEN_DIR): all three in DIR.

Usage (called by eda_server.py via subprocess):
  echo '<json_params>' | python3 json_to_svh.py [--out-dir DIR]

Exit code 0 = success, non-zero = failure (reason on stderr).
This file runs on the EDA server and must stay Python 3.6 compatible.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# ── File paths ───────────────────────────────────────────────────────────────
# `resolve()` matters: with Python 3.6, `__file__` is relative when the script is started
# from its own folder.
SCRIPT_DIR  = Path(__file__).resolve().parent
HW_DIR      = Path(os.environ.get("FSO_HW_DIR") or SCRIPT_DIR.parent / "fsl-hd").resolve()

SVH_OUTPUT        = HW_DIR / "verilog" / "include" / "config_macros.svh"
TCL_TEMPLATE      = SCRIPT_DIR / "dc" / "synth_template.tcl"
TCL_OUTPUT        = SCRIPT_DIR / "dc" / "synth_dse.tcl"
TB_MACROS_OUTPUT  = HW_DIR / "verilog" / "tb" / "tb_macros.svh"

# The line of stdout that carries the result of translate() as JSON.
INFO_PREFIX = "JSON_TO_SVH_INFO: "

# Which top modules exist is up to the hardware project (its flow_config.tcl refuses others).
# The name ends up on a make command line, so it must be a plain identifier.
_TOP_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
VALID_SYNTH_MODES = ("slow", "fast")


def output_paths(out_dir=None):
    # type: (Optional[Union[str, Path]]) -> Dict[str, Path]
    """Where the three generated files go: `out_dir`, else $FSO_GEN_DIR, else the default paths."""
    if out_dir is None:
        out_dir = os.environ.get("FSO_GEN_DIR") or None
    if out_dir is None:
        return {"svh": SVH_OUTPUT, "tcl": TCL_OUTPUT, "tb": TB_MACROS_OUTPUT}
    directory = Path(str(out_dir)).resolve()
    return {"svh": directory / "config_macros.svh", "tcl": directory / "synth_dse.tcl",
            "tb": directory / "tb_macros.svh"}


# ── Which parameters reach the hardware ──────────────────────────────────────
#
# The HD core is parameterized; its encoding function is not. Every build computes
# the same hypervector from the same weights and features, so a build parameter
# trades area against cycles, or removes capacity the task does not need.
#
#   parameter         macro             meaning in the hardware
#   encoder_x_dim     ENC_INPUTS_NUM    inputs of each adder tree
#   encoder_y_dim     ENC_OUTPUTS_NUM   number of adder trees
#   hd_dim            HV_LENGTH         longest hypervector: width of the distance counters
#   num_classes       CLASS_SLOTS       classes compared in one pass (smallest size that fits)
#   num_classes,      CLASS_MEM_WORDS   class memory (smallest size that fits)
#     hd_dim
#   enable_training   TRAIN_ENABLE      on-chip training block, present or not
#
# `class_slots` and `class_mem_words` set the last two sizes directly. Without
# num_classes the sizes of the reference configuration are used. The hypervector length of one
# run is set by the instructions, not by the build: a core built for 4096 bits also
# runs 1024 or 2048.
#
# `num_features` changes the simulated program only. Every 64 bits of the hypervector
# encode one segment of the features, so a shorter hypervector needs longer segments,
# hence more cycles per word, for the same input. Without it a segment has 8 features.
#
# Parameters of the software model that have no counterpart in this block:
#   inner_dim                      hidden layer of the classifier that only exists while the
#                                  CNN is trained; it is dropped afterwards
#   reram_size                     rows of the RRAM array, which is outside the HD core
#   out_channels_*, kernel_size_*, stride_*, padding_*, dilation_*, cnn_*_dim_*
#                                  the CNN in front of the HD core
# A job may carry them. They are listed in `params_without_rtl_effect` of the reply.
ENCODER_INPUTS = (2, 4, 8)
ENCODER_TREES = (8, 16, 32)
CLASS_SLOTS = (16, 32, 64, 128)
CLASS_MEM_WORDS = (256, 512, 1024, 4096)       # sizes that can be built from the available macros

WORD_BITS = 64                                 # one memory word, one encoded word
MAX_HD_DIM = 8128                              # largest multiple of 64 a 13-bit distance can hold
# A program stores the classes 16 words apart, in blocks of at most 1024 bits per class.
CLASS_STRIDE_WORDS = 16
BITS_PER_BLOCK = CLASS_STRIDE_WORDS * WORD_BITS
SEGMENT_FEATURES = (8, 16, 32, 64)             # features the encoder can turn into one word

# The reference configuration: the sizes that the original RTL had built in.
REFERENCE_CONFIG = {
    "ENC_INPUTS_NUM": 8, "ENC_OUTPUTS_NUM": 32, "HV_LENGTH": 4096,
    "CLASS_SLOTS": 128, "CLASS_MEM_WORDS": 4096, "TRAIN_ENABLE": 1,
}

# Parameters that change the RTL macros or the synthesis run. Any other parameter in
# a job is listed in `params_without_rtl_effect`.
RTL_PARAMS = ("hd_dim", "encoder_x_dim", "encoder_y_dim", "num_classes", "class_slots",
               "class_mem_words", "enable_training")
PROGRAM_PARAMS = ("num_features",)             # with num_classes: what the testbench runs
FLOW_PARAMS = (
    "frequency", "synth_mode", "top_module",
    "syn_map_effort", "syn_opt_effort",
    "enable_clock_gating", "max_area_ignore_tns", "enable_retime",
    "compile_timing_high_effort", "compile_area_high_effort", "compile_ultra_gate_clock",
    "compile_exact_map", "compile_no_autoungroup", "compile_clock_gating_through_hierarchy",
    "enable_leakage_optimization", "enable_dynamic_optimization", "enable_enhanced_resource_sharing",
    "dp_smartgen_strategy",
)


def _integer(params, name):
    # type: (dict, str) -> int
    """A parameter as an integer; 2048.5, "abc" and True are errors, not rounded values."""
    value = params[name]
    try:
        number = float(value)
        if isinstance(value, bool) or number != int(number):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s must be an integer; got %r." % (name, value))
    return int(number)


def _one_of(name, value, allowed):
    # type: (str, int, Tuple[int, ...]) -> int
    if value not in allowed:
        raise ValueError("%s must be one of %s; got %d." % (name, ", ".join(map(str, allowed)), value))
    return value


def class_words(num_classes, hd_dim):
    # type: (int, int) -> int
    """Words of class memory that a program uses for this many classes and this length."""
    blocks = -(-hd_dim // BITS_PER_BLOCK)
    return blocks * CLASS_STRIDE_WORDS * num_classes


def features_per_segment(params):
    # type: (dict) -> int
    """The shortest segments with which this hypervector length covers all features."""
    if "num_features" not in params:
        return SEGMENT_FEATURES[0]
    features = _integer(params, "num_features")
    segments = _integer(params, "hd_dim") // WORD_BITS
    if not 1 <= features <= segments * SEGMENT_FEATURES[-1]:
        raise ValueError("num_features must be between 1 and %d for hd_dim %d (%d segments of at most %d features); got %d."
                         % (segments * SEGMENT_FEATURES[-1], segments * WORD_BITS, segments, SEGMENT_FEATURES[-1], features))
    return min(size for size in SEGMENT_FEATURES if segments * size >= features)


def _derive_macros(params):
    # type: (dict) -> Dict[str, int]
    """The build macros of one job, or ValueError with the reason and the allowed values."""
    missing = [name for name in ("hd_dim", "encoder_x_dim", "encoder_y_dim") if name not in params]
    if missing:
        raise ValueError("Missing parameter(s): %s." % ", ".join(missing))

    hd_dim = _integer(params, "hd_dim")
    if hd_dim <= 0 or hd_dim % WORD_BITS or hd_dim > MAX_HD_DIM:
        raise ValueError("hd_dim must be a multiple of %d between %d and %d; got %d."
                         % (WORD_BITS, WORD_BITS, MAX_HD_DIM, hd_dim))
    inputs = _one_of("encoder_x_dim (inputs per adder tree)", _integer(params, "encoder_x_dim"), ENCODER_INPUTS)
    trees = _one_of("encoder_y_dim (adder trees)", _integer(params, "encoder_y_dim"), ENCODER_TREES)

    num_classes = _integer(params, "num_classes") if "num_classes" in params else None
    if num_classes is not None and not 2 <= num_classes <= CLASS_SLOTS[-1]:
        raise ValueError("num_classes must be between 2 and %d; got %d." % (CLASS_SLOTS[-1], num_classes))

    # sizes: explicit, else the smallest that fits the task, else the reference
    if "class_slots" in params:
        slots = _one_of("class_slots", _integer(params, "class_slots"), CLASS_SLOTS)
    elif num_classes is not None:
        slots = min(size for size in CLASS_SLOTS if size >= num_classes)
    else:
        slots = REFERENCE_CONFIG["CLASS_SLOTS"]
    needed = None if num_classes is None else class_words(num_classes, hd_dim)
    if "class_mem_words" in params:
        words = _one_of("class_mem_words", _integer(params, "class_mem_words"), CLASS_MEM_WORDS)
    elif needed is not None:
        words = min([size for size in CLASS_MEM_WORDS if size >= needed] or [CLASS_MEM_WORDS[-1]])
    else:
        words = REFERENCE_CONFIG["CLASS_MEM_WORDS"]
    if num_classes is not None and slots < num_classes:
        raise ValueError("class_slots (%d) is smaller than num_classes (%d)." % (slots, num_classes))
    if needed is not None and words < needed:
        raise ValueError("%d classes of %d bits need %d words of class memory; the core has %d."
                         % (num_classes, hd_dim, needed, words))

    return {
        "ENC_INPUTS_NUM": inputs,
        "ENC_OUTPUTS_NUM": trees,
        "HV_LENGTH": hd_dim,
        "CLASS_SLOTS": slots,
        "CLASS_MEM_WORDS": words,
        "TRAIN_ENABLE": 1 if _is_true(params, "enable_training", default=True) else 0,
    }


def classify_config(macros):
    # type: (Dict[str, int]) -> str
    """"reference" for the sizes of the original RTL, "variant" for any other build."""
    return "reference" if macros == REFERENCE_CONFIG else "variant"


# ── Synthesis Strategy (Granular Flags) ───────────────────────────────────────
#
# Replaces the old synth_profile presets. Each flag is independent; TCL is built
# by composing enabled options. This expands the DSE exploration space.
#
# Flag → TCL mapping:
#   enable_clock_gating              → set_clock_gating_style + insert_clock_gating
#   max_area_ignore_tns              → set_max_area 0 -ignore_tns (else set_max_area 0)
#   enable_retime                    → -retime in compile_ultra
#   compile_timing_high_effort       → -timing_high_effort_script
#   compile_area_high_effort         → -area_high_effort_script
#   compile_ultra_gate_clock         → -gate_clock
#   compile_exact_map                → -exact_map
#   compile_no_autoungroup           → -no_autoungroup
#   compile_clock_gating_through_hierarchy → set compile_clock_gating_through_hierarchy true
#   enable_leakage_optimization      → set_leakage_optimization true
#   enable_dynamic_optimization      → set_dynamic_optimization true
#   enable_enhanced_resource_sharing → set compile_enhanced_resource_sharing true
#   dp_smartgen_strategy            → none | timing | area
#                                      (set_dp_smartgen_options -optimize_for speed | area)

# Effort levels accepted for syn_map_effort / syn_opt_effort.
_EFFORT_LEVELS = ("low", "medium", "high")
_ON = ("true", "1", "yes")
_OFF = ("false", "0", "no")

# dp_smartgen_strategy value -> value of `set_dp_smartgen_options -optimize_for`.
# The option used before, `-optimization_strategy`, is "unknown option (CMD-010)" in
# Design Compiler L-2016.03-SP1; that version documents
# `-optimize_for default | area | speed | area,speed`.
_DP_SMARTGEN_OPTIMIZE_FOR = {"none": None, "timing": "speed", "area": "area"}

# Options that Design Compiler L-2016.03-SP1 accepts and then does not act on:
# measured in the audit of 2026-12-23, the netlist was identical with and without
# each of them. They are still written to the TCL (another tool version may act on
# them); a job that switches one on gets it listed in `params_not_applied`.
_OPTIONS_IGNORED_BY_TOOL = {
    "compile_timing_high_effort": "compile_ultra -timing_high_effort_script is ignored by Design Compiler "
                                  "L-2016.03-SP1 (OPT-1342)",
    "compile_area_high_effort": "compile_ultra -area_high_effort_script is ignored by Design Compiler "
                                "L-2016.03-SP1 (OPT-1341)",
    "enable_leakage_optimization": "set_leakage_optimization is accepted and ignored by Design Compiler "
                                   "L-2016.03-SP1 (same netlist with and without it)",
    "enable_dynamic_optimization": "set_dynamic_optimization is accepted and ignored by Design Compiler "
                                   "L-2016.03-SP1 (same netlist with and without it)",
    "max_area_ignore_tns": "set_max_area 0 -ignore_tns is accepted and ignored by Design Compiler "
                           "L-2016.03-SP1 (same netlist as set_max_area 0)",
}


def _dp_smartgen_option(params):
    # type: (dict) -> Optional[str]
    """The -optimize_for value for this job, or None for no datapath command."""
    value = str(params.get("dp_smartgen_strategy", "none")).strip().lower()
    if value not in _DP_SMARTGEN_OPTIMIZE_FOR:
        raise ValueError("dp_smartgen_strategy must be one of %s; got %r."
                         % (", ".join(sorted(_DP_SMARTGEN_OPTIMIZE_FOR)), params.get("dp_smartgen_strategy")))
    return _DP_SMARTGEN_OPTIMIZE_FOR[value]


def _effort(params, key):
    # type: (dict, str) -> str
    value = str(params.get(key, "low")).strip().lower()     # low = nothing beyond compile_ultra
    if value not in _EFFORT_LEVELS:
        raise ValueError("%s must be one of %s; got %r." % (key, ", ".join(_EFFORT_LEVELS), params.get(key)))
    return value


def _build_synth_dse_options_block(params: dict) -> str:
    """
    Build the TCL block for SYNTH_DSE_OPTIONS_PLACEHOLDER.

    The two effort levels are handed to the template as plain Tcl variables. They are
    NOT written as `set_app_var compile_map_effort` / `compile_opt_effort` any more:
    Design Compiler has no such application variables and answers with
    "Error: Variable 'compile_map_effort' is not an application variable. (CMD-104)",
    so in the recorded runs the two parameters never changed the synthesis.
    `compile_ultra` has no effort option; a template that wants to act on the levels
    reads $syn_map_effort / $syn_opt_effort.
    """
    return "\n".join([
        "# Effort levels requested by the job (plain Tcl variables; see json_to_svh.py)",
        "set syn_map_effort " + _effort(params, "syn_map_effort"),
        "set syn_opt_effort " + _effort(params, "syn_opt_effort"),
    ])


def _is_true(params: dict, key: str, default: bool = False) -> bool:
    """A switch of the job. A value that is neither on nor off is an error, not "off"."""
    value = str(params.get(key, default)).strip().lower()
    if value not in _ON + _OFF:
        raise ValueError("%s must be true or false; got %r." % (key, params[key]))
    return value in _ON


def _build_synth_strategy_block(params: dict) -> str:
    """
    Build TCL block for SYNTH_PROFILE_PLACEHOLDER from granular synthesis flags.
    Each flag is independent; TCL commands are composed in a sensible order.
    """
    lines = ["# Synthesis strategy (granular flags from DSE)"]

    # 1) Resource sharing (before compile)
    if _is_true(params, "enable_enhanced_resource_sharing"):
        lines.append("set compile_enhanced_resource_sharing true")

    # 2) DP Smartgen strategy
    optimize_for = _dp_smartgen_option(params)
    if optimize_for:
        lines.append("set_dp_smartgen_options -optimize_for " + optimize_for)

    # 3) Max area (secondary optimization target)
    if _is_true(params, "max_area_ignore_tns"):
        lines.append("set_max_area 0 -ignore_tns")
    else:
        lines.append("set_max_area 0")

    # 4) RTL-level clock gating
    if _is_true(params, "enable_clock_gating"):
        lines.append("set_clock_gating_style -sequential_cell latch")
        lines.append("insert_clock_gating")

    # 5) Power / hierarchy clock gating
    if _is_true(params, "compile_clock_gating_through_hierarchy"):
        lines.append("set compile_clock_gating_through_hierarchy true")
    if _is_true(params, "enable_leakage_optimization"):
        lines.append("set_leakage_optimization true")
    if _is_true(params, "enable_dynamic_optimization"):
        lines.append("set_dynamic_optimization true")

    # 6) compile_ultra with optional flags
    cu_flags: List[str] = []
    if _is_true(params, "enable_retime"):
        cu_flags.append("-retime")
    if _is_true(params, "compile_timing_high_effort"):
        cu_flags.append("-timing_high_effort_script")
    if _is_true(params, "compile_area_high_effort"):
        cu_flags.append("-area_high_effort_script")
    if _is_true(params, "compile_ultra_gate_clock"):
        cu_flags.append("-gate_clock")
    if _is_true(params, "compile_exact_map"):
        cu_flags.append("-exact_map")
    if _is_true(params, "compile_no_autoungroup"):
        cu_flags.append("-no_autoungroup")

    cu_cmd = "compile_ultra" + (" " + " ".join(cu_flags) if cu_flags else "")
    lines.append(cu_cmd)

    return "\n".join(lines)


# ── Generated file contents ───────────────────────────────────────────────────

def _clock_period_ns(params):
    # type: (dict) -> float
    """Clock period in ns from the `frequency` parameter (Hz). The parameter is required."""
    if "frequency" not in params:
        raise ValueError("Missing parameter: frequency (Hz). No default clock is assumed.")
    frequency_hz = float(params["frequency"])
    if frequency_hz <= 0:
        raise ValueError("frequency must be positive; got %r." % params["frequency"])
    return round(1e9 / frequency_hz, 4)


def _render_svh(macros):
    # type: (Dict[str, Union[int, str]]) -> str
    lines = [
        "// AUTO-GENERATED by json_to_svh.py — DO NOT EDIT MANUALLY",
        "// Generated at runtime by the DSE framework.",
        "`ifndef CONFIG_MACROS_SVH",
        "`define CONFIG_MACROS_SVH",
        "",
    ]
    for name, value in macros.items():
        lines.append("`define %s %s" % (name, value))
    lines += ["", "`endif // CONFIG_MACROS_SVH", ""]
    return "\n".join(lines)


def _render_tb_macros(period_ns, num_classes=None, segment=SEGMENT_FEATURES[0]):
    # type: (float, Optional[int], int) -> str
    """tb_macros.svh: the clock period, and the classes and segment length to simulate if not the default."""
    lines = [
        "// AUTO-GENERATED by json_to_svh.py — DO NOT EDIT MANUALLY",
        "`ifndef TB_MACROS_SVH",
        "`define TB_MACROS_SVH",
        "",
        "`define TB_CLK_PERIOD_NS  " + str(period_ns),
    ]
    if num_classes is not None:
        lines.append("`define TB_NUM_CLASSES  %d" % num_classes)
    log2 = SEGMENT_FEATURES.index(segment)
    if log2:
        # The first stage of the encoder drops one bit per doubling of the segment.
        lines += ["`define TB_FEAT_LOG2  %d" % log2, "`define TB_TRUNC_SHIFT  %d" % log2]
    return "\n".join(lines + ["", "`endif // TB_MACROS_SVH", ""])


def _render_tcl(params, template_text, period_ns, top_module, synth_mode):
    # type: (dict, str, float, str, str) -> str
    """
    Fill the placeholders of a synthesis template:
      CLOCK_PERIOD_PLACEHOLDER           clock period in ns
      TOP_MODULE_PLACEHOLDER             synthesis top
      SYNTH_MODE_PLACEHOLDER             "fast" or "slow"
      # SYNTH_DSE_OPTIONS_PLACEHOLDER    effort levels as Tcl variables
      # SYNTH_PROFILE_PLACEHOLDER        strategy block ending in compile_ultra
    """
    if "CLOCK_PERIOD_PLACEHOLDER" not in template_text:
        raise ValueError(
            "TCL template does not contain 'CLOCK_PERIOD_PLACEHOLDER'. "
            "Cannot inject clock period dynamically."
        )
    text = template_text.replace("CLOCK_PERIOD_PLACEHOLDER", str(period_ns))
    text = text.replace("TOP_MODULE_PLACEHOLDER", top_module)
    text = text.replace("SYNTH_MODE_PLACEHOLDER", synth_mode)
    text = text.replace("# SYNTH_DSE_OPTIONS_PLACEHOLDER", _build_synth_dse_options_block(params))
    text = text.replace("# SYNTH_PROFILE_PLACEHOLDER", _build_synth_strategy_block(params))
    return text


def _sha256(text):
    # type: (str) -> str
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── Entry Point ───────────────────────────────────────────────────────────────

def translate(params, out_dir=None):
    # type: (dict, Optional[Union[str, Path]]) -> Dict[str, Any]
    """
    params dict → config_macros.svh + synth_dse.tcl + tb_macros.svh.

    Everything is checked before the first file is written, so a refused job leaves
    the files of the previous job untouched and writes none of its own.

    Args:
        out_dir: directory for the three files (default: see output_paths()).

    Returns a JSON-serialisable dict:
        macros                    the build macros and their values
        params_without_rtl_effect parameters of this job that change neither RTL nor synthesis
        params_not_applied        synthesis parameters that this flow cannot apply, with the reason
        rtl_config_class          "reference" (the sizes of the original RTL) or "variant"
        features_per_segment      features that the simulated program encodes into one word
        clock_period_ns, synth_mode, top_module
        header_sha256, tcl_sha256, tb_macros_sha256, tcl_template_sha256
        generated_files           names of the files written

    Raises ValueError (bad or refused parameters) or FileNotFoundError (no template).
    """
    macros = _derive_macros(params)
    config_class = classify_config(macros)

    period_ns = _clock_period_ns(params)
    synth_mode = str(params.get("synth_mode", "fast")).strip().lower()
    if synth_mode not in VALID_SYNTH_MODES:
        raise ValueError("synth_mode must be one of %s; got %r." % (", ".join(VALID_SYNTH_MODES), params.get("synth_mode")))
    top_module = str(params.get("top_module", "hd_top")).strip()
    if not _TOP_MODULE.match(top_module):
        raise ValueError("top_module must be a module name; got %r." % params.get("top_module"))

    if not TCL_TEMPLATE.exists():
        raise FileNotFoundError("TCL template not found: %s" % TCL_TEMPLATE)
    template_text = TCL_TEMPLATE.read_text(encoding="utf-8")

    svh_text = _render_svh(macros)
    tcl_text = _render_tcl(params, template_text, period_ns, top_module, synth_mode)
    segment = features_per_segment(params)
    tb_text = _render_tb_macros(period_ns, _integer(params, "num_classes") if "num_classes" in params else None, segment)

    not_applied = {
        "syn_map_effort": "compile_ultra has no mapping-effort option; Design Compiler rejects "
                          "set_app_var compile_map_effort (CMD-104)",
    }
    for name in sorted(_OPTIONS_IGNORED_BY_TOOL):
        if _is_true(params, name):
            not_applied[name] = _OPTIONS_IGNORED_BY_TOOL[name]

    paths = output_paths(out_dir)
    for key, text in (("svh", svh_text), ("tcl", tcl_text), ("tb", tb_text)):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
        paths[key].write_text(text, encoding="utf-8")

    known = set(RTL_PARAMS) | set(PROGRAM_PARAMS) | set(FLOW_PARAMS)
    return {
        "macros": dict(macros),
        "params_without_rtl_effect": sorted(name for name in params if name not in known),
        "params_not_applied": not_applied,
        "rtl_config_class": config_class,
        "features_per_segment": segment,
        "clock_period_ns": period_ns,
        "synth_mode": synth_mode,
        "top_module": top_module,
        "header_sha256": _sha256(svh_text),
        "tcl_sha256": _sha256(tcl_text),
        "tb_macros_sha256": _sha256(tb_text),
        "tcl_template_sha256": _sha256(template_text),
        "generated_files": [paths[key].name for key in ("svh", "tcl", "tb")],
        "default_output_paths": paths["svh"] == SVH_OUTPUT and paths["tcl"] == TCL_OUTPUT,
    }


def main(argv=None):
    # type: (Optional[List[str]]) -> None
    parser = argparse.ArgumentParser(description="Translate DSE parameters (JSON on stdin) into the generated "
                                                 "header, synthesis script and testbench header.")
    parser.add_argument("--out-dir", default=None,
                        help="write the three generated files here instead of the default paths "
                             "(also: environment variable FSO_GEN_DIR)")
    args = parser.parse_args(argv)

    raw = sys.stdin.read().strip()
    if not raw:
        print("ERROR: No JSON input on stdin.", file=sys.stderr)
        sys.exit(1)
    try:
        params = json.loads(raw)
    except json.JSONDecodeError as exc:
        print("ERROR: Invalid JSON: %s" % exc, file=sys.stderr)
        sys.exit(1)

    try:
        info = translate(params, out_dir=args.out_dir)
    except (ValueError, FileNotFoundError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(1)

    print(
        "[json_to_svh] Written %s (%d macros, clock=%.3f ns, synth_mode=%s, top_module=%s, %s)" % (
            ", ".join(info["generated_files"]), len(info["macros"]), info["clock_period_ns"],
            info["synth_mode"], info["top_module"], info["rtl_config_class"],
        )
    )
    print(INFO_PREFIX + json.dumps(info, sort_keys=True))


if __name__ == "__main__":
    main()
