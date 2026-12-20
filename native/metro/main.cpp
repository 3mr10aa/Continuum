// metro: the ONNX runtime for the voice path, and the CTC decoder that is proved without it.
//
// Two things live here on purpose. `--self-test` runs the decoder on a synthetic set of frame
// decisions and prints what it made of them, so the half that needs no model can be built and
// checked on any machine, including CI with no weights. The inference half is behind
// METRO_WITH_ONNXRUNTIME: a build without onnxruntime is a build that says so and exits 3,
// because the app falls back to whisper-cli rather than pretending this engine works.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#include "ctc.hpp"
#include "mel.hpp"
#include "metro_ctc_decode.h"

// What one live press is told: where the model is, how much audio one decode sees, how often
// it runs, and how much of the tail is never committed because it can still change. The
// defaults are the numbers the study measured, not round numbers: 6 s window, 0.8 s hop,
// 0.8 s margin.
struct ServeOptions {
  std::string model, vocab, pieces;
  int window_ms = 8000;
  int hop_ms = 800;
  int margin_ms = 800;
  int threads = 1;
  int max_ms = 60000;
  double min_confidence = 0.0;  // 0 = every word the model produced is good enough to show
  std::string bench_wav;       // --bench: a file instead of a microphone
  int bench_seconds = 0;       // --bench-seconds: synthetic audio, for the cost alone
};

// ---- the commit rule ----------------------------------------------------------------------
//
// A live line is built out of window decodes, so the only question that matters is which words
// are safe to add. Three things make that less obvious than "everything older than the margin":
//
//   * a word, not a frame, is the unit. Cut mid-word and the next window re-emits the whole
//     word, which is the duplicate the first cut of this produced ("على على"); the piece
//     vocabulary marks a word start with U+2581, so a word is the run of tokens after one.
//   * a word is only safe when it has ended: its last token has to be older than the margin.
//     The tail of a window is the part that still changes as the window moves.
//   * the same word comes back, and not always identically. The alignment is stable, not fixed,
//     so a word that was already committed can be heard again in the next window - once as
//     itself, and once as its own tail ("المفروض" then "روض"). Both are dropped at the seam
//     rather than appended, because a live line that stutters is worse than one that lags.
//
// frames[k] is the CTC frame token k won inside the window; one CTC frame is four mel frames
// and one mel frame is 160 samples at 16 kHz, so a token sits at window_start + 640 * frame.
// This half needs no model, so --self-test holds it to cases with known answers.
struct Word {
  std::string text;
  long long end_sample = 0;   // where the word's last token sits in the recording
  float confidence = 1.0f;    // the least certain token in it
};

bool piece_starts_word(const std::string& p) {
  return p.size() >= 3 && static_cast<unsigned char>(p[0]) == 0xE2 &&
         static_cast<unsigned char>(p[1]) == 0x96 && static_cast<unsigned char>(p[2]) == 0x81;
}

// The window's tokens as words. A token that starts with U+2581 opens a new word; everything
// else continues the one before it, which is how the model's own pieces spell a word.
std::vector<Word> words_of(const std::vector<int>& ids, const std::vector<int>& frames,
                           long long window_start_sample,
                           const std::vector<std::string>& pieces,
                           const std::vector<float>* conf = nullptr) {
  std::vector<Word> out;
  for (size_t k = 0; k < ids.size() && k < frames.size(); ++k) {
    const int id = ids[k];
    if (id < 0 || static_cast<size_t>(id) >= pieces.size()) continue;
    const std::string& p = pieces[static_cast<size_t>(id)];
    const long long at = window_start_sample + static_cast<long long>(frames[k]) * 640;
    if (piece_starts_word(p)) {
      out.push_back(Word{std::string(), at, 1.0f});
      out.back().text = p.substr(3);
    } else if (!out.empty()) {
      out.back().text += p;
    } else {
      // A token before any word start: the window opened in the middle of a word. It is not a
      // word of its own, and committing it would put half a word at the front of the line.
      continue;
    }
    out.back().end_sample = at + 640;
    if (conf != nullptr && k < conf->size()) {
      const float c = (*conf)[k];
      if (c < out.back().confidence) out.back().confidence = c;
    }
  }
  return out;
}

