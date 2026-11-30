# EEGNet-on-FPGA

[中文](README_CN.md)

Four-class motor-imagery EEG classification on a Nexys A7-100T FPGA. Three decoders are compared on BCI Competition IV 2a, and EEGNet is deployed on the board as an IP I wrote in Vitis HLS. Fusing the first two layers made it fit on-chip, and no accuracy was lost from the float model to the board.

Individual project for the Electronic Science Innovation Lab III course at SUSTech.

<p align="center">
  <img src="docs/images/board_demo.jpg" width="56%">
  <img src="docs/images/board.png" width="40%">
</p>

## Key Results

| Item | Result |
|---|---|
| Dataset | BCI Competition IV 2a: 9 subjects, 22 EEG channels, 4 classes (left hand / right hand / feet / tongue) |
| Algorithms (9-subject mean) | FBCSP-LDA 66.10% · EEGNet 68.44% · MB-EEGNet 73.55% (κ 0.648) |
| Deployed model | EEGNet-8,2 for subject A01, ~3.5k parameters, input 22 × 750 |
| On-board accuracy | 76.51%, κ 0.687 on 281 blind-test trials, the same as the FP32 model and the HLS C simulation |
| Single inference | ~18 M clock cycles, 0.181 s at 100 MHz |
| Layer fusion | IP BRAM 117% (does not fit) → 14% |
| Full system resources | 6,587 LUT (10.4%) · 7,372 FF (5.8%) · 27.5 BRAM (20.4%) · 118 DSP (49.2%) |
| Timing | Single 100 MHz clock domain, WNS −38 ns → +0.606 ns |
| End-to-end test | 281/281 trials, 0 timeouts; 450 s at 115200 baud → 70 s at 3 Mbaud |

## Project Flow

![Project flow](docs/images/project_flow.png)

**Software (Python / TensorFlow / MNE)**
1. **Algorithm**: one preprocessing pipeline and three decoders (FBCSP-LDA, EEGNet, MB-EEGNet), trained and tested per subject. The deployed A01 single EEGNet reaches 76.51%.
2. **Deployment prep**: BatchNorm folded into the conv weights, input quantized to INT8 (scale ≈ 0.03, clipped at the 99.9th percentile of the training set), and the scale folded into the Conv1 weights so the board computes directly on INT8. Exports `weights.h` and golden test data. INT8 input agrees with the float model 100%.

**Hardware (Vitis HLS / Verilog / Vivado)**

3. **HLS design**: EEGNet written directly in HLS C++ (`eegnet.cpp`, ~120 lines) after hls4ml failed. C simulation matches the float model 100%. The first synthesis needed 117% of the BRAM; fusing Conv1 and the depthwise layer brought it down to 14%.
4. **System integration**: ~550 lines of Verilog: UART frame protocol, control FSM, dual-port input BRAM, on-board argmax and confusion matrix, 7-segment display. Timing closed from WNS −38 ns to +0.6 ns at 100 MHz.
5. **On-board test**: the PC sends 281 test trials one by one; all succeed, with 76.51% accuracy and κ 0.687.

Each stage is checked against the float model trial by trial: float model 76.51% → INT8-quantized input (float model) 76.51% → HLS fixed-point C-sim 100% match → system simulation → on board 76.51%.

## Data and Software Side

![Data acquisition](docs/images/data_acquisition.png)

The dataset was recorded at Graz University of Technology: 22 EEG + 3 EOG channels at 250 Hz, cue-based imagined movements, one training session (`AxxT`) and one evaluation session (`AxxE`) per subject on different days. I use the 0.5–3.5 s window after the cue (750 samples), so each trial is a 22 × 750 input.

![Software side](docs/images/software_side.png)

