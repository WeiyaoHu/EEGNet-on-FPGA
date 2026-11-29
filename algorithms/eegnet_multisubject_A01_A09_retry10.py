"""EEGNet-8,2 on BCI Competition IV 2a, subjects A01-A09.

Per subject:
  - ICA and z-score fit on AxxT only, applied to AxxE.
  - Stratified 5-fold CV inside AxxT; a fold is retrained with a new seed if
    val_acc < DEAD_ACC_THRESHOLD or val_kappa < DEAD_KAPPA_THRESHOLD.
  - AxxE is evaluated once with the softmax average of the 5 fold models.
  - A single model trained on all of AxxT (fullrun) is also evaluated; the A01
    fullrun model is the one deployed on the FPGA.

Outputs per subject: fold1-5.keras, fullrun.keras, confusion matrix CSV;
plus a summary CSV over all subjects.
"""

import os
import csv
import time
import warnings
import numpy as np
import scipy.io as sio
import mne
from mne.preprocessing import ICA

from sklearn.model_selection import StratifiedKFold
from sklearn.metrics import (accuracy_score, cohen_kappa_score,
                             classification_report, confusion_matrix)

import tensorflow as tf
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import (Conv2D, BatchNormalization, DepthwiseConv2D,
                                     Activation, AveragePooling2D, Flatten,
                                     Dense, Dropout, SeparableConv2D)
from tensorflow.keras.constraints import max_norm
from tensorflow.keras.callbacks import EarlyStopping
from tensorflow.keras.utils import to_categorical
from tensorflow.keras.losses import CategoricalCrossentropy

warnings.filterwarnings('ignore')

# ==========================================
# 0. Configuration
# ==========================================
SUBJECTS = [f"A{i:02d}" for i in range(1, 10)]  # A01 ~ A09
# To skip a subject, e.g. A04:
# SUBJECTS = ["A01", "A02", "A03", "A05", "A06", "A07", "A08", "A09"]

SEED = 42
np.random.seed(SEED)
tf.random.set_seed(SEED)
os.environ['PYTHONHASHSEED'] = str(SEED)

# Deterministic ops: slower, and small numeric differences may remain on GPU.
try:
    tf.config.experimental.enable_op_determinism()
except Exception:
    print("[WARN] enable_op_determinism 不可用，跳过")

DATA_DIR  = "D:/Electronic Innovation Environment3/BCICIV_2a_gdf"
LABEL_DIR = "D:/Electronic Innovation Environment3/true_labels"
RESULT_DIR = "./eegnet_A01_A09_retry10_results"
os.makedirs(RESULT_DIR, exist_ok=True)

# Signal
TMIN, TMAX     = 0.5, 3.5
L_FREQ, H_FREQ = 4.0, 40.0
SFREQ          = 250
SAMPLES        = int((TMAX - TMIN) * SFREQ)  # 750
N_CHANS        = 22
N_CLASSES      = 4

# Training
N_FOLDS        = 5
BATCH_SIZE     = 32
MAX_EPOCHS     = 200
ES_PATIENCE    = 40

# Dead/weak-start retry. Chance is 25%; requiring kappa as well rejects runs
# with slightly-above-chance accuracy but negative kappa.
DEAD_ACC_THRESHOLD   = 0.45
DEAD_KAPPA_THRESHOLD = 0.10
MAX_RETRIES          = 10