// The words to add, given one window's words and what the line already has.
std::vector<Word> commit_words(const std::vector<Word>& window_words, long long fed_samples,
                               long long margin_samples, long long* last_end_sample,
                               const std::vector<Word>& committed, float min_confidence = 0.0f) {
  std::vector<Word> fresh;
  const long long safe_before = fed_samples - margin_samples;
  for (const Word& w : window_words) {
    if (w.end_sample >= safe_before) continue;      // still inside the part that can change
    if (w.end_sample <= *last_end_sample) continue;  // already on the line
    if (w.text.empty()) continue;
    // An unsure word stops the step rather than being written down: writing it would put it on
    // the line for good, and the next window - which hears it with more context on both sides -
    // gets a better chance at it than this one had. Everything after it waits with it, so the
    // line never goes out of order.
    if (w.confidence < min_confidence) break;
    fresh.push_back(w);
  }
  if (fresh.empty() || committed.empty()) {
    if (!fresh.empty()) *last_end_sample = fresh.back().end_sample;
    return fresh;
  }
  // The seam. The last word on the line can come back as itself, or as its own tail.
  const Word& last = committed.back();
  const long long near = 2 * margin_samples;  // "heard again", not "said again"
  size_t drop = 0;
  while (drop < fresh.size() && drop < 3 && fresh[drop].text == last.text &&
         fresh[drop].end_sample - last.end_sample <= near) {
    ++drop;
  }
  if (drop == 0 && !fresh.empty() && fresh[0].end_sample - last.end_sample <= near) {
    // The same word heard again is rarely heard identically: it comes back as its own tail
    // ("المفروض" then "روض") or as the start of itself ("تجربة" then "تجرب"). Either way it is
    // the same word in the same place, and the line keeps the one it already has.
    const std::string& candidate = fresh[0].text;
    const bool is_tail = candidate.size() >= 2 && last.text.size() > candidate.size() &&
                         last.text.compare(last.text.size() - candidate.size(), candidate.size(),
                                           candidate) == 0;
    const bool is_head = candidate.size() >= 2 && last.text.size() > candidate.size() &&
                         last.text.compare(0, candidate.size(), candidate) == 0;
    if (is_tail || is_head) drop = 1;
  }
  if (drop >= fresh.size()) return {};
  const std::vector<Word> kept(fresh.begin() + static_cast<long>(drop), fresh.end());
  *last_end_sample = kept.back().end_sample;
  return kept;
}

// The piece vocabulary, id -> piece. This is not bpe.vocab: that file is "piece<TAB>score" and
// the decoder reads this one, "id<TAB>piece", where the first ids are the blank and the
// padding. Reading the wrong one produces a line of tab-separated numbers, which is exactly
// what the first run of --bench printed.
std::vector<std::string> read_pieces(const std::string& path, int size_hint = 5000) {
  std::vector<std::string> pieces(static_cast<size_t>(size_hint));
  std::ifstream in(path);
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty()) continue;
    const size_t tab = line.find('\t');
    if (tab == std::string::npos) continue;
    const int id = std::atoi(line.substr(0, tab).c_str());
    if (id < 0) continue;
    if (static_cast<size_t>(id) >= pieces.size()) pieces.resize(static_cast<size_t>(id) + 1);
    pieces[static_cast<size_t>(id)] = line.substr(tab + 1);
  }
  return pieces;
}

