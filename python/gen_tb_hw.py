"""Write C-simulation test vectors for the HLS testbench:
  tb_input_features.dat      16500 INT8 values per line (h*W + w)
  tb_output_predictions.dat  4 float softmax values per line
  tb_labels.dat              label 0..3 per line
"""
import os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden")
TB = "D:/fpga_build/eegnet_hw/tb_data"
os.makedirs(TB, exist_ok=True)

N_TB = int(os.environ.get("N_TB", "60"))   # number of test trials

# INT8 input, as the IP receives it (scale is folded into the conv1 weights)
X = np.load(os.path.join(GOLDEN, "X_test_int8.npy"))
logits = np.load(os.path.join(GOLDEN, "logits_float.npy"))
y = np.load(os.path.join(GOLDEN, "y_test.npy"))
n = min(N_TB, len(X))

with open(os.path.join(TB, "tb_input_features.dat"), "w") as fi, \
     open(os.path.join(TB, "tb_output_predictions.dat"), "w") as fp, \
     open(os.path.join(TB, "tb_labels.dat"), "w") as fl:
    for i in range(n):
        fi.write(" ".join(str(int(v)) for v in X[i].ravel()) + "\n")
        fp.write(" ".join(f"{v:.6f}" for v in logits[i]) + "\n")
        fl.write(f"{int(y[i]) - 1}\n")     # 1..4 -> 0..3

print(f"已写 {n} 条测试向量 -> {TB}")
print(f"前 {n} 条浮点模型准确率: {np.mean(np.argmax(logits[:n],axis=1)==(y[:n]-1))*100:.2f}%")
