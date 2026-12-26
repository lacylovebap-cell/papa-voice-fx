// 對時緩衝：兩張聲卡（麥克風、耳機、直播線、伴奏）各走各的時鐘，中間靠它接起來。可以多聲道（左右一起動）。
//
// 三件事：
// 1. 速度慢慢微調（最多 0.5%，每秒最多改 0.2%，耳朵聽不出來），讓緩衝量停在「剛好夠」＝延遲最低。
// 2. 聲音來不及到：不留空洞。拿剛剛播過的一小段，找波形最像的地方接上去（跟網路電話補聲音的做法一樣）。
//    以前是淡出 → 空白 → 淡入，就是「啵」；或把那 10 毫秒整塊拉長，音會往下掉一下。
// 3. 來不及過一次就多存一點，而且記住：10 分鐘內不往回降，降了又發生就記更久（20、40、80 分鐘）。
//    以前 30 秒就往回降，降到不夠又斷一次 → 唱久了每隔幾分鐘「啵」一下。
#pragma once
#include <algorithm>
#include <cmath>
#include <mutex>
#include <vector>

namespace papa {

struct Ring {
    static constexpr double RATE = 48000.0;
    static constexpr double KP = 1e-5;     // 緩衝多 1 個樣本 → 速度差多少
    static constexpr double MAXR = 0.005;  // 速度最多差 0.5%（只有時脈差很多時才會用到）
    static constexpr double SLEW = 0.002;  // 速度每秒最多改變多少
    static constexpr double LO_TC = 6.0;   // 低點／高點記多久（秒）：最低的那一下會記住一陣子
    static constexpr double HOLD = 600.0;  // 來不及過一次，多存的那一點至少留多久（秒）
    static const int LMIN = 144, LMAX = 960;   // 接上去的那一段：3～20 ms
    static const int XF = 192;             // 接縫交疊 4 ms
    static const int CMP = 256;            // 比對波形用 5 ms
    static const int GONE = 1920;          // 連續補超過 40 ms 還是沒有新的聲音＝裝置停住了 → 淡出，不要一直重複

    const int ch;
    std::vector<float> buf;
    size_t cap, r = 0, w = 0, n = 0;
    unsigned long long total = 0;          // 一共寫進來多少（前面有多少播過的可以拿來補）
    double frac = 0;
    bool primed = false, fade_in = false;
    long underruns = 0;                    // 真的斷掉（裝置停住）幾次
    long soft = 0;                         // 來不及、用前面的聲音補上幾次（聽不出來）
    size_t wmax = 0;                       // 寫入一次最多幾個樣本
    double lo = 0, hi = 0, avg = 0;        // 讀取時緩衝量的低點／高點／平均（都慢慢變）
    double dr = 0;                         // 目前的速度差（ratio - 1）
    size_t extra = 0;                      // 來不及過就多存一點
    size_t extra_max = 1536;               // 最多多存多少（耳機「最低延遲」時會調小：寧可偶爾補一下，也不要延遲越來越長）
    double margin = 48.0;                  // 讀取時至少多留幾個樣本（耳機「最低延遲」時會調小）
    double safety = 1.0;                   // 兩邊區塊時間一樣時多留一個寫入區塊（0＝不留，延遲最低）
    double calm = 0, hold = 5.0, step_t = 0;   // 多久沒事了、要等多久才往回降、往回降的節拍（秒）
    double again = 1;                      // 降了又發生：下次記更久（1、2、4、8 倍）
    double age = 0;                        // 開始播之後過了幾秒（剛開始 8 秒兩邊還沒穩，不算進「會斷的地方」）
    double worst = 0;                      // 差最多的一次差多少（毫秒，查問題用）
    size_t patched = 0;                    // 從上次有新聲音到現在，一共補了多少
    size_t debt = 0;                       // 補了多少還沒還：遲到的聲音到齊以後要跳過這麼多，延遲才不會越補越長
    double lo_s = 1e9, lo_t = 0;           // 最近 0.2 秒的低點（還的時候看這個，不會還過頭又不夠）
    float amp = 1.f;                       // 補太久時的淡出
    std::vector<float> ta, tb;
    std::mutex m;