- **Preprocessing**: artifact trials dropped → ICA removes eye artifacts → 4–40 Hz band-pass + average reference → epoching → per-channel z-score. ICA and z-score are fit on `AxxT` only and applied to `AxxE`, so no test information leaks into training.
- **Three methods, one pipeline**: FBCSP-LDA (5 sub-bands from 8–30 Hz, CSP log-variance features, shrinkage LDA); EEGNet-8,2; MB-EEGNet (three EEGNet branches with temporal kernels of 16, 32 and 64).
- **Training (EEGNet)**: stratified 5-fold CV inside `AxxT`; Adam (lr 1e-3), batch 32, up to 200 epochs with early stopping (patience 40), dropout 0.5, max-norm and label smoothing 0.1. Some runs get stuck near chance on this small dataset, so a fold is retrained with a new seed if validation accuracy < 0.45 or κ < 0.10 (up to 10 tries). The final prediction averages the softmax of the 5 fold models.
- **Training (MB-EEGNet)**: same CV, retry rule and ensembling, with per-branch dropout 0.1 / 0.2 / 0.3, no label smoothing, up to 300 epochs and up to 5 tries per fold.

| Subject | MB-EEGNet Acc / κ | EEGNet Acc / κ | FBCSP-LDA Acc / κ |
|---|---|---|---|
| A01 | 85.05 / 0.801 | 79.72 / 0.730 | 84.34 / 0.791 |
| A02 | 58.66 / 0.449 | 47.70 / 0.303 | 47.00 / 0.295 |
| A03 | 87.55 / 0.834 | 88.64 / 0.849 | 81.68 / 0.756 |
| A04 | 64.47 / 0.526 | 52.63 / 0.366 | 62.72 / 0.503 |
| A05 | 60.87 / 0.480 | 55.07 / 0.403 | 32.97 / 0.099 |
| A06 | 55.35 / 0.406 | 52.56 / 0.368 | 50.70 / 0.343 |
| A07 | 88.45 / 0.846 | 76.17 / 0.684 | 82.67 / 0.770 |
| A08 | 78.97 / 0.720 | 79.70 / 0.729 | 78.23 / 0.710 |
| A09 | 82.58 / 0.767 | 83.71 / 0.783 | 74.62 / 0.662 |
| **Mean** | **73.55 / 0.648** | 68.44 / 0.579 | 66.10 / 0.548 |

**Which model goes on the FPGA**: MB-EEGNet is the most accurate, but its three branches mean more parameters and MACs. EEGNet is small and regular (conv + BN + ELU + pool + dense), which makes it easy to quantize and write in HLS. A 5-fold ensemble would need 5 forward passes per trial, so I deploy a single EEGNet trained on all of A01T: 76.51%, compared with 79.72% for the ensemble, giving up about 3 points for 1/5 of the compute and memory.

## On-Board System Architecture

![On-board system architecture](docs/images/system_arch.png)

- **Split**: training and preprocessing run on the PC; neural-network inference runs on the FPGA.
- **PC → FPGA frame**: `AA | trial id (2 B) | label (1 B) | 16500 B INT8 | XOR`. The true label is used only for on-board statistics and display, never as network input.
- **FPGA → PC reply**: `55 | trial id (2 B) | pred`, stop-and-wait. The PC computes the full report (Accuracy, Kappa, confusion matrix).
- **`eegnet_ctrl` FSM**: `S_HDR … S_LABEL → S_DATA → S_CSUM → S_RUN → S_WAIT → S_ARGMAX → S_CM → S_REPLY`. It writes the 16500 bytes into the input BRAM, starts the IP with `ap_start`, waits for `ap_done`, takes the argmax of the 4 logits, updates the 4 × 4 confusion matrix and sends the reply.
- **Input BRAM**: 16500 × 8-bit simple dual-port; port A written by the FSM, port B read by the IP with 1-cycle latency.
- **Clocking**: every module runs on one 100 MHz clock. Only the external UART and button inputs are synchronized.

## EEGNet IP (Vitis HLS)

| Layer | Output |
|---|---|
| Input, INT8 | 22 × 750 |
| Conv1 8 × (1, 125) + depthwise (22, 1) × 2, **fused**, ELU | 1 × 750 × 16 |
| AvgPool (1, 4) | 1 × 187 × 16 |
| Separable: depthwise (1, 16) + pointwise 1 × 1, ELU | 1 × 187 × 16 |
| AvgPool (1, 8) | 1 × 23 × 16 |
| Dense 368 → 4 | 4 logits |

