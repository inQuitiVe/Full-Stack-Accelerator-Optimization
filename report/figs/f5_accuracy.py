"""F5. MNIST accuracy of the software encoder and of the hardware encoder on the same CNN features.

Points are five CNN training seeds, the line joins their means. The hardware encoder takes
unsigned features: negative ones are clipped to zero, or the whole range is shifted up.
"""
import statistics

from lib import data as D
from lib import style as S
from lib.style import plt

NAME = "fig5_encoder_accuracy"
SERIES = [("software", "Software encoder", S.BLUE, "o", -1, 6), ("hardware_clipped", "Hardware encoder,\nnegatives clipped", S.ORANGE, "s", 0, -7),
          ("hardware_shifted", "Hardware encoder,\nrange shifted", S.GRAY_MID, "D", 1, 0)]


def make():
    fig, ax = plt.subplots(figsize=(S.COL, 2.3))
    for key, label, color, marker, side, shift in SERIES:
        acc = D.encoder_accuracy(key)
        xs = [bits * (1 + 0.035 * side) for bits in acc]
        means = [100 * statistics.mean(v) for v in acc.values()]
        for x, values in zip(xs, acc.values()):
            ax.plot([x] * len(values), [100 * v for v in values], linestyle="none", marker=marker, markersize=3,
                    color=color, alpha=0.45, markeredgewidth=0, zorder=2)
        ax.plot(xs, means, color=color, linewidth=1.4, marker=marker, markersize=5, markeredgecolor="white",
                markeredgewidth=0.7, zorder=3)
        ax.annotate(label, (xs[0], means[0]), xytext=(-7, shift), textcoords="offset points", ha="right", va="center",
                    fontsize=S.FS_TINY, color=S.INK2 if color == S.GRAY_MID else color, linespacing=1.1)
    ax.set_xscale("log", base=2)
    ax.set_xticks(list(acc))
    ax.set_xticklabels([f"{b:,}" for b in acc])
    ax.minorticks_off()
    ax.set_xlim(165, 3700)
    ax.set_ylim(60, 95)
    ax.set_xlabel("Hypervector length (bits)")
    ax.set_ylabel("Test accuracy (%)")
    fig.subplots_adjust(left=0.125, right=0.985, top=0.97, bottom=0.165)
    return S.save(fig, NAME)
