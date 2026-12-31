# Optimized EEGNet on the Nexys A7-100T

[中文](README_CN.md) · [Board demos](../README.md#on-board-comparison) · [FPGA resources](../README.md#performance-and-fpga-resources) · [Consistency checks](../README.md#consistency-checks)

- **Opt1** — I unrolled Conv1 across all eight output channels and reduced the multiplier input widths in [HLS](hls/eegnet.cpp), keeping the 32-bit accumulators.
- **Opt2** — I kept the Opt1 IP and added 6 Mbaud UART and [ping-pong buffering](rtl/top_eegnet.v#L64-L84) so the FPGA can receive the next trial during inference.

| Version | UART | `--window` | HLS inference at 100 MHz | 281 trials on board |
|---|---|---|---:|---:|
| Original | 3 Mbaud | 1 · stop and wait | 180.56 ms | 67.45 s |
| Opt1 | 3 Mbaud | 1 · stop and wait | 22.89 ms | 22.48 s |
| Opt2 | 6 Mbaud | 1 · stop and wait | 22.89 ms | 17.98 s |
| Opt2 | 6 Mbaud | 2 · up to two in flight | 22.89 ms | 9.03 s |
| **Opt2** | **6 Mbaud** | **0 · streaming** | **22.89 ms** | **7.76 s** |

I used the same [Python sender](send.py) to time each batch from the first send to the last reply. Streaming averaged **36.2 trials/s** over three runs, **8.69×** the original throughput. I ran each other configuration once.

In all seven runs, the class returned over UART (`argmax`) matched the fixed-point C++ prediction on **281/281** trials. Accuracy was **76.51%** each time.

## Build Opt2

I used Windows, Vitis HLS and Vivado 2020.2, targeting `xc7a100tcsg324-1`. Paths below are relative to `optimized/`.

1. **HLS** — Synthesize [`hls/eegnet.cpp`](hls/eegnet.cpp) with top `eegnet` and a 10 ns clock. Set CFLAGS to `-std=c++0x -IC:/repo/EEGNet-on-FPGA/hls`, adjusting the path to the [shared headers](../hls/). Export to the IP Catalog.
2. **Vivado** — Add all four files in [`rtl/`](rtl/) plus `debounce.v`, `div_seq.v` and `seg7_display.v` from [`../rtl/`](../rtl/). Add the [XDC](../constraints/nexys_a7.xdc), import the IP as `eegnet_0`, set the top module to `top_eegnet` and generate the bitstream.

The full Opt2 design meets timing at 100 MHz with **7,384 LUTs** and **89 DSPs**.

## Run the A01E test

Run from `optimized/` with the [preprocessed arrays](../python/export_golden.py) in `../python/golden/`. Adjust the HLS path and serial port for your PC.

```text
python -m pip install numpy pyserial
python frames.py
python compare.py --hls C:\Xilinx\Vitis_HLS\2020.2
```

The [C++ test](sim/compare.cpp#L22-L33) checks all four logits per trial. The original and optimized versions were **bit-exact on all 1,124 logits**. On the board, [`--check-fixed`](send.py#L86-L89) compares only the predicted class (`argmax`).

Load Opt2 over JTAG, set **SW1 and SW0 both ON** for 6 Mbaud and press **CPU RESET** before each run.

```text
python send.py --port COM3 --baud 6000000 --window 0 --check-fixed
```

Results go to `build/`. I tested Opt2 at 3, 4 and 12 Mbaud (SW1/SW0 = 10, 01 and 00) only in [simulation](sim/tb.sv). At 12 Mbaud, use `--window 1` or `--window 2`.
