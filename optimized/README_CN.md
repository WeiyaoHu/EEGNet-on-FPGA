# Nexys A7-100T 上的 EEGNet 优化版

[English](README.md) · [上板视频](../README_CN.md#上板视频对比) · [资源占用](../README_CN.md#性能与-fpga-资源对比) · [一致性检验](../README_CN.md#一致性检验)

- **Opt1** — 我在 [HLS](hls/eegnet.cpp) 里展开了 Conv1 的 8 个输出通道，缩减乘法器输入位宽，保留 32 位累加器。
- **Opt2** — 沿用 Opt1 的 IP，把串口提高到 6 Mbaud，加上 [Ping-Pong 双缓冲](rtl/top_eegnet.v#L64-L84)，让 FPGA 在推理时接收下一条数据。

| 版本 | 波特率 | `--window` | 单条推理（HLS 估计，100 MHz） | 281 条上板实测 |
|---|---|---|---:|---:|
| 原版 | 3 Mbaud | 1 · 逐条停等 | 180.56 ms | 67.45 s |
| Opt1 | 3 Mbaud | 1 · 逐条停等 | 22.89 ms | 22.48 s |
| Opt2 | 6 Mbaud | 1 · 逐条停等 | 22.89 ms | 17.98 s |
| Opt2 | 6 Mbaud | 2 · 最多两条在途 | 22.89 ms | 9.03 s |
| **Opt2** | **6 Mbaud** | **0 · 连续发送** | **22.89 ms** | **7.76 s** |

我用同一个 [Python 上位机](send.py) 计时，从发出第一帧到收到最后一条回包。连续发送三轮平均 **36.2 条/秒**，吞吐率是原版的 **8.69 倍**。其他配置各测一轮。

七轮测试中，每轮 UART 回传的预测类别（`argmax`）都与定点 C++ 一致（**281/281**），准确率均为 **76.51%**。

## 构建 Opt2

我用的是 Windows、Vitis HLS 和 Vivado 2020.2，目标器件为 `xc7a100tcsg324-1`。以下路径均相对于 `optimized/`。

1. **HLS** — 只添加 [`hls/eegnet.cpp`](hls/eegnet.cpp)，顶层函数设为 `eegnet`，时钟周期 10 ns。CFLAGS 填 `-std=c++0x -IC:/repo/EEGNet-on-FPGA/hls`，把路径换成[原版头文件目录](../hls/)。综合后导出到 IP Catalog。
2. **Vivado** — 添加 [`rtl/*.v`](rtl/)、[`../rtl/`](../rtl/) 下的 `debounce.v`、`div_seq.v`、`seg7_display.v` 和 [XDC 约束](../constraints/nexys_a7.xdc)。导入 IP 并命名为 `eegnet_0`，顶层设为 `top_eegnet`，生成比特流。

Opt2 整板使用 **7,384 个 LUT** 和 **89 个 DSP**，满足 100 MHz 时序要求。

## 复现 A01E 测试

把[预处理生成的数组](../python/export_golden.py)放在 `../python/golden/`，从 `optimized/` 目录运行以下命令。HLS 路径和串口号按本机情况修改。

```text
python -m pip install numpy pyserial
python frames.py
python compare.py --hls C:\Xilinx\Vitis_HLS\2020.2
```

[C++ 测试](sim/compare.cpp#L22-L33)逐位比较每条 trial 的 4 个 logits，原版和优化版的 **1,124 个 logits 全部逐位一致（bit-exact）**。上板时，[`--check-fixed`](send.py#L86-L89) 只核对 UART 返回的预测类别（`argmax`）。

通过 JTAG 加载 Opt2，将 **SW1 和 SW0 都拨到 ON**（6 Mbaud），每轮开始前按一下 **CPU RESET**。

```text
python send.py --port COM3 --baud 6000000 --window 0 --check-fixed
```

结果保存在 `build/`。Opt2 的 3、4、12 Mbaud 档（SW1/SW0 分别为 10、01、00）只做过[仿真](sim/tb.sv)。12 Mbaud 下请用 `--window 1` 或 `--window 2`。
