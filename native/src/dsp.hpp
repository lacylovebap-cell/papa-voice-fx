// 怕怕調音台 - C++ 聲音處理核心（由 dsp.py 移植）
// 所有「每一段」的行為都改成以時間換算，區塊大小改變時手感一致。
#pragma once
#include <algorithm>
#include <cmath>
#include <cstring>
#include <vector>
#include <string>
#if defined(__SSE__) || defined(_M_X64) || defined(_M_AMD64) || (defined(_M_IX86_FP) && _M_IX86_FP >= 1)
#include <xmmintrin.h>
#define PAPA_HAS_SSE 1
#endif

namespace papa {

// 極小的數字（denormal）會讓 CPU 慢 10 倍以上：混響尾巴、濾波器在「完全安靜」幾十秒後就會掉進這個範圍，
// 處理一下子變很吃電腦 → 來不及 → 啵。每個聲音回呼開頭把它們直接當 0（-6000 dB 以下，聽不到，不改變聲音）。
static inline void no_denormals() {
#ifdef PAPA_HAS_SSE
    _mm_setcsr(_mm_getcsr() | 0x8040);   // FTZ（結果太小＝0）＋ DAZ（輸入太小＝0）
#endif
}

static const double PI = 3.14159265358979323846;
static const double REF_BLOCK = 256.0;   // Python 版的參考區塊大小

// ---------------------------------------------------------------- 濾波器
enum BqKind { BQ_LOWSHELF, BQ_HIGHSHELF, BQ_PEAKING, BQ_HP, BQ_LP };

struct Biquad {
    BqKind kind = BQ_PEAKING;
    double f0 = 1000, sr = 48000, q = 0.707, gain = 0;
    double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0;
    double z1 = 0, z2 = 0;
    bool bypass = false;

    Biquad() {}
    Biquad(BqKind k, double f, double s, double g = 0.0, double qq = 0.707) : kind(k), f0(f), sr(s), q(qq) { set_gain(g); }

    void set_gain(double g) {
        gain = g;
        bypass = (kind == BQ_LOWSHELF || kind == BQ_HIGHSHELF || kind == BQ_PEAKING) && std::fabs(g) < 0.05;
        double A = std::pow(10.0, g / 40.0);
        double w0 = 2 * PI * f0 / sr, cw = std::cos(w0), sw = std::sin(w0);
        double alpha = sw / (2 * q);
        double B0, B1, B2, A0, A1, A2;
        if (kind == BQ_LOWSHELF) {
            double sA = std::sqrt(A);
            B0 = A * ((A + 1) - (A - 1) * cw + 2 * sA * alpha);
            B1 = 2 * A * ((A - 1) - (A + 1) * cw);
            B2 = A * ((A + 1) - (A - 1) * cw - 2 * sA * alpha);
            A0 = (A + 1) + (A - 1) * cw + 2 * sA * alpha;
            A1 = -2 * ((A - 1) + (A + 1) * cw);
            A2 = (A + 1) + (A - 1) * cw - 2 * sA * alpha;
        } else if (kind == BQ_HIGHSHELF) {
            double sA = std::sqrt(A);
            B0 = A * ((A + 1) + (A - 1) * cw + 2 * sA * alpha);
            B1 = -2 * A * ((A - 1) + (A + 1) * cw);
            B2 = A * ((A + 1) + (A - 1) * cw - 2 * sA * alpha);
            A0 = (A + 1) - (A - 1) * cw + 2 * sA * alpha;
            A1 = 2 * ((A - 1) - (A + 1) * cw);
            A2 = (A + 1) - (A - 1) * cw - 2 * sA * alpha;
        } else if (kind == BQ_PEAKING) {
            B0 = 1 + alpha * A; B1 = -2 * cw; B2 = 1 - alpha * A;
            A0 = 1 + alpha / A; A1 = -2 * cw; A2 = 1 - alpha / A;
        } else if (kind == BQ_HP) {
            B0 = (1 + cw) / 2; B1 = -(1 + cw); B2 = (1 + cw) / 2;
            A0 = 1 + alpha; A1 = -2 * cw; A2 = 1 - alpha;
        } else {
            B0 = (1 - cw) / 2; B1 = 1 - cw; B2 = (1 - cw) / 2;
            A0 = 1 + alpha; A1 = -2 * cw; A2 = 1 - alpha;
        }
        b0 = B0 / A0; b1 = B1 / A0; b2 = B2 / A0; a1 = A1 / A0; a2 = A2 / A0;
    }
    void reset() { z1 = z2 = 0; }
    inline double tick(double x) {
        double y = b0 * x + z1;
        z1 = b1 * x - a1 * y + z2;
        z2 = b2 * x - a2 * y;
        return y;
    }
    void run(double* x, int n) {
        if (bypass) return;
        for (int i = 0; i < n; i++) x[i] = tick(x[i]);
    }
    // 換頻率但留著目前的狀態（重新建一個會從 0 開始，會「啵」一下）
    void retune(double f, double g, double qq) { f0 = f; q = qq; set_gain(g); }
};

// ---------------------------------------------------------------- 換設定時慢慢換過去（邊唱邊切效果、一鍵不會「啵」）
// 線性走到新的值，走完剛好等於目標：沒有在換的時候，聲音跟直接設定一模一樣。
static const double GLIDE_S = 0.015;
struct Glide {
    double v = 0, to = 0, st = 0; int left = 0;
    void set(double x, int len, bool now) {
        if (now) { v = to = x; left = 0; return; }
        if (x == to) return;
        to = x; left = std::max(1, len); st = (to - v) / left;
    }
    bool moving() const { return left > 0; }
    inline double tick() { if (left > 0) v = --left ? v + st : to; return v; }
};
struct GlideEq {
    static const int STEP = 16;
    Biquad b; double to = 0, st = 0; int left = 0;
    bool nxt = false; double nf = 0, nq = 0, ng = 0;       // 要換到別的頻率：先轉平、換過去、再轉起來
    GlideEq& operator=(const Biquad& x) { b = x; to = x.gain; left = 0; nxt = false; return *this; }
    int steps() const { return std::max(1, (int)(GLIDE_S * b.sr / STEP)); }
    void gain(double g, bool now) {
        if (now) { b.set_gain(g); to = g; left = 0; return; }
        if (g == to) return;
        to = g; left = steps(); st = (to - b.gain) / left;
    }
    void band(double f, double g, double q, bool now) {    // f＝0：這一格不用（轉平）
        nxt = false;
        if (f <= 0) { gain(0, now); return; }
        if (now) { b = Biquad(b.kind, f, b.sr, g, q); to = g; left = 0; return; }
        if (f == b.f0 && q == b.q) { gain(g, false); return; }
        if (b.bypass && left == 0) { b = Biquad(b.kind, f, b.sr, 0, q); to = 0; gain(g, false); return; }
        gain(0, false); nxt = true; nf = f; nq = q; ng = g;
    }
    void run(double* y, int n) {
        if (left == 0 && !nxt) { b.run(y, n); return; }
        for (int i = 0; i < n; i += STEP) {
            if (left > 0) { left--; b.set_gain(left ? b.gain + st : to); if (b.bypass) b.reset(); }
            if (left == 0 && nxt) { nxt = false; b = Biquad(b.kind, nf, b.sr, 0, nq); to = 0; gain(ng, false); }
            b.run(y + i, std::min((int)STEP, n - i));
        }
    }
};

}  // namespace papa
#include "polish.hpp"
#include "keyfind.hpp"
namespace papa {

// ---------------------------------------------------------------- 判斷調
static const int SCALE_MAJOR[7] = {0, 2, 4, 5, 7, 9, 11};
static const int SCALE_MINOR[7] = {0, 2, 3, 5, 7, 8, 10};
static const int SCALE_PENT[5] = {0, 2, 4, 7, 9};
static const int SCALE_BLUES[6] = {0, 3, 5, 6, 7, 10};
static const double MAJ_PROFILE[12] = {6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88};

struct KeyTracker {
    double h[12] = {0};
    double half_life = 20.0;
    int key = -1;
    double sung = 0;
    void add(double midi, double dt) {
        double d = std::pow(0.5, dt / half_life);
        for (double& v : h) v *= d;
        int k = ((int)std::lround(midi) % 12 + 12) % 12;
        h[k] += dt;
        sung += dt;
    }
    static double corr(const double* x, const double* y) {
        double mx = 0, my = 0;
        for (int i = 0; i < 12; i++) { mx += x[i]; my += y[i]; }
        mx /= 12; my /= 12;
        double sxy = 0, sxx = 0, syy = 0;
        for (int i = 0; i < 12; i++) {
            double a = x[i] - mx, b = y[i] - my;
            sxy += a * b; sxx += a * a; syy += b * b;
        }
        return (sxx > 0 && syy > 0) ? sxy / std::sqrt(sxx * syy) : 0.0;
    }
    int update() {
        double s = 0;
        for (double v : h) s += v;
        if (sung < 2.0 || s <= 0) return key;
        double x[12], prof[12], sc[12];
        for (int i = 0; i < 12; i++) x[i] = h[i] / s;
        for (int k = 0; k < 12; k++) {
            for (int i = 0; i < 12; i++) prof[(i + k) % 12] = MAJ_PROFILE[i];
            sc[k] = corr(x, prof);
        }
        int best = 0;
        for (int k = 1; k < 12; k++) if (sc[k] > sc[best]) best = k;
        if (key < 0 || sc[best] > sc[key] + 0.05) key = best;
        return key;
    }
};

// ---------------------------------------------------------------- 電音／變調
enum Mode { M_OFF = 0, M_SCALE = 1, M_CHROM = 2, M_ROBOT = 3, M_NATURAL = 4, M_ELECTRO = 5 };

struct TunerParams {
    int mode = M_OFF;
    int key = 0;
    int scale = 0;          // 0 major 1 minor 2 pent 3 blues
    double strength = 1.0, speed = 0.0, shift = 0.0;
    double robot = 57, card_shift = 0.0;
    double flex = 0.0, humanize = 0.0, sticky = 0.7;
    double tol = 0.0;       // 自然修音：容許誤差（半音）。已經夠準的就不修，聽起來不會被「拉平」
    double predict = 2.0;   // 以「參考區塊（256）」為單位
    double vibrato = 0.0;   // 自然顫音（dB）
};

struct Tuner {
    static const int DEC = 4, R = 512, H = 256, CORR_LEN = 384, SEARCH = 480, L = 16384;
    // 變調：單一讀取頭＋接合時短交叉淡化（見 dsp.py Tuner 說明）
    static constexpr double DMIN = 3.0;
    static const int JFLOOR = 96;
    static const int SHIFT_LAT = 120;   // 變調平均延遲估計（樣本）
    static const int LOOKAHEAD = 0;     // 不額外等待（任何功能都不能增加延遲）
    double sr, srD;
    int W;
    TunerParams p;
    bool allowed[12];
    // 音高偵測
    double dbuf[R];
    int tau_max, tau_min;
    double acc = 0; int accN = 0;
    std::vector<double> dtmp, cm;
    // 狀態
    double cur = 0, raw_prev = 0, wet = 0, det = 0, target = 0, f = 0;
    bool voiced = false;
    double unv_t = 1.0;           // 連續沒偵測到音高的時間（秒）
    bool has_held = false; double held = 0;
    KeyTracker keyt;
    int key_bgm = -1, mask_bgm = 0;   // 引擎聽伴奏判斷出來的調（-1＝還不知道）、哪些音准（0＝就用那個大調的七個音）
    int the_key() const { return key_bgm >= 0 ? key_bgm : keyt.key; }     // 有伴奏就聽伴奏的（準很多），沒有才聽歌聲
    double key_timer = 0;
    double dsm = 0, rfast = 0, moving = 0;      // 抹平後的音高、很快的平均、是不是正在滑音（0～1）
    double vc = 0, vt = 0;        // 顫音中心（約 0.25 秒）、自然顫音額外加的量
    double hold_t = 0; bool has_prev_target = false; double prev_target = 0;
    // 變調延遲線
    std::vector<double> hist;
    int w = 0;
    int X = 360;                 // 交叉淡化長度
    double da = DMIN + JFLOOR;   // 目前讀取頭延遲
    double db = 0;               // 淡入中的新讀取頭延遲
    bool fading = false;
    int prog = 0;
    double xk = 1.0;
    long splices = 0;
    std::vector<double> cbuf;

