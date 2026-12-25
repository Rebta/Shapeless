// High-performance C++17 osu! Storyboard Parser & Instanced Frame Evaluator
// Built into libosu_storyboard_native.so for Shapeless osu! Storyboard Wallpaper Addon.
// Zero external dependencies (C++17 standard library only).

#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <limits>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kHalfPi = kPi * 0.5;
constexpr double kBackConst = 1.70158;
constexpr double kBackConstInOut = kBackConst * 1.525;
constexpr int kMaxUnrollLoops = 48;

inline double bounce_out(double t) {
    if (t < 1.0 / 2.75) {
        return 7.5625 * t * t;
    }
    if (t < 2.0 / 2.75) {
        t -= 1.5 / 2.75;
        return 7.5625 * t * t + 0.75;
    }
    if (t < 2.5 / 2.75) {
        t -= 2.25 / 2.75;
        return 7.5625 * t * t + 0.9375;
    }
    t -= 2.625 / 2.75;
    return 7.5625 * t * t + 0.984375;
}

inline double elastic_out(double t, double period = 0.3) {
    if (t <= 0.0) return 0.0;
    if (t >= 1.0) return 1.0;
    return std::pow(2.0, -10.0 * t) * std::sin((t - period * 0.25) * (2.0 * kPi) / period) + 1.0;
}

inline double apply_easing(uint8_t e, double t) {
    if (t <= 0.0) return 0.0;
    if (t >= 1.0) return 1.0;
    switch (e) {
        case 0: return t;
        case 1:
        case 4: return -t * (t - 2.0);
        case 2:
        case 3: return t * t;
        case 5: {
            if (t < 0.5) return 2.0 * t * t;
            double t2 = t * 2.0 - 1.0;
            return -0.5 * (t2 * (t2 - 2.0) - 1.0);
        }
        case 6: return t * t * t;
        case 7: {
            double u = t - 1.0;
            return u * u * u + 1.0;
        }
        case 8: {
            double t2 = t * 2.0;
            if (t2 < 1.0) return 0.5 * t2 * t2 * t2;
            t2 -= 2.0;
            return 0.5 * (t2 * t2 * t2 + 2.0);
        }
        case 9: return t * t * t * t;
        case 10: {
            double u = t - 1.0;
            return -(u * u * u * u - 1.0);
        }
        case 11: {
            double t2 = t * 2.0;
            if (t2 < 1.0) return 0.5 * t2 * t2 * t2 * t2;
            t2 -= 2.0;
            return -0.5 * (t2 * t2 * t2 * t2 - 2.0);
        }
        case 12: return t * t * t * t * t;
        case 13: {
            double u = t - 1.0;
            return u * u * u * u * u + 1.0;
        }
        case 14: {
            double t2 = t * 2.0;
            if (t2 < 1.0) return 0.5 * t2 * t2 * t2 * t2 * t2;
            t2 -= 2.0;
            return 0.5 * (t2 * t2 * t2 * t2 * t2 + 2.0);
        }
        case 15: return 1.0 - std::cos(t * kHalfPi);
        case 16: return std::sin(t * kHalfPi);
        case 17: return 0.5 * (1.0 - std::cos(kPi * t));
        case 18: return std::pow(2.0, 10.0 * (t - 1.0)) + 0.0009765625 * (t - 1.0);
        case 19: return -std::pow(2.0, -10.0 * t) + 1.0 + 0.0009765625 * t;
        case 20: {
            double t2 = t * 2.0;
            if (t2 < 1.0) return 0.5 * std::pow(2.0, 10.0 * (t2 - 1.0));
            return 0.5 * (-std::pow(2.0, -10.0 * (t2 - 1.0)) + 2.0);
        }
        case 21: return 1.0 - std::sqrt(std::max(0.0, 1.0 - t * t));
        case 22: {
            double u = t - 1.0;
            return std::sqrt(std::max(0.0, 1.0 - u * u));
        }
        case 23: {
            double t2 = t * 2.0;
            if (t2 < 1.0) return 0.5 * (1.0 - std::sqrt(std::max(0.0, 1.0 - t2 * t2)));
            t2 -= 2.0;
            return 0.5 * (std::sqrt(std::max(0.0, 1.0 - t2 * t2)) + 1.0);
        }
        case 24:
            return -std::pow(2.0, 10.0 * (t - 1.0)) *
                   std::sin(((t - 1.0) - 0.075) * (2.0 * kPi) / 0.3);
        case 25: return elastic_out(t, 0.3);
        case 26:
            return std::pow(2.0, -10.0 * t) *
                       std::sin((0.5 * t - 0.075) * (2.0 * kPi) / 0.3) +
                   1.0;
        case 27:
            return std::pow(2.0, -10.0 * t) *
                       std::sin((0.25 * t - 0.075) * (2.0 * kPi) / 0.3) +
                   1.0;
        case 28: {
            double t2 = t * 2.0 - 1.0;
            if (t2 < 0.0) {
                return -0.5 * std::pow(2.0, 10.0 * t2) *
                       std::sin((t2 - 0.1125) * (2.0 * kPi) / 0.45);
            }
            return 0.5 * std::pow(2.0, -10.0 * t2) *
                       std::sin((t2 - 0.1125) * (2.0 * kPi) / 0.45) +
                   1.0;
        }
        case 29: return t * t * ((kBackConst + 1.0) * t - kBackConst);
        case 30: {
            double u = t - 1.0;
            return u * u * ((kBackConst + 1.0) * u + kBackConst) + 1.0;
        }
        case 31: {
            double t2 = t * 2.0;
            if (t2 < 1.0) {
                return 0.5 * (t2 * t2 * ((kBackConstInOut + 1.0) * t2 - kBackConstInOut));
            }
            t2 -= 2.0;
            return 0.5 * (t2 * t2 * ((kBackConstInOut + 1.0) * t2 + kBackConstInOut) + 2.0);
        }
        case 32: return 1.0 - bounce_out(1.0 - t);
        case 33: return bounce_out(t);
        case 34: {
            if (t < 0.5) return 0.5 * (1.0 - bounce_out(1.0 - 2.0 * t));
            return 0.5 * bounce_out(2.0 * t - 1.0) + 0.5;
        }
        default: return t;
    }
}

struct ScalarCmd {
    double start;
    double end;
    float v0;
    float v1;
    uint8_t easing;
};

struct ColorCmd {
    double start;
    double end;
    float r0, g0, b0;
    float r1, g1, b1;
    uint8_t easing;
};

struct ParamCmd {
    double start;
    double end;
};

struct CommandTracks {
    std::vector<ScalarCmd> fade;
    std::vector<ScalarCmd> move_x;
    std::vector<ScalarCmd> move_y;
    std::vector<ScalarCmd> scale_x;
    std::vector<ScalarCmd> scale_y;
    std::vector<ScalarCmd> rotate;
    std::vector<ColorCmd> color;
    std::vector<ParamCmd> additive;
    std::vector<ParamCmd> flip_h;
    std::vector<ParamCmd> flip_v;
};

struct LoopChannel : CommandTracks {
    double loop_start = 0.0;
    int32_t loop_count = 0;
    double loop_duration = 0.0;
    double end_time() const {
        return loop_start + loop_duration * static_cast<double>(std::max<int32_t>(0, loop_count));
    }
};

enum TrackMask : uint16_t {
    kHasFade = 1 << 0,
    kHasMX = 1 << 1,
    kHasMY = 1 << 2,
    kHasSX = 1 << 3,
    kHasSY = 1 << 4,
    kHasRot = 1 << 5,
    kHasColor = 1 << 6,
    kHasAdd = 1 << 7,
    kHasFlipH = 1 << 8,
    kHasFlipV = 1 << 9,
    kHasLoops = 1 << 10,
    kHasLoopFade = 1 << 11,
};

struct Sprite : CommandTracks {
    int32_t asset_id = -1;
    uint8_t layer = 0;
    float origin_x = 0.5f;
    float origin_y = 0.5f;
    float init_x = 320.0f;
    float init_y = 240.0f;
    int32_t order_index = 0;
    bool is_animation = false;
    int32_t frame_count = 1;
    float frame_delay = 0.0f;
    bool loop_once = false;

    double start_time = std::numeric_limits<double>::infinity();
    double end_time = -std::numeric_limits<double>::infinity();
    uint16_t mask = 0;
    std::vector<int32_t> anim_asset_ids;
    std::vector<LoopChannel> large_loops;
};

struct NativeStoryboard {
    std::string title;
    std::string title_unicode;
    std::string artist;
    std::string artist_unicode;
    std::string creator;
    std::string version;
    std::string audio_filename;
    std::string background_asset;
    std::string video_asset;
    int32_t audio_lead_in_ms = 0;
    int32_t preview_time_ms = 0;
    int32_t video_offset_ms = 0;
    bool widescreen_storyboard = true;
    bool background_overridden = false;
    double duration_ms = 0.0;

    std::vector<std::string> assets;
    std::vector<double> asset_first_time;
    std::unordered_map<std::string, int32_t> asset_lookup;
    std::vector<Sprite> sprites;