# ==========================================
# 1. Preprocessing
# ==========================================
def load_and_preprocess(gdf_path, ica_obj=None, fit_ica=False):
    """Load GDF, mark EOG, ICA for ocular artifacts, 4-40 Hz band-pass, average reference.

    fit_ica=True on AxxT; on AxxE pass the fitted ICA so no test data is used for fitting.
    """
    raw = mne.io.read_raw_gdf(gdf_path, preload=True, verbose=False)
    fname = os.path.basename(gdf_path)

    # Last 3 channels are EOG
    eog_channels = raw.ch_names[-3:]
    raw.set_channel_types({ch: 'eog' for ch in eog_channels})

    # Rename artifact marker 1023 to BAD_1023 so mne.Epochs(reject_by_annotation=True)
    # drops those trials.
    new_descs = raw.annotations.description.copy()
    for idx, desc in enumerate(new_descs):
        if desc == '1023':
            new_descs[idx] = 'BAD_1023'
    raw.annotations.description = new_descs

    # 1 Hz high-pass before ICA
    raw_hp = raw.copy().filter(l_freq=1.0, h_freq=None, method='iir', verbose=False)

    if fit_ica:
        ica = ICA(n_components=22, random_state=97, max_iter='auto')
        ica.fit(raw_hp, verbose=False)
        eog_indices, _ = ica.find_bads_eog(raw_hp, ch_name=eog_channels, verbose=False)
        ica.exclude = eog_indices
        print(f"[ICA-FIT] {fname}: 剔除 {len(eog_indices)} 个 EOG 分量 -> {eog_indices}")
    else:
        if ica_obj is None:
            raise ValueError("fit_ica=False 时必须传入训练集 fit 得到的 ica_obj")
        ica = ica_obj
        print(f"[ICA-APPLY] {fname}: 复用训练集 ICA，剔除分量 {ica.exclude}")

    raw_clean = ica.apply(raw_hp.copy(), verbose=False)

    # 4-40 Hz band-pass + average reference; keep EEG channels only
    raw_bb = raw_clean.filter(l_freq=L_FREQ, h_freq=H_FREQ, method='iir', verbose=False)
    raw_bb.pick_types(eeg=True, eog=False).set_eeg_reference('average', projection=False, verbose=False)

    return raw_bb, ica


def make_epochs(raw, event_id, tmin=TMIN, tmax=TMAX):
    """Epoch with tmax - 1/SFREQ so each trial has exactly SAMPLES points."""
    events, _ = mne.events_from_annotations(raw, verbose=False)
    epochs = mne.Epochs(raw, events, event_id=event_id,
                        tmin=tmin, tmax=tmax - 1 / SFREQ,
                        baseline=None, preload=True,
                        reject_by_annotation=True, verbose=False)
    return epochs, events


# ==========================================
# 2. EEGNet model (Lawhern et al., 2018)
# ==========================================
def build_eegnet(nb_classes=N_CLASSES, Chans=N_CHANS, Samples=SAMPLES,
                 F1=8, D=2, F2=16, dropout_rate=0.5):
    """EEGNet-8,2. Input: (batch, Chans, Samples, 1)."""
    model = Sequential([
        # Block 1: temporal convolution + spatial depthwise convolution
        Conv2D(F1, (1, 125), padding='same',
               input_shape=(Chans, Samples, 1), use_bias=False),
        BatchNormalization(),

        DepthwiseConv2D((Chans, 1), use_bias=False, depth_multiplier=D,
                        depthwise_constraint=max_norm(1.0)),
        BatchNormalization(),
        Activation('elu'),
        AveragePooling2D((1, 4)),
        Dropout(dropout_rate),

        # Block 2: separable convolution
        SeparableConv2D(F2, (1, 16), use_bias=False, padding='same'),
        BatchNormalization(),
        Activation('elu'),
        AveragePooling2D((1, 8)),
        Dropout(dropout_rate),

        # Classifier
        Flatten(),
        Dense(nb_classes, activation='softmax',
              kernel_constraint=max_norm(0.25))
    ])

    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=1e-3),
        loss=CategoricalCrossentropy(label_smoothing=0.1),
        metrics=['accuracy']
    )
    return model


