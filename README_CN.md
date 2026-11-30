# EEGNet-on-FPGA

[English](README.md)

在 Nexys A7-100T FPGA 上做四分类运动想象脑电解码。在 BCI Competition IV 2a 上比较了三种解码方法，并把 EEGNet 用 Vitis HLS 写成 IP 部署到板上。把前两层融合后网络才放得进片上，从浮点模型到板上没有精度损失。

这是南方科技大学《电子科学创新实验 III》课程的个人项目。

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
| 板上准确率 | 281 条盲测 trial 上 76.51%，κ 0.687，与 FP32 模型和 HLS C 仿真相同 |
| 单次推理 | 约 18 M 个时钟周期，100 MHz 下 0.181 s |
| 层融合 | IP 的 BRAM 占用 117%（放不下）→ 14% |
| 整个系统资源 | 6,587 LUT（10.4%）· 7,372 FF（5.8%）· 27.5 BRAM（20.4%）· 118 DSP（49.2%） |
| 时序 | 单一 100 MHz 时钟域，WNS −38 ns → +0.606 ns |
| 端到端测试 | 281/281 条成功，0 超时；115200 波特率下 450 s → 3 Mbaud 下 70 s |

## 项目流程

![项目流程](docs/images/project_flow.png)

**软件侧（Python / TensorFlow / MNE）**
1. **算法**：一套预处理流程、三种解码方法（FBCSP-LDA、EEGNet、MB-EEGNet），逐被试训练和测试。最终部署的 A01 单个 EEGNet 准确率 76.51%。
2. **部署准备**：把 BatchNorm 折叠进卷积权重；输入量化为 INT8（scale ≈ 0.03，按训练集第 99.9 百分位截断），并把 scale 折进 Conv1 权重，使板上直接用 INT8 计算。导出 `weights.h` 和 golden 测试数据。INT8 输入与浮点模型 100% 一致。

**硬件侧（Vitis HLS / Verilog / Vivado）**

3. **HLS 设计**：hls4ml 走不通后，直接用 HLS C++ 写 EEGNet（`eegnet.cpp`，约 120 行）。C 仿真与浮点模型 100% 一致。首次综合 BRAM 需要 117%，把 Conv1 和 depthwise 层融合后降到 14%。
4. **系统集成**：约 550 行 Verilog：UART 帧协议、控制状态机、双口输入 BRAM、板上 argmax 和混淆矩阵、数码管显示。100 MHz 下时序从 WNS −38 ns 修到 +0.6 ns。
5. **上板测试**：PC 逐条发送 281 条测试 trial，全部成功，准确率 76.51%，κ 0.687。

每一步都和浮点模型逐条对照：浮点模型 76.51% → 输入量化为 INT8（模型仍为浮点）76.51% → HLS 定点 C 仿真 100% 一致 → 系统仿真 → 板上 76.51%。

## 数据与软件侧

![数据采集](docs/images/data_acquisition.png)

数据集由格拉茨工业大学采集：22 通道 EEG + 3 通道 EOG，250 Hz，按提示做想象运动。每名被试有一个训练 session（`AxxT`）和一个评估 session（`AxxE`），在不同日期采集。我取提示后 0.5–3.5 s 的窗口（750 个采样点），所以每条 trial 是 22 × 750 的输入。

![软件侧](docs/images/software_side.png)

- **预处理**：剔除伪迹 trial → ICA 去眼电 → 4–40 Hz 带通 + 平均参考 → 截取 epoch → 逐通道 z-score。ICA 和 z-score 只在 `AxxT` 上拟合，再直接用到 `AxxE` 上，测试集信息不会泄漏进训练。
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

![层融合](docs/images/layer_fusion.png)

- **为什么可行**：在时间步 *w*，depthwise 层只需要第 1 层在第 *w* 列的 22 × 8 个值，不需要第 1 层的全部输出。把时间放在最外层循环，第 1 层和第 2 层就能按时间步交替进行：*w* = 0 … 749，每次算出一列、用掉、丢弃。
- **不融合**：存下第 1 层全部输出，22 × 750 × 8 = 132,000 个值 → 317 个 BRAM 块，117%，放不下。
- **融合**：只存一列，22 × 8 = 176 个值 → 39 个 BRAM 块，14%。
- 计算量和速度不变，只是循环顺序变了；C 仿真结果完全相同。

### 第 3 层：可分离卷积

![第 3 层](docs/images/layer3_separable.png)

### 为什么不用 hls4ml

我先试了 hls4ml 0.8.1。把 Keras 3 模型在 Keras 2 中重建、手动折叠 BatchNorm，这两步都与浮点模型一致（误差约 1e-7），但后面卡在两个问题上：

1. 对 (1, 125) 卷积，hls4ml 会生成 `ap_uint<125>` 常量，而手头唯一的工具链 Vitis HLS 2020.2 编译不了。
2. hls4ml 把 `depth_multiplier=2` 的 depthwise 层解析成 8 个输出通道（实际应为 16），就算编译通过，网络也是错的。

所以我直接用 HLS C++ 写了网络，既绕开了这两个问题，也才能做层融合。仓库没有收录 hls4ml 转换脚本；Keras 2 重建和 BN 折叠的脚本放在 `python/` 里，因为 HLS 版本也要用到它们。

## 波特率对比

PC 通过 UART 把每条 trial 的 16500 个 INT8 采样发给板子，再收回预测结果。用拨码开关切换三挡波特率，281 条实测：

