# =============================================================================
# synth_template.tcl — Design Compiler synthesis template
#
# json_to_svh.py copies this file to dc/synth_dse.tcl and fills the placeholders:
#   CLOCK_PERIOD_PLACEHOLDER        clock period in ns, from the `frequency` parameter
#   TOP_MODULE_PLACEHOLDER          synthesis top, from `top_module`
#   SYNTH_MODE_PLACEHOLDER          "fast" or "slow", from `synth_mode`
#   the SYNTH_DSE_OPTIONS line      syn_map_effort / syn_opt_effort (see section 4)
#   the SYNTH_PROFILE line          strategy block built from the synthesis flags
#
# dc_shell runs with the hardware project as working directory; relative paths below
# are relative to it. This script names no RTL file, cell library or memory macro:
# they come from flow_config.tcl of the hardware project (docs/hardware_interface.md).
#
# What this script guarantees before it reports a number:
#   - the WORK library is rebuilt from scratch in every run;
#   - analyze, elaborate and link report no error, and every reference resolves
#     except the black boxes the hardware project allows (exit code 2 otherwise);
#   - every command of the strategy block is accepted (exit code 2 otherwise), no
#     command after the link stage stops the script, and the tool has issued no
#     error message by the end of the run (exit code 3 otherwise);
#   - the area includes the memory macros (logic and macro area are reported separately);
#   - target library, link library and operating conditions use one corner
#     (SYNTH_CORNER: ss by default, tt, ff).
# Results: reports/synth_status.txt (STATUS=OK | STATUS=FAILED ...),
#   reports/synth_summary.txt (key=value), link_check.rpt, check_design_*.rpt,
#   report_area.rpt, report_area_hier.rpt, report_reference.rpt, report_timing.rpt
#   (single worst path), report_timing_groups.rpt, report_qor.rpt, report_power.rpt
#   (vectorless), report_constraint.rpt, synth_netlist.v / .ddc / .sdf / .sdc.
#
# Optional environment variables: SYNTH_CORNER, DC_MAX_CORES, DC_ALIB_PATH,
#   SYNTH_STOP_AFTER_LINK=1 (stop after the link check).
# =============================================================================

# ── 0. Fail-fast wrapper ─────────────────────────────────────────────────────
# `dc_shell -f` continues after a failed command, so a design that did not link
# used to reach the report stage and return numbers. This script therefore runs
# itself once inside `catch`. Exit code 0 means every check passed; the checks
# below end the run with exit code 2 (reason in reports/synth_status.txt); a
# failing command after the link stage, or a Tcl error, ends it with exit code 3.
if {![info exists ::fso_in_wrapper]} {
    set ::fso_in_wrapper 1
    set fso_rc [catch {source -echo -verbose [info script]} fso_msg]
    puts "FSO-FATAL: synthesis script stopped before its own exit (Tcl status $fso_rc): $fso_msg"
    catch {
        file mkdir reports
        set fso_fh [open reports/synth_status.txt w]
        puts $fso_fh "STATUS=FAILED tcl_error (a command failed; the last \"Error:\" lines of the log name it)"
        puts $fso_fh $fso_msg
        close $fso_fh
    }
    exit 3
}

set fso_t0 [clock seconds]
file mkdir reports
file delete -force reports/synth_status.txt reports/synth_summary.txt

proc fso_env {name default} {
    if {[info exists ::env($name)] && $::env($name) ne ""} { return $::env($name) }
    return $default
}

# Stop the run: first line of reports/synth_status.txt is machine-readable.
proc fso_fail {code reason {details ""}} {
    puts "FSO-FATAL: $reason"
    if {$details ne ""} { puts $details }
    set fh [open reports/synth_status.txt w]
    puts $fh "STATUS=FAILED $reason"
    if {$details ne ""} { puts $fh $details }
    close $fh
    exit $code
}

# Some commands print an "Error:" message and still return normally, so the script
# is not stopped by them. The tool counts every error message it issues: a count
# above zero ends the run with exit code 3.
proc fso_error_count {} {
    if {[catch {get_message_info -error_count} n]} { return 0 }
    return $n
}
proc fso_check_errors {stage} {
    set n [fso_error_count]
    if {$n > 0} {
        fso_fail 3 "the tool issued $n error message(s) $stage; see the \"Error:\" lines of the log"
    }
}