    Tuner(double sr_ = 48000, double window_ms = 21.0) : sr(sr_), srD(sr_ / DEC) {
        set_window(window_ms);
        cbuf.assign(SEARCH + 1, 0.0);
        std::memset(dbuf, 0, sizeof(dbuf));
        tau_max = std::min(R - H - 1, (int)(srD / 70));
        tau_min = std::max(2, (int)(srD / 900));
        dtmp.assign(tau_max + 2, 0.0);
        cm.assign(tau_max + 2, 1.0);
        hist.assign(L, 0.0);
        update_scale();
    }
    void set_window(double ms) {
        W = (int)(sr * ms / 1000);
        X = std::max(192, W / 2);
        da = DMIN + JFLOOR; fading = false; prog = 0; xk = 1.0;
    }
    int jmin(double r) const { return (int)std::max((double)JFLOOR, std::ceil(2.0 * X * std::fabs(r - 1))); }

    void update_scale() {
        const int* iv = SCALE_MAJOR; int n = 7;
        if (p.scale == 1) { iv = SCALE_MINOR; n = 7; }
        else if (p.scale == 2) { iv = SCALE_PENT; n = 5; }
        else if (p.scale == 3) { iv = SCALE_BLUES; n = 6; }
        for (int i = 0; i < 12; i++) allowed[i] = false;
        for (int i = 0; i < n; i++) allowed[(iv[i] + p.key) % 12] = true;
    }

    double held_amt() const { return std::min(1.0, std::max(0.0, (hold_t - 0.15) / 0.30)); }      // 這個音撐了多久：0＝剛開始、1＝0.45 秒以上

    // 黏住上一個音（不會在兩個音中間跳來跳去）。但不能一直黏著：滑上去經過隔壁音時黏住，之後唱的明明是上面那個音，
    // 卻一直被往下拉（只差半音的兩個音最明顯）→ 已經比較靠近別的音超過 STICK_T 秒就放手
    static constexpr double STICK_T = 0.13;
    double alt_t = 0;
    double sticky_note(double t, double x, double dt) {
        if (has_held && t != held) {
            alt_t += dt;
            const double lim = p.sticky - std::max(0.0, p.sticky - 0.5) * std::min(1.0, alt_t / STICK_T);
            if (std::fabs(x - held) < lim) return held;
        }
        held = t; has_held = true; alt_t = 0;
        return t;
    }

    static int pmod(int a, int m) { return ((a % m) + m) % m; }

    double quantize(double d) {
        int m = p.mode;
        if (m == M_NATURAL || m == M_ELECTRO) {
            int k = the_key();
            if (k < 0) return (double)std::lround(d);
            bool al[12] = {false};
            for (int i = 0; i < 7; i++) al[(SCALE_MAJOR[i] + k) % 12] = true;
            if (key_bgm >= 0) for (int i = 0; i < 12; i++) if (mask_bgm >> i & 1) al[i] = true;
            int c0 = (int)std::lround(d), best = c0; double bd = 1e9;
            for (int c = c0 - 6; c <= c0 + 6; c++)
                if (al[pmod(c, 12)] && std::fabs(c - d) < bd) { bd = std::fabs(c - d); best = c; }
            return best;
        }
        if (m == M_CHROM) return (double)std::lround(d);
        if (m == M_ROBOT) return p.robot + 12 * std::round((d - p.robot) / 12);
        int c0 = (int)std::lround(d), best = c0; double bd = 1e9;
        for (int c = c0 - 6; c <= c0 + 6; c++)
            if (allowed[pmod(c, 12)] && std::fabs(c - d) < bd) { bd = std::fabs(c - d); best = c; }
        return best;
    }

    double detect() {
        const int tm = tau_max;
        const double* seg = dbuf + (R - (H + tm + 1));
        double e = 0;
        for (int j = 0; j < H; j++) { double v = seg[tm + 1 + j]; e += v * v; }
        if (std::sqrt(e / H) < 0.008) return 0.0;
        // 差分函數 d(tau) = sum (a[j] - seg[j+tau])^2，a = seg[0..H)
        double run = 0;
        cm[0] = 1;
        for (int tau = 1; tau <= tm; tau++) {
            double s = 0;
            for (int j = 0; j < H; j++) { double df = seg[j] - seg[j + tau]; s += df * df; }
            dtmp[tau] = s;
            run += s;
            cm[tau] = run > 0 ? s * tau / run : 1.0;
        }
        int t = -1;
        for (int k = tau_min; k < tm; k++) if (cm[k] < 0.15) { t = k; break; }
        if (t < 0) return 0.0;
        while (t + 1 < tm && cm[t + 1] < cm[t]) t++;
        double tr = t;
        if (t > 1 && t < tm) {
            double a0 = cm[t - 1], b0 = cm[t], c0 = cm[t + 1];
            double den = a0 - 2 * b0 + c0;
            if (std::fabs(den) > 1e-9) tr = t + (a0 - c0) / (2 * den);
        }
        double ff = srD / tr;
        return (ff >= 70 && ff <= 900) ? ff : 0.0;
    }

    inline double hread(double delay) const {
        double pos = (double)w - delay;
        double fl = std::floor(pos);
        long i1 = (long)fl;
        double t = pos - fl;
        auto at = [&](long i) { return hist[(size_t)(((i % L) + L) % L)]; };
        double y0 = at(i1 - 1), y1 = at(i1), y2 = at(i1 + 1), y3 = at(i1 + 2);
        double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
        return ((c3 * t + c2) * t + c1) * t + y1;
    }
    inline double hat(long i) const { return hist[(size_t)(((i % L) + L) % L)]; }

