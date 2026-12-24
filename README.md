# Full-Stack Accelerator Optimization

[![CI](https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization/actions/workflows/ci.yml/badge.svg)](https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization/actions/workflows/ci.yml)

**Why it is needed.** An accelerator core is usually written for one size, and a task rarely needs all of it. HDnn-PIM classifies by comparing long binary vectors (hyperdimensional computing, HD), and its HD core has distance counters for 128 classes (class slots) and a training unit. For a 10-class task that only runs inference, 47% of the area and 45% of the energy buy nothing. Finding this out takes measured numbers for many builds, from tools that report an area even when half of the circuit did not link.

**What I contributed.** A parameterized HD core in which builds of the same vector length compute the same vectors, and a flow that takes one parameter set to accuracy, area, timing, cycles and power. The flow returns an area only if the netlist links, and cycles, power and energy only if it also meets timing and predicts the right class in gate-level simulation. With it I measured 41 builds, from 0.086 to 0.393 mm² and from 50 to 848 nJ per inference.

![Area and energy of the HD core when one capacity is reduced](report/figures/fig2_sizing.png)

## At a glance

| HD core, 200 MHz | Reference (32 adder trees of 8 inputs, 4,096 bits, 128 class slots, training) | Sized for 10 classes, inference only | Also 1,024 bits, 8 trees of 4 inputs |
|---|---|---|---|
| Area | 0.393 mm² | 0.208 mm² | 0.086 mm² |
| Energy per inference | 281 nJ | 155 nJ | 79 nJ |
| Cycles per inference | 1,711 | 1,711 | 2,115 |
| What it costs | | Nothing for this task | About 1 point of MNIST accuracy |

Design Compiler L-2016.03-SP1 and VCS L-2016.06, TSMC 40 nm ULP, before layout. Area at the slow corner (0.99 V, 125 °C), power at the typical corner (1.1 V, 25 °C) from the switching activity of one simulated inference of 512 features.

This repository holds the client and the server scripts. RTL, testbenches and library files are unpublished and stay on the lab server.

```mermaid
flowchart TB
    subgraph client [Client]
        direction LR
        cfg["One parameter set"] --> p1["Path 1<br/>PyTorch + CiMLoop"]
        p1 --> g1{"Accuracy<br/>high enough?"}
    end
    subgraph server [EDA server]
        direction LR
        gen["Header and<br/>synthesis script"] --> dc["Path 2<br/>Design Compiler"]
        dc --> g2{"Linked, and<br/>timing met?"}
        g2 -->|yes| vcs["Path 3<br/>VCS, then power<br/>from its activity"]
        vcs --> g3{"Prediction<br/>correct?"}
    end
    client -->|"yes: JSON job"| server
    server -->|"JSON reply"| out["Area, slack, cycles, power"]
```

## What I did

