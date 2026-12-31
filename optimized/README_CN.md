# Nexys A7-100T 上的 EEGNet 优化版

[English](README.md) · [上板视频和资源对比](../README_CN.md#上板视频对比)

我分两步做了优化，先看只换推理 IP 能快多少，再改串口和收发方式。所有测试都用同一块板、同一套 A01 权重和同一批预处理好的 281 条 A01E 数据，时钟为 100 MHz。

| 版本 | 收发方式 | 单条推理时延（HLS 估计） | 281 条实测总耗时 |
|---|---|---:|---:|
| 原版 | 3 Mbaud，等回包再发 | 180.56 ms | 67.45 s |
| Opt1 | 只换 IP，沿用原版 RTL 和 3 Mbaud 停等协议 | 22.89 ms | 22.48 s |
| Opt2，Window 1 | 6 Mbaud，等回包再发 | 22.89 ms | 17.98 s |
| Opt2，Window 2 | 6 Mbaud，最多两条在途 | 22.89 ms | 9.02 s |
| **Opt2，连续发送** | **6 Mbaud，连续写入** | **22.89 ms** | **7.77 s** |

表中各项测试都用了同一个 [Python 上位机](send.py)和相同的输入帧。从 PC 发送第一条数据开始计时，到收到最后一条回包为止，包含串口和上位机开销，预处理在计时前完成。连续发送测了三轮，其他配置各测一轮。

连续发送三轮分别用了 7.76587、7.77012 和 7.76935 秒，平均 **7.76845 秒**，吞吐率为 **36.2 条/秒**，摊到每条的完成间隔是 **27.65 ms**。同样在 6 Mbaud 下，如果每次只发一条、收到预测再发下一条，实测平均往返时间是 **64.00 ms**。

6 Mbaud、8N1 下，一帧 16,505 字节，理论传输时间是 27.51 ms。HLS 报告给出 2,289,242 个周期，按 100 MHz 折算为 22.89 ms。两项合计约 50.40 ms，停等实测多出的约 13.60 ms 暂记为额外系统开销。我还没有在板上对 IP 单独计时。

## 具体改动

- [Conv1](hls/eegnet.cpp#L20-L46)。我把 8 个输出通道的循环移到 125 个抽头的循环里面，再完全展开。每次读一个采样点，广播给 8 个乘法器。权重、累加器和列缓冲区都按输出通道分区。两版的抽头循环都达到了 II = 1。
- [定点乘法](hls/eegnet.cpp)。我去掉了乘法前不必要的位宽扩展，累加器仍用 32 位。虽然 Conv1 展开了，整板 DSP48E1 占用却从 118 个降到了 89 个。
- [输入缓冲区](rtl/top_eegnet.v#L64-L84)和[控制器](rtl/eegnet_ctrl.v#L43-L155)。两组 BRAM 各存 16,500 字节，IP 读一组时，串口可以往另一组写下一条数据。每组单独保存试次号和标签。接收端收齐一帧后翻转对应的 `filled` 位，控制器把最后一个回包字节交给发送端时更新 `consumed`。两位不相等表示该组仍被占用。
- [串口接收](rtl/uart_rx.v)、[串口发送](rtl/uart_tx.v)和[Python 上位机](send.py)。100 MHz 时钟下，6 Mbaud 平均每 bit 占 16⅔ 个周期。收发模块用相位累加器保留小数余量。连续发送时，后台线程持续发送数据，主线程同时接收并检查回包。

## 构建和仿真

我用的是 Windows、Vitis HLS 2020.2 和 Vivado 2020.2。下面的文件路径从仓库根目录算起。生成比特流不需要板子或数据集。

1. **Vitis HLS**。新建 Vivado IP 工程，选择 `xc7a100tcsg324-1`，时钟周期设为 10 ns。只添加优化版 [`optimized/hls/eegnet.cpp`](hls/eegnet.cpp) 作为设计源文件，顶层函数设为 `eegnet`。在 CFLAGS 中填写 `-std=c++0x -IC:/repo/EEGNet-on-FPGA/hls`，将示例路径换成存放 [`eegnet.h` 和 `weights.h`](../hls/) 的原版目录。运行 C 综合，选择 **Export RTL**，按 **IP Catalog** 格式导出。
2. **Vivado**。为同一器件新建 RTL 工程，添加 [`optimized/rtl/`](rtl/) 下的四个 Verilog 文件。原版 [`rtl/`](../rtl/) 只添加 `debounce.v`、`div_seq.v` 和 `seg7_display.v`。添加[原版 XDC 约束](../constraints/nexys_a7.xdc)。
3. 在 **IP Repositories** 中加入导出后含 `component.xml` 的目录。从 **IP Catalog** 添加 EEGNet，模块名设为 `eegnet_0`，生成输出文件。将工程顶层设为 `top_eegnet`，点击 **Generate Bitstream**。打开实现后的设计，查看时序和资源报告。

在 Vivado 中单独建一个仿真工程，加入第 2 步中的七个 Verilog 文件。将 [`sim/eegnet_0_bhv.v`](../sim/eegnet_0_bhv.v) 和 [`optimized/sim/tb.sv`](sim/tb.sv) 添加为仿真源文件。行为模型已经提供了 `eegnet_0` 模块，这个工程里不用再添加生成的 IP。将仿真顶层设为 `tb`，选择 **Run Behavioral Simulation**，再点击 **Run All**。控制台出现 `PASS: 4 baud rates` 表示测试通过。

测试台检查双缓冲读写、接收和推理重叠、按序回包、校验失败时拒收坏帧以及下一帧的恢复。四档波特率各做一次串口环回测试。

### 100 MHz 下的布局布线结果

| Opt2 构建版本 | LUT | FF | BRAM（36 Kb） | DSP | WNS | WHS |
|---|---:|---:|---:|---:|---:|---:|
| 上板实测和录像用的版本 | 7,377 | 7,457 | 34 | 89 | +0.425 ns | +0.035 ns |
| 从本目录重新构建 | 7,384 | 7,457 | 34 | 89 | +0.382 ns | +0.016 ns |

两次构建都满足时序约束。上面的实测数据来自第一次构建，重新生成的比特流还没上板复测。

## 复现 A01E 测试

1. 在[原版预处理脚本](../python/export_golden.py)里设置脑电记录、标签和已训练 A01 模型的路径，运行脚本生成数据。原始记录见[数据说明](../data/README.md)。[frames.py](frames.py) 默认从 `../python/golden/` 读取 `X_test_int8.npy`（281 × 22 × 750，有符号 INT8）和 `y_test.npy`（281 个标签，取值 1–4）。如果数组在其他目录，用 `python frames.py --golden 路径` 指定。
2. 从 `optimized/` 目录执行下面的命令。生成数据帧需要 NumPy，串口收发需要 pySerial。[compare.py](compare.py) 调用 Vitis HLS 2020.2 自带的 MinGW 编译器，请换成本机安装路径。

```text
python -m pip install numpy pyserial
python frames.py
python compare.py --hls C:\Xilinx\Vitis_HLS\2020.2
```

3. 通过 JTAG 加载比特流。6 Mbaud 档把 **SW1 和 SW0 都拨到 ON**，按一下 CPU RESET，运行期间保持拨码不变。把下面的 COM3 换成板子的 USB UART 端口。

```text
python send.py --port COM3 --baud 6000000 --window 0 --check-fixed
```

`--window 0` 连续发送，`--window 1` 每次等回包再发，`--window 2`（默认）最多允许两条在途。每轮开始前复位。每次运行在 `build/` 下生成一份 CSV，记录试次号、预测类别、累计耗时和回包间隔。`--check-fixed` 会逐条核对预测类别和 `build/fixed.csv`。如果跳过 `compare.py`，就去掉这个选项。更换输入或权重后需要重新生成参考结果。

测原版和 Opt1 时，我也把两个开关都拨到 ON，用 `python send.py --port COM3 --baud 3000000 --window 1 --check-fixed` 逐条收发。这两个版本在该拨码下都是 3 Mbaud。下表仅适用于 Opt2。

| SW1 | SW0 | Mbaud | 验证范围 |
|---|---|---:|---|
| ON | ON | 6 | 上板和仿真 |
| ON | OFF | 3 | 仿真 |
| OFF | ON | 4 | 仿真 |
| OFF | OFF | 12 | 仅仿真，限用 Window 1 或 2 |

输入帧为 `AA | 试次号（2 字节，大端）| 标签 | 16,500 个采样值 | XOR`。XOR 从试次号算到最后一个采样值。回包为 `55 | 试次号 | 预测类别`。校验错误或标签非法时，控制器跳过推理，类别字段返回 `FF`。LED15 锁存错误。缓冲区溢出后，接收端会停收，需停止发送、等待已排队的字节发完，再复位重试。

## 一致性验证

[C++ 对照测试](sim/compare.cpp)逐条比较 4 个定点 logits，**1,124 个输出全部逐位一致**。上板后，我核对了 UART 回传的预测类别。原版、Opt1 和 Opt2 共测了七轮，每轮都有 **281/281 条预测与定点 C++ 一致**，正确分类 **215/281 条（76.51%）**。与 FP32 参考模型相比，**280/281 条类别一致**。唯一的差异是编号 260（从 0 开始），FP32 预测 3，两个定点版本都预测 0，真实类别为 2。