// Words -> the line. One space between them, which is what U+2581 stood for.
std::string text_of(const std::vector<Word>& words) {
  std::string out;
  for (const Word& w : words) {
    if (w.text.empty()) continue;
    if (!out.empty()) out.push_back(' ');
    out += w.text;
  }
  return out;
}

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
  // The commit rule, with answers worked out by hand. It is the half of the live path that
  // decides what a person reads while they are still speaking, and it needs no model: a rule
  // that cuts a word in half, adds the same word twice, or loses a word said twice is a defect
  // that shows up on his screen, so it is held here instead.
  {
    // 0 blank, 1 "▁a", 2 "b" (continues a word), 3 "▁c", 4 "▁ab", 5 "▁روض"
    const std::vector<std::string> pieces = {"<blank>", "\xE2\x96\x81" "a", "b",
                                             "\xE2\x96\x81" "c", "\xE2\x96\x81" "ab",
                                             "\xE2\x96\x81" "\xD8\xB1\xD9\x88\xD8\xB6"};
    const long long kFourth = 640;  // one CTC frame, in samples
    auto words_from = [&](const std::vector<int>& ids, const std::vector<int>& frames) {
      return words_of(ids, frames, 0, pieces);
    };
    struct Case {
      const char* name;
      std::vector<int> ids;
      std::vector<int> frames;
      long long fed;
      std::vector<std::string> already;  // what the line already says, with its last end
      long long last_end;
      std::vector<std::string> want;
    };
    const long long margin = 20 * kFourth;  // 0.8 s
    const std::vector<Case> cases = {
        // the word's last token is still inside the margin: it waits for the next step
        {"word in the margin waits", {1, 3}, {0, 90}, 100 * kFourth, {}, -1, {"a"}},
        // both words ended before the margin: both are added
        {"words before the margin", {1, 3}, {0, 70}, 100 * kFourth, {}, -1, {"a", "c"}},
        // a token that does not start a word belongs to the word before it
        {"a continuation joins its word", {1, 2, 3}, {0, 10, 70}, 100 * kFourth, {}, -1, {"ab", "c"}},
        // the same word heard again in the next window: dropped, not appended
        {"repeat at the seam is dropped", {1}, {90}, 200 * kFourth, {"a"}, 70 * kFourth, {}},
        // the tail of the last word heard as a word of its own: dropped
        {"a tail is not a new word", {5}, {72}, 100 * kFourth, {"المفروض"}, 70 * kFourth, {}},
        // the same word said twice, well after the seam: a real repeat, kept
        {"a real repeat is kept", {1}, {150}, 200 * kFourth, {"a"}, 70 * kFourth, {"a"}},
    };
    for (const Case& c : cases) {
      std::vector<Word> committed;
      for (const std::string& w : c.already) committed.push_back(Word{w, c.last_end});
      long long last_end = c.last_end;
      const std::vector<Word> fresh = commit_words(words_from(c.ids, c.frames), c.fed, margin,
                                                  &last_end, committed);
      std::vector<std::string> got;
      for (const Word& w : fresh) got.push_back(w.text);
      if (got != c.want) {
        std::fprintf(stderr, "commit self-test FAILED: %s\n", c.name);
        return 1;
      }
    }
    // A window that opens in the middle of a word has no word of its own at the front.
    const std::vector<Word> partial = words_from({2, 3}, {0, 10});
    if (!partial.empty() && partial.front().text != "c") {
      std::fprintf(stderr, "commit self-test FAILED: a window that opens mid-word made a word\n");
      return 1;
    }
    std::puts("commit ok");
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

// ---- the model, held open ----------------------------------------------------------------
//
// One session, opened once and used for every step of a press. The whole-clip form of this
// binary opened a session, ran it once and exited - right for a file, wrong for a microphone:
// reloading 169 MB of fp16 weights every 800 ms is a machine that never keeps up.

struct Model {
  const OrtApi* api = nullptr;
  OrtEnv* env = nullptr;
  OrtSessionOptions* opts = nullptr;
  OrtSession* session = nullptr;
  OrtMemoryInfo* mem = nullptr;
  OrtAllocator* alloc = nullptr;
  std::vector<std::string> in_names;
  std::string out_name;
  int feat_idx = -1;
  int len_idx = -1;

  ~Model() { close(); }

  void close() {
    if (session != nullptr) api->ReleaseSession(session);
    if (opts != nullptr) api->ReleaseSessionOptions(opts);
    if (mem != nullptr) api->ReleaseMemoryInfo(mem);
    if (env != nullptr) api->ReleaseEnv(env);
    session = nullptr; opts = nullptr; mem = nullptr; env = nullptr;
  }

  bool open(const std::string& path, int threads, std::string* err) {
    api = OrtGetApiBase()->GetApi(ORT_API_VERSION);
    if (api == nullptr) { *err = "onnxruntime did not hand out an API table"; return false; }
    auto fail = [this, err](OrtStatus* st) {
      *err = api->GetErrorMessage(st);
      api->ReleaseStatus(st);
      return false;
    };
    OrtStatus* st = api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "metro", &env);
    if (st != nullptr) return fail(st);
    st = api->CreateSessionOptions(&opts);
    if (st != nullptr) return fail(st);
    st = api->SetIntraOpNumThreads(opts, threads > 0 ? threads : 1);
    if (st != nullptr) return fail(st);
    const OrtPath p = to_ort_path(path);
    st = api->CreateSession(env, p.c_str(), opts, &session);
    if (st != nullptr) return fail(st);
    st = api->GetAllocatorWithDefaultOptions(&alloc);
    if (st != nullptr) return fail(st);
    size_t n_in = 0;
    st = api->SessionGetInputCount(session, &n_in);
    if (st != nullptr) return fail(st);
    in_names.assign(n_in, std::string());
    for (size_t i = 0; i < n_in; ++i) {
      char* name = nullptr;
      st = api->SessionGetInputName(session, i, alloc, &name);
      if (st != nullptr) return fail(st);
      if (name != nullptr) in_names[i] = name;
    }
    for (size_t i = 0; i < in_names.size(); ++i) {
      if (in_names[i].find("len") != std::string::npos) len_idx = static_cast<int>(i);
      else if (feat_idx < 0) feat_idx = static_cast<int>(i);
    }
    if (feat_idx < 0 || len_idx < 0) {
      *err = "the model does not take features and feature_lengths";
      return false;
    }
    st = api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &mem);
    if (st != nullptr) return fail(st);
    char* out = nullptr;
    st = api->SessionGetOutputName(session, 0, alloc, &out);
    if (st != nullptr) return fail(st);
    out_name = out != nullptr ? out : "";
    return true;
  }

  // Features in, the best id per frame out: the same greedy path the whole-clip form takes,
  // because a live line and a final line that decoded differently would be two engines wearing
  // one name.
  bool ids(const std::vector<float>& feats, int frames, std::vector<int>* ids_out,
           std::vector<float>* conf_out, std::string* err) {
    auto fail = [this, err](OrtStatus* st) {
      *err = api->GetErrorMessage(st);
      api->ReleaseStatus(st);
      return false;
    };
    const int64_t feat_shape[3] = {1, static_cast<int64_t>(frames), 80};
    OrtValue* t_feats = nullptr;
    OrtStatus* st = api->CreateTensorWithDataAsOrtValue(mem, const_cast<float*>(feats.data()),
                                                        feats.size() * sizeof(float), feat_shape,
                                                        3, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,
                                                        &t_feats);
    if (st != nullptr) return fail(st);
    const int64_t len_data[1] = {static_cast<int64_t>(frames)};
    const int64_t len_shape[1] = {1};
    OrtValue* t_len = nullptr;
    st = api->CreateTensorWithDataAsOrtValue(mem, const_cast<int64_t*>(len_data), sizeof(int64_t),
                                             len_shape, 1, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64,
                                             &t_len);
    if (st != nullptr) {
      api->ReleaseValue(t_feats);
      return fail(st);
    }
    std::vector<const char*> names(in_names.size());
    for (size_t i = 0; i < in_names.size(); ++i) names[i] = in_names[i].c_str();
    std::vector<const OrtValue*> inputs(in_names.size(), nullptr);
    inputs[static_cast<size_t>(feat_idx)] = t_feats;
    inputs[static_cast<size_t>(len_idx)] = t_len;
    const char* out_names[1] = {out_name.c_str()};
    OrtValue* out = nullptr;
    st = api->Run(session, nullptr, names.data(), inputs.data(), inputs.size(), out_names, 1, &out);
    api->ReleaseValue(t_len);
    api->ReleaseValue(t_feats);
    if (st != nullptr) return fail(st);
    OrtTensorTypeAndShapeInfo* info = nullptr;
    st = api->GetTensorTypeAndShape(out, &info);
    if (st != nullptr) {
      api->ReleaseValue(out);
      return fail(st);
    }
    size_t rank = 0;
    st = api->GetDimensionsCount(info, &rank);
    if (st != nullptr) {
      api->ReleaseTensorTypeAndShapeInfo(info);
      api->ReleaseValue(out);
      return fail(st);
    }
    std::vector<int64_t> shape(rank == 0 ? 1 : rank, 0);
    st = api->GetDimensions(info, shape.data(), shape.size());
    if (st != nullptr) {
      api->ReleaseTensorTypeAndShapeInfo(info);
      api->ReleaseValue(out);
      return fail(st);
    }
    float* logp = nullptr;
    const bool got = api->GetTensorMutableData(out, reinterpret_cast<void**>(&logp)) == nullptr;
    const int64_t steps = rank >= 2 ? shape[rank - 2] : 0;
    const int64_t vocab = rank >= 2 ? shape[rank - 1] : 0;
    if (!got || steps <= 0 || vocab <= 0 || logp == nullptr) {
      api->ReleaseTensorTypeAndShapeInfo(info);
      api->ReleaseValue(out);
      *err = "the model returned no frames";
      return false;
    }
    ids_out->assign(static_cast<size_t>(steps), 0);
    if (conf_out != nullptr) conf_out->assign(static_cast<size_t>(steps), 0.0f);
    for (int64_t t = 0; t < steps; ++t) {
      const float* row = logp + t * vocab;
      int best = 0;
      for (int64_t v = 1; v < vocab; ++v) {
        if (row[v] > row[best]) best = static_cast<int>(v);
      }
      (*ids_out)[static_cast<size_t>(t)] = best;
      // The output is log-probabilities, so the frame's own certainty is exp of the best one.
      // Nothing is decided with it here; the live path uses it to leave an unsure word for the
      // next step instead of writing it down and being stuck with it.
      if (conf_out != nullptr) {
        (*conf_out)[static_cast<size_t>(t)] = static_cast<float>(std::exp(static_cast<double>(row[best])));
      }
    }
    api->ReleaseTensorTypeAndShapeInfo(info);
    api->ReleaseValue(out);
    return true;
  }
};

