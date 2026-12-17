// Metro-ASR greedy CTC decode. Header-only, no dependencies beyond the C++ standard library.
// Load vocab_id_to_piece.tsv (5000 lines, "id<TAB>piece"), then call Decode() with the per-frame
// argmax ids from metro_fp16.onnx (output logprobs [1, T, 5000]).
#pragma once
#include <string>
#include <vector>
#include <fstream>
#include <cstdint>

class MetroCtcDecoder {
public:
    static constexpr int kBlankId = 0;

    bool LoadVocab(const std::string& path) {
        std::ifstream in(path);
        if (!in) return false;
        pieces_.assign(5000, std::string());
        std::string line;
        while (std::getline(in, line)) {
            if (line.empty()) continue;
            const size_t tab = line.find('\t');
            if (tab == std::string::npos) continue;
            const int id = std::stoi(line.substr(0, tab));
            if (id < 0 || id >= static_cast<int>(pieces_.size())) continue;
            pieces_[id] = line.substr(tab + 1);
        }
        return true;
    }

    std::string Decode(const std::vector<int>& ids) const {
        std::string out;
        int prev = -1;
        for (int id : ids) {
            if (id == prev) continue;          // collapse repeats
            prev = id;
            if (id == kBlankId) continue;      // drop blank
            if (id < 0 || id >= static_cast<int>(pieces_.size())) continue;
            const std::string& p = pieces_[id];
            for (size_t i = 0; i < p.size();) {
                if (i + 2 < p.size() && static_cast<unsigned char>(p[i]) == 0xE2 &&
                    static_cast<unsigned char>(p[i + 1]) == 0x96 &&
                    static_cast<unsigned char>(p[i + 2]) == 0x81) {
                    out.push_back(' '); i += 3;
                } else { out.push_back(p[i]); ++i; }
            }
        }
        size_t b = out.find_first_not_of(" \t\n\r");
        if (b == std::string::npos) return std::string();
        size_t e = out.find_last_not_of(" \t\n\r");
        return out.substr(b, e - b + 1);
    }

private:
    std::vector<std::string> pieces_;
};
