# Vivado 2020.2 batch build of top_eegnet for Nexys A7-100T.
# The HLS IP contains floating-point cores, so it is added through the IP catalog.
# Run from a build directory (no spaces in the path) containing ip_repo/eegnet/,
# the unzipped IP exported from Vitis HLS:
#   vivado -mode batch -source <repo>/vivado/build_vivado.tcl
# Set DO_IMPL=1 to run through to bitstream.

set repo [file dirname [file dirname [file normalize [info script]]]]
set proj eegnet_a7
set prjdir ./vivado_prj4
create_project $proj $prjdir -part xc7a100tcsg324-1 -force

# ---- HLS IP ----
set_property ip_repo_paths ./ip_repo [current_project]
update_ip_catalog
create_ip -name eegnet -vendor user -library hls -version 1.0 -module_name eegnet_0
generate_target {synthesis instantiation_template} [get_ips eegnet_0]

# ---- RTL + constraints ----
add_files [glob $repo/rtl/*.v]
add_files -fileset constrs_1 $repo/constraints/nexys_a7.xdc
set_property top top_eegnet [current_fileset]
update_compile_order -fileset sources_1

# ---- Synthesis ----
launch_runs synth_1 -jobs 4
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] != "100%"} {
    puts "BUILD_ERROR: synthesis failed"
    exit 1
}
open_run synth_1
report_utilization    -file ./synth_util.rpt
report_timing_summary -file ./synth_timing.rpt
puts "***** SYNTH OK: synth_util.rpt / synth_timing.rpt *****"

# ---- Implementation + bitstream (optional) ----
if {[info exists ::env(DO_IMPL)] && $::env(DO_IMPL) == 1} {
    launch_runs impl_1 -to_step write_bitstream -jobs 4
    wait_on_run impl_1
    if {[get_property PROGRESS [get_runs impl_1]] != "100%"} {
        puts "BUILD_ERROR: implementation failed"; exit 1
    }
    puts "***** BITSTREAM: ${prjdir}/${proj}.runs/impl_1/top_eegnet.bit *****"
}
exit 0