# ==========================================
# 3. Dead/weak-start retry
# ==========================================
def train_fold_with_retry(X_tr, y_tr, X_vl, y_vl, fold_no, base_seed,
                          max_retries=MAX_RETRIES,
                          dead_acc_threshold=DEAD_ACC_THRESHOLD,
                          dead_kappa_threshold=DEAD_KAPPA_THRESHOLD):
    """Train one fold, retrying with a new seed on a dead or weak start.

    A fold passes only if both val_acc and val_kappa reach their thresholds.
    If every attempt fails, the attempt with the best kappa (then accuracy) is returned.

    Returns (model, val_acc, val_kappa, best_epoch, attempts, succeeded).
    """
    # Fallback: highest kappa, then accuracy
    best = {
        'model': None,
        'val_acc': -1.0,
        'val_kappa': -999.0,
        'best_epoch': 0,
        'attempt': 0,
    }

    y_vl_true = np.argmax(y_vl, axis=1)

    for attempt in range(1, max_retries + 1):
        attempt_seed = base_seed * 1000 + fold_no * 100 + attempt
        np.random.seed(attempt_seed)
        tf.random.set_seed(attempt_seed)

        tf.keras.backend.clear_session()

        early_stop = EarlyStopping(
            monitor='val_accuracy', mode='max',
            patience=ES_PATIENCE, restore_best_weights=True
        )

        model = build_eegnet()
        history = model.fit(
            X_tr, y_tr,
            validation_data=(X_vl, y_vl),
            epochs=MAX_EPOCHS, batch_size=BATCH_SIZE,
            callbacks=[early_stop], verbose=0
        )

        # Pass/fail is judged on the restored best weights, not the training curve
        val_acc_curve = history.history.get('val_accuracy', [])
        best_epoch = int(np.argmax(val_acc_curve) + 1) if len(val_acc_curve) else 0

        y_vl_pred = np.argmax(model.predict(X_vl, verbose=0), axis=1)
        val_acc = accuracy_score(y_vl_true, y_vl_pred)
        val_kap = cohen_kappa_score(y_vl_true, y_vl_pred)

        succeeded = (val_acc >= dead_acc_threshold) and (val_kap >= dead_kappa_threshold)

        if succeeded:
            tag = "[OK]" if attempt == 1 else f"[OK] 第 {attempt} 次通过"
            print(f"  attempt {attempt}/{max_retries}: "
                  f"val_acc={val_acc * 100:5.2f}% val_kappa={val_kap:.4f} "
                  f"best_epoch={best_epoch:3d}  {tag}")
            return model, val_acc, val_kap, best_epoch, attempt, True

        print(f"  attempt {attempt}/{max_retries}: "
              f"val_acc={val_acc * 100:5.2f}% val_kappa={val_kap:.4f} "
              f"best_epoch={best_epoch:3d}  dead/weak start, 换 seed 重训")

        is_better = (val_kap > best['val_kappa']) or (
            np.isclose(val_kap, best['val_kappa']) and val_acc > best['val_acc']
        )
        if is_better:
            if best['model'] is not None:
                del best['model']
            best = {
                'model': model,
                'val_acc': val_acc,
                'val_kappa': val_kap,
                'best_epoch': best_epoch,
                'attempt': attempt,
            }
        else:
            del model

    # No attempt passed: return the best fallback, marked DEAD
    print(f"  [WARN] Fold {fold_no}: 重试 {max_retries} 次仍未达标，"
          f"采用 fallback attempt {best['attempt']} "
          f"(val_acc={best['val_acc'] * 100:.2f}%, val_kappa={best['val_kappa']:.4f})")
    return best['model'], best['val_acc'], best['val_kappa'], best['best_epoch'], max_retries, False


