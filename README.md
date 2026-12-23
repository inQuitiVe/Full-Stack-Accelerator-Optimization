# Full-Stack Accelerator Optimization

[![CI](https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization/actions/workflows/ci.yml/badge.svg)](https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization/actions/workflows/ci.yml)

An automated flow that takes one set of accelerator parameters through software simulation, logic synthesis and gate-level simulation, and returns accuracy, area, timing and power. The test case is HDnn-PIM, a neural-network accelerator that computes inside resistive memory (RRAM).

## At a glance

| Property | Value |
|---|---|
| Flow | PyTorch + CiMLoop, then Synopsys Design Compiler, then Synopsys VCS |
| Search space | Model, hardware size, clock frequency and synthesis options in one parameter set |
| Recorded runs | 36 runs of 20 different designs in TSMC 40 nm, 9.1 hours in total |
| Main result | 200 to 300 MHz: 33% lower latency, 50% higher power, same energy per run |
| Tests | 9 flow tests with fake EDA tools, run in CI |

```mermaid
flowchart TB
    subgraph client [Client]
        direction LR
        cfg["Parameters"] --> p1["Path 1<br/>PyTorch + CiMLoop"]
        p1 --> g1{"Accuracy<br/>high enough?"}
    end
    subgraph server [EDA server]
        direction LR
        gen["Generate macros<br/>and scripts"] --> dc["Path 2<br/>Design Compiler"]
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
| Design | Client, job server, macro and script generator, report parsers | `workspace/`, `eda_server_scripts/` |
| Verification | LFSR-driven testbenches for the netlist, flow tests with fake tools | `fsl-hd/verilog/tb/`, `tests/` |
| Experiments | Swept hardware size, clock frequency and synthesis options | `results/` |

## Design exploration

| Question | Options | Choice and reason |
|---|---|---|
| Where do the tools run? | Client or server | Server, because the tools are licensed only there |
| What comes back? | Full reports or parsed numbers | Parsed numbers, so no large report leaves the server |
| How does the client wait? | Open connection or polling | Polling, because Path 2 took 2 to 8 minutes per design |
| What drives the simulation? | Model data or pseudo-random data | Pseudo-random data from an LFSR on the server, so no test data is sent per job |
| How are synthesis options set? | Named profiles or separate flags | Separate flags, which gives more combinations to explore |
| What is synthesized? | Full chip or the hyperdimensional (HD) core | The HD core, because the parameters change only this part |

## Architecture

The cheapest check runs first, so a poor design should cost as little as possible.

1. **Path 1, software.** Trains and tests the model in PyTorch and estimates the RRAM with CiMLoop. A design below the accuracy limit stops here.
2. **Path 2, synthesis.** The server writes the parameters into a Verilog header and a synthesis script, and runs Design Compiler. A design that misses timing stops here.
3. **Path 3, gate-level simulation.** VCS simulates the synthesized netlist and reports the cycle count.

An average recorded run took 11 minutes for Path 1, 4 minutes for Path 2 and 32 seconds for Path 3. All 36 runs passed both checks.

## Design

**Parameter translation** (`eda_server_scripts/json_to_svh.py`). Many parameter sets do not give valid hardware. The generator rejects them before synthesis, for example when the vector length overflows the distance counter.

**Job server** (`eda_server_scripts/eda_server.py`). One worker runs jobs in order, because there is one synthesis license. A failed tool run returns an error and never the previous design's numbers.

**Combined metrics** (`workspace/dse_framework/evaluators/path2_hardware.py`). The RRAM has no RTL. Its CiMLoop estimate is added to the measured logic.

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
- The simulation measures cycles with pseudo-random data, not trained weights. It does not check the computed answers, and its latency is not the full inference time.

## Results

All runs synthesize the HD core only. `results/summary.csv` holds all 20 designs.

**Clock frequency.** A faster clock shortens each run, and power rises in proportion. The energy per run stays the same, so 300 MHz costs power but not energy.

| Clock (MHz) | Latency (µs) | Dynamic power (mW) | Energy (µJ) | Area (µm²) | Slack (ns) |
|---|---|---|---|---|---|
| 200 | 11.99 | 183.1 | 2.196 | 317,838 | 1.12 |
| 225 | 10.65 | 206.0 | 2.193 | 317,836 | 0.61 |
| 250 | 9.59 | 228.9 | 2.195 | 317,711 | 0.26 |
| 275 | 8.73 | 251.8 | 2.198 | 317,718 | 0.02 |
| 300 | 7.99 | 274.9 | 2.195 | 320,705 | 0.00 |

**Synthesis options.** At 200 MHz, the options change power by a few percent. The clock-gating and power options raised power at medium effort, and lowered it together with retiming and high effort.

| Options | Dynamic power (mW) | Area (µm²) | Slack (ns) |
|---|---|---|---|
| Baseline, low effort | 183.1 | 317,838 | 1.12 |
| High effort, retiming | 183.3 | 318,773 | 1.12 |
| Area options, medium effort | 183.1 | 317,838 | 1.12 |
| Clock gating and power options, medium effort | 190.0 | 316,191 | 0.24 |
| Clock gating, power options, retiming, high effort | 176.5 | 316,216 | 0.24 |

**Open questions in the data.** Doubling the vector length to 4096 gives 24% more area but only 27 mW. An inner dimension of 2048 or 4096 gives 32% less area than 1024. The cause of both is unknown, so this README draws no conclusion from them.

**Bayesian optimization.** The optimizer (Ax and BoTorch) is implemented in `workspace/run_exploration.py`. All results above come from fixed parameter lists, not from the optimizer.

**Corrections to the report.** The [project report](Full_Stack_Accelerator_Evaluation_on_HDnn_PIM.pdf) differs from the recorded data in three places. This README uses the recorded data.
- Its energy values are 1000 times too large (nJ labeled as µJ).
- Its abstract describes power from simulated activity, but the runs used Design Compiler's estimate.
- Its minimum power of 176.5 mW is the lowest of the synthesis-option runs, not of all runs.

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