    explicit Ring(size_t c = 1 << 16, int channels = 1)
        : ch(channels), buf(c * (size_t)channels, 0.f), cap(c), ta(CMP / 4), tb((LMAX + CMP) / 4 + 8) {}

    void clear() {
        std::lock_guard<std::mutex> g(m);
        r = w = n = 0; total = 0; frac = 0; primed = false; fade_in = false;
        wmax = 0; lo = hi = avg = 0; dr = 0; soft = 0; age = 0; worst = 0; patched = 0; amp = 1.f; debt = 0; lo_s = 1e9; lo_t = 0;
        forget();
    }
    // 忘掉「來不及過」這件事（換延遲設定、重新開始時）
    void forget() { extra = 0; calm = 0; hold = 5.0; again = 1; step_t = 0; }

    inline float* fr(size_t i) { return &buf[(i % cap) * (size_t)ch]; }
    inline float sum(size_t i) { const float* p = fr(i); float s = p[0]; for (int c = 1; c < ch; c++) s += p[c]; return s; }

    // x：交錯排列（左右左右…），k＝每個聲道幾個樣本
    void write(const float* x, size_t k) {
        std::lock_guard<std::mutex> g(m);
        if (k == 0) return;
        if (k > wmax) wmax = k;
        const size_t lim = cap - 4096;         // 留 85 ms 播過的聲音（補的時候要用）
        if (k > lim) { x += (k - lim) * (size_t)ch; k = lim; }
        if (n + k > lim) { size_t over = n + k - lim; r = (r + over) % cap; n -= over; }
        for (size_t i = 0; i < k; i++) { float* p = fr(w + i); for (int c = 0; c < ch; c++) p[c] = x[i * (size_t)ch + (size_t)c]; }
        w = (w + k) % cap; n += k; total += k; patched = 0;
    }

    // 讀取當下緩衝量的最低要求：這次要讀的量＋一點餘裕；
    // 兩邊區塊時間剛好一樣（低點高點差不多）時，再多留一個寫入區塊（兩邊順序對調時才不會斷）
    double floor_target(size_t k) const {
        return (double)k + margin + (double)extra + safety * std::max(0.0, (double)wmax - (hi - lo));
    }
    // 前面有幾個播過的樣本還在
    size_t history() const {
        const unsigned long long h = total > n ? total - n : 0;
        return (size_t)std::min<unsigned long long>(h, cap - n - 64);
    }

    // 找波形最像的位移 L（l0～l1）：拿 a 開始的 CMP 個跟 a+dir*L 開始的 CMP 個比。先 4 個一組粗找，再細找。
    double like = 0;                       // 上次找到的有多像（1＝一模一樣）
    int best_lag(size_t a, int dir, int l0, int l1) {
        const int NA = CMP / 4;
        auto grp = [&](size_t i) { return sum(i) + sum(i + 1) + sum(i + 2) + sum(i + 3); };
        double ea = 1e-9;
        for (int i = 0; i < NA; i++) { ta[(size_t)i] = grp(a + cap + (size_t)i * 4); ea += (double)ta[(size_t)i] * ta[(size_t)i]; }
        // 候選段：dir<0 時從 a-l1 開始往後，dir>0 時從 a+l0 開始往後
        const size_t b0 = dir < 0 ? a + cap - (size_t)l1 : a + cap + (size_t)l0;
        const int nl = (l1 - l0) / 4 + 1;
        const int NB = nl + NA;
        if ((int)tb.size() < NB) tb.resize((size_t)NB);
        for (int i = 0; i < NB; i++) tb[(size_t)i] = grp(b0 + (size_t)i * 4);
        double bs = -1e30; int bl = l0;
        for (int k = 0; k < nl; k++) {
            double c = 0, e = 1e-9;
            for (int i = 0; i < NA; i++) { const double v = tb[(size_t)(k + i)]; c += v * ta[(size_t)i]; e += v * v; }
            const double s = c / std::sqrt(e * ea);
            const int L = dir < 0 ? l1 - k * 4 : l0 + k * 4;
            if (s > bs + 1e-9) { bs = s; bl = L; }
        }
        double fs = -1e30; int fl = bl;
        for (int L = std::max(l0, bl - 4); L <= std::min(l1, bl + 4); L++) {
            const size_t b = dir < 0 ? a + cap - (size_t)L : a + cap + (size_t)L;
            double c = 0, e = 1e-9;
            for (int i = 0; i < CMP; i++) { const double u = sum(a + cap + (size_t)i), v = sum(b + (size_t)i); c += u * v; e += v * v; }
            const double s = c / std::sqrt(e);
            if (s > fs) { fs = s; fl = L; }
        }
        like = ea < 1e-5 ? 1.0 : bs;            // 幾乎沒聲音：接哪裡都一樣
        return fl;
    }

