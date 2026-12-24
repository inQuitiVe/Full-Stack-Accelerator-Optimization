# =============================================================================
# power_saif.tcl — power of the netlist with the simulated switching activity
#
# Run by `make power` (and by `make sim` when the testbench wrote a SAIF):
#   dc_shell -f power_saif.tcl in the hardware project
#
# Input:  reports/synth_netlist.v, reports/activity.saif (inference window only,
#         written by the testbench compiled with +define+TB_SAIF)
# Output: reports/report_power_saif.rpt        total and per power group
#         reports/report_power_saif_hier.rpt   per block
#         reports/report_saif.rpt              share of nets and pins with activity
#                                              from the simulation
#
# Covered: standard cells and the memory macros of the netlist, typical corner.
# Not covered: clock tree and wires (netlist before place and route), and
# anything outside the netlist.
# =============================================================================
source [file dirname [info script]]/netlist_setup.tcl

if {![info exists ::env(SIM_TOP)] || $::env(SIM_TOP) eq ""} {
    puts "POWER_ERROR: SIM_TOP (name of the testbench) is not set"
    exit 1
}
set dut_path "$::env(SIM_TOP)/dut"
if {![file exists reports/activity.saif]} {
    puts "POWER_ERROR: reports/activity.saif not found"
    exit 1
}
reset_switching_activity
read_saif -input reports/activity.saif -instance_name $dut_path -verbose > reports/read_saif.log
report_saif -hier > reports/report_saif.rpt
report_power -nosplit > reports/report_power_saif.rpt
report_power -hierarchy -levels 1 -nosplit > reports/report_power_saif_hier.rpt
puts "POWER_SAIF_DONE"
exit
