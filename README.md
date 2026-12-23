# Full-Stack Accelerator Optimization

[![CI](https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization/actions/workflows/ci.yml/badge.svg)](https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization/actions/workflows/ci.yml)

Judging one accelerator design takes a software model, a synthesis tool and a gate-level simulator. This project runs all three automatically from one set of parameters and returns accuracy, area, timing and power.

The test case is HDnn-PIM, a neural-network accelerator that classifies by comparing very long vectors (hyperdimensional computing, HD) and computes partly inside resistive memory (RRAM).

## At a glance

| Property | Value |
|---|---|
| Flow | PyTorch + CiMLoop (a model of in-memory computing), then Synopsys Design Compiler, then Synopsys VCS |
| Search space | Model, hardware size, clock frequency and synthesis options in one parameter set |
| Recorded runs | 36 runs of 20 different designs in TSMC 40 nm, 9.1 hours in total |
| Main result | 300 MHz meets timing with 0.9% more area than 200 MHz, but with zero slack |
| Tests | 8 flow tests with fake EDA tools and 1 unit test, run in CI |

```mermaid
flowchart TB
    subgraph client [Client]
        direction LR
        cfg["Parameters"] --> p1["Path 1<br/>PyTorch + CiMLoop"]
        p1 --> g1{"Accuracy<br/>high enough?"}
    end
    subgraph server [EDA server]
        direction LR
        gen["Generate Verilog header<br/>and scripts"] --> dc["Path 2<br/>Design Compiler"]
        dc --> g2{"Timing<br/>met?"}
        g2 -->|yes| vcs["Path 3<br/>VCS"]
    end
    client -->|"yes: JSON job"| server
    server -->|"JSON metrics"| out["Area, timing, power, cycles"]
```

## What I did

