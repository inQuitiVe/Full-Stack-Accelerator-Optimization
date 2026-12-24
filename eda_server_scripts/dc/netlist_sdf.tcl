# =============================================================================
# netlist_sdf.tcl — cell and macro delays of the synthesized netlist (SDF)
#
# The gate-level simulation needs them: the standard-cell and memory models have
# no delay of their own, and without delays a memory samples its inputs in the
# same time step in which the flip-flops driving them change.
#
# Run by `make sim` in the hardware project.
# Output: reports/gate_sim_typ.sdf (typical corner, no wire delays)
# =============================================================================
source [file dirname [info script]]/netlist_setup.tcl

# Ideal clock network. The netlist has no clock tree and the synthesis timed the
# clock as ideal: every register sees the same edge. A clock-gating cell in the
# clock path (enable_clock_gating, compile_ultra_gate_clock) has a cell delay of
# its own, so in the simulation a gated register would be clocked later than the
# ungated registers that feed it and capture their new value instead of the old
# one (seen with enable_clock_gating: wrong query hypervector, prediction word 0).
# The delay through every cell on the clock network is therefore written as 0,
# which is what the synthesis assumed. A netlist without clock gating has no such
# cell and its SDF is unchanged.
set fso_ck_pins [all_fanout -clock_tree -flat]
set fso_ck_cells 0
foreach_in_collection fso_out [filter_collection $fso_ck_pins "pin_direction==out"] {
    set fso_cell_ins [get_pins -of_objects [get_cells -of_objects $fso_out] -filter "pin_direction==in"]
    foreach_in_collection fso_in [remove_from_collection -intersect $fso_cell_ins $fso_ck_pins] {
        set_annotated_delay -cell -from $fso_in -to $fso_out 0
    }
    incr fso_ck_cells
}
puts "NETLIST_SDF_INFO: clock_network_cells_with_zero_delay=$fso_ck_cells"

write_sdf -version 2.1 reports/gate_sim_typ.sdf
puts "NETLIST_SDF_DONE"
exit