    // Pre-merged 1-second buckets: each bucket already includes long-lived sprites in exact Z-order
    int32_t bucket_min_sec = 0;
    int32_t bucket_max_sec = -1;
    std::vector<std::vector<int32_t>> buckets;
    std::vector<int32_t> long_lived;

    // Reusable per-frame scratch vector (zero heap allocations during evaluate)
    struct EvalRec {
        int32_t aid;
        int32_t batch_group;
        uint8_t additive;
        uint8_t opaque_cover;
        float px0, py0, ex_x, ex_y, ey_x, ey_y;
        float u0, v0, uw, vh;
        float r, g, b, a;
    };
    std::vector<EvalRec> eval_scratch;

    std::string cached_meta_json;

    int32_t intern_asset(const std::string& norm_path) {
        if (norm_path.empty()) return -1;
        auto it = asset_lookup.find(norm_path);
        if (it != asset_lookup.end()) return it->second;
        int32_t id = static_cast<int32_t>(assets.size());
        assets.push_back(norm_path);
        asset_first_time.push_back(std::numeric_limits<double>::infinity());
        asset_lookup.emplace(norm_path, id);
        return id;
    }
};

// ---------------- Fast string & number helpers ----------------

inline std::string_view trim_sv(std::string_view sv) {
    size_t b = 0;
    size_t e = sv.size();
    while (b < e && (sv[b] == ' ' || sv[b] == '\t' || sv[b] == '\r' || sv[b] == '\n')) ++b;
    while (e > b && (sv[e - 1] == ' ' || sv[e - 1] == '\t' || sv[e - 1] == '\r' || sv[e - 1] == '\n')) --e;
    return sv.substr(b, e - b);
}

inline char ascii_lower(char c) {
    return (c >= 'A' && c <= 'Z') ? static_cast<char>(c + 32) : c;
}

inline bool iequals_ascii(std::string_view a, std::string_view b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i) {
        if (ascii_lower(a[i]) != ascii_lower(b[i])) return false;
    }
    return true;
}

inline double parse_double(std::string_view sv, double def_val = 0.0) {
    sv = trim_sv(sv);
    if (sv.empty()) return def_val;
    double v = def_val;
    auto res = std::from_chars(sv.data(), sv.data() + sv.size(), v);
    if (res.ec == std::errc() && std::isfinite(v)) return v;
    // Fallback for unusual formats (leading '+' or trailing garbage)
    char buf[64];
    size_t n = std::min(sv.size(), sizeof(buf) - 1);
    std::memcpy(buf, sv.data(), n);
    buf[n] = '\0';
    char* endptr = nullptr;
    double dv = std::strtod(buf, &endptr);
    if (endptr != buf && std::isfinite(dv)) return dv;
    return def_val;
}

inline int32_t parse_int(std::string_view sv, int32_t def_val = 0) {
    sv = trim_sv(sv);
    if (sv.empty()) return def_val;
    int32_t iv = def_val;
    auto res = std::from_chars(sv.data(), sv.data() + sv.size(), iv);
    if (res.ec == std::errc() && res.ptr == sv.data() + sv.size()) return iv;
    return static_cast<int32_t>(std::llround(parse_double(sv, static_cast<double>(def_val))));
}

inline std::string normalize_asset_path(std::string_view raw) {
    raw = trim_sv(raw);
    while (!raw.empty() && (raw.front() == '"' || raw.front() == '\'')) raw.remove_prefix(1);
    while (!raw.empty() && (raw.back() == '"' || raw.back() == '\'')) raw.remove_suffix(1);
    raw = trim_sv(raw);
    std::string out;
    out.reserve(raw.size());
    bool prev_slash = false;
    for (char ch : raw) {
        char c = (ch == '\\') ? '/' : ascii_lower(ch);
        if (c == '/') {
            if (out.empty() || prev_slash) continue;
            prev_slash = true;
            out.push_back(c);
        } else {
            prev_slash = false;
            out.push_back(c);
        }
    }
    while (out.size() >= 2 && out[0] == '.' && out[1] == '/') {
        out.erase(0, 2);
    }
    return out;
}

inline std::string animation_frame_path(const std::string& norm_path, int32_t idx) {
    size_t dot = norm_path.rfind('.');
    size_t slash = norm_path.rfind('/');
    if (dot != std::string::npos && (slash == std::string::npos || dot > slash)) {
        return norm_path.substr(0, dot) + std::to_string(idx) + norm_path.substr(dot);
    }
    return norm_path + std::to_string(idx);
}

inline uint8_t parse_layer(std::string_view sv) {
    sv = trim_sv(sv);
    if (sv.empty()) return 0;
    if (sv.size() == 1 && sv[0] >= '0' && sv[0] <= '4') return static_cast<uint8_t>(sv[0] - '0');
    if (iequals_ascii(sv, "background")) return 0;
    if (iequals_ascii(sv, "fail")) return 1;
    if (iequals_ascii(sv, "pass")) return 2;
    if (iequals_ascii(sv, "foreground")) return 3;
    if (iequals_ascii(sv, "overlay")) return 4;
    return 0;
}

inline std::pair<float, float> parse_origin(std::string_view sv) {
    sv = trim_sv(sv);
    if (sv.size() == 1 && sv[0] >= '0' && sv[0] <= '9') {
        switch (sv[0]) {
            case '0': return {0.0f, 0.0f};
            case '1': return {0.5f, 0.5f};
            case '2': return {0.0f, 0.5f};
            case '3': return {0.5f, 0.0f};
            case '4': return {0.5f, 1.0f};
            case '5': return {1.0f, 0.0f};
            case '6': return {0.0f, 0.0f};
            case '7': return {1.0f, 0.5f};
            case '8': return {0.0f, 1.0f};
            case '9': return {1.0f, 1.0f};
        }
    }
    if (iequals_ascii(sv, "topleft") || iequals_ascii(sv, "custom")) return {0.0f, 0.0f};
    if (iequals_ascii(sv, "centre") || iequals_ascii(sv, "center")) return {0.5f, 0.5f};
    if (iequals_ascii(sv, "centreleft") || iequals_ascii(sv, "centerleft")) return {0.0f, 0.5f};
    if (iequals_ascii(sv, "topcentre") || iequals_ascii(sv, "topcenter")) return {0.5f, 0.0f};
    if (iequals_ascii(sv, "bottomcentre") || iequals_ascii(sv, "bottomcenter")) return {0.5f, 1.0f};
    if (iequals_ascii(sv, "topright")) return {1.0f, 0.0f};
    if (iequals_ascii(sv, "centreright") || iequals_ascii(sv, "centerright")) return {1.0f, 0.5f};
    if (iequals_ascii(sv, "bottomleft")) return {0.0f, 1.0f};
    if (iequals_ascii(sv, "bottomright")) return {1.0f, 1.0f};
    return {0.5f, 0.5f};
}

inline void split_csv(std::string_view line, std::vector<std::string_view>& parts) {
    parts.clear();
    size_t start = 0;
    const size_t n = line.size();
    while (start <= n) {
        size_t comma = line.find(',', start);
        if (comma == std::string_view::npos) {
            parts.push_back(trim_sv(line.substr(start)));
            break;
        }
        parts.push_back(trim_sv(line.substr(start, comma - start)));
        start = comma + 1;
    }
}

