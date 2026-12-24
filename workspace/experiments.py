"""
experiments.py — the experiment sets of run_experiments.py.

A design is BASE plus the parameters it changes. docs/reference.md explains the parameters.
Every build of the HD core computes the same hypervectors, so accuracy depends on hd_dim and
on the CNN, not on the encoder size.
"""

BASE = {
    # HD core: the reference configuration, the sizes that the original RTL had built in
    "hd_dim": 4096, "encoder_x_dim": 8, "encoder_y_dim": 32,
    # input of the simulated inference: 64 segments of 8 features at 4096 bits, fewer and longer ones below
    "num_features": 512,
    # synthesis
    "frequency": 200_000_000, "top_module": "hd_top", "synth_mode": "fast", "enable_clock_gating": "false",
    # software model only (Path 1)
    "reram_size": 128,
    "out_channels_1": 8, "kernel_size_1": 5, "stride_1": 2, "padding_1": 0, "dilation_1": 1,
    "out_channels_2": 16, "kernel_size_2": 3, "stride_2": 1, "padding_2": 0, "dilation_2": 1,
    "cnn_x_dim_1": 16, "cnn_y_dim_1": 16, "cnn_x_dim_2": 8, "cnn_y_dim_2": 8,
    "inner_dim": 1024,
}

# Sized for a 10-class task, inference only: 16 class slots, the smallest class memory that fits.
SIZED = {"num_classes": 10, "enable_training": "false"}

# {name: (what the set shows, [changes to BASE])}
SETS = {
    "reference": ("the reference configuration, BASE itself", [{}]),
    "capacity": ("remove what a 10-class task does not use, one thing at a time, then all of it", [
        {},
        {"enable_training": "false"},
        {"class_slots": 64},
        {"class_slots": 32},
        {"class_slots": 16},
        {"class_mem_words": 1024},
        SIZED,
    ]),
    "length": ("a shorter hypervector, alone and with the class memory that 16 classes of it need", [
        {},
        {"hd_dim": 2048},
        {"hd_dim": 2048, "class_mem_words": 512},
        {"hd_dim": 1024, "class_mem_words": 256},
    ]),
    "encoder": ("inputs per adder tree and number of trees, everything else as in the reference", [
        {"encoder_x_dim": x, "encoder_y_dim": y} for x, y in
        ((8, 32), (8, 16), (8, 8), (4, 32), (4, 16), (4, 8), (2, 32), (2, 8))
    ]),
    "length_encoder": ("hypervector length against encoder size, sized for the task", [
        {**SIZED, "hd_dim": bits, "encoder_x_dim": x, "encoder_y_dim": y}
        for bits in (4096, 2048, 1024) for x, y in ((8, 32), (8, 16), (8, 8), (4, 8))
    ]),
    "frequency": ("clock frequency of the reference and of the sized configuration", [
        *({"frequency": mhz * 1_000_000} for mhz in (100, 200, 250, 300, 350)),
        *({**SIZED, "frequency": mhz * 1_000_000} for mhz in (100, 200, 250, 300, 350, 400, 450)),
    ]),
    "clock_gating": ("clock gating on the reference and on two sized configurations", [
        {**size, "enable_clock_gating": gating}
        for size in ({}, SIZED, {**SIZED, "hd_dim": 2048}) for gating in ("false", "true")
    ]),
}