| 波特率 | 281 条总耗时 | 平均每条 | 推理占比 |
|---|---|---|---|
| 115200 | 约 450 s | 约 1.60 s | 约 11% |
| 921600 | 约 90 s | 约 0.32 s | 约 57% |
| 3 Mbaud | 约 70 s | 约 0.25 s | 约 72% |

115200 → 921600，总耗时缩短到 1/5，此时瓶颈在串口传输；921600 → 3 Mbaud 只快了约 22%，因为每条 0.25 s 里推理（0.181 s）已经占了约 72%。再提速要从 IP 本身入手。

## 下一步

以下想法尚未实现。

1. **Conv1 并行化**：思路和[五子棋项目的共享输入并行](https://github.com/WeiyaoHu/GomokuAI-on-FPGA/blob/main/README_CN.md#nn-推理引擎nntop)一样。Conv1 占约 98% 的乘加；在同一个 (h, w) 上，8 个卷积核读的是同一段 125 点的输入窗口，而现在是顺序循环，一次只算一个核。把输出通道循环（co）展开后，每读一个输入就广播给 8 个乘法器，同时算出 8 个输出通道。在 HLS 里不用手写 8 个实体，只需对 co 循环加 `UNROLL`，并把 `conv1_w` 和列缓冲 `col` 按 co 维拆分（`ARRAY_PARTITION`）。8 个累加结果写进 `col`：拆分后一拍就能写完，即使串行写也只要 8 个周期，远少于下一行 125 个周期的计算，可以和下一行重叠。输入 BRAM 仍是每周期读一个数，结构不用改；多出的 7 个乘法器 DSP 余量也足够（整板 DSP 49.2%）。Conv1 的周期数理论上缩短到约 1/8，单次推理有望从 0.181 s 降到约 0.03 s（粗略估算）。
2. **去掉浮点运算**：
   - ELU 的 exp 目前用 `expf` 浮点计算，会综合出浮点运算核，占用较多 LUT 和 DSP。ELU 只在 x ≤ 0 时用到 exp(x) − 1，取值在 (−1, 0]，可以换成查找表或分段线性近似，全程定点。
   - 权重从 16–20 位定点量化到 INT8（逐通道 scale），做法与[五子棋的 INT8 量化](https://github.com/WeiyaoHu/GomokuAI-on-FPGA/blob/main/README_CN.md#cnn-与-int8-量化)类似，量化后需要重新验证准确率。
   - 省下的 LUT 和 DSP 可以留给上面的并行化。

## 仓库结构

```text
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
vivado/         Vivado 批处理构建脚本
data/           BCI IV 2a 说明文档（desc_2a.pdf）和真实标签；原始数据见 Releases
docs/           图片和板上照片
```

**数据**：标签和官方说明文档在 `data/` 里。18 个 `.gdf` 原始记录（约 605 MB）以 `BCICIV_2a_gdf.zip` 附在本仓库的 [Releases](https://github.com/WeiyaoHu/EEGNet-on-FPGA/releases) 中，详见 [data/README.md](data/README.md)。数据集由格拉茨工业大学为 [BCI Competition IV](https://www.bbci.de/competition/iv/) 采集，使用时请引用。

脚本开头用的是 Windows 绝对路径，运行前请修改。Xilinx 工具不接受含空格的路径。

## 构建与运行

1. **算法**：把原始数据解压到 `data/BCICIV_2a_gdf/`，修改数据路径，然后运行 `algorithms/` 里的脚本。
2. **模型准备**（`python/`）：`export_golden.py` → `dump_weights.py`（Keras 3 环境）→ `rebuild_and_verify.py` → `fold_bn.py` → `gen_weights_header.py` → `gen_tb_hw.py`（Keras 2 环境）。
3. **HLS**：在 Vitis HLS 2020.2 中新建工程，顶层函数 `eegnet`，源文件 `hls/eegnet.cpp`，测试台 `hls/eegnet_tb.cpp` 加上 `gen_tb_hw.py` 生成的 `tb_data/` 文件夹，器件 `xc7a100tcsg324-1`，时钟 10 ns。依次运行 C 仿真、C 综合，再导出 IP（Vivado IP catalog 格式）。
4. **Vivado**：把导出的 IP 解压到构建目录的 `ip_repo/eegnet/`，在该目录运行 `vivado -mode batch -source <repo>/vivado/build_vivado.tcl`（设 `DO_IMPL=1` 生成比特流）。
5. **上板**：烧录比特流，用拨码开关选波特率，按 CPU_RESET，然后运行 `python python/host_sender.py --port COMx --baud 3000000`。

## 操作说明

| 输入 | 功能 |
|---|---|
| SW1 = 1 | 3 Mbaud |
| SW1 = 0，SW0 = 1 / 0 | 921600 / 115200 波特率 |
| CPU_RESET | 复位（改波特率后要按一下） |
| BTNC | 在 RUN 和 REVIEW 模式间切换 |
| BTNL / BTNR | REVIEW 模式：选择类别（左手 / 右手 / 双脚 / 舌头） |
| BTNU / BTND | REVIEW 模式：选择指标（Acc / Precision / Recall / F1） |

数码管：RUN 模式下第 7–5 位是试次号，第 1 位是预测，第 0 位是真实标签（0 左手、1 右手、2 双脚、3 舌头）。REVIEW 模式下以 XX.X% 显示所选指标。运行时 LED 指示预测类别。
