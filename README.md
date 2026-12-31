# EEGNet-on-FPGA

[中文](README_CN.md)

## Good news! The optimizations worked 🎉

> [!TIP]
> **8.69× the original end-to-end throughput** on the same Nexys A7-100T. All 281 trials took **7.76 s** instead of **67.45 s**. A separate on-board test confirmed that **all 1,124 logits were bit-exact across both FPGA versions.**

I followed up on the ideas I discussed in [Issue #2](https://github.com/WeiyaoHu/EEGNet-on-FPGA/issues/2), the [Design Notes](docs/design_notes.md) and [Next Steps](#next-steps). I tested both versions on the same board.

**[Optimized source and build instructions](optimized/README.md)** · [HLS C++](optimized/hls/eegnet.cpp) · [Verilog](optimized/rtl/) · [Python sender](optimized/send.py)

I first unrolled the loop over Conv1's eight output channels and reduced the bit widths of the multiplier inputs. I kept the accumulators at 32 bits. Swapping in the new IP cut the time for 281 trials from 67.45 s to **22.48 s** with the same 3 Mbaud stop-and-wait protocol. I then switched to 6 Mbaud and added a ping-pong buffer so the board could receive the next trial while running inference on the current one. Streaming all 281 trials took **7.76 s**.

### On-board comparison

**Both videos are played at normal speed (1×), with no speed-up.**

Watch the three digits on the left to follow the trial number.

**Optimized · 281 trials, continuous streaming**

https://github.com/user-attachments/assets/6665ddd9-6bc0-4fd1-bf57-6d79af760f07

**Original · One trial at a time** (excerpt)

https://github.com/user-attachments/assets/7af8a1ac-8a60-4cc5-ae4f-a271cd08080b

**Some explanations**: the three digits on the left are the trial id, and the two on the right are the prediction and the true label (0 left hand, 1 right hand, 2 feet, 3 tongue). The true label is sent with each frame but kept in a separate register; it never enters the EEGNet IP and is only used for the display and the on-board confusion matrix.

### Performance and FPGA resources

| Same board, 100 MHz | Original | Optimized | Change |
|---|---:|---:|---:|
| PC → FPGA → PC, 281 trials | 67.45 s | **7.76 s** | **8.69× throughput** |
| Inference per trial (HLS) | 180.56 ms | **22.89 ms** | **7.89× speedup** |
| Accuracy on A01E | 215/281 (76.51%) | 215/281 (76.51%) | Unchanged |
| DSPs | 118 (49.17%) | **89 (37.08%)** | **−24.58%** |
| LUTs | 6,587 (10.39%) | 7,384 (11.65%) | +12.10% |
| FFs | 7,372 (5.81%) | 7,457 (5.88%) | +1.15% |
| BRAM tiles | 27.5 (20.37%) | 34 (25.19%) | +23.64% |

I used the same [Python sender](optimized/send.py) for both versions and timed all 281 preprocessed trials from the first send to the last reply. The optimized time is the average of three streaming runs. I calculated inference latency from the HLS cycle counts. Resource counts cover the whole design, with the percentage of the chip used in parentheses.

## Consistency checks

**In a separate on-board test, the original design and Opt2 matched bit for bit on all 1,124 logits (20,232 bits, zero differences).** Each of the 281 A01E trials produces four scores before softmax (logits). I checked both the class with the highest score (`argmax`) and every bit of each score (`bit-exact`).

| Comparison | Classes matched (`argmax`) | 18-bit logits matched (`bit-exact`) |
|---|---:|---:|
| Original vs. optimized fixed-point C++ | 281/281 | **1,124/1,124** |
| Original FPGA vs. Opt2 FPGA | 281/281 | **1,124/1,124** |
| Original FPGA vs. original fixed-point C++ | 281/281 | **1,124/1,124** |
| Opt1 and Opt2 FPGAs vs. optimized fixed-point C++ | 281/281 each | **1,124/1,124** each |
| Opt2 with one trial in flight, two in flight and continuous streaming, compared pairwise | 281/281 each | **1,124/1,124** each |

**How I checked the FPGA.** The standard UART reply carries only the trial ID and predicted class, so the timed runs above checked `argmax`. For a separate on-board test, I built temporary bitstreams using each version's existing synthesized EEGNet IP. The [original](rtl/top_eegnet.v#L73-L76) and [optimized](optimized/rtl/top_eegnet.v#L86-L89) top modules already capture all four scores, so I appended their 72 data bits to the UART reply.

I ran all 281 trials on the original and Opt1 at 3 Mbaud and in all three Opt2 modes at 6 Mbaud. For each reply, I checked the trial ID, a write flag for each score and a CRC-16, then recomputed the `argmax`. The timing and resource figures above are for the standard builds.

**How I checked C++.** The [C++ test](optimized/sim/compare.cpp#L22-L33) compares the [original implementation](hls/eegnet.cpp) and the [optimized version](optimized/hls/eegnet.cpp) (with all eight Conv1 output channels unrolled) on the same INT8 inputs. Both use [`ap_fixed<18, 8>`](hls/eegnet.h#L42), with a step of 1/1024. For the hardware comparison I also exported the raw 18 bits of each C++ score and compared them directly with the bits received over UART.

### How close were the scores to FP32?

Both fixed-point C++ and the FPGA agreed with the FP32 reference on **280/281** predicted classes (`argmax`). They differed only on [trial 260](#why-did-accuracy-stay-the-same). Both predictions were wrong, so accuracy stayed at **215/281 (76.51%)**.

Fixed point and FP32 use different encodings, so I compared the numerical values of the logits with the FP32 scores from the final dense layer. None of the 1,124 pairs were exactly equal. The mean absolute error was **0.01868**, and **1,059 of 1,124** scores differed by less than 0.05.

For the **class probabilities**, I applied softmax to the fixed-point logits on the PC and compared them with the [FP32 probabilities](python/export_golden.py#L180-L183) saved in `logits_float.npy`. The mean absolute difference was **0.236 percentage points**, with **1,072 of 1,124** differences below one percentage point.

**Input quantization alone.** I ran the same FP32 model twice, first on the original inputs and then on [inputs quantized to INT8 and converted back to float](python/export_golden.py#L214-L219). The `argmax` matched on **281/281** trials. In a bit-exact comparison of the two FP32 runs, **0/1,124** logits and **0/1,124** softmax probabilities matched.

<details>
<summary>Additional checks on layer fusion, the Keras rebuild and BatchNorm folding</summary>

I no longer had the original unfused source, so I reconstructed a C++ version that stores the full Conv1 output before running Depthwise, using the same weights and fixed-point types. Compared with the fused original in this repository, **281/281** predicted classes matched and **1,124/1,124** logits were bit-exact.

I used the same floating-point inputs for each model. I computed the logits from the inputs, weights and bias of the final dense layer and took the softmax probabilities from the model output. These results are from one CPU run with Keras 3.10.0 / TensorFlow 2.20.0 and Keras 2.14.0 / TensorFlow 2.14.1. The order of floating-point operations can affect the last few bits, so exact match counts can vary across environments.

| FP32 comparison | `argmax` matches | Bit-exact logits | Bit-exact softmax probabilities |
|---|---:|---:|---:|
| Original Keras 3 model vs. [Keras 2 rebuild](python/rebuild_and_verify.py) | 281/281 | 303/1,124 | 247/1,124 |
| Keras 2 before vs. after [BatchNorm folding](python/fold_bn.py) | 281/281 | 251/1,124 | 270/1,124 |
| Original Keras 3 model vs. folded model | 281/281 | 336/1,124 | 288/1,124 |

</details>

### Why did accuracy stay the same?

Only **trial 260** (zero-based) had a different prediction between FP32 and fixed point. The two highest scores were close enough to switch places. Here are the logits rounded to four decimal places.

| Model | Left hand (0) | Right hand (1) | Feet (2) | Tongue (3) | Prediction |
|---|---:|---:|---:|---:|---|
| FP32 | 0.7499 | −1.5293 | −0.0088 | **0.7640** | Tongue |
| Fixed-point C++ and FPGA (all builds) | **0.7451** | −1.5283 | −0.0264 | 0.7373 | Left hand |

The true class was **feet (2)**. FP32 ranked tongue first, while fixed-point C++ and the FPGA ranked left hand first. Both predictions were wrong.

---

## Original project

I've kept the original design, measurements and plans below. See the [optimized version](optimized/README.md) for the new switch settings and test commands.

Four-class motor-imagery EEG classification on a Nexys A7-100T FPGA. Three decoders are compared on BCI Competition IV 2a, and EEGNet is deployed on the board as an IP I wrote in Vitis HLS. Fusing the first two layers made it fit on-chip, and no accuracy was lost from the float model to the board.

Individual project for the Electronic Science Innovation Lab III course at SUSTech. I cleaned up and organized the code and uploaded it to GitHub in November 2026.

I made the conceptual diagrams in this README to explain how the design works, and I have already checked their technical details against the code. If you spot any mistakes, please let me know by opening an issue. I have also written up more of my thinking on the design in the [Issues](https://github.com/WeiyaoHu/EEGNet-on-FPGA/issues?q=is%3Aissue), including latency and resource breakdowns, the preprocessing pipeline, and what it would take to run the system in real time. I also translated my answers into English in the [Design Notes](docs/design_notes.md). Feel free to have a look.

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
| On-board accuracy | 76.51%, κ 0.687 on 281 blind-test trials. The predicted class (`argmax`) matched fixed-point C++ on 281/281 trials and [FP32 on 280/281](#why-did-accuracy-stay-the-same). |
| Single inference | ~18 M clock cycles, 0.181 s at 100 MHz |
| Layer fusion | IP BRAM 117% (does not fit) → 14% |
| EEGNet IP resources | 5,839 LUT (9.2%) · 6,635 FF (5.2%) · 19.5 BRAM (14.4%) · 117 DSP (48.8%) |
| Full system resources | 6,587 LUT (10.4%) · 7,372 FF (5.8%) · 27.5 BRAM (20.4%) · 118 DSP (49.2%) |
| Timing | Single 100 MHz clock domain, WNS −38 ns → +0.606 ns |
| End-to-end test | Received 281/281 UART replies with no timeouts. 450 s at 115200 baud → 70 s at 3 Mbaud |

### Vivado Reports (post-implementation)

![Utilization by hierarchy](docs/images/vivado_utilization.png)

![Timing summary](docs/images/vivado_timing.png)

<p align="center">
  <img src="docs/images/vivado_power.png" width="64%">
  <img src="docs/images/vivado_device.png" width="30%">
</p>

## Project Flow

![Project flow](docs/images/project_flow.png)

**Software (Python / TensorFlow / MNE)**
1. **Algorithm**: one preprocessing pipeline and three decoders (FBCSP-LDA, EEGNet, MB-EEGNet), trained and tested per subject. The deployed A01 single EEGNet reaches 76.51%.
2. **Deployment prep**: BatchNorm folded into the conv weights, input quantized to INT8 (scale ≈ 0.03, clipped at the 99.9th percentile of the training set), and the scale folded into the Conv1 weights so the board computes directly on INT8. Exports `weights.h` and golden test data.

**Hardware (Vitis HLS / Verilog / Vivado)**

3. **HLS design**: EEGNet written directly in HLS C++ (`eegnet.cpp`, ~120 lines) after hls4ml failed. The first synthesis needed 117% of the BRAM; fusing Conv1 and the depthwise layer brought it down to 14%.
4. **System integration**: ~550 lines of Verilog: UART frame protocol, control FSM, dual-port input BRAM, on-board argmax and confusion matrix, 7-segment display. Timing closed from WNS −38 ns to +0.6 ns at 100 MHz.
5. **On-board test**: the PC sends 281 test trials one by one; all succeed, with 76.51% accuracy and κ 0.687.

## Data and Software Side

![Data acquisition](docs/images/data_acquisition.png)

The dataset was recorded at Graz University of Technology: 22 EEG + 3 EOG channels at 250 Hz, cue-based imagined movements, one training session (`AxxT`) and one evaluation session (`AxxE`) per subject on different days. I use the 0.5–3.5 s window after the cue (750 samples), so each trial is a 22 × 750 input.

![Software side](docs/images/software_side.png)

- **Preprocessing**: artifact trials marked → 1 Hz high-pass + ICA removes eye artifacts → 4–40 Hz band-pass + average reference → epoching (marked trials dropped) → per-channel z-score. ICA and z-score are fit on `AxxT` only and applied to `AxxE`, so no test information leaks into training. Both filters are zero-phase (MNE's default IIR filtering runs forward and then backward over the whole continuous recording), so each sample also depends on future samples. This is fine for offline evaluation, but real-time use needs causal filters (see Next Steps).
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
- Fusion changes the loop order and keeps the same arithmetic. The [HLS C testbench](hls/eegnet_tb.cpp#L50-L52) checks the predicted class (`argmax`) against the FP32 reference. Both versions in the [bit-exact C++ comparison](#consistency-checks) already use fusion.

### Layer 3: Separable Convolution

![Layer 3](docs/images/layer3_separable.png)

### What Vitis HLS Did Automatically

I did not add any pipeline or unroll pragmas. The HLS synthesis report, the synthesis log and the generated Verilog show what the tool did on its own:

![Vitis HLS loop report](docs/images/hls_loops.png)

The BRAM / DSP / FF / LUT columns are HLS estimates; the post-implementation numbers are in Key Results.

- **Latency**: 18,056,128 cycles (0.181 s at 100 MHz). The fused Conv1 + depthwise function takes 99.7% of it.
- **Pipelining**: Vitis HLS automatically pipelined 7 loops across the network (in Conv1, the depthwise and separable layers, both pooling layers and the dense layer). Conv1's 125-tap loop runs at II = 1, but with a single multiplier, so the 8 output channels are computed one after another.
- **Unrolling**. HLS unrolled the 22-term inner loop in the depthwise layer and both 16-term inner loops in the separable layer. In the original code, I cast both operands to the 32-bit `acc_t` type before multiplying. HLS trimmed the widths automatically, but many multiplies (28 × 21 bits, for example) still exceeded the 25 × 18-bit signed multiplier in a DSP48E1. In the routed design, 52 wide multipliers used two DSPs each, or 104 in total. The Conv1 multiplier used just one DSP. The entire IP used 117.
- **Result**: Conv1 accounts for about 98% of the MACs, yet its eight output channels run sequentially. The depthwise and separable layers together take about 0.51% of inference time and use most of the DSPs.

### Why Not hls4ml

[hls4ml](https://github.com/fastmachinelearning/hls4ml) is an open-source tool that automatically converts a trained Keras / PyTorch model into HLS C++, which Vitis HLS then synthesizes into an inference circuit on the FPGA, so the network does not have to be written by hand. When I first tried hls4ml 0.8.1, I rebuilt the Keras 3 model in Keras 2 and manually folded BatchNorm. The numerical error relative to the float model was about 1e-7 at each step. I then ran into two problems.

1. For the (1, 125) convolution, hls4ml generates `ap_uint<125>` constants that Vitis HLS 2020.2, the only toolchain available, cannot compile.
2. hls4ml parsed the `depth_multiplier=2` depthwise layer as 8 output channels instead of 16, so even a compiled design would have been wrong.

So I wrote the network directly in HLS C++.

## Baud Rate Comparison

The PC sends the 16500 INT8 samples of each trial to the board over UART and reads back the prediction. The baud rate is selected with the switches. All three were run on the board over 281 trials, but the time at 921600 was not recorded, so that row is an estimate (UART transfer + 0.181 s inference + the ~0.013 s overhead measured at 3 Mbaud).

| Baud rate | Total for 281 trials | Per trial | Inference share |
|---|---|---|---|
| 115200 | ~450 s | ~1.60 s | ~11% |
| 921600 | not recorded (est. ~105 s) | est. ~0.37 s | est. ~48% |
| 3 Mbaud | ~70 s | ~0.25 s | ~72% |

At 115200 the UART takes almost 90% of each trial. At 3 Mbaud inference (0.181 s) already takes about 72% of the 0.25 s per trial, so further speed-up has to come from the IP itself.

## Next Steps

I implemented items 1 and 3 in the [optimized version](optimized/README.md). I took a different approach to item 2. Item 4 is still open.

1. **Parallel Conv1**: Conv1 accounts for about 98% of the MACs and about 99% of the inference latency. Vitis HLS automatically pipelines its 125-tap loop (one MAC per cycle, II = 1), but it does not unroll anything, so there is only one multiplier and the 8 output channels are computed one after another. At each (h, w), all 8 kernels read the same 125-sample input window, which is the same idea as the [shared-input parallelism in the Gomoku project](https://github.com/WeiyaoHu/GomokuAI-on-FPGA#nn-inference-engine-nntop). Unrolling the output-channel loop (co) broadcasts each input value to 8 multipliers, so all 8 channels are computed at once. From the cycle counts, this should cut the inference latency by about 7× (0.181 s → about 0.025 s, estimated).
2. **Reduce DSP usage**. I kept the same automatic unroll factors in the depthwise and separable layers and removed the unnecessary 32-bit casts before multiplication. I kept the accumulators at 32 bits. In both the depthwise layer and the depthwise part of the separable layer, multiplies that used to take two DSPs now take one each. The number of two-DSP multipliers dropped from 52 to 16, all in the pointwise step. Even with all eight Conv1 channels running in parallel, the IP went from 117 DSPs to 88.
3. **Overlap UART and inference**: the original PC sender waits for each reply before sending the next trial, so each trial takes transfer + inference. With two input buffers, the next trial can be received while the current one is being computed, and the time per trial would approach the slower of the two stages.
4. **Real-time operation**: preprocessing currently runs offline on the PC, and both filters are zero-phase (forward and backward), so they use future samples. The next step is to switch to causal filters and retrain, then move preprocessing onto the FPGA (causal IIR filters plus one fixed 22 × 22 matrix for ICA and the average reference), connect an EEG acquisition device, and classify with a sliding window for true end-to-end real-time inference.

## Repository Layout

```text
optimized/      optimized HLS, RTL, PC sender and tests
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
data/           BCI IV 2a description (desc_2a.pdf) and true labels; recordings via Releases
docs/           diagrams and board photos
```

**Data**: the labels and the official description are in `data/`. The 18 `.gdf` recordings (~605 MB) are attached to this repository's [Releases](https://github.com/WeiyaoHu/EEGNet-on-FPGA/releases) as `BCICIV_2a_gdf.zip`; see [data/README.md](data/README.md). The data set was recorded by Graz University of Technology for [BCI Competition IV](https://www.bbci.de/competition/iv/); please cite it if you use it.

## Controls

The table below applies to the original design. For 6 Mbaud on the [optimized version](optimized/README.md#run-the-a01e-test), set both SW1 and SW0 to ON.

| Input | Function |
|---|---|
| SW1 = 1 | 3 Mbaud |
| SW1 = 0, SW0 = 1 / 0 | 921600 / 115200 baud |
| CPU_RESET | Reset (press after changing the baud rate) |
| BTNC | Switch between RUN and REVIEW mode |
| BTNL / BTNR | REVIEW: select class (left hand / right hand / feet / tongue) |
| BTNU / BTND | REVIEW: select metric (Acc / Precision / Recall / F1) |

7-segment display: in RUN mode, digits 7–5 = trial id, digit 1 = prediction, digit 0 = true label (0 left hand, 1 right hand, 2 feet, 3 tongue). In REVIEW mode it shows the selected metric as XX.X%. LEDs show the predicted class while running.

## References

1. V. J. Lawhern et al., "EEGNet: a compact convolutional neural network for EEG-based brain–computer interfaces," *J. Neural Eng.*, 15(5), 056013, 2018.
2. G. A. Altuwaijri and G. Muhammad, "A Multibranch of Convolutional Neural Network Models for Electroencephalogram-Based Motor Imagery Classification," *Biosensors*, 12(1), 22, 2022.
3. K. K. Ang, Z. Y. Chin, H. Zhang and C. Guan, "Filter Bank Common Spatial Pattern (FBCSP) in Brain-Computer Interface," *IJCNN*, 2008.
4. C. Brunner, R. Leeb, G. R. Müller-Putz, A. Schlögl and G. Pfurtscheller, "BCI Competition 2008 – Graz data set A," 2008.
5. J. Duarte et al., "Fast inference of deep neural networks in FPGAs for particle physics," *JINST*, 13, P07027, 2018.
