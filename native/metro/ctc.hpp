// The part of Metro that does not need a model: turning a frame-by-frame decision into text.
//
// A CTC model emits one distribution per frame. Greedy decoding is the whole of the rule:
// take the best id at each frame, collapse a run of the same id into one, then drop the blank
// id. That is it - no beam, no language model, no dictionary. Everything else about the voice
// path (the mel front end, the detector, the accuracy numbers) sits on top of this, so this is
// the piece worth having first and worth testing on its own.
#ifndef METRO_CTC_HPP
#define METRO_CTC_HPP

#include <string>
#include <vector>

namespace metro {

// The best id at each frame: argmax over the vocabulary for every row of the logits.
std::vector<int> best_path(const std::vector<float>& logits, int frames, int vocab);

// A frame path -> the ids the model actually said: a run of one id becomes one, blanks go.
std::vector<int> collapse(const std::vector<int>& path, int blank);

// Ids -> text, through the vocabulary the model was trained with. An id outside the
// vocabulary is skipped rather than rendered as a replacement character: a token this
// runtime does not know is a mismatch to report, not a glyph to print.
std::string detokenize(const std::vector<int>& ids, const std::vector<std::string>& vocab);

// One line, in the shape a caller can compare: the ids and the text they make.
std::string decode(const std::vector<float>& logits, int frames, int vocab, int blank,
                   const std::vector<std::string>& words);

}  // namespace metro

#endif  // METRO_CTC_HPP