    static inline float ease(int i, int len) { const double t = (double)(i + 1) / (len + 1); return (float)(0.5 - 0.5 * std::cos(3.14159265358979 * t)); }

    // 讀的位置從 from 搬到 to：to 前面那一小段換成「剛剛真的播出去的」，再往前慢慢接回原本的。
    // 內插會看前面幾個；接著又來不及、要再拿前面的來補時，也不會補到一個看不見的接縫（以前連續補兩次會「嗒」一下）
    void carry(size_t from, size_t to, size_t h) {
        const int H = (int)std::min<size_t>(XF + 4, h);
        for (int i = 1; i <= H; i++) {
            const float a = i <= 4 ? 1.f : 1.f - ease(i - 5, XF);
            const float* o = fr(from + cap - (size_t)i); float* d = fr(to + cap - (size_t)i);
            for (int c = 0; c < ch; c++) d[c] = a * o[c] + (1 - a) * d[c];
        }
    }
    // 來不及：把手上的聲音後面接上「剛剛播過、波形最像」的那一段。回傳多了幾個樣本（0＝沒東西可以接）
    size_t extend(size_t need) {
        const size_t h = history();
        if (h + n < (size_t)(CMP + LMIN + 16) || h < (size_t)(LMIN + 16)) return 0;
        const int l1 = (int)std::min<size_t>({(size_t)LMAX, h - 8, h + n - CMP - 8});
        const int l0 = (int)std::min<size_t>({std::max<size_t>(need, LMIN), (size_t)(LMAX / 2), (size_t)l1});   // 缺很多就分兩次接，每次都有得挑
        const size_t p = r + n;                                    // 手上聲音的結尾
        const size_t L = (size_t)best_lag((p + cap - CMP) % cap, -1, l0, l1);
        if (L < 8) return 0;
        const int T = n >= 48 ? (int)std::min<size_t>(n, XF) : 0;
        std::vector<float>& B = buf;
        const size_t C = (size_t)ch;
        auto ix = [&](size_t i, size_t c) { return ((i + cap) % cap) * C + c; };
        float gap[8] = {0}, bend[8] = {0};
        for (size_t c = 0; c < C && c < 8; c++) {
            const float a1 = B[ix(p + cap - 1, c)], a2 = B[ix(p + cap - 2, c)], b1 = B[ix(p + cap - 1 - L, c)], b2 = B[ix(p + cap - 2 - L, c)];
            gap[c] = a1 - b1; bend[c] = (a1 - a2) - (b1 - b2);     // 接縫的高低差、斜率差
        }
        carry(r, r + cap - L, h > L ? h - L : 0);
        for (size_t i = 0; i + (size_t)T < n; i++) for (size_t c = 0; c < C; c++) B[ix(r + cap - L + i, c)] = B[ix(r + i, c)];
        for (int i = 0; i < T; i++) {
            const float a = ease(i, T);
            for (size_t c = 0; c < C; c++) { float& d = B[ix(p + cap - (size_t)T - L + (size_t)i, c)]; d = (1 - a) * B[ix(p + cap - (size_t)T + (size_t)i, c)] + a * d; }
        }
        if (T == 0)                                                // 手上幾乎沒東西：接縫的高低差和斜率差用 2 ms 慢慢補平
            for (int i = 0; i < 96; i++) {
                const float u = (float)(i + 1) / 97.f, h0 = (1 + 2 * u) * (1 - u) * (1 - u), h1 = u * (1 - u) * (1 - u) * 97.f;
                for (size_t c = 0; c < C && c < 8; c++) B[ix(p + cap - L + (size_t)i, c)] += h0 * gap[c] + h1 * bend[c];
            }
        r = (r + cap - L) % cap; n += L; patched += L; debt += L;
        return L;
    }
    // 存太多：跳過約 want 個樣本，一樣找最像的地方接（以前直接跳＝「啵」）
    // sure＞0：夠像才做（不急的時候等一個好接的地方）。回傳跳過幾個
    size_t shorten(size_t want, double sure = 0) {
        if (n < (size_t)(CMP + XF + LMIN + 16) || want < (size_t)LMIN) return 0;
        const size_t top = n - (size_t)(CMP + XF + 8);
        const int l1 = (int)std::min(want, top), l0 = std::max(LMIN, l1 - LMAX);
        if (l1 < l0) return 0;
        const size_t L = (size_t)best_lag(r, +1, l0, l1);
        if (sure > 0 && like < sure) return 0;
        const int T = (int)std::min<size_t>(L, XF);
        for (int i = 0; i < T; i++) {
            const float a = ease(i, T);
            float *o = fr(r + (size_t)i), *d = fr(r + L + (size_t)i);
            for (int c = 0; c < ch; c++) d[c] = (1 - a) * o[c] + a * d[c];
        }
        carry(r, r + L, history());
        r = (r + L) % cap; n -= L;
        return L;
    }

