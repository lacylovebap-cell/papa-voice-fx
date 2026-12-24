// 新效果用的聲音元件：分身（和聲、合唱、男聲、娃娃音）、老唱片、音色、溫暖、回音、高八度（空靈混響用）
// 由 dsp.hpp 引入。全部關著時不會碰到聲音（輸出和以前一模一樣）。
#pragma once

namespace papa {

// ---------------------------------------------------------------- 分身
// 跟著唱的音高，把聲音切成一小段一小段（每段約兩個週期）再重新排列疊起來（PSOLA）。
// 好處：音高和「聲線粗細」可以分開改 → 和聲聽起來像人、男聲／娃娃音唱歌也不會走音。
struct GrainVoices {
    static const int L = 1 << 15;                 // 歷史（約 0.68 秒）
    static const int NM = 128;                    // 記住最近幾個週期的位置
    static const int NG = 8;                      // 一個分身同時最多疊幾段
    static const int SELF = 0, HARM = 1, NHARM = 3, CHOIR = 4, NCHOIR = 6, NV = 10;
    static constexpr double TU = 240.0;           // 沒有音高（子音、氣音）時一段的長度

    struct Mark { double pos = 0, T = TU; bool v = false; };
    struct Grain { double c = 0, src = 0, lh = 1, k = 1, g = 0; bool on = false; };
    struct Voice {
        Grain g[NG];
        int gi = 0;
        double next = -1;                         // 下一段的中心（絕對位置）
        double semi = 0;                          // 目前移動幾個半音（會滑過去，不會跳）
        double lv = 0;                            // 目前的大小（慢慢變，開關不會啵）
        double e = 1e-6;                          // 自己的平均力氣（自動對齊原本的大小）
        double gp = 1;                            // 上一小段的對齊倍率（慢慢變，不會一格一格跳）
        void stop() { for (auto& x : g) x.on = false; next = -1; lv = 0; e = 1e-6; gp = 1; }
    };
    struct Set { double semi = 0, form = 0, delay = 0, level = 0, pan = 0, glide = 0.03, unv = 1.0; };

    double sr;
    std::vector<double> h;
    long long t = 0;                              // 寫到哪裡
    Mark mk[NM];
    long long nm = 1;
    double T = 200, ein = 1e-6;
    bool voiced = false;
    double hold = 0;                              // 多久沒抓到音高（樣本）
    Voice vo[NV];
    Set st[NV];
    double tt = 0;                                // 合唱慢慢飄動用的時間（秒）

    explicit GrainVoices(double s = 48000) : sr(s), h(L, 0.0) {}

    inline double at(long long i) const { return h[(size_t)(i & (L - 1))]; }
    inline double rd(double p) const {
        const double fl = std::floor(p);
        const long long i = (long long)fl;
        const double x = p - fl, y0 = at(i - 1), y1 = at(i), y2 = at(i + 1), y3 = at(i + 2);
        const double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
        return ((c3 * x + c2) * x + c1) * x + y1;
    }
    // 附近最有力的地方（聲帶拍一下的位置）：標記放在那裡，切出來的每一段才完整
    double strongest(double lo, double hi, double Tn) const {
        const int r = std::max(6, (int)(Tn / 16));
        double best = -1, bp = 0.5 * (lo + hi);
        for (long long p = (long long)lo; p <= (long long)hi; p += 4) {
            double e = 0;
            for (int j = -r; j <= r; j += 2) { const double v = at(p + j); e += v * v; }
            if (e > best) { best = e; bp = (double)p; }
        }
        return bp;
    }
    void add_mark(double pos, double Tn, bool v) { Mark& m = mk[nm % NM]; m.pos = pos; m.T = Tn; m.v = v; nm++; }
    const Mark& last() const { return mk[(nm - 1) % NM]; }

