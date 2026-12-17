"""The mel front end, written to the spec in SETTINGS.md, checked against the five references.

Parameters, exactly: 16 kHz mono float32; n_fft 512, win 400, hop 160, Hann; center=true with
reflect padding; power 2; onesided; 80 slaney mel filters, slaney norm, not normalised; then
log(max(x, 1e-10)); then one normalisation per clip over every frame and every bin together.
The last line is the one that is easy to get wrong and the one that silently costs the match.
"""
import wave
import numpy as np

SR, N_FFT, WIN, HOP, MELS = 16000, 512, 400, 160, 80


def read_wav(path):
    with wave.open(path) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == SR, (
            w.getnchannels(), w.getsampwidth(), w.getframerate())
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def hz_to_mel(f):
    f = np.asarray(f, dtype=np.float64)
    return np.where(f >= 1000.0, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) / (np.log(6.4) / 27.0),
                    f / (200.0 / 3.0))


def mel_to_hz(m):
    m = np.asarray(m, dtype=np.float64)
    return np.where(m >= 15.0, 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0)), m * (200.0 / 3.0))


def slaney_filters(n_mels=MELS, n_fft=N_FFT, sr=SR):
    fftfreqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    mel_pts = np.linspace(hz_to_mel(0.0), hz_to_mel(sr / 2.0), n_mels + 2)
    hz_pts = mel_to_hz(mel_pts)
    weights = np.zeros((n_mels, fftfreqs.size), dtype=np.float64)
    for i in range(n_mels):
        lower, centre, upper = hz_pts[i], hz_pts[i + 1], hz_pts[i + 2]
        up = (fftfreqs - lower) / max(centre - lower, 1e-12)
        down = (upper - fftfreqs) / max(upper - centre, 1e-12)
        weights[i] = np.maximum(0.0, np.minimum(up, down))
        weights[i] *= (2.0 / (upper - lower))          # slaney: area normalisation
    return weights


def log_mel(samples, filters):
    """torchaudio's MelSpectrogram with center=True, pad_mode="reflect", periodic Hann.

    Built as one strided matrix rather than frame by frame: the in-place window multiply on a
    float32 buffer rounds, and that rounding alone moved the power spectrum by 41% on the first
    frame. Everything here is float64 until the final cast, and the cast is float32 once.
    """
    pad = N_FFT // 2
    padded = np.pad(np.asarray(samples, dtype=np.float64), (pad, pad), mode="reflect")
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(WIN) / WIN)   # periodic, as torch uses
    offset = (N_FFT - WIN) // 2
    frames = 1 + len(samples) // HOP
    idx = np.arange(frames)[:, None] * HOP + np.arange(N_FFT)[None, :]
    chunk = padded[idx].copy()
    chunk[:, :offset] = 0.0
    chunk[:, offset + WIN:] = 0.0
    chunk[:, offset:offset + WIN] *= window
    spec = np.abs(np.fft.rfft(chunk, axis=1)) ** 2
    mel = np.log(np.maximum(spec @ filters.T, 1e-10))
    return ((mel - mel.mean()) / (mel.std() + 1e-6)).astype(np.float32)


def main():
    filters = slaney_filters()
    for name in ("audio-6e3f509d-84330a93", "audio-77c36208-030f68b1", "audio-08315570-c52dab24",
                 "audio-7ee809aa-3707d876", "audio-874e8f97-117f5f45"):
        feats = log_mel(read_wav(f"clips/{name}.wav"), filters)
        np.save(f"/tmp/mel/{name}.mine.npy", feats)
        print("wrote", name, feats.shape)


if __name__ == "__main__":
    main()
