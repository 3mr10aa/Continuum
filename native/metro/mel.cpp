#include "mel.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <utility>
#include <vector>

namespace metro {
namespace {

// MSVC's <cmath> does not define M_PI unless _USE_MATH_DEFINES is set before it is included,
// and glibc does, which is exactly how a port that builds here can fail on the runner. One
// constant, spelled out, in both places it is used.
constexpr double kPi = 3.14159265358979323846264338327950288;

// In-place iterative radix-2 FFT. 512 points, so the simple version is the right one: no
// library, no build dependency, and the same numbers every time.
void fft(std::vector<std::complex<double>>& a) {
  const std::size_t n = a.size();
  for (std::size_t i = 1, j = 0; i < n; ++i) {
    std::size_t bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) std::swap(a[i], a[j]);
  }
  for (std::size_t len = 2; len <= n; len <<= 1) {
    const double ang = -2.0 * kPi / static_cast<double>(len);
    const std::complex<double> wl(std::cos(ang), std::sin(ang));
    for (std::size_t i = 0; i < n; i += len) {
      std::complex<double> w(1.0, 0.0);
      for (std::size_t k = 0; k < len / 2; ++k) {
        const std::complex<double> u = a[i + k];
        const std::complex<double> v = a[i + k + len / 2] * w;
        a[i + k] = u + v;
        a[i + k + len / 2] = u - v;
        w *= wl;
      }
    }
  }
}

double hz_to_mel(double f) {
  return f >= 1000.0 ? 15.0 + std::log(f / 1000.0) / (std::log(6.4) / 27.0) : f / (200.0 / 3.0);
}

double mel_to_hz(double m) {
  return m >= 15.0 ? 1000.0 * std::exp((std::log(6.4) / 27.0) * (m - 15.0)) : m * (200.0 / 3.0);
}

std::uint32_t le32(const unsigned char* p) {
  return static_cast<std::uint32_t>(p[0]) | (static_cast<std::uint32_t>(p[1]) << 8) |
         (static_cast<std::uint32_t>(p[2]) << 16) | (static_cast<std::uint32_t>(p[3]) << 24);
}

std::uint16_t le16(const unsigned char* p) {
  return static_cast<std::uint16_t>(p[0]) | (static_cast<std::uint16_t>(p[1]) << 8);
}

}  // namespace

std::vector<float> read_wav_16k_mono(const std::string& path, std::string* error) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    if (error) *error = "cannot open " + path;
    return {};
  }
  std::vector<unsigned char> raw((std::istreambuf_iterator<char>(in)),
                                 std::istreambuf_iterator<char>());
  if (raw.size() < 44 || std::memcmp(raw.data(), "RIFF", 4) != 0 ||
      std::memcmp(raw.data() + 8, "WAVE", 4) != 0) {
    if (error) *error = path + " is not a RIFF/WAVE file";
    return {};
  }
  std::uint16_t channels = 0, bits = 0, format = 0;
  std::uint32_t rate = 0;
  std::size_t at = 12;
  const unsigned char* data = nullptr;
  std::size_t data_len = 0;
  while (at + 8 <= raw.size()) {
    const unsigned char* id = raw.data() + at;
    const std::uint32_t len = le32(raw.data() + at + 4);
    const std::size_t body = at + 8;
    if (body + len > raw.size()) break;
    if (std::memcmp(id, "fmt ", 4) == 0 && len >= 16) {
      format = le16(raw.data() + body);
      channels = le16(raw.data() + body + 2);
      rate = le32(raw.data() + body + 4);
      bits = le16(raw.data() + body + 14);
    } else if (std::memcmp(id, "data", 4) == 0) {
      data = raw.data() + body;
      data_len = len;
    }
    at = body + len + (len & 1);
  }
  if (!data || format != 1 || channels != 1 || bits != 16 || rate != 16000) {
    if (error) {
      char buf[160];
      std::snprintf(buf, sizeof buf,
                    "%s is format=%u channels=%u bits=%u rate=%u; the front end takes 16-bit "
                    "mono 16 kHz only",
                    path.c_str(), format, channels, bits, rate);
      *error = buf;
    }
    return {};
  }
  const std::size_t n = data_len / 2;
  std::vector<float> out(n);
  for (std::size_t i = 0; i < n; ++i) {
    const std::int16_t v = static_cast<std::int16_t>(le16(data + 2 * i));
    out[i] = static_cast<float>(v) / 32768.0f;
  }
  return out;
}

std::vector<double> slaney_filters(const MelParams& p) {
  const int bins = p.n_fft / 2 + 1;
  std::vector<double> w(static_cast<std::size_t>(p.mels) * bins, 0.0);
  const double mel_lo = hz_to_mel(0.0);
  const double mel_hi = hz_to_mel(p.sr / 2.0);
  std::vector<double> hz(p.mels + 2);
  for (int i = 0; i < p.mels + 2; ++i) {
    const double m = mel_lo + (mel_hi - mel_lo) * static_cast<double>(i) / (p.mels + 1);
    hz[i] = mel_to_hz(m);
  }
  for (int i = 0; i < p.mels; ++i) {
    const double lower = hz[i], centre = hz[i + 1], upper = hz[i + 2];
    const double up_den = centre - lower > 1e-12 ? centre - lower : 1e-12;
    const double down_den = upper - centre > 1e-12 ? upper - centre : 1e-12;
    for (int b = 0; b < bins; ++b) {
      const double f = static_cast<double>(b) * p.sr / p.n_fft;
      const double up = (f - lower) / up_den;
      const double down = (upper - f) / down_den;
      double v = std::min(up, down);
      if (v < 0.0) v = 0.0;
      w[static_cast<std::size_t>(i) * bins + b] = v * (2.0 / (upper - lower));
    }
  }
  return w;
}