Fixed point: `ap_int<8>` input, `ap_fixed<18,8>` activations, `ap_fixed<16,4>` weights (`ap_fixed<20,2>` for Conv1, whose weights are small after the input scale is folded in), `ap_fixed<32,12>` accumulators. Conv1 is about 98% of the ~16.9 M MACs per inference.

### Layer 1 + Layer 2

![Layer 1 and Layer 2](docs/images/layer1_layer2.png)

### Layer Fusion

![Layer fusion](docs/images/layer_fusion.png)

- **Why it works**: at time step *w*, the depthwise layer only needs the 22 × 8 Layer-1 values of column *w*, not the whole Layer-1 output. Putting time in the outermost loop lets Layer 1 and Layer 2 alternate per time step: for *w* = 0 … 749, compute the column, use it, discard it.
- **Unfused**: store all of Layer 1, 22 × 750 × 8 = 132,000 values → 317 BRAM blocks, 117%, does not fit.
- **Fused**: store only one column, 22 × 8 = 176 values → 39 BRAM blocks, 14%.
- Same computation and speed, only the loop order changes; the C simulation results are identical.

### Layer 3: Separable Convolution

![Layer 3](docs/images/layer3_separable.png)

### Why Not hls4ml

I first tried hls4ml 0.8.1. Rebuilding the Keras 3 model in Keras 2 and manually folding BatchNorm both matched the float model (error ~1e-7), but two problems blocked the rest:

1. For the (1, 125) convolution, hls4ml generates `ap_uint<125>` constants that Vitis HLS 2020.2, the only toolchain available, cannot compile.
2. hls4ml parsed the `depth_multiplier=2` depthwise layer as 8 output channels instead of 16, so even a compiled design would have been wrong.

So I wrote the network directly in HLS C++. That avoided both problems and made the layer fusion possible. The hls4ml conversion scripts are not included; the Keras 2 rebuild and BN-folding scripts are kept in `python/` because the HLS design uses them too.

## Baud Rate Comparison

The PC sends the 16500 INT8 samples of each trial to the board over UART and reads back the prediction. The baud rate is selected with the switches; measured over 281 trials:

| Baud rate | Total for 281 trials | Per trial | Inference share |
|---|---|---|---|
| 115200 | ~450 s | ~1.60 s | ~11% |
| 921600 | ~90 s | ~0.32 s | ~57% |
| 3 Mbaud | ~70 s | ~0.25 s | ~72% |

From 115200 to 921600 the total time drops to 1/5, so the UART is the bottleneck there. From 921600 to 3 Mbaud it is only about 22% faster, because inference (0.181 s) already takes about 72% of the 0.25 s per trial. Further speed-up has to come from the IP itself.

## Next Steps

These ideas are not implemented yet.

