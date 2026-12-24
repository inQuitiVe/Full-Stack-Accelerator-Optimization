#!/bin/sh
# Path 1 environment setup. Run it once inside the Timeloop/Accelergy container:
#     cd /home/workspace && sh setup.sh
#
# The submodule sources must already be on disk. Fetch them on the host, from the repository root,
# before starting the container (the container only mounts workspace/, so git cannot fetch them here):
#     git submodule update --init
#     git -C workspace/HDnn-PIM-Opt submodule update --init
#     git -C workspace/accelergy-timeloop-infrastructure submodule update --init src/accelergy src/timeloopfe
set -e
cd "$(dirname "$0")"

INFRA=accelergy-timeloop-infrastructure

# Fetch the two Accelergy/Timeloop sources if they are missing and git can reach the repository
# (true on the host, false in a container that only mounts workspace/).
if [ ! -f "$INFRA/src/accelergy/setup.py" ] || [ ! -f "$INFRA/src/timeloopfe/setup.py" ]; then
    (cd "$INFRA" && git submodule sync && git submodule update --init src/accelergy src/timeloopfe) || true
fi

missing=""
for f in \
    "$INFRA/src/accelergy/setup.py" \
    "$INFRA/src/timeloopfe/setup.py" \
    HDnn-PIM-Opt/sim/evaluator/evaluator.py \
    HDnn-PIM-Opt/cimloop/workspace/cimloop_ppa.py \
    HDnn-PIM-Opt/timeloop/workspace/tutorial_exercises/timeloop_ppa/timeloop_ppa.py \
    HDnn-PIM-Opt/pytorx/python/torx/module/layer.py \
    HDnn-PIM-Opt/neurosim/Inference_pytorch/modules/__init__.py
do
    [ -f "$f" ] || missing="$missing\n  $f"
done
if [ -n "$missing" ]; then
    printf "setup.sh: submodule files are missing:%b\n" "$missing"
    echo "On the host, in the repository root, run the three 'git submodule' commands listed at the top of this file, then run setup.sh again."
    exit 1
fi

pip install hydra-core
pip install botorch
pip install "ax-platform==0.3.5"
pip install rich
pip install "./$INFRA/src/accelergy"
pip install "./$INFRA/src/timeloopfe"
pip install pytorch-metric-learning
pip install pymoo
# Last, so that no later install replaces it: the image ships numpy 2.x, the flow needs 1.26.
pip install "numpy==1.26.4"

# Create the Accelergy config with a single process, then repair it if needed (see the script).
python3 fix_accelergy_config.py
echo "setup.sh: done"
