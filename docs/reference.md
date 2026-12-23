# Reference

Details behind the [README](../README.md): server protocol, parameter mapping and testbench.

## Server protocol

Each message is one line of JSON over TCP. The client opens a new connection per message.

| Message | Content |
| :--- | :--- |
| Submit | `{"action": "submit", "job_id": 1, "params": {...}, "run_path3": false}` |
| Poll | `{"action": "status", "job_id": 1}` |
| Reply | `{"job_id": 1, "status": "...", "metrics": {...}, "reason": "..."}` |

`status` is one of `accepted`, `queued`, `running`, `success`, `error`, `timeout` or `timing_violated`. The server runs one job at a time. A job stops after 30 minutes per tool call.

`run_path3: true` simulates the netlist of the last synthesized design. The server rejects the job if its parameters differ from that design.

The protocol has no authentication, so the server listens on `127.0.0.1`. Reach it through an SSH tunnel:

```bash
ssh -N -L 5000:127.0.0.1:5000 <user>@<server>
```

| Variable | Used by | Meaning |
| :--- | :--- | :--- |
| `EDA_BIND`, `EDA_PORT` | server | Listening address and port (default `127.0.0.1`, `5000`) |
| `SNPSLMD_LICENSE_FILE` | server | Synopsys license server |
| `PATTERNET_DIR` | server | `patternet_update` checkout, if it is not next to `fsl-hd/` |

## Combining the results

The RRAM part has no RTL, so its numbers always come from CiMLoop. With `P` in mW and `T` in µs:

| Metric | Formula |
| :--- | :--- |
| Logic time, Path 2 | one clock period |
| Logic time, Path 3 | clock period × simulated cycles |
| Total time | `T = T_logic + T_RRAM` |
| Total energy (µJ) | `(P_dynamic + P_leakage) × T / 1000 + E_RRAM` |
| Total area | `A_logic + A_RRAM` |

## Synthesis options

`json_to_svh.py` writes these options into the synthesis script.

### Effort Flags

| YAML Parameter | Allowed Values | DC Effect |
| :--- | :--- | :--- |
| `syn_map_effort` | `low`, `medium`, `high` | `set_app_var compile_map_effort <value>` |
| `syn_opt_effort` | `low`, `medium`, `high` | `set_app_var compile_opt_effort <value>` |

### Granular Strategy Flags

Each flag is independent; TCL commands are composed in `_build_synth_strategy_block()` inside `json_to_svh.py`:

| YAML Parameter | DC Effect when `"true"` |
| :--- | :--- |
| `enable_clock_gating` | `set_clock_gating_style` + `insert_clock_gating` |
| `max_area_ignore_tns` | `set_max_area 0 -ignore_tns` (else `set_max_area 0`) |
| `enable_retime` | `-retime` in `compile_ultra` |
| `compile_timing_high_effort` | `-timing_high_effort_script` |
| `compile_area_high_effort` | `-area_high_effort_script` |
| `compile_ultra_gate_clock` | `-gate_clock` |
| `compile_exact_map` | `-exact_map` |
| `compile_no_autoungroup` | `-no_autoungroup` |
| `compile_clock_gating_through_hierarchy` | `set compile_clock_gating_through_hierarchy true` |
| `enable_leakage_optimization` | `set_leakage_optimization true` |
| `enable_dynamic_optimization` | `set_dynamic_optimization true` |
| `enable_enhanced_resource_sharing` | `set compile_enhanced_resource_sharing true` |
| `dp_smartgen_strategy` | `none` \| `timing` \| `area` → `set_dp_smartgen_options -optimization_strategy <value>` |

**Synth Mode × Top Module Matrix:**

| | `top_module=core` | `top_module=hd_top` |
| :--- | :--- | :--- |
| `synth_mode=slow` | Full RTL + PatterNet; tb_core_timing | HD core only; tb_hd_top_timing |
| `synth_mode=fast` | PatterNet black-box; tb_core_timing | HD core only; tb_hd_top_timing |

## Parameters to hardware

