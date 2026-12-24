# =============================================================================
# netlist_setup.tcl — load the synthesized netlist in Design Compiler
#
# Sourced by netlist_sdf.tcl and power_saif.tcl (dc_shell, CWD = hardware project).
# One corner only: typical, for the standard cells and the memory macros, so that
# delays and power come from one consistent set of libraries. The libraries come from
# flow_config.tcl of the hardware project (docs/hardware_interface.md).
#
# Environment:
#   TOP_MODULE     hd_top (default) | core
#   CLK_PERIOD_NS  clock period in ns (the Makefile reads it from tb_macros.svh)
# =============================================================================
set_host_options -max_cores 4

if {[info exists ::env(TOP_MODULE)] && $::env(TOP_MODULE) ne ""} {
    set top_module $::env(TOP_MODULE)
} else {
    set top_module hd_top
}
if {![info exists ::env(CLK_PERIOD_NS)] || $::env(CLK_PERIOD_NS) eq ""} {
    puts "NETLIST_ERROR: CLK_PERIOD_NS is not set"
    exit 1
}
set clk_period $::env(CLK_PERIOD_NS)

set fso_corner tt
set fso_synth_mode slow
# Evaluated, not sourced: the `source` of dc_shell continues after an error.
if {[catch {
    set fso_fh [open flow_config.tcl]
    set fso_config [read $fso_fh]
    close $fso_fh
    eval $fso_config
} fso_msg]} {
    puts "NETLIST_ERROR: flow_config.tcl: $fso_msg"
    exit 1
}
set search_path    [concat [list [pwd]] $fso_search_path]
set target_library [list ${fso_std_lib}.db]
set link_library   [concat "*" $target_library $fso_link_dbs]

read_verilog -netlist reports/synth_netlist.v
current_design $top_module
if {![link]} {
    puts "NETLIST_ERROR: the netlist does not link"
    exit 1
}
create_clock -period $clk_period -name clk [get_ports clk]
set_clock_uncertainty 0.1  [get_clocks clk]
set_clock_transition  0.05 [get_clocks clk]
