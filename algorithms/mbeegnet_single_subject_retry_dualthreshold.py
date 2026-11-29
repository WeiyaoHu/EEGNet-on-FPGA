"""MB-EEGNet on BCI Competition IV 2a, one subject per run (set SUBJECT).

ICA and z-score fit on AxxT only. Stratified 5-fold CV inside AxxT; a fold is
retrained with a new seed if val_acc < DEAD_ACC_THRESHOLD or
val_kappa < DEAD_KAPPA_THRESHOLD. AxxE is evaluated with the softmax average of
the 5 fold models; a single model trained on all of AxxT is reported for reference.
"""

import os
import warnings
import numpy as np
import scipy.io as sio
import mne
from mne.preprocessing import ICA

from sklearn.model_selection import StratifiedKFold
from sklearn.metrics import (accuracy_score, cohen_kappa_score,
                             classification_report, confusion_matrix)

import tensorflow as tf
from tensorflow.keras.layers import (Input, Conv2D, BatchNormalization,
                                     DepthwiseConv2D, Activation, AveragePooling2D,
                                     Flatten, Dense, Dropout, SeparableConv2D,
                                     Concatenate)
from tensorflow.keras.models import Model
from tensorflow.keras.constraints import max_norm
from tensorflow.keras.callbacks import EarlyStopping
from tensorflow.keras.utils import to_categorical
from tensorflow.keras.losses import CategoricalCrossentropy

warnings.filterwarnings('ignore')

# ==========================================
# 0. Configuration
# ==========================================
SUBJECT = "A04"             # A01 ... A09

SEED = 42
np.random.seed(SEED)
tf.random.set_seed(SEED)
os.environ['PYTHONHASHSEED'] = str(SEED)

try:
    tf.config.experimental.enable_op_determinism()
except AttributeError:
    print("[WARN] enable_op_determinism 需要 TF 2.8+, 跳过")

TRAIN_GDF      = f"D:/Electronic Innovation Environment3/BCICIV_2a_gdf/{SUBJECT}T.gdf"
TEST_GDF       = f"D:/Electronic Innovation Environment3/BCICIV_2a_gdf/{SUBJECT}E.gdf"
TEST_LABEL_MAT = f"D:/Electronic Innovation Environment3/true_labels/{SUBJECT}E.mat"
MODEL_DIR      = f"./mbeegnet_{SUBJECT.lower()}_models"
os.makedirs(MODEL_DIR, exist_ok=True)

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
MAX_EPOCHS     = 300
ES_PATIENCE    = 40

# Dead/weak-start retry. Chance is 25%; requiring kappa as well rejects runs
# with slightly-above-chance accuracy but negative kappa.
DEAD_ACC_THRESHOLD   = 0.45
DEAD_KAPPA_THRESHOLD = 0.10
MAX_RETRIES          = 5


# ==========================================
# 1. Preprocessing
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
# 2. Training session
# ==========================================
print("=" * 70)
print(f" Subject {SUBJECT} - Step 1/4: 加载训练集 {SUBJECT}T")
print("=" * 70)

raw_train, ica_train = load_and_preprocess(TRAIN_GDF, fit_ica=True)
events_train, event_dict_train = mne.events_from_annotations(raw_train, verbose=False)
train_event_id = {}
for code, name in [('769', 'left'), ('770', 'right'), ('771', 'foot'), ('772', 'tongue')]:
    if code in event_dict_train:
        train_event_id[name] = event_dict_train[code]
epochs_train, _ = make_epochs(raw_train, train_event_id)
X_train_raw = epochs_train.get_data(copy=False)
y_train_mne = epochs_train.events[:, -1]

NAME_TO_LABEL = {'left': 1, 'right': 2, 'foot': 3, 'tongue': 4}
label_map = {raw_id: NAME_TO_LABEL[name] for name, raw_id in epochs_train.event_id.items()}
y_train = np.array([label_map[v] for v in y_train_mne])