// The piece file, when the caller did not name one: beside the model, which is where the
// payload puts it and the same rule the whole-clip form already follows.
std::string pieces_beside(const std::string& pieces, const std::string& model) {
  if (!pieces.empty()) return pieces;
  const size_t slash = model.find_last_of("/\\");
  return (slash == std::string::npos ? std::string() : model.substr(0, slash + 1)) +
         "vocab_id_to_piece.tsv";
}

// ---- one press, live ---------------------------------------------------------------------
//
// The recording grows, and every hop the last window of it is decoded again and the part that
// can no longer change is added to the line. Nothing is carried between steps except the audio
// itself: this model has no state to carry, and pretending otherwise would be a second engine.
struct Live {
  const ServeOptions& opt;
  const std::vector<std::string>& pieces;
  Model& model;
  metro::MelParams params;
  std::vector<double> filters;
  std::vector<float> pcm;
  std::vector<Word> words;
  long long last_end_sample = -1;
  long long decoded_upto = 0;
  int steps = 0;
  double last_ms = 0.0;
  std::string error;

  Live(const ServeOptions& o, const std::vector<std::string>& p, Model& m)
      : opt(o), pieces(p), model(m), filters(metro::slaney_filters(params)) {}

  // Sixteen samples per millisecond at 16 kHz, in every conversion below.
  long long samples_of(int ms) const { return static_cast<long long>(ms) * 16; }

