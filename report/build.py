#!/usr/bin/env python3
"""Rebuild the report from the result files: numbers, figures, PDF.

    python3 report/build.py            # everything
    python3 report/build.py --no-pdf   # numbers and figures only

Steps:
  1. lib/numbers.py computes every number of the text from files under results/
     and writes generated/numbers.json and generated/numbers.tex.
  2. Each module in figs/ draws one figure into figures/ as PDF and PNG
     (and a grayscale PNG into generated/grayscale/ for checking).
  3. tectonic compiles src/main.tex to report.pdf.
A number or a figure whose data is missing stops the build.
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from lib import data, numbers, style  # noqa: E402

FIGURES = ["f1_flow", "f2_sizing", "f3_tradeoff", "f4_clock", "f5_accuracy", "f6_software_model"]
GENERATED = HERE / "generated"
SRC = HERE / "src"
PDF = HERE / "report.pdf"


def build_numbers():
    nums = numbers.compute()
    GENERATED.mkdir(exist_ok=True)
    (GENERATED / "numbers.json").write_text(json.dumps(nums, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (GENERATED / "numbers.tex").write_text(numbers.to_tex(nums), encoding="utf-8")
    print(f"numbers : {len(nums)} values -> generated/numbers.json, generated/numbers.tex")
    return nums


def build_figures():
    style.apply()
    logging_filter()
    for name in FIGURES:
        mod = importlib.import_module(f"figs.{name}")
        mod.make()
        print(f"figure  : {mod.NAME}")


def logging_filter():
    """The system fonts carry tables fontTools does not subset; the notices are noise."""
    import logging
    logging.getLogger("fontTools").setLevel(logging.ERROR)
    warnings.filterwarnings("ignore", module="fontTools")


def check_text(nums):
    """Every key used in the text must exist."""
    missing = []
    for tex in sorted(SRC.rglob("*.tex")):
        text = re.sub(r"(?<!\\)%.*", "", tex.read_text(encoding="utf-8"))   # drop comments
        missing += [f"{tex.name}: \\N{{{key}}}" for key in re.findall(r"\\N\{([^}]+)\}", text)
                    if key not in nums and key != "#1"]
    if missing:
        sys.exit("numbers used in the text that lib/numbers.py does not compute:\n  " + "\n  ".join(missing))


def build_pdf():
    tectonic = shutil.which("tectonic") or str(HERE / ".tools" / "tectonic")
    if not Path(tectonic).exists():
        sys.exit("tectonic not found: install it (see report/README.md) or run with --no-pdf")
    out = HERE / "build"
    out.mkdir(exist_ok=True)
    res = subprocess.run([tectonic, "--outdir", str(out), "--keep-logs", "main.tex"], cwd=SRC,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    log = res.stdout
    if res.returncode != 0:
        print(log)
        sys.exit("tectonic failed")
    bad = [line for line in log.splitlines() if re.search(r"undefined|Overfull \\hbox \((\d{2,})", line, re.I)]
    for line in sorted(set(bad)):
        print("latex   :", line.strip())
    shutil.copyfile(out / "main.pdf", PDF)
    print(f"pdf     : {PDF.relative_to(HERE.parent)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-pdf", action="store_true", help="numbers and figures only")
    args = ap.parse_args()

    try:
        nums = build_numbers()
        build_figures()
    except data.Missing as exc:
        sys.exit(f"no result for the design: {exc} (results/design_space.json)")
    check_text(nums)
    if not args.no_pdf:
        build_pdf()


if __name__ == "__main__":
    main()