double append_parsed_command(
    CommandTracks& target,
    const std::vector<std::string_view>& parts,
    double time_offset,
    std::vector<float>& scratch_vals
) {
    if (parts.size() < 5) return 0.0;
    std::string_view head = parts[0];
    if (head.empty()) return 0.0;
    char c0 = static_cast<char>((head[0] >= 'a' && head[0] <= 'z') ? (head[0] - 32) : head[0]);
    char c1 = (head.size() >= 2)
                  ? static_cast<char>((head[1] >= 'a' && head[1] <= 'z') ? (head[1] - 32) : head[1])
                  : '\0';

    int32_t easing_i = parse_int(parts[1], 0);
    uint8_t easing = static_cast<uint8_t>(std::max<int32_t>(0, std::min<int32_t>(34, easing_i)));
    double t0 = parse_double(parts[2], 0.0);
    double t1 = parts[3].empty() ? t0 : parse_double(parts[3], t0);
    if (t1 < t0) t1 = t0;
    double step_dur = t1 - t0;
    double max_end = t1;

    if (c0 == 'P' && c1 == '\0') {
        std::string_view fl = parts[4];
        if (fl.empty()) return max_end;
        char f = static_cast<char>((fl[0] >= 'a' && fl[0] <= 'z') ? (fl[0] - 32) : fl[0]);
        double end_bound = (std::fabs(t1 - t0) < 1e-6)
                               ? std::numeric_limits<double>::infinity()
                               : (t1 + time_offset);
        ParamCmd pc{t0 + time_offset, end_bound};
        if (f == 'A') target.additive.push_back(pc);
        else if (f == 'H') target.flip_h.push_back(pc);
        else if (f == 'V') target.flip_v.push_back(pc);
        return max_end;
    }

    auto collect_floats = [&](double def_v, double scale_div = 1.0) {
        scratch_vals.clear();
        for (size_t i = 4; i < parts.size(); ++i) {
            if (!parts[i].empty()) {
                scratch_vals.push_back(static_cast<float>(parse_double(parts[i], def_v) / scale_div));
            }
        }
    };

    auto push_scalar_track = [&](std::vector<ScalarCmd>& vec, double def_v) {
        collect_floats(def_v);
        if (scratch_vals.empty()) return;
        if (scratch_vals.size() == 1) {
            vec.push_back(ScalarCmd{t0 + time_offset, t1 + time_offset, scratch_vals[0], scratch_vals[0], easing});
        } else {
            for (size_t i = 0; i + 1 < scratch_vals.size(); ++i) {
                double s = t0 + static_cast<double>(i) * step_dur;
                double e = s + step_dur;
                if (e > max_end) max_end = e;
                vec.push_back(ScalarCmd{s + time_offset, e + time_offset, scratch_vals[i], scratch_vals[i + 1], easing});
            }
        }
    };

    if (c0 == 'F' && c1 == '\0') {
        push_scalar_track(target.fade, 1.0);
        return max_end;
    }
    if (c0 == 'M' && c1 == 'X') {
        push_scalar_track(target.move_x, 0.0);
        return max_end;
    }
    if (c0 == 'M' && c1 == 'Y') {
        push_scalar_track(target.move_y, 0.0);
        return max_end;
    }
    if (c0 == 'R' && c1 == '\0') {
        push_scalar_track(target.rotate, 0.0);
        return max_end;
    }
    if (c0 == 'S' && c1 == '\0') {
        collect_floats(1.0);
        if (scratch_vals.empty()) return max_end;
        if (scratch_vals.size() == 1) {
            ScalarCmd sc{t0 + time_offset, t1 + time_offset, scratch_vals[0], scratch_vals[0], easing};
            target.scale_x.push_back(sc);
            target.scale_y.push_back(sc);
        } else {
            for (size_t i = 0; i + 1 < scratch_vals.size(); ++i) {
                double s = t0 + static_cast<double>(i) * step_dur;
                double e = s + step_dur;
                if (e > max_end) max_end = e;
                ScalarCmd sc{s + time_offset, e + time_offset, scratch_vals[i], scratch_vals[i + 1], easing};
                target.scale_x.push_back(sc);
                target.scale_y.push_back(sc);
            }
        }
        return max_end;
    }
    if (c0 == 'M' && c1 == '\0') {
        collect_floats(0.0);
        size_t pairs = scratch_vals.size() / 2;
        if (pairs == 0) return max_end;
        if (pairs == 1) {
            target.move_x.push_back(ScalarCmd{t0 + time_offset, t1 + time_offset, scratch_vals[0], scratch_vals[0], easing});
            target.move_y.push_back(ScalarCmd{t0 + time_offset, t1 + time_offset, scratch_vals[1], scratch_vals[1], easing});
        } else {
            for (size_t i = 0; i + 1 < pairs; ++i) {
                double s = t0 + static_cast<double>(i) * step_dur;
                double e = s + step_dur;
                if (e > max_end) max_end = e;
                target.move_x.push_back(ScalarCmd{s + time_offset, e + time_offset, scratch_vals[2 * i], scratch_vals[2 * i + 2], easing});
                target.move_y.push_back(ScalarCmd{s + time_offset, e + time_offset, scratch_vals[2 * i + 1], scratch_vals[2 * i + 3], easing});
            }
        }
        return max_end;
    }
    if (c0 == 'V' && c1 == '\0') {
        collect_floats(1.0);
        size_t pairs = scratch_vals.size() / 2;
        if (pairs == 0) return max_end;
        if (pairs == 1) {
            target.scale_x.push_back(ScalarCmd{t0 + time_offset, t1 + time_offset, scratch_vals[0], scratch_vals[0], easing});
            target.scale_y.push_back(ScalarCmd{t0 + time_offset, t1 + time_offset, scratch_vals[1], scratch_vals[1], easing});
        } else {
            for (size_t i = 0; i + 1 < pairs; ++i) {
                double s = t0 + static_cast<double>(i) * step_dur;
                double e = s + step_dur;
                if (e > max_end) max_end = e;
                target.scale_x.push_back(ScalarCmd{s + time_offset, e + time_offset, scratch_vals[2 * i], scratch_vals[2 * i + 2], easing});
                target.scale_y.push_back(ScalarCmd{s + time_offset, e + time_offset, scratch_vals[2 * i + 1], scratch_vals[2 * i + 3], easing});
            }
        }
        return max_end;
    }
    if (c0 == 'C' && c1 == '\0') {
        collect_floats(255.0, 255.0);
        size_t triples = scratch_vals.size() / 3;
        if (triples == 0) return max_end;
        if (triples == 1) {
            target.color.push_back(ColorCmd{
                t0 + time_offset, t1 + time_offset,
                scratch_vals[0], scratch_vals[1], scratch_vals[2],
                scratch_vals[0], scratch_vals[1], scratch_vals[2],
                easing,
            });
        } else {
            for (size_t i = 0; i + 1 < triples; ++i) {
                double s = t0 + static_cast<double>(i) * step_dur;
                double e = s + step_dur;
                if (e > max_end) max_end = e;
                target.color.push_back(ColorCmd{
                    s + time_offset, e + time_offset,
                    scratch_vals[3 * i], scratch_vals[3 * i + 1], scratch_vals[3 * i + 2],
                    scratch_vals[3 * i + 3], scratch_vals[3 * i + 4], scratch_vals[3 * i + 5],
                    easing,
                });
            }
        }
        return max_end;
    }
    return max_end;
}

void sort_tracks(CommandTracks& tr) {
    auto cmp_sc = [](const ScalarCmd& a, const ScalarCmd& b) { return a.start < b.start; };
    auto cmp_cc = [](const ColorCmd& a, const ColorCmd& b) { return a.start < b.start; };
    auto cmp_pc = [](const ParamCmd& a, const ParamCmd& b) { return a.start < b.start; };
    std::stable_sort(tr.fade.begin(), tr.fade.end(), cmp_sc);
    std::stable_sort(tr.move_x.begin(), tr.move_x.end(), cmp_sc);
    std::stable_sort(tr.move_y.begin(), tr.move_y.end(), cmp_sc);
    std::stable_sort(tr.scale_x.begin(), tr.scale_x.end(), cmp_sc);
    std::stable_sort(tr.scale_y.begin(), tr.scale_y.end(), cmp_sc);
    std::stable_sort(tr.rotate.begin(), tr.rotate.end(), cmp_sc);
    std::stable_sort(tr.color.begin(), tr.color.end(), cmp_cc);
    std::stable_sort(tr.additive.begin(), tr.additive.end(), cmp_pc);
    std::stable_sort(tr.flip_h.begin(), tr.flip_h.end(), cmp_pc);
    std::stable_sort(tr.flip_v.begin(), tr.flip_v.end(), cmp_pc);
}

void flush_loop(
    Sprite& sprite,
    double loop_start,
    int32_t loop_count,
    const std::vector<std::string>& loop_raw_lines,
    std::vector<std::string_view>& parts_buf,
    std::vector<float>& scratch_vals
) {
    if (loop_count <= 0 || loop_raw_lines.empty()) return;
    LoopChannel probe;
    probe.loop_start = loop_start;
    probe.loop_count = loop_count;
    double max_rel_end = 0.0;
    for (const std::string& raw : loop_raw_lines) {
        split_csv(raw, parts_buf);
        double end_t = append_parsed_command(probe, parts_buf, 0.0, scratch_vals);
        if (end_t > max_rel_end) max_rel_end = end_t;
    }
    if (max_rel_end <= 0.0) max_rel_end = 1.0;
    probe.loop_duration = max_rel_end;

    if (loop_count <= kMaxUnrollLoops) {
        for (int32_t i = 0; i < loop_count; ++i) {
            double offset = loop_start + static_cast<double>(i) * max_rel_end;
            for (const std::string& raw : loop_raw_lines) {
                split_csv(raw, parts_buf);
                append_parsed_command(sprite, parts_buf, offset, scratch_vals);
            }
        }
    } else {
        sort_tracks(probe);
        sprite.large_loops.push_back(std::move(probe));
    }
}

