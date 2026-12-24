# Reference

Details behind the [README](../README.md): parameters, server protocol, result records, synthesis, simulation, and the corrections to the first report. What the hardware project on the server must provide is in [hardware_interface.md](hardware_interface.md).

## Parameters

### HD core

| Parameter | Build macro | Values | What it sets |
| :--- | :--- | :--- | :--- |
| `encoder_x_dim` | `ENC_INPUTS_NUM` | 2, 4, 8 | Inputs of each adder tree |
| `encoder_y_dim` | `ENC_OUTPUTS_NUM` | 8, 16, 32 | Adder trees |
| `hd_dim` | `HV_LENGTH` | Multiple of 64 up to 8,128 | Longest hypervector in bits. Sets the width of the distance counters |
| `num_classes` | `CLASS_SLOTS`, `CLASS_MEM_WORDS` | 2 to 128 | Classes of the task. The smallest slot count and class memory that fit are chosen |
| `class_slots` | `CLASS_SLOTS` | 16, 32, 64, 128 | Classes compared in one pass, set directly |
| `class_mem_words` | `CLASS_MEM_WORDS` | 256, 512, 1024, 4096 | Class memory in 64-bit words, set directly |
| `enable_training` | `TRAIN_ENABLE` | `true`, `false` | On-chip training unit |
| `num_features` | | Up to 64 per 64 bits of `hd_dim` | Features of the simulated inference. Does not change the netlist |
| `frequency` | | Hz | Clock of the synthesis and of the simulation |

`hd_dim`, `encoder_x_dim`, `encoder_y_dim` and `frequency` are required. The others default to the reference configuration: 8 inputs, 32 trees, 4,096 bits, 128 slots, 4,096 words, with training. These are the sizes that the original RTL had built in.

Builds of the same `hd_dim` compute the same hypervector from the same features and weights. The reference configuration has slots for 128 classes; its class memory holds 64 classes of 4,096 bits or 128 of 2,048 bits. The length used in one run is an instruction operand, so a core built for 4,096 bits also runs 1,024.

Every 64 bits of the hypervector encode one segment of 8, 16, 32 or 64 features. `num_features` selects the shortest segments that cover the input: 512 features are 64 segments of 8 at 4,096 bits, and 16 segments of 32 at 1,024 bits. Comparing hypervector lengths without it would compare inputs of different size. By default a segment has 8 features. A value outside the table is refused with the reason before a tool starts.

### Software model only

These parameters have no counterpart in the HD core. The server lists them in `params_without_rtl_effect` and ignores them.

| Parameter | Meaning |
| :--- | :--- |
| `out_channels_*`, `kernel_size_*`, `stride_*`, `padding_*`, `dilation_*` | The two CNN layers |
| `cnn_x_dim_*`, `cnn_y_dim_*` | Array sizes of the CNN layers in Timeloop |
| `reram_size` | Rows of an RRAM array |
| `inner_dim` | Hidden width of a classifier that exists only while the CNN is trained |

