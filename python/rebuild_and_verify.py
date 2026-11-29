"""Rebuild EEGNet in Keras 2 from eegnet_a01_weights.npz, check the logits
against golden data, and save eegnet_a01_keras2.h5 (input to fold_bn.py).
Run in the Keras 2 environment.
"""
import os, json
os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')
import numpy as np
import tensorflow as tf
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import (Conv2D, BatchNormalization, DepthwiseConv2D,
                                      Activation, AveragePooling2D, Flatten,
                                      Dense, Dropout, SeparableConv2D)

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden")

import keras
print("TF:", tf.__version__, "| Keras:", keras.__version__)

# ---- Same architecture as the training script (constraints omitted, not needed for inference) ----
N_CHANS, SAMPLES, N_CLASSES = 22, 750, 4

def build_eegnet():
    return Sequential([
        Conv2D(8, (1, 125), padding='same', input_shape=(N_CHANS, SAMPLES, 1), use_bias=False),
        BatchNormalization(),
        DepthwiseConv2D((N_CHANS, 1), use_bias=False, depth_multiplier=2),
        BatchNormalization(),
        Activation('elu'),
        AveragePooling2D((1, 4)),
        Dropout(0.5),
        SeparableConv2D(16, (1, 16), use_bias=False, padding='same'),
        BatchNormalization(),
        Activation('elu'),
        AveragePooling2D((1, 8)),
        Dropout(0.5),
        Flatten(),
        Dense(N_CLASSES, activation='softmax'),
    ])

model = build_eegnet()

# ---- Load weights ----
npz = np.load(os.path.join(HERE, "eegnet_a01_weights.npz"))
weights = [npz[f"w{i}"] for i in range(len(npz.files))]
model_weight_shapes = [w.shape for w in model.get_weights()]
assert len(weights) == len(model_weight_shapes), \
    f"权重数不匹配: npz {len(weights)} vs 模型 {len(model_weight_shapes)}"
for i, (a, b) in enumerate(zip(weights, model_weight_shapes)):
    assert a.shape == b, f"w{i} 形状不匹配: npz {a.shape} vs 模型 {b}"
model.set_weights(weights)
print(f"已载入 {len(weights)} 个权重数组, 形状全部匹配")

# ---- Check against golden ----
X = np.load(os.path.join(GOLDEN, "X_test_float.npy"))          # (N,22,750)
logits_golden = np.load(os.path.join(GOLDEN, "logits_float.npy"))
pred_golden = np.load(os.path.join(GOLDEN, "pred_float.npy"))
y = np.load(os.path.join(GOLDEN, "y_test.npy"))

X_nn = np.expand_dims(X, -1).astype(np.float32)
logits_rebuilt = model.predict(X_nn, verbose=0)
pred_rebuilt = np.argmax(logits_rebuilt, axis=1)

max_abs_diff = float(np.max(np.abs(logits_rebuilt - logits_golden)))
pred_agree = float(np.mean(pred_rebuilt == pred_golden))
acc_rebuilt = float(np.mean(pred_rebuilt == (y - 1)))

print("\n=== 重建模型 vs golden ===")
print(f"  logits 最大绝对误差: {max_abs_diff:.2e}")
print(f"  预测一致率:          {pred_agree*100:.2f}%")
print(f"  重建模型 A01E 准确率: {acc_rebuilt*100:.2f}%")

if max_abs_diff < 1e-4 and pred_agree == 1.0:
    print("  [OK] 重建模型与原 Keras3 模型数值一致")
else:
    print("  [WARN] 存在差异, 检查权重顺序和层配置")

# ---- Save Keras 2 .h5 ----
h5_path = os.path.join(HERE, "eegnet_a01_keras2.h5")
model.save(h5_path)
print(f"\n已保存 Keras2 模型 -> {h5_path}")
