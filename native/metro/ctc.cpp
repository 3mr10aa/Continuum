#include "ctc.hpp"

#include <sstream>

namespace metro {

std::vector<int> best_path(const std::vector<float>& logits, int frames, int vocab) {
  std::vector<int> path;
  if (frames <= 0 || vocab <= 0) return path;
  path.reserve(static_cast<size_t>(frames));
  for (int f = 0; f < frames; ++f) {
    const size_t base = static_cast<size_t>(f) * static_cast<size_t>(vocab);
    int best = 0;
    float best_score = logits[base];
    for (int v = 1; v < vocab; ++v) {
      const float score = logits[base + static_cast<size_t>(v)];
      if (score > best_score) {
        best_score = score;
        best = v;
      }
    }
    path.push_back(best);
  }
  return path;
}

std::vector<int> collapse(const std::vector<int>& path, int blank) {
  std::vector<int> ids;
  int previous = -1;
  for (int id : path) {
    if (id != previous && id != blank) ids.push_back(id);
    previous = id;
  }
  return ids;
}

std::string detokenize(const std::vector<int>& ids, const std::vector<std::string>& vocab) {
  std::string text;
  for (int id : ids) {
    if (id < 0 || static_cast<size_t>(id) >= vocab.size()) continue;
    text += vocab[static_cast<size_t>(id)];
  }
  return text;
}

std::string decode(const std::vector<float>& logits, int frames, int vocab, int blank,
                   const std::vector<std::string>& words) {
  const std::vector<int> ids = collapse(best_path(logits, frames, vocab), blank);
  std::ostringstream out;
  out << "ids";
  for (int id : ids) out << " " << id;
  out << "\ntext " << detokenize(ids, words) << "\n";
  return out.str();
}

}  // namespace metro
