#!/bin/sh
# Exploration with synthesis and gate-level simulation of every design.
# EDA_HOST defaults to an SSH tunnel to the EDA server on this machine (see README.md).
exec python3 "$(dirname "$0")/run_exploration.py" --path3 --eda-host "${EDA_HOST:-127.0.0.1}" --eda-port "${EDA_PORT:-5000}" "$@"
