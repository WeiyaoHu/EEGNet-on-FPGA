"""FBCSP + shrinkage LDA on BCI Competition IV 2a, subjects A01-A09.

Each subject is trained on AxxT and tested on AxxE. ICA, CSP and LDA are fit on
AxxT only and applied to AxxE. Saves per-subject confusion matrices and a
summary CSV (accuracy, kappa, valid trial count).
"""

import os
import gc
import csv
import time
import warnings
from pathlib import Path

import mne
import numpy as np
import scipy.io as sio
from scipy.signal import butter, filtfilt
from mne.preprocessing import ICA
from mne.decoding import CSP
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    cohen_kappa_score,
    confusion_matrix,
)

warnings.filterwarnings("ignore")

# ==========================================
# 0. Configuration
# ==========================================
GDF_DIR = Path("D:/Electronic Innovation Environment3/BCICIV_2a_gdf")
LABEL_DIR = Path("D:/Electronic Innovation Environment3/true_labels")
RESULT_DIR = Path("./fbcsp_lda_multisubject_all")
RESULT_DIR.mkdir(parents=True, exist_ok=True)

SUBJECTS = [f"A{i:02d}" for i in range(1, 10)]

# Window 0.5-3.5 s after the cue. MNE's tmax is inclusive (751 samples);
# set USE_EXCLUSIVE_TMAX = True for exactly 750 as in the deep models.
TMIN, TMAX = 0.5, 3.5
SFREQ = 250
USE_EXCLUSIVE_TMAX = False

# Preprocessing band
BROAD_L_FREQ, BROAD_H_FREQ = 4.0, 40.0

# FBCSP sub-bands
FREQ_BANDS = [(8, 12), (12, 16), (16, 20), (20, 24), (24, 30)]
CSP_COMPONENTS = 8

# ICA
ICA_RANDOM_STATE = 97

# Continue with the next subject on error
CONTINUE_ON_ERROR = True


# ==========================================
# 1. Utilities
# ==========================================
def butter_bandpass_filter(data, lowcut, highcut, fs=250, order=4):
    """Zero-phase Butterworth band-pass along the last (time) axis."""
    nyq = 0.5 * fs
    low = lowcut / nyq
    high = highcut / nyq
    b, a = butter(order, [low, high], btype="band")
    return filtfilt(b, a, data, axis=-1)


def load_and_preprocess(gdf_path, ica_obj=None, fit_ica=False):
    """Load GDF, mark EOG and BAD_1023, 1 Hz high-pass, ICA for ocular artifacts,
    4-40 Hz band-pass, average reference.

    fit_ica=True on AxxT; on AxxE pass the fitted ICA (apply only).
    """
    raw = mne.io.read_raw_gdf(str(gdf_path), preload=True, verbose=False)
    fname = gdf_path.name

    # Last 3 channels are EOG: used for ICA only
    eog_channels = raw.ch_names[-3:]
    raw.set_channel_types({ch: "eog" for ch in eog_channels})

    # Mark artifact trials as BAD_1023 so Epochs(reject_by_annotation=True) drops them
    new_descs = raw.annotations.description.copy()
    for idx, desc in enumerate(new_descs):
        if desc == "1023":
            new_descs[idx] = "BAD_1023"
    raw.annotations.description = new_descs

    # 1 Hz high-pass before ICA
    raw_hp = raw.copy().filter(l_freq=1.0, h_freq=None, method="iir", verbose=False)

    if fit_ica:
        ica = ICA(n_components=22, random_state=ICA_RANDOM_STATE, max_iter="auto")
        ica.fit(raw_hp, verbose=False)
        eog_indices, _ = ica.find_bads_eog(raw_hp, ch_name=eog_channels, verbose=False)
        ica.exclude = eog_indices
        print(f"[ICA-FIT]   {fname}: 剔除 {len(eog_indices)} 个 EOG 分量 -> {eog_indices}")
    else:
        if ica_obj is None:
            raise ValueError("fit_ica=False 时必须传入训练集 fit 好的 ica_obj")
        ica = ica_obj
        print(f"[ICA-APPLY] {fname}: 复用训练集 ICA，剔除分量 {ica.exclude}")

    raw_clean = ica.apply(raw_hp.copy(), verbose=False)

    # 4-40 Hz + average reference, EEG channels only
    raw_bb = raw_clean.filter(
        l_freq=BROAD_L_FREQ, h_freq=BROAD_H_FREQ, method="iir", verbose=False
    )
    raw_bb.pick_types(eeg=True, eog=False).set_eeg_reference(
        "average", projection=False, verbose=False
    )

    return raw_bb, ica