    // 接合：讀取頭往回（升調）或往前（降調）跳整數個週期，找波形最像的位置
    void splice(double r) {
        const int Lc = CORR_LEN, S = SEARCH;
        const int J0 = jmin(r);
        long src = (long)std::floor((double)w - da);
        double eref = 0;
        for (int j = 0; j < Lc; j++) { double v = hat(src - Lc + j); eref += v * v; }
        double nref = std::sqrt(eref) + 1e-9;
        // 候選段 J：升調 [src-J-Lc, src-J)；降調 [src+J-Lc, src+J)
        long st = (r > 1) ? src - J0 - Lc : src + J0 - Lc;
        int dir = (r > 1) ? -1 : 1;
        double esum = 0;
        for (int j = 0; j < Lc; j++) { double v = hat(st + j); esum += v * v; }
        double cm = -1e18;
        for (int k = 0; k <= S; k++) {
            long b0 = st + (long)dir * k;
            if (k > 0) {
                if (dir < 0) { double add = hat(b0), rem = hat(b0 + Lc); esum += add * add - rem * rem; }
                else { double add = hat(b0 + Lc - 1), rem = hat(b0 - 1); esum += add * add - rem * rem; }
            }
            double c = 0;
            for (int j = 0; j < Lc; j++) c += hat(src - Lc + j) * hat(b0 + j);
            double v = c / ((std::sqrt(std::max(esum, 0.0) + 1e-12)) * nref);
            cbuf[k] = v;
            if (v > cm) cm = v;
        }
        int j = 0;
        while (j < S && cbuf[j] < cm - 0.03) j++;
        while (j + 1 <= S && cbuf[j + 1] > cbuf[j]) j++;
        int J = J0 + j;
        db = (r > 1) ? da + J : da - J;
        xk = std::min(1.0, std::max(0.0, (cbuf[j] - 0.3) / 0.4));
        prog = 0; fading = true; splices++;
    }

