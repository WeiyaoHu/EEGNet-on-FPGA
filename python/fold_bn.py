"""Fold BatchNorm into the preceding convolutions and check against golden data.

Per output channel c:
  s_c  = gamma_c / sqrt(var_c + eps)
  W'   = W * s_c
  b'_c = beta_c - mean_c * s_c   (the original convs have no bias)

  Conv2D(1,125,1,8)          -> BN(8):   output channel is the last kernel axis
  DepthwiseConv2D(22,1,8,2)  -> BN(16):  output channel c = in*2 + m
  SeparableConv2D            -> BN(16):  folded into the pointwise kernel

Result: Conv2D -> DepthwiseConv2D -> ELU -> AvgPool(1,4)
        -> SeparableConv2D -> ELU -> AvgPool(1,8) -> Flatten -> Dense.
Writes eegnet_a01_folded.h5. Run in the Keras 2 environment.
"""
import os
os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')
import numpy as np
import tensorflow as tf
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import (Conv2D, DepthwiseConv2D, Activation,
                                      AveragePooling2D, Flatten, Dense, SeparableConv2D)

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden")
N_CHANS, SAMPLES, N_CLASSES = 22, 750, 4

src = tf.keras.models.load_model(os.path.join(HERE, "eegnet_a01_keras2.h5"))
L = {lyr.name: lyr for lyr in src.layers}
def by_type(t):
    return [lyr for lyr in src.layers if type(lyr).__name__ == t]

conv      = by_type('Conv2D')[0]
dwconv    = by_type('DepthwiseConv2D')[0]
sepconv   = by_type('SeparableConv2D')[0]
dense     = by_type('Dense')[0]
bns       = by_type('BatchNormalization')   # [bn_conv, bn_dw, bn_sep]

def bn_scale_shift(bn):
    gamma, beta, mean, var = bn.get_weights()
    eps = bn.get_config().get('epsilon', 1e-3)
    s = gamma / np.sqrt(var + eps)
    return s, beta - mean * s      # per-channel scale and shift

# ---- Conv2D + BN ----
s, sh = bn_scale_shift(bns[0])                       # len 8
Kc = conv.get_weights()[0].copy()                    # (1,125,1,8)
Kc = Kc * s.reshape(1, 1, 1, -1)
bc = sh.copy()                                       # (8,)

# ---- DepthwiseConv2D + BN (output channel c = in*dm + m) ----
s, sh = bn_scale_shift(bns[1])                       # len 16
Kd = dwconv.get_weights()[0].copy()                  # (22,1,8,2)
dm = Kd.shape[3]
s_dw = s.reshape(Kd.shape[2], dm)                    # (8,2): [in, m]
Kd = Kd * s_dw.reshape(1, 1, Kd.shape[2], dm)
bd = sh.copy()                                       # (16,)

# ---- SeparableConv2D + BN (folded into pointwise) ----
s, sh = bn_scale_shift(bns[2])                       # len 16
Kdw_s, Kpw_s = sepconv.get_weights()[0].copy(), sepconv.get_weights()[1].copy()
# depthwise (1,16,16,1) unchanged; pointwise (1,1,16,16) scaled per output channel
Kpw_s = Kpw_s * s.reshape(1, 1, 1, -1)
bs = sh.copy()                                       # (16,)

# ---- Dense unchanged ----
Wdense, bdense = dense.get_weights()

# ---- Folded model ----
folded = Sequential([
    Conv2D(8, (1, 125), padding='same', input_shape=(N_CHANS, SAMPLES, 1), use_bias=True),
    DepthwiseConv2D((N_CHANS, 1), depth_multiplier=dm, use_bias=True),
    Activation('elu'),
    AveragePooling2D((1, 4)),
    SeparableConv2D(16, (1, 16), padding='same', use_bias=True),
    Activation('elu'),
    AveragePooling2D((1, 8)),
    Flatten(),
    Dense(N_CLASSES, activation='softmax'),
])
folded.get_layer(index=0).set_weights([Kc, bc])
folded.get_layer(index=1).set_weights([Kd, bd])
folded.get_layer(index=4).set_weights([Kdw_s, Kpw_s, bs])
folded.get_layer(index=8).set_weights([Wdense, bdense])

# ---- Check against golden ----
X = np.load(os.path.join(GOLDEN, "X_test_float.npy"))
logits_golden = np.load(os.path.join(GOLDEN, "logits_float.npy"))
pred_golden = np.load(os.path.join(GOLDEN, "pred_float.npy"))
y = np.load(os.path.join(GOLDEN, "y_test.npy"))
X_nn = np.expand_dims(X, -1).astype(np.float32)

logits_f = folded.predict(X_nn, verbose=0)
pred_f = np.argmax(logits_f, axis=1)
max_diff = float(np.max(np.abs(logits_f - logits_golden)))
agree = float(np.mean(pred_f == pred_golden))
acc = float(np.mean(pred_f == (y - 1)))
print(f"BN 折叠后 vs golden: logits最大误差={max_diff:.2e}, "
      f"预测一致率={agree*100:.2f}%, 准确率={acc*100:.2f}%")

if max_diff < 1e-3 and agree == 1.0:
    print("[OK] BN 折叠等价")
    out = os.path.join(HERE, "eegnet_a01_folded.h5")
    folded.save(out)
    print(f"已保存 -> {out}")
else:
    print("[FAIL] 折叠后不等价, 需检查通道映射")