void parse_section_buffer(
    std::string_view text,
    NativeStoryboard& sb,
    int32_t& order_counter,
    bool is_osb
) {
    std::string section;
    std::vector<std::pair<std::string, std::string>> variables;
    int32_t current_sprite_idx = -1;
    bool in_loop = false;
    bool in_trigger = false;
    double loop_start = 0.0;
    int32_t loop_count = 0;
    std::vector<std::string> loop_lines;
    std::vector<std::string_view> parts;
    parts.reserve(32);
    std::vector<float> scratch_vals;
    scratch_vals.reserve(32);
    std::string expanded_buf;

    auto close_compound = [&]() {
        if (in_loop && current_sprite_idx >= 0 && !loop_lines.empty()) {
            flush_loop(sb.sprites[current_sprite_idx], loop_start, loop_count, loop_lines, parts, scratch_vals);
        }
        in_loop = false;
        in_trigger = false;
        loop_lines.clear();
    };

    size_t pos = 0;
    const size_t total = text.size();
    while (pos < total) {
        size_t nl = text.find('\n', pos);
        std::string_view raw_line =
            (nl == std::string_view::npos) ? text.substr(pos) : text.substr(pos, nl - pos);
        pos = (nl == std::string_view::npos) ? total : (nl + 1);
        if (!raw_line.empty() && raw_line.back() == '\r') raw_line.remove_suffix(1);

        std::string_view stripped = trim_sv(raw_line);
        if (stripped.empty() || (stripped.size() >= 2 && stripped[0] == '/' && stripped[1] == '/')) {
            continue;
        }
        if (stripped.front() == '[' && stripped.back() == ']') {
            close_compound();
            std::string_view sec_sv = trim_sv(stripped.substr(1, stripped.size() - 2));
            section.resize(sec_sv.size());
            for (size_t i = 0; i < sec_sv.size(); ++i) section[i] = ascii_lower(sec_sv[i]);
            continue;
        }

        if (section == "variables") {
            size_t eq = stripped.find('=');
            if (eq != std::string_view::npos) {
                std::string_view k = trim_sv(stripped.substr(0, eq));
                std::string_view v = trim_sv(stripped.substr(eq + 1));
                if (!k.empty()) {
                    bool updated = false;
                    for (auto& kv : variables) {
                        if (kv.first == k) {
                            kv.second = std::string(v);
                            updated = true;
                            break;
                        }
                    }
                    if (!updated) variables.emplace_back(std::string(k), std::string(v));
                }
            }
            continue;
        }

        if (!is_osb && section == "general") {
            size_t col = stripped.find(':');
            if (col != std::string_view::npos) {
                std::string_view k = trim_sv(stripped.substr(0, col));
                std::string_view v = trim_sv(stripped.substr(col + 1));
                if (iequals_ascii(k, "audiofilename")) sb.audio_filename = std::string(v);
                else if (iequals_ascii(k, "audioleadin")) sb.audio_lead_in_ms = parse_int(v, 0);
                else if (iequals_ascii(k, "previewtime")) sb.preview_time_ms = parse_int(v, 0);
                else if (iequals_ascii(k, "widescreenstoryboard")) sb.widescreen_storyboard = (v != "0");
            }
            continue;
        }

        if (!is_osb && section == "metadata") {
            size_t col = stripped.find(':');
            if (col != std::string_view::npos) {
                std::string_view k = trim_sv(stripped.substr(0, col));
                std::string_view v = trim_sv(stripped.substr(col + 1));
                if (iequals_ascii(k, "title")) sb.title = std::string(v);
                else if (iequals_ascii(k, "titleunicode")) sb.title_unicode = std::string(v);
                else if (iequals_ascii(k, "artist")) sb.artist = std::string(v);
                else if (iequals_ascii(k, "artistunicode")) sb.artist_unicode = std::string(v);
                else if (iequals_ascii(k, "creator")) sb.creator = std::string(v);
                else if (iequals_ascii(k, "version")) sb.version = std::string(v);
            }
            continue;
        }

        if (section != "events") continue;

        std::string_view line_sv = raw_line;
        if (!variables.empty() && line_sv.find('$') != std::string_view::npos) {
            expanded_buf.assign(line_sv.data(), line_sv.size());
            for (const auto& kv : variables) {
                size_t fpos = 0;
                while ((fpos = expanded_buf.find(kv.first, fpos)) != std::string::npos) {
                    expanded_buf.replace(fpos, kv.first.size(), kv.second);
                    fpos += kv.second.size();
                }
            }
            line_sv = expanded_buf;
        }

        int depth = 0;
        while (depth < static_cast<int>(line_sv.size()) &&
               (line_sv[depth] == ' ' || line_sv[depth] == '_' || line_sv[depth] == '\t')) {
            ++depth;
        }
        std::string_view body = line_sv.substr(depth);
        if (body.empty() || (body.size() >= 2 && body[0] == '/' && body[1] == '/')) continue;

        if (depth == 0) {
            close_compound();
            current_sprite_idx = -1;
            split_csv(body, parts);
            if (parts.empty()) continue;
            std::string_view head = parts[0];

            if ((head == "0" || iequals_ascii(head, "background")) && parts.size() >= 3) {
                if (sb.background_asset.empty()) {
                    sb.background_asset = normalize_asset_path(parts[2]);
                }
                continue;
            }
            if ((head == "1" || iequals_ascii(head, "video")) && parts.size() >= 3) {
                if (sb.video_asset.empty()) {
                    sb.video_offset_ms = parse_int(parts[1], 0);
                    sb.video_asset = normalize_asset_path(parts[2]);
                }
                continue;
            }
            if ((head == "4" || iequals_ascii(head, "sprite")) && parts.size() >= 6) {
                Sprite sp;
                sp.layer = parse_layer(parts[1]);
                auto org = parse_origin(parts[2]);
                sp.origin_x = org.first;
                sp.origin_y = org.second;
                std::string asset = normalize_asset_path(parts[3]);
                sp.asset_id = sb.intern_asset(asset);
                sp.init_x = static_cast<float>(parse_double(parts[4], 320.0));
                sp.init_y = static_cast<float>(parse_double(parts[5], 240.0));
                sp.order_index = order_counter++;
                current_sprite_idx = static_cast<int32_t>(sb.sprites.size());
                sb.sprites.push_back(std::move(sp));
                continue;
            }
            if ((head == "6" || iequals_ascii(head, "animation")) && parts.size() >= 8) {
                Sprite sp;
                sp.layer = parse_layer(parts[1]);
                auto org = parse_origin(parts[2]);
                sp.origin_x = org.first;
                sp.origin_y = org.second;
                std::string asset = normalize_asset_path(parts[3]);
                sp.asset_id = sb.intern_asset(asset);
                sp.init_x = static_cast<float>(parse_double(parts[4], 320.0));
                sp.init_y = static_cast<float>(parse_double(parts[5], 240.0));
                sp.order_index = order_counter++;
                sp.is_animation = true;
                sp.frame_count = std::max<int32_t>(1, parse_int(parts[6], 1));
                sp.frame_delay = static_cast<float>(std::max(1.0, parse_double(parts[7], 100.0)));
                sp.loop_once = (parts.size() >= 9 && iequals_ascii(parts[8], "looponce"));
                if (sp.frame_count > 1 && !asset.empty()) {
                    sp.anim_asset_ids.reserve(sp.frame_count);
                    for (int32_t fi = 0; fi < sp.frame_count; ++fi) {
                        sp.anim_asset_ids.push_back(sb.intern_asset(animation_frame_path(asset, fi)));
                    }
                }
                current_sprite_idx = static_cast<int32_t>(sb.sprites.size());
                sb.sprites.push_back(std::move(sp));
                continue;
            }
            continue;
        }

        if (current_sprite_idx < 0) continue;

        if (depth == 1) {
            close_compound();
            char ch0 = static_cast<char>((body[0] >= 'a' && body[0] <= 'z') ? (body[0] - 32) : body[0]);
            if (ch0 == 'L' && (body.size() == 1 || body[1] == ',')) {
                split_csv(body, parts);
                if (parts.size() >= 3) {
                    in_loop = true;
                    loop_start = parse_double(parts[1], 0.0);
                    loop_count = std::max<int32_t>(0, parse_int(parts[2], 0));
                    loop_lines.clear();
                }
            } else if (ch0 == 'T' && (body.size() == 1 || body[1] == ',')) {
                in_trigger = true;
            } else {
                split_csv(body, parts);
                append_parsed_command(sb.sprites[current_sprite_idx], parts, 0.0, scratch_vals);
            }
        } else {
            if (in_loop) {
                loop_lines.emplace_back(body.data(), body.size());
            } else if (!in_trigger) {
                split_csv(body, parts);
                append_parsed_command(sb.sprites[current_sprite_idx], parts, 0.0, scratch_vals);
            }
        }
    }
    close_compound();
}