    void process(double* x, int n) {
        const double dt = n / sr;
        const double blocks = n / REF_BLOCK;
        bool active = p.mode != M_OFF;
        // 降取樣餵偵測器
        for (int i = 0; i < n; i++) {
            acc += x[i];
            if (++accN == DEC) {
                std::memmove(dbuf, dbuf + 1, sizeof(double) * (R - 1));
                dbuf[R - 1] = acc / DEC;
                acc = 0; accN = 0;
            }
        }
        double ff = detect();
        f = ff;
        if (ff > 0) {
            double raw = 69 + 12 * std::log2(ff / 440.0);
            double pred = raw;
            if (unv_t <= 0 && std::fabs(raw - raw_prev) < 0.7 * std::max(1.0, blocks)) {
                double slope_per_ref = (raw - raw_prev) / std::max(blocks, 1e-6);
                pred = raw + slope_per_ref * p.predict;
            }
            raw_prev = raw;
            unv_t = 0;
            det = pred;
            keyt.add(raw + p.card_shift, dt);       // 要聽「變聲後」的音高：唱的人是用耳機裡變聲後的聲音去對伴奏的（以前聽原聲，差 1.5 半音，調常常猜錯）
            key_timer += dt;
            if (key_timer >= 40 * REF_BLOCK / sr) { key_timer = 0; keyt.update(); }
            // 自然修音：先把顫音抹平再看「這個音」差多少。剛換到新的音看得快，音撐住之後慢慢看得久（顫音就整個留著）
            double a = 1 - std::exp(-dt / (p.mode == M_NATURAL ? 0.012 + 0.10 * p.speed + (0.05 + 0.07 * p.humanize) * held_amt() : 0.08));
            // 正在滑向下一個音（每秒變化 8～15 半音以上；顫音最快大約 10）：先不要動，等到了新的音再看差多少，
            // 不然會照著「上一個音」去修，把人往反方向推
            if (std::fabs(raw - rfast) > 1.5) rfast = raw;
            const double slope = std::fabs(raw - rfast) / 0.012;
            rfast += (raw - rfast) * (1 - std::exp(-dt / 0.012));
            moving = p.mode == M_NATURAL ? std::min(1.0, std::max(0.0, (slope - 8.0) / 7.0)) : 0.0;
            a = std::max(a, moving);
            dsm = (std::fabs(raw - dsm) > 1.0) ? raw : dsm + (raw - dsm) * a;
            double a2 = 1 - std::exp(-dt / 0.25);
            vc = (std::fabs(raw - vc) > 1.5) ? raw : vc + (raw - vc) * a2;
            double cs = p.card_shift;
            if (p.mode == M_ROBOT) target = quantize(det) + cs;
            else if (p.mode == M_NATURAL) target = sticky_note(quantize(dsm + cs), dsm + cs, dt);
            else target = active ? sticky_note(quantize(det + cs), det + cs, dt) : det + cs;
            voiced = true;
        } else {
            unv_t += dt;
            if (unv_t > 3 * REF_BLOCK / sr) { voiced = false; has_held = false; }
        }

        double want, alpha;
        if (active && voiced) {
            if (has_prev_target && target == prev_target) hold_t += dt; else hold_t = 0;
            prev_target = target; has_prev_target = true;
            double cs = p.card_shift;
            if (p.mode == M_NATURAL) {
                double err = target - (dsm + cs);
                double ae = std::fabs(err);
                // 容許誤差：差比 tol 小很多的幾乎不修、剛好 tol 修一半、差得多的整個修（柔和過渡，不會突然跳）
                double e2 = p.tol > 1e-4 ? err * ae * ae / (ae * ae + p.tol * p.tol) : err;
                want = cs + e2 * p.strength + p.shift;
            }
            else want = cs + (target - (det + cs)) * p.strength + p.shift;
            double wgt = 1.0;
            if (p.flex > 0) {
                double ref = (p.mode == M_NATURAL) ? dsm : det;
                double dev = std::fabs(target - (ref + cs));
                // Flex：離目標多遠以內才修（以前 Flex 30 時差 0.4 半音就完全不修，等於沒作用）。滑音經過中間時還是放過
                double thr = 0.1 + 0.95 * std::pow(std::max(0.0, 1.0 - p.flex), 1.5);      // 0→1.05、20→0.78、30→0.66、60→0.34、100→0.1（半音）
                wgt = std::min(1.0, std::max(0.0, (thr + 0.15 - dev) / 0.30));
                want = cs + p.shift + (want - cs - p.shift) * wgt;
            }
            // 自然顫音（dB）：放大／縮小本身的顫音；直接作用，不經過修正速度的平滑
            vt = 0;
            if (std::fabs(p.vibrato) > 0.01 && p.mode != M_ROBOT) {
                double v0 = (std::pow(10.0, p.vibrato / 20) - 1) * std::min(1.5, std::max(-1.5, det - vc));
                vt = (p.mode == M_NATURAL) ? v0 : v0 * (1 - p.strength * wgt);
            }
            // Humanize：音撐住之後才放慢。自然修音：先在 0.15 秒內把音帶到位，之後才放慢（以前一開始就慢，還沒修到音就換了）
            double tau = p.mode == M_NATURAL ? p.speed * 0.2 + (0.06 + 0.24 * p.humanize) * held_amt()
                                             : p.speed * 0.4 + p.humanize * 0.3 * std::min(1.0, hold_t / 0.35);
            alpha = tau > 0.0005 ? 1 - std::exp(-n / (sr * tau)) : 1.0;
            alpha *= 1 - moving;
        } else {
            want = p.shift + p.card_shift;
            alpha = 1 - std::pow(1 - 0.15, blocks);
            vt = 0;
        }
        if (!voiced) { has_prev_target = false; hold_t = 0; }
        if (voiced && unv_t > 0) want = cur;
        cur += (want - cur) * alpha;

        double wet_t = (active || std::fabs(p.shift + p.card_shift) > 0.001) ? 1.0 : 0.0;
        if (wet < 0.0005 && wet_t == 0.0) {
            for (int i = 0; i < n; i++) { hist[w] = x[i]; w = (w + 1) % L; }
            wet = 0;
            return;
        }
        double r = std::pow(2.0, (cur + vt) / 12.0);
        double dr = r - 1.0;
        bool flat_mode = p.mode != M_OFF && p.mode != M_NATURAL;
        const double D0 = DMIN + (flat_mode ? LOOKAHEAD : 0);   // 讀取頭工作範圍下緣
        for (int i = 0; i < n; i++) {
            double xi = x[i];
            hist[w] = xi;
            w = (w + 1) % L;
            wet = wet_t + (wet - wet_t) * 0.997;
            if (!fading) {
                bool trig = false;
                if (dr > 1e-9) trig = da <= D0 + X * dr;
                else if (dr < -1e-9) trig = da >= D0 + jmin(r) + SEARCH + 2;
                if (trig) splice(r);
            }
            double s;
            if (fading) {
                double t = (prog + 0.5) / X;
                double eg = 0.5 - 0.5 * std::cos(PI * t);
                double gin = xk * eg + (1 - xk) * std::sin(0.5 * PI * t);
                double gout = xk * (1 - eg) + (1 - xk) * std::cos(0.5 * PI * t);
                s = gout * hread(da) + gin * hread(db);
                prog++;
                da = std::max(DMIN, da - dr);
                db = std::max(DMIN, db - dr);
                if (prog >= X) { da = db; fading = false; }
            } else {
                s = hread(da);
                da = std::max(DMIN, da - dr);
            }
            x[i] = xi * (1 - wet) + s * wet;
        }
    }
};

// ---------------------------------------------------------------- 壓縮
struct Compressor {
    double gain_db = 0, amount = 0.4, mk0 = -1;
    void process(double* x, int n) {
        double c = amount;
        double blocks = n / REF_BLOCK;
        if (c <= 0.001 && std::fabs(gain_db) < 0.01 && (mk0 < 0 || mk0 == 1.0)) { gain_db = 0; mk0 = 1.0; return; }
        double e = 0;
        for (int i = 0; i < n; i++) e += x[i] * x[i];
        double level = 20 * std::log10(std::max(std::sqrt(e / n), 1e-5));
        double thr = -6 - 30 * c, ratio = 1 + 7 * c;
        double tgt = c > 0.001 ? std::min(0.0, (thr - level) * (1 - 1 / ratio)) : 0.0;
        double coef = tgt < gain_db ? 1 - std::pow(0.4, blocks) : 1 - std::pow(0.92, blocks);
        double nw = gain_db + (tgt - gain_db) * coef;
        if (c <= 0.001) nw = gain_db * std::pow(0.83, blocks);
        double mk = c <= 0.001 ? 1.0 : 1.0 + 0.4 * c;
        if (mk0 < 0) mk0 = mk;
        for (int i = 0; i < n; i++) {
            double gdb = gain_db + (nw - gain_db) * i / n;
            x[i] *= std::pow(10.0, gdb / 20) * (mk0 == mk ? mk : mk0 + (mk - mk0) * (i + 1) / n);
        }
        mk0 = mk;
        gain_db = nw;
    }
};

// ---------------------------------------------------------------- 混響
// 類型：(延遲倍率, 殘響長度, 明亮度, 預延遲 ms, 立體寬度, 低頻清除 Hz)，順序與 dsp.py REVERB_TYPES 相同
struct ReverbType { double scale, size, bright, pre, width, lowcut; };
static const int REVERB_NTYPES = 7;
static const int RT_ECHO = 7;
static const ReverbType REVERB_TYPES[REVERB_NTYPES] = {
    {1.00, 0.62, 1.00, 0.0, 1.0, 0.0},     // 經典
    {0.55, 0.45, 0.60, 4.0, 0.7, 150.0},   // 房間
    {0.80, 0.60, 0.85, 12.0, 1.0, 200.0},  // 人聲板
    {1.25, 0.75, 0.55, 25.0, 1.0, 120.0},  // 大廳
    {1.55, 0.90, 0.45, 45.0, 1.0, 100.0},  // 教堂
    {0.85, 0.72, 0.30, 25.0, 1.0, 0.0},    // CD 絲滑板式（Valhalla Smooth Plate／1970s 風格）
    {1.00, 0.40, 0.50, 40.0, 0.5, 200.0},  // 回音：長度＝重複幾次、預延遲×5＝隔多久（40＝200 ms）、寬度＝左右跳
};
static const int REVERB_LAYERS = 3;

// Freeverb 式混響核心（記憶體一開始就配好，換類型不會在聲音執行緒裡配置記憶體）
struct ReverbCore {
    static const int CMAX = 3200, AMAX = 1400;
    double sr = 48000; int spread = 0;
    std::vector<double> cb[8], ab[4];
    int lc[8] = {0}, la[4] = {0}, ic[8] = {0}, ia[4] = {0};
    double fl[8] = {0};
    double g = 0.82, damp = 0.0;
    void init(double s, double scale, int spr) {
        sr = s; spread = spr;
        for (auto& v : cb) v.assign(CMAX, 0.0);
        for (auto& v : ab) v.assign(AMAX, 0.0);
        set_scale(scale);
    }
    void clear() {
        for (int k = 0; k < 8; k++) { fl[k] = 0; std::fill(cb[k].begin(), cb[k].end(), 0.0); }
        for (int k = 0; k < 4; k++) std::fill(ab[k].begin(), ab[k].end(), 0.0);
    }
    void set_scale(double scale) {
        static const int COMB[8] = {1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617};
        static const int ALLP[4] = {347, 441, 556, 701};
        double s = sr / 44100.0 * scale;
        int sp = (int)(spread * sr / 44100.0);
        for (int k = 0; k < 8; k++) { lc[k] = std::min(CMAX, (int)(COMB[k] * s) + sp); ic[k] = 0; fl[k] = 0; std::fill(cb[k].begin(), cb[k].end(), 0.0); }
        for (int k = 0; k < 4; k++) { la[k] = std::min(AMAX, (int)(ALLP[k] * s) + sp); ia[k] = 0; std::fill(ab[k].begin(), ab[k].end(), 0.0); }
    }
    inline double tick(double x) {
        double accv = 0;
        for (int k = 0; k < 8; k++) {
            double& slot = cb[k][ic[k]];
            fl[k] = slot * (1 - damp) + fl[k] * damp;
            double y = x + g * fl[k];
            slot = y;
            if (++ic[k] >= lc[k]) ic[k] = 0;
            accv += y;
        }
        double y = accv * 0.1;
        for (int k = 0; k < 4; k++) {
            double& slot = ab[k][ia[k]];
            double wh = slot;
            double ww = y + 0.5 * wh;
            y = -0.5 * ww + wh;
            slot = ww;
            if (++ia[k] >= la[k]) ia[k] = 0;
        }
        return y;
    }
};

// 一層混響（混音台上的一條 FX 通道）
struct ReverbLayer {
    double sr = 48000;
    ReverbCore L, R;
    int type = 0;
    double mix = 0, size = 0.6, bright = 1.0, pre_ms = 0, width = 1.0, lowcut = 0;
    std::vector<double> pbuf;
    int pw = 0, pre = 0;
    Biquad hp; bool hp_on = false; double hp_f = -1;
    Biquad lpL, lpR; bool lp_on = false; double lp_f = -1;   // 高頻柔化
    Echo echo;                                               // 「回音」用
    int pre0 = 0; Glide pf, wg;                              // 預延遲、寬度換掉時慢慢換
    bool ran = false, dirt = false;                          // 處理過聲音了沒、裡面有沒有殘留
    void wipe() {                                            // 清乾淨（不然下次打開會聽到很久以前的尾巴）
        if (!dirt) return;
        L.clear(); R.clear(); std::fill(pbuf.begin(), pbuf.end(), 0.0); echo.clear();
        hp.reset(); lpL.reset(); lpR.reset(); dirt = false;
    }
    void init(double s) {
        sr = s;
        L.init(s, 1.0, 0); R.init(s, 1.0, 23);
        pbuf.assign((size_t)(s * 0.12), 0.0);
        echo.init(s); echo.clear();
    }
    void set_type(int t) {
        t = std::max(0, std::min(REVERB_NTYPES, t));
        if (t == type) return;
        type = t;
        if (type > 0) {
            L.set_scale(REVERB_TYPES[type - 1].scale); R.set_scale(REVERB_TYPES[type - 1].scale);
            std::fill(pbuf.begin(), pbuf.end(), 0.0);
            echo.clear();
        }
    }
    void update() {
        auto cl = [](double v) { return std::min(1.0, std::max(0.0, v)); };
        for (ReverbCore* c : {&L, &R}) { c->g = 0.75 + 0.22 * cl(size); c->damp = (1.0 - cl(bright)) * 0.7; }
        const int np = (int)(std::min(100.0, std::max(0.0, pre_ms)) * sr / 1000), gl = (int)(GLIDE_S * sr);
        if (np != pre) { pre0 = pre; pre = np; pf.set(ran ? 0.0 : 1.0, 1, true); pf.set(1.0, gl, false); }
        wg.set(cl(width), gl, !ran);
        double f = std::min(800.0, std::max(0.0, lowcut));
        if (f != hp_f) {
            hp_f = f;
            const bool was = hp_on;
            hp_on = f >= 20;
            if (hp_on && was) hp.retune(f, 0, 0.707);
            else if (hp_on) hp = Biquad(BQ_HP, f, sr, 0, 0.707);
        }
        double b = cl(bright);
        double fl = 3000.0 + 15000.0 * b * b;
        if (fl != lp_f) {
            lp_f = fl;
            const bool was = lp_on;
            lp_on = fl < 17500;
            if (lp_on && was) { lpL.retune(fl, 0, 0.707); lpR.retune(fl, 0, 0.707); }
            else if (lp_on) { lpL = Biquad(BQ_LP, fl, sr, 0, 0.707); lpR = Biquad(BQ_LP, fl, sr, 0, 0.707); }
        }
    }
    bool active() const { return type > 0 && mix > 0.001; }
    inline void tick(double y, double& m, double& sd) {
        ran = dirt = true;
        const double wd = wg.tick();
        double x = hp_on ? hp.tick(y) : y;
        if (type == RT_ECHO) {
            const double b = std::min(1.0, std::max(0.0, bright));
            double em, es;
            echo.tick(x, pre_ms * 5.0, 0.78 * std::min(1.0, std::max(0.0, size)), 0.12 + 0.80 * b * b, em, es);
            const double k = mix * 1.1;
            m = em * k; sd = es * k * wd;
            return;
        }
        int P = (int)pbuf.size();
        pbuf[pw] = x;
        double xin = pbuf[(pw - pre + P) % P];
        if (pf.moving()) { const double a = pf.tick(); xin = xin * a + pbuf[(pw - pre0 + P) % P] * (1 - a); }
        if (++pw >= P) pw = 0;
        double l = L.tick(xin), r = R.tick(xin);
        if (lp_on) { l = lpL.tick(l); r = lpR.tick(r); }
        double k = mix * 1.6 * std::sqrt(2.0);
        m = (l + r) * 0.5 * k;
        sd = (l - r) * 0.5 * k * wd;
    }
};

// 一條混響通道。換成別種混響時：舊的不再收聲音、尾巴自己響完，新的同時從頭開始 → 不會「啵」，也不會突然斷掉
struct ReverbSlot {
    int type = 0; double mix = 0, size = 0.6, bright = 1.0, pre_ms = 0, width = 1.0, lowcut = 0;      // 想要的設定
    ReverbLayer lay[2];
    Glide send[2], wet[2];
    int cur = 0; long tail = 0; double sr = 48000; bool dirty = true, ran = false;
    void init(double s) { sr = s; for (auto& l : lay) l.init(s); send[0].set(1, 1, true); }
    void set_type(int t) { type = std::max(0, std::min(REVERB_NTYPES, t)); }
    void update() { dirty = true; }
    void put(ReverbLayer& l) { l.set_type(type); l.size = size; l.bright = bright; l.pre_ms = pre_ms; l.width = width; l.lowcut = lowcut; l.update(); }
    void sync() {                                        // 每一塊聲音開始前
        if (tail > 0 && tail <= (long)(0.3 * sr)) wet[1 - cur].set(0, (int)tail, false);
        if (!dirty) return;
        const int gl = (int)(GLIDE_S * sr), o = 1 - cur;
        if (!ran) { put(lay[cur]); wet[cur].set(mix, 1, true); dirty = false; return; }
        if (type == lay[cur].type) { put(lay[cur]); wet[cur].set(mix, gl, false); dirty = false; return; }
        if (tail > 0 && lay[o].type != type) {           // 連續換三種：上上一個的尾巴先收掉（15 ms），再把位子讓出來
            if (wet[o].v > 0) { wet[o].set(0, gl, false); return; }
            tail = 0;
        }
        if (tail <= 0) { lay[o].wipe(); lay[o].ran = false; send[o].set(0, 1, true); wet[o].set(mix, 1, true); }
        put(lay[o]);
        send[o].set(1, gl, false); wet[o].set(mix, gl, false);
        send[cur].set(0, gl, false);
        tail = lay[cur].type > 0 && (wet[cur].v > 0.001 || wet[cur].moving()) ? (long)(5.0 * sr) : 0;
        cur = o; dirty = false;
    }
    bool live(int i) const { return lay[i].type > 0 && (wet[i].v > 0.001 || wet[i].moving()); }
    bool active() const { return live(cur) || tail > 0; }
    inline void tick(double y, double& m, double& sd) {
        ran = true; m = sd = 0;
        if (live(cur)) { lay[cur].mix = wet[cur].tick(); lay[cur].tick(y * send[cur].tick(), m, sd); }
        if (tail > 0) {
            ReverbLayer& l = lay[1 - cur];
            double a, b;
            l.mix = wet[1 - cur].tick(); l.tick(y * send[1 - cur].tick(), a, b);
            m += a; sd += b; tail--;
        }
    }
    void rest() { ran = true; for (int i = 0; i < 2; i++) if (!(i == cur ? live(i) : tail > 0)) lay[i].wipe(); }     // 沒在響的：清乾淨
};

// ---------------------------------------------------------------- 人聲質感（CD 質感）
// 人聲加寬：四個稍微延遲、音高微微飄動的副本，左右分開（像 Doubler 外掛）
struct Doubler {
    double sr; std::vector<double> buf; int L = 1 << 13, w = 0; long long t = 0;
    Doubler(double s = 48000) : sr(s), buf(1 << 13, 0.0) {}
    inline void tick(double y, double thick, double widen, double& m, double& sd) {
        static const double V[4][4] = {{9.4, 0.25, 0.31, -1.0}, {16.0, 0.30, 0.23, 1.0}, {23.7, 0.35, 0.37, -0.8}, {21.0, 0.28, 0.27, 0.8}};
        buf[w] = y;
        double tt = (double)t / sr, mid = 0, side = 0;
        for (int k = 0; k < 4; k++) {
            double d = (V[k][0] + V[k][1] * std::sin(2 * PI * V[k][2] * tt + V[k][0])) * sr / 1000.0;
            double pos = (double)w - d;
            double fl = std::floor(pos); long i0 = (long)fl; double fr = pos - fl;
            double a = buf[(size_t)(((i0 % L) + L) % L)], b = buf[(size_t)((((i0 + 1) % L) + L) % L)];
            double v = a * (1 - fr) + b * fr;
            mid += v; side += v * V[k][3];
        }
        w = (w + 1) % L; t++;
        m = mid * 0.18 * thick; sd = side * 0.18 * widen;
    }
};

// 響度：自動把人聲穩定在好聽的大小，再柔和收頂；沒聲音時不放大底噪
struct Leveler {
    double sr, gdb = 0, nf = -60;   // nf＝目前的底噪大小（自動追蹤）
    Leveler(double s = 48000) : sr(s) {}
    void process(double* y, int n, double amt) {
        if (amt <= 0.001 && std::fabs(gdb) < 0.01) { gdb = 0; return; }
        double e = 0;
        for (int i = 0; i < n; i++) e += y[i] * y[i];
        double lvl = 20 * std::log10(std::sqrt(e / n + 1e-12));
        double target = -20.0 + 4.0 * amt, want, tau;
        // 底噪追蹤：比底噪小就立刻跟下去，比底噪大就每秒慢慢升 3 dB（最多到 -42 dB，所以 -32 dB 以上的歌聲一定會被拉上來）
        if (lvl < nf) nf = lvl; else nf = std::min(-42.0, nf + 3.0 * n / sr);
        // 比底噪大不到 10 dB＝沒出聲：不放大，慢慢回到 0 dB（以前會把雜音越拉越大）
        if (lvl < std::max(-48.0, nf + 10.0) || amt <= 0.001) { want = std::min(0.0, gdb); tau = 0.3; }
        else {
            want = std::max(-9.0, std::min(12.0, target - lvl)) * amt;
            tau = want < gdb ? 0.12 : 0.9;
        }
        double dt = n / sr;
        double nw = gdb + (want - gdb) * (1 - std::exp(-dt / tau));
        if (amt <= 0.001) nw = gdb * std::exp(-dt / 0.025);          // 關掉：很快但平順地放開（以前一塊一塊跳）
        for (int i = 0; i < n; i++) {
            double g = std::pow(10.0, (gdb + (nw - gdb) * (i + 1) / n) / 20);
            double z = y[i] * g, a = std::fabs(z);
            if (a > 0.7) z = (z > 0 ? 1 : -1) * (0.7 + 0.28 * std::tanh((a - 0.7) / 0.28));
            y[i] = z;
        }
        gdb = nw;
    }
};

// ---------------------------------------------------------------- 電音質感（雙重唱＋亮度，不加回音）
struct ElectroLayer {
    double sr;
    std::vector<double> buf;
    int L = 1 << 15, w = 0;
    long long t = 0;
    Biquad air, pres;
    ElectroLayer(double s = 48000) : sr(s), buf(1 << 15, 0.0), air(BQ_HIGHSHELF, 9000, s, 5.0), pres(BQ_PEAKING, 4500, s, 2.5, 0.9) {}
    void start() { std::fill(buf.begin(), buf.end(), 0.0); air.reset(); pres.reset(); }     // 重新打開：不要聽到上次留下來的聲音
    void process(double* y, int n, Glide& am) {
        for (int i = 0; i < n; i++) {
            const double amt = am.tick();
            buf[w] = y[i];
            double tt = (double)(t + i) / sr;
            double dbl = 0;
            const double P[2][4] = {{0.017, 0.0022, 0.37, 0.0}, {0.023, 0.0026, 0.29, 2.1}};
            for (int k = 0; k < 2; k++) {
                double d = (P[k][0] + P[k][1] * std::sin(2 * PI * P[k][2] * tt + P[k][3])) * sr;
                double pos = (double)w - d;
                double fl = std::floor(pos); long i0 = (long)fl; double fr = pos - fl;
                double a = buf[(size_t)(((i0 % L) + L) % L)], b = buf[(size_t)((((i0 + 1) % L) + L) % L)];
                dbl += a * (1 - fr) + b * fr;
            }
            dbl *= 0.5;
            w = (w + 1) % L;
            double wetv = y[i] + amt * 0.55 * dbl;
            double br = pres.tick(air.tick(wetv));
            y[i] = y[i] * (1 - amt) + br * amt;
        }
        t += n;
    }
};

// ---------------------------------------------------------------- 金屬共鳴
struct MetalComb {
    // 共鳴強度與延遲長度逐點平滑（約 8 ms／6 ms），開關或換音時不會「啵」
    double sr; std::vector<double> buf; int L = 4096, w = 0; double D = 200, Dt = 200, g = 0, kg, kd;
    Glide am;
    MetalComb(double s = 48000) : sr(s), buf(4096, 0.0) {
        kg = 1 - std::exp(-1.0 / (0.008 * s)); kd = 1 - std::exp(-1.0 / (0.006 * s));
    }
    void process(double* x, int n, double amt, bool has_midi, double midi) {
        if (amt <= 0.001 && g < 1e-4 && am.v <= 0.001 && !am.moving()) {
            for (int i = 0; i < n; i++) { buf[w] = x[i]; w = (w + 1) % L; }
            g = 0;
            return;
        }
        if (has_midi) {
            double ff = 440.0 * std::pow(2.0, (midi - 69) / 12);
            Dt = std::min((double)(L - 2), std::max(20.0, sr / ff));
        }
        double gt = (has_midi && amt > 0.001) ? (0.35 + 0.35 * amt) : 0.0;
        for (int i = 0; i < n; i++) {
            g += (gt - g) * kg;
            D += (Dt - D) * kd;
            int i0 = (int)D; double fr = D - i0;
            double a = buf[(size_t)(((w - i0) % L + L) % L)], b = buf[(size_t)(((w - i0 - 1) % L + L) % L)];
            double y = x[i] + g * (a * (1 - fr) + b * fr);
            buf[w] = y; w = (w + 1) % L;
            const double a2 = am.tick();
            x[i] = x[i] * (1 - a2) + y * (1 - g) * a2;
        }
    }
};

// ---------------------------------------------------------------- 去齒音
// 齒音壓多少跟著聲音一點一點變（每 8 個取樣算一次、中間補平）。
// 以前是一塊 10 毫秒算一次，高音整塊直接跳 5～12 dB，每個ㄘㄙ的頭尾都會「沙」一下。
struct DeEsser {
    double sr, s = 0, t = 0, gdb = 0, A = 1, c1 = 0, c2 = 0, reduced = 0;
    Biquad hp1, hp2;
    double ks, kt, ka, kr, w0;
    int ph = 0;
    explicit DeEsser(double sr_ = 48000) : sr(sr_), hp1(BQ_HP, 5000, sr_, 0, 0.7), hp2(BQ_HP, 5000, sr_, 0, 0.7) {
        ks = 1 - std::exp(-1 / (0.003 * sr)); kt = 1 - std::exp(-1 / (0.006 * sr));
        ka = 1 - std::exp(-8 / (0.0015 * sr)); kr = 1 - std::exp(-8 / (0.020 * sr));
        w0 = std::tan(PI * 4500.0 / sr);
    }
    void process(double* y, int n, double amt) {
        reduced = 0;
        if (amt <= 0.001 && gdb > -0.01) { gdb = 0; A = 1; c1 = c2 = 0; s = t = 0; return; }      // 沒開：原封不動
        const double thr = -6.0 - 8.0 * amt, K = 1.0 / 0.707;
        double dA = 0;
        for (int i = 0; i < n; i++) {
            const double x = y[i], hb = hp2.tick(hp1.tick(x));
            s += (hb * hb - s) * ks; t += (x * x - t) * kt;
            if (ph == 0) {
                const double rel = 10 * std::log10((s + 1e-13) / (t + 1e-12));
                const double ex = amt > 0.001 && t > 1e-9 ? std::max(0.0, rel - thr) : 0.0;
                const double want = ex > 0 ? -std::min(14.0 * amt + 2.0, ex * (0.6 + 0.4 * amt)) : 0.0;
                gdb += (want - gdb) * (want < gdb ? ka : kr);
                if (gdb > -1e-4) gdb = 0;
                dA = (std::pow(10.0, gdb / 40) - A) / 8;
                reduced = std::max(reduced, -gdb);
            }
            if (++ph == 8) ph = 0;
            A += dA;
            // 高頻搁架（狀態變數濾波器：邊唱邊改也不會有接縫）
            const double g = w0 * std::sqrt(A), a1 = 1 / (1 + g * (g + K)), a2 = g * a1, a3 = g * a2;
            const double v3 = x - c2, v1 = a1 * c1 + a2 * v3, v2 = c2 + a2 * c1 + a3 * v3;
            c1 = 2 * v1 - c1; c2 = 2 * v2 - c2;
            y[i] = A * A * x + K * (1 - A) * A * v1 + (1 - A * A) * v2;
        }
    }
};

// ---------------------------------------------------------------- 限制器（防破音）
// 先看後面 1.3 毫秒：太大聲的地方還沒出去之前，就平滑地把音量降下來，過了再慢慢放回去。左右聲道用同一個音量。
// 以前是一塊 10 毫秒算一次，變大聲時整塊直接跳下去（一次 5～9 dB），總音量開大、講話大聲時每跳一次就「沙」一聲。
struct Limiter {
    static const int LA = 64;                  // 提早看多少（＝多出來的延遲，1.3 毫秒）
    static const int HOLD = 384;               // 壓下來之後先停 8 毫秒再放：不會跟著每一個波上上下下（那樣會變粗）
    static const int W = LA + HOLD, H = LA / 2;
    double ceiling, krel, reduced = 0, e = 1, s1 = H, s2 = H;
    std::vector<double> dl, dr, qv, b1, b2;
    std::vector<long long> qi;
    int qh = 0, qn = 0, p = 0, pb = 0;
    long long t = 0;
    explicit Limiter(double sr = 48000, double c = 0.89, double release = 0.15)
        : ceiling(c), krel(1 - std::exp(-1.0 / (release * sr))), dl(LA, 0.0), dr(LA, 0.0), qv(W + 1), b1(H, 1.0), b2(H, 1.0), qi(W + 1) {}
    void process(double* L, double* R, int n) {
        double lowest = 1;
        for (int i = 0; i < n; i++, t++) {
            const double a = R ? std::max(std::fabs(L[i]), std::fabs(R[i])) : std::fabs(L[i]);
            const double g = a > ceiling ? ceiling / a : 1.0;
            // 最近 W 個裡最小的（單調佇列，每個取樣只動一兩次）
            while (qn > 0 && qv[(size_t)((qh + qn - 1) % (W + 1))] >= g) qn--;
            { const size_t k = (size_t)((qh + qn) % (W + 1)); qv[k] = g; qi[k] = t; qn++; }
            while (qi[(size_t)qh] <= t - W) { qh = (qh + 1) % (W + 1); qn--; }
            const double m = qv[(size_t)qh];
            e = m < e ? m : e + (m - e) * krel;
            if (e > 0.999999) e = 1.0;
            // 兩次平均＝平滑的斜坡，太大聲的那個點出去的時候剛好降到位
            s1 += e - b1[(size_t)pb]; b1[(size_t)pb] = e; const double m1 = s1 / H;
            s2 += m1 - b2[(size_t)pb]; b2[(size_t)pb] = m1; const double gain = std::min(1.0, s2 / H);
            pb = (pb + 1) % H;
            lowest = std::min(lowest, gain);
            const double xl = dl[(size_t)p]; dl[(size_t)p] = L[i]; L[i] = std::max(-1.0, std::min(1.0, xl * gain));
            if (R) { const double xr = dr[(size_t)p]; dr[(size_t)p] = R[i]; R[i] = std::max(-1.0, std::min(1.0, xr * gain)); }
            p = (p + 1) % LA;
        }
        reduced = -20 * std::log10(std::max(lowest, 1e-6));
    }
    void process(double* x, int n) { process(x, nullptr, n); }
};

// ---------------------------------------------------------------- 聲線
struct ColorBand { double f, g, q; };
static const ColorBand COLORS[6][5] = {
    {{0, 0, 1}, {0, 0, 1}, {0, 0, 1}, {0, 0, 1}, {0, 0, 1}},                                   // 0 原本
    {{200, -1.5, 1.0}, {2000, 2.5, 1.8}, {4000, 1.5, 0.8}, {8000, -1.5, 1.0}, {16000, 1.0, 0.3}},  // 1 人聲修飾
    {{200, -3, 1.0}, {2000, 5, 1.8}, {4000, 3, 0.8}, {8000, -3, 1.0}, {16000, 2, 0.3}},            // 2 少女甜嗓
    {{80, 4, 0.7}, {250, 3, 1.2}, {800, -2, 2.0}, {3000, -3, 1.5}, {12000, 2, 0.5}},               // 3 御姐煙嗓
    {{80, -3, 1.2}, {250, -2, 1.0}, {1500, 3, 0.8}, {4000, 4, 1.0}, {10000, 3, 1.2}},              // 4 古風戲腔
    {{300, 6, 0.5}, {1200, -4, 2.0}, {4000, 3, 0.8}, {8000, 6, 1.5}, {12000, 5, 0.3}},             // 5 ASMR
};

// ---------------------------------------------------------------- 去電流聲（低低的「嗡——」）
// 台灣的電是 60 Hz：嗡聲主要在 60、120 Hz。切掉 75 Hz 以下＋在這幾個頻率挖很窄的洞，人聲幾乎不受影響。
struct DeHum {
    Biquad hp1, hp2, pk[2];
    explicit DeHum(double sr = 48000) : hp1(BQ_HP, 75, sr, 0, 0.707), hp2(BQ_HP, 75, sr, 0, 0.707) {
        // 只挖 60、120 Hz（180、240 Hz 會碰到女生的低音，例如 B3≈247 Hz，不挖）
        for (int i = 0; i < 2; i++) pk[i] = Biquad(BQ_PEAKING, 60.0 * (i + 1), sr, -24.0, 40.0);
    }
    void process(double* y, int n, bool on) {
        if (!on) return;
        hp1.run(y, n); hp2.run(y, n);
        for (auto& b : pk) b.run(y, n);
    }
};

// ---------------------------------------------------------------- 降噪（靜音時壓掉細小雜音）
// 向下擴展器：聲音低於門檻時慢慢壓低，一出聲立刻打開；不看未來的聲音，所以不增加延遲。
struct NoiseGate {
    double sr, env = 0, gdb = 0, hold = 0;
    explicit NoiseGate(double s = 48000) : sr(s) {}
    // amt 0～1：0＝不處理；越大門檻越高、壓得越多
    void process(double* y, int n, double amt) {
        if (n <= 0) return;
        double ss = 0;                                   // 用平均音量判斷（細小雜音的尖峰不會讓它打開）
        for (int i = 0; i < n; i++) ss += y[i] * y[i];
        double rms = std::sqrt(ss / n);
        env = std::max(rms, env * std::exp(-n / (sr * 0.05)));
        double tgt = 0;
        if (amt > 0.001) {
            double lvl = 20 * std::log10(env + 1e-9);
            double thr = -78.0 + 33.0 * amt;          // -78 dB ～ -45 dB（平均音量）
            double range = -(10.0 + 30.0 * amt);      // 最多壓 10 ～ 40 dB
            if (lvl >= thr) { hold = 0.15 * sr; tgt = 0; }
            else if (hold > 0) { hold -= n; tgt = 0; }
            else tgt = std::max(range, (lvl - thr) * 4.0);
        } else hold = 0;
        double g0db = gdb;
        if (tgt > gdb) gdb = tgt;                                        // 出聲：立刻打開
        else gdb += (tgt - gdb) * (1 - std::exp(-n / (sr * 0.08)));      // 安靜：慢慢壓下去
        if (g0db > -0.01 && gdb > -0.01) return;
        double g0 = std::pow(10.0, g0db / 20), g1 = std::pow(10.0, gdb / 20);
        for (int i = 0; i < n; i++) y[i] *= g0 + (g1 - g0) * (i + 1) / n;
    }
};

// ---------------------------------------------------------------- 整合
struct FxParams {
    bool phone = false; double phone_dist = 0.25; bool machine = false;
    double eq_lo = 0, eq_mid = 0, eq_hi = 0, comp = 0.4;
    bool card = false; double electro_fx = 0; int color = 0; double deess = 0, metal = 0, robot_fx = 0;
    double loud = 0, clarity = 0, thick = 0, widen = 0;   // 人聲質感（預設關閉）
    double gate = 0;                                      // 降噪（預設關閉）
    bool dehum = false;                                   // 去電流聲
    int tone = 0; double warm = 0;                        // 音色、溫暖（一鍵用）
    double gold[NGOLD] = {0};                             // 黃金 EQ（0～1，順序同 GoldId）
    double silk = 0, bloom = 0;                           // 絲滑、餘韻
};

struct VoiceFx {
    static constexpr double CARD_SHIFT = 1.5;
    double sr;
    Tuner tuner;
    FxParams p;
    Biquad card_eq[2];
    Biquad ph[4];
    Glide ph_g, pd_g, mch_g, rb_g, el_g, th_g, wd_g;
    bool ran = false, el_on = false;
    Biquad mch[6];
    GlideEq eq[3];
    Compressor comp;
    ElectroLayer electro;
    DeEsser deesser;
    MetalComb metal;
    GlideEq color_eq[5];
    int color_cur = -1;
    ReverbSlot layers[REVERB_LAYERS];
    GlideEq clar[3];
    Doubler doubler;
    Leveler leveler;
    NoiseGate gate;
    DeHiss dehiss;
    DeHum dehum;
    Tone tone;
    FormulaComp tcomp;                    // 流行、說唱：照圖上數字的壓縮
    Warm warm;
    Biquad gq_hp; Glide gq_lc; double gq_f = 0;                            // 黃金 EQ：低切
    GlideEq gq[NGOLD];                                                     // 黃金 EQ：其他每一段
    SibDet sib; Grain grain; Near near_; Silk silk; Bloom bloom;
    std::vector<float> side;
    std::vector<float> rv_wet, rv_side;   // 混響的部分（耳機混響用）        // 混響的左右差（只給耳機做立體寬度）
    double ring_ph = 0;
    std::vector<double> t1, t2;