unique, counts = np.unique(y_train, return_counts=True)
print(f"训练集: X 形状 {X_train_raw.shape}, "
      f"标签分布 {dict(zip(unique.tolist(), counts.tolist()))}")


# ==========================================
# 3. Evaluation session
# ==========================================
print("\n" + "=" * 70)
print(f" Subject {SUBJECT} - Step 2/4: 加载测试集 {SUBJECT}E")
print("=" * 70)

raw_test, _ = load_and_preprocess(TEST_GDF, ica_obj=ica_train, fit_ica=False)
events_test, event_dict_test = mne.events_from_annotations(raw_test, verbose=False)

if '783' in event_dict_test:
    cue_code = event_dict_test['783']
    test_event_id = {'unknown': cue_code}
elif '768' in event_dict_test:
    cue_code = event_dict_test['768']
    test_event_id = {'trial': cue_code}
else:
    raise RuntimeError("测试集找不到 cue 事件")

all_cue_event_indices = np.where(events_test[:, 2] == cue_code)[0]
print(f"测试集: 找到 {len(all_cue_event_indices)} 个 cue 事件 (期望 288)")

epochs_test, _ = make_epochs(raw_test, test_event_id)
X_test_raw = epochs_test.get_data(copy=False)

mat = sio.loadmat(TEST_LABEL_MAT)
y_test_full = mat['classlabel'].flatten().astype(int)
cue_idx_to_trial = {idx: i for i, idx in enumerate(all_cue_event_indices)}
trial_indices = np.array([cue_idx_to_trial[s] for s in epochs_test.selection])
y_test = y_test_full[trial_indices]

assert len(X_test_raw) == len(y_test), \
    f"测试集 epoch 数 ({len(X_test_raw)}) 和标签数 ({len(y_test)}) 不一致!"

unique, counts = np.unique(y_test, return_counts=True)
print(f"测试集: X 形状 {X_test_raw.shape}, "
      f"标签分布 {dict(zip(unique.tolist(), counts.tolist()))}")
print(f"被剔除的 trial 数: {288 - len(y_test)} (artifact)")


# ==========================================
# 4. Z-score and reshape
# ==========================================
X_mean = np.mean(X_train_raw, axis=(0, 2), keepdims=True)
X_std  = np.std (X_train_raw, axis=(0, 2), keepdims=True)

X_train = np.expand_dims((X_train_raw - X_mean) / (X_std + 1e-8), axis=-1)
X_test  = np.expand_dims((X_test_raw  - X_mean) / (X_std + 1e-8), axis=-1)
y_train_idx = y_train - 1
y_test_idx  = y_test  - 1
y_train_oh  = to_categorical(y_train_idx, num_classes=N_CLASSES)


# ==========================================
# 5. MB-EEGNet model
# ==========================================
def eegnet_branch(input_tensor, F1, kern_length, D, F2, dropout_rate,
                  Chans, name_prefix):
    x = Conv2D(F1, (1, kern_length), padding='same', use_bias=False,
               name=f'{name_prefix}_conv1')(input_tensor)
    x = BatchNormalization(name=f'{name_prefix}_bn1')(x)
    x = DepthwiseConv2D((Chans, 1), use_bias=False, depth_multiplier=D,
                        depthwise_constraint=max_norm(1.0),
                        name=f'{name_prefix}_dwconv')(x)
    x = BatchNormalization(name=f'{name_prefix}_bn2')(x)
    x = Activation('elu', name=f'{name_prefix}_act1')(x)
    x = AveragePooling2D((1, 4), name=f'{name_prefix}_pool1')(x)
    x = Dropout(dropout_rate, name=f'{name_prefix}_drop1')(x)
    x = SeparableConv2D(F2, (1, 16), use_bias=False, padding='same',
                        name=f'{name_prefix}_sepconv')(x)
    x = BatchNormalization(name=f'{name_prefix}_bn3')(x)
    x = Activation('elu', name=f'{name_prefix}_act2')(x)
    x = AveragePooling2D((1, 8), name=f'{name_prefix}_pool2')(x)
    x = Dropout(dropout_rate, name=f'{name_prefix}_drop2')(x)
    x = Flatten(name=f'{name_prefix}_flatten')(x)
    return x


