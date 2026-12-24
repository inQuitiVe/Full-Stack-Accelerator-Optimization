"""F3. Encoder size against hypervector length, sized for 10 classes, 200 MHz.

One line per hypervector length, one point per encoder size. Left: area against latency.
Right: energy per inference against latency.
"""
from lib import data as D
from lib import style as S
from lib.style import plt

NAME = "fig3_length_encoder"
LENGTHS = [(4096, S.BLUE_RAMP[3], "o"), (2048, S.BLUE_RAMP[1], "s"), (1024, S.ORANGE, "D")]
ENCODERS = [(8, 32), (8, 16), (8, 8), (4, 8)]
BELOW = (4, 8)      # its label goes below the point: 8 x 8 is right above it


def make():
    fig, axes = plt.subplots(1, 2, figsize=(S.WIDE, 2.55), gridspec_kw=dict(wspace=0.2))
    for bits, color, marker in LENGTHS:
        ds = [D.sized(hd_dim=bits, encoder_x_dim=x, encoder_y_dim=y) for x, y in ENCODERS]
        xs = [d["latency_us"] for d in ds]
        for ax, ys in ((axes[0], [d["area_um2"] / 1e6 for d in ds]), (axes[1], [d["energy_nj"] for d in ds])):
            ax.plot(xs, ys, color=color, linewidth=1.3, marker=marker, markersize=5, markeredgecolor="white",
                    markeredgewidth=0.7, zorder=3)
            ax.annotate(f"{bits:,} bits", (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points", ha="left",
                        va="center", fontsize=S.FS_SMALL, color=color)
        if bits == 4096:
            for (x, y), px, py in zip(ENCODERS, xs, [d["area_um2"] / 1e6 for d in ds]):
                below = (x, y) == BELOW
                axes[0].annotate(f"{x} × {y}", (px, py), xytext=(0, -6 if below else 6), textcoords="offset points",
                                 ha="center", va="top" if below else "bottom", fontsize=S.FS_TINY, color=S.INK2)
    for ax in axes:
        ax.set_xscale("log")
        ax.set_xlim(1.8, 62)
        ax.set_xticks([2, 5, 10, 20, 40])
        ax.set_xticklabels(["2", "5", "10", "20", "40"])
        ax.minorticks_off()
        ax.set_xlabel("Latency (µs)")
        ax.set_ylim(0, None)
        ax.margins(y=0.15)
    axes[0].set_ylabel("Area (mm²)")
    axes[1].set_ylabel("Energy per inference (nJ)")
    for ax in axes:
        ax.set_ylim(0, ax.dataLim.y1 * 1.16)
    fig.subplots_adjust(left=0.07, right=0.985, top=0.97, bottom=0.155)
    return S.save(fig, NAME)
