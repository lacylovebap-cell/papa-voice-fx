// 聽伴奏判斷調（自然修音、電音用）：由 dsp.hpp 引入
// 一排調音叉（G2～C6）聽伴奏裡哪些音最響，累積起來跟 24 個大小調的樣子比對。回傳大調（小調＝它的關係大調，音階相同）。
// 只差一個音的兩個調（E 跟 B、降E 跟 降B…）最容易弄混，很多歌也真的兩個音都用 → 那個音兩種都准（mask），唱哪個就跟哪個，不會硬拉到錯的音。
#pragma once

namespace papa {

struct KeyFinder {
    static const int LO = 43, N = 42;                     // MIDI 43～84
    double sr, srd, cr[N], ci[N], nrm[N], zr[N], zi[N], h[12], hs[12];      // h＝聽很久的（45 秒）、hs＝最近的（10 秒）
    double acc = 0, lp = 0, tfr = 0, tkey = 0, heard = 0, quiet = 0, conf = 0;
    int cnt = 0, dec = 6, key = -1, mask = 0;             // mask：12 個音裡哪些准（第 0 位＝C）
    explicit KeyFinder(double s = 48000) : sr(s) {
        dec = std::max(1, (int)std::lround(s / 8000)); srd = s / dec;
        for (int k = 0; k < N; k++) {
            const double f = 440.0 * std::pow(2.0, (LO + k - 69) / 12.0), r = std::exp(-PI * f / (28.0 * srd)), w0 = 2 * PI * f / srd;
            cr[k] = r * std::cos(w0); ci[k] = r * std::sin(w0); nrm[k] = 1 - r;
        }
        reset();
    }
    void reset() {
        for (int k = 0; k < N; k++) zr[k] = zi[k] = 0;
        for (int i = 0; i < 12; i++) h[i] = hs[i] = 0;
        acc = lp = tfr = tkey = heard = quiet = conf = 0; cnt = 0; key = -1; mask = 0;
    }
    void frame() {                                        // 每 50 ms：這一刻有哪些音
        double e[N], mx = 0;
        for (int k = 0; k < N; k++) { e[k] = std::sqrt(zr[k] * zr[k] + zi[k] * zi[k]) * nrm[k]; mx = std::max(mx, e[k]); }
        if (mx < 0.0008) { quiet += 0.05; if (quiet > 4.0 && heard > 0) reset(); return; }     // 歌停了 4 秒：下一首重新判斷
        quiet = 0;
        const double d = std::pow(0.5, 0.05 / 45.0), ds = std::pow(0.5, 0.05 / 10.0);
        double c[12] = {0}, sum = 1e-9;
        for (int k = 0; k < N; k++) {
            const double a = k > 0 ? e[k - 1] : 0, b = k + 1 < N ? e[k + 1] : 0;
            if (e[k] < a || e[k] < b || e[k] < 0.06 * mx) continue;                             // 只算「尖峰」，旁邊漏過來的不算
            const double v = std::sqrt(e[k] / mx) * (k < 17 ? 1.3 : 1.0);                       // 低音（根音）重要一點
            c[(LO + k) % 12] += v; sum += v;
        }
        for (int i = 0; i < 12; i++) { h[i] = h[i] * d + c[i] / sum; hs[i] = hs[i] * ds + c[i] / sum; }
        heard += 0.05;
    }
    static int score(const double* hh, double* sc) {      // 12 個大調各有多像（小調算在它的關係大調）
        static const double MJ[12] = {5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0};
        static const double MN[12] = {5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 3.4, 2.4};
        for (int k = 0; k < 12; k++) sc[k] = -1;
        for (int k = 0; k < 12; k++) for (int m = 0; m < 2; m++) {
            double pr[12]; for (int i = 0; i < 12; i++) pr[(i + k) % 12] = m ? MN[i] : MJ[i];
            double mx = 0, mp = 0, xy = 0, xx = 1e-12, pp = 1e-12;
            for (int i = 0; i < 12; i++) { mx += hh[i] / 12; mp += pr[i] / 12; }
            for (int i = 0; i < 12; i++) { const double a = hh[i] - mx, b = pr[i] - mp; xy += a * b; xx += a * a; pp += b * b; }
            const int mj = m ? (k + 3) % 12 : k;
            sc[mj] = std::max(sc[mj], xy / std::sqrt(xx * pp));
        }
        int best = 0; for (int k = 1; k < 12; k++) if (sc[k] > sc[best]) best = k;
        return best;
    }
    void decide() {
        if (heard < 3.0) return;
        double sl[12], ss[12];
        const int bl = score(h, sl), bs = score(hs, ss);
        const int far = key < 0 ? 0 : (((bs - key) * 7) % 12 + 12) % 12;                        // 五度圈上隔幾格（1、11＝只差一個音）
        if (key < 0) key = bl;
        else if (far > 1 && far < 11 && ss[bs] > ss[key] + 0.25) { key = bs; for (int i = 0; i < 12; i++) h[i] = hs[i]; }     // 副歌轉調：最近的跟以前差很多，馬上換
        else if (sl[bl] > sl[key] + 0.05) key = bl;
        conf = sl[key];
        static const int SC[7] = {0, 2, 4, 5, 7, 9, 11};
        int m = 0; for (int i : SC) m |= 1 << ((key + i) % 12);
        if (h[(key + 6) % 12] > 0.7 * h[(key + 5) % 12]) m |= 1 << ((key + 6) % 12);            // 第四個音：原本的、升半音的都很常出現
        if (h[(key + 10) % 12] > 0.7 * h[(key + 11) % 12]) m |= 1 << ((key + 10) % 12);         // 第七個音也一樣
        mask = m;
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
