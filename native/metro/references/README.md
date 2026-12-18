# The mel check, as a command anyone can run

    python3 native/metro/references/check_mel.py

`check_mel.py` runs `mel.py` over the five clips below and prints, per clip, the frame count
and the maximum, mean and p99 absolute difference against the reference arrays in this
directory. It prints PASS when every one of them is under 1e-3, and exits non-zero when any
clip is over. It needs numpy and nothing else - no torch, no torchaudio. build-windows runs it
as a step before the metro build, so a regression in the front end fails a run instead of
being noticed later.

`mel_compare.py` is the ASR lane's own script from the package and is kept only as a record of
where the check came from. **It is not the command to run**: it takes two arguments, reads a
`mel_ref/` directory that is not in this tree, and dies with an IndexError if called the way
the first version of this file said. Use `check_mel.py`.

`mel.py` is the numpy specification. **It is not the port.** The C++ front end in
`native/metro` is not in a build yet: `native/metro/main.cpp` still says so, and this check has
never been run against the port's own output. When the port exists, the same script runs
against its output and the table below is only true of the spec until then.

## What the references are

`audio-*.wav` are the five clips, already 16 kHz mono PCM_16, and `audio-*.npy` are the
features `metro_asr/data/features.py` (`LogMelFeatureExtractor`) produced from them with
torchaudio 2.11.0 - float32, shape (frames, 80). The clips came in the melcheck package from
the ASR lane; they are committed here so the check does not depend on that package, a Drive
link, or anyone's sign-in.

| clip | frames | max_abs_diff | mean_abs_diff | p99 |
| --- | --- | --- | --- | --- |
| audio-6e3f509d | 150 | 0.000111 | 0.000032 | 0.000098 |
| audio-77c36208 | 1610 | 0.000130 | 0.000003 | 0.000010 |
| audio-08315570 | 1468 | 0.000074 | 0.000004 | 0.000011 |
| audio-874e8f97 | 1018 | 0.000077 | 0.000005 | 0.000015 |
| audio-7ee809aa | 710 | 0.000089 | 0.000007 | 0.000020 |

Those five rows are what `mel_compare.py` printed against `mel.py` at commit 0cb7045 and
again when this directory was added. Rerun it; if the numbers move, the table is wrong, not
the script.