| Stage | Work | Where |
|---|---|---|
| Architecture | One parameter set, three evaluation stages, each run only if the previous one passes | `workspace/dse_framework/` |
| RTL | Six build parameters in the HD core, which had been written for one size | On the lab server, [parameter table](docs/reference.md#parameters) |
| Flow | Job server, header and script generator, one synthesis script, report parsers | `eda_server_scripts/` |
| Verification | Bit-exact check of the parameterized core, self-checking gate-level simulation, unit tests with fake tools | [Verification](#verification), `tests/` |
| Experiments | 41 builds, encoder accuracy, seed study | [`results/`](results/README.md) |
| Audit | Traced the first campaign to its logs and replaced its numbers | [Corrections](docs/reference.md#corrections) |

## Design exploration

| Question | Options | Choice and reason |
|---|---|---|
| What may a build change? | The encoding function, or only the hardware that computes it | Only the hardware. Accuracy then depends on the vector length alone, and a smaller build needs no retraining |
| How are the paths combined? | One total, or separate results | Separate. Path 1 models the full system with a search in resistive memory (RRAM), Paths 2 and 3 measure the HD core with its own search. A sum would count the search twice |
| What if a check fails? | Report with a warning, or no number | The reason, and no cycles, power or energy |
| How does the server know the hardware? | File names in the scripts, or a description beside the hardware | A description: [two files](docs/hardware_interface.md) in the hardware project |

## Architecture

1. **Path 1, software model.** Trains and tests the network in PyTorch. CiMLoop and Timeloop estimate the full system.
2. **Path 2, synthesis.** The server writes the parameters into a header and a synthesis script and runs Design Compiler.
3. **Path 3, gate-level simulation.** VCS runs one inference on the netlist with its delays and checks the prediction. Design Compiler computes power from the activity of that inference.

The client is `workspace/run_experiments.py` for a fixed list of designs and `workspace/run_exploration.py` for Bayesian optimization. The server is `eda_server_scripts/eda_server.py`. It runs one job at a time and returns numbers with digests of the parameters, scripts and netlist. No design file or report leaves the server.

## Verification

| What is tested | How | Result |
|---|---|---|
| Parameterized core | RTL simulation of every encoder size and capacity against an independent model of the encoder | All 2,494 words of 54 runs match ([data](results/rtl_verification.csv)). The reference build matches the original RTL bit by bit and cycle by cycle. For segments longer than 8 features the original drops the sign in a scaling step, which the parameterized core corrects |
| Reference build | Synthesis and gate-level simulation next to the original RTL | 392,938 against 393,087 µm², 280.9 against 281.5 nJ, same cycles |
| Every reported build | Gate-level simulation checks the predicted class and its distance margin, the gap to the second-nearest class | 38 pass. 3 miss timing and are not simulated |
| Cycle count | One [formula](docs/reference.md) for all builds | Within one cycle of the simulation of every reported build |
| Client to server | Three jobs over the network with the real tools: an illegal one, the reference, the smallest build | Refused with the reason, and two results equal to those of the same jobs run on the server directly |
| Flow code | 133 unit tests with fake Design Compiler and VCS | Pass (`python3 -m unittest discover -s tests`) |

**Not covered.** The numbers are before layout: no clock tree, no wires, hold not fixed. Without clock gating, slack leaves out 122 to 199 endpoints at and behind the latches of the controller, which the original RTL has as well. Power is for one stimulus with ten classes. The chip-level top with the CNN front end was not evaluated. The Bayesian optimizer was tested with a stand-in evaluator, and no result here comes from it.

## Results

1. **Unused capacity is the first thing to remove.** Going from 128 to 16 class slots saves 23% of the area and 30% of the energy. The training unit is idle during inference and still takes 15% of the energy.
2. **Fewer adder trees save area and cost energy.** In the sized core, 8 trees of 4 inputs instead of 32 trees of 8 save 33% of the area, and one inference takes 1.5× the energy, because everything else is clocked for longer. Narrower trees alone save both: in the reference, 32 trees of 4 inputs save 9% of the area and 4% of the energy for 7% more cycles.
3. **A short vector saves everything at once.** In the sized core, from 4,096 to 1,024 bits: 68% less energy, 68% fewer cycles, 26% less area. The accuracy on MNIST, measured with 400 features and the same segment lengths (3,200 and 832 bits), falls from 89.5% to 88.2%.
4. **Clock gating needs simulated activity to be judged.** It saves 18% of the energy in the reference and 12% in the sized core. The estimate without simulation says 42% and 14%.
5. **Software and hardware encode differently.** On the same MNIST features the encoder of the core is 1.6 to 2.0 points less accurate than the software model, if negative features are clipped to zero.

![Area and energy against latency for three vector lengths and four encoder sizes](report/figures/fig3_length_encoder.png)

The [report](report/report.pdf) has the method, the remaining figures and the clock sweep. [results/README.md](results/README.md) lists the data files.

## Run it

```bash
git clone https://github.com/inQuitiVe/Full-Stack-Accelerator-Optimization.git
cd Full-Stack-Accelerator-Optimization
python3 -m unittest discover -s tests          # needs only Python 3 and make
python3 report/build.py                        # needs matplotlib, numpy, tectonic

# Path 1: submodules on the host, then the container
git submodule update --init
git -C workspace/HDnn-PIM-Opt submodule update --init
git -C workspace/accelergy-timeloop-infrastructure submodule update --init src/accelergy src/timeloopfe
DOCKER_ARCH=arm64 docker compose up -d         # or amd64
sh setup.sh                                    # in the container, in workspace/
python3 run_experiments.py --set reference --paths 1

# Paths 2 and 3: on a server with the Synopsys tools and a hardware project
FSO_HW_DIR=<hardware project> python3 eda_server_scripts/eda_server.py
# on the client, through an SSH tunnel to port 5000
python3 workspace/run_experiments.py --list
python3 workspace/run_experiments.py --set capacity --paths 3
```

```
workspace/           client: experiment list, evaluators, optimizer
eda_server_scripts/  server: job server, generator, synthesis script, parsers
results/             data behind every number
report/              source and build of the report
docs/                reference, hardware interface
tests/               unit tests and fake EDA tools
essay/               first draft of the report (March 2026)
```

## Credits

The software model comes from [HDnn-PIM-Opt](https://github.com/doctryucsd/HDnn-PIM-Opt) (MIT), and its estimates from CiMLoop, Timeloop and Accelergy. The original HD core is lab RTL and is not included. Papers are listed in [essay/references.bib](essay/references.bib).