    // 往前找下一個週期的位置：跟上一個週期波形最像的地方
    void extend() {
        for (int guard = 0; guard < 64; guard++) {
            const Mark& m = last();
            if ((double)t - m.pos > 0.4 * L) { add_mark((double)t - 2 * TU, TU, false); continue; }
            if (!voiced) {
                if (m.pos + TU > (double)t - 4) return;
                add_mark(m.pos + TU, TU, false);
                continue;
            }
            if (!m.v) {                            // 剛開始有音高：先對準最有力的地方
                if (m.pos + 1.6 * T > (double)t - 4) return;
                add_mark(strongest(m.pos + 0.5 * T, m.pos + 1.45 * T, T), T, true);
                continue;
            }
            const double c = m.pos + T;
            const int S = std::max(3, (int)(0.14 * T)), A = (int)(0.6 * T), B = (int)(0.16 * T);
            if (c + S + B + 3 > (double)t) return;
            const long long p0 = (long long)std::llround(m.pos), c0 = (long long)std::llround(c);
            double bv = -1e18, vp = 0, vn = 0, prev = 0;
            int bk = 0;
            bool have_next = false;
            for (int k = -S; k <= S; k++) {
                double xy = 0, yy = 1e-9;
                for (int j = -A; j <= B; j += 2) { const double a = at(p0 + j), b = at(c0 + k + j); xy += a * b; yy += b * b; }
                const double v = xy / std::sqrt(yy) * (1.0 - 0.06 * std::fabs((double)k) / S);
                if (v > bv) { bv = v; bk = k; vp = prev; have_next = true; }
                else if (have_next) { vn = v; have_next = false; }
                prev = v;
            }
            double fr = 0;
            if (bk > -S && bk < S) { const double d = vp - 2 * bv + vn; if (std::fabs(d) > 1e-12) fr = std::max(-0.5, std::min(0.5, 0.5 * (vp - vn) / d)); }
            double np = (double)c0 + bk + fr + (m.pos - (double)p0);
            const double pk = strongest(np - 0.45 * T, np + 0.16 * T, T);      // 慢慢靠向最有力的地方（一次最多 0.4%，音高聽不出來）
            np += std::max(-0.004 * T, std::min(0.004 * T, 0.05 * (pk - np)));
            add_mark(np, T, true);
        }
    }

    void launch(Voice& o, const Set& s) {
        const double phi0 = std::pow(2.0, s.form / 12.0);
        // 這一段要拿哪一個週期：最接近「現在 - 需要的時間」的那個
        const double want = o.next - s.delay * sr / 1000.0 - (voiced ? 1.15 * T : TU);
        long long bi = nm - 1; double bd = 1e18;
        for (long long i = nm - 1; i > std::max<long long>(0, nm - NM + 2); i--) {
            const double d = std::fabs(mk[i % NM].pos - want);
            if (d < bd) { bd = d; bi = i; } else if (d > bd + 3 * T + TU) break;
        }
        const Mark& m = mk[bi % NM];
        Grain& g = o.g[o.gi];
        o.gi = (o.gi + 1) % NG;
        const double rho = m.v ? std::pow(2.0, o.semi / 12.0) : 1.0;
        g.c = o.next; g.src = m.pos; g.k = phi0;
        g.lh = m.v ? m.T / phi0 : TU;
        g.g = m.v ? 1.0 : s.unv;
        g.on = true;
        o.next += m.v ? m.T / rho : TU;
    }

