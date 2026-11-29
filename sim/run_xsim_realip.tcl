# Simulate tb_top_eegnet with the real HLS IP in Vivado xsim (REAL_IP).
# Run from the Vivado build directory after vivado/build_vivado.tcl:
#   vivado -mode batch -source <repo>/sim/run_xsim_realip.tcl
# The floating-point cores make this slow; start with NUM_TRIALS = 1-2.

set here [file dirname [file normalize [info script]]]
open_project ./vivado_prj4/eegnet_a7.xpr

# Testbench only; eegnet_0 comes from the real IP in the project
add_files -fileset sim_1 -norecurse $here/tb_top_eegnet.v
set_property top tb_top_eegnet [get_filesets sim_1]
set_property verilog_define {REAL_IP=1} [get_filesets sim_1]

set_property -name {xsim.simulate.runtime} -value {all} -objects [get_filesets sim_1]
launch_simulation
run all