    size_t extra0 = 0; double hold0 = 5.0, again0 = 1, calm0 = 0;      // 這次來不及之前的樣子（結果是裝置停住的話要還原）
    void came_short(double miss) {
        extra0 = extra; hold0 = hold; again0 = again; calm0 = calm;
        soft++;
        worst = std::max(worst, miss * 1000.0 / RATE);
        extra = std::min<size_t>(extra + (size_t)std::max(32.0, std::min(128.0, miss)), extra_max);
        if (age > 8.0) {
            again = hold > 5.0 && calm < 4.0 * hold ? std::min(8.0, again * (calm > 30.0 ? 2.0 : 1.0)) : 1.0;
            hold = HOLD * again;
        }
        calm = 0; step_t = 0;
    }

    // 讀 k 個樣本（交錯排列）；target＝呼叫的人希望的平均緩衝量（下限）
    void read(float* out, size_t k, size_t target) {
        std::lock_guard<std::mutex> g(m);
        const double dt = (double)k / RATE;
        const size_t C = (size_t)ch;
        if (!primed) {
            // 開始（或裝置停住再回來）時一律先多存一個寫入區塊：剛開始兩邊時間還沒穩。之後控制器會慢慢收回到該有的低點。
            const double S = std::max((double)target, (double)k + margin + (double)extra + (double)wmax);
            if ((double)n < S) { std::fill(out, out + k * C, 0.f); return; }
            primed = true; fade_in = true; amp = 1.f;
            if ((double)n > S) { const size_t d = n - (size_t)S; r = (r + d) % cap; n -= d; }   // 這時還沒出聲，直接跳掉
            lo = hi = avg = (double)n;
        }
        const double have = (double)n;
        const size_t need = (size_t)std::ceil((double)k * (1.0 + std::fabs(dr))) + 6;
        if (n < need) {
            const bool fresh = patched == 0;                      // 同一次來不及只算一次
            const double miss = (double)(need - n);
            while (n < need) if (!extend(need - n)) break;
            if (n < need) {                                       // 前面也沒聲音可以接（剛開始）：安靜、重新存
                std::fill(out, out + k * C, 0.f);
                primed = false; underruns++; extra = std::min<size_t>(extra + 128, extra_max); calm = 0;
                return;
            }
            if (fresh) came_short(miss);
        }
        calm += dt; age += dt; step_t += dt;
        if (extra > 0 && calm > hold && step_t > (hold > 5.0 ? 30.0 : 5.0)) { extra -= std::min<size_t>(extra, 16); step_t = 0; }
        const double S = std::max((double)target, floor_target(k));
        // 遲到的聲音到齊了：把剛才補的還掉
        lo_s = std::min(lo_s, (double)n); lo_t += dt;
        if (debt > 0 && lo_t > 0.2 && !patched) {
            const double spare = lo_s - floor_target(k);
            if (spare >= LMIN) {
                const size_t L = shorten((size_t)std::min(spare, (double)debt), 0.9);
                if (L) { debt -= std::min(debt, L); lo -= (double)L; avg -= (double)L; lo_s = 1e9; lo_t = 0; }
            }
            if (calm > 3.0) debt = 0;                             // 3 秒內沒有好接的地方：交給慢慢微調
        }
        if (lo_t > 0.4) { lo_s = (double)n; lo_t = 0; }
        if ((double)n > 4.0 * S + 2.0 * (double)wmax + (double)k) {   // 累積太多（裝置卡住後一次湧進來）：跳過
            shorten(n - (size_t)S);
            lo = hi = avg = (double)n;
        } else {
            const double a2 = 1.0 - std::exp(-dt / LO_TC), a5 = 1.0 - std::exp(-dt / 0.5);
            const double x = patched ? have : (double)n;
            if (!patched) {                                       // 正在補的時候不算（補出來的不是真的緩衝量）
                lo = x < lo ? x : lo + (x - lo) * a2;             // 低點：往下立刻跟，往上慢慢跟
                hi = x > hi ? x : hi + (x - hi) * a2;
                avg += (x - avg) * a5;
            }
        }
        const double e = std::min(avg - (double)target, lo - floor_target(k));
        const double want = std::max(-MAXR, std::min(MAXR, KP * e));
        const double st = SLEW * dt;
        dr += std::max(-st, std::min(st, want - dr));
        const double ratio = 1.0 + dr;
        double pos = frac;
        for (size_t i = 0; i < k; i++) {
            const size_t i0 = (size_t)pos;
            const double t = pos - (double)i0;
            const size_t b = r + i0 + cap;                        // +cap：往前一格（i0-1）也不會變負數
            const float *p0 = fr(b - 1), *p1 = fr(b), *p2 = fr(b + 1), *p3 = fr(b + 2);
            for (size_t c = 0; c < C; c++) {
                const double y0 = p0[c], y1 = p1[c], y2 = p2[c], y3 = p3[c];
                const double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
                out[i * C + c] = (float)(((c3 * t + c2) * t + c1) * t + y1);
            }
            pos += ratio;
        }
        if (fade_in) { for (size_t i = 0; i < k; i++) for (size_t c = 0; c < C; c++) out[i * C + c] *= (float)i / (float)k; fade_in = false; }
        // 補太久＝裝置停住了：慢慢淡出；有新的聲音就慢慢回來
        const float goal = patched > (size_t)GONE ? 0.f : 1.f;
        if (amp != goal || goal == 0.f) {
            const float d = (goal > amp ? 1.f : -1.f) / (float)(RATE * 0.02);
            for (size_t i = 0; i < k; i++) {
                amp = goal > amp ? std::min(goal, amp + d) : std::max(goal, amp + d);
                for (size_t c = 0; c < C; c++) out[i * C + c] *= amp;
            }
            if (amp <= 0.f && goal == 0.f) {                      // 伴奏停了、裝置停住：不是「來不及」，不用多存
                extra = extra0; hold = hold0; again = again0; calm = calm0; soft--;
                primed = false; underruns++; n = 0; r = w; frac = 0; patched = 0; amp = 1.f; return; }
        }
        const size_t used = std::min((size_t)pos, n);
        frac = pos - (double)(size_t)pos;
        r = (r + used) % cap;
        n -= used;
    }
};

}  // namespace papa