    VoiceFx(double s = 48000, double window_ms = 21.0)
        : sr(s), tuner(s, window_ms), electro(s), deesser(s), metal(s), doubler(s), leveler(s), gate(s), dehiss(s), dehum(s), tone(s), tcomp(s), warm(s),
          gq_hp(BQ_HP, 40, s, 0, 0.707), sib(s), grain(s), near_(s), silk(s), bloom(s) {
        for (int k = 1; k < NGOLD; k++) gq[k] = Biquad(GOLD[k].kind, GOLD[k].f, s, 0.0, GOLD[k].q);
        clar[0] = Biquad(BQ_PEAKING, 250, s, 0.0, 1.0); clar[1] = Biquad(BQ_PEAKING, 5000, s, 0.0, 1.0); clar[2] = Biquad(BQ_HIGHSHELF, 9000, s, 0.0);
        for (auto& L : layers) L.init(s);
        side.assign(8192, 0.f);
        card_eq[0] = Biquad(BQ_LOWSHELF, 350, s, -6.0);
        card_eq[1] = Biquad(BQ_PEAKING, 3200, s, -5.0, 1.4);
        ph[0] = Biquad(BQ_HP, 320, s, 0, 0.9); ph[1] = Biquad(BQ_HP, 320, s, 0, 0.9);
        ph[2] = Biquad(BQ_LP, 3300, s, 0, 0.9); ph[3] = Biquad(BQ_LP, 3300, s, 0, 0.9);
        mch[0] = Biquad(BQ_HP, 450, s, 0, 0.7); mch[1] = Biquad(BQ_HP, 450, s, 0, 0.7);
        mch[2] = Biquad(BQ_LP, 3400, s, 0, 0.7); mch[3] = Biquad(BQ_LP, 3400, s, 0, 0.7);
        mch[4] = Biquad(BQ_PEAKING, 1400, s, 5.0, 1.0); mch[5] = Biquad(BQ_PEAKING, 700, s, -2.0, 1.2);
        for (auto& b : color_eq) b = Biquad(BQ_PEAKING, 1000, s, 0, 1.0);
        eq[0] = Biquad(BQ_LOWSHELF, 150, s, 0); eq[1] = Biquad(BQ_PEAKING, 2200, s, 0, 0.8); eq[2] = Biquad(BQ_HIGHSHELF, 7000, s, 0);
        apply();
    }