  void add(const float* s, size_t n) {
    const long long cap = samples_of(opt.max_ms);
    for (size_t i = 0; i < n; ++i) {
      if (static_cast<long long>(pcm.size()) >= cap) break;
      pcm.push_back(s[i]);
    }
  }

  bool due() const {
    return static_cast<long long>(pcm.size()) - decoded_upto >= samples_of(opt.hop_ms);
  }

  bool step() { return step_with_margin(opt.margin_ms); }

  // One decode over the last window, with the tail margin named: the live form uses the
  // configured one, the end of a bench uses zero.
  bool step_with_margin(int margin_ms) {
    if (pcm.empty()) return true;
    const long long fed = static_cast<long long>(pcm.size());
    // The features are computed over everything recorded so far, and only the last window of
    // them is decoded. That is not laziness: the front end normalises each clip by its own
    // mean and deviation, so normalising the window alone would move the features under the
    // model every time the window moved, and the line would rewrite itself for that reason
    // alone. Measured on his clips, whole-buffer normalisation cut the disagreement with the
    // final transcript from 41% to 12% on the long clip. The cost is one mel pass per step
    // over audio that is capped at a minute: about 40 ms at the ceiling.
    int frames = 0;
    const std::vector<float> feats = metro::log_mel(pcm, params, filters, &frames);
    if (feats.empty() || frames <= 0) {
      error = "the front end produced no frames";
      return false;
    }
    const int per_window = static_cast<int>(samples_of(opt.window_ms) / 160) + 1;
    const int first = frames > per_window ? frames - per_window : 0;
    const int keep = frames - first;
    const std::vector<float> win(feats.begin() + static_cast<long>(first) * params.mels, feats.end());
    const long long window_start = static_cast<long long>(first) * 160;
    const auto t0 = std::chrono::steady_clock::now();
    std::vector<int> path;
    std::vector<float> conf;
    if (!model.ids(win, keep, &path, &conf, &error)) return false;
    const auto t1 = std::chrono::steady_clock::now();
    last_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    std::vector<int> ids;
    std::vector<int> at;
    std::vector<float> frame_conf;
    int prev = -1;
    for (size_t k = 0; k < path.size(); ++k) {
      if (path[k] == prev) continue;
      prev = path[k];
      if (path[k] == MetroCtcDecoder::kBlankId) continue;
      ids.push_back(path[k]);
      at.push_back(static_cast<int>(k));
      frame_conf.push_back(k < conf.size() ? conf[k] : 1.0f);
    }
    const std::vector<Word> window_words = words_of(ids, at, window_start, pieces, &frame_conf);
    const std::vector<Word> fresh = commit_words(window_words, fed, samples_of(margin_ms),
                                                &last_end_sample, words,
                                                static_cast<float>(opt.min_confidence));
    words.insert(words.end(), fresh.begin(), fresh.end());
    decoded_upto = fed;
    ++steps;
    return true;
  }