def make_epochs(raw, event_id, tmin=TMIN, tmax=TMAX):
    events, _ = mne.events_from_annotations(raw, verbose=False)
    effective_tmax = tmax - 1 / SFREQ if USE_EXCLUSIVE_TMAX else tmax
    epochs = mne.Epochs(
        raw,
        events,
        event_id=event_id,
        tmin=tmin,
        tmax=effective_tmax,
        baseline=None,
        preload=True,
        reject_by_annotation=True,
        verbose=False,
    )
    return epochs, events


def get_train_event_id(event_dict_train):
    """Training events 769/770/771/772 -> left/right/foot/tongue."""
    train_event_id = {}
    for code, name in [("769", "left"), ("770", "right"), ("771", "foot"), ("772", "tongue")]:
        if code in event_dict_train:
            train_event_id[name] = event_dict_train[code]
    required = {"left", "right", "foot", "tongue"}
    if set(train_event_id.keys()) != required:
        raise RuntimeError(f"训练集事件码不完整: {train_event_id}")
    return train_event_id


def map_train_labels(epochs_train):
    """Map MNE event ids of the training set to labels 1-4."""
    name_to_label = {"left": 1, "right": 2, "foot": 3, "tongue": 4}
    label_map = {raw_id: name_to_label[name] for name, raw_id in epochs_train.event_id.items()}
    y_train_raw = epochs_train.events[:, -1]
    return np.array([label_map[v] for v in y_train_raw])


def make_test_epochs_and_labels(raw_test, label_mat_path):
    """AxxE only has unlabeled cues; labels come from AxxE.mat.
    After artifact rejection, epochs.selection maps each epoch back to its cue index.
    """
    events_test, event_dict_test = mne.events_from_annotations(raw_test, verbose=False)

    if "783" in event_dict_test:
        cue_code = event_dict_test["783"]
        test_event_id = {"unknown": cue_code}
    elif "768" in event_dict_test:
        cue_code = event_dict_test["768"]
        test_event_id = {"trial": cue_code}
    else:
        raise RuntimeError("测试集中找不到 cue 事件 783 或 768")

    all_cue_event_indices = np.where(events_test[:, 2] == cue_code)[0]
    print(f"测试集中找到 {len(all_cue_event_indices)} 个 cue 事件 (期望 288)")

    epochs_test, _ = make_epochs(raw_test, test_event_id)
    X_test_broad = epochs_test.get_data(copy=False)

    mat = sio.loadmat(str(label_mat_path))
    y_test_full = mat["classlabel"].flatten().astype(int)

    # events_test index -> cue trial index
    cue_idx_to_trial = {idx: i for i, idx in enumerate(all_cue_event_indices)}
    trial_indices = np.array([cue_idx_to_trial[s] for s in epochs_test.selection])
    y_test = y_test_full[trial_indices]

    if len(X_test_broad) != len(y_test):
        raise RuntimeError(
            f"测试集 epoch 数 ({len(X_test_broad)}) 和标签数 ({len(y_test)}) 不匹配"
        )

    return X_test_broad, y_test