| Software Parameter | Hardware Macro (`config_macros.svh`) | Mathematical Conversion |
| :--- | :--- | :--- |
| `reram_size` | `` `RRAM_ROW_ADDR_WIDTH `` | `ceil(log2(reram_size))` |
| `hd_dim` | `` `HV_LENGTH `` | Direct, at most 8191 (the distance counter has 13 bits) |
| `inner_dim` | `` `INNER_DIM `` / `` `WEIGHT_MEM_ADDR_WIDTH `` | `ceil(log2(inner_dim / 32))` for the address width |
| `cnn_x_dim_1` × `cnn_y_dim_1` | `` `CNN1_INPUTS_NUM `` | Product |
| `cnn_x_dim_2` × `cnn_y_dim_2` | `` `CNN2_INPUTS_NUM `` | Product |
| `encoder_x_dim` × `encoder_y_dim` | `` `ENC_INPUTS_NUM `` | Product |
| `hd_dim` / (`encoder_x_dim` × `encoder_y_dim`) | `` `HV_SEG_WIDTH `` | Integer division. The width must be at least 20, divide 256, and be at most 64 |
| `frequency` | DC TCL `create_clock -period` | `1e9 / frequency` (ns) |

The encoder weight memory has `inner_dim / 32` rows:

| `inner_dim` | Rows | `WEIGHT_MEM_ADDR_WIDTH` |
| :--- | :--- | :--- |
| 1024 | 32 | 5 |
| 2048 | 64 | 6 |
| 4096 | 128 | 7 |

The testbench loads `rows × 256 / HV_SEG_WIDTH` weight words.

### HAM_SEG Config Word Format (Testbench → RTL)

| Testbench | Config Address | Format | num_class-1 | num_feat_seg-1 |
| :--- | :--- | :--- | :--- | :--- |
| tb_core_timing | inp_buf[0] | 64-bit | bits [19:13] (7 bits) | bits [12:9] (4 bits) |
| tb_hd_top_timing | inp_buf[64] | 16-bit | bits [15:12] (4 bits) | bits [11:8] (4 bits) |

Both formats support 10 classes (MNIST/CIFAR-10). See [hardware_modification_report.md](hardware_modification_report.md) for RTL handoff.

## Testbench

The testbenches generate pseudo-random stimulus with linear-feedback shift registers (LFSRs). They count cycles differently:

- `tb_core_timing` counts from `ENC_PRELOAD` to the result in the output FIFO.
- `tb_hd_top_timing` counts every cycle after reset. This includes 2,060 fixed wait cycles, which give each instruction time to finish.

All recorded runs used `tb_hd_top_timing`. Their cycle counts, and the latency and energy computed from them, do not describe the speed of the hardware.

| Phase | Instruction | Data | Purpose |
| :--- | :--- | :--- | :--- |
| Pre-setup | STORE_BUF | Encoding weights | inp_buf[1..N_WEIGHT_WORDS] |
| Pre-setup | STORE_BUF | Class HVs | data_buf[0..N_CLASS_WORDS-1] |
| Per-inference | STORE_BUF | Input features | inp_buf[0..N_FEAT_WORDS-1] |
| Compute | ENC_PRELOAD | — | inp_buf → encoder RF |
| Compute | ENC_SEG | — | Encode features → HV segments |
| Compute | STORE_BUF | HAM config | inp_buf[0] or inp_buf[64] |
| Compute | HAM_SEG | — | Hamming distance search |
| Compute | PRED | — | Output prediction to oFIFO |

## Recorded runs

The 36 runs in `results/dse_merged_p1p2p3.json` came from an earlier version of the experiment lists. The current `run_merged_experiments.py` generates 11 runs.

## Corrections to the report

| Report | Recorded data |
| :--- | :--- |
| Latency of 7.99 µs at 300 MHz, 33% lower than at 200 MHz | Most of the 2,398 cycles are fixed waits in the testbench |
| Rising cycle counts, 2,398 to 2,650, confirm the fidelity of the simulation | Not shown: 2,060 cycles in each run are fixed waits |
| Energy of about 2,195 µJ | About 2.2 µJ: the values are in nJ, not µJ |
| Power from simulated activity (abstract) | Design Compiler's estimate, as the report's own limitations section says |
| Minimum power of 176.5 mW | The lowest of the synthesis-option runs. The lowest of all runs is 27.1 mW, which is unexplained |
| Table V, experiment 3: 180.0 mW | 190.0 mW |
| Table VI, inner dimensions 2048 and 4096: 183.1 mW | 170.9 mW |
| Path 1, 2 and 3 take 30, 360 and 400 s | 645, 235 and 32 s on average |

## Other notes

The other notes in `docs/` were written during development. Where they mention PrimeTime PX or hex files, they describe steps that the current flow does not run.
