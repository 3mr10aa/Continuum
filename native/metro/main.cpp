// metro: the ONNX runtime for the voice path, and the CTC decoder that is proved without it.
//
// Two things live here on purpose. `--self-test` runs the decoder on a synthetic set of frame
// decisions and prints what it made of them, so the half that needs no model can be built and
// checked on any machine, including CI with no weights. The inference half is behind
// METRO_WITH_ONNXRUNTIME: a build without onnxruntime is a build that says so and exits 3,
// because the app falls back to whisper-cli rather than pretending this engine works.
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#include "ctc.hpp"
#include "mel.hpp"

#ifdef METRO_WITH_ONNXRUNTIME
#include <onnxruntime_c_api.h>
#endif

namespace {

// The vocabulary as a text file: one token per line, line number is the id. This is the shape
// bpe.vocab arrives in; the SentencePiece binary is a separate file and is not read here.
std::vector<std::string> read_vocab(const std::string& path) {
  std::vector<std::string> words;
  std::ifstream in(path);
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    words.push_back(line);
  }
  return words;
}

// A frame decision per row, one score per vocabulary entry, so the decoder can be exercised
// with no model: the fixture says which id wins each frame and the test knows the answer.
int self_test() {
  const std::vector<std::string> words = {"<blank>", "a", "b", " ", "c"};
  const int frames = 8;
  const int vocab = static_cast<int>(words.size());
  // The winning id per frame, and a second-best score well below it in every row.
  const int winners[8] = {1, 1, 0, 2, 2, 3, 3, 4};
  std::vector<float> logits(static_cast<size_t>(frames) * vocab, 0.0f);
  for (int f = 0; f < frames; ++f) {
    for (int v = 0; v < vocab; ++v) {
      logits[static_cast<size_t>(f) * vocab + v] = (v == winners[f]) ? 4.0f : 0.5f;
    }
  }
  const std::string got = metro::decode(logits, frames, vocab, 0, words);
  // [1,1,0,2,2,3,3,4] collapses to [1,0,2,3,4] and the blank goes: 1 2 3 4 -> "ab c"
  const std::string want = "ids 1 2 3 4\ntext ab c\n";
  std::fputs(got.c_str(), stdout);
  if (got != want) {
    std::fprintf(stderr, "self-test FAILED: wanted [%s]\n", want.c_str());
    return 1;
  }
  std::puts("self-test ok");
  return 0;
}

void usage() {
  std::puts(
      "metro --self-test\n"
      "metro --model <metro.onnx> --vocab <bpe.vocab> --audio <16k mono wav> [--json]\n"
      "\n"
      "Without onnxruntime in the build, the model form exits 3 and says so: the app falls\n"
      "back to whisper-cli rather than reporting an engine that cannot run.\n");
}

}  // namespace

int main(int argc, char** argv) {
  std::string model, vocab, audio;
  bool json = false;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--self-test") return self_test();
    if (arg == "--help" || arg == "-h") { usage(); return 0; }
    if (arg == "--json") { json = true; continue; }
    const bool wants_value = (arg == "--model" || arg == "--vocab" || arg == "--audio");
    if (wants_value && i + 1 < argc) {
      const std::string value = argv[++i];
      if (arg == "--model") model = value;
      if (arg == "--vocab") vocab = value;
      if (arg == "--audio") audio = value;
      continue;
    }
    std::fprintf(stderr, "metro: unknown argument %s\n", arg.c_str());
    usage();
    return 2;
  }
  if (model.empty() || vocab.empty() || audio.empty()) {
    usage();
    return 2;
  }
#ifndef METRO_WITH_ONNXRUNTIME
  std::fprintf(stderr,
               "metro: this build has no onnxruntime, so it cannot load %s. The app falls back "
               "to whisper-cli.\n", model.c_str());
  return 3;
#else
  const std::vector<std::string> words = read_vocab(vocab);
  if (words.empty()) {
    std::fprintf(stderr, "metro: the vocabulary at %s is empty\n", vocab.c_str());
    return 2;
  }
  // The front end exists now and is held to the five reference arrays by the CI gate, so what
  // is missing is only the model session. The features are computed here rather than passed in:
  // a decoder fed a spectrogram from somewhere else would not be this front end.
  std::string wav_error;
  const std::vector<float> samples = metro::read_wav_16k_mono(audio, &wav_error);
  if (samples.empty()) {
    std::fprintf(stderr, "metro: %s\n", wav_error.c_str());
    return 2;
  }
  const metro::MelParams params;
  const std::vector<double> filters = metro::slaney_filters(params);
  int frames = 0;
  const std::vector<float> feats = metro::log_mel(samples, params, filters, &frames);
  if (feats.empty()) {
    std::fprintf(stderr, "metro: the front end produced no frames from %s\n", audio.c_str());
    return 2;
  }
  std::fprintf(stderr,
               "metro: the mel front end produced %d frames x %d mels; the model session is "
               "the part still missing, so nothing is decoded and no accuracy is claimed\n",
               frames, params.mels);
  (void)json;
  return 4;
#endif
}