    // y＝主唱（已經變聲／修音完的），f＝目前音高 Hz（0＝沒有）。self 直接換掉 y；mid／side＝和聲、合唱
    // 回傳有沒有用到 mid／side
    bool process(double* y, int n, double f, double* mid, double* side, bool on) {
        bool any = on;
        for (auto& o : vo) any = any || o.lv > 1e-5;
        for (int i = 0; i < n; i++) mid[i] = side[i] = 0;
        if (!any) {                                 // 全關：只記住歷史（打開時馬上有東西可用），y 完全不動
            for (int i = 0; i < n; i++) h[(size_t)((t + i) & (L - 1))] = y[i];
            t += n;
            if (vo[0].next >= 0 || nm > 1) { for (auto& o : vo) o.stop(); nm = 1; mk[0] = Mark(); }
            mk[0].pos = (double)t - 2 * TU; nm = 1; voiced = false;
            return false;
        }
        if (f > 0) { const double Tn = std::min(690.0, std::max(44.0, sr / f)); T = voiced ? T + (Tn - T) * 0.6 : Tn; voiced = true; hold = 0; }
        else { hold += n; if (hold > 0.012 * sr) voiced = false; }
        bool used = false;
        const int SUB = 32;
        const double ka = 1 - std::exp(-1.0 / (0.012 * sr)), ke = 1 - std::exp(-SUB / (0.06 * sr));
        for (int s0 = 0; s0 < n; s0 += SUB) {
            const int k = std::min(SUB, n - s0);
            double pin = 0;
            for (int i = 0; i < k; i++) { const double v = y[s0 + i]; h[(size_t)((t + i) & (L - 1))] = v; pin += v * v; }
            t += k; tt += k / sr;
            ein += (pin / k - ein) * ke;
            extend();
            for (int vi = 0; vi < NV; vi++) {
                Voice& o = vo[vi];
                const Set& s = st[vi];
                if (s.level <= 1e-5 && o.lv <= 1e-5) { if (o.next >= 0) o.stop(); continue; }
                if (o.next < 0) { o.next = (double)t - k; o.semi = s.semi; o.e = ein; o.gp = 1; }
                double tgt = s.semi;
                if (vi >= CHOIR) tgt += 0.10 * std::sin(2 * PI * (0.21 + 0.07 * vi) * tt + vi * 1.7) + 0.05 * std::sin(2 * PI * (0.83 + 0.11 * vi) * tt + vi);
                o.semi += (tgt - o.semi) * (1 - std::exp(-k / (std::max(0.001, s.glide) * sr)));
                const double lh = (voiced ? T : TU) / (voiced ? std::pow(2.0, s.form / 12.0) : 1.0);
                const double gn = std::min(4.0, std::max(0.25, std::sqrt((ein + 1e-9) / (o.e + 1e-9))));
                double pout = 0;
                for (int i = 0; i < k; i++) {
                    const double now = (double)(t - k + i);
                    int g2 = 0;
                    while (o.next - lh <= now && g2++ < 4) launch(o, s);
                    double v = 0;
                    for (auto& g : o.g) {
                        if (!g.on) continue;
                        const double u = (now - g.c) / g.lh;
                        if (u >= 1.0) { g.on = false; continue; }
                        if (u <= -1.0) continue;
                        v += (0.5 + 0.5 * std::cos(PI * u)) * g.g * rd(std::min(g.src + (now - g.c) * g.k, (double)t - 3));
                    }
                    pout += v * v;
                    o.lv += (s.level - o.lv) * ka;
                    const double ga = o.gp + (gn - o.gp) * (i + 1) / k;
                    if (vi == SELF) { double& d = y[s0 + i]; d = d * (1 - o.lv) + v * ga * o.lv; }
                    else { const double z = v * ga * o.lv; mid[s0 + i] += z; side[s0 + i] += z * s.pan; used = true; }
                }
                o.gp = gn;
                o.e += (pout / k - o.e) * ke;
            }
        }
        return used;
    }
};

// ---------------------------------------------------------------- 老唱片
// 轉盤的輕微飄音＋喇叭花的音色＋細細的炒豆聲。雜音跟著唱歌出現，停下來會慢慢消失（不會一直沙沙響）。
struct Vinyl {
    double sr, mix = 0, act = 0, ph1 = 0, ph2 = 1.0, popz1 = 0, popz2 = 0, hz = 0;
    std::vector<double> buf;
    int w = 0;
    unsigned rng = 2463534242u;
    Biquad hp1, hp2, lp1, lp2, pk;
    static const int L = 2048;
    explicit Vinyl(double s = 48000)
        : sr(s), buf(L, 0.0), hp1(BQ_HP, 210, s, 0, 0.7), hp2(BQ_HP, 210, s, 0, 0.7), lp1(BQ_LP, 4300, s, 0, 0.7), lp2(BQ_LP, 4300, s, 0, 0.7),
          pk(BQ_PEAKING, 1250, s, 4.0, 0.9) {}
    inline double rnd() { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return (double)rng / 4294967296.0; }
    void process(double* y, int n, bool on, double wow, double noise) {
        if (!on && mix < 1e-4) {
            for (int i = 0; i < n; i++) { buf[(size_t)w] = y[i]; w = (w + 1) & (L - 1); }
            mix = 0; act = 0;
            return;
        }
        const double km = 1 - std::exp(-1.0 / (0.012 * sr)), up = 1 - std::exp(-1.0 / (0.08 * sr)), dn = 1 - std::exp(-1.0 / (0.9 * sr));
        const double d0 = 0.0032 * sr, a1 = 0.0021 * wow * sr, a2 = 0.00010 * wow * sr;
        for (int i = 0; i < n; i++) {
            mix += ((on ? 1.0 : 0.0) - mix) * km;
            const double x = y[i];
            buf[(size_t)w] = x;
            ph1 += 2 * PI * 0.556 / sr; if (ph1 > 2 * PI) ph1 -= 2 * PI;             // 33⅓ 轉
            ph2 += 2 * PI * 6.4 / sr; if (ph2 > 2 * PI) ph2 -= 2 * PI;
            const double d = d0 + a1 * 0.5 * (1 + std::sin(ph1)) + a2 * std::sin(ph2);
            const double p = (double)w - d, fl = std::floor(p), fr = p - fl;
            const int i0 = (int)fl;
            const double y0 = buf[(size_t)((i0 - 1) & (L - 1))], y1 = buf[(size_t)(i0 & (L - 1))], y2 = buf[(size_t)((i0 + 1) & (L - 1))], y3 = buf[(size_t)((i0 + 2) & (L - 1))];
            const double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
            double v = ((c3 * fr + c2) * fr + c1) * fr + y1;
            w = (w + 1) & (L - 1);
            v = pk.tick(lp2.tick(lp1.tick(hp2.tick(hp1.tick(v)))));
            v = std::tanh(2.2 * v) / 1.75;
            const double a = std::fabs(x) > 0.012 ? 1.0 : 0.0;
            act += (a - act) * (a > act ? up : dn);
            double z = 0;
            if (noise > 0.001) {
                const double r = rnd();
                double e = 0;
                if (r < 14.0 / sr) e = (rnd() - 0.5) * 0.10;
                else if (r < 14.8 / sr) e = (rnd() - 0.5) * 0.22;
                popz1 += (e - popz1) * 0.55; popz2 += (popz1 - popz2) * 0.45;            // 小小的「噼」，不刺耳
                hz += ((rnd() - 0.5) - hz) * 0.35;
                z = (popz2 * 2.4 + hz * 0.010) * noise * act;
            }
            y[i] = x * (1 - mix) + (v + z) * mix;
        }
    }
};

// ---------------------------------------------------------------- 音色（一鍵用的整體聲音個性）
struct ToneBand { double f, g, q; };
static const int NTONES = 6;
static const ToneBand TONES[NTONES][5] = {
    {{0, 0, 1}, {0, 0, 1}, {0, 0, 1}, {0, 0, 1}, {0, 0, 1}},                                          // 0 原本
    {{150, 5.0, 0.7}, {320, 2.5, 1.0}, {950, -3.0, 1.3}, {3300, -4.0, 1.1}, {11000, 3.0, 0.6}},       // 1 御姐
    {{190, -4.5, 0.8}, {480, -2.0, 1.0}, {1650, 4.0, 0.9}, {3600, 4.0, 1.0}, {9500, 2.5, 1.0}},       // 2 戲腔
    {{230, 3.5, 0.6}, {950, -4.0, 1.0}, {4500, 2.5, 0.9}, {9000, 5.0, 0.9}, {13500, 5.0, 0.5}},       // 3 耳邊
    {{125, 5.0, 0.8}, {270, 3.0, 1.0}, {1000, -2.0, 1.0}, {3600, 1.5, 1.0}, {9000, -3.0, 0.7}},       // 4 電台
    {{140, -8.0, 0.7}, {420, 2.5, 0.9}, {1700, 4.5, 0.9}, {5200, -3.5, 1.0}, {10500, -12.0, 0.6}},    // 5 復古
};
static const double TONE_GAIN[NTONES] = {1.0, 0.80, 0.95, 0.80, 0.80, 0.95};   // 低音加很多的音色先收一點，換一鍵時不會突然變大聲
struct Tone {
    double sr; int cur = 0, want = 0; double mix = 0; Biquad b[5];
    explicit Tone(double s = 48000) : sr(s) {}
    void load(int k) { cur = k; for (int i = 0; i < 5; i++) { const ToneBand& t = TONES[k][i]; b[i] = Biquad(BQ_PEAKING, t.f > 0 ? std::min(t.f, sr * 0.45) : 1000.0, sr, t.g, t.q); } }
    void process(double* y, int n) {
        if (want == 0 && mix < 1e-4) { mix = 0; cur = 0; return; }
        const double km = 1 - std::exp(-1.0 / (0.02 * sr));
        for (int i = 0; i < n; i++) {
            if (cur != want && mix < 1e-3 && want > 0) load(want);     // 換音色：先收回去再換，不會啵
            const double tg = (want > 0 && cur == want) ? 1.0 : 0.0;
            mix += (tg - mix) * km;
            double v = y[i];
            if (cur > 0) { for (auto& q : b) v = q.tick(v); v *= TONE_GAIN[cur]; }
            y[i] = y[i] * (1 - mix) + v * mix;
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

// ---------------------------------------------------------------- 高八度（空靈混響：尾巴帶一層亮亮的高音）
struct OctUp {
    static const int L = 8192, W = 3000;
    std::vector<double> b; int w = 0; double d = 0;
    OctUp() : b(L, 0.0) {}
    void clear() { std::fill(b.begin(), b.end(), 0.0); }
    inline double tick(double x) {
        b[(size_t)w] = x;
        double s = 0;
        for (int k = 0; k < 2; k++) {
            double q = d + 0.5 * k; if (q >= 1) q -= 1;
            const double dl = (1 - q) * W, g = 0.5 - 0.5 * std::cos(2 * PI * q);
            s += g * b[(size_t)((w - (int)dl) & (L - 1))];
        }
        d += 1.0 / W; if (d >= 1) d -= 1;
        w = (w + 1) & (L - 1);
        return s;
    }
};

// ---------------------------------------------------------------- 聽伴奏判斷調（和聲用）
// 一排調音叉（G2～C6）聽伴奏裡哪些音最響，累積起來跟 24 個大小調的樣子比對。回傳大調（小調＝它的關係大調，音階相同）。
struct KeyFinder {
    static const int LO = 43, N = 42;                     // MIDI 43～84
    double sr, srd, cr[N], ci[N], nrm[N], zr[N], zi[N], h[12];
    double acc = 0, lp = 0, tfr = 0, tkey = 0, heard = 0, quiet = 0, conf = 0;
    int cnt = 0, dec = 6, key = -1;
    explicit KeyFinder(double s = 48000) : sr(s) {
        dec = std::max(1, (int)std::lround(s / 8000)); srd = s / dec;
        for (int k = 0; k < N; k++) {
            const double f = 440.0 * std::pow(2.0, (LO + k - 69) / 12.0), r = std::exp(-PI * f / (28.0 * srd)), w0 = 2 * PI * f / srd;
            cr[k] = r * std::cos(w0); ci[k] = r * std::sin(w0); nrm[k] = 1 - r;
        }
        reset();
    }
    void reset() { for (int k = 0; k < N; k++) zr[k] = zi[k] = 0; for (double& v : h) v = 0; acc = lp = tfr = tkey = heard = quiet = conf = 0; cnt = 0; key = -1; }
    void frame() {                                        // 每 50 ms：這一刻有哪些音
        double e[N], mx = 0;
        for (int k = 0; k < N; k++) { e[k] = std::sqrt(zr[k] * zr[k] + zi[k] * zi[k]) * nrm[k]; mx = std::max(mx, e[k]); }
        if (mx < 0.0008) { quiet += 0.05; if (quiet > 4.0 && heard > 0) reset(); return; }     // 歌停了 4 秒：下一首重新判斷
        quiet = 0;
        const double d = std::pow(0.5, 0.05 / 14.0);
        double c[12] = {0}, sum = 1e-9;
        for (int k = 0; k < N; k++) {
            const double a = k > 0 ? e[k - 1] : 0, b = k + 1 < N ? e[k + 1] : 0;
            if (e[k] < a || e[k] < b || e[k] < 0.06 * mx) continue;                             // 只算「尖峰」，旁邊漏過來的不算
            const double v = std::sqrt(e[k] / mx) * (k < 17 ? 1.3 : 1.0);                       // 低音（根音）重要一點
            c[(LO + k) % 12] += v; sum += v;
        }
        for (int i = 0; i < 12; i++) h[i] = h[i] * d + c[i] / sum;
        heard += 0.05;
    }
    void decide() {
        static const double MJ[12] = {5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0};
        static const double MN[12] = {5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 3.4, 2.4};
        if (heard < 3.0) return;
        double sc[12];
        for (int k = 0; k < 12; k++) sc[k] = -1;
        for (int k = 0; k < 12; k++) for (int m = 0; m < 2; m++) {
            double pr[12]; for (int i = 0; i < 12; i++) pr[(i + k) % 12] = m ? MN[i] : MJ[i];
            double mx = 0, mp = 0, xy = 0, xx = 1e-12, pp = 1e-12;
            for (int i = 0; i < 12; i++) { mx += h[i] / 12; mp += pr[i] / 12; }
            for (int i = 0; i < 12; i++) { const double a = h[i] - mx, b = pr[i] - mp; xy += a * b; xx += a * a; pp += b * b; }
            const int mj = m ? (k + 3) % 12 : k;
            sc[mj] = std::max(sc[mj], xy / std::sqrt(xx * pp));
        }
        int best = 0; for (int k = 1; k < 12; k++) if (sc[k] > sc[best]) best = k;
        if (key < 0 || sc[best] > sc[key] + 0.04) key = best;
        conf = sc[key];
    }
    void feed(const float* st, int n) {                   // 立體聲交錯
        for (int i = 0; i < n; i++) {
            acc += 0.5 * (st[2 * i] + st[2 * i + 1]);
            if (++cnt < dec) continue;
            const double x0 = acc / dec; acc = 0; cnt = 0;
            lp += (x0 - lp) * 0.75;
            for (int k = 0; k < N; k++) { const double a = zr[k] * cr[k] - zi[k] * ci[k] + lp, b = zr[k] * ci[k] + zi[k] * cr[k]; zr[k] = a; zi[k] = b; }
            tfr += 1 / srd; tkey += 1 / srd;
            if (tfr >= 0.05) { tfr = 0; frame(); }
            if (tkey >= 0.5) { tkey = 0; decide(); }
        }
    }
};

}  // namespace papa