# Return {error_lines unresolved_reference_names} found in the text of a DC command.
proc fso_scan {text} {
    set errs {}
    set unres {}
    foreach line [split $text "\n"] {
        if {[regexp {^Error:} $line]} { lappend errs $line }
        if {[regexp {Unable to resolve reference '([^']+)'} $line -> ref]} {
            if {[lsearch -exact $unres $ref] < 0} { lappend unres $ref }
        }
    }
    return [list $errs $unres]
}

proc fso_write {path text} {
    set fh [open $path w]
    puts $fh $text
    close $fh
}

# ── 1. Environment / library setup ───────────────────────────────────────────
set fso_max_cores [fso_env DC_MAX_CORES 12]
set_host_options -max_cores $fso_max_cores

# Injected at runtime by json_to_svh.py
set top_module TOP_MODULE_PLACEHOLDER
set fso_synth_mode SYNTH_MODE_PLACEHOLDER

# ONE corner for target library, link library and operating conditions: the slow
# corner by default, because setup is signed off there.
set fso_corner [fso_env SYNTH_CORNER ss]

# The hardware project describes itself. For $top_module, $fso_synth_mode and
# $fso_corner its flow_config.tcl sets
#   fso_std_lib fso_opcond    standard-cell library and operating condition of the corner
#   fso_link_dbs              libraries of the memory macros
#   fso_search_path           folders of the libraries, headers and RTL
#   fso_hdr_files             headers, analyzed before the RTL in the same command, so that
#                             every file sees the generated build macros
#   fso_rtl_files             RTL files
#   fso_allowed_black_boxes   references that may stay unresolved; any other stops the run
# It is evaluated, not sourced: the `source` of dc_shell continues after an error.
if {[catch {open flow_config.tcl} fso_fh]} { fso_fail 2 "the hardware project has no flow_config.tcl" }
set fso_config [read $fso_fh]
close $fso_fh
if {[catch $fso_config fso_msg]} { fso_fail 2 "flow_config.tcl: $fso_msg" }
foreach fso_v {fso_std_lib fso_opcond fso_link_dbs fso_search_path fso_hdr_files fso_rtl_files fso_allowed_black_boxes} {
    if {![info exists $fso_v]} { fso_fail 2 "flow_config.tcl does not set $fso_v" }
}
set search_path $fso_search_path

set target_library    [list ${fso_std_lib}.db]
set synthetic_library [list dw_foundation.sldb]
set link_library      [concat "*" $target_library $fso_link_dbs $synthetic_library]
set symbol_library {}
set wire_load_mode enclosed
set timing_use_enhanced_capacitance_modeling true
if {[fso_env DC_ALIB_PATH ""] ne ""} { set_app_var alib_library_analysis_path [fso_env DC_ALIB_PATH ""] }

# ── 2. Read sources ──────────────────────────────────────────────────────────
# Start from an empty WORK library. A WORK library left by an earlier run supplies
# designs this run never analyzed, and the result then depends on the run before it.
file delete -force reports/dc_work
file mkdir reports/dc_work
define_design_lib WORK -path reports/dc_work

redirect -variable fso_analyze_log { set fso_analyze_ok [analyze -format sverilog -lib WORK [concat $fso_hdr_files $fso_rtl_files]] }
puts $fso_analyze_log

# ── Elaborate and link, then refuse to continue on any error ─────────────────
redirect -variable fso_elab_log { set fso_elab_ok [elaborate $top_module -lib WORK] }
puts $fso_elab_log
if {$fso_elab_ok != 0} { current_design $top_module }
redirect -variable fso_link_log { set fso_link_ok [link] }
puts $fso_link_log

