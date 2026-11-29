# Stub simulation with Icarus Verilog (iverilog and vvp on PATH).
# Run in this directory: powershell -ExecutionPolicy Bypass -File run_iverilog.ps1

$ErrorActionPreference = "Stop"
$rtl = "..\rtl"

iverilog -g2012 -o sim.out `
    tb_top_eegnet.v `
    eegnet_0_bhv.v `
    "$rtl\top_eegnet.v" `
    "$rtl\eegnet_ctrl.v" `
    "$rtl\uart_rx.v" `
    "$rtl\uart_tx.v" `
    "$rtl\debounce.v" `
    "$rtl\seg7_display.v" `
    "$rtl\div_seq.v"

if ($LASTEXITCODE -ne 0) { Write-Host "Compilation failed"; exit 1 }

vvp sim.out
Write-Host "Waveform written to tb_top_eegnet.vcd (open with GTKWave)"
