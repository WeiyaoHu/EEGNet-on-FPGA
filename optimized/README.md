# Optimized EEGNet on the Nexys A7-100T

[中文](README_CN.md) · [Board videos and resource comparison](../README.md#on-board-comparison)

I made the changes in two steps so I could see how much time the network and the UART each took. I used the same A01 weights, the same 281 preprocessed A01E trials and a 100 MHz clock throughout.

| Version | Host and board | HLS inference per trial | Time for 281 trials |
|---|---|---:|---:|
| Original | 3 Mbaud, wait for each reply | 180.56 ms | 67.48 s |
| Opt1 | New IP, original RTL and host | 22.89 ms | 23.29 s |
| Opt2, window 1 | 6 Mbaud, wait for each reply | 22.89 ms | 18.00 s |
| Opt2, window 2 | 6 Mbaud, up to two trials in flight | 22.89 ms | 9.02 s |
| **Opt2, streaming** | **6 Mbaud, continuous writes** | **22.89 ms** | **7.76 s** |

The batch times include host and UART overhead, from the first send through the last reply. Preprocessing runs offline. I timed three streaming runs at 7.76283, 7.76695 and 7.75838 s. That works out to **36.2 trials/s**, or **27.63 ms per result** averaged over a batch. With just one trial in flight I measured **64.05 ms per round trip** on average.

A 16,505-byte frame at 6 Mbaud (8N1) takes 27.51 ms on the wire. HLS reports 2,289,242 cycles, or 22.89 ms at 100 MHz. Together these account for about 50.40 ms of a stop-and-wait round trip. I count the remaining 13.65 ms as additional system overhead. I haven't timed the IP separately on the board.

## What changed

- [Conv1](hls/eegnet.cpp#L20-L46). I moved the eight output channels inside the 125-tap loop and unrolled them. Each tap reads one sample and broadcasts it to eight multipliers. Partitioning the weights, accumulators and column buffer by output channel lets all eight lanes run together. The tap loop achieved II = 1 in both versions.
- [Fixed-point arithmetic](hls/eegnet.cpp). I removed the casts that widened multiplier inputs unnecessarily and kept the 32-bit accumulators. The whole board went from 118 DSP48E1 slices to 89, including the new Conv1 lanes.
- [Input buffers](rtl/top_eegnet.v#L64-L84) and [controller](rtl/eegnet_ctrl.v#L43-L155). One 16,500-byte bank can receive the next trial while the IP reads the other. Each bank has its own trial ID and label. The receiver toggles `filled` on a complete frame. The controller updates `consumed` when it queues the last reply byte. A bank is occupied while the two bits differ.
- [UART RX](rtl/uart_rx.v), [TX](rtl/uart_tx.v) and [host](send.ps1). At 100 MHz, 6 Mbaud needs 16⅔ clocks per bit. The UART carries the fractional remainder between bits. The PC can send the next frame without waiting for the current prediction.

## Build and simulate

I used Windows, Vitis HLS 2020.2 and Vivado 2020.2. File paths below start at the repository root. You can build the bitstream without a board or dataset.

1. **Vitis HLS**. Create a Vivado IP project for `xc7a100tcsg324-1` with a 10 ns clock. Add only [`optimized/hls/eegnet.cpp`](hls/eegnet.cpp) as the design source and set the top function to `eegnet`. For CFLAGS, use `-std=c++0x -IC:/repo/EEGNet-on-FPGA/hls`, replacing the example path with the original directory containing [`eegnet.h` and `weights.h`](../hls/). Run C synthesis, then select **Export RTL** and choose **IP Catalog**.
2. **Vivado**. Create an RTL project for the same device. Add the four Verilog files in [`optimized/rtl/`](rtl/). From the original [`rtl/`](../rtl/) directory, add only `debounce.v`, `div_seq.v` and `seg7_display.v`. Include the [original XDC constraints](../constraints/nexys_a7.xdc).
3. In **IP Repositories**, add the exported IP directory containing `component.xml`. Add EEGNet from the **IP Catalog**, name the module `eegnet_0` and generate its output products. Set `top_eegnet` as the project top and select **Generate Bitstream**. Open the implemented design to check timing and utilization.

For a behavioral simulation in Vivado, create a separate project with the seven Verilog files from step 2. Add [`sim/eegnet_0_bhv.v`](../sim/eegnet_0_bhv.v) and [`optimized/sim/tb.sv`](sim/tb.sv) as simulation sources. The behavioral model supplies `eegnet_0`, so leave the generated IP out of this project. Set `tb` as the simulation top, select **Run Behavioral Simulation**, then **Run All**. Look for `PASS: 4 baud rates` in the console.

The test checks both banks, overlapping reads and writes, ordered replies, rejection of a bad checksum and recovery on the next frame. It also runs a UART loopback at each baud rate.

### Post-route results at 100 MHz

| Opt2 build | LUTs | FFs | BRAM tiles | DSPs | WNS | WHS |
|---|---:|---:|---:|---:|---:|---:|
| On-board benchmark and video | 7,377 | 7,457 | 34 | 89 | +0.425 ns | +0.035 ns |
| Rebuilt from this directory | 7,384 | 7,457 | 34 | 89 | +0.382 ns | +0.016 ns |

Both builds met timing. The performance measurements above all come from the first build. I haven't run the rebuilt bitstream on the board.

## Run the A01E test

1. Use the [original preprocessing script](../python/export_golden.py) with the paths set for your recordings, labels and trained A01 model. The [data notes](../data/README.md) describe the recordings. If you already have the arrays, pass their directory to `python frames.py --golden PATH`. [frames.py](frames.py) needs NumPy, `X_test_int8.npy` (281 × 22 × 750, signed INT8) and `y_test.npy` (281 labels, 1–4).
2. From this directory, run the commands below. [compare.py](compare.py) uses the MinGW compiler bundled with Vitis HLS 2020.2. Replace the example installation path with yours.

```powershell
python frames.py
python compare.py --hls C:\Xilinx\Vitis_HLS\2020.2
```

3. Load the bitstream over JTAG. Set **SW1 and SW0 both ON** for 6 Mbaud and press CPU RESET. Keep the switches fixed during the run. Use the USB UART port assigned to your board in place of COM3.

```powershell
.\send.ps1 -Port COM3 -Baud 6000000 -Window 0 -CheckFixed
```

For the other rows in the table, reset between runs and use `-Window 1` or `-Window 2`. Each run writes a new CSV under `build/`. If you skip the C++ comparison, omit `-CheckFixed`. Regenerate the reference whenever inputs or weights change.

| SW1 | SW0 | Mbaud | Tested here |
|---|---|---:|---|
| ON | ON | 6 | On board and in simulation |
| ON | OFF | 3 | Simulation |
| OFF | ON | 4 | Simulation |
| OFF | OFF | 12 | Simulation only, use window 1 or 2 |

The input frame is `AA | ID (2 bytes, big-endian) | label | 16,500 samples | XOR`. The XOR covers the ID, label and samples. The reply is `55 | ID | prediction`. A bad checksum or invalid label yields `FF` in place of a prediction and skips inference. LED15 latches a fault. On overrun the receiver stops until reset. Stop the sender and let queued bytes drain before resetting.

## What matched

[The C++ comparison](sim/compare.cpp) checked all four fixed-point logits for every trial. All **1,124** matched bit for bit. UART returns only the predicted class. The original and optimized designs on the same board agreed on **281/281**, with **215/281 correct (76.51%)**. Against the FP32 reference, **280/281** classes matched. On trial 260 (zero-based), FP32 predicted 3 and both fixed-point versions predicted 0. The true class was 2.