set fso_scan_analyze [fso_scan $fso_analyze_log]
set fso_scan_elab    [fso_scan $fso_elab_log]
set fso_scan_link    [fso_scan $fso_link_log]
set fso_errors [concat [lindex $fso_scan_analyze 0] [lindex $fso_scan_elab 0] [lindex $fso_scan_link 0]]
set fso_unresolved {}
foreach fso_ref [concat [lindex $fso_scan_elab 1] [lindex $fso_scan_link 1]] {
    if {[lsearch -exact $fso_unresolved $fso_ref] < 0} { lappend fso_unresolved $fso_ref }
}
set fso_unexpected {}
foreach fso_ref $fso_unresolved {
    if {[lsearch -exact $fso_allowed_black_boxes $fso_ref] < 0} { lappend fso_unexpected $fso_ref }
}
set fso_n_latch_warn [regexp -all {\(ELAB-974\)} $fso_elab_log]

set fso_link_rpt "analyze_status=$fso_analyze_ok\nelaborate_status=$fso_elab_ok\nlink_status=$fso_link_ok\n"
append fso_link_rpt "error_lines=[llength $fso_errors]\n"
append fso_link_rpt "unresolved_references=[join $fso_unresolved ,]\n"
append fso_link_rpt "allowed_black_boxes=[join $fso_allowed_black_boxes ,]\n"
append fso_link_rpt "unexpected_unresolved=[join $fso_unexpected ,]\n"
append fso_link_rpt "latch_warnings_ELAB974=$fso_n_latch_warn\n"
append fso_link_rpt "--- error lines (analyze, elaborate, link) ---\n[join $fso_errors \n]"
fso_write reports/link_check.rpt $fso_link_rpt

if {$fso_analyze_ok == 0 || $fso_elab_ok == 0 || [llength $fso_errors] > 0 || [llength $fso_unexpected] > 0} {
    fso_fail 2 "design did not elaborate and link cleanly: [llength $fso_errors] error line(s), unresolved not in the allowed list: {[join $fso_unexpected ,]}" $fso_link_rpt
}
if {$fso_link_ok == 0 && [llength $fso_unresolved] == 0} {
    fso_fail 2 "link returned 0 without naming an unresolved reference" $fso_link_rpt
}
puts "FSO-INFO: elaborate and link are clean (allowed black boxes: {[join $fso_allowed_black_boxes ,]})"

redirect reports/check_design_pre.rpt { set fso_check_pre [check_design] }
check_design -summary
puts "FSO-INFO: check_design before compile returned $fso_check_pre (full text in reports/check_design_pre.rpt)"

# SYNTH_STOP_AFTER_LINK=1: only test whether a parameter set elaborates and links.
if {[fso_env SYNTH_STOP_AFTER_LINK 0] ne "0"} {
    fso_check_errors "up to the link check"
    fso_write reports/synth_status.txt "STATUS=OK link_only"
    exit 0
}

# From here on a failing command stops the script instead of being skipped
# (the wrapper then exits with code 3).
set_app_var sh_continue_on_error false

# ── 3. Timing constraints ────────────────────────────────────────────────────
set_operating_conditions $fso_opcond -library $fso_std_lib

# Clock period is patched at runtime from the `frequency` parameter (Hz → ns).
create_clock -period CLOCK_PERIOD_PLACEHOLDER -name clk [get_ports clk]
set fso_clock_period CLOCK_PERIOD_PLACEHOLDER
set_clock_uncertainty 0.1  [get_clocks clk]
set_clock_transition  0.05 [get_clocks clk]

# Input/output delays: 30% of the clock period on every data port.
set fso_data_inputs [remove_from_collection [all_inputs] [get_ports clk]]
set_input_delay  [expr {$fso_clock_period * 0.3}] -clock clk $fso_data_inputs
set_output_delay [expr {$fso_clock_period * 0.3}] -clock clk [all_outputs]

# Hold is not fixed here: clocks are ideal before clock-tree synthesis, compile_ultra
# does not act on set_fix_hold, and a separate `compile -only_hold_time` pass removed
# the violations but grew the area by 40%. The summary reports the hold totals.