  std::string text() const { return text_of(words); }
};

// The microphone form: raw s16le 16 kHz mono on stdin, one JSON line per step on stdout, and
// nothing on stderr that a caller has to parse. A press that ends is an EOF, and the last line
// carries "final": true so a reader knows the line it has is the last one.
int serve(const ServeOptions& opt) {
  const std::string pieces_path = pieces_beside(opt.pieces, opt.model);
  const std::vector<std::string> pieces = read_pieces(pieces_path);
  if (pieces.empty()) {
    std::fprintf(stderr, "metro: the piece vocabulary at %s is empty\n", pieces_path.c_str());
    return 2;
  }
  Model model;
  std::string err;
  if (!model.open(opt.model, opt.threads, &err)) {
    std::fprintf(stderr, "metro: %s\n", err.c_str());
    return 5;
  }
  Live live(opt, pieces, model);
  unsigned char block[3200];  // a tenth of a second: small enough that a hop is never late
  for (;;) {
    const size_t got = std::fread(block, 1, sizeof block, stdin);
    if (got >= 2) {
      std::vector<float> samples(got / 2);
      for (size_t i = 0; i + 1 < got; i += 2) {
        const int16_t v = static_cast<int16_t>(static_cast<uint16_t>(block[i]) |
                                              (static_cast<uint16_t>(block[i + 1]) << 8));
        samples[i / 2] = static_cast<float>(v) / 32768.0f;
      }
      live.add(samples.data(), samples.size());
      while (live.due()) {
        if (!live.step()) {
          std::fprintf(stderr, "metro: %s\n", live.error.c_str());
          return 5;
        }
        std::printf("{\"text\": \"%s\", \"step\": %d, \"ms\": %.0f, \"final\": false}\n",
                    json_escape(live.text()).c_str(), live.steps, live.last_ms);
        std::fflush(stdout);
      }
    }
    if (got < sizeof block) break;  // EOF, or a short read on a closed pipe
  }
  std::printf("{\"text\": \"%s\", \"step\": %d, \"ms\": %.0f, \"final\": true}\n",
              json_escape(live.text()).c_str(), live.steps, live.last_ms);
  std::fflush(stdout);
  return 0;
}

