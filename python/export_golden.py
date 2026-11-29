"""Reproduce the training preprocessing for A01, check the deployed model, and
export golden data for the hardware flow.

  - A01T: fit ICA and z-score statistics; A01E: apply them, align labels after
    artifact rejection.
  - Load the A01 fullrun.keras model and check accuracy / kappa on A01E.
  - Calibrate symmetric per-tensor INT8 input quantization (clip at a high
    percentile of |x| on A01T).

Writes golden/:
  X_test_float.npy  (N, 22, 750)  preprocessed float input
  X_test_int8.npy   (N, 22, 750)  INT8 input sent to the FPGA
  y_test.npy        (N,)          labels 1..4
  logits_float.npy  (N, 4)        float model output
  pred_float.npy    (N,)          argmax 0..3
  input_quant.json                {scale, clip, bits}
  meta.json                       model path, accuracy, shapes
  zscore_mean.npy, zscore_std.npy

Run in the training (Keras 3) environment.
"""

import os
import json
import warnings
import numpy as np
import scipy.io as sio
import mne
from mne.preprocessing import ICA
from sklearn.metrics import (accuracy_score, cohen_kappa_score,
                             classification_report, confusion_matrix)

os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')
import tensorflow as tf

warnings.filterwarnings('ignore')

# ==========================================
# Configuration (must match the training script)
# ==========================================
SEED = 42
np.random.seed(SEED)
tf.random.set_seed(SEED)

ROOT           = "D:/Electronic Innovation Environment3"
TRAIN_GDF      = f"{ROOT}/BCICIV_2a_gdf/A01T.gdf"
TEST_GDF       = f"{ROOT}/BCICIV_2a_gdf/A01E.gdf"
TEST_LABEL_MAT = f"{ROOT}/true_labels/A01E.mat"
MODEL_PATH     = f"{ROOT}/eegnet_A01_A09_retry10_results/eegnet_a01_models_05_35_retry10/fullrun.keras"

OUT_DIR        = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")
os.makedirs(OUT_DIR, exist_ok=True)

# Signal
TMIN, TMAX     = 0.5, 3.5
L_FREQ, H_FREQ = 4.0, 40.0
SFREQ          = 250
SAMPLES        = int((TMAX - TMIN) * SFREQ)   # 750
N_CHANS        = 22
N_CLASSES      = 4

# Input quantization
QUANT_BITS     = 8                 # INT8
QUANT_CLIP_PCT = 99.9              # Clip at this percentile of |x| on A01T


# ==========================================
# Preprocessing (same as the training script)
# ==========================================
def load_and_preprocess(gdf_path, ica_obj=None, fit_ica=False):
    raw = mne.io.read_raw_gdf(gdf_path, preload=True, verbose=False)
    fname = os.path.basename(gdf_path)

    eog_channels = raw.ch_names[-3:]
    raw.set_channel_types({ch: 'eog' for ch in eog_channels})

    new_descs = raw.annotations.description.copy()
    for idx, desc in enumerate(new_descs):
        if desc == '1023':
            new_descs[idx] = 'BAD_1023'
    raw.annotations.description = new_descs

    raw_hp = raw.copy().filter(l_freq=1.0, h_freq=None, method='iir', verbose=False)

    if fit_ica:
        ica = ICA(n_components=22, random_state=97, max_iter='auto')
        ica.fit(raw_hp, verbose=False)
        eog_indices, _ = ica.find_bads_eog(raw_hp, ch_name=eog_channels, verbose=False)
        ica.exclude = eog_indices
        print(f"[ICA-FIT] {fname}: 剔除 {len(eog_indices)} 个 EOG 分量 -> {eog_indices}")
    else:
        if ica_obj is None:
            raise ValueError("fit_ica=False 时必须传入 ica_obj")
        ica = ica_obj
        print(f"[ICA-APPLY] {fname}: 复用训练集 ICA, 剔除分量 {ica.exclude}")

    raw_clean = ica.apply(raw_hp.copy(), verbose=False)
    raw_bb = raw_clean.filter(l_freq=L_FREQ, h_freq=H_FREQ, method='iir', verbose=False)
    raw_bb.pick_types(eeg=True, eog=False).set_eeg_reference('average', projection=False, verbose=False)
    return raw_bb, ica