def extract_fbcsp_features(X_train_broad, y_train, X_test_broad):
    """Per band: fit CSP on train, transform test; concatenate band features."""
    X_train_fb, X_test_fb = [], []

    for l_freq, h_freq in FREQ_BANDS:
        print(f"  频带 {l_freq:>2}-{h_freq:<2} Hz ...", end=" ")
        X_train_band = butter_bandpass_filter(X_train_broad, l_freq, h_freq, fs=SFREQ)
        X_test_band = butter_bandpass_filter(X_test_broad, l_freq, h_freq, fs=SFREQ)

        csp = CSP(
            n_components=CSP_COMPONENTS,
            reg="ledoit_wolf",
            log=True,
            norm_trace=False,
        )
        X_train_fb.append(csp.fit_transform(X_train_band, y_train))
        X_test_fb.append(csp.transform(X_test_band))
        print("完成")

    X_train_features = np.concatenate(X_train_fb, axis=1)
    X_test_features = np.concatenate(X_test_fb, axis=1)
    return X_train_features, X_test_features


# ==========================================
# 2. One subject
# ==========================================
def run_one_subject(subject):
    train_gdf = GDF_DIR / f"{subject}T.gdf"
    test_gdf = GDF_DIR / f"{subject}E.gdf"
    label_mat = LABEL_DIR / f"{subject}E.mat"

    if not train_gdf.exists():
        raise FileNotFoundError(f"找不到训练集: {train_gdf}")
    if not test_gdf.exists():
        raise FileNotFoundError(f"找不到测试集: {test_gdf}")
    if not label_mat.exists():
        raise FileNotFoundError(f"找不到测试标签: {label_mat}")

    print("\n" + "=" * 80)
    print(f"开始 subject {subject}: {subject}T -> {subject}E")
    print("=" * 80)
    t0 = time.time()

    # Training session: fit ICA
    print("\n[1/5] 加载并预处理训练集")
    raw_train, ica_train = load_and_preprocess(train_gdf, fit_ica=True)
    events_train, event_dict_train = mne.events_from_annotations(raw_train, verbose=False)
    train_event_id = get_train_event_id(event_dict_train)
    epochs_train, _ = make_epochs(raw_train, train_event_id)
    X_train_broad = epochs_train.get_data(copy=False)
    y_train = map_train_labels(epochs_train)

    train_counts = dict(zip(*np.unique(y_train, return_counts=True)))
    print(f"训练集: X={X_train_broad.shape}, 类别分布={train_counts}")

    # Evaluation session: apply ICA, align labels
    print("\n[2/5] 加载并预处理测试集")
    raw_test, _ = load_and_preprocess(test_gdf, ica_obj=ica_train, fit_ica=False)
    X_test_broad, y_test = make_test_epochs_and_labels(raw_test, label_mat)
    test_counts = dict(zip(*np.unique(y_test, return_counts=True)))
    print(f"测试集: X={X_test_broad.shape}, 类别分布={test_counts}, 剔除 artifact 后 {len(y_test)} trials")

    # FBCSP
    print("\n[3/5] FBCSP 特征提取")
    X_train_features, X_test_features = extract_fbcsp_features(
        X_train_broad, y_train, X_test_broad
    )
    print(f"特征维度: train={X_train_features.shape}, test={X_test_features.shape}")

    # LDA
    print("\n[4/5] LDA 训练与测试")
    lda = LinearDiscriminantAnalysis(solver="lsqr", shrinkage="auto")
    lda.fit(X_train_features, y_train)
    y_pred = lda.predict(X_test_features)

    acc = accuracy_score(y_test, y_pred)
    kap = cohen_kappa_score(y_test, y_pred)
    cm = confusion_matrix(y_test, y_pred, labels=[1, 2, 3, 4])

    print("\n[5/5] 结果")
    print(f"{subject} | Accuracy = {acc * 100:.2f}% | Kappa = {kap:.4f}")
    print("混淆矩阵 (行=真实, 列=预测；类别=1/2/3/4):")
    print(cm)
    print("分类报告:")
    print(
        classification_report(
            y_test,
            y_pred,
            labels=[1, 2, 3, 4],
            target_names=["Left Hand", "Right Hand", "Foot", "Tongue"],
            digits=4,
        )
    )

    cm_path = RESULT_DIR / f"{subject}_confusion_matrix.csv"
    np.savetxt(cm_path, cm, delimiter=",", fmt="%d")

    elapsed = time.time() - t0
    print(f"{subject} 完成，用时 {elapsed / 60:.1f} min")

    del raw_train, raw_test, ica_train, epochs_train
    gc.collect()

    return {
        "subject": subject,
        "train_trials": int(len(y_train)),
        "test_trials": int(len(y_test)),
        "accuracy": float(acc * 100),
        "kappa": float(kap),
        "time_min": float(elapsed / 60),
        "status": "ok",
        "error": "",
    }


