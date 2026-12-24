"""F2. What each capacity of the reference configuration costs, by block.

One bar per design: the reference, the reference with one thing removed or reduced, and
the design with all of it removed. Left: area. Right: energy of one inference.
"""
from lib import data as D
from lib import style as S
from lib.style import plt

NAME = "fig2_sizing"
ROWS = [("Reference configuration", {}),
        ("No training unit", {"enable_training": "false"}),
        ("64 class slots (128)", {"class_slots": 64}),
        ("32 class slots", {"class_slots": 32}),
        ("16 class slots", {"class_slots": 16}),
        ("1,024-word class memory (4,096)", {"class_mem_words": 1024}),
        ("Sized for 10 classes", dict(D.SIZED))]
PARTS = [("encoder", "Encoder"), ("search", "Search"), ("training", "Training"), ("memories", "Memories, control")]
COLORS = [S.BLUE_RAMP[3], S.BLUE_RAMP[2], S.BLUE_RAMP[1], S.BLUE_RAMP[0]]


def part(d, name, field):
    """A block's value; the controller is drawn with the memories, and a block that is absent is 0."""
    names = ("memories", "controller") if name == "memories" else (name,)
    return sum(d["blocks"][n][field] for n in names if n in d["blocks"])


def make():
    fig, axes = plt.subplots(1, 2, figsize=(S.WIDE, 2.45), sharey=True, gridspec_kw=dict(wspace=0.06))
    ys = [len(ROWS) + 0.35] + [len(ROWS) - 1 - i for i in range(len(ROWS) - 2)] + [0.65]
    designs = [D.design(**change) for _, change in ROWS]
    for ax, field, total, scale in ((axes[0], "area_um2", "area_um2", 1e-6), (axes[1], "power_mw", "energy_nj", None)):
        for y, d in zip(ys, designs):
            # the blocks share the energy as they share the power of the same window
            k = scale if scale else d["energy_nj"] / d["blocks"]["total"]["power_mw"]
            left = 0.0
            for (name, _), color in zip(PARTS, COLORS):
                v = part(d, name, field) * k
                ax.barh(y, v, left=left, height=0.66, color=color, edgecolor="white", linewidth=0.8, zorder=3)
                left += v
            value = d[total] * (scale or 1)
            assert abs(left / value - 1) < 0.01, (d["params"], left, value)
            ax.text(left, y, "  " + (f"{value:.3f}" if scale else f"{value:.0f}"), ha="left", va="center", fontsize=S.FS_SMALL)
        ax.grid(axis="y", visible=False)
        ax.tick_params(axis="y", length=0)
        ax.set_ylim(0.1, ys[0] + 0.55)
        ax.set_xlim(0, 1.13 * designs[0][total] * (scale or 1))
    axes[0].set_yticks(ys)
    axes[0].set_yticklabels([label for label, _ in ROWS], color=S.INK, fontsize=S.FS_SMALL)
    axes[0].set_xlabel("Area (mm²)")
    axes[1].set_xlabel("Energy per inference (nJ)")
    handles = [plt.Rectangle((0, 0), 1, 1, color=color) for color in COLORS]
    fig.legend(handles, [label for _, label in PARTS], loc="upper center", bbox_to_anchor=(0.605, 1.0), ncol=len(PARTS),
               frameon=False, fontsize=S.FS_SMALL, handlelength=0.9, handleheight=0.9, handletextpad=0.5, columnspacing=1.8)
    fig.subplots_adjust(left=0.225, right=0.985, top=0.90, bottom=0.155)
    return S.save(fig, NAME)