# ==========================================
# 4. One subject
# ==========================================
def run_subject(subject):
    """Full AxxT -> AxxE evaluation for one subject."""
    print("\n" + "#" * 90)
    print(f"Subject {subject}")
    print("#" * 90)
    subject_start = time.time()

    train_gdf = os.path.join(DATA_DIR, f"{subject}T.gdf")
    test_gdf = os.path.join(DATA_DIR, f"{subject}E.gdf")
    test_label_mat = os.path.join(LABEL_DIR, f"{subject}E.mat")
    model_dir = os.path.join(RESULT_DIR, f"eegnet_{subject.lower()}_models_05_35_retry10")
    os.makedirs(model_dir, exist_ok=True)

    if not os.path.exists(train_gdf):
        raise FileNotFoundError(f"找不到训练文件: {train_gdf}")
    if not os.path.exists(test_gdf):
        raise FileNotFoundError(f"找不到测试文件: {test_gdf}")
    if not os.path.exists(test_label_mat):
        raise FileNotFoundError(f"找不到测试标签: {test_label_mat}")

    # ------------------------------
    # Training session
    # ------------------------------
    print("=" * 70)
    print(f" Subject {subject} - Step 1/4: 加载训练集 {subject}T")
    print("=" * 70)

    raw_train, ica_train = load_and_preprocess(train_gdf, fit_ica=True)

    events_train, event_dict_train = mne.events_from_annotations(raw_train, verbose=False)
    train_event_id = {}
    for code, name in [('769', 'left'), ('770', 'right'),
                       ('771', 'foot'), ('772', 'tongue')]:
        if code in event_dict_train:
            train_event_id[name] = event_dict_train[code]

    if len(train_event_id) != 4:
        raise RuntimeError(f"{subject}T 训练集没有找到完整 4 类事件: {train_event_id}")

    epochs_train, _ = make_epochs(raw_train, train_event_id)
    X_train_raw = epochs_train.get_data(copy=False)
    y_train_mne = epochs_train.events[:, -1]

    NAME_TO_LABEL = {'left': 1, 'right': 2, 'foot': 3, 'tongue': 4}
    label_map = {raw_id: NAME_TO_LABEL[name]
                 for name, raw_id in epochs_train.event_id.items()}
    y_train = np.array([label_map[v] for v in y_train_mne])

    unique, counts = np.unique(y_train, return_counts=True)
    train_label_dist = dict(zip(unique.tolist(), counts.tolist()))
    print(f"训练集: X 形状 {X_train_raw.shape}, 标签分布 {train_label_dist}")

    # ------------------------------
    # Evaluation session
    # ------------------------------
    print("\n" + "=" * 70)
    print(f" Subject {subject} - Step 2/4: 加载测试集 {subject}E")
    print("=" * 70)

    raw_test, _ = load_and_preprocess(test_gdf, ica_obj=ica_train, fit_ica=False)

    events_test, event_dict_test = mne.events_from_annotations(raw_test, verbose=False)

    if '783' in event_dict_test:
        cue_code = event_dict_test['783']
        test_event_id = {'unknown': cue_code}
    elif '768' in event_dict_test:
        cue_code = event_dict_test['768']
        test_event_id = {'trial': cue_code}
    else:
        raise RuntimeError(f"{subject}E 测试集找不到 cue 事件 (783 或 768)")

    all_cue_event_indices = np.where(events_test[:, 2] == cue_code)[0]
    print(f"测试集: 找到 {len(all_cue_event_indices)} 个 cue 事件 (期望 288)")

    epochs_test, _ = make_epochs(raw_test, test_event_id)
    X_test_raw = epochs_test.get_data(copy=False)

    mat = sio.loadmat(test_label_mat)
    y_test_full = mat['classlabel'].flatten().astype(int)

    cue_idx_to_trial = {idx: i for i, idx in enumerate(all_cue_event_indices)}
    trial_indices = np.array([cue_idx_to_trial[s] for s in epochs_test.selection])
    y_test = y_test_full[trial_indices]

    assert len(X_test_raw) == len(y_test), \
        f"测试集 epoch 数 ({len(X_test_raw)}) 和标签数 ({len(y_test)}) 不一致!"

    unique, counts = np.unique(y_test, return_counts=True)
    test_label_dist = dict(zip(unique.tolist(), counts.tolist()))
    print(f"测试集: X 形状 {X_test_raw.shape}, 标签分布 {test_label_dist}")
    print(f"被剔除的 trial 数: {288 - len(y_test)} (artifact)")

    # ------------------------------
    # Z-score and reshape
    # ------------------------------
    X_mean = np.mean(X_train_raw, axis=(0, 2), keepdims=True)
    X_std = np.std(X_train_raw, axis=(0, 2), keepdims=True)

    X_train = np.expand_dims((X_train_raw - X_mean) / (X_std + 1e-8), axis=-1)
    X_test = np.expand_dims((X_test_raw - X_mean) / (X_std + 1e-8), axis=-1)

    y_train_idx = y_train - 1
    y_test_idx = y_test - 1
    y_train_oh = to_categorical(y_train_idx, num_classes=N_CLASSES)

    # ------------------------------
    # 5-Fold CV + retry
    # ------------------------------
    print("\n" + "=" * 70)
    print(f" Subject {subject} - Step 3/4: {N_FOLDS}-Fold CV")
    print(f" Dead/weak-start 重训机制: acc_threshold={DEAD_ACC_THRESHOLD}, "
          f"kappa_threshold={DEAD_KAPPA_THRESHOLD}, max_retries={MAX_RETRIES}")
    print("=" * 70)

    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=SEED)
    cv_accuracies = []
    cv_kappas = []
    cv_models = []
    cv_best_epochs = []
    cv_attempts = []
    cv_succeeded = []

    # Different base seed per subject
    subject_number = int(subject[1:])
    subject_base_seed = SEED + subject_number * 100

    for fold_no, (tr_idx, vl_idx) in enumerate(skf.split(X_train, y_train_idx), 1):
        print(f"\n--- Subject {subject} | Fold {fold_no}/{N_FOLDS} ---")

        model, val_acc_hist, val_kap_hist, best_epoch, attempts, succeeded = train_fold_with_retry(
            X_train[tr_idx], y_train_oh[tr_idx],
            X_train[vl_idx], y_train_oh[vl_idx],
            fold_no=fold_no, base_seed=subject_base_seed
        )

        y_vl_pred = np.argmax(model.predict(X_train[vl_idx], verbose=0), axis=1)
        y_vl_true = y_train_idx[vl_idx]
        acc = accuracy_score(y_vl_true, y_vl_pred)
        kap = cohen_kappa_score(y_vl_true, y_vl_pred)

        cv_accuracies.append(acc * 100)
        cv_kappas.append(kap)
        cv_best_epochs.append(best_epoch)
        cv_attempts.append(attempts)
        cv_succeeded.append(succeeded)

        model_path = os.path.join(model_dir, f"fold{fold_no}.keras")
        model.save(model_path)
        cv_models.append(model)

        status = "OK" if succeeded else "DEAD"
        print(f"  >>> Fold {fold_no} [{status}] val_acc={acc * 100:5.2f}% "
              f"val_kappa={kap:.4f} attempts={attempts} saved->{model_path}")

    print("\n" + "-" * 70)
    print(f"5-Fold CV 汇总 (Subject {subject}):")
    print(f"  Accuracy:    {np.mean(cv_accuracies):.2f}% (±{np.std(cv_accuracies):.2f}%)")
    print(f"  Kappa:       {np.mean(cv_kappas):.4f}    (±{np.std(cv_kappas):.4f})")
    print(f"  平均最佳 epoch: {int(np.mean(cv_best_epochs))}")
    print(f"  重训情况:    总训练次数 {sum(cv_attempts)} (最少 {N_FOLDS})")
    print(f"  达标 fold 数:  {sum(cv_succeeded)}/{N_FOLDS}")
    if sum(cv_succeeded) < N_FOLDS:
        bad_folds = [i + 1 for i, s in enumerate(cv_succeeded) if not s]
        print(f"  [WARN] 以下折在 {MAX_RETRIES} 次重训后仍未达到 acc/kappa 双阈值: {bad_folds}")
    print("-" * 70)

    # ------------------------------
    # AxxE test: 5-fold ensemble
    # ------------------------------
    print("\n" + "=" * 70)
    print(f" Subject {subject} - Step 4/4: 最终评估 (5-Fold 模型集成)")
    print("=" * 70)

    test_probs = np.mean([m.predict(X_test, verbose=0) for m in cv_models], axis=0)
    y_pred = np.argmax(test_probs, axis=1)

    test_acc = accuracy_score(y_test_idx, y_pred)
    test_kap = cohen_kappa_score(y_test_idx, y_pred)

    print(f"\n>>> {subject}E 盲测结果 (EEGNet 5-Fold 集成) <<<")
    print(f"    Accuracy: {test_acc * 100:.2f}%")
    print(f"    Kappa:    {test_kap:.4f}")

    print("\n分类报告:")
    print(classification_report(
        y_test_idx, y_pred,
        target_names=['Left Hand', 'Right Hand', 'Foot', 'Tongue'],
        digits=4
    ))

    print("混淆矩阵 (行=真实, 列=预测):")
    cm = confusion_matrix(y_test_idx, y_pred)
    print("              Left  Right Foot  Tongue")
    for i, name in enumerate(['Left  ', 'Right ', 'Foot  ', 'Tongue']):
        print(f"  {name}    {cm[i, 0]:4d} {cm[i, 1]:5d} {cm[i, 2]:5d} {cm[i, 3]:5d}")

    cm_path = os.path.join(model_dir, f"{subject}_confusion_matrix.csv")
    np.savetxt(cm_path, cm, fmt='%d', delimiter=',')

    # ------------------------------
    # Baseline: single model trained on all of AxxT
    # ------------------------------
    print("\n" + "=" * 70)
    print(f" [对照实验] 全量 {subject}T 训练单模型 (仅参考)")
    print("=" * 70)

    avg_best_epoch = int(np.mean(cv_best_epochs))
    final_epochs = max(1, int(avg_best_epoch * 1.1))
    print(f"使用 CV 估计的平均最佳 epoch={avg_best_epoch}, 全量训练 {final_epochs} epoch...")

    np.random.seed(subject_base_seed + 99999)
    tf.random.set_seed(subject_base_seed + 99999)
    tf.keras.backend.clear_session()

    final_model = build_eegnet()
    final_model.fit(
        X_train, y_train_oh,
        epochs=final_epochs, batch_size=BATCH_SIZE, verbose=0
    )
    final_model.save(os.path.join(model_dir, "fullrun.keras"))

    y_pred_full = np.argmax(final_model.predict(X_test, verbose=0), axis=1)
    acc_full = accuracy_score(y_test_idx, y_pred_full)
    kap_full = cohen_kappa_score(y_test_idx, y_pred_full)

    print(f"\n[对照] 全量单模型: Acc {acc_full * 100:.2f}%, Kappa {kap_full:.4f}")
    print(f"[最终] 5-Fold 集成: Acc {test_acc * 100:.2f}%, Kappa {test_kap:.4f}")

    # Free memory between subjects
    for m in cv_models:
        del m
    del final_model
    tf.keras.backend.clear_session()

    elapsed_min = (time.time() - subject_start) / 60
    print("\n" + "=" * 70)
    print(f" Subject {subject} 流程结束，用时 {elapsed_min:.1f} min")
    print("=" * 70)
    print(f"模型保存目录: {model_dir}")
    print(f"{subject}E 测试结果 (EEGNet 5-Fold 集成):")
    print(f"  Accuracy = {test_acc * 100:.2f}%")
    print(f"  Kappa    = {test_kap:.4f}")
    print("=" * 70)

    return {
        'subject': subject,
        'train_trials': int(len(y_train_idx)),
        'test_trials': int(len(y_test_idx)),
        'train_label_dist': str(train_label_dist),
        'test_label_dist': str(test_label_dist),
        'cv_acc_mean': float(np.mean(cv_accuracies)),
        'cv_acc_std': float(np.std(cv_accuracies)),
        'cv_kappa_mean': float(np.mean(cv_kappas)),
        'cv_kappa_std': float(np.std(cv_kappas)),
        'avg_best_epoch': int(np.mean(cv_best_epochs)),
        'total_attempts': int(sum(cv_attempts)),
        'success_folds': int(sum(cv_succeeded)),
        'test_acc': float(test_acc * 100),
        'test_kappa': float(test_kap),
        'fullrun_acc': float(acc_full * 100),
        'fullrun_kappa': float(kap_full),
        'model_dir': model_dir,
        'status': 'OK',
        'error': '',
    }


