// 細微的修飾：音色（一鍵用）、公式壓縮、溫暖、回音、黃金 EQ（溫暖顆粒、貼耳…）、絲滑、餘韻
// 由 dsp.hpp 引入。全部是 0 的時候不會碰到聲音（輸出跟以前一模一樣），也都不增加延遲。
#pragma once

namespace papa {

// 平常唱歌的音量：剛開始 1.5 秒很快抓到，之後慢慢追（幾秒），所以一句突然唱大聲不會被當成「平常就這麼大聲」。
// 沒出聲的時候不動，停下來再唱不會亂掉。
struct LevelAvg {
    double db = -26, seen = 0;
    bool feed(double l, double dt) {
        if (l < -55) return false;                                  // 沒在唱
        const bool sing = l > db - 20;
        if (sing) seen += dt;
        db += (l - db) * (1 - std::exp(-dt / (!sing ? 10.0 : seen < 1.5 ? 0.35 : l > db ? 3.0 : 5.0)));
        return sing;
    }
};

// ---------------------------------------------------------------- 音色（一鍵用的整體聲音個性）
struct ToneBand { double f, g, q; int k; };                         // k：0 山峰、1 低音架、2 高音架、3 低切
static const int NTONES = 6, TONE_NB = 5;
static const ToneBand TONES[NTONES][TONE_NB] = {
    {{0, 0, 1, 0}, {0, 0, 1, 0}, {0, 0, 1, 0}, {0, 0, 1, 0}, {0, 0, 1, 0}},                                       // 0 原本
    {{150, 5.0, 0.7, 0}, {320, 2.5, 1.0, 0}, {950, -3.0, 1.3, 0}, {3300, -4.0, 1.1, 0}, {11000, 3.0, 0.6, 0}},    // 1 御姐
    {{230, 3.5, 0.6, 0}, {950, -4.0, 1.0, 0}, {4500, 2.5, 0.9, 0}, {9000, 5.0, 0.9, 0}, {13500, 5.0, 0.5, 0}},    // 2 耳邊
    {{125, 5.0, 0.8, 0}, {270, 3.0, 1.0, 0}, {1000, -2.0, 1.0, 0}, {3600, 1.5, 1.0, 0}, {9000, -3.0, 0.7, 0}},    // 3 電台
    // 4、5：怕怕給的「直播唱歌調音公式」圖（12/25），用最接近的濾波器組合出來，每一段都差不到 0.25 dB
    // 流行：50–80 Hz +2、100–250 +1、500–1k 0、2–5k +3、7–12k +4
    {{91, 1.44, 1.24, 1}, {169, 1.29, 0.66, 0}, {1077, -3.01, 0.66, 0}, {1953, 4.50, 0.46, 0}, {5547, 3.50, 0.81, 2}},
    // 說唱：60 Hz 低切、150–400 +2、500–1.5k +1、6k 以上 +2
    {{60, 0, 0.707, 3}, {175, 1.91, 0.61, 0}, {361, 0.86, 2.00, 0}, {1755, 1.02, 0.43, 0}, {4665, 1.91, 0.79, 2}},
};
static const double TONE_GAIN[NTONES] = {1.0, 0.76, 0.80, 0.79, 1.01, 0.93};   // 加很多的音色先收一點，換一鍵時不會突然變大聲
struct Tone {
    double sr; int cur = 0, want = 0; double mix = 0; Biquad b[TONE_NB];
    explicit Tone(double s = 48000) : sr(s) {}
    void load(int k) {
        static const BqKind K[4] = {BQ_PEAKING, BQ_LOWSHELF, BQ_HIGHSHELF, BQ_HP};
        cur = k;
        for (int i = 0; i < TONE_NB; i++) { const ToneBand& t = TONES[k][i]; b[i] = Biquad(K[t.k], t.f > 0 ? std::min(t.f, sr * 0.45) : 1000.0, sr, t.g, t.q); }
    }
    void process(double* y, int n) {
        if (want == 0 && mix < 1e-4) { mix = 0; cur = 0; return; }
        const double km = 1 - std::exp(-1.0 / (0.02 * sr));
        for (int i = 0; i < n; i++) {
            if (cur != want && mix < 1e-3 && want > 0) load(want);     // 換音色：先收回去再換，不會啵
            const double tg = (want > 0 && cur == want) ? 1.0 : 0.0;
            mix += (tg - mix) * km;
            double v = y[i];
            if (cur > 0) { for (auto& q : b) v = q.bypass ? v : q.tick(v); v *= TONE_GAIN[cur]; }
            y[i] = y[i] * (1 - mix) + v * mix;
        }
    }
};

// ---------------------------------------------------------------- 公式壓縮（流行、說唱用，照圖上的數字）
struct CompSet { double thr, ratio, att, rel; };                    // 門檻 dB、比例、啟動 ms、釋放 ms
static const CompSet TONE_COMP[NTONES] = {{0, 1, 10, 50}, {0, 1, 10, 50}, {0, 1, 10, 50}, {0, 1, 10, 50}, {-25, 3, 10, 50}, {-22, 3, 8, 60}};
struct FormulaComp {
    static const int STEP = 16;
    double sr, e = 0, lv = 1e-9, gr = 0, mk = 0, g = 1, dg = 0;
    int c = 0;
    LevelAvg avg;
    explicit FormulaComp(double s = 48000) : sr(s) {}
    // 圖上的門檻是給「平均 -18 dB」的人聲用的：這裡先看她平常唱多大聲，再把門檻對到同樣的相對位置
    void process(double* y, int n, const CompSet& s, bool on) {
        if (!on && std::fabs(gr) < 0.01 && std::fabs(mk) < 0.01 && std::fabs(g - 1) < 1e-3) { g = 1; dg = gr = mk = 0; return; }
        const double dt = STEP / sr, ka = 1 - std::exp(-dt / (s.att / 1000)), kr = 1 - std::exp(-dt / (s.rel / 1000));
        const double kl = 1 - std::exp(-dt / 0.004), km = 1 - std::exp(-dt / (!on ? 0.03 : avg.seen < 1.5 ? 0.4 : 3.0));
        for (int i = 0; i < n; i++) {
            e += y[i] * y[i];
            g += dg;
            y[i] *= g;
            if (++c < STEP) continue;
            c = 0;
            lv += (e / STEP - lv) * kl; e = 0;
            const double L = 10 * std::log10(lv + 1e-12);
            const bool sing = avg.feed(L, dt);
            const double over = L - (avg.db + s.thr + 18);
            double w = over <= -3 ? 0 : over >= 3 ? over : (over + 3) * (over + 3) / 12;                    // 6 dB 的柔和轉彎
            w = on ? -w * (1 - 1 / s.ratio) : 0;
            gr += (w - gr) * (w < gr ? ka : kr);
            if (sing || !on) mk += ((on ? -gr : 0) - mk) * km;                                             // 壓掉的音量慢慢補回來（平均音量不變）
            dg = (std::pow(10.0, (gr + mk) / 20) - g) / STEP;
        }
    }
};

// ---------------------------------------------------------------- 溫暖（像真空管，厚一點、有一點點沙）
struct Warm {
    double sr, a = 0, x1 = 0, y1 = 0;
    explicit Warm(double s = 48000) : sr(s) {}
    void process(double* y, int n, double amt) {
        if (amt < 0.001 && a < 1e-4) { a = 0; x1 = y1 = 0; return; }
        const double km = 1 - std::exp(-1.0 / (0.02 * sr));
        for (int i = 0; i < n; i++) {
            a += (amt - a) * km;
            const double k = 2.0 + 7.0 * a, bias = 0.22;
            const double s = (std::tanh(k * y[i] + bias) - std::tanh(bias)) / (k * (1 - std::tanh(bias) * std::tanh(bias)));
            const double hp = s - x1 + 0.9985 * y1; x1 = s; y1 = hp;     // 拿掉直流
            y[i] = y[i] * (1 - 0.85 * a) + hp * 0.85 * a * (1.0 + 0.45 * a);
        }
    }
};

// ---------------------------------------------------------------- 回音（一左一右跳）
struct Echo {
    double sr = 48000; std::vector<double> A, B; int w = 0; double D = 9600, za = 0, zb = 0;
    void init(double s) { sr = s; A.assign((size_t)(s * 0.52), 0.0); B = A; }
    void clear() { std::fill(A.begin(), A.end(), 0.0); std::fill(B.begin(), B.end(), 0.0); za = zb = 0; D = -1; }
    // ms＝隔多久一次、fb＝會重複幾次、lp＝每次變暗多少
    inline void tick(double x, double ms, double fb, double lp, double& m, double& sd) {
        const int P = (int)A.size();
        const double Dt = std::min((double)P - 4, std::max(48.0, ms * sr / 1000));
        D = D < 0 ? Dt : D + (Dt - D) * 0.0004;
        double p = (double)w - D; if (p < 0) p += P;
        const int i0 = (int)p; const double fr = p - i0; const int i1 = i0 + 1 >= P ? 0 : i0 + 1;
        const double a = A[(size_t)i0] * (1 - fr) + A[(size_t)i1] * fr, b = B[(size_t)i0] * (1 - fr) + B[(size_t)i1] * fr;
        za += (a - za) * lp; zb += (b - zb) * lp;
        A[(size_t)w] = x + zb * fb; B[(size_t)w] = za * fb;
        if (++w >= P) w = 0;
        m = za + zb; sd = za - zb;
    }
};

// ================================================================ 黃金 EQ
// 怕怕給的「万能EQ混音公式」圖（12/25）。每一項 0～100%，0＝沒加。放在專屬變聲後面，變聲本身不動。
enum GoldId { GQ_LOW, GQ_MUD, GQ_NOSE, GQ_BOOM, GQ_BOX, GQ_DIRT, GQ_GRAIN, GQ_NEAR, GQ_SWEET, GQ_CLEAR, GQ_AIR, NGOLD };
struct GoldBand { const char* key; BqKind kind; double f, g, q; };  // 拉到 100% 時的樣子
static const GoldBand GOLD[NGOLD] = {
    {"gq_low", BQ_HP, 100, 0, 0.707},              // 低切（白噪音、轟隆聲）
    {"gq_mud", BQ_PEAKING, 188, -7.0, 1.3},        // 去悶 160–220
    {"gq_nose", BQ_PEAKING, 296, -7.0, 1.7},       // 去鼻音 250–350
    {"gq_boom", BQ_PEAKING, 895, -7.0, 1.7},       // 去轟頭 800–1k
    {"gq_box", BQ_PEAKING, 1300, -7.0, 1.9},       // 去盒子音 1.3k 左右
    {"gq_dirt", BQ_HIGHSHELF, 14500, -11.0, 0.8},  // 去髒感 15–18k（架子往下）
    {"gq_grain", BQ_PEAKING, 346, 3.0, 1.1},       // 溫暖顆粒 300–400（＋泛音，見 Grain）
    {"gq_near", BQ_PEAKING, 500, 3.0, 1.1},        // 貼耳 500 左右（＋小聲的地方拉近，見 Near）
    {"gq_sweet", BQ_PEAKING, 1845, 7.0, 1.2},      // 甜點 1.7–2k
    {"gq_clear", BQ_PEAKING, 3970, 6.5, 1.1},      // 透亮 3.5–4.5k（ㄘㄙ出現時自動收回）
    {"gq_air", BQ_PEAKING, 11000, 9.0, 0.8},       // 空氣感 10–12k（同上）
};

// ㄘ、ㄙ、嘶：高音佔很多的瞬間（0～1）
struct SibDet {
    double sr, eh = 0, et = 1e-9, s = 0, ke, ku, kd;
    Biquad h1, h2;
    explicit SibDet(double r = 48000) : sr(r), h1(BQ_HP, 4800, r, 0, 0.707), h2(BQ_HP, 4800, r, 0, 0.707) {
        ke = 1 - std::exp(-1.0 / (0.003 * sr)); ku = 1 - std::exp(-1.0 / (0.002 * sr)); kd = 1 - std::exp(-1.0 / (0.030 * sr));
    }
    inline double tick(double x) {
        const double h = h2.tick(h1.tick(x));
        eh += (h * h - eh) * ke; et += (x * x - et) * ke;
        const double r = eh / (et + 1e-9);                          // 母音大概 0.003 以下、齒音 0.3 以上
        const double w = r <= 0.06 ? 0 : r >= 0.30 ? 1 : (r - 0.06) / 0.24;
        s += (w - s) * (w > s ? ku : kd);
        return s;
    }
};

// 溫暖顆粒：低中音（說話的「肉」）長出一點自己的泛音，聽起來比較厚、有顆粒。不管唱大聲小聲，加的比例都一樣
struct Grain {
    double sr, a = 0, env = 1e-4, ku, kd;
    Biquad hp, lp, h2, l2;
    explicit Grain(double s = 48000)
        : sr(s), hp(BQ_HP, 170, s, 0, 0.707), lp(BQ_LP, 900, s, 0, 0.707), h2(BQ_HP, 420, s, 0, 0.707), l2(BQ_LP, 5200, s, 0, 0.707) {
        ku = 1 - std::exp(-1.0 / (0.004 * sr)); kd = 1 - std::exp(-1.0 / (0.045 * sr));
    }
    void process(double* y, int n, double amt) {
        if (amt < 0.001 && a < 1e-4) { a = 0; return; }
        const double km = 1 - std::exp(-1.0 / (0.02 * sr));
        for (int i = 0; i < n; i++) {
            a += (amt - a) * km;
            const double b = lp.tick(hp.tick(y[i])), ab = std::fabs(b);
            env += (ab - env) * (ab > env ? ku : kd);
            const double pk = env * 1.25 + 1e-4;
            double u = b / pk;
            u /= std::sqrt(std::sqrt(1 + u * u * u * u));           // 收在 ±1 以內：下面的泛音公式超過 1 會暴衝，字頭突然變大聲時會「啪」一下
            const double u2 = u * u, t2 = 2 * u2 - 1, t3 = u * (4 * u2 - 3), t4 = 2 * t2 * t2 - 1, t5 = 2 * u * t4 - t3;
            const double z = l2.tick(h2.tick((0.12 * t2 + 0.42 * t3 + 0.26 * t4 + 0.22 * t5) * pk));
            y[i] += z * a * 1.25;
        }
    }
};

// 貼耳：小聲的尾音、氣音自動拉近一點（大聲的地方不動），聽起來像靠在耳邊。太小聲（只剩雜音）不會拉
struct Near {
    static const int STEP = 16;
    double sr, e = 0, lv = 1e-9, up = 0, g = 1, dg = 0, lp = 0, ka; int c = 0;
    LevelAvg avg;
    explicit Near(double s = 48000) : sr(s), ka(1 - std::exp(-2 * PI * 3500.0 / s)) {}
    void process(double* y, int n, double amt) {
        if (amt < 0.001 && std::fabs(up) < 0.01 && std::fabs(g - 1) < 1e-3) { g = 1; dg = up = 0; return; }
        const double dt = STEP / sr, kr = 1 - std::exp(-dt / 0.005), kl = 1 - std::exp(-dt / 0.020), ku = 1 - std::exp(-dt / 0.060), kd = 1 - std::exp(-dt / 0.005);
        for (int i = 0; i < n; i++) {
            lp += (y[i] - lp) * ka;                                 // 只拉近 3.5 kHz 以下的聲音本體；換氣的沙沙聲不跟著變大
            e += lp * lp;
            g += dg;
            y[i] += (g - 1) * lp;
            if (++c < STEP) continue;
            c = 0;
            const double x = e / STEP; e = 0;
            lv += (x - lv) * (x > lv ? kr : kl);                    // 字頭突然大聲：馬上收手，不會把字頭也推大
            const double L = 10 * std::log10(lv + 1e-12);
            avg.feed(L, dt);
            const double d = avg.db - 1 - L;                        // 比平常小聲幾 dB
            double w = d <= 0 ? 0 : std::min(11.0, d * 0.75);
            w *= std::min(1.0, std::max(0.0, (32 - d) / 10.0)) * std::min(1.0, std::max(0.0, (L + 58) / 8.0)) * amt;   // 太小聲就慢慢放手
            up += (w - up) * (w > up ? ku : kd);
            dg = (std::pow(10.0, up / 20) - g) / STEP;
        }
    }
};

// 去沙沙（跟著「降噪」）：母音、換氣時 7 kHz 以上幾乎都是氣音的沙沙（12/26 怕怕錄音量過：跟聲音的週期對不起來），不是聲音本身。
// 清晰度、透亮、空氣感會把它一起推大 5～8 dB，這裡在推完之後收回來，大約回到原聲的樣子；ㄘㄙ的高音本來就大聲，不動。
// 不看未來的聲音，所以不增加延遲。打開 1.5 毫秒、關上 15 毫秒（字頭不會變鈍）。
struct DeHiss {
    double sr, e = 0, att = 0, A = 1, dA = 0, c1 = 0, c2 = 0, w0;
    Biquad hp, hp2;                                                 // 只量 7 kHz 以上（四階），聲音本身的亮度才不會被當成高音雜聲
    LevelAvg avg;
    double ku, kd, so = 0, sc = 0;
    int ph = 0;
    static const int STEP = 16;
    explicit DeHiss(double s = 48000) : sr(s), hp(BQ_HP, 7000, s, 0, 0.541), hp2(BQ_HP, 7000, s, 0, 1.307) {
        w0 = std::tan(PI * 7000.0 / sr);
        ku = 1 - std::exp(-1 / (0.002 * sr)); kd = 1 - std::exp(-1 / (0.012 * sr));
        so = 1 - std::exp(-(double)STEP / (0.0015 * sr)); sc = 1 - std::exp(-(double)STEP / (0.015 * sr));
        kl = 1 - std::exp(-(double)STEP / (0.020 * sr));
    }
    void process(double* y, int n, double amt) {
        if (amt <= 0.001 && att < 1e-3) { att = 0; A = 1; dA = 0; c1 = c2 = 0; return; }
        const double K = 1.0 / 0.9;                                    // 陡一點：3～5 kHz（清晰度）不會跟著被收掉
        for (int i = 0; i < n; i++) {
            const double x = y[i], h = hp2.tick(hp.tick(x)), q = h * h;
            e += (q - e) * (q > e ? ku : kd);
            acc += x * x;
            if (++ph == STEP) {
                ph = 0;
                lv += (acc / STEP - lv) * kl; acc = 0;
                avg.feed(10 * std::log10(lv + 1e-12), STEP / sr);
                // 高音比聲音小多少（跟平常音量、現在音量比，取大的）。小 18 dB 以上＝母音、換氣裡的沙沙，小越多收越多；ㄘㄙ不到 18 dB，完全不動
                const double below = std::max(avg.db, 10 * std::log10(lv + 1e-12)) - 18.0 - 10 * std::log10(e + 1e-13);
                const double want = std::max(0.0, std::min(14.0, below)) * std::max(0.0, std::min(1.0, amt));
                att += (want - att) * (want < att ? so : sc);
                dA = (std::pow(10.0, -att / 40) - A) / STEP;
            }
            A += dA;
            const double g = w0 * std::sqrt(A), a1 = 1 / (1 + g * (g + K)), a2 = g * a1, a3 = g * a2;
            const double v3 = x - c2, v1 = a1 * c1 + a2 * v3, v2 = c2 + a2 * c1 + a3 * v3;
            c1 = 2 * v1 - c1; c2 = 2 * v2 - c2;
            y[i] = A * A * x + K * (1 - A) * A * v1 + (1 - A * A) * v2;
        }
    }
    double acc = 0, lv = 0, kl;
};

// 絲滑：把聲音分成 10 段，哪一段突然比平常凸出來（尖、刺、共鳴太重）就輕輕按回去，平常不動
struct Silk {
    static const int NB = 10, STEP = 32;
    double sr, a = 0;
    double cw[NB], al[NB], bz1[NB], bz2[NB], e[NB], lv[NB], ref[NB], gr[NB];      // 量每一段有多大聲
    double sg[NB], sk[NB], m1[NB], s1[NB], s2[NB], a1[NB], a2[NB], a3[NB];        // 按回去的濾波器（可以一直變，不會有雜音）
    double et = 0, lt = 1e-9; int c = 0; double seen = 0;
    LevelAvg avg;
    explicit Silk(double s = 48000) : sr(s) {
        for (int k = 0; k < NB; k++) {
            const double f = std::min(560.0 * std::pow(2.0, 0.5 * k), 0.42 * s), w0 = 2 * PI * f / s;
            cw[k] = std::cos(w0); al[k] = std::sin(w0) / (2 * 2.4);
            sg[k] = std::tan(PI * f / s); sk[k] = 1 / 1.7;
            ref[k] = -10 - 3.2 * k;                                 // 一般女生聲音的樣子（先猜一個，1 秒內就會換成她自己的）
        }
        reset();
    }
    void reset() {
        for (int k = 0; k < NB; k++) { bz1[k] = bz2[k] = e[k] = gr[k] = m1[k] = s1[k] = s2[k] = 0; lv[k] = 1e-12; coef(k); }
        et = 0; lt = 1e-9; c = 0;
    }
    void coef(int k) {
        const double A = std::pow(10.0, gr[k] / 40), kk = sk[k] / A;
        a1[k] = 1 / (1 + sg[k] * (sg[k] + kk)); a2[k] = sg[k] * a1[k]; a3[k] = sg[k] * a2[k]; m1[k] = kk * (A * A - 1);
    }
    void process(double* y, int n, double amt) {
        if (amt < 0.001 && a < 1e-4) { if (a > 0) reset(); a = 0; return; }
        const double km = 1 - std::exp(-1.0 / (0.02 * sr)), dt = STEP / sr;
        const double kl = 1 - std::exp(-dt / 0.012), kd = 1 - std::exp(-dt / 0.010), ku = 1 - std::exp(-dt / 0.090);
        for (int i = 0; i < n; i++) {
            a += (amt - a) * km;
            const double x = y[i];
            double v = x;
            et += x * x;
            for (int k = 0; k < NB; k++) {
                const double ia0 = 1 / (1 + al[k]), o = (al[k] * x) * ia0 + bz1[k];      // 帶通（量音量用）
                bz1[k] = 2 * cw[k] * ia0 * o + bz2[k]; bz2[k] = -al[k] * ia0 * x - (1 - al[k]) * ia0 * o;
                e[k] += o * o;
                const double v3 = v - s2[k], v1 = a1[k] * s1[k] + a2[k] * v3, v2 = s2[k] + a2[k] * s1[k] + a3[k] * v3;
                s1[k] = 2 * v1 - s1[k]; s2[k] = 2 * v2 - s2[k];
                v += m1[k] * v1;
            }
            y[i] = v;
            if (++c < STEP) continue;
            c = 0;
            lt += (et / STEP - lt) * kl; et = 0;
            const double L = 10 * std::log10(lt + 1e-12);
            const bool sing = avg.feed(L, dt);
            if (sing) seen += dt;
            const double kr = sing ? 1 - std::exp(-dt / (seen < 1.0 ? 0.25 : 6.0)) : 0;
            for (int k = 0; k < NB; k++) {
                lv[k] += (e[k] / STEP - lv[k]) * kl; e[k] = 0;
                const double r = 10 * std::log10(lv[k] + 1e-13) - avg.db;                // 這一段現在多大聲（跟平常唱的音量比）
                ref[k] += (r - ref[k]) * (r > ref[k] ? kr : kr * 0.6);
                const double ex = r - ref[k] - 3.0;
                double w = ex > 0 && L > -50 ? -std::min(8.0, ex * 0.65) * a : 0;
                gr[k] += (w - gr[k]) * (w < gr[k] ? kd : ku);
                if (std::fabs(gr[k]) < 0.002) gr[k] = 0;
                coef(k);
            }
        }
    }
};

// 餘韻：唱的時候混響自動退後（字很清楚），一句唱完混響才浮上來（尾巴很有空間感）
struct Bloom {
    static const int STEP = 32;
    double sr, e = 0, lv = 1e-9, db = 0, g = 1, dg = 0; int c = 0;
    LevelAvg avg;
    explicit Bloom(double s = 48000) : sr(s) {}
    bool idle(double amt) const { return amt < 0.001 && std::fabs(db) < 0.01 && std::fabs(g - 1) < 1e-3; }
    void rest() { g = 1; dg = db = 0; }
    inline double tick(double dry, double amt) {
        e += dry * dry;
        g += dg;
        if (++c >= STEP) {
            c = 0;
            const double dt = STEP / sr, x = e / STEP; e = 0;
            lv += (x - lv) * (1 - std::exp(-dt / (x > lv ? 0.010 : 0.016)));
            const double L = 10 * std::log10(lv + 1e-12);
            avg.feed(L, dt);
            const double s = std::min(1.0, std::max(0.0, (L - (avg.db - 20)) / 14.0));    // 1＝正在唱、0＝唱完了
            const double w = (6.0 - 14.0 * s) * amt;
            db += (w - db) * (1 - std::exp(-dt / (w > db ? 0.13 : 0.05)));
            dg = (std::pow(10.0, db / 20) - g) / STEP;
        }
        return g;
    }
};

}  // namespace papa
