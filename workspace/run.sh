# EDA_HOST defaults to an SSH tunnel to the EDA server on this machine (see README.md)
python3 run_exploration.py \
  --path2 --path3 \
  --top-module hd_top \
  --eda-host "${EDA_HOST:-127.0.0.1}" \
  --eda-port 5000