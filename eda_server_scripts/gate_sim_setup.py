#!/usr/bin/env python3
"""
gate_sim_setup.py — start state for the gate-level simulation (Path 3).

A 4-state simulator starts every flip-flop and every memory word as X. The
flip-flops of the netlist have no reset pin, and logic that would bring them to
a known value in silicon can keep them X in simulation (an X on both branches
of a multiplexer stays X). The run then stalls or reports X instead of a
result. Hardware starts with definite but arbitrary values, so the simulation
is given such values:

  reports/initreg.cfg      VCS +vcs+initreg+config file: the registers below
                           the DUT start at the chosen value. The memory macro
                           models are listed as exceptions: forcing their
                           internal registers breaks them.
  <MACRO>_initial.cde      start contents of every memory macro type, read by
                           the foundry model compiled with
                           +define+TSMC_INITIALIZE_MEM (from the simulation's
                           working directory).

The result must not depend on the values: run with --value 0, 1 and
"random <seed>", and --memory zero and random, and compare.

Usage (`make sim` runs it in the hardware project):
  python3 gate_sim_setup.py --sdf reports/gate_sim_typ.sdf --dut <testbench>.dut \
      [--value 0] [--memory zero] [--seed 1]
"""
import argparse
import random
import re
import sys
from pathlib import Path

# Memory macro cell types: the compiler's name holds <words>X<bits>M<mux>, e.g. ...256X32M4...
_MACRO = re.compile(r"^[A-Z]{2}\d[A-Z0-9]*?(\d+)X(\d+)M\d+[A-Z0-9]*$")


def find_macros(sdf_path):
    """(cell type, instance path) of every memory macro in the SDF file."""
    macros = []
    cell_type = None
    with open(sdf_path, encoding="utf-8", errors="replace") as sdf:
        for line in sdf:
            match = re.search(r'\(CELLTYPE\s+"([^"]+)"', line)
            if match:
                cell_type = match.group(1)
                continue
            match = re.search(r"\(INSTANCE\s+([^)\s]*)\)", line)
            if match and cell_type is not None:
                if _MACRO.match(cell_type) and match.group(1):
                    macros.append((cell_type, match.group(1).replace("/", ".").replace("\\", "")))
                cell_type = None
    return macros


def write_initreg_config(path, dut, value, macros):
    lines = ["defaultvalue x", "tree %s 0 %s" % (dut, value)]
    lines += ["instance %s.%s x" % (dut, instance) for _, instance in macros]
    Path(path).write_text("\n".join(lines) + "\n")


def write_memory_contents(directory, macros, mode, seed):
    rng = random.Random(seed)
    written = []
    for cell_type in sorted({cell for cell, _ in macros}):
        words, bits = (int(group) for group in _MACRO.match(cell_type).groups())
        target = Path(directory) / (cell_type + "_initial.cde")
        with open(target, "w") as out:
            for _ in range(words):
                out.write("%0*x\n" % ((bits + 3) // 4, rng.getrandbits(bits) if mode == "random" else 0))
        written.append(target.name)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sdf", required=True)
    parser.add_argument("--dut", required=True, help="hierarchical name of the netlist instance, e.g. tb_top.dut")
    parser.add_argument("--value", default="0", help='0, 1 or "random <seed>"')
    parser.add_argument("--memory", default="zero", choices=["zero", "random"])
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--config", default="reports/initreg.cfg")
    parser.add_argument("--memory-dir", default=".")
    args = parser.parse_args(argv)

    if not re.fullmatch(r"0|1|random( \d+)?", args.value):
        parser.error('--value must be 0, 1 or "random <seed>"')
    macros = find_macros(args.sdf)
    write_initreg_config(args.config, args.dut, args.value, macros)
    files = write_memory_contents(args.memory_dir, macros, args.memory, args.seed)
    print("[gate_sim_setup] registers below %s start at %s; %d memory macro instances excluded; contents: %s"
          % (args.dut, args.value, len(macros), ", ".join(files) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
