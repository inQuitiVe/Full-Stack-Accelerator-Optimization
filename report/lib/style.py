"""One visual style for every figure of the report.

Figures are drawn at their final printed size (no scaling in LaTeX), so 8 pt here is
8 pt on the page. Two widths exist: COL for one column of the two-column layout and
WIDE for a figure across both columns.

Colour does one job per figure. Two series colours are used at most (blue, orange:
checked for color-blind readers, all pairs, light surface); everything
else is ink or gray. A second series always differs in marker shape as well, and
series are named on the plot, so every figure survives grayscale printing.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

FIG_DIR = Path(__file__).resolve().parents[1] / "figures"
GRAY_DIR = Path(__file__).resolve().parents[1] / "generated" / "grayscale"

COL = 3.5      # inches, one column
WIDE = 7.16    # inches, both columns

# Series colours (categorical slots 1 and 2) and their marker shapes
BLUE = "#257de0"
ORANGE = "#f47230"
MARKERS = {BLUE: "o", ORANGE: "s"}
# One-hue ramp for ordered parts (light to dark), validated as an ordinal ramp
BLUE_RAMP = ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
BLUE_TINT = "#e4effc"      # box fill for the three evaluation stages in the flow diagram

# Ink and chrome
INK = "#191919"
INK2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
GRAY_MID = "#9c9c9c"       # de-emphasised marks
GRAY_LIGHT = "#d4d4d4"
PLANE = "#f6f6f6"

FS = 8          # base font size, pt
FS_SMALL = 7
FS_TINY = 6.5


def apply():
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
        "font.size": FS,
        "axes.titlesize": FS, "axes.labelsize": FS,
        "xtick.labelsize": FS_SMALL, "ytick.labelsize": FS_SMALL, "legend.fontsize": FS_SMALL,
        "text.color": INK, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
        "axes.edgecolor": AXIS, "axes.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.5, "grid.linestyle": "-",
        "axes.axisbelow": True,
        "xtick.major.width": 0.6, "ytick.major.width": 0.6, "xtick.major.size": 2.5, "ytick.major.size": 2.5,
        "lines.linewidth": 1.5, "lines.markersize": 5, "lines.solid_capstyle": "round",
        "legend.frameon": False,
        "figure.dpi": 150, "savefig.dpi": 300,
        "pdf.fonttype": 42, "ps.fonttype": 42,     # embed TrueType, text stays text
        "mathtext.default": "regular",
        "figure.facecolor": "white", "axes.facecolor": "white",
    })


def marker_kw(color, hollow=False):
    """Marker with a white ring so that overlapping points stay separate."""
    return dict(marker=MARKERS.get(color, "o"), color=color,
                markerfacecolor="white" if hollow else color,
                markeredgecolor=color if hollow else "white", markeredgewidth=1.0 if hollow else 0.8)


def refline(ax, y, label, xpos=None, va="bottom"):
    """Dashed reference line in secondary ink, ending in its name."""
    ax.axhline(y, color=INK2, linewidth=1.0, linestyle=(0, (5, 3)), zorder=1.5)
    x0, x1 = ax.get_xlim()
    ax.text(x1 if xpos is None else xpos, y, label, color=INK2, fontsize=FS_SMALL,
            ha="right", va=va)


def fmt_int(x) -> str:
    return f"{int(round(x)):,}"


def save(fig, name: str):
    """Write <name>.pdf (vector) and <name>.png, plus a grayscale PNG for checking."""
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    GRAY_DIR.mkdir(parents=True, exist_ok=True)
    pdf, png = FIG_DIR / f"{name}.pdf", FIG_DIR / f"{name}.png"
    # Fixed metadata keeps the files byte-stable between builds of the same data.
    fig.savefig(pdf, metadata={"CreationDate": None, "ModDate": None, "Producer": None, "Creator": None})
    fig.savefig(png, metadata={"Software": None})
    img = plt.imread(png)
    lum = img[..., 0] * 0.2126 + img[..., 1] * 0.7152 + img[..., 2] * 0.0722
    plt.imsave(GRAY_DIR / f"{name}_gray.png", np.clip(lum, 0, 1), cmap="gray", vmin=0, vmax=1)
    plt.close(fig)
    return [pdf, png]