# ── 4. Synthesis strategy ────────────────────────────────────────────────────
# The generator sets two plain variables here. compile_ultra has no effort options:
#   syn_map_effort  has no effect (compile_ultra always maps at high effort)
#   syn_opt_effort  low: nothing more; medium: optimize_netlist -area after compile_ultra;
#                   high: compile_ultra -incremental, then optimize_netlist -area
fso_check_errors "before the synthesis strategy"
# SYNTH_DSE_OPTIONS_PLACEHOLDER
puts "FSO-INFO: syn_opt_effort=$syn_opt_effort (syn_map_effort=$syn_map_effort has no effect)"

# The strategy block built from the synthesis flags replaces the comment line inside
# the braces; it ends with compile_ultra. Its output is kept: if one of its commands
# fails (for example an option this DC version does not know), the block stops there
# and the run ends with exit code 2 and the error lines in the status file. Options
# that this version accepts and ignores (OPT-1341, OPT-1342) go to the summary.
set fso_strategy_log ""
set fso_strategy_rc [catch {
redirect -tee -variable fso_strategy_log {
# SYNTH_PROFILE_PLACEHOLDER
}
} fso_strategy_msg]
set fso_strategy_errors [list]
set fso_ignored_options [list]
foreach fso_line [split $fso_strategy_log "\n"] {
    if {[regexp {^Error:} $fso_line]} { lappend fso_strategy_errors $fso_line }
    if {[regexp {^Warning: The (\S+) option is ignored} $fso_line -> fso_opt]} { lappend fso_ignored_options $fso_opt }
}
if {$fso_strategy_rc != 0 || [llength $fso_strategy_errors] > 0} {
    fso_fail 2 "the synthesis strategy block failed ([llength $fso_strategy_errors] error line(s)); the requested options were not applied" \
        [join [concat $fso_strategy_errors [list $fso_strategy_msg]] "\n"]
}

set fso_unmapped [get_cells -quiet -hierarchical -filter "is_unmapped == true"]
if {[sizeof_collection $fso_unmapped] > 0} {
    fso_fail 2 "compile left [sizeof_collection $fso_unmapped] unmapped cell(s)"
}

# Extra optimization passes selected by syn_opt_effort.
switch -- $syn_opt_effort {
    high   { compile_ultra -incremental ; optimize_netlist -area }
    medium { optimize_netlist -area }
    default { }
}

# ── 5. Reports ───────────────────────────────────────────────────────────────
change_names -rules verilog -hierarchy

redirect reports/check_design_post.rpt { set fso_check_post [check_design] }
redirect -variable fso_ct_txt { check_timing }
fso_write reports/check_timing.rpt $fso_ct_txt

redirect -variable fso_area_txt { report_area -nosplit }
fso_write reports/report_area.rpt $fso_area_txt
report_area -hierarchy -nosplit        > reports/report_area_hier.rpt
report_reference -hierarchy -nosplit   > reports/report_reference.rpt

# report_timing.rpt holds the single worst setup path of the design (all path groups).
report_timing -delay_type max -max_paths 1 -sort_by slack -nosplit > reports/report_timing.rpt
# Worst setup paths per path group, then by path type.
report_timing -delay_type max -max_paths 3 -nosplit  > reports/report_timing_groups.rpt
echo "\n##### register to register #####"            >> reports/report_timing_groups.rpt
report_timing -delay_type max -max_paths 1 -nosplit -from [all_registers -clock_pins] -to [all_registers -data_pins] >> reports/report_timing_groups.rpt
echo "\n##### input port to register #####"          >> reports/report_timing_groups.rpt
report_timing -delay_type max -max_paths 1 -nosplit -from $fso_data_inputs -to [all_registers -data_pins] >> reports/report_timing_groups.rpt
echo "\n##### register to output port #####"         >> reports/report_timing_groups.rpt
report_timing -delay_type max -max_paths 1 -nosplit -from [all_registers -clock_pins] -to [all_outputs] >> reports/report_timing_groups.rpt

redirect -variable fso_qor_txt { report_qor -nosplit }
fso_write reports/report_qor.rpt $fso_qor_txt

# Power is vectorless: no SAIF/VCD is read, DC propagates its default activity
# (power_default_toggle_rate x clock rate on inputs, static probability 0.5).
redirect -variable fso_power_txt { report_power -nosplit }
fso_write reports/report_power.rpt $fso_power_txt
report_power -hierarchy -levels 2 -nosplit > reports/report_power_hier.rpt
report_constraint -all_violators -nosplit  > reports/report_constraint.rpt
report_clock_gating -nosplit               > reports/report_clock_gating.rpt

