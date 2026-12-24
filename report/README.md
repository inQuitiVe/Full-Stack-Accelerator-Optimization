# Report

Source and build of *Full-Stack Accelerator Evaluation on HDnn-PIM* ([report.pdf](report.pdf)).

```sh
python3 report/build.py            # numbers, figures and report.pdf
python3 report/build.py --no-pdf   # numbers and figures only
```

It needs Python 3.9 or later with `matplotlib` and `numpy`, and [`tectonic`](https://tectonic-typesetting.github.io) for the PDF. `tectonic` downloads the LaTeX packages on its first run.

| Path | Content |
| :--- | :--- |
| `build.py` | The only entry point: numbers, then figures, then the PDF |
| `lib/data.py` | Reads the files of `results/`. No other module opens a result file |
| `lib/numbers.py` | Computes every number of the text, with its source |
| `lib/style.py` | Sizes, colors and fonts of all figures |
| `figs/f*.py` | One module per figure |
| `src/` | LaTeX source |
| `figures/`, `generated/` | Output: figures as PDF and PNG, grayscale copies, and `numbers.json` with the value and source of every number |

The text contains no typed-in result: it writes `\N{key}`, and an unknown key stops the build. To add a result, put the file in `results/`, compute the number in `lib/numbers.py`, and use its key.
