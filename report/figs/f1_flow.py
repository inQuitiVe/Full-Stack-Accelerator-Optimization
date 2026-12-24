"""F1. The evaluation flow as the code runs it.

Drawn from eda_server_scripts/eda_server.py, json_to_svh.py, the Makefile and
workspace/dse_framework/ (path1_software.py, hardware.py, network/eda_client.py).
A structural diagram: it holds no measured number.
"""
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon

from lib import style as S
from lib.style import plt

NAME = "fig1_flow"
W, H = S.WIDE, 3.30
SQUEEZE = 0.91          # printed height against the drawing coordinates


def box(ax, x0, x1, y0, y1, title, lines, script, stage=False):
    ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0,rounding_size=0.05",
                                facecolor=S.BLUE_TINT if stage else "white",
                                edgecolor=S.BLUE if stage else S.GRAY_MID, linewidth=0.9, zorder=2))
    cx = (x0 + x1) / 2
    ax.text(cx, y1 - 0.10, title, ha="center", va="top", fontsize=S.FS, fontweight="bold", zorder=3)
    ax.text(cx, y1 - 0.28, "\n".join(lines), ha="center", va="top", fontsize=S.FS_SMALL,
            linespacing=1.25, zorder=3)
    ax.text(cx, y0 + 0.07, script, ha="center", va="bottom", fontsize=S.FS_TINY, color=S.INK2,
            style="italic", zorder=3)


def gate(ax, cx, cy, text, w=0.44, h=0.36):
    ax.add_patch(Polygon([(cx - w, cy), (cx, cy + h), (cx + w, cy), (cx, cy - h)], closed=True,
                         facecolor="white", edgecolor=S.INK, linewidth=0.9, zorder=2))
    ax.text(cx, cy, text, ha="center", va="center", fontsize=S.FS_SMALL, linespacing=1.15, zorder=3)


def arrow(ax, p0, p1, **kw):
    style = dict(arrowstyle="-|>", mutation_scale=8, linewidth=1.0, color=S.INK,
                 shrinkA=0, shrinkB=0, zorder=4)
    style.update(kw)
    ax.add_patch(FancyArrowPatch(p0, p1, **style))


def make():
    fig = plt.figure(figsize=(W, H * SQUEEZE))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")

    # Two machines
    cy0, cy1 = 1.97, 3.22       # client band
    sy0, sy1 = 0.08, 1.33       # server band
    for y0, y1, label, lx in ((cy0, cy1, "Client (Docker container)", 0.14),
                              (sy0, sy1, "EDA server (licensed tools, RTL)", 0.92)):
        ax.add_patch(FancyBboxPatch((0.06, y0), W - 0.12, y1 - y0, boxstyle="round,pad=0,rounding_size=0.06",
                                    facecolor=S.PLANE, edgecolor=S.GRID, linewidth=0.8, zorder=1))
        ax.text(lx, y1 - 0.07, label, ha="left", va="top", fontsize=S.FS_SMALL, color=S.INK2,
                fontweight="bold", zorder=3)

    by0, by1 = cy0 + 0.10, cy1 - 0.27     # client boxes
    mid_c = (by0 + by1) / 2
    box(ax, 0.20, 1.50, by0, by1, "Parameter set",
        ["model, hardware size,", "clock, synthesis options"], "experiment list or optimizer")
    box(ax, 1.85, 3.55, by0, by1, "Path 1: software model",
        ["PyTorch: accuracy", "CiMLoop: energy, delay, area"], "path1_software.py", stage=True)
    gate(ax, 4.25, mid_c, "accuracy\n≥ limit?")
    box(ax, 5.10, 6.96, by0, by1, "Hardware evaluator",
        ["submits a job, polls every 15 s;", "area, latency, energy"], "hardware.py, eda_client.py")
    arrow(ax, (1.50, mid_c), (1.85, mid_c))
    arrow(ax, (3.55, mid_c), (3.81, mid_c))
    arrow(ax, (4.69, mid_c), (5.10, mid_c))
    ax.text(4.90, mid_c + 0.05, "yes", ha="center", va="bottom", fontsize=S.FS_TINY, color=S.INK2)
    arrow(ax, (4.25, mid_c + 0.36), (4.25, by1 + 0.19), color=S.INK2)
    ax.text(4.31, by1 + 0.12, "no: stop", ha="left", va="center", fontsize=S.FS_TINY, color=S.INK2)

    sb0, sb1 = sy0 + 0.10, sy1 - 0.27     # server boxes
    mid_s = (sb0 + sb1) / 2
    box(ax, 0.20, 1.30, sb0, sb1, "Job server",
        ["queue, one worker,", "status per job"], "eda_server.py")
    box(ax, 1.56, 2.96, sb0, sb1, "Translator",
        ["refuses sizes the RTL lacks;", "writes header and script"], "json_to_svh.py")
    box(ax, 3.22, 4.58, sb0, sb1, "Path 2: synthesis",
        ["Design Compiler, one corner:", "area, slack, power estimate"], "make synth, parse_dc.py", stage=True)
    gate(ax, 5.12, mid_s, "links,\nslack\n≥ 0?", h=0.40)
    box(ax, 5.74, 6.96, sb0, sb1, "Path 3: simulation",
        ["netlist in VCS: checked", "prediction, cycles, power"], "make sim, parse_vcs.py", stage=True)
    arrow(ax, (1.30, mid_s), (1.56, mid_s))
    arrow(ax, (2.96, mid_s), (3.22, mid_s))
    arrow(ax, (4.58, mid_s), (4.68, mid_s))
    arrow(ax, (5.56, mid_s), (5.74, mid_s))
    ax.text(5.65, mid_s + 0.05, "yes", ha="center", va="bottom", fontsize=S.FS_TINY, color=S.INK2)
    arrow(ax, (5.12, mid_s + 0.40), (5.12, sb1 + 0.19), color=S.INK2)
    ax.text(5.18, sb1 + 0.12, "no: job stops with the reason", ha="left", va="center", fontsize=S.FS_TINY, color=S.INK2)

    # Client -> server: down from the evaluator, along the corridor, into the job server
    ycor = 1.76
    ax.plot([5.45, 5.45, 0.75], [by0, ycor, ycor], color=S.INK, linewidth=1.0, zorder=4,
            solid_capstyle="butt", solid_joinstyle="miter")
    arrow(ax, (0.75, ycor), (0.75, sb1))
    ax.text(3.1, ycor + 0.04, "submit job: one line of JSON over TCP", ha="center", va="bottom", fontsize=S.FS_SMALL)
    # Server -> client: replies to polls
    arrow(ax, (6.60, sb1), (6.60, by0))
    ax.text(6.54, 1.56, "replies to polls: status,\nnumbers, provenance", ha="right", va="center",
            fontsize=S.FS_SMALL, linespacing=1.15)

    return S.save(fig, NAME)