def make_epochs(raw, event_id, tmin=TMIN, tmax=TMAX):
    events, _ = mne.events_from_annotations(raw, verbose=False)
    epochs = mne.Epochs(raw, events, event_id=event_id,
                        tmin=tmin, tmax=tmax - 1 / SFREQ,
                        baseline=None, preload=True,
                        reject_by_annotation=True, verbose=False)
    return epochs, events


# ==========================================
# 1. A01T: fit ICA and z-score statistics
# ==========================================
print("=" * 70)
print(" Step 1/5: 加载训练集 A01T (fit ICA, 计算标准化统计量)")
print("=" * 70)

raw_train, ica_train = load_and_preprocess(TRAIN_GDF, fit_ica=True)

_, event_dict_train = mne.events_from_annotations(raw_train, verbose=False)
train_event_id = {}
for code, name in [('769', 'left'), ('770', 'right'), ('771', 'foot'), ('772', 'tongue')]:
    if code in event_dict_train:
        train_event_id[name] = event_dict_train[code]

epochs_train, _ = make_epochs(raw_train, train_event_id)
X_train_raw = epochs_train.get_data(copy=False)          # (N,22,750)

# z-score statistics from the training session only
X_mean = np.mean(X_train_raw, axis=(0, 2), keepdims=True)
X_std  = np.std(X_train_raw,  axis=(0, 2), keepdims=True)
X_train_scaled = (X_train_raw - X_mean) / (X_std + 1e-8)
print(f"训练集: {X_train_raw.shape}, 用于标准化与量化标定")


# ==========================================
# 2. A01E: apply ICA, align labels
# ==========================================
print("\n" + "=" * 70)
print(" Step 2/5: 加载测试集 A01E (复用 A01T 的 ICA)")
print("=" * 70)

raw_test, _ = load_and_preprocess(TEST_GDF, ica_obj=ica_train, fit_ica=False)
events_test, event_dict_test = mne.events_from_annotations(raw_test, verbose=False)

if '783' in event_dict_test:
    cue_code = event_dict_test['783']; test_event_id = {'unknown': cue_code}
elif '768' in event_dict_test:
    cue_code = event_dict_test['768']; test_event_id = {'trial': cue_code}
else:
    raise RuntimeError("测试集找不到 cue 事件 (783 或 768)")

all_cue_event_indices = np.where(events_test[:, 2] == cue_code)[0]
print(f"测试集: 找到 {len(all_cue_event_indices)} 个 cue 事件 (期望 288)")

epochs_test, _ = make_epochs(raw_test, test_event_id)
X_test_raw = epochs_test.get_data(copy=False)

mat = sio.loadmat(TEST_LABEL_MAT)
y_test_full = mat['classlabel'].flatten().astype(int)

cue_idx_to_trial = {idx: i for i, idx in enumerate(all_cue_event_indices)}
trial_indices = np.array([cue_idx_to_trial[s] for s in epochs_test.selection])
y_test = y_test_full[trial_indices]                       # 1..4
assert len(X_test_raw) == len(y_test), "epoch 数与标签数不一致!"

X_test_scaled = (X_test_raw - X_mean) / (X_std + 1e-8)    # (N,22,750)
print(f"测试集: {X_test_raw.shape}, 被剔除 {288 - len(y_test)} 个 artifact trial")


# ==========================================
# 3. Load the deployed model and check accuracy
# ==========================================
print("\n" + "=" * 70)
print(" Step 3/5: 加载部署模型, 复核 A01E 精度")
print("=" * 70)
print(f"模型: {MODEL_PATH}")

model = tf.keras.models.load_model(MODEL_PATH)
X_test_nn = np.expand_dims(X_test_scaled, axis=-1)        # (N,22,750,1)
logits = model.predict(X_test_nn, verbose=0)             # (N,4) softmax
pred = np.argmax(logits, axis=1)                         # 0..3
y_test_idx = y_test - 1

acc = accuracy_score(y_test_idx, pred)
kap = cohen_kappa_score(y_test_idx, pred)
print(f"\n>>> A01E 单模型(fullrun) 复核结果 <<<")
print(f"    Accuracy: {acc*100:.2f}%   Kappa: {kap:.4f}")
print("\n分类报告:")
print(classification_report(y_test_idx, pred,
      target_names=['Left', 'Right', 'Foot', 'Tongue'], digits=4))
