"""Build the exact A01E UART byte stream used by send.ps1."""
import argparse
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "python"))
from host_sender import build_frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", type=Path, default=HERE.parent / "python" / "golden")
    args = parser.parse_args()
    x = np.load(args.golden / "X_test_int8.npy")
    y = np.load(args.golden / "y_test.npy")
    if x.shape != (281, 22, 750) or x.dtype != np.int8:
        raise ValueError("Expected A01E input of shape (281, 22, 750), dtype int8")
    if y.shape != (len(x),) or not np.isin(y, [1, 2, 3, 4]).all():
        raise ValueError("Expected one label in 1..4 per trial")
    frames = b"".join(build_frame(i, int(label) - 1, trial) for i, (trial, label)
                      in enumerate(zip(x, y)))
    out = HERE / "build" / "frames.bin"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(frames)
    print(f"Wrote {len(x)} frames ({len(frames)} bytes) to {out}")


if __name__ == "__main__":
    main()