def build_mbeegnet(nb_classes=N_CLASSES, Chans=N_CHANS, Samples=SAMPLES):
    """MB-EEGNet: three parallel EEGNet branches with temporal kernels 16 / 32 / 64."""
    inp = Input(shape=(Chans, Samples, 1), name='input')
    b1 = eegnet_branch(inp, F1=4,  kern_length=16, D=2, F2=8,
                       dropout_rate=0.1, Chans=Chans, name_prefix='b1')
    b2 = eegnet_branch(inp, F1=8,  kern_length=32, D=2, F2=16,
                       dropout_rate=0.2, Chans=Chans, name_prefix='b2')
    b3 = eegnet_branch(inp, F1=16, kern_length=64, D=2, F2=32,
                       dropout_rate=0.3, Chans=Chans, name_prefix='b3')
    merged = Concatenate(name='concat')([b1, b2, b3])
    out = Dense(nb_classes, activation='softmax',
                kernel_constraint=max_norm(0.5), name='output')(merged)
    model = Model(inputs=inp, outputs=out, name='MBEEGNet')
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=1e-3),
        loss=CategoricalCrossentropy(),
        metrics=['accuracy']
    )
    return model


print("\n" + "=" * 70)
print(" MBEEGNet 模型结构")
print("=" * 70)
_demo = build_mbeegnet()
_demo.summary(line_length=100)
del _demo


# ==========================================
# 6. Dead/weak-start retry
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

        early_stop = EarlyStopping(
            monitor='val_accuracy', mode='max',
            patience=ES_PATIENCE, restore_best_weights=True
        )
        model = build_mbeegnet()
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
        tf.keras.backend.clear_session()

    # No attempt passed: return the best fallback, marked DEAD
    print(f"  [WARN] Fold {fold_no}: 重试 {max_retries} 次仍未达标，"
          f"采用 fallback attempt {best['attempt']} "
          f"(val_acc={best['val_acc'] * 100:.2f}%, val_kappa={best['val_kappa']:.4f})")
    return best['model'], best['val_acc'], best['val_kappa'], best['best_epoch'], max_retries, False

# ==========================================
# 7. 5-fold CV
# ==========================================
print("\n" + "=" * 70)
print(f" Subject {SUBJECT} - Step 3/4: {N_FOLDS}-Fold CV")
print(f" Dead/weak-start 重训机制: acc_threshold={DEAD_ACC_THRESHOLD}, "
      f"kappa_threshold={DEAD_KAPPA_THRESHOLD}, max_retries={MAX_RETRIES}")
print("=" * 70)

skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=SEED)
cv_accuracies  = []
cv_kappas      = []
cv_models      = []
cv_best_epochs = []
cv_attempts    = []
cv_succeeded   = []