# ==========================================
# 5. Main loop
# ==========================================
def main():
    print("\n" + "=" * 90)
    print("EEGNet A01-A09 开始")
    print(f"Subjects: {SUBJECTS}")
    print(f"MAX_RETRIES = {MAX_RETRIES}")
    print(f"输出目录: {RESULT_DIR}")
    print("=" * 90)

    overall_start = time.time()
    results = []

    for subject in SUBJECTS:
        try:
            result = run_subject(subject)
            results.append(result)
        except Exception as e:
            print("\n" + "!" * 90)
            print(f"Subject {subject} 运行失败: {repr(e)}")
            print("继续下一个 subject，错误已记录到汇总 CSV。")
            print("!" * 90)
            results.append({
                'subject': subject,
                'train_trials': '',
                'test_trials': '',
                'train_label_dist': '',
                'test_label_dist': '',
                'cv_acc_mean': '',
                'cv_acc_std': '',
                'cv_kappa_mean': '',
                'cv_kappa_std': '',
                'avg_best_epoch': '',
                'total_attempts': '',
                'success_folds': '',
                'test_acc': '',
                'test_kappa': '',
                'fullrun_acc': '',
                'fullrun_kappa': '',
                'model_dir': '',
                'status': 'FAILED',
                'error': repr(e),
            })
            tf.keras.backend.clear_session()

    # Summary CSV
    csv_path = os.path.join(RESULT_DIR, "eegnet_A01_A09_retry10_summary.csv")
    fieldnames = [
        'subject', 'train_trials', 'test_trials', 'train_label_dist', 'test_label_dist',
        'cv_acc_mean', 'cv_acc_std', 'cv_kappa_mean', 'cv_kappa_std',
        'avg_best_epoch', 'total_attempts', 'success_folds',
        'test_acc', 'test_kappa', 'fullrun_acc', 'fullrun_kappa',
        'model_dir', 'status', 'error'
    ]
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok_results = [r for r in results if r.get('status') == 'OK']
    test_accs = np.array([r['test_acc'] for r in ok_results], dtype=float) if ok_results else np.array([])
    test_kappas = np.array([r['test_kappa'] for r in ok_results], dtype=float) if ok_results else np.array([])

    print("\n" + "=" * 90)
    print("EEGNet A01-A09 结束")
    print("=" * 90)
    print(f"逐 subject 汇总 CSV: {csv_path}")
    print("\n逐 subject 结果:")
    print(f"{'Subject':<8} {'Status':<8} {'Test Acc':>10} {'Kappa':>10} {'CV Acc':>16} {'Attempts':>10} {'Success':>8}")
    print("-" * 90)
    for r in results:
        if r.get('status') == 'OK':
            print(f"{r['subject']:<8} {r['status']:<8} "
                  f"{r['test_acc']:10.2f} {r['test_kappa']:10.4f} "
                  f"{r['cv_acc_mean']:7.2f}±{r['cv_acc_std']:<6.2f} "
                  f"{r['total_attempts']:10d} {r['success_folds']:8d}/5")
        else:
            print(f"{r['subject']:<8} {r['status']:<8} {'':>10} {'':>10} {'':>16} {'':>10} {'':>8}  {r.get('error', '')}")
    print("-" * 90)

    if len(test_accs) > 0:
        print(f"\n成功 subject 数: {len(ok_results)}/{len(SUBJECTS)}")
        print(f"Test Accuracy: {np.mean(test_accs):.2f}% ± {np.std(test_accs):.2f}%")
        print(f"Test Kappa:    {np.mean(test_kappas):.4f} ± {np.std(test_kappas):.4f}")

    print(f"总耗时: {(time.time() - overall_start) / 60:.1f} min")
    print("=" * 90)


if __name__ == "__main__":
    main()