    void apply() {
        const bool now = !ran;                     // 還沒開始出聲：直接設定；已經在唱：慢慢換過去
        const int gl = (int)(GLIDE_S * sr);
        tuner.p.card_shift = p.card ? CARD_SHIFT : 0.0;
        if (p.color != color_cur) {
            color_cur = p.color;
            int c = std::max(0, std::min(5, p.color));
            for (int k = 0; k < 5; k++) {
                const ColorBand& b = COLORS[c][k];
                color_eq[k].band(b.f > 0 ? std::min(b.f, sr * 0.45) : 0.0, b.g, b.q, now);
            }
        }
        eq[0].gain(p.eq_lo, now); eq[1].gain(p.eq_mid, now); eq[2].gain(p.eq_hi, now);
        clar[0].gain(-3.0 * p.clarity, now); clar[1].gain(2.5 * p.clarity, now); clar[2].gain(5.0 * p.clarity, now);
        ph_g.set(p.phone ? 1.0 : 0.0, gl, now); pd_g.set(p.phone_dist * 40, gl, now || (ph_g.v <= 0 && !ph_g.moving() && !p.phone)); mch_g.set(p.machine ? 1.0 : 0.0, gl, now);
        rb_g.set(p.robot_fx, gl, now); el_g.set(p.electro_fx, gl, now); metal.am.set(p.metal, gl, now);
        th_g.set(p.thick, gl, now); wd_g.set(p.widen, gl, now);
        tone.want = std::max(0, std::min(NTONES - 1, p.tone));
        comp.amount = TONE_COMP[tone.want].thr < 0 ? 0.0 : p.comp;          // 流行、說唱自己有一套壓縮，不要壓兩次
        const double lc = std::min(1.0, std::max(0.0, p.gold[GQ_LOW]));
        if (lc > 0.004) { gq_f = 40 + (GOLD[GQ_LOW].f - 40) * lc; if (gq_f != gq_hp.f0) gq_hp.retune(gq_f, 0, 0.707); }
        gq_lc.set(lc > 0.004 ? 1.0 : 0.0, gl, now);
        for (int k = 1; k < NGOLD; k++) gq[k].gain(GOLD[k].g * std::min(1.0, std::max(0.0, p.gold[k])), now);
    }