The software model uses `hd_dim`, `encoder_x_dim`, `encoder_y_dim` and `frequency` as well. It reads `frequency` for the CNN and the RRAM only (see [Software model](#software-model)).

## Server protocol

Each message is one line of JSON over TCP. The client opens a new connection per message.

| Message | Content |
| :--- | :--- |
| Submit | `{"action": "submit", "params": {...}, "run_path3": true}` → the server answers with a `job_id` |
| Poll | `{"action": "status", "job_id": 1}` |
| Reply | `{"job_id": 1, "status": "...", "metrics": {...}, "reason": "...", "provenance": {...}}` |

`status` is `queued`, `running`, `success`, `error`, `timeout` or `timing_violated`. The server runs one job at a time, from synthesis to power, so jobs of several clients cannot mix. `run_path3: false` stops after synthesis. Stopping the server also stops the tool it is running.

A job ends without a usable number in these cases. `timing_violated` keeps the synthesis metrics.

| Stage | Reason |
| :--- | :--- |
| Translation | A parameter is missing, unknown to its list of values, or contradicts another one |
| Synthesis | A cell does not link; the tool prints an error; a requested option is not accepted; a report is missing, older than the job, or for another clock |
| Timing | The worst slack is negative |
| Simulation | The testbench does not report `PASS`; the cycle parts do not add up; the simulated clock is not the synthesized one |

The protocol has no authentication, so the server listens on `127.0.0.1`. Reach it through an SSH tunnel:

```bash
ssh -N -L 5000:127.0.0.1:5000 <user>@<server>
```

### Environment variables

| Variable | Used by | Meaning |
| :--- | :--- | :--- |
| `FSO_HW_DIR` | server | The hardware project (default `fsl-hd/` next to `eda_server_scripts/`) |
| `EDA_BIND`, `EDA_PORT` | server | Listening address and port (default `127.0.0.1`, `5000`) |
| `EDA_TOOL_TIMEOUT` | server | Limit of one tool run in seconds (default 7200) |
| `SYNTH_CORNER` | synthesis | Library corner: `ss` (default), `tt` or `ff` |
| `DC_MAX_CORES` | synthesis | Threads of one Design Compiler run (default 1). Four threads shortened the job of the reference configuration only from 678 to 598 s |
| `DC_ALIB_PATH` | synthesis | Folder of the library analysis, to share it between runs |
| `FSO_GEN_DIR` | generator | Folder for the generated files |
| `SNPSLMD_LICENSE_FILE` | tools | Synopsys license server |
| `EDA_HOST` | client | Default of `--eda-host` |
| `FSO_GIT_COMMIT` | client | Commit to record when the client runs outside a git checkout |

## Result records

`run_experiments.py` writes `{"meta": {...}, "results": [...]}` with one record per design. `schema_version` is 3. `--resume` continues such a file, and refuses it if its results were made with other paths or, for Path 1, another seed or other settings of the software model.

| Field | Content |
| :--- | :--- |
| `params`, `sets`, `paths` | The design, the experiment sets that contain it, the paths that ran |
| `status`, `reason` | `success`, `path1_error`, `below_accuracy_threshold` or `hardware_failed` |
| `software` | Path 1: `accuracy`, `energy_uj`, `timing_us`, `area_mm2`, and the clock used (at least 200 MHz). Describes the full system |
| `hardware.metrics` | Paths 2 and 3: `area_mm2`, `timing_us`, `energy_uj`. Describes the HD core. A value that was not measured is empty, with the reason in `hardware.reasons` |
| `hardware.server` | Every number the server returned |
| `provenance` | Commit, seed, training settings and versions of the client; digests of the parameters, generated files, scripts, RTL and netlist, tool versions and log counts of the server |

`software` and `hardware` describe two different systems and are never added.

The main server metrics, with the unit in the name:

| Group | Keys |
| :--- | :--- |
| Area | `area_um2`, `area_logic_um2`, `area_macro_blackbox_um2`, `num_cells`, `num_macros_blackboxes` |
| Timing | `timing_slack_ns` (worst path group), `timing_met`, `clock_period_ns` |
| Cycles | `execution_cycles` (one inference), and its parts `cycles_load_features`, `cycles_search`, `cycles_predict`, `cycles_readout` |
| Check | `tb_result`, `predicted_label`, `predicted_margin`, `num_classes`, `hv_bits` |
| Power | `sim_dynamic_power_mw`, `sim_leakage_power_mw` (simulated activity, typical corner), `energy_per_inference_nj`; `dynamic_power_mw`, `leakage_power_mw` (estimate of synthesis without activity, synthesis corner) |

`scripts/summarize_results.py --input <records.json> --output <table.csv>` turns records into a table. Without arguments it rebuilds `results/summary.csv` from the March 2026 records.

## Synthesis

`eda_server_scripts/dc/synth_template.tcl` is the only synthesis script. The generator copies it to `dc/synth_dse.tcl` and fills in the clock, the top module and the options. It rebuilds its work library in every run, uses one corner, and reads the memory wrappers, so that the area includes the memory macros.

**Constraints.** One clock with 0.1 ns uncertainty. Input and output delays are 30% of the period. There is no wire load and no clock tree, and hold is not fixed. The controller of the HD core holds addresses and operation codes in latches. The paths into these latches and to the memory pins behind them have no maximum-delay constraint, so the reported slack does not cover them; the gate-level simulation does. `synth_summary` counts them in `unconstrained_endpoints` and `n_latches`.

| Exit code of `dc_shell` | Meaning |
| :--- | :--- |
| 0 | All checks passed |
| 2 | The link check failed, or an option was rejected |
| 3 | A command failed or the tool issued an error message |

### Synthesis options

The table gives the change of the logic area for one option at a time, against a run with all options off, at the slow corner and 200 MHz (`results/march_2026/synthesis_switches.csv`). The runs used the March 2026 copy of the reference configuration and are synthesis results without simulation. All options are off by default.

| Parameter | Written as | Logic area | Note |
| :--- | :--- | :--- | :--- |
| `enable_clock_gating` | `insert_clock_gating` | +0.04% | 739 clock gates |
| `compile_ultra_gate_clock` | `compile_ultra -gate_clock` | -0.71% | 196 clock gates |
| `compile_clock_gating_through_hierarchy` | Tcl variable of the same name | -0.69% | Together with `compile_ultra_gate_clock` |
| `compile_no_autoungroup` | `compile_ultra -no_autoungroup` | +6.44% | Keeps the hierarchy |
| `dp_smartgen_strategy` = `timing` | `set_dp_smartgen_options -optimize_for speed` | +1.33% | |
| `dp_smartgen_strategy` = `area` | `set_dp_smartgen_options -optimize_for area` | -0.004% | |
| `compile_exact_map` | `compile_ultra -exact_map` | -1.10% | |
| `enable_retime` | `compile_ultra -retime` | +0.24% | |
| `syn_opt_effort` = `medium` | `optimize_netlist -area` | -0.17% | |
| `syn_opt_effort` = `high` | `compile_ultra -incremental`, `optimize_netlist -area` | -0.40% | |
| `enable_enhanced_resource_sharing` | `set compile_enhanced_resource_sharing true` | 0.00% | Changes power by +0.18% |
| `syn_map_effort`, `compile_timing_high_effort`, `compile_area_high_effort`, `enable_leakage_optimization`, `enable_dynamic_optimization`, `max_area_ignore_tns` | | None | Design Compiler L-2016.03-SP1 gives the same netlist. The reply lists them in `params_not_applied` |

## Gate-level simulation

`make sim` simulates the netlist with the vendor models of the cells and memory macros. A gate-level run needs four things to give a result, and the Makefile provides each:

1. Delays. Design Compiler writes the typical-corner delays of the netlist and VCS annotates them. Without delays the memories lose writes. Cells on the clock network get zero delay, because the clock is ideal.
2. A start value for the registers, which have no reset pin (`gate_sim_setup.py`).
3. No start value inside the memory models, which would corrupt their data.
4. Start contents for the memory macros, because unwritten words read X.

Timing checks are off, because a netlist without clock tree and wires would not show the violations of a chip.

**Cycles.** `execution_cycles` counts from the first accepted feature word to the prediction word. With *W* = `hd_dim`/64, *x* = `encoder_x_dim`, *y* = `encoder_y_dim` and *s* features per segment, one inference with ten classes takes

> 15 + *W* [3.5 + 32/*y* · *c* + (*s*/8 − 1)(1.25 + 8/*x* · 32/*y*)] cycles, rounded up, with *c* = 23, 25 and 32 for *x* = 8, 4 and 2.

It holds for *s* up to 32. `report/lib/numbers.py` checks it against every simulated design.

**Power.** The testbench records the switching activity of that inference. Design Compiler reads it and reports the power at the typical corner, whatever corner the synthesis used. The job fails if less than 99% of the nets or pins have this activity, because the tool would fill the rest with its default. Energy per inference is (dynamic + leakage power) × cycles × clock period. It contains neither clock tree and wires nor the loading of weights and class vectors.

### By hand

On the server, in `eda_server_scripts/`, with the parameters of a job in `job.json`:

```bash
python3 json_to_svh.py < job.json
make synth TOP_MODULE=hd_top      # SYNTH_CORNER=tt for the typical corner
make sim TOP_MODULE=hd_top        # ends with TB_RESULT: PASS or FAIL
```

| Variable of `make sim` | Values | Default |
| :--- | :--- | :--- |
| `ACTIVITY` | `saif`, `vcd`, `none` | `saif` |
| `INIT_VALUE` | Register start value: `0`, `1`, `"random <seed>"` | `0` |
| `INIT_MEM` | Memory start contents: `zero`, `random` | `zero` |
| `SIM_EXTRA` | Extra VCS arguments | empty |

## Software model

Path 1 uses the submodule `workspace/HDnn-PIM-Opt` unchanged. It trains and tests the network, and estimates a system with CNN layers and an RRAM class search. Three inputs dominate its energy, latency and area:

| Input | Effect | Size at the 2,048-bit base design |
| :--- | :--- | :--- |
| The system description fixes 4,096 RRAM macros | Area counts macros the design does not use | `corr_area_mm2` in `results/software_model/ppa_sweep.csv` counts those in use |
| The clock period is set under one variable name and read under another | The logic runs at 1 ns whatever `frequency` says | `corr_delay_us` in the same file uses the design clock |
| Weights are read from external memory in every inference | These reads are most of the energy | The columns by layer in the same file |

Its encoder is one dense random matrix, while the HD core encodes segment by segment with shared weights. `results/software_model/encoder_accuracy.csv` compares the accuracy of both.

## Exploration

`python3 run_exploration.py [--path2 | --path3]` lets Ax choose the designs, within `conf/params_prop/cimloop.yaml`. The first `num_trials` designs are quasi-random (Sobol), the rest come from qNEHVI. The objectives are accuracy from Path 1, and energy, latency and area from one system: the software model, or with `--path3` the HD core. A failed trial is marked as failed and its design is not proposed again. Every trial is written to the result file as soon as it ends.

## Corrections

The [first report](../essay/Full_Stack_Accelerator_Evaluation_on_HDnn_PIM.pdf) and the first README were written from the records of March 2026, before the flow checked its runs. The table lists the statements that changed. Files are relative to `results/`.

| Statement | Finding | Evidence |
| :--- | :--- | :--- |
| Hypervector length, encoder size and inner dimension were swept in hardware | They were mapped to bus and address widths of the RTL. 15 of the 20 recorded designs have cells that do not link, and `inner_dim` has no counterpart in the HD core | `march_2026/netlist_class.csv`, `march_2026/link_grid.csv` |
| Base design: 317,838 µm² and 183.1 mW | The netlist is incomplete. 161.4 of the 183.1 mW are one clock net that drives cells without a model | `march_2026/netlist_class.csv` |
| Cycle counts of 2,398 to 2,650 from gate-level simulation | They came from an RTL simulation, 2,060 of them are fixed waits, and no prediction was read | `march_2026/recorded_test_cycles.csv` |
| Power from simulated activity | The recorded values copy the estimate of synthesis, which assumes default activity | `dse_merged_p1p2p3.json` |
| Energy of about 2,195 µJ | The unit is nJ, and the value rests on the cycle counts above | `dse_merged_p1p2p3.json` |
| Synthesis effort and option sets change area and power | The effort settings were rejected by the tool, and the option sets ran on the incomplete base design | `march_2026/synthesis_switches.csv` |
| Pareto front from Bayesian optimization | The optimizer never left its random start. The plotted front is a clock sweep of one design | `dse_merged_p1p2p3.json` |
| Accuracy differs between designs | The spread between seeds is as large as the spread between designs | `software_model/seed_variance.csv` |
| Path 1 area of 427.8 mm² and delay of 186 µs | See [Software model](#software-model) | `software_model/ppa_sweep.csv` |
| The three paths refine one estimate | They describe two systems: the full HDnn-PIM model, and the HD core | |