std::vector<float> log_mel(const std::vector<float>& samples, const MelParams& p,
                           const std::vector<double>& filters, int* frames_out) {
  const int pad = p.n_fft / 2;
  const std::size_t n = samples.size();
  const int frames = n == 0 ? 0 : 1 + static_cast<int>(n) / p.hop;
  if (frames_out) *frames_out = frames;
  if (frames <= 0) return {};

  // reflect padding, numpy's mode: the edge sample is not repeated.
  const std::size_t total = n + 2 * static_cast<std::size_t>(pad);
  std::vector<double> padded(total, 0.0);
  for (std::size_t i = 0; i < total; ++i) {
    std::ptrdiff_t src = static_cast<std::ptrdiff_t>(i) - pad;
    if (src < 0) src = -src;
    if (src >= static_cast<std::ptrdiff_t>(n)) src = 2 * static_cast<std::ptrdiff_t>(n) - 2 - src;
    if (src < 0) src = 0;
    if (src >= static_cast<std::ptrdiff_t>(n)) src = static_cast<std::ptrdiff_t>(n) - 1;
    padded[i] = static_cast<double>(samples[static_cast<std::size_t>(src)]);
  }

  // periodic Hann over `win`, placed at offset (n_fft - win)/2 inside the frame.
  std::vector<double> window(p.win);
  for (int i = 0; i < p.win; ++i) {
    window[i] = 0.5 - 0.5 * std::cos(2.0 * kPi * static_cast<double>(i) / p.win);
  }
  const int offset = (p.n_fft - p.win) / 2;
  const int bins = p.n_fft / 2 + 1;

  std::vector<double> mel(static_cast<std::size_t>(frames) * p.mels, 0.0);
  std::vector<std::complex<double>> buf(p.n_fft);
  std::vector<double> power(bins);
  for (int f = 0; f < frames; ++f) {
    for (int i = 0; i < p.n_fft; ++i) buf[i] = std::complex<double>(0.0, 0.0);
    const std::size_t start = static_cast<std::size_t>(f) * p.hop;
    for (int i = 0; i < p.win; ++i) {
      buf[offset + i] = std::complex<double>(padded[start + offset + i] * window[i], 0.0);
    }
    fft(buf);
    for (int b = 0; b < bins; ++b) {
      const double re = buf[b].real(), im = buf[b].imag();
      power[b] = re * re + im * im;
    }
    for (int m = 0; m < p.mels; ++m) {
      double acc = 0.0;
      const double* row = &filters[static_cast<std::size_t>(m) * bins];
      for (int b = 0; b < bins; ++b) acc += row[b] * power[b];
      mel[static_cast<std::size_t>(f) * p.mels + m] = std::log(acc > 1e-10 ? acc : 1e-10);
    }
  }

  // One normalisation per clip, over every frame and every bin together: the line that is
  // easy to get wrong and silently costs the match.
  double sum = 0.0;
  for (double v : mel) sum += v;
  const double mean = sum / static_cast<double>(mel.size());
  double sq = 0.0;
  for (double v : mel) sq += (v - mean) * (v - mean);
  const double stddev = std::sqrt(sq / static_cast<double>(mel.size()));  // population, as numpy

  std::vector<float> out(mel.size());
  for (std::size_t i = 0; i < mel.size(); ++i) {
    out[i] = static_cast<float>((mel[i] - mean) / (stddev + 1e-6));
  }
  return out;
}

bool write_npy_f32(const std::string& path, const float* data, int rows, int cols,
                   std::string* error) {
  char header[128];
  const int header_len = std::snprintf(header, sizeof header,
                                       "{'descr': '<f4', 'fortran_order': False, 'shape': (%d, %d), }",
                                       rows, cols);
  if (header_len <= 0) {
    if (error) *error = "could not build the npy header";
    return false;
  }
  // The header is padded so that magic(6) + version(2) + len(2) + header is a multiple of 64.
  int padded = header_len + 1;
  while ((10 + padded) % 64 != 0) ++padded;
  std::vector<char> buf(static_cast<std::size_t>(10 + padded), ' ');
  std::memcpy(buf.data(), "\x93NUMPY", 6);
  buf[6] = 1;
  buf[7] = 0;
  buf[8] = static_cast<char>(padded & 0xff);
  buf[9] = static_cast<char>((padded >> 8) & 0xff);
  std::memcpy(buf.data() + 10, header, static_cast<std::size_t>(header_len));
  buf[10 + padded - 1] = '\n';

  std::ofstream out(path, std::ios::binary);
  if (!out) {
    if (error) *error = "cannot write " + path;
    return false;
  }
  out.write(buf.data(), static_cast<std::streamsize>(buf.size()));
  out.write(reinterpret_cast<const char*>(data),
            static_cast<std::streamsize>(static_cast<std::size_t>(rows) * cols * sizeof(float)));
  return static_cast<bool>(out);
}

}  // namespace metro