# ── Machine-readable summary ─────────────────────────────────────────────────
proc fso_field {text pattern} {
    if {[regexp $pattern $text -> v]} { return $v }
    return ""
}
set fso_area_total [fso_field $fso_area_txt {Total cell area:\s+([0-9.]+)}]
set fso_area_macro [fso_field $fso_area_txt {Macro/Black Box area:\s+([0-9.]+)}]
set fso_area_comb  [fso_field $fso_area_txt {Combinational area:\s+([0-9.]+)}]
set fso_area_seq   [fso_field $fso_area_txt {Noncombinational area:\s+([0-9.]+)}]
set fso_n_macro    [fso_field $fso_area_txt {Number of macros/black boxes:\s+([0-9]+)}]
set fso_area_logic ""
if {$fso_area_total ne "" && $fso_area_macro ne ""} { set fso_area_logic [expr {$fso_area_total - $fso_area_macro}] }
set fso_has_unknown_bbox [regexp {\(RPT-8\)} $fso_area_txt]

# Worst slack, total negative slack and violating paths over all path groups.
set fso_wns ""
set fso_tns 0.0
set fso_nvp 0
set fso_group_lines {}
set fso_grp ""
foreach fso_line [split $fso_qor_txt "\n"] {
    if {[regexp {Timing Path Group '([^']+)'} $fso_line -> fso_grp]} { continue }
    if {$fso_grp eq ""} { continue }
    if {[regexp {Levels of Logic:\s+([-0-9.]+)} $fso_line -> fso_lv]} { set fso_levels($fso_grp) $fso_lv }
    if {[regexp {Critical Path Slack:\s+([-0-9.]+)} $fso_line -> fso_s]} {
        set fso_slack($fso_grp) $fso_s
        if {$fso_wns eq "" || $fso_s < $fso_wns} { set fso_wns $fso_s }
    }
    if {[regexp {Total Negative Slack:\s+([-0-9.]+)} $fso_line -> fso_t]} { set fso_tns [expr {$fso_tns + $fso_t}] }
    if {[regexp {No\. of Violating Paths:\s+([-0-9.]+)} $fso_line -> fso_n]} { set fso_nvp [expr {$fso_nvp + int($fso_n)}] }
}
foreach fso_grp [array names fso_slack] {
    lappend fso_group_lines "group.$fso_grp.slack_ns=$fso_slack($fso_grp)"
    if {[info exists fso_levels($fso_grp)]} { lappend fso_group_lines "group.$fso_grp.levels=$fso_levels($fso_grp)" }
}

# Hold and design-rule totals from the same report (hold is not fixed, see section 3).
set fso_hold_wns  [fso_field $fso_qor_txt {Design \(Hold\)\s+WNS:\s+([-0-9.]+)}]
set fso_hold_nvp  [fso_field $fso_qor_txt {Design \(Hold\)\s+WNS:\s+[-0-9.]+\s+TNS:\s+[-0-9.]+\s+Number of Violating Paths:\s+([0-9]+)}]
set fso_drc_nets  [fso_field $fso_qor_txt {Nets With Violations:\s+([0-9]+)}]

# Endpoints that check_timing lists as not constrained for maximum delay: no slack
# is computed for them, so they are outside the WNS/TNS above.
set fso_n_unconstrained 0
set fso_in_list 0
foreach fso_line [split $fso_ct_txt "\n"] {
    if {[regexp {^End point} $fso_line]} { set fso_in_list 1; continue }
    if {!$fso_in_list} { continue }
    if {[regexp {^-+$} $fso_line]} { continue }
    if {[string trim $fso_line] eq ""} { set fso_in_list 0; continue }
    incr fso_n_unconstrained
}

# Start and end of the worst setup path.
set fso_crit_start ""
set fso_crit_end ""
set fso_crit_group ""
set fso_crit_slack ""
foreach_in_collection fso_p [get_timing_paths -delay_type max -max_paths 1] {
    set fso_s [get_attribute $fso_p slack]
    if {$fso_crit_slack eq "" || $fso_s < $fso_crit_slack} {
        set fso_crit_slack $fso_s
        set fso_crit_start [get_object_name [get_attribute $fso_p startpoint]]
        set fso_crit_end   [get_object_name [get_attribute $fso_p endpoint]]
        set fso_crit_group [get_object_name [get_attribute $fso_p path_group]]
    }
}

set fso_sum {}
lappend fso_sum "status=OK"
lappend fso_sum "top_module=$top_module"
lappend fso_sum "synth_mode=$fso_synth_mode"
lappend fso_sum "corner=$fso_corner"
lappend fso_sum "operating_condition=$fso_opcond"
lappend fso_sum "target_library=$fso_std_lib"
lappend fso_sum "clock_period_ns=$fso_clock_period"
lappend fso_sum "area_total_um2=$fso_area_total"
lappend fso_sum "area_macro_um2=$fso_area_macro"
lappend fso_sum "area_logic_um2=$fso_area_logic"
lappend fso_sum "area_combinational_um2=$fso_area_comb"
lappend fso_sum "area_noncombinational_um2=$fso_area_seq"
lappend fso_sum "n_macros=$fso_n_macro"
lappend fso_sum "unknown_black_boxes_in_area_report=$fso_has_unknown_bbox"
lappend fso_sum "wns_ns=$fso_wns"
lappend fso_sum "tns_ns=$fso_tns"
lappend fso_sum "violating_paths=$fso_nvp"
lappend fso_sum "unconstrained_endpoints=$fso_n_unconstrained"
lappend fso_sum "hold_worst_violation_ns=$fso_hold_wns"
lappend fso_sum "hold_violating_paths=$fso_hold_nvp"
lappend fso_sum "nets_with_drc_violations=$fso_drc_nets"
lappend fso_sum "critical_path_group=$fso_crit_group"
lappend fso_sum "critical_path_start=$fso_crit_start"
lappend fso_sum "critical_path_end=$fso_crit_end"
set fso_sum [concat $fso_sum $fso_group_lines]
lappend fso_sum "power_activity=vectorless_default"
lappend fso_sum "power_dynamic=[string trim [fso_field $fso_power_txt {Total Dynamic Power\s+=\s+([0-9.eE+-]+\s+\w+)}]]"
lappend fso_sum "power_leakage=[string trim [fso_field $fso_power_txt {Cell Leakage Power\s+=\s+([0-9.eE+-]+\s+\w+)}]]"
lappend fso_sum "n_latches=[sizeof_collection [all_registers -level_sensitive]]"
lappend fso_sum "n_flip_flops=[sizeof_collection [all_registers -edge_triggered]]"
lappend fso_sum "link_error_lines=[llength $fso_errors]"
lappend fso_sum "error_messages=[fso_error_count]"
lappend fso_sum "unresolved_references=[join $fso_unresolved ,]"
lappend fso_sum "check_design_pre=$fso_check_pre"
lappend fso_sum "check_design_post=$fso_check_post"
lappend fso_sum "syn_map_effort=$syn_map_effort"
lappend fso_sum "syn_opt_effort=$syn_opt_effort"
lappend fso_sum "ignored_compile_options=[join $fso_ignored_options ,]"
lappend fso_sum "max_cores=$fso_max_cores"
lappend fso_sum "dc_version=$sh_product_version"
lappend fso_sum "wall_seconds=[expr {[clock seconds] - $fso_t0}]"

# ── 6. Netlist, delays and constraints ───────────────────────────────────────
write -format verilog -hierarchy -output reports/synth_netlist.v
write -format ddc     -hierarchy -output reports/synth_netlist.ddc
write_sdf reports/synth_netlist.sdf
write_sdc -nosplit reports/synth_netlist.sdc

fso_write reports/synth_summary.txt [join $fso_sum "\n"]
fso_check_errors "during the run"
fso_write reports/synth_status.txt "STATUS=OK"
puts "FSO-INFO: synthesis finished, summary in reports/synth_summary.txt"
exit 0