for fold_no, (tr_idx, vl_idx) in enumerate(skf.split(X_train, y_train_idx), 1):
    print(f"\n--- Fold {fold_no}/{N_FOLDS} ---")

    model, val_acc_hist, val_kap_hist, best_epoch, attempts, succeeded = train_fold_with_retry(
        X_train[tr_idx], y_train_oh[tr_idx],
        X_train[vl_idx], y_train_oh[vl_idx],
        fold_no=fold_no, base_seed=SEED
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

    model_path = os.path.join(MODEL_DIR, f"fold{fold_no}.keras")
    model.save(model_path)
    cv_models.append(model)

    status = "OK" if succeeded else "DEAD"
    print(f"  >>> Fold {fold_no} [{status}] val_acc={acc * 100:5.2f}% "
          f"val_kappa={kap:.4f} attempts={attempts} saved->{model_path}")

print("\n" + "-" * 70)
print(f"5-Fold CV 汇总 (Subject {SUBJECT}):")
print(f"  Accuracy:    {np.mean(cv_accuracies):.2f}% (±{np.std(cv_accuracies):.2f}%)")
print(f"  Kappa:       {np.mean(cv_kappas):.4f}    (±{np.std(cv_kappas):.4f})")
print(f"  平均最佳 epoch: {int(np.mean(cv_best_epochs))}")
print(f"  重训情况:    总训练次数 {sum(cv_attempts)} (最少 {N_FOLDS})")
print(f"  达标 fold 数:  {sum(cv_succeeded)}/{N_FOLDS}")
if sum(cv_succeeded) < N_FOLDS:
    bad_folds = [i + 1 for i, s in enumerate(cv_succeeded) if not s]
    print(f"  [WARN] 以下折在 {MAX_RETRIES} 次重训后仍未达到 acc/kappa 双阈值: {bad_folds}")
print("-" * 70)


# ==========================================
# 8. AxxE test: 5-fold ensemble
# ==========================================
print("\n" + "=" * 70)
print(f" Subject {SUBJECT} - Step 4/4: 最终评估 (5-Fold 模型集成)")
print("=" * 70)

test_probs = np.mean(
    [m.predict(X_test, verbose=0) for m in cv_models], axis=0
)
y_pred = np.argmax(test_probs, axis=1)

test_acc = accuracy_score(y_test_idx, y_pred)
test_kap = cohen_kappa_score(y_test_idx, y_pred)

print(f"\n>>> {SUBJECT}E 盲测结果 (MBEEGNet 5-Fold 集成) <<<")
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


# ==========================================
# 9. Baseline: single model trained on all of AxxT
# ==========================================
print("\n" + "=" * 70)
print(f" [对照实验] 全量 {SUBJECT}T 训练单模型 (仅参考)")
print("=" * 70)

avg_best_epoch = int(np.mean(cv_best_epochs))
final_epochs   = int(avg_best_epoch * 1.1)
print(f"使用 CV 估计的平均最佳 epoch={avg_best_epoch}, 全量训练 {final_epochs} epoch...")

# Fixed seed, different from the CV seeds
np.random.seed(SEED + 99999)
tf.random.set_seed(SEED + 99999)

final_model = build_mbeegnet()
final_model.fit(
    X_train, y_train_oh,
    epochs=final_epochs, batch_size=BATCH_SIZE, verbose=0
)
final_model.save(os.path.join(MODEL_DIR, "fullrun.keras"))

y_pred_full = np.argmax(final_model.predict(X_test, verbose=0), axis=1)
acc_full = accuracy_score(y_test_idx, y_pred_full)
kap_full = cohen_kappa_score(y_test_idx, y_pred_full)

print(f"\n[对照] 全量单模型: Acc {acc_full * 100:.2f}%, Kappa {kap_full:.4f}")
print(f"[最终] 5-Fold 集成: Acc {test_acc * 100:.2f}%, Kappa {test_kap:.4f}")


# ==========================================
# 10. Summary
# ==========================================
print("\n" + "=" * 70)
print(f" Subject {SUBJECT} 流程结束")
print("=" * 70)
print(f"模型保存目录: {MODEL_DIR}")
print(f"  - fold1.keras ~ fold{N_FOLDS}.keras: 集成成员")
print(f"  - fullrun.keras: 对照实验单模型")
print(f"\n训练统计:")
print(f"  总训练次数: {sum(cv_attempts)} (最少 {N_FOLDS})")
print(f"  达标 fold: {sum(cv_succeeded)}/{N_FOLDS}")
print(f"\n{SUBJECT}E 测试结果 (MBEEGNet 5-Fold 集成):")
print(f"  Accuracy = {test_acc * 100:.2f}%")
print(f"  Kappa    = {test_kap:.4f}")
print("=" * 70)