1. **Parallel Conv1**: the same idea as the [shared-input parallelism in the Gomoku project](https://github.com/WeiyaoHu/GomokuAI-on-FPGA#nn-inference-engine-nntop). Conv1 accounts for about 98% of the MACs. At each (h, w), all 8 kernels read the same 125-sample input window, but the current loop computes one kernel at a time. Unrolling the output-channel loop (co) broadcasts each input value to 8 multipliers, so all 8 output channels are computed at once. In HLS this needs no hand-written instances: an `UNROLL` on the co loop, plus partitioning `conv1_w` and the column buffer `col` along co (`ARRAY_PARTITION`). The 8 accumulator results go into `col`: after partitioning they are written in one cycle, and even a serial write takes only 8 cycles, far fewer than the 125 cycles of the next row, so it overlaps with the next row. The input BRAM is still read once per cycle and needs no change, and there is enough DSP headroom for the 7 extra multipliers (49.2% used by the whole design). Conv1 cycles drop to about 1/8 in theory, bringing a single inference from 0.181 s to roughly 0.03 s (rough estimate).
2. **Remove floating point**:
   - ELU computes exp with `expf` in floating point, which synthesizes floating-point cores that use many LUTs and DSPs. ELU only needs exp(x) − 1 for x ≤ 0, which lies in (−1, 0], so a lookup table or a piecewise-linear approximation keeps everything in fixed point.
   - Quantize the weights from 16–20-bit fixed point to INT8 with per-channel scales, similar to the [INT8 quantization in the Gomoku project](https://github.com/WeiyaoHu/GomokuAI-on-FPGA#cnn-and-int8-quantization); accuracy has to be re-validated afterwards.
   - The freed LUTs and DSPs can go to the parallelism above.

## Repository Layout

```text
algorithms/     FBCSP-LDA, EEGNet and MB-EEGNet on A01–A09
                (the EEGNet script also trains the deployed A01 model)
python/         deployment prep and PC side
  export_golden.py        preprocessing, INT8 calibration, golden data
  dump_weights.py         Keras 3 model → weight arrays
  rebuild_and_verify.py   rebuild in Keras 2, check against golden
  fold_bn.py              fold BatchNorm into the conv layers
  gen_weights_header.py   write hls/weights.h
  gen_tb_hw.py            test vectors for the HLS testbench
  host_sender.py          send trials over UART, print the report
hls/            EEGNet in HLS C++ (eegnet.h / eegnet.cpp / weights.h) and C testbench
rtl/            top_eegnet, eegnet_ctrl, uart_rx, uart_tx, div_seq, seg7_display, debounce
constraints/    Nexys A7 pin constraints + multicycle constraint
sim/            system testbench, behavioral IP stub, Icarus Verilog / xsim scripts
vivado/         Vivado batch build script
data/           BCI IV 2a description (desc_2a.pdf) and true labels; recordings via Releases
docs/           diagrams and board photos
```

**Data**: the labels and the official description are in `data/`. The 18 `.gdf` recordings (~605 MB) are attached to this repository's [Releases](https://github.com/WeiyaoHu/EEGNet-on-FPGA/releases) as `BCICIV_2a_gdf.zip`; see [data/README.md](data/README.md). The data set was recorded by Graz University of Technology for [BCI Competition IV](https://www.bbci.de/competition/iv/); please cite it if you use it.

Scripts use absolute Windows paths near the top of each file; edit them before running. Xilinx tools do not accept paths containing spaces.

## Build and Run

1. **Algorithms**: unzip the recordings into `data/BCICIV_2a_gdf/`, set the data paths, and run any script in `algorithms/`.
2. **Model prep** (`python/`): `export_golden.py` → `dump_weights.py` (Keras 3 environment) → `rebuild_and_verify.py` → `fold_bn.py` → `gen_weights_header.py` → `gen_tb_hw.py` (Keras 2 environment).
3. **HLS**: in Vitis HLS 2020.2, create a project with top function `eegnet`, source `hls/eegnet.cpp`, testbench `hls/eegnet_tb.cpp` plus the `tb_data/` folder written by `gen_tb_hw.py`, part `xc7a100tcsg324-1` and a 10 ns clock. Run C simulation and C synthesis, then export the IP (Vivado IP catalog format).
4. **Vivado**: unzip the exported IP into `ip_repo/eegnet/` in a build directory and run `vivado -mode batch -source <repo>/vivado/build_vivado.tcl` there (set `DO_IMPL=1` for the bitstream).
5. **Board**: program the bitstream, pick the baud rate with the switches, press CPU_RESET, then run `python python/host_sender.py --port COMx --baud 3000000`.

## Controls

| Input | Function |
|---|---|
| SW1 = 1 | 3 Mbaud |
| SW1 = 0, SW0 = 1 / 0 | 921600 / 115200 baud |
| CPU_RESET | Reset (press after changing the baud rate) |
| BTNC | Switch between RUN and REVIEW mode |
| BTNL / BTNR | REVIEW: select class (left hand / right hand / feet / tongue) |
| BTNU / BTND | REVIEW: select metric (Acc / Precision / Recall / F1) |

7-segment display: in RUN mode, digits 7–5 = trial id, digit 1 = prediction, digit 0 = true label (0 left hand, 1 right hand, 2 feet, 3 tongue). In REVIEW mode it shows the selected metric as XX.X%. LEDs show the predicted class while running.
