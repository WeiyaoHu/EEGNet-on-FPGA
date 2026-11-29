"""PC side: send preprocessed INT8 trials to the Nexys A7 over UART, collect the
predictions and print Accuracy / Precision / Recall / F1 / Kappa / confusion matrix.

Input: golden/X_test_int8.npy and y_test.npy from export_golden.py.

Frames:
  PC -> FPGA:  AA | id(2, BE) | label(1) | 16500 B INT8 | XOR(1)
  FPGA -> PC:  55 | id(2, BE) | pred(1)
The label is used only for on-board statistics and display.

Usage:
  python host_sender.py --dry-run                          # offline check, no board
  python host_sender.py --port COM3 --baud 3000000
  python host_sender.py --port COM3 --baud 921600 --n 40   # first 40 trials
"""
import os
import sys
import time
import argparse
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden")
CLASS_NAMES = ['Left', 'Right', 'Foot', 'Tongue']

HDR_TX, HDR_RX = 0xAA, 0x55
N_FEAT = 22 * 750   # 16500


def xor_checksum(b: bytes) -> int:
    c = 0
    for x in b:
        c ^= x
    return c & 0xFF


def build_frame(trial_id: int, true_label: int, feat_int8: np.ndarray) -> bytes:
    payload = bytearray()
    payload.append(HDR_TX)
    payload += int(trial_id).to_bytes(2, 'big')
    payload.append(int(true_label) & 0xFF)
    payload += (feat_int8.astype(np.int16) & 0xFF).astype(np.uint8).tobytes()  # signed->byte
    frame = bytes(payload)
    return frame + bytes([xor_checksum(frame[1:])])   # XOR over id..data


def parse_reply(ser) -> tuple:
    # wait for 0x55 header
    while True:
        h = ser.read(1)
        if not h:
            return None
        if h[0] == HDR_RX:
            break
    body = ser.read(3)   # id(2) + pred(1); the board sends no XOR
    if len(body) < 3:
        return None
    tid = int.from_bytes(body[0:2], 'big')
    pred = body[2]
    return tid, pred


def report(y_true, y_pred, n):
    from sklearn.metrics import (accuracy_score, cohen_kappa_score,
                                 classification_report, confusion_matrix)
    y_true = np.array(y_true); y_pred = np.array(y_pred)
    acc = accuracy_score(y_true, y_pred)
    kap = cohen_kappa_score(y_true, y_pred)
    print("\n" + "=" * 60)
    print(f"板上实测结果 ({n} trial)")
    print("=" * 60)
    print(f"Accuracy: {acc*100:.2f}%   Kappa: {kap:.4f}")
    print("\n" + classification_report(y_true, y_pred, labels=[0, 1, 2, 3],
                                       target_names=CLASS_NAMES, digits=4, zero_division=0))
    print("混淆矩阵 (行=真实, 列=预测):")
    print(confusion_matrix(y_true, y_pred))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', default=None, help='串口, 如 COM3')
    ap.add_argument('--baud', type=int, default=115200)
    ap.add_argument('--n', type=int, default=0, help='只发前 N 条 (0=全部)')
    ap.add_argument('--dry-run', action='store_true', help='不连接开发板, 用浮点模型预测检查统计逻辑')
    ap.add_argument('--timeout', type=float, default=5.0)
    args = ap.parse_args()

    X = np.load(os.path.join(GOLDEN, "X_test_int8.npy"))   # (N,22,750) int8
    y = np.load(os.path.join(GOLDEN, "y_test.npy")) - 1    # 0..3
    N = len(X) if args.n == 0 else min(args.n, len(X))

    if args.dry_run:
        pred_golden = np.load(os.path.join(GOLDEN, "pred_float.npy"))   # 0..3
        print("[dry-run] 用浮点模型预测检查统计逻辑, 不连接开发板")
        report(y[:N], pred_golden[:N], N)
        return

    if not args.port:
        print("请用 --port 指定串口, 或 --dry-run 自检"); sys.exit(1)

    import serial
    ser = serial.Serial(args.port, args.baud, timeout=args.timeout)
    time.sleep(0.2)
    print(f"已打开 {args.port} @ {args.baud}, 发送 {N} 条 trial...")

    preds, trues = [], []
    t0 = time.time()
    for i in range(N):
        frame = build_frame(i, int(y[i]), X[i].ravel())
        ser.write(frame)
        rep = parse_reply(ser)
        if rep is None:
            print(f"[ERR] trial {i} 无回复 (超时)"); continue
        tid, pred = rep
        preds.append(pred); trues.append(int(y[i]))
        mark = "OK " if pred == y[i] else "XX "
        print(f"  trial {i:3d} (id={tid:3d}) pred={CLASS_NAMES[pred]:6s} "
              f"true={CLASS_NAMES[y[i]]:6s} {mark}")
    ser.close()
    print(f"\n用时 {time.time()-t0:.1f}s")
    if preds:
        report(trues, preds, len(preds))


if __name__ == "__main__":
    main()
