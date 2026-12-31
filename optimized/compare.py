"""Compare the original and optimized fixed-point logits (Windows, Vitis HLS 2020.2)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hls", type=Path, required=True, help="Vitis_HLS/2020.2 directory")
    parser.add_argument("--jobs", type=int, default=6, choices=range(1, 17))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    build = root / "build"
    frames = build / "frames.bin"
    if not frames.exists() or frames.stat().st_size != 281 * 16505:
        parser.error("Run frames.py first")
    toolchain = args.hls.resolve() / "tps/mingw/6.2.0/win64.o/nt/bin"
    os.environ["PATH"] = str(toolchain) + os.pathsep + os.environ["PATH"]
    flags = [str(toolchain / "g++.exe"), "-std=c++11", "-O3", "-w",
             "-I" + str(args.hls.resolve() / "include"), "-I../../hls"]
    subprocess.run(flags + ["-Deegnet=baseline", "-c", "../../hls/eegnet.cpp",
                            "-o", "baseline.o"], cwd=build, check=True)
    subprocess.run(flags + ["../sim/compare.cpp", "../hls/eegnet.cpp", "baseline.o",
                            "-o", "compare.exe"], cwd=build, check=True)

    def compare(first):
        cmd = [str(build / "compare.exe"), str(first), str(args.jobs)]
        return subprocess.check_output(cmd, cwd=build, text=True).splitlines()

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = [line for part in pool.map(compare, range(args.jobs)) for line in part]
    rows.sort(key=lambda line: int(line.split(",")[0]))
    if [int(row.split(",")[0]) for row in rows] != list(range(281)):
        raise RuntimeError("Incomplete regression")
    (build / "fixed.csv").write_text("trial,pred\n" + "\n".join(rows) + "\n", encoding="ascii")
    print("PASS: all 1,124 fixed-point logits match across 281 trials.")


if __name__ == "__main__":
    main()
