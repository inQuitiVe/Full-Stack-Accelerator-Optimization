"""F4. Area and energy per inference against the clock, for the reference and the sized configuration.

A design that misses timing has no energy: the flow does not simulate it. Its area is hollow.
"""
from lib import data as D
from lib import style as S
from lib.style import plt

NAME = "fig4_clock"
SERIES = [("Reference configuration", D.design, (100, 200, 250, 300, 350), S.BLUE),
          ("Sized for 10 classes", D.sized, (100, 200, 250, 300, 350, 400, 450), S.ORANGE)]


def make():
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(S.COL, 3.1), sharex=True, gridspec_kw=dict(hspace=0.16))
    for label, get, mhzs, color in SERIES:
        ds = [get(frequency=mhz * 1_000_000) for mhz in mhzs]
        met = [(m, d) for m, d in zip(mhzs, ds) if d["ok"]]
        a1.plot(mhzs, [d["area_um2"] / 1e6 for d in ds], color=color, linewidth=1.2, zorder=2)
        for m, d in zip(mhzs, ds):
            a1.plot([m], [d["area_um2"] / 1e6], linestyle="none", zorder=3, markersize=5, **S.marker_kw(color, hollow=not d["ok"]))
            if not d["ok"]:
                short = -d["slack_ns"]      # the report has two decimals: a violation below 0.005 ns reads 0.00
                a1.annotate("<0.01 ns" if short < 0.005 else f"{short:.2f} ns", (m, d["area_um2"] / 1e6), xytext=(0, 6),
                            textcoords="offset points", ha="center", va="bottom", fontsize=S.FS_TINY, color=S.INK2)
        a2.plot([m for m, _ in met], [d["energy_nj"] for _, d in met], zorder=3, linewidth=1.2, markersize=5, **S.marker_kw(color))
        a1.annotate(label, (mhzs[0], ds[0]["area_um2"] / 1e6), xytext=(0, 8), textcoords="offset points", ha="left",
                    va="bottom", fontsize=S.FS_SMALL, color=color)
    a1.set_ylim(0, 0.48)
    a1.set_ylabel("Area (mm²)")
    a2.set_ylim(0, 340)
    a2.set_ylabel("Energy per inference (nJ)")
    a2.set_xlabel("Clock frequency (MHz)")
    a2.set_xticks([100, 200, 300, 400])
    a2.set_xlim(80, 475)
    fig.align_ylabels()
    fig.subplots_adjust(left=0.13, right=0.98, top=0.985, bottom=0.115)
    return S.save(fig, NAME)
