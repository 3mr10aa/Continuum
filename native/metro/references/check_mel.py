"""Run the numpy mel specification over the five reference clips and compare.

    python3 native/metro/references/check_mel.py

Needs numpy only. Prints one line per clip and PASS when every clip is under 1e-3.
`--got <dir>` compares against arrays some other implementation wrote (one .npy per clip,
named like the clip), which is how the C++ port will be checked once it exists:

    python3 native/metro/references/check_mel.py --got /tmp/port-out
"""
import argparse
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mel as spec  # noqa: E402

BAR = 1e-3
CLIPS = sorted(p.stem for p in HERE.glob("audio-*.wav"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--got", default="", help="directory of .npy arrays to check instead of the spec")
    args = ap.parse_args()
    filters = spec.slaney_filters()
    worst = 0.0
    failed = []
    for clip in CLIPS:
        ref = np.load(HERE / f"{clip}.npy").astype(np.float32)
        if args.got:
            path = pathlib.Path(args.got) / f"{clip}.npy"
            if not path.exists():
                print(f"clip={clip} MISSING {path}")
                failed.append(clip)
                continue
            got = np.load(path).astype(np.float32)
        else:
            got = spec.log_mel(spec.read_wav(str(HERE / f"{clip}.wav")), filters)
        if got.shape != ref.shape:
            print(f"clip={clip} SHAPE MISMATCH reference={ref.shape} got={got.shape}")
            failed.append(clip)
            continue
        d = np.abs(got - ref)
        worst = max(worst, float(d.max()))
        ok = d.max() < BAR
        if not ok:
            failed.append(clip)
        print(f"clip={clip} frames={ref.shape[0]} max_abs_diff={d.max():.6f} "
              f"mean_abs_diff={d.mean():.6f} p99={np.percentile(d, 99):.6f} "
              f"{'PASS' if ok else 'FAIL'}")
    if failed:
        print(f"FAIL: {len(failed)} of {len(CLIPS)} clips differ (worst {worst:.6f}); do not quote an accuracy number")
        return 1
    print(f"PASS: all {len(CLIPS)} clips under {BAR} (worst {worst:.6f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
