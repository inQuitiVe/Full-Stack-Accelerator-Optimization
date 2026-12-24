# Results

Every number of the [README](../README.md) and the [report](../report/report.pdf) comes from this folder. All hardware numbers describe the HD core before layout, with an ideal clock and no wire load.

| File | Rows | Content |
| :--- | :--- | :--- |
| `design_space.json` | 41 | **Main result.** One record per design of `workspace/experiments.py`: synthesis, gate-level simulation and power of one inference. Format in [docs/reference.md](../docs/reference.md#result-records) |
| `design_space.csv` | 41 | The same as a table |
| `design_space_blocks.csv` | | Area, macro area and power by block. `record` is the position in `design_space.json` |
| `rtl_verification.csv` | 59 | RTL simulations: words of the hypervector compared with an independent model of the encoder, cycles, verdict. The original RTL is compared without the shift that long segments need |
| `original_rtl.csv` | 4 | The original RTL, which is written for one size, in the same flow |
| `software_model/` | | Path 1: accuracy, and the cost model of the full system |
| `march_2026/`, `dse_merged_p1p2p3.json`, `summary.csv` | | The first campaign, kept as evidence for the [corrections](../docs/reference.md#corrections). Not results, except `synthesis_switches.csv` |

Tools: Design Compiler L-2016.03-SP1 and VCS L-2016.06 with a TSMC 40 nm ULP library. Area and slack are at the slow corner (0.99 V, 125 °C), power at the typical corner (1.1 V, 25 °C).

**How the 41 designs ran.** Each ran as one job in its own folder, with the job function of `eda_server.py`, several at a time. The job server runs the same function one job after another. Two designs also went through the job server from a client, with results identical to the same jobs run on the server directly (area, slack, cycles, power).

## `software_model/`

| File | Rows | Content |
| :--- | :--- | :--- |
| `encoder_accuracy.csv` | 60 | MNIST accuracy of the software encoder and of the HD core's encoder on the same CNN features, five seeds. `hardware_clipped`: negative features become 0. `hardware_shifted`: the range is shifted to positive values |
| `seed_variance.csv` | 8 | Accuracy over five seeds for six designs, and for two other training settings of the base design |
| `epoch_grid.csv` | 26 | Accuracy of the base design over training settings, one seed |
| `ppa_sweep.csv` | 68 | Energy, delay and area of the software model: the recorded designs (`rec_*`), one change at a time (`sw_*`), a factorial (`fac_*`). `corr_area_mm2` counts only the RRAM macros in use, `corr_delay_us` uses the design clock |
| `ppa_model_experiments.csv` | 15 | The base design with one input of the model changed (`env`), in a patched copy of the submodule |
| `ppa_recorded_vs_reproduced.csv` | 14 | Recorded against reproduced values |

## `march_2026/`

The March 2026 campaign mapped `hd_dim` and `inner_dim` to bus and address widths of the RTL. 15 of its 20 designs have cells that do not link, so their area and power are not results. Its cycle counts come from an RTL simulation that read no prediction, and its `energy_uj` field is in nJ. `summary.csv` therefore marks every row `legacy: unverified netlist`.

| File | Rows | Content |
| :--- | :--- | :--- |
| `netlist_class.csv` | 20 | Whether the netlist of each recorded design was complete |
| `link_grid.csv` | | Which width combinations link |
| `reproduction.csv` | | The March flow run again on the March files, next to the recorded values |
| `recorded_test_cycles.csv` | 6 | The recorded test run again: cycles by phase, output words |
| `synthesis_switches.csv` | 25 | One synthesis option at a time on the March copy of the original RTL, with all sizes as written. Repeated for this study, and used in the report |