# ==========================================
# 3. Main loop
# ==========================================
def main():
    print("=" * 80)
    print("FBCSP + Shrinkage LDA 多被试评估")
    print(f"Subjects: {SUBJECTS}  (A04 included)")
    print(f"GDF_DIR:   {GDF_DIR}")
    print(f"LABEL_DIR: {LABEL_DIR}")
    print(f"RESULT_DIR:{RESULT_DIR}")
    print(f"Time window: {TMIN}-{TMAX}s | USE_EXCLUSIVE_TMAX={USE_EXCLUSIVE_TMAX}")
    print(f"FBCSP bands: {FREQ_BANDS}, CSP components per band={CSP_COMPONENTS}")
    print("=" * 80)

    all_results = []
    overall_t0 = time.time()

    for subject in SUBJECTS:
        try:
            result = run_one_subject(subject)
        except Exception as e:
            if not CONTINUE_ON_ERROR:
                raise
            print("\n" + "!" * 80)
            print(f"{subject} 运行失败: {repr(e)}")
            print("继续下一个 subject。")
            print("!" * 80)
            result = {
                "subject": subject,
                "train_trials": np.nan,
                "test_trials": np.nan,
                "accuracy": np.nan,
                "kappa": np.nan,
                "time_min": np.nan,
                "status": "failed",
                "error": repr(e),
            }
        all_results.append(result)

    csv_path = RESULT_DIR / "fbcsp_lda_A01_A09_all_results.csv"
    fieldnames = [
        "subject",
        "train_trials",
        "test_trials",
        "accuracy",
        "kappa",
        "time_min",
        "status",
        "error",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in all_results:
            writer.writerow(r)

    # Summary
    ok_results = [r for r in all_results if r["status"] == "ok"]
    accs = np.array([r["accuracy"] for r in ok_results], dtype=float)
    kappas = np.array([r["kappa"] for r in ok_results], dtype=float)

    print("\n" + "=" * 80)
    print("汇总: A01-A09")
    print("=" * 80)
    print(f"{'Subject':<8} {'Trials':>8} {'Acc (%)':>10} {'Kappa':>10} {'Status':>10}")
    print("-" * 60)
    for r in all_results:
        trials_str = "nan" if r["status"] != "ok" else str(r["test_trials"])
        acc_str = "nan" if r["status"] != "ok" else f"{r['accuracy']:.2f}"
        kap_str = "nan" if r["status"] != "ok" else f"{r['kappa']:.4f}"
        print(f"{r['subject']:<8} {trials_str:>8} {acc_str:>10} {kap_str:>10} {r['status']:>10}")

    print("-" * 60)
    if len(ok_results) > 0:
        print(f"Mean Acc:   {np.mean(accs):.2f}% ± {np.std(accs, ddof=1):.2f}%  (n={len(ok_results)})")
        print(f"Mean Kappa: {np.mean(kappas):.4f} ± {np.std(kappas, ddof=1):.4f}  (n={len(ok_results)})")
        print(f"Median Acc: {np.median(accs):.2f}%")
        print(f"Min/Max Acc:{np.min(accs):.2f}% / {np.max(accs):.2f}%")
    else:
        print("没有成功完成的 subject。")

    print(f"\n结果 CSV 已保存: {csv_path}")
    print(f"每个 subject 的混淆矩阵已保存到: {RESULT_DIR}")
    print(f"总耗时: {(time.time() - overall_t0) / 60:.1f} min")
    print("=" * 80)


if __name__ == "__main__":
    main()
