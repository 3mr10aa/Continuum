"""Compare the app's C++ log-mel against the Python reference.
Run: python3 mel_compare.py <your_features.npy> <clip_name.wav>
Your file must be a float32 array of shape (frames, 80), same frame count as the reference.
"""
import sys, numpy as np

ref = np.load("mel_ref/" + sys.argv[2].replace(".wav", ".npy"))
got = np.load(sys.argv[1]).astype(np.float32)
if got.shape != ref.shape:
    print(f"SHAPE MISMATCH reference={ref.shape} yours={got.shape}")
    sys.exit(1)
d = np.abs(got - ref)
print(f"clip={sys.argv[2]} frames={ref.shape[0]} max_abs_diff={d.max():.6f} "
      f"mean_abs_diff={d.mean():.6f} p99={np.percentile(d, 99):.6f}")
print("PASS" if d.max() < 1e-3 else "FAIL: features differ, do not quote 35.1%")