// The bench form: a file instead of a microphone, fed as fast as the model takes it. This is
// what makes the numbers in a report measured on the machine that will run it rather than on
// the one that wrote it.
int bench(const ServeOptions& opt) {
  const std::string pieces_path = pieces_beside(opt.pieces, opt.model);
  const std::vector<std::string> pieces = read_pieces(pieces_path);
  if (pieces.empty()) {
    std::fprintf(stderr, "metro: the piece vocabulary at %s is empty\n", pieces_path.c_str());
    return 2;
  }
  std::vector<float> samples;
  if (opt.bench_seconds > 0 && opt.bench_wav.empty()) {
    // Synthetic audio, for the cost and only for the cost: what a step costs depends on how many
    // frames it decodes, not on what was said. It exists so a person can measure his own machine
    // with no clip to find first - and the line it prints is not a transcript of anything.
    const size_t n = static_cast<size_t>(opt.bench_seconds) * 16000;
    samples.resize(n);
    for (size_t i = 0; i < n; ++i) {
      samples[i] = 0.09f * static_cast<float>(std::sin(2.0 * 3.14159265358979 * 220.0 *
                                                      static_cast<double>(i) / 16000.0));
    }
  } else {
    std::string wav_error;
    samples = metro::read_wav_16k_mono(opt.bench_wav, &wav_error);
    if (samples.empty()) {
      std::fprintf(stderr, "metro: %s\n", wav_error.c_str());
      return 2;
    }
  }
  Model model;
  std::string err;
  if (!model.open(opt.model, opt.threads, &err)) {
    std::fprintf(stderr, "metro: %s\n", err.c_str());
    return 5;
  }
  Live live(opt, pieces, model);
  std::vector<double> times;
  const size_t block = 1600;  // 0.1 s
  for (size_t i = 0; i < samples.size(); i += block) {
    const size_t n = samples.size() - i < block ? samples.size() - i : block;
    live.add(samples.data() + i, n);
    while (live.due()) {
      if (!live.step()) {
        std::fprintf(stderr, "metro: %s\n", live.error.c_str());
        return 5;
      }
      times.push_back(live.last_ms);
    }
  }
  // One last step with no margin: the words in the final hop are words he said, and a bench
  // that dropped them would report a disagreement that is the bench's own arithmetic. The live
  // form does not do this - the whole-clip pass that follows the press is what completes the
  // line there, and decoding a minute of audio twice at the end of a press is work for nothing.
  if (!live.step_with_margin(0)) {
    std::fprintf(stderr, "metro: %s\n", live.error.c_str());
    return 5;
  }
  times.push_back(live.last_ms);
  double total = 0.0;
  double worst = 0.0;
  for (double t : times) {
    total += t;
    if (t > worst) worst = t;
  }
  const double audio_ms = static_cast<double>(samples.size()) / 16.0;
  std::printf("bench: window %d ms, hop %d ms, margin %d ms, threads %d\n", opt.window_ms,
              opt.hop_ms, opt.margin_ms, opt.threads);
  if (!times.empty()) {
    std::sort(times.begin(), times.end());
    std::printf("bench: %zu steps over %.1f s of audio, per step min %.0f ms, median %.0f ms, "
                "max %.0f ms\n",
                times.size(), audio_ms / 1000.0, times.front(), times[times.size() / 2], worst);
    std::printf("bench: decode %.2f s in total = %.0f%% of one core for this audio\n", total / 1000.0,
                total / audio_ms * 100.0);
  } else {
    std::printf("bench: no step ran - the audio is shorter than one hop\n");
  }
  std::printf("bench: text %s\n", live.text().c_str());
  return 0;
}

// The whole-clip form, unchanged in what it prints: one session, one run, the text.
int run_model(const std::string& model_path, const std::string& pieces_path,
              const std::vector<float>& feats, int frames, bool json) {
  MetroCtcDecoder decoder;
  if (!decoder.LoadVocab(pieces_path)) {
    std::fprintf(stderr, "metro: cannot read the piece vocabulary at %s\n", pieces_path.c_str());
    return 2;
  }
  Model model;
  std::string err;
  if (!model.open(model_path, 1, &err)) {  // one core, the way the measurement was taken
    std::fprintf(stderr, "metro: %s\n", err.c_str());
    return 5;
  }
  std::vector<int> path;
  if (!model.ids(feats, frames, &path, nullptr, &err)) {
    std::fprintf(stderr, "metro: %s\n", err.c_str());
    return 5;
  }
  const std::string text = decoder.Decode(path);
  if (json) {
    std::printf("{\"text\": \"%s\", \"frames\": %d, \"steps\": %lld, \"tokens\": %zu}\n",
                json_escape(text).c_str(), frames, static_cast<long long>(path.size()),
                path.size());
  } else {
    std::printf("%s\n", text.c_str());
  }
  return 0;
}

#endif

