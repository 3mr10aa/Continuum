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
#include "metro_ctc_decode.h"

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

#ifdef METRO_WITH_ONNXRUNTIME
#if defined(_WIN32)
using OrtPath = std::wstring;
OrtPath to_ort_path(const std::string& s) { return OrtPath(s.begin(), s.end()); }
#else
using OrtPath = std::string;
OrtPath to_ort_path(const std::string& s) { return s; }
#endif

std::string json_escape(const std::string& in) {
  std::string out;
  for (unsigned char c : in) {
    if (c == '"' || c == '\\') { out.push_back('\\'); out.push_back(static_cast<char>(c)); }
    else if (c == '\n') out += "\\n";
    else if (c == '\r') out += "\\r";
    else if (c == '\t') out += "\\t";
    else if (c < 0x20) { char b[8]; std::snprintf(b, sizeof b, "\\u%04x", c); out += b; }
    else out.push_back(static_cast<char>(c));
  }
  return out;
}

// The model, run: one session, the features in, logprobs out, argmax per frame, and the text
// from the decoder the voice lane proved against the same five clips. Greedy, no beam search and
// no language model, because that is the path that was measured.
int run_model(const std::string& model, const std::string& pieces_path,
              const std::vector<float>& feats, int frames, bool json) {
  const OrtApi* api = OrtGetApiBase()->GetApi(ORT_API_VERSION);
  if (api == nullptr) {
    std::fprintf(stderr, "metro: onnxruntime did not hand out an API table\n");
    return 5;
  }
  auto chk = [api](OrtStatus* st) -> bool {
    if (st == nullptr) return true;
    std::fprintf(stderr, "metro: %s\n", api->GetErrorMessage(st));
    api->ReleaseStatus(st);
    return false;
  };
  MetroCtcDecoder decoder;
  if (!decoder.LoadVocab(pieces_path)) {
    std::fprintf(stderr, "metro: cannot read the piece vocabulary at %s\n", pieces_path.c_str());
    return 2;
  }
  OrtEnv* env = nullptr;
  OrtStatus* st = api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "metro", &env);
  if (st != nullptr) {
    std::fprintf(stderr, "metro: %s\n", api->GetErrorMessage(st));
    api->ReleaseStatus(st);
    return 5;
  }
  OrtSessionOptions* opts = nullptr;
  if (!chk(api->CreateSessionOptions(&opts))) return 5;
  if (!chk(api->SetIntraOpNumThreads(opts, 1))) return 5;  // one core, the way the measurement was taken
  OrtSession* session = nullptr;
  const OrtPath path = to_ort_path(model);
  st = api->CreateSession(env, path.c_str(), opts, &session);
  if (st != nullptr) {
    std::fprintf(stderr, "metro: %s\n", api->GetErrorMessage(st));
    api->ReleaseStatus(st);
    return 5;
  }
  OrtAllocator* alloc = nullptr;
  if (!chk(api->GetAllocatorWithDefaultOptions(&alloc))) return 5;
  size_t n_in = 0;
  if (!chk(api->SessionGetInputCount(session, &n_in))) return 5;
  std::vector<std::string> in_names(n_in);
  for (size_t i = 0; i < n_in; ++i) {
    char* name = nullptr;
    if (!chk(api->SessionGetInputName(session, i, alloc, &name))) return 5;
    if (name != nullptr) in_names[i] = name;
  }
  int feat_idx = -1;
  int len_idx = -1;
  for (size_t i = 0; i < in_names.size(); ++i) {
    if (in_names[i].find("len") != std::string::npos) len_idx = static_cast<int>(i);
    else if (feat_idx < 0) feat_idx = static_cast<int>(i);
  }
  if (feat_idx < 0 || len_idx < 0) {
    std::fprintf(stderr, "metro: the model does not take features and feature_lengths\n");
    return 5;
  }
  OrtMemoryInfo* mem = nullptr;
  if (!chk(api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &mem))) return 5;
  const int64_t feat_shape[3] = {1, static_cast<int64_t>(frames), 80};
  OrtValue* t_feats = nullptr;
  st = api->CreateTensorWithDataAsOrtValue(mem, const_cast<float*>(feats.data()),
                                           feats.size() * sizeof(float), feat_shape, 3,
                                           ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &t_feats);
  const int64_t len_data[1] = {static_cast<int64_t>(frames)};
  const int64_t len_shape[1] = {1};
  OrtValue* t_len = nullptr;
  if (st == nullptr) {
    st = api->CreateTensorWithDataAsOrtValue(mem, const_cast<int64_t*>(len_data),
                                             sizeof(int64_t), len_shape, 1,
                                             ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64, &t_len);
  }
  if (st != nullptr) {
    std::fprintf(stderr, "metro: %s\n", api->GetErrorMessage(st));
    api->ReleaseStatus(st);
    return 5;
  }
  std::vector<const char*> names(in_names.size());
  for (size_t i = 0; i < in_names.size(); ++i) names[i] = in_names[i].c_str();
  std::vector<const OrtValue*> inputs(in_names.size(), nullptr);
  inputs[static_cast<size_t>(feat_idx)] = t_feats;
  inputs[static_cast<size_t>(len_idx)] = t_len;
  char* out_name = nullptr;
  if (!chk(api->SessionGetOutputName(session, 0, alloc, &out_name))) return 5;
  const char* out_names[1] = {out_name};
  OrtValue* out = nullptr;
  st = api->Run(session, nullptr, names.data(), inputs.data(), inputs.size(), out_names, 1, &out);
  if (st != nullptr) {
    std::fprintf(stderr, "metro: %s\n", api->GetErrorMessage(st));
    api->ReleaseStatus(st);
    return 5;
  }
  OrtTensorTypeAndShapeInfo* info = nullptr;
  if (!chk(api->GetTensorTypeAndShape(out, &info))) return 5;
  size_t rank = 0;
  if (!chk(api->GetDimensionsCount(info, &rank))) return 5;
  std::vector<int64_t> shape(rank == 0 ? 1 : rank, 0);
  if (!chk(api->GetDimensions(info, shape.data(), shape.size()))) return 5;
  float* logp = nullptr;
  if (!chk(api->GetTensorMutableData(out, reinterpret_cast<void**>(&logp)))) return 5;
  const int64_t steps = rank >= 2 ? shape[rank - 2] : 0;
  const int64_t vocab_size = rank >= 2 ? shape[rank - 1] : 0;
  if (steps <= 0 || vocab_size <= 0) {
    std::fprintf(stderr, "metro: the model returned no frames\n");
    return 5;
  }
  std::vector<int> ids(static_cast<size_t>(steps));
  for (int64_t t = 0; t < steps; ++t) {
    const float* row = logp + t * vocab_size;
    int best = 0;
    for (int64_t v = 1; v < vocab_size; ++v) {
      if (row[v] > row[best]) best = static_cast<int>(v);
    }
    ids[static_cast<size_t>(t)] = best;
  }
  const std::string text = decoder.Decode(ids);
  if (json) {
    std::printf("{\"text\": \"%s\", \"frames\": %d, \"steps\": %lld, \"tokens\": %zu}\n",
                json_escape(text).c_str(), frames, static_cast<long long>(steps), ids.size());
  } else {
    std::printf("%s\n", text.c_str());
  }
  api->ReleaseValue(out);
  api->ReleaseValue(t_len);
  api->ReleaseValue(t_feats);
  api->ReleaseTensorTypeAndShapeInfo(info);
  api->ReleaseMemoryInfo(mem);
  api->ReleaseSession(session);
  api->ReleaseSessionOptions(opts);
  api->ReleaseEnv(env);
  return 0;
}
#endif