    static inline bool eq_on(const GlideEq& e) { return !e.b.bypass || e.left > 0 || e.nxt; }
    // 黃金 EQ：先減（低切、悶、鼻音、轟頭、盒子音）再加（顆粒、貼耳、甜點、透亮、空氣），最後去髒感、絲滑
    void run_gold(double* y, int n) {
        if (gq_lc.v > 0 || gq_lc.moving()) for (int i = 0; i < n; i++) { const double a = gq_lc.tick(); y[i] += (gq_hp.tick(y[i]) - y[i]) * a; }
        else gq_hp.reset();
        for (int k : {(int)GQ_MUD, (int)GQ_NOSE, (int)GQ_BOOM, (int)GQ_BOX, (int)GQ_GRAIN}) gq[k].run(y, n);
        grain.process(y, n, p.gold[GQ_GRAIN]);
        gq[GQ_NEAR].run(y, n);
        near_.process(y, n, p.gold[GQ_NEAR]);
        gq[GQ_SWEET].run(y, n);
        if (eq_on(gq[GQ_CLEAR]) || eq_on(gq[GQ_AIR])) {                     // 透亮、空氣感：遇到 ㄘ、ㄙ 自動收回來，不會刺
            double* z = t2.data();
            for (int i = 0; i < n; i++) z[i] = y[i];
            gq[GQ_CLEAR].run(z, n); gq[GQ_AIR].run(z, n);
            for (int i = 0; i < n; i++) { const double s = sib.tick(y[i]); y[i] = z[i] + (y[i] - z[i]) * s * 0.9; }
        }
        gq[GQ_DIRT].run(y, n);
        silk.process(y, n, p.silk);
    }

