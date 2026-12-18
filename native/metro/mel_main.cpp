// The port's own entry point: a wav in, a .npy of features out.
//
// It exists so the front end can be checked against the five reference arrays without a model,
// a decoder or a microphone: check_mel.py --got <dir> reads exactly these files. The app's own
// path reaches the same function through main.cpp.
#include <cstdio>
#include <string>
#include <vector>

#include "mel.hpp"

int main(int argc, char** argv) {
  if (argc != 3) {
    std::fprintf(stderr, "usage: mel <clip.wav> <out.npy>\n");
    return 2;
  }
  std::string error;
  const metro::MelParams params;
  const std::vector<float> samples = metro::read_wav_16k_mono(argv[1], &error);
  if (samples.empty()) {
    std::fprintf(stderr, "mel: %s\n", error.c_str());
    return 1;
  }
  const std::vector<double> filters = metro::slaney_filters(params);
  int frames = 0;
  const std::vector<float> feats = metro::log_mel(samples, params, filters, &frames);
  if (feats.empty()) {
    std::fprintf(stderr, "mel: %s produced no frames\n", argv[1]);
    return 1;
  }
  if (!metro::write_npy_f32(argv[2], feats.data(), frames, params.mels, &error)) {
    std::fprintf(stderr, "mel: %s\n", error.c_str());
    return 1;
  }
  std::printf("mel: %s -> %s  %d frames x %d mels\n", argv[1], argv[2], frames, params.mels);
  return 0;
}