void usage() {
  std::puts(
      "metro --self-test\n"
      "metro --model <metro_fp16.onnx> --vocab <bpe.vocab> --audio <16k mono wav> [--json]\n"
      "      [--pieces <vocab_id_to_piece.tsv>] [--text]\n"
      "metro --serve --model <onnx> --vocab <bpe.vocab> [--pieces <tsv>] [--window-ms 8000]\n"
      "      [--hop-ms 800] [--margin-ms 800] [--threads 2]\n"
      "metro --bench <16k mono wav> --model <onnx> --vocab <bpe.vocab> [same options]\n"
      "metro --bench-seconds <n> --model <onnx> --vocab <bpe.vocab>   (cost only, no clip)\n"
      "\n"
      "Without --text the model form computes the features and stops: it says the model session\n"
      "is not used and exits 4, which is what every build before this one did. With --text it\n"
      "runs the session, takes argmax per frame and prints the transcript. --pieces defaults to\n"
      "vocab_id_to_piece.tsv beside the model.\n"
      "\n"
      "--serve is one press: raw s16le 16 kHz mono PCM on stdin, and one JSON line per step on\n"
      "stdout ({\"text\": ..., \"step\": n, \"ms\": ...}) with the last line carrying\n"
      "\"final\": true. The session is opened once and kept: a live line that reloaded the\n"
      "weights every hop would never keep up with a person talking.\n"
      "\n"
      "--bench runs the same loop over a file as fast as the model takes it and prints the cost\n"
      "per step, so the numbers in a report come from the machine that will run them.\n"
      "\n"
      "Without onnxruntime in the build, the model forms exit 3 and say so: the app falls\n"
      "back to whisper-cli rather than reporting an engine that cannot run.\n");
}

}  // namespace

int main(int argc, char** argv) {
  std::string model, vocab, audio, pieces;
  bool json = false;
  bool text = false;
  bool serve_mode = false;
  std::string bench_wav;
  int window_ms = 8000;
  int hop_ms = 800;
  int margin_ms = 800;
  int threads = 1;
  int max_ms = 60000;
  double min_confidence = 0.0;
  int bench_seconds = 0;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--self-test") return self_test();
    if (arg == "--help" || arg == "-h") { usage(); return 0; }
    if (arg == "--json") { json = true; continue; }
    if (arg == "--text") { text = true; continue; }
    if (arg == "--serve") { serve_mode = true; continue; }
    const bool wants_value = (arg == "--model" || arg == "--vocab" || arg == "--audio" ||
                              arg == "--pieces" || arg == "--bench" || arg == "--window-ms" ||
                              arg == "--hop-ms" || arg == "--margin-ms" || arg == "--threads" ||
                              arg == "--max-ms" || arg == "--min-prob" ||
                              arg == "--bench-seconds");
    if (wants_value && i + 1 < argc) {
      const std::string value = argv[++i];
      if (arg == "--model") model = value;
      if (arg == "--vocab") vocab = value;
      if (arg == "--audio") audio = value;
      if (arg == "--pieces") pieces = value;
      if (arg == "--bench") bench_wav = value;
      if (arg == "--window-ms") window_ms = std::atoi(value.c_str());
      if (arg == "--hop-ms") hop_ms = std::atoi(value.c_str());
      if (arg == "--margin-ms") margin_ms = std::atoi(value.c_str());
      if (arg == "--threads") threads = std::atoi(value.c_str());
      if (arg == "--max-ms") max_ms = std::atoi(value.c_str());
      if (arg == "--min-prob") min_confidence = std::atof(value.c_str());
      if (arg == "--bench-seconds") bench_seconds = std::atoi(value.c_str());
      continue;
    }
    std::fprintf(stderr, "metro: unknown argument %s\n", arg.c_str());
    usage();
    return 2;
  }
  // The live forms first: they need a model and a vocabulary, not a file, and they run until
  // stdin closes rather than returning after one clip.
  if (serve_mode || !bench_wav.empty() || bench_seconds > 0) {
    if (model.empty() || vocab.empty()) {
      usage();
      return 2;
    }
#ifndef METRO_WITH_ONNXRUNTIME
    std::fprintf(stderr,
                 "metro: this build has no onnxruntime, so it cannot load %s. The app falls back "
                 "to whisper-cli.\n", model.c_str());
    (void)json; (void)text; (void)window_ms; (void)hop_ms; (void)margin_ms; (void)threads;
    (void)max_ms; (void)min_confidence;
    return 3;
#else
    ServeOptions opt;
    opt.model = model;
    opt.vocab = vocab;
    opt.pieces = pieces;
    opt.window_ms = window_ms > 0 ? window_ms : 8000;
    opt.hop_ms = hop_ms > 0 ? hop_ms : 800;
    opt.margin_ms = margin_ms >= 0 ? margin_ms : 800;
    opt.threads = threads > 0 ? threads : 1;
    opt.max_ms = max_ms > 0 ? max_ms : 60000;
    opt.min_confidence = min_confidence;
    opt.bench_wav = bench_wav;
    opt.bench_seconds = bench_seconds;
    return (bench_wav.empty() && bench_seconds <= 0) ? serve(opt) : bench(opt);
#endif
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