    // 混響參數：rv1_type、rv2_mix …（與 dsp.py 相同）；舊的 verb＝第 1 層「經典」
    bool set_reverb_key(const std::string& k, double v) {
        if (k == "verb") {
            ReverbSlot& L = layers[0];
            L.set_type(1); L.mix = v; L.size = (0.05 + 0.13 * v) / 0.22; L.bright = 1.0; L.pre_ms = 0; L.width = 1.0; L.lowcut = 0;
            L.update();
            return true;
        }
        if (k.size() < 5 || k[0] != 'r' || k[1] != 'v' || k[3] != '_') return false;
        int i = k[2] - '1';
        if (i < 0 || i >= REVERB_LAYERS) return false;
        ReverbSlot& L = layers[i];
        std::string f = k.substr(4);
        if (f == "type") L.set_type((int)v);
        else if (f == "mix") L.mix = v;
        else if (f == "size") L.size = v;
        else if (f == "bright") L.bright = v;
        else if (f == "pre") L.pre_ms = v;
        else if (f == "width") L.width = v;
        else if (f == "lowcut") L.lowcut = v;
        else return false;
        L.update();
        return true;
    }

    // info
    bool info_voiced() const { return tuner.voiced; }

    void process(float* io, int n0) {
        int n = (n0 + 3) / 4 * 4;
        if ((int)t1.size() < n) { t1.resize(n); t2.resize(n); }
        double* y = t1.data();
        ran = true;
        for (auto& L : layers) L.sync();
        for (int i = 0; i < n; i++) y[i] = i < n0 ? io[i] : 0.0;
        dehum.process(y, n0, p.dehum); // 去電流聲：先把 60 Hz 嗡聲濾掉
        gate.process(y, n0, p.gate);   // 降噪：先把靜音時的細小雜音壓掉
        tuner.process(y, n);

        // 電話音
        if (ph_g.v > 0 || ph_g.moving()) {
            for (int i = 0; i < n; i++) {
                const double k = pd_g.tick();
                double v = y[i];
                for (auto& b : ph) v = b.tick(v);
                v = ((1 + k) * v) / (1 + k * std::fabs(v));
                const double r = ph_g.tick();
                y[i] = y[i] * (1 - r) + v * 1.6 * r;
            }
        } else for (auto& b : ph) b.reset();
        // 答錄機
        if (mch_g.v > 0 || mch_g.moving()) {
            for (int i = 0; i < n; i++) {
                double v = y[i];
                for (auto& b : mch) v = b.tick(v);
                const double r = mch_g.tick();
                y[i] = y[i] * (1 - r) + v * 1.8 * r;
            }
        } else for (auto& b : mch) b.reset();
        // 聲卡變音音色
        if (p.card) { card_eq[0].run(y, n); card_eq[1].run(y, n); }
        else { card_eq[0].reset(); card_eq[1].reset(); }
        bool has_t = tuner.voiced && tuner.p.mode != M_OFF;
        // 機器人聲：環形調變（55 Hz）
        if (rb_g.v > 0.001 || rb_g.moving()) {
            const double inc = 2 * PI * 55.0 / sr;
            for (int i = 0; i < n; i++) {
                const double a = 0.7 * rb_g.tick();
                ring_ph += inc;
                if (ring_ph > 2 * PI) ring_ph -= 2 * PI;
                y[i] = y[i] * (1 - a) + y[i] * std::sin(ring_ph) * a * 1.6;
            }
        }
        metal.process(y, n, p.metal, has_t, tuner.target);
        if (el_g.v > 0.001 || el_g.moving()) { if (!el_on) electro.start(); el_on = true; electro.process(y, n, el_g); }
        else el_on = false;
        for (auto& b : color_eq) b.run(y, n);
        for (auto& b : eq) b.run(y, n);
        tone.process(y, n);
        tcomp.process(y, n, TONE_COMP[tone.want], TONE_COMP[tone.want].thr < 0);
        warm.process(y, n, p.warm);
        run_gold(y, n);
        for (auto& b : clar) b.run(y, n);
        dehiss.process(y, n, p.gate);  // 去沙沙：高音調亮之後，把母音、換氣裡很小聲的高音雜聲壓低
        deesser.process(y, n, p.deess);
        comp.process(y, n);
        leveler.process(y, n, p.loud);
        // 人聲加寬／厚度
        if ((int)side.size() < n) side.resize(n);
        std::fill(side.begin(), side.begin() + n, 0.f);
        {
            for (int i = 0; i < n; i++) {
                const double th = th_g.tick(), wd = wd_g.tick();
                double m, sd;
                doubler.tick(y[i], th, wd, m, sd);
                if (th > 0.001 || wd > 0.001) { y[i] += m; side[i] = (float)sd; }
            }
        }
        // 混響：每一層各自加上去（中間＝直播聽得到；兩側＝耳機的立體寬度）
        // rv_wet／rv_side 另外記下混響的部分，讓耳機可以單獨把混響調小（直播不變）
        bool any = false;
        for (auto& L : layers) any = any || L.active();
        if ((int)rv_wet.size() < n) { rv_wet.resize(n); rv_side.resize(n); }
        std::fill(rv_wet.begin(), rv_wet.begin() + n, 0.f);
        std::fill(rv_side.begin(), rv_side.begin() + n, 0.f);
        const bool blm = !bloom.idle(p.bloom);
        if (!blm) bloom.rest();
        if (any) {
            for (int i = 0; i < n; i++) {
                double dry = y[i], m = 0, sd = side[i], rs = 0;
                for (auto& L : layers) {
                    if (!L.active()) continue;
                    double mm, ss;
                    L.tick(dry, mm, ss);
                    m += mm; rs += ss;
                }
                if (blm) { const double g = bloom.tick(dry, p.bloom); m *= g; rs *= g; }
                y[i] = dry + m;
                side[i] = (float)(sd + rs);
                rv_wet[i] = (float)m; rv_side[i] = (float)rs;
            }
        }
        for (auto& L : layers) L.rest();
        for (int i = 0; i < n0; i++) io[i] = (float)std::max(-1.0, std::min(1.0, y[i]));
    }
};

}  // namespace papa