void finalize_and_index(NativeStoryboard& sb) {
    std::vector<Sprite> kept;
    kept.reserve(sb.sprites.size());

    for (auto& sp : sb.sprites) {
        if (sp.layer == 1) continue;  // Filter Fail layer
        sort_tracks(sp);

        double min_t = std::numeric_limits<double>::infinity();
        double max_t = -std::numeric_limits<double>::infinity();
        auto scan_sc = [&](const std::vector<ScalarCmd>& v) {
            for (const auto& c : v) {
                if (c.start < min_t) min_t = c.start;
                if (c.end > max_t) max_t = c.end;
            }
        };
        scan_sc(sp.fade);
        scan_sc(sp.move_x);
        scan_sc(sp.move_y);
        scan_sc(sp.scale_x);
        scan_sc(sp.scale_y);
        scan_sc(sp.rotate);
        for (const auto& c : sp.color) {
            if (c.start < min_t) min_t = c.start;
            if (c.end > max_t) max_t = c.end;
        }
        auto scan_pc = [&](const std::vector<ParamCmd>& v) {
            for (const auto& p : v) {
                if (p.start < min_t) min_t = p.start;
                double fe = std::isinf(p.end) ? p.start : p.end;
                if (fe > max_t) max_t = fe;
            }
        };
        scan_pc(sp.additive);
        scan_pc(sp.flip_h);
        scan_pc(sp.flip_v);
        for (const auto& lp : sp.large_loops) {
            if (lp.loop_start < min_t) min_t = lp.loop_start;
            double le = lp.end_time();
            if (le > max_t) max_t = le;
        }

        if (!std::isfinite(min_t) || !std::isfinite(max_t)) continue;
        sp.start_time = min_t;
        sp.end_time = max_t;

        uint16_t m = 0;
        if (!sp.fade.empty()) m |= kHasFade;
        if (!sp.move_x.empty()) m |= kHasMX;
        if (!sp.move_y.empty()) m |= kHasMY;
        if (!sp.scale_x.empty()) m |= kHasSX;
        if (!sp.scale_y.empty()) m |= kHasSY;
        if (!sp.rotate.empty()) m |= kHasRot;
        if (!sp.color.empty()) m |= kHasColor;
        if (!sp.additive.empty()) m |= kHasAdd;
        if (!sp.flip_h.empty()) m |= kHasFlipH;
        if (!sp.flip_v.empty()) m |= kHasFlipV;
        if (!sp.large_loops.empty()) {
            m |= kHasLoops;
            for (const auto& lp : sp.large_loops) {
                if (!lp.fade.empty()) {
                    m |= kHasLoopFade;
                    break;
                }
            }
        }
        sp.mask = m;
        kept.push_back(std::move(sp));
    }

    std::sort(kept.begin(), kept.end(), [](const Sprite& a, const Sprite& b) {
        if (a.layer != b.layer) return a.layer < b.layer;
        return a.order_index < b.order_index;
    });
    sb.sprites = std::move(kept);

    int32_t bg_asset_id = -1;
    if (!sb.background_asset.empty()) {
        auto it = sb.asset_lookup.find(sb.background_asset);
        if (it != sb.asset_lookup.end()) bg_asset_id = it->second;
    }

    double max_end = 0.0;
    int32_t min_sec = 0;
    int32_t max_sec = 0;
    bool have_sec = false;

    for (const auto& sp : sb.sprites) {
        if (sp.end_time > max_end) max_end = sp.end_time;
        if (bg_asset_id >= 0 && sp.asset_id == bg_asset_id) sb.background_overridden = true;

        auto mark_first = [&](int32_t aid) {
            if (aid >= 0 && aid < static_cast<int32_t>(sb.asset_first_time.size())) {
                if (sp.start_time < sb.asset_first_time[aid]) sb.asset_first_time[aid] = sp.start_time;
            }
        };
        if (!sp.anim_asset_ids.empty()) {
            for (int32_t aid : sp.anim_asset_ids) mark_first(aid);
        } else {
            mark_first(sp.asset_id);
        }

        int32_t s_sec = std::max<int32_t>(-60, static_cast<int32_t>(std::floor(sp.start_time / 1000.0)));
        int32_t e_sec = std::min<int32_t>(3600, static_cast<int32_t>(std::floor(sp.end_time / 1000.0)));
        if (!have_sec) {
            min_sec = s_sec;
            max_sec = e_sec;
            have_sec = true;
        } else {
            if (s_sec < min_sec) min_sec = s_sec;
            if (e_sec > max_sec) max_sec = e_sec;
        }
    }
    sb.duration_ms = std::max(0.0, max_end);

    sb.buckets.clear();
    sb.long_lived.clear();
    if (!have_sec || max_sec < min_sec) {
        sb.bucket_min_sec = 0;
        sb.bucket_max_sec = -1;
        return;
    }

    sb.bucket_min_sec = min_sec;
    sb.bucket_max_sec = max_sec;
    sb.buckets.resize(static_cast<size_t>(max_sec - min_sec + 1));

    // Insert ALL sprites (including long-lived ones) directly into their exact second buckets in Z-order!
    // Because we iterate sprites in sorted Z-order, every bucket is AUTOMATICALLY sorted with ZERO duplicates!
    for (int32_t idx = 0; idx < static_cast<int32_t>(sb.sprites.size()); ++idx) {
        const auto& sp = sb.sprites[idx];
        int32_t s_sec = std::max<int32_t>(min_sec, static_cast<int32_t>(std::floor(sp.start_time / 1000.0)));
        int32_t e_sec = std::min<int32_t>(max_sec, static_cast<int32_t>(std::floor(sp.end_time / 1000.0)));
        if ((e_sec - s_sec) > 600) {
            sb.long_lived.push_back(idx);
        }
        for (int32_t sec = s_sec; sec <= e_sec; ++sec) {
            sb.buckets[static_cast<size_t>(sec - min_sec)].push_back(idx);
        }
    }
}

// ---------------- Frame Evaluation ----------------

inline float eval_scalar(const std::vector<ScalarCmd>& cmds, double t, float def_val) {
    const size_t n = cmds.size();
    if (n == 0) return def_val;
    if (t < cmds[0].start) return cmds[0].v0;
    // Binary search for last cmd with cmd.start <= t
    size_t lo = 0;
    size_t hi = n;
    while (lo < hi) {
        size_t mid = lo + ((hi - lo) >> 1);
        if (cmds[mid].start <= t) lo = mid + 1;
        else hi = mid;
    }
    size_t idx = (lo > 0) ? (lo - 1) : 0;
    const ScalarCmd& c = cmds[idx];
    if (c.end <= c.start || t >= c.end) return c.v1;
    double u = apply_easing(c.easing, (t - c.start) / (c.end - c.start));
    return static_cast<float>(c.v0 + (c.v1 - c.v0) * u);
}

inline void eval_color(const std::vector<ColorCmd>& cmds, double t, float& r, float& g, float& b) {
    const size_t n = cmds.size();
    if (n == 0) return;
    if (t < cmds[0].start) {
        r = cmds[0].r0;
        g = cmds[0].g0;
        b = cmds[0].b0;
        return;
    }
    size_t lo = 0;
    size_t hi = n;
    while (lo < hi) {
        size_t mid = lo + ((hi - lo) >> 1);
        if (cmds[mid].start <= t) lo = mid + 1;
        else hi = mid;
    }
    size_t idx = (lo > 0) ? (lo - 1) : 0;
    const ColorCmd& c = cmds[idx];
    if (c.end <= c.start || t >= c.end) {
        r = c.r1;
        g = c.g1;
        b = c.b1;
        return;
    }
    double u = apply_easing(c.easing, (t - c.start) / (c.end - c.start));
    r = static_cast<float>(c.r0 + (c.r1 - c.r0) * u);
    g = static_cast<float>(c.g0 + (c.g1 - c.g0) * u);
    b = static_cast<float>(c.b0 + (c.b1 - c.b0) * u);
}

inline bool eval_param(const std::vector<ParamCmd>& cmds, double t) {
    for (const auto& p : cmds) {
        if (p.start <= t && t < p.end) return true;
    }
    return false;
}

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string read_file_bytes(const char* path) {
    if (!path || path[0] == '\0') return {};
    std::ifstream ifs(path, std::ios::binary | std::ios::ate);
    if (!ifs) return {};
    std::streamsize sz = ifs.tellg();
    if (sz <= 0) return {};
    ifs.seekg(0, std::ios::beg);
    std::string buf(static_cast<size_t>(sz), '\0');
    if (!ifs.read(buf.data(), sz)) return {};
    return buf;
}

void build_meta_json(NativeStoryboard& sb) {
    char num_buf[256];
    std::string j = "{";
    j += "\"title\":\"" + json_escape(sb.title) + "\",";
    j += "\"title_unicode\":\"" + json_escape(sb.title_unicode) + "\",";
    j += "\"artist\":\"" + json_escape(sb.artist) + "\",";
    j += "\"artist_unicode\":\"" + json_escape(sb.artist_unicode) + "\",";
    j += "\"creator\":\"" + json_escape(sb.creator) + "\",";
    j += "\"version\":\"" + json_escape(sb.version) + "\",";
    j += "\"audio_filename\":\"" + json_escape(sb.audio_filename) + "\",";
    j += "\"background_asset\":\"" + json_escape(sb.background_asset) + "\",";
    j += "\"video_asset\":\"" + json_escape(sb.video_asset) + "\",";
    std::snprintf(
        num_buf,
        sizeof(num_buf),
        "\"audio_lead_in_ms\":%d,\"preview_time_ms\":%d,\"video_offset_ms\":%d,"
        "\"widescreen_storyboard\":%s,\"background_overridden\":%s,"
        "\"duration_ms\":%.3f,\"sprite_count\":%zu,\"asset_count\":%zu",
        sb.audio_lead_in_ms,
        sb.preview_time_ms,
        sb.video_offset_ms,
        sb.widescreen_storyboard ? "true" : "false",
        sb.background_overridden ? "true" : "false",
        sb.duration_ms,
        sb.sprites.size(),
        sb.assets.size()
    );
    j += num_buf;
    j += "}";
    sb.cached_meta_json = std::move(j);
}

}  // namespace

