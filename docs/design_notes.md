# Design Notes

[中文](design_notes_CN.md)

These are my answers in this repository's [Issues](https://github.com/WeiyaoHu/EEGNet-on-FPGA/issues?q=is%3Aissue), translated from Chinese.

## Issue #1

Well, first of all, MB-EEGNet is a multi-branch EEGNet (an improved version of EEGNet). I had limited time when I did the project, and the main goal was to get it running, so I tried the more basic version, EEGNet, first. Also, the multi-branch EEGNet would probably use more on-chip resources. As for layer fusion, at the time it was also mainly meant to solve the problem of the intermediate results taking up too much space. I haven't estimated what order of magnitude your assumption would come to. The bottleneck is now the inference itself. I've been updating my README these past few days, and it explains this fairly clearly: inference currently takes about 70% of the time, and I said that parallelizing the eight kernels should cut the inference time a lot. I wrote these in my next steps.

## Issue #2

### Reply 1

Thanks for following up. I'm really happy to discuss technical questions. I'll answer your questions one by one, starting with the first one.

**Single-window inference latency**: One window is 22 channels × 750 samples (250 Hz, 3 s). The HLS synthesis report gives an IP latency of 18.06M cycles, which is about 0.181 s at 100 MHz. UART transfer takes about 0.055 s (calculated from the baud rate), and the remaining overhead is about 0.013 s (worked out from the difference). So together they add up to 0.249 s (measured) for one trial, which means going from the PC to the FPGA and back to the PC. After all of that, it moves on to the next trial. **The single-window inference latency is 0.181 s.** After fusion, Conv1 + Depthwise takes about 99.7% of the inference latency, and Conv1 alone is about 98% of the computation, so computing the 8 output channels in parallel can reduce the latency.

**Resource usage**: The board is a Nexys A7-100T (xc7a100tcsg324-1). The chip has 63,400 LUTs, 126,800 FFs, 135 BRAMs (36 Kb) and 240 DSPs. **After placement, the EEGNet IP itself uses 5,839 LUTs (9.2%), 6,635 FFs (5.2%), 19.5 BRAMs (14.4%) and 117 DSPs (48.8%).** With the UART, control logic and input buffer added, the whole design uses 6,587 LUTs (10.4%), 7,372 FFs (5.8%), 27.5 BRAMs (20.4%) and 118 DSPs (49.2%). I checked, and the DSP count is high mainly because the fixed-point multiplications are all wider than the 25×18 multiplier of a DSP48E1, so each multiplication needs 2 DSPs. The other thing is that I didn't specify any pipelining or parallelism in the C++; Vitis HLS did all of that automatically. When I checked, it turned out that it unrolled (parallelized) the depthwise and separable layers, which don't have much computation, while Conv1, which is 98% of the computation, wasn't parallelized at all. I can optimize my IP for this. And then, in the HLS C++ code I can also specify whether a particular variable or operation uses DSPs or LUTs. **So to sum up, this project still has a lot of room for improvement.**

**CGRA/ASIC route**: One thing I should point out is that the per-trial time I just mentioned (0.249 s in total from the PC to the FPGA and back to the PC) doesn't include preprocessing. Preprocessing is done offline on the PC. FPGA inference runs on my data after all the preprocessing is done. But I think real-time preprocessing is really worth trying. One option is real-time preprocessing on the PC, the other is real-time preprocessing on the FPGA (truly end-to-end). I think both are doable, and in the end it will probably come back to accuracy versus resources. For this part, I should first explain my **preprocessing pipeline:**

**Here is my preprocessing pipeline.** The data is subject A01 from BCI Competition IV 2a: 22 EEG channels plus 3 EOG channels at 250 Hz. The training set is A01T and the test set is A01E.

**For the training set A01T**, I first apply a 1 Hz high-pass filter to the whole continuous recording, then fit ICA on it (22 components), use the EOG channels to automatically find the components related to eye movements, and remove them. Next comes a 4–40 Hz band-pass filter, the EOG channels are dropped, and the 22 EEG channels are re-referenced to the average. Then I cut trials from 0.5–3.5 s after each cue (22 × 750) and throw away the trials marked as artifacts in the dataset. After that, I compute the mean and standard deviation of each channel over all training trials and apply z-score. Finally, I take the 99.9th percentile of |x| after z-score as the clipping value, which sets the INT8 quantization scale (about 0.0301).

**For the test set A01E**, no parameters are fitted again; everything reuses the training-set results. It gets the same 1 Hz high-pass filter, the ICA fitted on the training set is applied directly to remove the same components, then the same band-pass filter and average reference, trials are cut with the same time window (281 left after removing artifacts), z-scored with the training-set mean and standard deviation, and quantized to INT8 with the training-set scale. The deployed model is also trained only on A01T and has never seen A01E. The test labels are only used at the very end to compute accuracy.

**So all the parameters that need fitting (ICA, z-score and quantization) come from the training set only, and the test set just has them applied. There is no data leakage.**

