"""Send 281 A01E trials and time the UART replies. Use --baud 3000000 --window 1 for the original design and Opt1."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
from pathlib import Path
import struct
from threading import Event
import time

BUILD = Path(__file__).resolve().parent / "build"
COUNT = 281
FRAME_SIZE = 16505  # AA, two-byte ID, label, 16500 samples, XOR


def load_reference():
    path = BUILD / "fixed.csv"
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != COUNT or any(row.get("trial") != str(i) or
                                 row.get("pred") not in ("0", "1", "2", "3")
                                 for i, row in enumerate(rows)):
        raise ValueError("Invalid fixed.csv. Run compare.py again.")
    return [int(row["pred"]) for row in rows]


def write_data(ser, data):
    if ser.write(data) != len(data):
        raise IOError("Incomplete UART write")


def stream(ser, frames, stop):
    # Keep writing without waiting for replies. Each block takes < 1 s at 3 Mbaud.
    block = 16 * FRAME_SIZE
    for offset in range(0, len(frames), block):
        if stop.is_set():
            break
        write_data(ser, frames[offset:offset + block])


def read_prediction(ser, trial):
    reply = ser.read(4)
    if len(reply) != 4:
        raise TimeoutError(f"Trial {trial}: received {len(reply)}/4 reply bytes")
    header, tid, pred = struct.unpack(">BHB", reply)
    if header != 0x55 or tid != trial:
        raise ValueError(f"Trial {trial}: invalid reply {reply.hex()}")
    if pred == 0xFF:
        raise ValueError(f"Trial {trial}: FPGA rejected the checksum or label")
    if pred > 3:
        raise ValueError(f"Trial {trial}: invalid prediction {pred}")
    return pred


def run(ser, frames, window):
    results = []
    sent = 0
    stop = Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        start = time.perf_counter()
        # Window 0 transmits and receives concurrently. Windows 1 and 2
        # limit the number of trials sent but not yet acknowledged.
        writer = pool.submit(stream, ser, frames, stop) if window == 0 else None
        try:
            for i in range(COUNT):
                while window and sent < min(i + window, COUNT):
                    write_data(ser, frames[sent * FRAME_SIZE:(sent + 1) * FRAME_SIZE])
                    sent += 1
                pred = read_prediction(ser, i)
                results.append((pred, (time.perf_counter() - start) * 1000))
        finally:
            stop.set()
            if writer is not None:
                writer.result()  # Propagate background write failures before closing the port.
    return results


def report(results, frames, reference, baud, window):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out = BUILD / f"run_{baud}_w{window}_{stamp}.csv"
    hits = mismatches = 0
    prev = 0.0
    with out.open("x", newline="", encoding="utf-8") as f:
        csv_out = csv.writer(f)
        csv_out.writerow(("trial", "pred", "elapsed_ms", "interval_ms"))
        for i, (pred, elapsed) in enumerate(results):
            hits += pred == frames[i * FRAME_SIZE + 3]
            if reference is not None and pred != reference[i]:
                mismatches += 1
            csv_out.writerow((i, pred, f"{elapsed:.5f}", f"{elapsed - prev:.5f}"))
            prev = elapsed
    print(f"Baud={baud} Window={window} Correct={hits}/{COUNT} ({hits / COUNT:.2%}) "
          f"Total_ms={prev:.3f} Mean_interval_ms={prev / COUNT:.3f}")
    print(f"Results: {out}")
    if reference is not None:
        if mismatches:
            raise ValueError(f"{mismatches} predictions differ from the fixed-point model.")
        print("All predicted classes match the fixed-point model.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="USB UART port, e.g. COM3")
    parser.add_argument("--baud", type=int, choices=(3000000, 4000000, 6000000, 12000000),
                        default=6000000)
    parser.add_argument("--window", type=int, choices=(0, 1, 2), default=2,
                        help="0 streams continuously, 1 waits for each reply, 2 keeps up to two in flight")
    parser.add_argument("--check-fixed", action="store_true", help="Check predictions against fixed.csv")
    args = parser.parse_args()
    if args.window == 0 and args.baud > 6000000:
        parser.error("At 12 Mbaud, use --window 1 or 2 to prevent input overrun.")

    try:
        frames = (BUILD / "frames.bin").read_bytes()
        if len(frames) != COUNT * FRAME_SIZE:
            raise ValueError("Invalid frames.bin. Run frames.py again.")
        reference = load_reference() if args.check_fixed else None
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))

    try:
        import serial
    except ImportError:
        parser.error("Install pySerial with python -m pip install pyserial")
    try:
        with serial.Serial(args.port, args.baud, timeout=2, write_timeout=3) as ser:
            time.sleep(0.25)
            ser.reset_input_buffer()
            results = run(ser, frames, args.window)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{exc}. Check the port and switches, then reset the board before retrying.")
    try:
        report(results, frames, reference, args.baud, args.window)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))


if __name__ == "__main__":
    main()
