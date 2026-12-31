# EEGNet-on-FPGA

[English](README.md)

## 好消息，优化成功了！🎉

> [!TIP]
> 同一块 Nexys A7-100T 上，**端到端吞吐率提升至原来的 8.69 倍**。跑完 281 条 trial 从 **67.45 秒缩短到 7.76 秒**。我又单独上板验证了一次，确认**两版 FPGA 输出的 1,124 个 logits 全部逐位一致（bit-exact）**。

我顺着之前在 [Issue #2](https://github.com/WeiyaoHu/EEGNet-on-FPGA/issues/2) 里的回答（也记录在[设计笔记](docs/design_notes_CN.md)里）和 README [下一步](#下一步)里写的思路做了优化，把新旧两个版本都上板跑了一遍。

**[优化版源码和复现步骤](optimized/README_CN.md)** · [HLS C++](optimized/hls/eegnet.cpp) · [Verilog](optimized/rtl/) · [Python 上位机](optimized/send.py)

我先展开了 Conv1 的 8 个输出通道，缩减了乘法器输入位宽，保留 32 位累加器。只换 IP，仍用原来的 3 Mbaud 串口逐条收发，跑完 281 条的时间就从 67.45 秒降到了 **22.48 秒**。接着我把串口调到 6 Mbaud，加了 ping-pong buffer，让板子一边推理当前 trial，一边接收下一条，连续发送时降到了 **7.76 秒**。

### 上板视频对比

**两段视频均为原速播放（1×），未做倍速处理。**

看数码管左边三位的 trial 序号。

**优化版 · 连续发送 281 条**

https://github.com/user-attachments/assets/6665ddd9-6bc0-4fd1-bf57-6d79af760f07

**原版 · 逐条收发**（片段）

https://github.com/user-attachments/assets/7af8a1ac-8a60-4cc5-ae4f-a271cd08080b

**一些说明**：数码管左边三位是 trial 序号，右边两位依次是预测值和真实值（0 左手、1 右手、2 脚、3 舌头）。真实标签随数据帧一起发给 FPGA，但存在单独的寄存器里，不进入 EEGNet IP 的输入，只用于数码管显示和板上统计混淆矩阵。

### 性能与 FPGA 资源对比

| 同一块板，100 MHz | 原版 | 优化版 | 相对变化 |
|---|---:|---:|---:|
| PC → FPGA → PC，281 条总耗时 | 67.45 s | **7.76 s** | **吞吐率达原来的 8.69 倍** |
| 单次推理延迟（HLS） | 180.56 ms | **22.89 ms** | **加速 7.89 倍** |
| A01E 准确率 | 215/281（76.51%） | 215/281（76.51%） | 不变 |
| DSP | 118（49.17%） | **89（37.08%）** | **−24.58%** |
| LUT | 6,587（10.39%） | 7,384（11.65%） | +12.10% |
| FF | 7,372（5.81%） | 7,457（5.88%） | +1.15% |
| BRAM（36 Kb） | 27.5（20.37%） | 34（25.19%） | +23.64% |

我用同一个 [Python 上位机](optimized/send.py) 给各版发送相同的 281 条预处理数据，从发送第一条到收到最后一条回包计时。优化版连续发送取三轮平均值。单次推理延迟按 HLS 综合报告中的周期数折算。资源统计覆盖整板设计，括号内是占芯片总资源的比例。

## 一致性检验

**单独上板复测后，原版和优化版（Opt2）的 1,124 个 logits 全部逐位一致（共 20,232 位，0 位差异）。** A01E 的 281 条 trial 每条都有 4 个 softmax 前的得分（logits），一共是 281 × 4 = 1,124 个。我既核对了得分最高的类别（`argmax`），也逐位比较了每个得分（`bit-exact`）。

| 对比对象 | 预测类别（`argmax`）一致 | 18 位 logits 逐位一致（`bit-exact`） |
|---|---:|---:|
| 原版与优化版定点 C++ | 281/281 | **1,124/1,124** |
| 原版 FPGA 与 Opt2 FPGA | 281/281 | **1,124/1,124** |
| 原版 FPGA 与原版定点 C++ | 281/281 | **1,124/1,124** |
| Opt1、Opt2 FPGA 分别与优化版定点 C++ | 各 281/281 | 各 **1,124/1,124** |
| Opt2 逐条停等、最多两条在途、连续发送，三种模式两两比较 | 各 281/281 | 各 **1,124/1,124** |

**板上怎么测的？** 正式版 UART 只回传 trial 编号和预测类别，所以测速时只能核对 `argmax`。为了逐位比较，我复用了各版已经综合好的 EEGNet IP，单独生成了测试用的比特流。[原版](rtl/top_eegnet.v#L73-L76)和[优化版](optimized/rtl/top_eegnet.v#L86-L89)的顶层本来就存了 4 个得分，我把它们的 72 个有效位也加进了 UART 回包。

原版和 Opt1 用 3 Mbaud，Opt2 的三种模式都用 6 Mbaud。每轮都跑完 281 条，逐条核对编号、4 个得分的写入标记和 CRC-16，再用收到的得分重算 `argmax`。上面的用时和资源占用仍取自正式版。

**C++ 怎么比的？** 我给[原版](hls/eegnet.cpp)和[优化版](optimized/hls/eegnet.cpp)（展开 Conv1 的 8 个输出通道）输入同一批 INT8 数据，用 [C++ 对比程序](optimized/sim/compare.cpp#L22-L33)逐个核对输出。两版的输出类型都是 [`ap_fixed<18, 8>`](hls/eegnet.h#L42)，步长为 1/1024。和 FPGA 比较时，我还导出了每个 C++ 得分的 18 位原始值，直接和 UART 读回的位逐一核对。

### 定点得分和 FP32 有多接近？

定点 C++ 和 FPGA 与 FP32 的预测类别（`argmax`）均有 **280/281** 条一致。唯一不同的是 [260 号 trial](#为什么准确率没变)，两边都预测错了，所以准确率仍是 **215/281（76.51%）**。

定点和 FP32 的编码不同，我把定点得分还原成数值，再与 FP32 模型最后一个全连接层的输出比较。1,124 对 logits 中没有一对数值完全相等，平均绝对误差为 **0.01868**，其中 **1,059/1,124** 对相差不到 0.05。

比较**类别概率**时，我在 PC 上对定点 logits 做 softmax，再和 `logits_float.npy` 中保存的 [FP32 概率](python/export_golden.py#L180-L183)对比。平均绝对误差为 **0.236 个百分点**，其中 **1,072/1,124** 个概率值相差不到 1 个百分点。

**单独看输入量化。** 同一个 FP32 模型跑两遍，第一遍用原始浮点输入，第二遍把[输入量化到 INT8 再反量化回浮点](python/export_golden.py#L214-L219)。预测类别（`argmax`）**281/281** 一致。两次输出的 logits 和 softmax 概率都发生了变化，逐位一致（`bit-exact`）的数量均为 **0/1,124**。

<details>
<summary>查看层融合、Keras 模型重建和 BatchNorm 折叠的对照结果</summary>

最早的未融合源码没有保留。我用同样的权重和定点类型重建了一个先存完整 Conv1 输出、再算 Depthwise 的 C++ 版本。它和仓库里已做层融合的原版相比，预测类别 **281/281** 一致，logits **1,124/1,124** 逐位一致。

我用同一批原始浮点输入复测了模型转换的各个步骤。logits 由最后一个全连接层的输入、权重和偏置算出，softmax 概率直接取模型输出。以下是这次在 CPU 上测到的结果（Keras 3.10.0 / TensorFlow 2.20.0 和 Keras 2.14.0 / TensorFlow 2.14.1）。浮点运算顺序会影响末位，逐位一致的数量可能随运行环境改变。

| FP32 对照 | `argmax` 一致 | logits 逐位一致 | softmax 概率逐位一致 |
|---|---:|---:|---:|
| Keras 3 原模型与 [Keras 2 重建模型](python/rebuild_and_verify.py) | 281/281 | 303/1,124 | 247/1,124 |
| Keras 2 [折叠 BatchNorm](python/fold_bn.py) 前后 | 281/281 | 251/1,124 | 270/1,124 |
| Keras 3 原模型与折叠后的模型 | 281/281 | 336/1,124 | 288/1,124 |

</details>

### 为什么准确率没变？

只有 **260 号 trial**（从 0 开始编号）的定点预测和 FP32 不同。这条样本得分最高的两个类别很接近，定点计算后两者的排名互换了。下表保留四位小数。

| 模型 | 左手（0） | 右手（1） | 双脚（2） | 舌头（3） | 预测类别 |
|---|---:|---:|---:|---:|---|
| FP32 | 0.7499 | −1.5293 | −0.0088 | **0.7640** | 舌头 |
| 各版定点 C++ 和 FPGA | **0.7451** | −1.5283 | −0.0264 | 0.7373 | 左手 |

这条样本的真实类别是**双脚（2）**。FP32 预测为舌头，定点 C++ 和 FPGA 都预测为左手，两边都预测错了。

---

## 原版项目

下面保留了原版的设计过程、实测结果和当时的优化计划。优化版的拨码设置和测试命令见[新版说明](optimized/README_CN.md)。

在 Nexys A7-100T FPGA 上做四分类运动想象脑电解码。在 BCI Competition IV 2a 上比较了三种解码方法，并把 EEGNet 用 Vitis HLS 写成 IP 部署到板上。把前两层融合后网络才放得进片上，从浮点模型到板上没有精度损失。

这是南方科技大学《电子科学创新实验 III》课程的个人项目。代码于 2026 年 11 月整理后上传到 GitHub。

本文档中的概念图是我为说明设计思路而画的，技术细节均已对照代码核对。如有疏漏，欢迎通过 issue 指出。我在 [Issues](https://github.com/WeiyaoHu/EEGNet-on-FPGA/issues?q=is%3Aissue) 里也写了不少对设计的思考，包括延迟和资源的拆解、预处理流程，以及实现实时推理需要做哪些改动。我也把 issue 里我的回答放到了[设计笔记](docs/design_notes_CN.md)里，欢迎查看。

<p align="center">
  <img src="docs/images/board_demo.jpg" width="56%">
  <img src="docs/images/board.png" width="40%">
</p>

## 主要结果

| 项目 | 结果 |
|---|---|
| 数据集 | BCI Competition IV 2a：9 名被试，22 通道 EEG，4 类（左手 / 右手 / 双脚 / 舌头） |
| 算法（9 名被试平均） | FBCSP-LDA 66.10% · EEGNet 68.44% · MB-EEGNet 73.55%（κ 0.648） |
| 部署模型 | 被试 A01 的 EEGNet-8,2，约 3.5k 参数，输入 22 × 750 |
| 板上准确率 | 281 条盲测 trial 上为 76.51%，κ 0.687。预测类别（`argmax`）与定点 C++ 一致的有 281/281 条，[与 FP32 一致的有 280/281 条](#为什么准确率没变)。 |
| 单次推理 | 约 18 M 个时钟周期，100 MHz 下 0.181 s |
| 层融合 | IP 的 BRAM 占用 117%（放不下）→ 14% |
| EEGNet IP 资源 | 5,839 LUT（9.2%）· 6,635 FF（5.2%）· 19.5 BRAM（14.4%）· 117 DSP（48.8%） |
| 整个系统资源 | 6,587 LUT（10.4%）· 7,372 FF（5.8%）· 27.5 BRAM（20.4%）· 118 DSP（49.2%） |
| 时序 | 单一 100 MHz 时钟域，WNS −38 ns → +0.606 ns |
| 端到端测试 | 收到 281/281 条 UART 回复，0 超时。115200 波特率下 450 s → 3 Mbaud 下 70 s |

### Vivado 报告（实现后）

![按层次的资源占用](docs/images/vivado_utilization.png)

![时序总结](docs/images/vivado_timing.png)

<p align="center">
  <img src="docs/images/vivado_power.png" width="64%">
  <img src="docs/images/vivado_device.png" width="30%">
</p>

## 项目流程

![项目流程](docs/images/project_flow.png)

**软件侧（Python / TensorFlow / MNE）**
1. **算法**：一套预处理流程、三种解码方法（FBCSP-LDA、EEGNet、MB-EEGNet），逐被试训练和测试。最终部署的 A01 单个 EEGNet 准确率 76.51%。
2. **部署准备**：把 BatchNorm 折叠进卷积权重；输入量化为 INT8（scale ≈ 0.03，按训练集第 99.9 百分位截断），并把 scale 折进 Conv1 权重，使板上直接用 INT8 计算。导出 `weights.h` 和 golden 测试数据。

**硬件侧（Vitis HLS / Verilog / Vivado）**

3. **HLS 设计**：hls4ml 走不通后，直接用 HLS C++ 写 EEGNet（`eegnet.cpp`，约 120 行）。首次综合 BRAM 需要 117%，把 Conv1 和 depthwise 层融合后降到 14%。
4. **系统集成**：约 550 行 Verilog：UART 帧协议、控制状态机、双口输入 BRAM、板上 argmax 和混淆矩阵、数码管显示。100 MHz 下时序从 WNS −38 ns 修到 +0.6 ns。
5. **上板测试**：PC 逐条发送 281 条测试 trial，全部成功，准确率 76.51%，κ 0.687。

## 数据与软件侧

![数据采集](docs/images/data_acquisition.png)

数据集由格拉茨工业大学采集：22 通道 EEG + 3 通道 EOG，250 Hz，按提示做想象运动。每名被试有一个训练 session（`AxxT`）和一个评估 session（`AxxE`），在不同日期采集。我取提示后 0.5–3.5 s 的窗口（750 个采样点），所以每条 trial 是 22 × 750 的输入。

![软件侧](docs/images/software_side.png)

- **预处理**：标记伪迹 trial → 1 Hz 高通 + ICA 去眼电 → 4–40 Hz 带通 + 平均参考 → 截取 epoch（剔除已标记的伪迹 trial）→ 逐通道 z-score。ICA 和 z-score 只在 `AxxT` 上拟合，再直接用到 `AxxE` 上，测试集信息不会泄漏进训练。两次滤波都是零相位的（MNE 默认的 IIR 滤波对整段连续数据先正向、再反向各滤一遍），所以每个点都用到了未来的数据。离线评估这样做没有问题，但实时使用需要换成因果滤波（见下一步）。
- **三种方法，同一套流程**：FBCSP-LDA（8–30 Hz 分 5 个子频带，CSP 对数方差特征，shrinkage LDA）；EEGNet-8,2；MB-EEGNet（三个 EEGNet 分支，时间卷积核长度分别为 16、32、64）。
- **训练（EEGNet）**：在 `AxxT` 内部做分层 5 折交叉验证；Adam（学习率 1e-3）、batch 32、最多 200 个 epoch 并早停（patience 40）、dropout 0.5、max-norm、label smoothing 0.1。数据量小，有些训练会卡在随机水平附近，所以如果验证集准确率 < 0.45 或 κ < 0.10，就换随机种子重训该折（最多 10 次）。最终预测是 5 个折模型 softmax 的平均。
- **训练（MB-EEGNet）**：交叉验证、重训规则和集成方式相同；三个分支的 dropout 分别为 0.1 / 0.2 / 0.3，不用 label smoothing，最多 300 个 epoch，每折最多训练 5 次。

| 被试 | MB-EEGNet Acc / κ | EEGNet Acc / κ | FBCSP-LDA Acc / κ |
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
| **平均** | **73.55 / 0.648** | 68.44 / 0.579 | 66.10 / 0.548 |

**部署哪个模型**：MB-EEGNet 最准，但三个分支意味着更多参数和乘加运算。EEGNet 结构小而规整（卷积 + BN + ELU + 池化 + 全连接），好量化，也好用 HLS 写。5 折集成每条 trial 要做 5 次前向，所以我部署的是在整个 A01T 上训练的单个 EEGNet：76.51%，集成是 79.72%，用约 3 个点的准确率换来 1/5 的计算量和存储。

## 板上系统架构

![板上系统架构](docs/images/system_arch.png)

- **分工**：训练和预处理在 PC 上，神经网络推理在 FPGA 上。
- **PC → FPGA 帧**：`AA | 试次号 (2 B) | 标签 (1 B) | 16500 B INT8 | XOR`。真实标签只用于板上统计和显示，不进神经网络。
- **FPGA → PC 回复**：`55 | 试次号 (2 B) | 预测`，停等式。完整报告（Accuracy、Kappa、混淆矩阵）由 PC 计算。
- **`eegnet_ctrl` 状态机**：`S_HDR … S_LABEL → S_DATA → S_CSUM → S_RUN → S_WAIT → S_ARGMAX → S_CM → S_REPLY`。把 16500 字节写进输入 BRAM，用 `ap_start` 启动 IP，等 `ap_done`，对 4 个 logits 取 argmax，更新 4 × 4 混淆矩阵并回复。
- **输入 BRAM**：16500 × 8 bit 简单双口；A 口由状态机写，B 口由 IP 读，读延迟 1 拍。
- **时钟**：所有模块共用一个 100 MHz 时钟，只有外部 UART 和按键输入做了同步。

## EEGNet IP（Vitis HLS）

| 层 | 输出 |
|---|---|
| 输入，INT8 | 22 × 750 |
| Conv1 8 × (1, 125) + depthwise (22, 1) × 2，**融合**，ELU | 1 × 750 × 16 |
| AvgPool (1, 4) | 1 × 187 × 16 |
| Separable：depthwise (1, 16) + pointwise 1 × 1，ELU | 1 × 187 × 16 |
| AvgPool (1, 8) | 1 × 23 × 16 |
| Dense 368 → 4 | 4 个 logits |

定点类型：输入 `ap_int<8>`，激活 `ap_fixed<18,8>`，权重 `ap_fixed<16,4>`（Conv1 权重乘过输入 scale 后数值很小，单独用 `ap_fixed<20,2>`），累加器 `ap_fixed<32,12>`。每次推理约 16.9 M 次乘加，其中 Conv1 约占 98%。

### 第 1 层 + 第 2 层

![第 1 层和第 2 层](docs/images/layer1_layer2.png)

### 层融合

![层融合](docs/images/layer_fusion_cn.png)

- **为什么可行**：在时间步 *w*，depthwise 层只需要第 1 层在第 *w* 列的 22 × 8 个值，不需要第 1 层的全部输出。把时间放在最外层循环，第 1 层和第 2 层就能按时间步交替进行：*w* = 0 … 749，每次算出一列、用掉、丢弃。
- **不融合**：存下第 1 层全部输出，22 × 750 × 8 = 132,000 个值 → 317 个 BRAM 块，117%，放不下。
- **融合**：只存一列，22 × 8 = 176 个值 → 39 个 BRAM 块，14%。
- 层融合改变了循环顺序，计算内容不变。[HLS C 仿真程序](hls/eegnet_tb.cpp#L50-L52)比较的是定点模型和 FP32 参考模型的预测类别（`argmax`）。前面做[逐位比较（bit-exact）](#一致性检验)的原版和优化版定点 C++ 都已经做了层融合。

### 第 3 层：可分离卷积

![第 3 层](docs/images/layer3_separable.png)

### Vitis HLS 自动做了什么

我没有添加任何 pipeline 或 unroll 指令。HLS 综合报告、综合日志和生成的 Verilog 代码显示了工具自己做的优化：

![Vitis HLS 循环报告](docs/images/hls_loops.png)

表中 BRAM / DSP / FF / LUT 这几列是 HLS 的估计值，实现后的实际数字见主要结果。

- **延迟**：18,056,128 个周期（100 MHz 下 0.181 s），其中融合后的 Conv1 + depthwise 函数占 99.7%。
- **流水**：Vitis HLS 自动对网络中的 7 个循环做了流水（分布在 Conv1、depthwise 层、separable 层、两个池化层和全连接层）。Conv1 的 125 抽头循环达到 II = 1，但只有一个乘法器，8 个输出通道一个接一个地算。
- **展开**：HLS 自动展开了 depthwise 的 22 项和 separable 的两组 16 项内层循环。原版里，我在乘法前把两个操作数都转成了 32 位的 `acc_t`。HLS 虽然自动缩减了位宽，但仍有不少乘法（例如 28 × 21 位）超出单个 DSP48E1 的 25 × 18 位有符号乘法范围。Vivado 布线后的网表显示，52 个宽乘法器各用了 2 个 DSP，合计 104 个。Conv1 的乘法器只用了 1 个 DSP，整个 IP 用了 117 个。
- **结果**：Conv1 占约 98% 的乘加，8 个输出通道却是串行计算的。Depthwise 和 separable 两层合计只占约 0.51% 的推理时延，却用了大部分 DSP。

### 为什么不用 hls4ml

[hls4ml](https://github.com/fastmachinelearning/hls4ml) 是一个开源工具，能把训练好的 Keras / PyTorch 模型自动转换成 HLS C++ 代码，再由 Vitis HLS 综合成 FPGA 上的推理电路，省去手写网络。最开始试用 hls4ml 0.8.1 时，我把 Keras 3 模型在 Keras 2 中重建，又手动折叠了 BatchNorm。这两步与浮点模型的数值误差都在 1e-7 左右。之后遇到了两个问题。

1. 对 (1, 125) 卷积，hls4ml 会生成 `ap_uint<125>` 常量，而手头唯一的工具链 Vitis HLS 2020.2 编译不了。
2. hls4ml 把 `depth_multiplier=2` 的 depthwise 层解析成 8 个输出通道（实际应为 16），就算编译通过，网络也是错的。

所以我直接用 HLS C++ 写了网络。

## 波特率对比

PC 通过 UART 把每条 trial 的 16500 个 INT8 采样发给板子，再收回预测结果。用拨码开关切换三挡波特率。三挡都在板上跑过 281 条，但 921600 的用时没有记录，这一行是估算值（串口传输 + 0.181 s 推理 + 3 Mbaud 下测得的约 0.013 s 其他开销）。

| 波特率 | 281 条总耗时 | 平均每条 | 推理占比 |
|---|---|---|---|
| 115200 | 约 450 s | 约 1.60 s | 约 11% |
| 921600 | 未记录（估算约 105 s） | 估算约 0.37 s | 估算约 48% |
| 3 Mbaud | 约 70 s | 约 0.25 s | 约 72% |

115200 时串口占每条时间的近 90%；3 Mbaud 时推理（0.181 s）已占每条 0.25 s 的约 72%，再提速要从 IP 本身入手。

## 下一步

我后来在[优化版](optimized/README_CN.md)里实现了第 1、3 条。第 2 条换了做法，第 4 条还没做。

1. **Conv1 并行化**：Conv1 占约 98% 的乘加和约 99% 的推理延迟。Vitis HLS 自动对它的 125 抽头循环做了流水（每周期一次乘加，II = 1），但没有展开，所以只有一个乘法器，8 个输出通道一个接一个地算。在同一个 (h, w) 上，8 个卷积核读的是同一段 125 点的输入窗口，思路和[五子棋项目的共享输入并行](https://github.com/WeiyaoHu/GomokuAI-on-FPGA/blob/main/README_CN.md#nn-推理引擎nntop)一样：把输出通道循环（co）展开，每读一个输入就广播给 8 个乘法器，同时算出 8 个通道。按周期数估算，推理延迟可降低约 7 倍（0.181 s → 约 0.025 s，估算值）。
2. **减少 DSP 占用**。我保留了 depthwise 和 separable 原来的自动展开倍数，去掉了乘法前不必要的 32 位转换，累加器仍用 32 位。这样，depthwise 层和 separable 里的 depthwise 部分，原来需要 2 个 DSP 的乘法现在各用 1 个。双 DSP 乘法器从 52 个减到 16 个，剩下的都在 pointwise 部分。即使把 Conv1 展开到 8 路，整个 IP 的 DSP 占用也从 117 降到了 88。
3. **传输和推理重叠**：原版 PC 要等板子回复后才发下一个 trial，每条用时是传输加推理。用两块输入缓冲区轮流接收，就能在推理当前 trial 时同时接收下一个，每条用时接近两者中较慢的那一个。
4. **实时化**：预处理目前在 PC 上离线完成，而且两次滤波都是零相位（正向、反向各滤一遍）的，会用到未来的数据。下一步是换成因果滤波并重新训练，再把预处理放到 FPGA 上（因果 IIR 滤波，加上一个合并了 ICA 和平均参考的固定 22 × 22 矩阵），接入脑电采集设备，用滑动窗口分类，实现真正端到端的实时推理。

## 仓库结构

```text
optimized/      优化版 HLS、RTL、上位机和测试
algorithms/     A01–A09 上的 FBCSP-LDA、EEGNet、MB-EEGNet
                （EEGNet 脚本同时训练出部署用的 A01 模型）
python/         部署准备和 PC 端
  export_golden.py        预处理、INT8 标定、导出 golden 数据
  dump_weights.py         Keras 3 模型 → 权重数组
  rebuild_and_verify.py   在 Keras 2 中重建，并与 golden 对照
  fold_bn.py              把 BatchNorm 折叠进卷积层
  gen_weights_header.py   生成 hls/weights.h
  gen_tb_hw.py            生成 HLS 测试台的测试向量
  host_sender.py          通过 UART 发送 trial，打印报告
hls/            HLS C++ 版 EEGNet（eegnet.h / eegnet.cpp / weights.h）和 C 测试台
rtl/            top_eegnet、eegnet_ctrl、uart_rx、uart_tx、div_seq、seg7_display、debounce
constraints/    Nexys A7 管脚约束 + 多周期约束
sim/            系统 testbench、IP 行为模型、Icarus Verilog / xsim 脚本
data/           BCI IV 2a 说明文档（desc_2a.pdf）和真实标签；原始数据见 Releases
docs/           图片和板上照片
```

**数据**：标签和官方说明文档在 `data/` 里。18 个 `.gdf` 原始记录（约 605 MB）以 `BCICIV_2a_gdf.zip` 附在本仓库的 [Releases](https://github.com/WeiyaoHu/EEGNet-on-FPGA/releases) 中，详见 [data/README.md](data/README.md)。数据集由格拉茨工业大学为 [BCI Competition IV](https://www.bbci.de/competition/iv/) 采集，使用时请引用。

## 操作说明

下表对应原版。[优化版](optimized/README_CN.md#复现-a01e-测试)的 6 Mbaud 档需要把 SW1 和 SW0 都拨到 ON。

| 输入 | 功能 |
|---|---|
| SW1 = 1 | 3 Mbaud |
| SW1 = 0，SW0 = 1 / 0 | 921600 / 115200 波特率 |
| CPU_RESET | 复位（改波特率后要按一下） |
| BTNC | 在 RUN 和 REVIEW 模式间切换 |
| BTNL / BTNR | REVIEW 模式：选择类别（左手 / 右手 / 双脚 / 舌头） |
| BTNU / BTND | REVIEW 模式：选择指标（Acc / Precision / Recall / F1） |

数码管：RUN 模式下第 7–5 位是试次号，第 1 位是预测，第 0 位是真实标签（0 左手、1 右手、2 双脚、3 舌头）。REVIEW 模式下以 XX.X% 显示所选指标。运行时 LED 指示预测类别。

## 参考

1. V. J. Lawhern et al., "EEGNet: a compact convolutional neural network for EEG-based brain–computer interfaces," *J. Neural Eng.*, 15(5), 056013, 2018.
2. G. A. Altuwaijri and G. Muhammad, "A Multibranch of Convolutional Neural Network Models for Electroencephalogram-Based Motor Imagery Classification," *Biosensors*, 12(1), 22, 2022.
3. K. K. Ang, Z. Y. Chin, H. Zhang and C. Guan, "Filter Bank Common Spatial Pattern (FBCSP) in Brain-Computer Interface," *IJCNN*, 2008.
4. C. Brunner, R. Leeb, G. R. Müller-Putz, A. Schlögl and G. Pfurtscheller, "BCI Competition 2008 – Graz data set A," 2008.
5. J. Duarte et al., "Fast inference of deep neural networks in FPGAs for particle physics," *JINST*, 13, P07027, 2018.