On the test set, ICA, the average reference, z-score and quantization are all fixed per-sample operations that only use the current and earlier data. The only non-causal steps are the two filters (1 Hz high-pass and 4–40 Hz band-pass): they use MNE's default zero-phase IIR filtering, which runs over the whole continuous test recording (all of A01E) forward and then backward, so values inside a trial window are affected by data after the window. **For real-time classification, these two filters need to be replaced with forward-only causal filters, and the model needs to be retrained and its accuracy checked again.**

Finally, to answer your question "Under what conditions do you think the CGRA/ASIC route is worth it?": actually, I want to first try using the FPGA together with an EEG acquisition device to do real real-time inference: feed the raw EEG straight into the FPGA, and do causal preprocessing, windowing and EEGNet inference on the board, without relying on offline processing on the PC. Once the end-to-end real-time system works, I can decide from the actual accuracy, latency and power whether it's necessary to go the CGRA/ASIC route. After all, taping out a chip is expensive and slow, and once it's made it can't be changed.

### Reply 2

To explain "from the PC to the FPGA and back to the PC": for each trial, the PC sends the preprocessed INT8 data (22 × 750, plus the header, ID, label and checksum, 16,505 bytes in total) to the FPGA over UART. The FPGA writes the data into BRAM as it receives it, starts the EEGNet IP once the whole frame has arrived, and then sends the prediction (4 bytes) back to the PC. The PC only sends the next trial after it gets the reply. Transfer and inference don't overlap, so the three parts simply add up: UART transfer about 0.055 s (from the baud rate), inference about 0.181 s (HLS report), and other overhead about 0.013 s (from the difference), giving the measured total of about 0.249 s per trial.

### Reply 3

https://github.com/user-attachments/assets/7af8a1ac-8a60-4cc5-ae4f-a271cd08080b

The left side is the trial number, and the right side is the prediction and the true label (the two are kept strictly separate; they're only shown on the 7-segment display).

### Reply 4

I'll answer your second question later.

### Reply 5

Honestly, I want to try these optimizations on the board, but first I need to borrow a board of that model from a lab, since I returned it after finishing the project. Still, I estimate that after parallelizing, it should take about 23–24 ms at 100 MHz, 7–8 times faster than the current 181 ms. After doing this, I think it should be very reasonable: neither BRAM bandwidth nor the number of DSPs is the bottleneck (as long as the Conv1 weights are partitioned by output channel). After parallelizing, Conv1 should still take most of the latency. If I want to speed it up further, I can parallelize Conv1's 22 input channels too. At that point resources may become the bottleneck (not enough DSPs and not enough read ports on the input BRAM). If DSPs run short, I can try partial unrolling; if the read ports run short, I can change how the input is stored.

### Reply 6

Inside my IP, only the input is INT8; everything else is fixed point. I cast the factors to 32 bits before multiplying, so the synthesized multipliers (HLS trimmed them down to about 28 bits × 20 bits on its own) are wider than the 25×18 multiplier of a DSP48E1, and each one needs 2 DSPs. So right now it's about 0.5 MAC/DSP/cycle. I didn't think this through carefully at the time. Conv1 should really only need 8 × 13, which would give 1 MAC/DSP/cycle and save a lot of DSPs. I should be able to get the board, and I'll try it once I have it. If it's convenient, you could put the script in a gist; I'd like to take a look.

### Reply 7

No, I got part of that wrong. Conv1 itself uses very few DSPs. Most of the DSPs go to the depthwise and separable layers. Between them they have 52 multipliers that use 2 DSPs each, so that's 104 DSPs. As I mentioned earlier, I could unroll the loops in those two layers a bit less and unroll the output channel loop in Conv1. Even if I keep the same amount of unrolling in those two layers, I think I could get most of those multiplications down to one DSP each. That could give me 1 MAC/DSP/cycle.

### Reply 8

Just to clear up any confusion, even though I fused Conv1 and the depthwise layer, I can still look at the computation in each layer separately. You can see how this works in the [code](https://github.com/WeiyaoHu/EEGNet-on-FPGA/blob/main/hls/eegnet.cpp#L21-L47) and the [diagram](https://github.com/WeiyaoHu/EEGNet-on-FPGA/blob/main/docs/images/layer_fusion.png).

### Reply 9

I also checked the report. It turns out the multiplier in my current Conv1 implementation only uses one DSP. The inner loop runs at II = 1, so once the pipeline is full, it can sustain 1 MAC/DSP/cycle. Even though I cast both operands to 32 bits before multiplying, HLS automatically trimmed them down to 28 × 15 bits (8 × 13 effective bits), and Vivado ended up using just one DSP. For most of the multipliers in the depthwise and separable layers, though, the tools didn't manage to get them down to one DSP each.

### Reply 10

https://github.com/user-attachments/assets/6665ddd9-6bc0-4fd1-bf57-6d79af760f07

The optimizations worked! I unrolled the output channel loop in Conv1 and narrowed the operands going into the multipliers (so I ended up using fewer DSPs). I also bumped the baud rate up to 6 Mbaud and added a ping-pong buffer so I could overlap data transfer with inference. Compared with the previous version, inference alone is about 7.89× as fast according to the HLS report, and I measured an 8.69× increase in end-to-end throughput on the board. The predictions were exactly the same. I'll update the README first with the resource usage and test results, then open-source the code once I've cleaned it up a bit.