void usage() {
  std::puts(
      "metro --self-test\n"
      "metro --model <metro_fp16.onnx> --vocab <bpe.vocab> --audio <16k mono wav> [--json]\n"
      "      [--pieces <vocab_id_to_piece.tsv>] [--text]\n"
      "\n"
      "Without --text the model form computes the features and stops: it says the model session\n"
      "is not used and exits 4, which is what every build before this one did. With --text it\n"
      "runs the session, takes argmax per frame and prints the transcript. --pieces defaults to\n"
      "vocab_id_to_piece.tsv beside the model.\n"
      "\n"
      "Without onnxruntime in the build, the model form exits 3 and says so: the app falls\n"
      "back to whisper-cli rather than reporting an engine that cannot run.\n");
}

}  // namespace

int main(int argc, char** argv) {
  std::string model, vocab, audio, pieces;
  bool json = false;
  bool text = false;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--self-test") return self_test();
    if (arg == "--help" || arg == "-h") { usage(); return 0; }
    if (arg == "--json") { json = true; continue; }
    if (arg == "--text") { text = true; continue; }
    const bool wants_value = (arg == "--model" || arg == "--vocab" || arg == "--audio" ||
                              arg == "--pieces");
    if (wants_value && i + 1 < argc) {
      const std::string value = argv[++i];
      if (arg == "--model") model = value;
      if (arg == "--vocab") vocab = value;
      if (arg == "--audio") audio = value;
      if (arg == "--pieces") pieces = value;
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
  if (!text) {
    std::fprintf(stderr,
                 "metro: the mel front end produced %d frames x %d mels; the model session is "
                 "not run without --text, so nothing is decoded and no accuracy is claimed\n",
                 frames, params.mels);
    (void)json;
    return 4;
  }
  std::string piece_path = pieces;
  if (piece_path.empty()) {
    const size_t slash = model.find_last_of("/\\");
    piece_path = (slash == std::string::npos ? std::string() : model.substr(0, slash + 1)) +
                 "vocab_id_to_piece.tsv";
  }
  return run_model(model, piece_path, feats, frames, json);
#endif
}
