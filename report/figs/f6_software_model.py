"""F6. The software model before and after two corrections, and where its energy goes.

(a) area against hd_dim: as modelled (4,096 RRAM macros) and counting the macros in use;
(b) delay against the clock frequency: as modelled (1 ns cycle) and with the design clock;
(c) energy of the base point by layer, memory reads of the weights apart from the rest.
"""
from lib import data as D
from lib import style as S
from lib.style import plt

NAME = "fig6_software_model"
HD = [("sw_hd512", 512), ("sw_hd1024", 1024), ("rec_dp1", 2048), ("sw_hd4096", 4096), ("sw_hd8192", 8192)]
FREQ = [("rec_dp1", 200), ("sw_freq500", 500), ("sw_freq1000", 1000)]
LAYERS = [("conv1", "Convolution 1"), ("conv2", "Convolution 2"), ("encoder", "Encoder"), ("rram", "RRAM search")]


def panel_label(ax, text, x=-0.02):
    ax.text(x, 1.04, text, transform=ax.transAxes, fontsize=S.FS, fontweight="bold", ha="right", va="bottom")


def make():
    sw = D.software_sweep()
    fig, (a1, a2, a3) = plt.subplots(1, 3, figsize=(S.WIDE, 2.05), gridspec_kw=dict(wspace=0.42, width_ratios=[1, 1, 1.12]))
    raw_kw = dict(color=S.GRAY_MID, linewidth=1.2, marker="o", markersize=4.6, markerfacecolor="white",
                  markeredgecolor=S.GRAY_MID, markeredgewidth=1.0, zorder=3)
    new_kw = dict(color=S.BLUE, linewidth=1.4, marker="o", markersize=4.8, markeredgecolor="white",
                  markeredgewidth=0.8, zorder=4)

    # (a) area against hd_dim
    x = [h for _, h in HD]
    raw = [sw[t]["area_mm2"] for t, _ in HD]
    cor = [sw[t]["corr_area_mm2"] for t, _ in HD]
    a1.plot(x, raw, **raw_kw)
    a1.plot(x, cor, **new_kw)
    a1.set_xscale("log", base=2)
    a1.set_yscale("log")
    a1.set_xticks(x)
    a1.set_xticklabels([f"{v:,}" for v in x])
    a1.minorticks_off()
    a1.set_ylim(0.5, 1500)
    a1.set_yticks([1, 10, 100, 1000])
    a1.set_yticklabels(["1", "10", "100", "1,000"])
    a1.set_xlabel("Hypervector length (bits)")
    a1.set_ylabel("Area (mm²)")
    used = [int(sw[t]["rram_macros_used"]) for t, _ in HD]
    a1.text(x[0], raw[0] * 0.62, f"as modelled: {int(sw['rec_dp1']['rram_macros_modelled']):,} RRAM macros",
            fontsize=S.FS_SMALL, color=S.INK2, ha="left", va="top")
    a1.text(x[-1], cor[-1] * 2.0, f"macros in use\n({used[0]} to {used[-1]})", fontsize=S.FS_SMALL, color=S.BLUE,
            ha="right", va="bottom", linespacing=1.15)
    panel_label(a1, "(a)", -0.18)

    # (b) delay against clock frequency
    f = [v for _, v in FREQ]
    raw = [sw[t]["delay_us"] for t, _ in FREQ]
    cor = [sw[t]["corr_delay_us"] for t, _ in FREQ]
    a2.plot(f, raw, **raw_kw)
    a2.plot(f, cor, **new_kw)
    a2.set_xlim(100, 1100)
    a2.set_xticks(f)
    a2.set_xticklabels([f"{v:,}" for v in f])
    a2.set_ylim(0, 1120)
    a2.set_yticks([0, 250, 500, 750, 1000])
    a2.set_yticklabels(["0", "250", "500", "750", "1,000"])
    a2.set_xlabel("Clock frequency (MHz)")
    a2.set_ylabel("Latency (µs)")
    a2.text(f[0] + 25, raw[0] - 50, "as modelled: 1 ns cycle", fontsize=S.FS_SMALL, color=S.INK2, ha="left", va="top")
    a2.text(f[0] + 95, cor[0] - 30, "cycles × clock period", fontsize=S.FS_SMALL, color=S.BLUE, ha="left", va="center")
    a2.annotate(f"{cor[0]:.1f}", (f[0], cor[0]), xytext=(5, 7), textcoords="offset points", ha="left", va="bottom",
                fontsize=S.FS_SMALL)
    a2.annotate(f"{cor[1]:.1f}", (f[1], cor[1]), xytext=(7, 3), textcoords="offset points", ha="left", va="bottom",
                fontsize=S.FS_SMALL)
    a2.annotate(f"{raw[-1]:.1f}", (f[-1], raw[-1]), xytext=(0, 6), textcoords="offset points", ha="center",
                va="bottom", fontsize=S.FS_SMALL)
    panel_label(a2, "(b)", -0.18)

    # (c) energy of the base point by layer
    b = sw["rec_dp1"]
    ys = list(range(len(LAYERS)))[::-1]
    for yv, (key, name) in zip(ys, LAYERS):
        if key == "rram":
            tot, dram = b["rram_energy_uj"], 0.0
        else:
            tot, dram = b[f"{key}_energy_uj"], b[f"{key}_dram_energy_uj"]
        a3.barh(yv, dram, height=0.56, color=S.GRAY_MID, edgecolor="white", linewidth=0.8, zorder=3)
        a3.barh(yv, tot - dram, left=dram, height=0.56, color=S.BLUE, edgecolor="white", linewidth=0.8, zorder=3)
        a3.text(tot + 1.5, yv, f"{tot:.2f}" if tot >= 0.01 else f"{tot:.3f}", ha="left", va="center", fontsize=S.FS_SMALL)
    enc = ys[2]
    a3.text(b["encoder_dram_energy_uj"] / 2, enc, "reads of weights\nfrom memory", ha="center", va="center",
            fontsize=S.FS_TINY, color="white", zorder=4, linespacing=1.1)
    a3.annotate("computation", (b["encoder_dram_energy_uj"] + 1.5, enc - 0.28), xytext=(-4, -10),
                textcoords="offset points", ha="center", va="top", fontsize=S.FS_TINY, color=S.BLUE,
                arrowprops=dict(arrowstyle="-", color=S.BLUE, linewidth=0.6, shrinkA=0, shrinkB=0))
    a3.set_yticks(ys)
    a3.set_yticklabels([n for _, n in LAYERS], color=S.INK, fontsize=S.FS_SMALL)
    a3.set_xlim(0, 84)
    a3.set_ylim(-0.6, len(LAYERS) - 0.4)
    a3.set_xlabel("Energy per inference (µJ)")
    a3.grid(axis="y", visible=False)
    a3.tick_params(axis="y", length=0)
    panel_label(a3, "(c)", -0.36)
    fig.subplots_adjust(left=0.075, right=0.985, top=0.895, bottom=0.20)
    return S.save(fig, NAME)