extern "C" {

void* sb_load_texts(
    const char* osu_utf8,
    int32_t osu_len,
    const char* osb_utf8,
    int32_t osb_len
) {
    auto* sb = new NativeStoryboard();
    int32_t counter = 0;
    if (osu_utf8 && osu_len > 0) {
        parse_section_buffer(std::string_view(osu_utf8, static_cast<size_t>(osu_len)), *sb, counter, false);
    }
    if (osb_utf8 && osb_len > 0) {
        parse_section_buffer(std::string_view(osb_utf8, static_cast<size_t>(osb_len)), *sb, counter, true);
    }
    finalize_and_index(*sb);
    build_meta_json(*sb);
    return sb;
}

void* sb_load_files(const char* osu_path, const char* osb_path) {
    std::string osu_buf = read_file_bytes(osu_path);
    std::string osb_buf = read_file_bytes(osb_path);
    return sb_load_texts(
        osu_buf.data(),
        static_cast<int32_t>(osu_buf.size()),
        osb_buf.data(),
        static_cast<int32_t>(osb_buf.size())
    );
}

void sb_free(void* handle) {
    delete reinterpret_cast<NativeStoryboard*>(handle);
}

const char* sb_get_meta_json(void* handle) {
    if (!handle) return "{}";
    return reinterpret_cast<NativeStoryboard*>(handle)->cached_meta_json.c_str();
}

int32_t sb_get_asset_count(void* handle) {
    if (!handle) return 0;
    return static_cast<int32_t>(reinterpret_cast<NativeStoryboard*>(handle)->assets.size());
}

const char* sb_get_asset_name(void* handle, int32_t asset_id) {
    if (!handle) return "";
    auto* sb = reinterpret_cast<NativeStoryboard*>(handle);
    if (asset_id < 0 || asset_id >= static_cast<int32_t>(sb->assets.size())) return "";
    return sb->assets[static_cast<size_t>(asset_id)].c_str();
}

double sb_get_asset_first_time(void* handle, int32_t asset_id) {
    if (!handle) return 0.0;
    auto* sb = reinterpret_cast<NativeStoryboard*>(handle);
    if (asset_id < 0 || asset_id >= static_cast<int32_t>(sb->asset_first_time.size())) return 0.0;
    double v = sb->asset_first_time[static_cast<size_t>(asset_id)];
    return std::isfinite(v) ? v : 1e12;
}

// Evaluates active sprites at t_ms and outputs:
// - out_instances: 12 floats per sprite [x, y, sx, sy, ox, oy, rot, flip_bits, r, g, b, alpha]
// - out_batches: 4 int32s per run [asset_id, additive, first_instance, instance_count]
// Returns total instance count written (>= 0).
int32_t sb_evaluate_packed(
    void* handle,
    double t_ms,
    float sb_min_x,
    float sb_max_x,
    float master_alpha,
    const float* asset_sizes,
    int32_t asset_sizes_count,
    float* out_instances,
    int32_t max_instances,
    int32_t* out_batches,
    int32_t max_batches,
    int32_t* out_batch_count,
    int32_t* out_culled_count
) {
    if (out_batch_count) *out_batch_count = 0;
    if (out_culled_count) *out_culled_count = 0;
    if (!handle || !out_instances || !out_batches || max_instances <= 0 || max_batches <= 0) {
        return 0;
    }

    auto* sb = reinterpret_cast<NativeStoryboard*>(handle);
    if (sb->sprites.empty()) return 0;

    int32_t sec = static_cast<int32_t>(std::floor(t_ms / 1000.0));
    const std::vector<int32_t>* cand = nullptr;
    if (sec >= sb->bucket_min_sec && sec <= sb->bucket_max_sec) {
        cand = &sb->buckets[static_cast<size_t>(sec - sb->bucket_min_sec)];
    } else if (!sb->long_lived.empty()) {
        cand = &sb->long_lived;
    }
    if (!cand || cand->empty()) return 0;

    int32_t inst_count = 0;
    int32_t batch_count = 0;
    int32_t culled = 0;

    int32_t cur_asset = -2;
    int32_t cur_add = -1;

    const auto& sprites = sb->sprites;
    for (int32_t sidx : *cand) {
        const Sprite& sp = sprites[static_cast<size_t>(sidx)];
        if (t_ms < sp.start_time || t_ms > sp.end_time) continue;

        const uint16_t m = sp.mask;

        // 1. Alpha-first early-out (skips 90% of work for invisible sprites!)
        float alpha = (m & kHasFade) ? eval_scalar(sp.fade, t_ms, 1.0f) : 1.0f;
        if (alpha <= 0.002f && !(m & kHasLoopFade)) continue;

        float x = (m & kHasMX) ? eval_scalar(sp.move_x, t_ms, sp.init_x) : sp.init_x;
        float y = (m & kHasMY) ? eval_scalar(sp.move_y, t_ms, sp.init_y) : sp.init_y;
        float sx = (m & kHasSX) ? eval_scalar(sp.scale_x, t_ms, 1.0f) : 1.0f;
        float sy = (m & kHasSY) ? eval_scalar(sp.scale_y, t_ms, 1.0f) : 1.0f;
        float rot = (m & kHasRot) ? eval_scalar(sp.rotate, t_ms, 0.0f) : 0.0f;
        float r = 1.0f, g = 1.0f, b = 1.0f;
        if (m & kHasColor) eval_color(sp.color, t_ms, r, g, b);
        bool additive = (m & kHasAdd) ? eval_param(sp.additive, t_ms) : false;
        bool flip_h = (m & kHasFlipH) ? eval_param(sp.flip_h, t_ms) : false;
        bool flip_v = (m & kHasFlipV) ? eval_param(sp.flip_v, t_ms) : false;

        if (m & kHasLoops) {
            for (const auto& lp : sp.large_loops) {
                if (t_ms < lp.loop_start || lp.loop_duration <= 0.0) continue;
                double elapsed = t_ms - lp.loop_start;
                int64_t it = static_cast<int64_t>(std::floor(elapsed / lp.loop_duration));
                double rel_t = (it >= lp.loop_count)
                                   ? lp.loop_duration
                                   : (elapsed - static_cast<double>(it) * lp.loop_duration);
                if (!lp.fade.empty()) alpha = eval_scalar(lp.fade, rel_t, alpha);
                if (!lp.move_x.empty()) x = eval_scalar(lp.move_x, rel_t, x);
                if (!lp.move_y.empty()) y = eval_scalar(lp.move_y, rel_t, y);
                if (!lp.scale_x.empty()) sx = eval_scalar(lp.scale_x, rel_t, sx);
                if (!lp.scale_y.empty()) sy = eval_scalar(lp.scale_y, rel_t, sy);
                if (!lp.rotate.empty()) rot = eval_scalar(lp.rotate, rel_t, rot);
                if (!lp.color.empty()) eval_color(lp.color, rel_t, r, g, b);
                if (!lp.additive.empty() && eval_param(lp.additive, rel_t)) additive = true;
                if (!lp.flip_h.empty() && eval_param(lp.flip_h, rel_t)) flip_h = true;
                if (!lp.flip_v.empty() && eval_param(lp.flip_v, rel_t)) flip_v = true;
            }
        }

        if (alpha <= 0.002f || std::fabs(sx) <= 1e-5f || std::fabs(sy) <= 1e-5f) continue;

        int32_t aid = sp.asset_id;
        if (!sp.anim_asset_ids.empty() && sp.frame_delay > 0.0f) {
            double elapsed = std::max(0.0, t_ms - sp.start_time);
            int32_t fi = static_cast<int32_t>(std::floor(elapsed / static_cast<double>(sp.frame_delay)));
            if (sp.loop_once) {
                fi = std::min<int32_t>(sp.frame_count - 1, std::max<int32_t>(0, fi));
            } else {
                fi = ((fi % sp.frame_count) + sp.frame_count) % sp.frame_count;
            }
            aid = sp.anim_asset_ids[static_cast<size_t>(fi)];
        }
        if (aid < 0) continue;

        // 2. Conservative off-screen frustum culling when texture dimensions are known
        if (asset_sizes && aid < asset_sizes_count) {
            float tw = asset_sizes[static_cast<size_t>(aid) * 2];
            float th = asset_sizes[static_cast<size_t>(aid) * 2 + 1];
            if (tw > 0.0f && th > 0.0f) {
                float w_abs = tw * std::fabs(sx);
                float h_abs = th * std::fabs(sy);
                // Max extent from origin in any rotation angle
                float max_dx = std::max(sp.origin_x, 1.0f - sp.origin_x) * w_abs;
                float max_dy = std::max(sp.origin_y, 1.0f - sp.origin_y) * h_abs;
                float rad = (std::fabs(rot) > 1e-4f)
                                ? std::hypot(max_dx, max_dy)
                                : std::max(max_dx, max_dy);
                float hx = (std::fabs(rot) > 1e-4f) ? rad : max_dx;
                float hy = (std::fabs(rot) > 1e-4f) ? rad : max_dy;
                if (x + hx < sb_min_x || x - hx > sb_max_x || y + hy < 0.0f || y - hy > 480.0f) {
                    ++culled;
                    continue;
                }
            }
        }

        if (inst_count >= max_instances) break;

        int32_t add_i = additive ? 1 : 0;
        if (aid != cur_asset || add_i != cur_add) {
            if (batch_count >= max_batches) break;
            int32_t* bptr = out_batches + static_cast<size_t>(batch_count) * 4;
            bptr[0] = aid;
            bptr[1] = add_i;
            bptr[2] = inst_count;
            bptr[3] = 1;
            ++batch_count;
            cur_asset = aid;
            cur_add = add_i;
        } else {
            out_batches[static_cast<size_t>(batch_count - 1) * 4 + 3] += 1;
        }

        float* dst = out_instances + static_cast<size_t>(inst_count) * 12;
        dst[0] = x;
        dst[1] = y;
        dst[2] = sx;
        dst[3] = sy;
        dst[4] = sp.origin_x;
        dst[5] = sp.origin_y;
        dst[6] = rot;
        dst[7] = (flip_h ? 1.0f : 0.0f) + (flip_v ? 2.0f : 0.0f);
        dst[8] = std::max(0.0f, std::min(1.0f, r));
        dst[9] = std::max(0.0f, std::min(1.0f, g));
        dst[10] = std::max(0.0f, std::min(1.0f, b));
        dst[11] = std::max(0.0f, std::min(1.0f, alpha)) * master_alpha;
        ++inst_count;
    }

    if (out_batch_count) *out_batch_count = batch_count;
    if (out_culled_count) *out_culled_count = culled;
    return inst_count;
}

static inline uint64_t fnv1a_mix_u32(uint64_t h, uint32_t v) {
    h ^= static_cast<uint64_t>(v);
    h *= 1099511628211ULL;
    return h;
}

// V2 GPU-optimized evaluator:
// - Accepts per-asset alpha-trim rect + opaque flag + atlas batch_group_id (8 floats/asset)
//   and per-asset UV rect (4 floats/asset: u0, v0, uw, vh).
// - Pre-computes 2D affine corner+edge vectors (eliminates cos/sin in vertex shader).
// - Performs alpha-first early-out, off-screen frustum culling, AND back-to-front opaque
//   full-screen cover culling (drops hidden layers + default BG behind full-screen opaque sprites).
// - Folds dim_scale (1 - dim_amount) directly into vertex RGB (eliminates full-screen dim pass).
// - Coalesces consecutive sprites sharing (batch_group_id, additive) — merging all atlas sprites!
// - Emits 16 floats/instance: [px0, py0, ex_x, ex_y, ey_x, ey_y, solidFlag, 0, u0, v0, uw, vh, r, g, b, a]
// - Computes a quantized 64-bit FNV-1a frame hash for 0%-GPU static-frame skipping.
int32_t sb_evaluate_packed_v2(
    void* handle,
    double t_ms,
    float sb_min_x,
    float sb_max_x,
    float master_alpha,
    float dim_scale,
    const float* asset_info,       // [orig_w, orig_h, trim_x0, trim_y0, trim_w, trim_h, is_opaque, batch_group] * N
    const float* asset_uvs,        // [u0, v0, uw, vh] * N
    int32_t asset_info_count,
    float* out_instances,          // max_instances * 16 floats
    int32_t max_instances,
    int32_t* out_batches,          // max_batches * 4 int32s: [batch_key (aid or <0 for atlas), additive, first, count]
    int32_t max_batches,
    int32_t* out_unloaded_aids,    // up to max_unloaded asset_ids whose orig_w <= 0
    int32_t max_unloaded,
    int32_t* out_batch_count,
    int32_t* out_culled_count,
    int32_t* out_unloaded_count,
    int32_t* out_bg_occluded,
    uint64_t* out_frame_hash
) {
    if (out_batch_count) *out_batch_count = 0;
    if (out_culled_count) *out_culled_count = 0;
    if (out_unloaded_count) *out_unloaded_count = 0;
    if (out_bg_occluded) *out_bg_occluded = 0;
    uint64_t h = 14695981039346656037ULL;
    h = fnv1a_mix_u32(h, static_cast<uint32_t>(std::lround(master_alpha * 255.0f)));
    h = fnv1a_mix_u32(h, static_cast<uint32_t>(std::lround(dim_scale * 255.0f)));

    if (!handle || !out_instances || !out_batches || max_instances <= 0 || max_batches <= 0) {
        if (out_frame_hash) *out_frame_hash = h;
        return 0;
    }

    auto* sb = reinterpret_cast<NativeStoryboard*>(handle);
    if (sb->sprites.empty()) {
        if (out_frame_hash) *out_frame_hash = h;
        return 0;
    }

    int32_t sec = static_cast<int32_t>(std::floor(t_ms / 1000.0));
    const std::vector<int32_t>* cand = nullptr;
    if (sec >= sb->bucket_min_sec && sec <= sb->bucket_max_sec) {
        cand = &sb->buckets[static_cast<size_t>(sec - sb->bucket_min_sec)];
    } else if (!sb->long_lived.empty()) {
        cand = &sb->long_lived;
    }
    if (!cand || cand->empty()) {
        if (out_frame_hash) *out_frame_hash = h;
        return 0;
    }

    auto& recs = sb->eval_scratch;
    recs.clear();

    int32_t culled = 0;
    int32_t unloaded_cnt = 0;
    int32_t opaque_cover_idx = -1;
    const float clamped_dim = std::max(0.0f, std::min(1.0f, dim_scale));

    const auto& sprites = sb->sprites;
    for (int32_t sidx : *cand) {
        const Sprite& sp = sprites[static_cast<size_t>(sidx)];
        if (t_ms < sp.start_time || t_ms > sp.end_time) continue;

        const uint16_t m = sp.mask;
        float alpha = (m & kHasFade) ? eval_scalar(sp.fade, t_ms, 1.0f) : 1.0f;
        if (alpha <= 0.002f && !(m & kHasLoopFade)) continue;

        float x = (m & kHasMX) ? eval_scalar(sp.move_x, t_ms, sp.init_x) : sp.init_x;
        float y = (m & kHasMY) ? eval_scalar(sp.move_y, t_ms, sp.init_y) : sp.init_y;
        float sx = (m & kHasSX) ? eval_scalar(sp.scale_x, t_ms, 1.0f) : 1.0f;
        float sy = (m & kHasSY) ? eval_scalar(sp.scale_y, t_ms, 1.0f) : 1.0f;
        float rot = (m & kHasRot) ? eval_scalar(sp.rotate, t_ms, 0.0f) : 0.0f;
        float r = 1.0f, g = 1.0f, b = 1.0f;
        if (m & kHasColor) eval_color(sp.color, t_ms, r, g, b);
        bool additive = (m & kHasAdd) ? eval_param(sp.additive, t_ms) : false;
        bool flip_h = (m & kHasFlipH) ? eval_param(sp.flip_h, t_ms) : false;
        bool flip_v = (m & kHasFlipV) ? eval_param(sp.flip_v, t_ms) : false;

        if (m & kHasLoops) {
            for (const auto& lp : sp.large_loops) {
                if (t_ms < lp.loop_start || lp.loop_duration <= 0.0) continue;
                double elapsed = t_ms - lp.loop_start;
                int64_t it = static_cast<int64_t>(std::floor(elapsed / lp.loop_duration));
                double rel_t = (it >= lp.loop_count)
                                   ? lp.loop_duration
                                   : (elapsed - static_cast<double>(it) * lp.loop_duration);
                if (!lp.fade.empty()) alpha = eval_scalar(lp.fade, rel_t, alpha);
                if (!lp.move_x.empty()) x = eval_scalar(lp.move_x, rel_t, x);
                if (!lp.move_y.empty()) y = eval_scalar(lp.move_y, rel_t, y);
                if (!lp.scale_x.empty()) sx = eval_scalar(lp.scale_x, rel_t, sx);
                if (!lp.scale_y.empty()) sy = eval_scalar(lp.scale_y, rel_t, sy);
                if (!lp.rotate.empty()) rot = eval_scalar(lp.rotate, rel_t, rot);
                if (!lp.color.empty()) eval_color(lp.color, rel_t, r, g, b);
                if (!lp.additive.empty() && eval_param(lp.additive, rel_t)) additive = true;
                if (!lp.flip_h.empty() && eval_param(lp.flip_h, rel_t)) flip_h = true;
                if (!lp.flip_v.empty() && eval_param(lp.flip_v, rel_t)) flip_v = true;
            }
        }

        float eff_alpha = std::max(0.0f, std::min(1.0f, alpha)) * master_alpha;
        if (eff_alpha <= 0.002f || std::fabs(sx) <= 1e-5f || std::fabs(sy) <= 1e-5f) continue;

        int32_t aid = sp.asset_id;
        if (!sp.anim_asset_ids.empty() && sp.frame_delay > 0.0f) {
            double elapsed = std::max(0.0, t_ms - sp.start_time);
            int32_t fi = static_cast<int32_t>(std::floor(elapsed / static_cast<double>(sp.frame_delay)));
            if (sp.loop_once) {
                fi = std::min<int32_t>(sp.frame_count - 1, std::max<int32_t>(0, fi));
            } else {
                fi = ((fi % sp.frame_count) + sp.frame_count) % sp.frame_count;
            }
            aid = sp.anim_asset_ids[static_cast<size_t>(fi)];
        }
        if (aid < 0) continue;

        float orig_w = 0.0f, orig_h = 0.0f;
        float trim_x0 = 0.0f, trim_y0 = 0.0f, trim_w = 0.0f, trim_h = 0.0f;
        bool is_opaque = false;
        int32_t batch_group = aid;

        if (asset_info && aid < asset_info_count) {
            const float* info = asset_info + static_cast<size_t>(aid) * 8;
            orig_w = info[0];
            orig_h = info[1];
            trim_x0 = info[2];
            trim_y0 = info[3];
            trim_w = info[4];
            trim_h = info[5];
            is_opaque = (info[6] >= 0.5f);
            batch_group = static_cast<int32_t>(std::lround(info[7]));
        }

        if (orig_w <= 0.0f || orig_h <= 0.0f || trim_w <= 0.0f || trim_h <= 0.0f) {
            // Record unique unloaded asset_id so renderer can upload before drawing
            if (out_unloaded_aids && unloaded_cnt < max_unloaded) {
                bool dup = false;
                for (int32_t k = 0; k < unloaded_cnt; ++k) {
                    if (out_unloaded_aids[k] == aid) {
                        dup = true;
                        break;
                    }
                }
                if (!dup) out_unloaded_aids[unloaded_cnt++] = aid;
            }
            continue;
        }

        // Compute alpha-trimmed local rect in unscaled sprite space
        float lx0 = (flip_h ? (orig_w - trim_x0 - trim_w) : trim_x0) - sp.origin_x * orig_w;
        float ly0 = (flip_v ? (orig_h - trim_y0 - trim_h) : trim_y0) - sp.origin_y * orig_h;
        float vx0 = lx0 * sx;
        float vy0 = ly0 * sy;
        float vw = trim_w * sx;
        float vh = trim_h * sy;

        // Sub-pixel skip (< 0.35 storyboard units in either dimension)
        if (std::fabs(vw) < 0.25f || std::fabs(vh) < 0.25f) {
            ++culled;
            continue;
        }

        float px0, py0, ex_x, ex_y, ey_x, ey_y;
        bool axis_aligned = (std::fabs(rot) < 1e-4f);
        if (axis_aligned) {
            px0 = x + vx0;
            py0 = y + vy0;
            ex_x = vw;
            ex_y = 0.0f;
            ey_x = 0.0f;
            ey_y = vh;
        } else {
            float c = std::cos(rot);
            float s = std::sin(rot);
            px0 = x + vx0 * c - vy0 * s;
            py0 = y + vx0 * s + vy0 * c;
            ex_x = vw * c;
            ex_y = vw * s;
            ey_x = -vh * s;
            ey_y = vh * c;
        }

        // Exact AABB of the 4 transformed quad corners for frustum & opaque-cover tests
        float c1x = px0 + ex_x;
        float c1y = py0 + ex_y;
        float c2x = px0 + ey_x;
        float c2y = py0 + ey_y;
        float c3x = c1x + ey_x;
        float c3y = c1y + ey_y;
        float min_x = std::min(std::min(px0, c1x), std::min(c2x, c3x));
        float max_x = std::max(std::max(px0, c1x), std::max(c2x, c3x));
        float min_y = std::min(std::min(py0, c1y), std::min(c2y, c3y));
        float max_y = std::max(std::max(py0, c1y), std::max(c2y, c3y));

        if (max_x < sb_min_x || min_x > sb_max_x || max_y < 0.0f || min_y > 480.0f) {
            ++culled;
            continue;
        }

        float u0 = 0.0f, v0 = 0.0f, uw = 1.0f, vh_uv = 1.0f;
        if (asset_uvs && aid < asset_info_count) {
            const float* uv = asset_uvs + static_cast<size_t>(aid) * 4;
            u0 = uv[0];
            v0 = uv[1];
            uw = uv[2];
            vh_uv = uv[3];
        }
        if (flip_h) {
            u0 = u0 + uw;
            uw = -uw;
        }
        if (flip_v) {
            v0 = v0 + vh_uv;
            vh_uv = -vh_uv;
        }

        bool covers_screen = (
            !additive
            && is_opaque
            && axis_aligned
            && alpha >= 0.995f
            && master_alpha >= 0.995f
            && min_x <= sb_min_x + 0.5f
            && max_x >= sb_max_x - 0.5f
            && min_y <= 0.5f
            && max_y >= 479.5f
        );
        if (covers_screen) {
            opaque_cover_idx = static_cast<int32_t>(recs.size());
        }

        NativeStoryboard::EvalRec rec;
        rec.aid = aid;
        rec.batch_group = batch_group;
        rec.additive = additive ? 1 : 0;
        rec.opaque_cover = covers_screen ? 1 : 0;
        rec.px0 = px0;
        rec.py0 = py0;
        rec.ex_x = ex_x;
        rec.ex_y = ex_y;
        rec.ey_x = ey_x;
        rec.ey_y = ey_y;
        rec.u0 = u0;
        rec.v0 = v0;
        rec.uw = uw;
        rec.vh = vh_uv;
        rec.r = std::max(0.0f, std::min(1.0f, r)) * clamped_dim;
        rec.g = std::max(0.0f, std::min(1.0f, g)) * clamped_dim;
        rec.b = std::max(0.0f, std::min(1.0f, b)) * clamped_dim;
        rec.a = eff_alpha;
        recs.push_back(rec);
    }

    int32_t start_idx = 0;
    if (opaque_cover_idx > 0) {
        start_idx = opaque_cover_idx;
        culled += opaque_cover_idx;
    }
    if (out_bg_occluded) {
        *out_bg_occluded = (opaque_cover_idx >= 0) ? 1 : 0;
    }

    int32_t inst_count = 0;
    int32_t batch_count = 0;
    int32_t cur_group = -999999;
    int32_t cur_add = -1;

    for (size_t i = static_cast<size_t>(start_idx); i < recs.size(); ++i) {
        if (inst_count >= max_instances) break;
        const auto& rec = recs[i];
        int32_t add_i = static_cast<int32_t>(rec.additive);
        if (rec.batch_group != cur_group || add_i != cur_add) {
            if (batch_count >= max_batches) break;
            int32_t* bptr = out_batches + static_cast<size_t>(batch_count) * 4;
            bptr[0] = rec.batch_group;
            bptr[1] = add_i;
            bptr[2] = inst_count;
            bptr[3] = 1;
            ++batch_count;
            cur_group = rec.batch_group;
            cur_add = add_i;
        } else {
            out_batches[static_cast<size_t>(batch_count - 1) * 4 + 3] += 1;
        }

        float* dst = out_instances + static_cast<size_t>(inst_count) * 16;
        dst[0] = rec.px0;
        dst[1] = rec.py0;
        dst[2] = rec.ex_x;
        dst[3] = rec.ex_y;
        dst[4] = rec.ey_x;
        dst[5] = rec.ey_y;
        dst[6] = 0.0f;  // solidFlag = 0 (textured sprite)
        dst[7] = 0.0f;
        dst[8] = rec.u0;
        dst[9] = rec.v0;
        dst[10] = rec.uw;
        dst[11] = rec.vh;
        dst[12] = rec.r;
        dst[13] = rec.g;
        dst[14] = rec.b;
        dst[15] = rec.a;
        ++inst_count;

        // Quantized hash (0.25 storyboard-unit spatial precision, 1/255 color/alpha)
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(rec.aid));
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(add_i));
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(static_cast<int32_t>(std::lround(rec.px0 * 4.0f))));
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(static_cast<int32_t>(std::lround(rec.py0 * 4.0f))));
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(static_cast<int32_t>(std::lround(rec.ex_x * 4.0f))));
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(static_cast<int32_t>(std::lround(rec.ey_y * 4.0f))));
        h = fnv1a_mix_u32(h, static_cast<uint32_t>(static_cast<int32_t>(std::lround(rec.ex_y * 4.0f))));
        uint32_t cpack =
            (static_cast<uint32_t>(std::lround(rec.r * 255.0f)) & 0xFFU) |
            ((static_cast<uint32_t>(std::lround(rec.g * 255.0f)) & 0xFFU) << 8) |
            ((static_cast<uint32_t>(std::lround(rec.b * 255.0f)) & 0xFFU) << 16) |
            ((static_cast<uint32_t>(std::lround(rec.a * 255.0f)) & 0xFFU) << 24);
        h = fnv1a_mix_u32(h, cpack);
    }

    if (out_batch_count) *out_batch_count = batch_count;
    if (out_culled_count) *out_culled_count = culled;
    if (out_unloaded_count) *out_unloaded_count = unloaded_cnt;
    if (out_frame_hash) *out_frame_hash = h;
    return inst_count;
}

double sb_apply_easing_test(int32_t easing_id, double t) {
    uint8_t e = static_cast<uint8_t>(std::max<int32_t>(0, std::min<int32_t>(34, easing_id)));
    return apply_easing(e, t);
}

}  // extern "C"