| Stage | Work | Where |
|---|---|---|
| Exploration | Compared ways to drive licensed tools from a remote client | [Design exploration](#design-exploration) |
| Architecture | Three evaluation steps, each run only if the previous one passes | `workspace/dse_framework/` |
| Design | Client, job server, Verilog header and script generator, report parsers | `workspace/`, `eda_server_scripts/` |
| Verification | Testbenches that generate their own input for the netlist, flow tests with fake tools | `fsl-hd/verilog/tb/`, `tests/` |
| Experiments | Swept clock frequency and synthesis options, sampled hardware sizes | `results/` |

## Design exploration

| Question | Options | Choice and reason |
|---|---|---|
| Where do the tools run? | Client or server | Server, because the tools are licensed only there |
| What comes back? | Full reports or parsed numbers | Parsed numbers, so no large report leaves the server |
| How does the client wait? | Open connection or polling | Polling, because Path 2 took 2 to 8 minutes per design |
| What drives the simulation? | Model data or pseudo-random data | Pseudo-random data generated on the server, so no test data is sent per job |
| How are synthesis options set? | Named profiles or separate flags | Separate flags, which gives more combinations to explore |
| What is synthesized? | Full chip or the HD core | The HD core, because it holds the tunable logic and synthesizes faster |

## Architecture

Each step runs only if the previous one passes, so a design that fails early skips the later tools.

1. **Path 1, software.** Trains and tests the model in PyTorch and estimates the RRAM with CiMLoop. A design below the accuracy limit stops here.
2. **Path 2, synthesis.** The server writes the parameters into a Verilog header and a synthesis script, and runs Design Compiler. A design that misses timing stops here.
3. **Path 3, gate-level simulation.** VCS simulates the synthesized netlist and reports the cycle count.

An average recorded run took 11 minutes for Path 1, 4 minutes for Path 2 and 32 seconds for Path 3. All 36 runs passed both checks, so the early stops were never used.

## Design

**Parameter translation** (`eda_server_scripts/json_to_svh.py`). Many parameter sets do not give valid hardware. The generator rejects them before synthesis, for example a vector length above the hardware limit of 8191.

**Job server** (`eda_server_scripts/eda_server.py`). One worker runs jobs in order, because there is one synthesis license. A failed tool run returns an error and never the previous design's numbers.

**Combined metrics** (`workspace/dse_framework/evaluators/path2_hardware.py`). The RRAM has no RTL. Its CiMLoop estimate is added to the synthesized logic.

The server protocol, all parameters and the formulas are in [docs/reference.md](docs/reference.md).

## Verification

| What is tested | How | Result | Command |
|---|---|---|---|
| Client-server flow | Fake Design Compiler and VCS, 20 recorded designs submitted | Pass | `python3 -m unittest discover -s tests` |
| Failure handling | Tool crash, timing violation, old reports, invalid or malicious parameters | Pass | same |
| Result table | Rebuilt from the recorded runs | Match | `python3 scripts/summarize_results.py` |

**Not covered:**
- The fake tools test the flow, not any synthesis result. The recorded results need Synopsys tools, the TSMC 40 nm library and accelerator RTL that is not in this repository.
- Path 1 was not re-run for this README.
- Power is Design Compiler's estimate. No power analysis with simulated activity was run.
- The simulated cycle count does not describe the hardware. About 2,060 of the 2,398 cycles are fixed waits in the testbench, so this README reports no latency or energy.
- The simulation uses pseudo-random data and does not check the computed answers.

## Results

All runs synthesize the HD core only. `results/summary.csv` lists all 20 designs. Its cycle, latency and energy columns do not describe the hardware (see [Verification](#verification)).

### Insights

1. **A faster clock costs margin more than area.** From 200 to 300 MHz, the area grows by only 0.9%, but the slack (unused time in the clock period) falls from 1.12 ns to zero. Only the 0.1 ns clock uncertainty in the constraints is then left for layout. Choose the clock by the slack to keep: 250 MHz still has 0.26 ns.
2. **Synthesis options need checking at the target clock.** Both option sets with clock gating used up 0.88 ns of slack at 200 MHz. An option set that passes at a slow clock may fail at a faster one.
3. **The software model was the bottleneck, not synthesis.** Path 1 took 71% of the total time. 16 of the 36 runs repeated an earlier design and gave identical results, so storing finished results would have saved 3.5 of the 9.1 hours.

The first two come from one design, with vector length (`hd_dim`) 2048 and inner dimension (`inner_dim`, which sets the encoder's weight memory size) 1024. Both tables below use this design. Inner dimension 1024 also gives [unexplained results](#limits-of-these-results), so both checks need repeating on another design.

### Clock frequency

Power grows in proportion to the clock, as expected from an estimate without simulated activity.

| Clock (MHz) | Slack (ns) | Area (µm²) | Dynamic power (mW) |
|---|---|---|---|
| 200 | 1.12 | 317,838 | 183.1 |
| 225 | 0.61 | 317,836 | 206.0 |
| 250 | 0.26 | 317,711 | 228.9 |
| 275 | 0.02 | 317,718 | 251.8 |
| 300 | 0.00 | 320,705 | 274.9 |

### Synthesis options at 200 MHz

Power rose by 4% with one clock-gating set and fell by 4% with the other. Several options changed at once, so no single option explains the difference.

| Options | Slack (ns) | Area (µm²) | Dynamic power (mW) |
|---|---|---|---|
| Baseline, low effort | 1.12 | 317,838 | 183.1 |
| High effort, retiming | 1.12 | 318,773 | 183.3 |
| Area options, medium effort | 1.12 | 317,838 | 183.1 |
| Clock gating and power options, medium effort | 0.24 | 316,191 | 190.0 |
| Clock gating, power options, retiming, high effort | 0.24 | 316,216 | 176.5 |

### Limits of these results

**Unexplained hardware-size results.** Inner dimension 1024 behaves differently from every other value tried. In a [separate sweep](workspace/experiment_log_analysis.csv) at vector length 4096, power is 27 mW at 1024 and 137 mW at 512, 2048, 4096 and 8192. The cause is unknown, so this README draws no conclusion about hardware size.

**Bayesian optimization.** The optimizer (Ax and BoTorch) is implemented in `workspace/run_exploration.py`. All results above come from fixed parameter lists, not from the optimizer.

**Corrections to the report.** The [project report](Full_Stack_Accelerator_Evaluation_on_HDnn_PIM.pdf) differs from the recorded data in several places, including its latency, energy and power claims. The [list of corrections](docs/reference.md#corrections-to-the-report) gives each one. This README uses the recorded data.

## Run it

The tests and the result table need Python 3 and `make`, with no other packages:

```bash
git clone https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization.git
cd Full-Stack-Accelerator-Optimization
python3 -m unittest discover -s tests -v
python3 scripts/summarize_results.py
```

The full flow also needs the submodules, the Timeloop/Accelergy Docker image and a server with the tools and RTL listed under [Verification](#verification):

```bash
git submodule update --init --recursive
docker compose up -d                      # with DOCKER_ARCH=amd64 or arm64
sh setup.sh                               # in the container, in workspace/
python3 eda_server_scripts/eda_server.py  # on the EDA server
python3 run_exploration.py --path2 --path3 --top-module hd_top --eda-host <address>
```

```
workspace/           client, optimizer and experiment scripts
eda_server_scripts/  job server, generator, report parsers
fsl-hd/              testbenches and headers for the accelerator
results/             recorded runs and summary table
tests/               flow tests and fake EDA tools
docs/, essay/        notes and report drafts (partly in Chinese)
```

## Credits

The software model comes from [HDnn-PIM-Opt](https://github.com/doctryucsd/HDnn-PIM-Opt) (MIT), and the RRAM estimate from CiMLoop, Timeloop and Accelergy. The accelerator RTL is not included. Papers are listed in [essay/references.bib](essay/references.bib).
