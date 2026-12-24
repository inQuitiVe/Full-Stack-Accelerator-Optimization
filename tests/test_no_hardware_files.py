"""The repository holds server and client code only. RTL, testbenches, netlists, constraints and
libraries stay on the EDA server (docs/hardware_interface.md).

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
THIS_FILE = "tests/test_no_hardware_files.py"

FILE_TYPES = {".v", ".sv", ".vh", ".svh", ".vhd", ".sdc", ".sdf", ".lib", ".db", ".ddc", ".lef", ".gds", ".hex",
              ".saif", ".vcd", ".fsdb", ".spef", ".upf"}
# Words that appear in Verilog and in no Python, Tcl or Markdown text of this project.
VERILOG = re.compile(r"\bendmodule\b|\bendinterface\b|\balways_ff\b|\balways\s*@|^\s*(input|output)\s+(logic|wire|reg)\b",
                     re.MULTILINE)
# Names of memory macros of a foundry library.
LIBRARY = re.compile(r"\bts\d+n\d+[a-z]+\d+x\d+", re.IGNORECASE)


def tracked_files():
    run = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if run.returncode != 0:
        raise unittest.SkipTest("not a git checkout")
    return [name for name in run.stdout.decode("utf-8").split("\0") if name and (ROOT / name).is_file()]


class NoHardwareFiles(unittest.TestCase):
    def test_no_file_of_a_hardware_type(self):
        self.assertEqual([name for name in tracked_files() if Path(name).suffix.lower() in FILE_TYPES], [])

    def test_no_hardware_text_in_other_files(self):
        found = []
        for name in tracked_files():
            data = (ROOT / name).read_bytes()
            if name == THIS_FILE or b"\0" in data:
                continue
            text = data.decode("utf-8", errors="replace")
            found += ["%s: %s" % (name, match.group(0).strip()) for pattern in (VERILOG, LIBRARY)
                      for match in pattern.finditer(text)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
