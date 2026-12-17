// The mel front end, in C++, to the spec that native/metro/mel.py holds.
//
// The numpy file is the specification and the five arrays in references/ are what it is held
// to; this is the same arithmetic in the language that ships. Nothing here is allowed to
// invent a parameter: 16 kHz mono float32, n_fft 512, win 400, hop 160, periodic Hann,
// center=true with reflect padding, power spectrum, 80 slaney mel filters with slaney area
// normalisation and no filter normalisation, log(max(x, 1e-10)), then one normalisation per
// clip over every frame and every bin together.
//
// Two details are load-bearing and were the whole difference between matching and not:
// the window covers offsets 56..456 of the 512-sample frame (torch centres a 400-sample
// window inside 512), and the accumulation is double until the single cast to float32 at the
// end, because an in-place float32 window multiply moves the first frame's first bin by 41%.
#ifndef METRO_MEL_HPP
#define METRO_MEL_HPP

#include <cstddef>
#include <string>
#include <vector>

namespace metro {

struct MelParams {
  int sr = 16000;
  int n_fft = 512;
  int win = 400;
  int hop = 160;
  int mels = 80;
};

// 16-bit mono PCM at 16 kHz, the shape the voice clips arrive in. Returns empty on anything
// else rather than resampling: a front end that quietly accepts the wrong rate produces a
// plausible spectrogram of the wrong thing.
std::vector<float> read_wav_16k_mono(const std::string& path, std::string* error);

// mels x (n_fft/2 + 1), slaney scale, slaney area normalisation.
std::vector<double> slaney_filters(const MelParams& p);

// frames x mels, row-major, normalised per clip. frames = 1 + samples/hop, as torchaudio's
// center=true gives.
std::vector<float> log_mel(const std::vector<float>& samples, const MelParams& p,
                           const std::vector<double>& filters, int* frames_out);

// A .npy of float32, shape (rows, cols), which is what check_mel.py --got reads.
bool write_npy_f32(const std::string& path, const float* data, int rows, int cols,
                   std::string* error);

}  // namespace metro

#endif  // METRO_MEL_HPP