print("混淆矩阵 (行=真实, 列=预测):")
print(confusion_matrix(y_test_idx, pred))


# ==========================================
# 4. INT8 input calibration (symmetric, per-tensor)
# ==========================================
print("\n" + "=" * 70)
print(" Step 4/5: 输入 INT8 量化标定")
print("=" * 70)

qmax = 2 ** (QUANT_BITS - 1) - 1                          # 127
clip = float(np.percentile(np.abs(X_train_scaled), QUANT_CLIP_PCT))
scale = clip / qmax                                      # float value of one INT8 step

def quantize_int8(x):
    q = np.round(np.clip(x, -clip, clip) / scale)
    return np.clip(q, -qmax, qmax).astype(np.int8)

X_test_int8 = quantize_int8(X_test_scaled)               # (N,22,750)

# Run the model on the dequantized input to measure the effect of quantization
X_deq = X_test_int8.astype(np.float32) * scale
logits_q = model.predict(np.expand_dims(X_deq, -1), verbose=0)
pred_q = np.argmax(logits_q, axis=1)
acc_q = accuracy_score(y_test_idx, pred_q)
agree = np.mean(pred_q == pred)
print(f"量化 clip(P{QUANT_CLIP_PCT})={clip:.4f}, scale={scale:.6f} (INT8)")
print(f"仅输入量化后: Accuracy={acc_q*100:.2f}% (原 {acc*100:.2f}%), "
      f"与浮点预测一致率={agree*100:.2f}%")
print("注: 仅反映输入量化的影响。")


# ==========================================
# 5. Export golden data
# ==========================================
print("\n" + "=" * 70)
print(" Step 5/5: 导出 golden")
print("=" * 70)

np.save(os.path.join(OUT_DIR, "X_test_float.npy"), X_test_scaled.astype(np.float32))
np.save(os.path.join(OUT_DIR, "X_test_int8.npy"),  X_test_int8)
np.save(os.path.join(OUT_DIR, "y_test.npy"),       y_test.astype(np.int32))
np.save(os.path.join(OUT_DIR, "logits_float.npy"), logits.astype(np.float32))
np.save(os.path.join(OUT_DIR, "pred_float.npy"),   pred.astype(np.int32))

with open(os.path.join(OUT_DIR, "input_quant.json"), 'w', encoding='utf-8') as f:
    json.dump({"bits": QUANT_BITS, "scheme": "symmetric_per_tensor",
               "clip_percentile": QUANT_CLIP_PCT, "clip": clip,
               "scale": scale, "qmax": qmax}, f, indent=2)

with open(os.path.join(OUT_DIR, "meta.json"), 'w', encoding='utf-8') as f:
    json.dump({
        "model_path": MODEL_PATH,
        "subject": "A01", "dataset": "BCICIV_2a",
        "input_shape": [N_CHANS, SAMPLES], "n_classes": N_CLASSES,
        "n_trials": int(len(y_test)),
        "tmin": TMIN, "tmax": TMAX, "l_freq": L_FREQ, "h_freq": H_FREQ, "sfreq": SFREQ,
        "float_accuracy": float(acc), "float_kappa": float(kap),
        "input_quant_accuracy": float(acc_q),
        "input_quant_agreement": float(agree),
        "label_map": {"1": "Left", "2": "Right", "3": "Foot", "4": "Tongue"},
        "zscore_mean_shape": list(X_mean.shape), "zscore_std_shape": list(X_std.shape),
    }, f, indent=2, ensure_ascii=False)

np.save(os.path.join(OUT_DIR, "zscore_mean.npy"), X_mean.astype(np.float32))
np.save(os.path.join(OUT_DIR, "zscore_std.npy"),  X_std.astype(np.float32))

print(f"已导出到: {OUT_DIR}")
for fn in sorted(os.listdir(OUT_DIR)):
    sz = os.path.getsize(os.path.join(OUT_DIR, fn))
    print(f"  {fn:24s} {sz/1024:8.1f} KB")
print("\n完成。")
