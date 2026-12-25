// 怕怕調音台 - 底層即時音訊引擎（miniaudio / WASAPI）
// 收音＋耳機同一條線（duplex），處理在音訊執行緒內完成；直播（CABLE）與伴奏各自有對時緩衝。
#ifndef NOMINMAX
#define NOMINMAX
#endif
#define MA_NO_DECODING
#define MA_NO_ENCODING
#define MA_NO_GENERATION
#define MA_NO_RESOURCE_MANAGER
#define MA_NO_NODE_GRAPH
#define MA_NO_ENGINE
#define MINIAUDIO_IMPLEMENTATION
#include "third_party/miniaudio.h"

#include "dsp.hpp"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#ifdef _WIN32
#define PAPA_API extern "C" __declspec(dllexport)
#else
#define PAPA_API extern "C" __attribute__((visibility("default")))
#endif

using namespace papa;

static const int SR = 48000;

// ---------------------------------------------------------------- 對時緩衝（單一寫入／單一讀取）
// 不夠時淡出而不是突然變 0；累積過多時用極小幅度重新取樣追上，不會整段丟棄（不會「啵」）。
// 裝置名稱括號裡的硬體名（「喇叭 (Realtek High Definition Audio)」→「Realtek High Definition Audio」）
static std::string hw_key(const char* name) {
    std::string s(name ? name : "");
    size_t a = s.rfind('('), b = s.rfind(')');
    if (a != std::string::npos && b != std::string::npos && b > a) return s.substr(a + 1, b - a - 1);
    return s;
}

// 第 2 版（修「導進來就帶電」）：舊版每個區塊都照「當下」緩衝量決定速度，兩張卡的區塊時間一錯開，
// 速度就在 ±0.5% 之間跳來跳去 → 音高每 10 毫秒抖一次（像電音／金屬感），原聲也逃不掉。
// 新版：緩衝量先平均、速度慢慢改（每秒最多 0.2%，耳朵聽不出來），內插改成三次（高音不會一閃一閃）。
// 耳機延遲拉桿 → 對時緩衝至少多留多少（樣本）：最快 24（0.5 ms）～最穩 96（2 ms）
static inline double mon_margin(double ml) { return 24.0 + ml * 72.0; }

// 問 Windows 這個裝置實際怎麼跑（只給畫面看，不影響聲音）：
//   per_ms＝現在每幾毫秒處理一次、min_ms＝這張卡的驅動「共用」最快能到幾毫秒（0＝問不到）、rate＝Windows 那邊的格式（Hz）
// 開完裝置後在同一條線上問一次。共用模式要問 Windows（IAudioClient3）；獨佔或不是 Windows 就看裝置自己的節奏。
static void dev_timing(ma_device* d, bool playback, bool excl, double& per_ms, double& min_ms, double& rate) {
    per_ms = min_ms = rate = 0;
    if (d == nullptr) return;
    const double isr = (double)(playback ? d->playback.internalSampleRate : d->capture.internalSampleRate);
    const double ip = (double)(playback ? d->playback.internalPeriodSizeInFrames : d->capture.internalPeriodSizeInFrames);
    rate = isr;
    if (isr > 0) per_ms = ip * 1000.0 / isr;
    if (excl) return;
#if defined(MA_HAS_WASAPI)
    if (d->pContext == nullptr || d->pContext->backend != ma_backend_wasapi) return;
    ma_IAudioClient* ac = (ma_IAudioClient*)(playback ? d->wasapi.pAudioClientPlayback : d->wasapi.pAudioClientCapture);
    if (ac == nullptr) return;
    ma_IAudioClient3* ac3 = nullptr;
    if (FAILED(ma_IAudioClient_QueryInterface(ac, &MA_IID_IAudioClient3, (void**)&ac3)) || ac3 == nullptr) return;
    MA_WAVEFORMATEX* pf = nullptr;
    ma_uint32 cur = 0;
    if (SUCCEEDED(ma_IAudioClient3_GetCurrentSharedModeEnginePeriod(ac3, &pf, &cur)) && pf != nullptr) {
        const double r = (double)pf->nSamplesPerSec;
        if (r > 0 && cur > 0) {
            rate = r;
            per_ms = cur * 1000.0 / r;
            ma_uint32 def = 0, fund = 0, mn = 0, mx = 0;
            if (SUCCEEDED(ma_IAudioClient3_GetSharedModeEnginePeriod(ac3, pf, &def, &fund, &mn, &mx)) && mn > 0)
                min_ms = mn * 1000.0 / r;
        }
        ma_CoTaskMemFree(d->pContext, pf);
    }
    ma_IAudioClient3_Release(ac3);
#endif
}

// ---------------------------------------------------------------- 獨佔：問 Windows 為什麼不給、幫忙打開
// 控制台「聲音」→ 裝置「內容」→「進階」那兩個勾：
//   ,3＝允許應用程式取得此裝置的獨佔控制　,4＝獨佔模式應用程式優先（Windows 預設兩個都勾）
#if defined(MA_HAS_WASAPI)
static const PROPERTYKEY PAPA_PKEY_ExclAllow = {{0xB3F8FA53, 0x0004, 0x438E, {0x90, 0x03, 0x51, 0xA4, 0x6E, 0x13, 0x9B, 0xFC}}, 3};
static const PROPERTYKEY PAPA_PKEY_ExclPrio  = {{0xB3F8FA53, 0x0004, 0x438E, {0x90, 0x03, 0x51, 0xA4, 0x6E, 0x13, 0x9B, 0xFC}}, 4};

// 這條執行緒還沒開 COM 就開一下（離開時關回去）
struct ComScope {
    ma_context* c;
    HRESULT r;
    explicit ComScope(ma_context* cc) : c(cc) { r = ma_CoInitializeEx(c, NULL, MA_COINIT_VALUE); }
    ~ComScope() { if (r == S_OK || r == S_FALSE) ma_CoUninitialize(c); }
};

// 開／關（1／0）；沒有這個值或看不懂＝-1
static int pv_flag(const MA_PROPVARIANT& v) {
    if (v.vt == VT_UI4 || v.vt == VT_I4) { ULONG x = 0; std::memcpy(&x, v.pad, sizeof x); return x ? 1 : 0; }
    if (v.vt == VT_BOOL) { short x = 0; std::memcpy(&x, v.pad, sizeof x); return x ? 1 : 0; }
    if (v.vt == VT_UI1) return v.pad[0] ? 1 : 0;
    return -1;
}
#endif

// 獨佔沒成功時問一次（只讀，不改任何東西）：allow／prio＝那兩個勾（1 勾、0 沒勾、-1 問不到）、
// fmt_hr＝用裝置自己的格式問「獨佔行不行」的原始回答（和 miniaudio 開獨佔時同一個問法；0＝沒問到）
static void excl_probe(ma_context* ctx, const ma_device_id* id, int& allow, int& prio, int& fmt_hr) {
    allow = prio = -1; fmt_hr = 0;
#if defined(MA_HAS_WASAPI)
    if (ctx == nullptr || ctx->backend != ma_backend_wasapi || id == nullptr) return;
    ComScope com(ctx);
    ma_IMMDevice* dev = nullptr;
    if (ma_context_get_MMDevice__wasapi(ctx, ma_device_type_capture, id, &dev) != MA_SUCCESS || dev == nullptr) return;
    ma_IPropertyStore* ps = nullptr;
    if (SUCCEEDED(ma_IMMDevice_OpenPropertyStore(dev, STGM_READ, &ps)) && ps != nullptr) {
        MA_PROPVARIANT v;
        ma_PropVariantInit(&v);
        if (SUCCEEDED(ma_IPropertyStore_GetValue(ps, &PAPA_PKEY_ExclAllow, &v))) { allow = pv_flag(v); ma_PropVariantClear(ctx, &v); }
        ma_PropVariantInit(&v);
        if (SUCCEEDED(ma_IPropertyStore_GetValue(ps, &PAPA_PKEY_ExclPrio, &v))) { prio = pv_flag(v); ma_PropVariantClear(ctx, &v); }
        ma_IAudioClient* ac = nullptr;
        if (SUCCEEDED(ma_IMMDevice_Activate(dev, &MA_IID_IAudioClient, CLSCTX_ALL, NULL, (void**)&ac)) && ac != nullptr) {
            ma_PropVariantInit(&v);
            if (SUCCEEDED(ma_IPropertyStore_GetValue(ps, &MA_PKEY_AudioEngine_DeviceFormat, &v))) {
                if (v.vt == MA_VT_BLOB && v.blob.pBlobData != nullptr)
                    fmt_hr = (int)ma_IAudioClient_IsFormatSupported(ac, MA_AUDCLNT_SHAREMODE_EXCLUSIVE, (MA_WAVEFORMATEX*)v.blob.pBlobData, NULL);
                ma_PropVariantClear(ctx, &v);
            }
            ma_IAudioClient_Release(ac);
        }
        ma_IPropertyStore_Release(ps);
    }
    ma_IMMDevice_Release(dev);
#else
    (void)ctx; (void)id;
#endif
}

// 把那兩個勾打開（等於在控制台勾起來；Windows 預設就是勾著的）。回傳 Windows 的回答（HRESULT，>=0＝成功）。
// Windows 規定要「系統管理員」才能改：權限不夠會回 E_ACCESSDENIED，畫面那邊會改用系統管理員小幫手再試一次。
static int excl_allow(ma_context* ctx, const ma_device_id* id) {
#if defined(MA_HAS_WASAPI)
    if (ctx == nullptr || ctx->backend != ma_backend_wasapi || id == nullptr) return (int)E_NOTIMPL;
    ComScope com(ctx);
    ma_IMMDevice* dev = nullptr;
    if (ma_context_get_MMDevice__wasapi(ctx, ma_device_type_capture, id, &dev) != MA_SUCCESS || dev == nullptr)
        return (int)HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
    ma_IPropertyStore* ps = nullptr;
    HRESULT hr = ma_IMMDevice_OpenPropertyStore(dev, STGM_READWRITE, &ps);
    if (SUCCEEDED(hr) && ps != nullptr) {
        const PROPERTYKEY* keys[2] = {&PAPA_PKEY_ExclAllow, &PAPA_PKEY_ExclPrio};
        for (int i = 0; i < 2 && SUCCEEDED(hr); i++) {
            MA_PROPVARIANT cur;
            ma_PropVariantInit(&cur);
            WORD vt = VT_UI4;                                   // 原本存的是什麼型別就用什麼型別寫回去（一般是數字 1／0）
            if (SUCCEEDED(ma_IPropertyStore_GetValue(ps, keys[i], &cur))) {
                if (cur.vt == VT_BOOL || cur.vt == VT_I4 || cur.vt == VT_UI1) vt = cur.vt;
                const bool already = pv_flag(cur) == 1;
                ma_PropVariantClear(ctx, &cur);
                if (already) continue;                          // 本來就勾著：不用動
            }
            MA_PROPVARIANT v;
            ma_PropVariantInit(&v);
            v.vt = vt;
            if (vt == VT_BOOL) { short t = -1; std::memcpy(v.pad, &t, sizeof t); }   // VARIANT_TRUE
            else if (vt == VT_UI1) v.pad[0] = 1;
            else { ULONG one = 1; std::memcpy(v.pad, &one, sizeof one); }
            const HRESULT h = ma_IPropertyStore_SetValue(ps, keys[i], &v);
            if (FAILED(h) && i == 0) hr = h;                    // 「允許獨佔」一定要成功；「優先」改不了就算了
        }
        if (SUCCEEDED(hr)) hr = ma_IPropertyStore_Commit(ps);
        ma_IPropertyStore_Release(ps);
    }
    ma_IMMDevice_Release(dev);
    return (int)hr;
#else
    (void)ctx; (void)id;
    return -1;
#endif
}

struct Ring {
    static constexpr double KP = 1e-5;     // 緩衝多 1 個樣本 → 速度差多少
    static constexpr double MAXR = 0.005;  // 速度最多差 0.5%（只有時脈差很多時才會用到）
    static constexpr double SLEW = 0.002;  // 速度每秒最多改變多少
    static constexpr double LO_TC = 6.0;   // 低點／高點記多久（秒）：最低的那一下會記住一陣子
    static const size_t EXTRA_STEP = 128;  // 斷一次就多存多少
    static const size_t SOFT_STEP = 32;    // 差一點點（拉長補上）時多存多少
    std::vector<float> buf;
    size_t cap, r = 0, w = 0, n = 0;
    double frac = 0;
    bool primed = false, fade_in = false;
    long underruns = 0;
    size_t wmax = 0;                       // 寫入一次最多幾個樣本
    double lo = 0, hi = 0, avg = 0;        // 讀取時緩衝量的低點／高點／平均（都慢慢變）
    double dr = 0;                         // 目前的速度差（ratio - 1）
    size_t extra = 0;                      // 斷過就多存一點
    double margin = 48.0;                  // 讀取時至少多留幾個樣本（耳機「最低延遲」時會調小）
    double safety = 1.0;                   // 兩邊區塊時間一樣時多留一個寫入區塊（0＝不留，延遲最低）
    double clean = 0;                      // 多久沒斷了（秒）：一直沒斷就慢慢把多存的還回來（延遲回到最低）
    size_t fail_floor = 0;                 // 上次斷掉時存的量：之後不會再降到這以下（不會「降→斷→升」一直循環啵啵）
    double fail_age = 0;
    double age = 0;                        // 開始播之後過了幾秒（剛開始的不穩不算進「會斷的地方」）
    long soft = 0;                         // 差一點點不夠時：拉長一點補上（不出聲音的洞＝不啵）
    std::mutex m;
    explicit Ring(size_t c = 1 << 16) : buf(c, 0.f), cap(c) {}
    void clear() {
        std::lock_guard<std::mutex> g(m);
        r = w = n = 0; frac = 0; primed = false; fade_in = false;
        wmax = 0; lo = hi = avg = 0; dr = 0; extra = 0; fail_floor = 0; fail_age = 0; clean = 0; soft = 0; age = 0;
    }
    void write(const float* x, size_t k) {
        std::lock_guard<std::mutex> g(m);
        if (k > wmax) wmax = k;
        if (k >= cap) { x += k - cap; k = cap; }
        if (n + k > cap) { size_t over = n + k - cap; r = (r + over) % cap; n -= over; }
        for (size_t i = 0; i < k; i++) { buf[w] = x[i]; w = (w + 1) % cap; }
        n += k;
    }
    // 讀取當下緩衝量的最低要求：這次要讀的量＋1 ms 餘裕；
    // 兩邊區塊時間剛好一樣（低點高點差不多）時，再多留一個寫入區塊（兩邊順序對調時才不會斷）
    double floor_target(size_t mcount) const {
        double spread = hi - lo;
        return (double)mcount + margin + (double)extra + safety * std::max(0.0, (double)wmax - spread);
    }
    void drop_to(size_t keep) {
        if (n <= keep) return;
        size_t d = n - keep; r = (r + d) % cap; n -= d;
    }
    inline float at(size_t i) const { return buf[i % cap]; }
    // 讀 m 個樣本；target＝呼叫的人希望的平均緩衝量（下限）
    void read(float* out, size_t mcount, size_t target) {
        std::lock_guard<std::mutex> g(m);
        const double dt = (double)mcount / SR;
        if (!primed) {
            // 開始（或斷掉重來）時一律先多存一個寫入區塊：剛開始兩邊時間還沒穩，存太少會馬上斷，
            // 而且一開始斷的那幾次會被記成「這裡會斷」，之後延遲就一直降不下來。之後控制器會慢慢收回到該有的低點。
            double S = std::max((double)target, (double)mcount + margin + (double)extra + (double)wmax);
            if ((double)n < S) { std::fill(out, out + mcount, 0.f); return; }
            primed = true; fade_in = true;   // 重新開始：慢慢淡入，不會「啵」一下
            if ((double)n > S) drop_to((size_t)S);   // 開始時存太多：先跳掉（這時還沒出聲），不用之後慢慢追
            lo = hi = avg = (double)n;
        }
        if ((double)n < (double)mcount * (1.0 + std::fabs(dr)) + 4.0 && n >= mcount * 3 / 4 + 4 && primed && !fade_in) {
            // 差一點點：把手上的聲音稍微拉長補滿這一塊（音高只低一點點、一下下），不要出現空洞
            const double ratio = (double)(n - 4) / (double)mcount;
            double pos = frac;
            for (size_t i = 0; i < mcount; i++) {
                size_t i0 = (size_t)pos; double t = pos - (double)i0;
                size_t b = r + i0 + cap;
                double y0 = at(b - 1), y1 = at(b), y2 = at(b + 1), y3 = at(b + 2);
                double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
                out[i] = (float)(((c3 * t + c2) * t + c1) * t + y1);
                pos += ratio;
            }
            size_t used = std::min((size_t)pos, n);
            frac = pos - (double)(size_t)pos;
            r = (r + used) % cap; n -= used;
            soft++;
            if (age > 8.0) fail_floor = std::max(fail_floor, extra + SOFT_STEP);
            extra = std::min<size_t>(std::max(extra + SOFT_STEP, fail_floor), 1536);
            clean = 0; fail_age = 0;
            return;
        }
        if ((double)n < (double)mcount * (1.0 + std::fabs(dr)) + 4.0) {
            size_t k = std::min(n > 0 ? n - 1 : 0, mcount);
            for (size_t i = 0; i < k; i++) { out[i] = buf[r] * (1.f - (float)i / (float)std::max<size_t>(k, 1)); r = (r + 1) % cap; }
            n -= k;
            std::fill(out + k, out + mcount, 0.f);
            underruns++;
            primed = false;
            extra = std::min<size_t>(extra + EXTRA_STEP, 1536);
            if (age > 8.0) fail_floor = std::max(fail_floor, extra);
            clean = 0; fail_age = 0;
            return;
        }
        clean += dt; fail_age += dt;
        age += dt;
        if (fail_age > 30.0 && fail_floor > 0) { fail_floor -= std::min<size_t>(fail_floor, 16); fail_age = 0; }   // 30 秒都沒事才再試低一點點
        if (clean > 5.0 && extra > fail_floor) { extra -= std::min<size_t>(extra - fail_floor, 16); clean = 0; }
        double S = std::max((double)target, floor_target(mcount));
        if ((double)n > 4.0 * S + 2.0 * (double)wmax + (double)mcount) {   // 累積太多（裝置卡住後一次湧進來）：跳過
            drop_to((size_t)S);
            lo = hi = avg = (double)n;
        }
        double x = (double)n;
        double a2 = 1.0 - std::exp(-dt / LO_TC), a5 = 1.0 - std::exp(-dt / 0.5);
        lo = x < lo ? x : lo + (x - lo) * a2;     // 低點：往下立刻跟，往上慢慢跟
        hi = x > hi ? x : hi + (x - hi) * a2;
        avg += (x - avg) * a5;
        double e = std::min(avg - (double)target, lo - floor_target(mcount));
        double want = std::max(-MAXR, std::min(MAXR, KP * e));
        double step = SLEW * dt;
        dr += std::max(-step, std::min(step, want - dr));
        const double ratio = 1.0 + dr;
        double pos = frac;
        for (size_t i = 0; i < mcount; i++) {
            size_t i0 = (size_t)pos;
            double t = pos - (double)i0;
            size_t b = r + i0 + cap;               // +cap：往前一格（i0-1）也不會變負數
            double y0 = at(b - 1), y1 = at(b), y2 = at(b + 1), y3 = at(b + 2);
            double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
            out[i] = (float)(((c3 * t + c2) * t + c1) * t + y1);
            pos += ratio;
        }
        if (fade_in) { for (size_t i = 0; i < mcount; i++) out[i] *= (float)i / (float)mcount; fade_in = false; }
        size_t used = std::min((size_t)pos, n);
        frac = pos - (double)(size_t)pos;
        r = (r + used) % cap;
        n -= used;
    }
};

// ---------------------------------------------------------------- 引擎
struct Engine {
    ma_context ctx;
    bool ctx_ok = false;
    bool use_null = false;
    ma_device main_dev, cable_dev, bgm_dev;
    bool main_on = false, cable_on = false, bgm_on_dev = false;
    std::atomic<bool> running{false};
    VoiceFx* fx = nullptr;
    int block = 128;
    double window_ms = 15.0;

    // 參數（介面執行緒寫入，音訊執行緒在區塊開頭套用）
    std::mutex pm;
    std::vector<std::pair<std::string, double>> pending;
    double g_inp = 1, g_mon = 1, g_dry = 0, g_out = 1, g_bgm = 0.8;
    double g_master = 1;   // 總音量：直播、錄音、耳機一起（三個永遠一樣大）
    // 🎤 去人聲（伴奏有原唱時）：中間的人聲左右相減消掉，低音（鼓、貝斯，通常也在中間）用低通補回來
    std::atomic<double> vocal_cut{0.0};
    Biquad vc_lp1{BQ_LP, 160, 48000, 0, 0.707}, vc_lp2{BQ_LP, 160, 48000, 0, 0.707};
    std::atomic<double> vc_pan{0.0};     // 原唱在哪裡：-1 左、0 正中間、+1 右（細調用）
    // 人聲位置偵測（300～3500 Hz，人聲最多的地方）：左右能量、左右有多像
    Biquad an_hl{BQ_HP, 300, 48000, 0, 0.707}, an_hr{BQ_HP, 300, 48000, 0, 0.707};
    Biquad an_ll{BQ_LP, 3500, 48000, 0, 0.707}, an_lr{BQ_LP, 3500, 48000, 0, 0.707};
    double an_ll2 = 0, an_rr2 = 0, an_lr2 = 0;
    std::atomic<double> an_bal{0.0}, an_corr{0.0};
    bool mon_excl = false, mon_excl_on = false;   // 🎧 耳機獨佔：其他程式不能用這個耳機孔，換最低延遲
    bool in_excl = false, in_excl_on = false;     // 🎤 麥克風獨佔：其他程式不能直接用這支麥克風（直播 App 走虛擬線不受影響）
    // Windows 實際給的節奏（畫面上顯示「獨佔／快速共用／一般共用 每幾 ms」用）
    double in_per_ms = 0, in_min_ms = 0, in_rate = 0, mon_per_ms = 0, mon_min_ms = 0, mon_rate = 0;
    int in_excl_err = 0, mon_excl_err = 0;        // 獨佔沒成功的原因（miniaudio 的錯誤碼；0＝沒試或成功）
    // 獨佔沒成功時問 Windows 的結果：「允許獨佔」「獨佔優先」兩個勾（1／0／-1 問不到）＋試獨佔的原始回答
    int in_ex_allow = -1, in_ex_prio = -1, in_ex_hr = 0, mon_ex_allow = -1, mon_ex_prio = -1, mon_ex_hr = 0;
    ma_device_id in_id{}, mon_id{};               // 這次開的麥克風、耳機是哪一個（幫忙打開獨佔時用）
    bool in_id_ok = false, mon_id_ok = false;
    double mon_lat = 0.5;  // 耳機延遲：0＝最低延遲（可能偶爾啵）～1＝最穩（只影響不同聲卡時的耳機）
    double g_monbgm = 1;   // 只有耳機裡的伴奏大小（方便抓節拍），直播和錄音不變
    double g_monrv = 1;    // 只有耳機裡的混響大小（混響會拖拍，可以自己聽小一點），直播和錄音不變
    bool bgm_on = true;
    double bgm_trim_ms = 0;
    double duck = 0, duck_db = 0;   // 伴奏避讓：唱歌時伴奏自動讓開（最多 6 dB）
    // 試聽：0＝耳機原本　1＝直播 App（單聲道）　2＝手機外放（單聲道＋小喇叭）。只影響耳機，直播不變
    int mon_mode = 0;
    Biquad phone_sim[4] = {Biquad(BQ_HP, 380, SR, 0, 0.8), Biquad(BQ_HP, 380, SR, 0, 0.8),
                           Biquad(BQ_PEAKING, 2800, SR, 4.0, 1.0), Biquad(BQ_LP, 9000, SR, 0, 0.7)};
    double test_tone_hz = 0, test_tone_ph = 0;   // 測試用：用合成音代替麥克風

    Ring cable_ring{1 << 16};
    Ring bgm_ring{1 << 16};
    // 麥克風和耳機在不同聲卡（例：麥克風 G3、耳機主機板 Realtek）：兩張卡的時鐘不一樣，
    // 綁成同一條線會慢慢差開，每隔一陣子「啵」一聲。這時改成分開：耳機那條有自己的對時緩衝（會自動微調速度）。
    bool sep_mode = false, force_sep = false;
    ma_device mon_dev{};
    bool mon_on = false;
    Ring mon_ring_l{1 << 16}, mon_ring_r{1 << 16};
    size_t mon_target = 256;
    std::atomic<long> mon_underruns{0};
    std::vector<float> sep_out = std::vector<float>(32768), sep_l = std::vector<float>(16384), sep_r = std::vector<float>(16384);
    size_t cable_target = 256;
    // 伴奏對時緩衝：跟著「耳機那條每次要多少」和「伴奏每次送來多少」自動加大。
    // 耳機用主機板 Realtek 時每次常是 480 個樣本（10 ms），只留 3 個小區塊的緩衝會一直斷（聽起來卡卡的）。
    size_t bgm_target = 384;
    double bgm_gate = 0;   // 伴奏雜訊門：伴奏幾乎沒聲音時（裝置的底噪、嗡嗡聲）直接靜音
    std::atomic<int> bgm_in_max{0};
    std::atomic<long> bgm_underruns{0};
    std::vector<double> bgm_fifo;  // 伴奏延後用
    size_t bgm_fifo_len = 0;
    long bgm_comp = 0;
    double bgm_comp_live = 0;   // 跟著耳機現在真正的延遲慢慢走（耳機延遲拉桿、獨佔都會改到）

    Limiter lim_out{SR}, lim_mon{SR};
    std::vector<float> tmp_in, tmp_y, tmp_bg, tmp_mon, tmp_out;
    std::vector<double> d_om, d_mon, d_bgmix;
    std::vector<float> cable_tmp = std::vector<float>(16384), bgm_tmp = std::vector<float>(16384);
    void ensure(int frames) {
        if ((int)tmp_in.size() < frames) {
            tmp_in.resize(frames); tmp_y.resize(frames); tmp_bg.resize(frames); tmp_mon.resize(frames); tmp_out.resize(frames);
            d_om.resize(frames); d_mon.resize(frames); d_bgmix.resize(frames);
        }
    }

    // 狀態
    std::atomic<double> lv_inp{0}, lv_mon{0}, lv_out{0}, lv_bgm{0}, lv_bgm_cap{0};
    std::atomic<double> info[6];
    std::atomic<double> in_clip{0};
    std::atomic<long> xruns{0}, errors{0};
    double latency_ms = 0;
    KeyFinder keyf;            // 聽伴奏判斷調（只在伴奏那條線用）
    std::atomic<int> bgm_key{-1};      // 調＋哪些音准：key | mask << 8（一次寫好，不會讀到一半新一半舊）；-1＝還不知道
    double mon_fill = 0;       // 耳機對時緩衝平均存了幾個樣本（算即時延遲用）
    double lat_fixed = 0;      // 延遲裡固定的部分（收音＋耳機裝置＋處理）
    std::chrono::steady_clock::time_point t_start;

    // 錄音／回放
    std::vector<float> rec_wet, rec_dry, rec_voice, rec_bgm;   // 直播混音／原聲／處理後人聲／伴奏（分開存才能事後對齊）
    std::atomic<size_t> rec_n{0};
    std::atomic<bool> recording{false};
    std::atomic<bool> rec_busy{false};      // 聲音那條線正在寫錄音（停錄音後要等它寫完，才能拿去存或放掉記憶體）
    void wait_rec_idle() {
        for (int i = 0; i < 200 && rec_busy.load(); i++) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    size_t rec_max = (size_t)SR * 60 * 5;
    // 錄滿 5 分鐘不停：換到備用的一組繼續錄（不會漏），錄滿的那段等程式拿去放進清單
    std::vector<float> sp_wet, sp_dry, sp_voice, sp_bgm;
    std::atomic<bool> spare_ok{false}, done_ready{false};
    size_t done_len = 0;
    std::mutex rec_m;
    size_t rec_len = 0;
    std::vector<float> play_buf;
    std::mutex play_m;          // 換播放內容（拉進度條）時，不能讓聲音那條線剛好在讀舊的那塊（會當掉）
    std::atomic<bool> playing{false};
    size_t play_pos = 0;
    int play_which = 0;

    std::string last_error;

    Engine() { for (auto& a : info) a.store(0); }

    bool init_ctx() {
        if (ctx_ok) return true;
        ma_context_config cc = ma_context_config_init();
        ma_backend nullb[1] = {ma_backend_null};
#ifdef _WIN32
        ma_backend wb[1] = {ma_backend_wasapi};
        ma_result r = use_null ? ma_context_init(nullb, 1, &cc, &ctx) : ma_context_init(wb, 1, &cc, &ctx);
#else
        ma_result r = ma_context_init(use_null ? nullb : nullptr, use_null ? 1 : 0, &cc, &ctx);
#endif
        if (r != MA_SUCCESS) { last_error = std::string("無法開啟音訊系統：") + ma_result_description(r); return false; }
        ctx_ok = true;
        return true;
    }
    void uninit_ctx() { if (ctx_ok) { ma_context_uninit(&ctx); ctx_ok = false; } }

    // 聲音那條線上不配置／釋放記憶體（會等 Windows 的記憶體鎖 → 偶爾卡一下）：兩個預先留好空間的清單互換
    std::vector<std::pair<std::string, double>> pend_work;
    void apply_pending() {
        if (!pm.try_lock()) return;
        if (pending.empty()) { pm.unlock(); return; }
        pend_work.swap(pending);
        pm.unlock();
        for (auto& kv : pend_work) set_now(kv.first, kv.second);
        pend_work.clear();          // 只清內容、保留空間（下次互換回去不用再配置）
    }

    void set_now(const std::string& k, double v) {
        if (k == "force_sep") force_sep = v > 0.5;   // 測試用：同一張卡也用分開模式
        else if (k == "g_inp") g_inp = v;
        else if (k == "g_mon") g_mon = v;
        else if (k == "g_dry") g_dry = v;
        else if (k == "g_out") g_out = v;
        else if (k == "g_master") g_master = v;
        else if (k == "g_monbgm") g_monbgm = v;
        else if (k == "g_vocalcut") vocal_cut.store(std::max(0.0, std::min(1.0, v)));
        else if (k == "g_vcpan") vc_pan.store(std::max(-1.0, std::min(1.0, v)));
        else if (k == "mon_excl") mon_excl = v > 0.5;
        else if (k == "in_excl") in_excl = v > 0.5;
        else if (k == "g_monlat") {
            double nv = std::max(0.0, std::min(1.0, v));
            if (nv < mon_lat - 0.05) {   // 往「最快」拉：之前為了穩多留的先拿掉，重新找最低又不啵的位置
                mon_target = (size_t)block * 2;
                for (Ring* rg : {&mon_ring_l, &mon_ring_r}) { rg->fail_floor = 0; rg->extra = 0; }
            }
            mon_lat = nv;
        }
        else if (k == "g_monrv") g_monrv = v;
        else if (k == "g_bgm") g_bgm = v;
        else if (k == "bgm_on") bgm_on = v > 0.5;
        else if (k == "bgm_trim_ms") bgm_trim_ms = v;
        else if (k == "duck") duck = v;
        else if (k == "mon_mode") mon_mode = std::max(0, std::min(2, (int)v));
        else if (k == "test_tone_hz") test_tone_hz = v;
        else if (fx) {
            TunerParams& t = fx->tuner.p;
            FxParams& p = fx->p;
            bool sc = false;
            if (k == "mode") t.mode = (int)v;
            else if (k == "key") { t.key = (int)v; sc = true; }
            else if (k == "scale") { t.scale = (int)v; sc = true; }
            else if (k == "strength") t.strength = v;
            else if (k == "speed") t.speed = v;
            else if (k == "shift") t.shift = v;
            else if (k == "robot") t.robot = v;
            else if (k == "flex") t.flex = v; else if (k == "tol") t.tol = v;
            else if (k == "humanize") t.humanize = v;
            else if (k == "sticky") t.sticky = v;
            else if (k == "predict") t.predict = v;
            else if (k == "vibrato") t.vibrato = v;
            else if (k == "phone") p.phone = v > 0.5;
            else if (k == "phone_dist") p.phone_dist = v;
            else if (k == "machine") p.machine = v > 0.5;
            else if (k == "eq_lo") p.eq_lo = v;
            else if (k == "eq_mid") p.eq_mid = v;
            else if (k == "eq_hi") p.eq_hi = v;
            else if (k == "comp") p.comp = v;
            else if (k == "card") p.card = v > 0.5;
            else if (k == "electro_fx") p.electro_fx = v;
            else if (k == "color") p.color = (int)v;
            else if (k == "deess") p.deess = v;
            else if (k == "metal") p.metal = v;
            else if (k == "robot_fx") p.robot_fx = v;
            else if (k == "loud") p.loud = v;
            else if (k == "clarity") p.clarity = v;
            else if (k == "thick") p.thick = v;
            else if (k == "widen") p.widen = v;
            else if (k == "gate") p.gate = v; else if (k == "dehum") p.dehum = v > 0.5;
            else if (fx->set_reverb_key(k, v)) return;
            if (sc) fx->tuner.update_scale();
            fx->apply();
        }
    }

    // ---- 主處理（在收音＋耳機那條線的回呼裡）
    void process(const float* in, float* out_stereo, int frames) {
        apply_pending();
        ensure(frames);
        float pk_in = 0;
        for (int i = 0; i < frames; i++) {
            float v = in ? in[i] : 0.f;
            if (test_tone_hz > 0) {
                test_tone_ph += 2 * PI * test_tone_hz / SR;
                if (test_tone_ph > 2 * PI) test_tone_ph -= 2 * PI;
                v = (float)(0.3 * std::sin(test_tone_ph) + 0.15 * std::sin(2 * test_tone_ph));
            }
            pk_in = std::max(pk_in, std::fabs(v));
            tmp_in[i] = (float)(v * g_inp);
            tmp_y[i] = tmp_in[i];
        }
        lv_inp.store(pk_in);
        if (pk_in > 0.97f) in_clip.store(1.0); else in_clip.store(in_clip.load() * 0.995);

        const int bk = bgm_key.load(); fx->tuner.key_bgm = bk < 0 ? -1 : bk & 255; fx->tuner.mask_bgm = bk < 0 ? 0 : bk >> 8;
        fx->process(tmp_y.data(), frames);
        const Tuner& t = fx->tuner;
        info[0].store(t.f);
        info[1].store(t.voiced ? t.det : -1);
        info[2].store((t.voiced && t.p.mode != M_OFF) ? t.target : -1);
        info[3].store(t.the_key());
        info[4].store(t.cur);
        info[5].store(fx->deesser.reduced);

        // 伴奏（不經過任何變音）
        bool have_bgm = bgm_on_dev;
        float pk_bgm = 0;
        if (have_bgm) {
            size_t need_t = std::max<size_t>({(size_t)block * 3, (size_t)frames * 2 + (size_t)bgm_in_max.load(), bgm_target});
            bgm_target = std::min<size_t>(need_t, (size_t)SR / 5);
            long before = bgm_ring.underruns;
            bgm_ring.read(tmp_bg.data(), frames, bgm_target);
            if (bgm_ring.underruns > before) {
                bgm_underruns++;
                if (bgm_target < (size_t)SR / 10) bgm_target += (size_t)std::max(block, frames);   // 還是不夠：再多存一點
            }
            // 伴奏雜訊門：比 -54 dB 還小＝沒在放歌，只剩裝置的底噪／嗡嗡聲 → 慢慢靜音；一放歌立刻打開
            double ss = 0;
            for (int i = 0; i < frames; i++) ss += (double)tmp_bg[i] * tmp_bg[i];
            double lvl = std::sqrt(ss / std::max(1, frames));
            double g0 = bgm_gate;
            bgm_gate = lvl > 0.002 ? 1.0 : bgm_gate * std::exp(-(double)frames / (SR * 0.15));
            float gb = bgm_on ? (float)g_bgm : 0.f;
            for (int i = 0; i < frames; i++) {
                float gg = (float)(g0 + (bgm_gate - g0) * (i + 1) / frames);
                tmp_bg[i] *= gb * gg; pk_bgm = std::max(pk_bgm, std::fabs(tmp_bg[i]));
            }
        } else std::fill(tmp_bg.begin(), tmp_bg.begin() + frames, 0.f);
        lv_bgm.store(pk_bgm);

        // 直播用的伴奏要延後「一圈延遲」才會和人聲對齊。
        // 怕怕是跟著「耳機裡的伴奏」唱：人聲比伴奏晚了「收音＋處理＋耳機輸出」那麼多。
        // 耳機那段現在會變（拉桿、獨佔、緩衝自己調），所以跟著實際的值走，差超過 1.5 ms 才慢慢改。
        {
            double live = lat_fixed - (double)block + (sep_mode ? mon_ring_l.avg : 0.0) + (double)block;
            if (bgm_comp_live <= 0) bgm_comp_live = live;
            bgm_comp_live += (live - bgm_comp_live) * (1.0 - std::exp(-(double)frames / (SR * 3.0)));
            double d = bgm_comp_live - (double)bgm_comp;
            if (std::fabs(d) > 72.0) bgm_comp += (long)(d > 0 ? std::min(d, 24.0) : std::max(d, -24.0));
        }
        size_t want = (size_t)std::max(0.0, (double)bgm_comp + bgm_trim_ms * SR / 1000.0);
        size_t need = want + frames;
        if (need + frames + 1 > bgm_fifo.size()) { need = bgm_fifo.size() - frames - 1; want = need - frames; }
        // bgm_fifo 當作線性佇列：[0, bgm_fifo_len) 有效（開始時已配好 1 秒）
        for (int i = 0; i < frames; i++) bgm_fifo[bgm_fifo_len + i] = tmp_bg[i];
        bgm_fifo_len += frames;
        if (bgm_fifo_len < need) {   // 不夠：前面補 0
            size_t pad = need - bgm_fifo_len;
            std::memmove(bgm_fifo.data() + pad, bgm_fifo.data(), sizeof(double) * bgm_fifo_len);
            std::fill(bgm_fifo.begin(), bgm_fifo.begin() + pad, 0.0);
            bgm_fifo_len = need;
        } else if (bgm_fifo_len > need) {   // 太多：丟掉最舊的
            size_t drop = bgm_fifo_len - need;
            std::memmove(bgm_fifo.data(), bgm_fifo.data() + drop, sizeof(double) * need);
            bgm_fifo_len = need;
        }
        // 取出最前面的 frames 個
        std::vector<double>& F = bgm_fifo;
        double* bg_mix = d_bgmix.data();
        for (int i = 0; i < frames; i++) bg_mix[i] = F[i];
        std::memmove(F.data(), F.data() + frames, sizeof(double) * (bgm_fifo_len - frames));
        bgm_fifo_len -= frames;

        // 伴奏避讓：依人聲大小把伴奏壓低一點（直播和耳機用同一個量，兩邊都對齊）
        {
            double ev = 0;
            for (int i = 0; i < frames; i++) ev += tmp_y[i] * tmp_y[i];
            double vdb = 20 * std::log10(std::sqrt(ev / std::max(1, frames)) + 1e-9);
            double k = std::min(1.0, std::max(0.0, (vdb + 45.0) / 20.0));
            double want = -6.0 * duck * k;
            double tau = want < duck_db ? 0.02 : 0.3;
            double nw = duck_db + (want - duck_db) * (1 - std::exp(-frames / (SR * tau)));
            if (std::fabs(nw) > 1e-4 || std::fabs(duck_db) > 1e-4) {
                for (int i = 0; i < frames; i++) {
                    double g = std::pow(10.0, (duck_db + (nw - duck_db) * (i + 1) / frames) / 20);
                    bg_mix[i] *= g;
                    tmp_bg[i] = (float)(tmp_bg[i] * g);
                }
            }
            duck_db = nw;
        }
        // 直播輸出
        double* om = d_om.data();
        for (int i = 0; i < frames; i++) om[i] = (tmp_y[i] * g_out + bg_mix[i]) * g_master;
        lim_out.process(om, frames);
        float pk_out = 0;
        for (int i = 0; i < frames; i++) { tmp_out[i] = (float)om[i]; pk_out = std::max(pk_out, std::fabs(tmp_out[i])); }
        lv_out.store(cable_on ? pk_out : 0.0);
        if (cable_on) cable_ring.write(tmp_out.data(), frames);

        // 錄音（錄直播出去的聲音＋原聲）
        if (recording.load()) {
          rec_busy.store(true);
          if (recording.load()) {          // 再看一次：程式那邊剛按停的話就不寫（它會等這裡寫完才拿資料）
            size_t n0 = rec_n.load();
            const size_t cap_n = std::min(std::min(rec_wet.size(), rec_dry.size()), std::min(rec_voice.size(), rec_bgm.size()));
            size_t k = std::min((size_t)frames, cap_n - std::min(cap_n, n0));
            for (size_t i = 0; i < k; i++) {
                rec_wet[n0 + i] = tmp_out[i]; rec_dry[n0 + i] = tmp_in[i];
                rec_voice[n0 + i] = (float)(tmp_y[i] * g_out * g_master); rec_bgm[n0 + i] = (float)(bg_mix[i] * g_master);
            }
            rec_n.store(n0 + k);
            if (k < (size_t)frames && cap_n > 0 && spare_ok.load() && !done_ready.load() && rec_m.try_lock()) {
                rec_wet.swap(sp_wet); rec_dry.swap(sp_dry); rec_voice.swap(sp_voice); rec_bgm.swap(sp_bgm);
                done_len = n0 + k;
                spare_ok.store(false);
                done_ready.store(true);
                size_t r = (size_t)frames - k;
                for (size_t i = 0; i < r; i++) {
                    size_t j = k + i;
                    rec_wet[i] = tmp_out[j]; rec_dry[i] = tmp_in[j];
                    rec_voice[i] = (float)(tmp_y[j] * g_out * g_master); rec_bgm[i] = (float)(bg_mix[j] * g_master);
                }
                rec_n.store(r);
                rec_m.unlock();
            }
          }
          rec_busy.store(false);
        }

        // 耳機
        double* mon = d_mon.data();
        if (playing.load()) {
            // 回放＝存檔的聲音（耳機音量最多 100%，不會比存出來的檔案大聲）
            std::unique_lock<std::mutex> lk(play_m, std::try_to_lock);
            if (lk.owns_lock() && playing.load()) {
                double g_play = std::min(g_mon, 1.0);
                const size_t pn = play_buf.size();
                for (int i = 0; i < frames; i++) {
                    mon[i] = play_pos < pn ? play_buf[play_pos] * g_play : 0.0;
                    play_pos++;
                }
                if (play_pos >= pn) playing.store(false);
            } else {
                std::fill(mon, mon + frames, 0.0);    // 正在換內容：這一小段先安靜
            }
        } else {
            // 耳機＝和直播／錄音完全一樣的混音（一樣的人聲、伴奏、總音量），耳機音量只能調小
            double gm = std::min(g_mon, 1.0);
            double rcut = 1.0 - g_monrv;                     // 耳機混響：從人聲裡拿掉一部分混響
            bool has_rv = std::fabs(rcut) > 1e-6 && (int)fx->rv_wet.size() >= frames;
            const float* rw = has_rv ? fx->rv_wet.data() : nullptr;
            for (int i = 0; i < frames; i++) {
                double v = tmp_y[i] - (has_rv ? rcut * rw[i] : 0.0);
                mon[i] = (v * g_out + tmp_bg[i] * g_monbgm) * g_master * gm + tmp_in[i] * g_dry * gm;
            }
        }
        if (mon_mode == 2) {   // 手機外放：小喇叭沒有低音、中高音突出
            for (int i = 0; i < frames; i++) {
                double v = mon[i];
                for (auto& b : phone_sim) v = b.tick(v);
                mon[i] = v * 1.4;
            }
        } else for (auto& b : phone_sim) b.reset();
        lim_mon.process(mon, frames);
        float pk_mon = 0;
        const float* sd = fx->side.data();
        bool use_side = mon_mode == 0 && !playing.load() && (int)fx->side.size() >= frames;
        for (int i = 0; i < frames; i++) {
            float v = (float)mon[i];
            pk_mon = std::max(pk_mon, std::fabs(v));
            float w = use_side ? (float)((sd[i] - (1.0 - g_monrv) * (fx->rv_side.size() > (size_t)i ? fx->rv_side[i] : 0.f)) * g_out * g_master * std::min(g_mon, 1.0)) : 0.f;   // 混響左右寬度（只有耳機聽得到）
            out_stereo[2 * i] = std::max(-1.f, std::min(1.f, v + w));
            out_stereo[2 * i + 1] = std::max(-1.f, std::min(1.f, v - w));
        }
        lv_mon.store(pk_mon);
    }

    static void main_cb(ma_device* d, void* out, const void* in, ma_uint32 frames) {
        no_denormals();
        Engine* e = (Engine*)d->pUserData;
        try {
            e->process((const float*)in, (float*)out, (int)frames);
        } catch (...) {
            e->errors++;
            std::memset(out, 0, sizeof(float) * 2 * frames);
        }
    }
    // 分開模式：麥克風那張卡收到聲音就處理，耳機的聲音先放進對時緩衝
    static void cap_cb(ma_device* d, void*, const void* in, ma_uint32 frames) {
        Engine* e = (Engine*)d->pUserData;
        if (e->sep_out.size() < 2 * (size_t)frames) return;
        float* o = e->sep_out.data();
        try {
            e->process((const float*)in, o, (int)frames);
        } catch (...) {
            e->errors++;
            std::memset(o, 0, sizeof(float) * 2 * frames);
        }
        for (ma_uint32 i = 0; i < frames; i++) { e->sep_l[i] = o[2 * i]; e->sep_r[i] = o[2 * i + 1]; }
        e->mon_ring_l.write(e->sep_l.data(), frames);
        e->mon_ring_r.write(e->sep_r.data(), frames);
    }
    static void mon_cb(ma_device* d, void* out, const void*, ma_uint32 frames) {
        no_denormals();
        Engine* e = (Engine*)d->pUserData;
        float* o = (float*)out;
        if (e->cable_tmp.size() < frames) { std::memset(out, 0, sizeof(float) * 2 * frames); return; }
        // 耳機延遲：拉桿越低，對時緩衝留越少（嘴巴→耳朵越快）
        const double ml = e->mon_lat;
        for (Ring* rg : {&e->mon_ring_l, &e->mon_ring_r}) { rg->margin = mon_margin(ml); rg->safety = ml; }
        size_t need = ml < 0.5 ? (size_t)frames
                               : std::max<size_t>(e->mon_target, (size_t)frames + (size_t)e->block);
        long before = e->mon_ring_l.underruns;
        e->mon_ring_l.read(e->sep_l.data() + 8192, frames, need);
        e->mon_ring_r.read(e->sep_r.data() + 8192, frames, need);
        if (e->mon_ring_l.underruns > before) {
            e->mon_underruns++;
            if (e->mon_target < (size_t)e->block * 12) e->mon_target += e->block;
        }
        e->mon_fill = e->mon_ring_l.avg;
        for (ma_uint32 i = 0; i < frames; i++) { o[2 * i] = e->sep_l[8192 + i]; o[2 * i + 1] = e->sep_r[8192 + i]; }
    }
    static void cable_cb(ma_device* d, void* out, const void*, ma_uint32 frames) {
        no_denormals();
        Engine* e = (Engine*)d->pUserData;
        float* o = (float*)out;
        if (e->cable_tmp.size() < frames) { std::memset(out, 0, sizeof(float) * 2 * frames); return; }
        float* y = e->cable_tmp.data();
        long before = e->cable_ring.underruns;
        e->cable_ring.read(y, frames, e->cable_target);
        if (e->cable_ring.underruns > before && e->cable_target < (size_t)e->block * 12) e->cable_target += e->block;
        for (ma_uint32 i = 0; i < frames; i++) { o[2 * i] = y[i]; o[2 * i + 1] = y[i]; }
    }
    static void bgm_cb(ma_device* d, void*, const void* in, ma_uint32 frames) {
        no_denormals();
        Engine* e = (Engine*)d->pUserData;
        const float* x = (const float*)in;
        if (e->bgm_tmp.size() < frames) return;
        if ((int)frames > e->bgm_in_max.load()) e->bgm_in_max.store((int)frames);
        float* m = e->bgm_tmp.data();
        float pk = 0;
        const double vc = e->vocal_cut.load(), pan = e->vc_pan.load();
        const double gl = std::min(1.0, 1.0 - pan), gr = std::min(1.0, 1.0 + pan);   // 原唱在左右的大小 → 交叉相減剛好消掉
        const double a = 1.0 - std::exp(-1.0 / (SR * 1.5));
        for (ma_uint32 i = 0; i < frames; i++) {
            double L = x[2 * i], R = x[2 * i + 1], mid = 0.5 * (L + R);
            double low = e->vc_lp2.tick(e->vc_lp1.tick(mid));          // 一直算（切換時不會啵）
            double v = mid;
            if (vc > 0.001) v = (1.0 - vc) * mid + vc * (0.5 * (gr * L - gl * R) * 1.4 + low);
            m[i] = (float)v; pk = std::max(pk, std::fabs(m[i]));
            double bl = e->an_ll.tick(e->an_hl.tick(L)), br = e->an_lr.tick(e->an_hr.tick(R));
            e->an_ll2 += (bl * bl - e->an_ll2) * a; e->an_rr2 += (br * br - e->an_rr2) * a; e->an_lr2 += (bl * br - e->an_lr2) * a;
        }
        double sl = std::sqrt(e->an_ll2), sr2 = std::sqrt(e->an_rr2);
        if (sl + sr2 > 1e-5) {
            e->an_bal.store((sr2 - sl) / (sr2 + sl));
            e->an_corr.store(e->an_lr2 / std::max(1e-12, std::sqrt(e->an_ll2 * e->an_rr2)));
        }
        e->lv_bgm_cap.store(pk);
        e->bgm_ring.write(m, frames);
        e->keyf.feed(x, (int)frames);              // 聽伴奏判斷調（自然修音、電音用）
        e->bgm_key.store(e->keyf.use_key() < 0 ? -1 : e->keyf.key | e->keyf.mask << 8);
    }

    // ---- 裝置
    bool devices(ma_device_info** pb, ma_uint32* nb, ma_device_info** cp, ma_uint32* nc) {
        if (!init_ctx()) return false;
        return ma_context_get_devices(&ctx, pb, nb, cp, nc) == MA_SUCCESS;
    }

    int start(int in_idx, int mon_idx, int out_idx, int bgm_idx, int blk, double win_ms, int exclusive) {
        stop();
        last_error.clear();
        ma_device_info *pb, *cp; ma_uint32 nb, nc;
        if (!devices(&pb, &nb, &cp, &nc)) { if (last_error.empty()) last_error = "讀取裝置失敗"; return -1; }
        if (in_idx < 0 || in_idx >= (int)nc || mon_idx < 0 || mon_idx >= (int)nb) { last_error = "裝置編號無效（請按「重新尋找裝置」）"; return -2; }
        block = std::max(32, blk);
        window_ms = win_ms;
        delete fx;
        fx = new VoiceFx(SR, window_ms);
        {   // 先套用開始前就設定好的參數
            std::lock_guard<std::mutex> g(pm);
            for (auto& kv : pending) set_now(kv.first, kv.second);
            pending.clear();
        }
        for (auto& kv : saved) set_now(kv.first, kv.second);
        lim_out = Limiter(SR); lim_mon = Limiter(SR);
        cable_ring.clear(); bgm_ring.clear();
        cable_target = (size_t)block * 2;
        bgm_target = (size_t)block * 3; bgm_in_max = 0; bgm_underruns = 0;
        bgm_fifo.assign((size_t)SR, 0.0); bgm_fifo_len = 0;
        xruns = 0; errors = 0;
        // 錄音用的記憶體（4 軌 × 5 分鐘 ≈ 230 MB）改成按「錄音」才配置，平常不佔
        pending.reserve(512); pend_work.reserve(512);
        ensure(8192);
        fx->t1.resize(8192); fx->t2.resize(8192);

        // 同一張聲卡嗎？用名稱括號裡的硬體名比較（例：「五星級的 (Tenlamp G3 SoundCard)」）
        sep_mode = force_sep || hw_key(cp[in_idx].name) != hw_key(pb[mon_idx].name);
        in_id = cp[in_idx].id; in_id_ok = true;
        mon_id = pb[mon_idx].id; mon_id_ok = true;
        in_ex_allow = in_ex_prio = mon_ex_allow = mon_ex_prio = -1; in_ex_hr = mon_ex_hr = 0;
        in_excl_err = mon_excl_err = 0;
        keyf.reset(); bgm_key.store(-1);
        mon_ring_l.clear(); mon_ring_r.clear();
        mon_target = (size_t)block * 2; mon_underruns = 0;
        if (sep_mode) {
            ma_device_config m = ma_device_config_init(ma_device_type_playback);
            m.sampleRate = SR;
            m.periodSizeInFrames = (ma_uint32)block;
            m.performanceProfile = ma_performance_profile_low_latency;
            m.wasapi.usage = ma_wasapi_usage_pro_audio;   // Windows「專業音訊」排程：電腦忙時聲音那條線先跑，比較不會啵
            m.playback.pDeviceID = &pb[mon_idx].id;
            m.playback.format = ma_format_f32; m.playback.channels = 2;
            const bool mex = exclusive || mon_excl;
            m.playback.shareMode = mex ? ma_share_mode_exclusive : ma_share_mode_shared;
            m.dataCallback = mon_cb; m.pUserData = this;
            ma_result rm = ma_device_init(&ctx, &m, &mon_dev);
            mon_excl_on = mex && rm == MA_SUCCESS;
            mon_excl_err = (mex && rm != MA_SUCCESS) ? (int)rm : 0;
            if (mon_excl_err) excl_probe(&ctx, &mon_id, mon_ex_allow, mon_ex_prio, mon_ex_hr);   // 問 Windows 為什麼不給
            if (rm != MA_SUCCESS && mex) { m.playback.shareMode = ma_share_mode_shared; rm = ma_device_init(&ctx, &m, &mon_dev); }
            if (rm != MA_SUCCESS) { last_error = std::string("開啟耳機失敗：") + ma_result_description(rm); return -3; }
            mon_on = true;
            ma_device_config c = ma_device_config_init(ma_device_type_capture);
            c.sampleRate = SR;
            c.periodSizeInFrames = (ma_uint32)block;
            c.performanceProfile = ma_performance_profile_low_latency;
            c.wasapi.usage = ma_wasapi_usage_pro_audio;   // Windows「專業音訊」排程：電腦忙時聲音那條線先跑，比較不會啵
            c.capture.pDeviceID = &cp[in_idx].id;
            c.capture.format = ma_format_f32; c.capture.channels = 1;
            const bool iex = exclusive || in_excl;
            c.capture.shareMode = iex ? ma_share_mode_exclusive : ma_share_mode_shared;
            c.dataCallback = cap_cb; c.pUserData = this;
            ma_result r = ma_device_init(&ctx, &c, &main_dev);
            in_excl_on = iex && r == MA_SUCCESS;
            in_excl_err = (iex && r != MA_SUCCESS) ? (int)r : 0;
            if (in_excl_err) excl_probe(&ctx, &in_id, in_ex_allow, in_ex_prio, in_ex_hr);       // 問 Windows 為什麼不給
            if (r != MA_SUCCESS && iex) { c.capture.shareMode = ma_share_mode_shared; r = ma_device_init(&ctx, &c, &main_dev); }
            if (r != MA_SUCCESS) { last_error = std::string("開啟麥克風失敗：") + ma_result_description(r); ma_device_uninit(&mon_dev); mon_on = false; return -3; }
            main_on = true;
            dev_timing(&mon_dev, true, mon_excl_on, mon_per_ms, mon_min_ms, mon_rate);
            dev_timing(&main_dev, false, in_excl_on, in_per_ms, in_min_ms, in_rate);
        } else {
        // 收音＋耳機（同一條線）
        ma_device_config c = ma_device_config_init(ma_device_type_duplex);
        c.sampleRate = SR;
        c.periodSizeInFrames = (ma_uint32)block;
        c.performanceProfile = ma_performance_profile_low_latency;
        c.wasapi.usage = ma_wasapi_usage_pro_audio;   // Windows「專業音訊」排程：電腦忙時聲音那條線先跑，比較不會啵
        c.capture.pDeviceID = &cp[in_idx].id;
        c.capture.format = ma_format_f32; c.capture.channels = 1;
        c.capture.shareMode = exclusive ? ma_share_mode_exclusive : ma_share_mode_shared;
        c.playback.pDeviceID = &pb[mon_idx].id;
        c.playback.format = ma_format_f32; c.playback.channels = 2;
        c.playback.shareMode = exclusive ? ma_share_mode_exclusive : ma_share_mode_shared;
        c.dataCallback = main_cb;
        c.pUserData = this;
        c.wasapi.noAutoConvertSRC = MA_FALSE;
        ma_result r = ma_device_init(&ctx, &c, &main_dev);
        if (r != MA_SUCCESS && exclusive) {   // 獨佔失敗就用一般模式
            c.capture.shareMode = c.playback.shareMode = ma_share_mode_shared;
            r = ma_device_init(&ctx, &c, &main_dev);
        }
        if (r != MA_SUCCESS) { last_error = std::string("開啟麥克風／耳機失敗：") + ma_result_description(r); return -3; }
        main_on = true;
        const bool dex = c.playback.shareMode == ma_share_mode_exclusive;
        dev_timing(&main_dev, true, dex, mon_per_ms, mon_min_ms, mon_rate);
        dev_timing(&main_dev, false, dex, in_per_ms, in_min_ms, in_rate);
        }

        // 直播（CABLE）
        if (out_idx >= 0 && out_idx < (int)nb) {
            ma_device_config o = ma_device_config_init(ma_device_type_playback);
            o.sampleRate = SR;
            o.periodSizeInFrames = (ma_uint32)block;
            o.performanceProfile = ma_performance_profile_low_latency;
            o.wasapi.usage = ma_wasapi_usage_pro_audio;   // Windows「專業音訊」排程：電腦忙時聲音那條線先跑，比較不會啵
            o.playback.pDeviceID = &pb[out_idx].id;
            o.playback.format = ma_format_f32; o.playback.channels = 2;
            o.dataCallback = cable_cb; o.pUserData = this;
            if (ma_device_init(&ctx, &o, &cable_dev) == MA_SUCCESS) cable_on = true;
            else last_error = "直播輸出開啟失敗";
        }
        // 伴奏（擷取某個輸出裝置正在播的聲音）
        if (bgm_idx >= 0 && bgm_idx < (int)nb) {
#ifdef _WIN32
            ma_device_config b = ma_device_config_init(ma_device_type_loopback);
            b.capture.pDeviceID = &pb[bgm_idx].id;
#else
            ma_device_config b = ma_device_config_init(ma_device_type_capture);
            b.capture.pDeviceID = nullptr;
#endif
            b.sampleRate = SR;
            b.capture.format = ma_format_f32; b.capture.channels = 2;
            b.periodSizeInFrames = (ma_uint32)block;
            b.wasapi.usage = ma_wasapi_usage_pro_audio;   // 伴奏那條線也用「專業音訊」排程，比較不會斷斷續續
            b.dataCallback = bgm_cb; b.pUserData = this;
            if (ma_device_init(&ctx, &b, &bgm_dev) == MA_SUCCESS) bgm_on_dev = true;
            else last_error = "伴奏擷取失敗";
        }

        // 延遲估計：收音＋耳機的內部緩衝＋變調
        double cap_frames = (double)main_dev.capture.internalPeriodSizeInFrames;
        double play_frames = sep_mode
            ? (double)mon_dev.playback.internalPeriodSizeInFrames * std::max<ma_uint32>(1, mon_dev.playback.internalPeriods) + (double)mon_target
            : (double)main_dev.playback.internalPeriodSizeInFrames * std::max<ma_uint32>(1, main_dev.playback.internalPeriods);
        double shifter = Tuner::SHIFT_LAT;
        double rt = cap_frames + play_frames + block + shifter;
        lat_fixed = cap_frames + block + shifter + (sep_mode
            ? (double)mon_dev.playback.internalPeriodSizeInFrames * std::max<ma_uint32>(1, mon_dev.playback.internalPeriods)
            : (double)main_dev.playback.internalPeriodSizeInFrames * std::max<ma_uint32>(1, main_dev.playback.internalPeriods));
        mon_fill = sep_mode ? (double)mon_target : 0.0;
        latency_ms = rt * 1000.0 / SR;
        bgm_comp = (long)rt;
        bgm_comp_live = 0;

        // 先開輸出，再開輸入
        if (cable_on) ma_device_start(&cable_dev);
        if (mon_on) ma_device_start(&mon_dev);
        ma_device_start(&main_dev);
        if (bgm_on_dev) ma_device_start(&bgm_dev);
        t_start = std::chrono::steady_clock::now();
        running = true;
        return 0;
    }

    void stop() {
        running = false;
        const bool was_rec = recording.exchange(false);
        playing = false;
        if (bgm_on_dev) { ma_device_uninit(&bgm_dev); bgm_on_dev = false; }
        if (main_on) { ma_device_uninit(&main_dev); main_on = false; }
        if (mon_on) { ma_device_uninit(&mon_dev); mon_on = false; }
        if (cable_on) { ma_device_uninit(&cable_dev); cable_on = false; }
        if (was_rec) rec_len = rec_n;   // 錄到一半停掉：已經錄的保留（程式可以拿去存）；聲音那條線都停了才算長度
        in_per_ms = in_min_ms = in_rate = mon_per_ms = mon_min_ms = mon_rate = 0;
        lv_inp = lv_mon = lv_out = lv_bgm = 0;
    }

    // 參數也要在重新開始時保留
    std::vector<std::pair<std::string, double>> saved;
    void set(const std::string& k, double v) {
        bool found = false;
        for (auto& kv : saved) if (kv.first == k) { kv.second = v; found = true; }
        if (!found) saved.emplace_back(k, v);
        std::lock_guard<std::mutex> g(pm);
        pending.emplace_back(k, v);
    }
};

static inline size_t ml_target(int frames) { return (size_t)frames; }   // 耳機「最快」時呼叫端給的目標＝這次要讀的量
static Engine* G = nullptr;
static Engine& E() { if (!G) G = new Engine(); return *G; }

// ---------------------------------------------------------------- C 介面
PAPA_API void papa_use_null_backend(int on) { E().use_null = on != 0; E().uninit_ctx(); }

// 測試用：兩個裝置名稱是不是同一張聲卡
// 測試用：假裝一張「只收某一種格式」的聲卡，看找獨佔格式找不找得到（回傳 取樣率*100＋容器位元；0＝找不到；-1＝不是 Windows）
// allowed=0：假裝 Windows 沒勾「允許獨佔」。simple=1：假裝驅動只認舊式格式表頭。asked＝總共問了幾次
PAPA_API int papa_test_excl_format(int rate, int channels, int bits, int valid, int simple, int allowed, int* asked) {
#if defined(MA_HAS_WASAPI)
    static struct { int rate, ch, bits, valid, simple, allowed, n; } want;
    want = {rate, channels, bits, valid, simple, allowed, 0};
    struct Fake {
        static HRESULT STDMETHODCALLTYPE ask(ma_IAudioClient*, MA_AUDCLNT_SHAREMODE m, const MA_WAVEFORMATEX* f, MA_WAVEFORMATEX**) {
            want.n++;
            if (!want.allowed) return MA_AUDCLNT_E_EXCLUSIVE_MODE_NOT_ALLOWED;
            const bool ext = f->wFormatTag == WAVE_FORMAT_EXTENSIBLE;
            const int v = ext ? ((const MA_WAVEFORMATEXTENSIBLE*)f)->Samples.wValidBitsPerSample : f->wBitsPerSample;
            const bool ok = m == MA_AUDCLNT_SHAREMODE_EXCLUSIVE && ext == !want.simple && (int)f->nSamplesPerSec == want.rate
                && f->nChannels == want.ch && f->wBitsPerSample == want.bits && v == want.valid
                && f->nBlockAlign == want.ch * want.bits / 8 && (int)f->nAvgBytesPerSec == want.rate * want.ch * want.bits / 8;
            return ok ? S_OK : MA_AUDCLNT_E_UNSUPPORTED_FORMAT;
        }
    };
    ma_IAudioClientVtbl vt{};
    vt.IsFormatSupported = &Fake::ask;
    ma_IAudioClient ac{&vt};
    MA_WAVEFORMATEX hint{};
    hint.nChannels = 2;
    MA_WAVEFORMATEXTENSIBLE wf{};
    const bool found = ma_papa_find_exclusive_format__wasapi(&ac, &hint, &wf) == MA_TRUE;
    if (asked) *asked = want.n;
    if (!found) return 0;
    if (ma_format_from_WAVEFORMATEX((const MA_WAVEFORMATEX*)&wf) == ma_format_unknown) return -2;   // 找到了但引擎看不懂
    return (int)wf.nSamplesPerSec * 100 + wf.wBitsPerSample;
#else
    (void)rate; (void)channels; (void)bits; (void)valid; (void)simple; (void)allowed; if (asked) *asked = 0;
    return -1;
#endif
}
PAPA_API int papa_test_same_card(const char* a, const char* b) { return hw_key(a) == hw_key(b) ? 1 : 0; }

PAPA_API void papa_rescan() { Engine& e = E(); if (!e.running) e.uninit_ctx(); }

// kind: 0=輸出（耳機/直播/伴奏來源） 1=輸入（麥克風）。回傳 UTF-8 名稱，以 \n 分隔；預設裝置前面加 *
PAPA_API int papa_list_devices(int kind, char* out, int cap) {
    ma_device_info *pb, *cp; ma_uint32 nb, nc;
    if (!E().devices(&pb, &nb, &cp, &nc)) return -1;
    std::string s;
    ma_device_info* L = kind == 0 ? pb : cp;
    ma_uint32 n = kind == 0 ? nb : nc;
    for (ma_uint32 i = 0; i < n; i++) {
        if (L[i].isDefault) s += "*";
        s += L[i].name;
        s += "\n";
    }
    if ((int)s.size() + 1 > cap) return (int)s.size() + 1;
    std::memcpy(out, s.c_str(), s.size() + 1);
    return 0;
}

PAPA_API int papa_start(int in_idx, int mon_idx, int out_idx, int bgm_idx, int block, double window_ms, int exclusive) {
    return E().start(in_idx, mon_idx, out_idx, bgm_idx, block, window_ms, exclusive);
}
PAPA_API void papa_stop() { E().stop(); }

// 獨佔：這次開的麥克風（which=0）／耳機（1）的 Windows 裝置代號（UTF-8，給系統管理員小幫手用）
PAPA_API int papa_dev_endpoint_id(int which, char* out, int cap) {
    if (out == nullptr || cap <= 0) return -1;
    out[0] = 0;
#if defined(MA_HAS_WASAPI)
    Engine& e = E();
    if (!e.ctx_ok || e.ctx.backend != ma_backend_wasapi) return -1;
    if (!(which == 0 ? e.in_id_ok : e.mon_id_ok)) return -1;
    const ma_device_id& id = which == 0 ? e.in_id : e.mon_id;
    const int n = WideCharToMultiByte(CP_UTF8, 0, (LPCWCH)id.wasapi, -1, out, cap, NULL, NULL);
    return n > 0 ? 0 : -1;
#else
    (void)which;
    return -1;
#endif
}
// 幫忙打開這次開的麥克風（0）／耳機（1）在 Windows 的「允許獨佔」「獨佔優先」（回傳 HRESULT，>=0＝成功）
PAPA_API int papa_excl_allow(int which) {
    Engine& e = E();
    if (!(which == 0 ? e.in_id_ok : e.mon_id_ok) || !e.init_ctx()) return -1;
    return excl_allow(&e.ctx, which == 0 ? &e.in_id : &e.mon_id);
}
// 系統管理員小幫手用：直接給裝置代號
PAPA_API int papa_excl_allow_id(const char* utf8_id) {
#if defined(MA_HAS_WASAPI)
    Engine& e = E();
    if (utf8_id == nullptr || !e.init_ctx()) return -1;
    ma_device_id id{};
    const int n = MultiByteToWideChar(CP_UTF8, 0, utf8_id, -1, (LPWSTR)id.wasapi, (int)(sizeof(id.wasapi) / sizeof(id.wasapi[0])));
    if (n <= 0) return (int)E_INVALIDARG;
    return excl_allow(&e.ctx, &id);
#else
    (void)utf8_id;
    return -1;
#endif
}
PAPA_API int papa_running() { return E().running ? 1 : 0; }
PAPA_API void papa_set(const char* key, double v) { E().set(key, v); }

PAPA_API int papa_last_error(char* out, int cap) {
    const std::string& s = E().last_error;
    if ((int)s.size() + 1 > cap) return (int)s.size() + 1;
    std::memcpy(out, s.c_str(), s.size() + 1);
    return 0;
}

// 狀態：0-3 電平(麥克風/耳機/直播/伴奏) 4 頻率 5 唱的音 6 目標音 7 調 8 移動量 9 延遲ms
// 10 直播緩衝ms 11 爆音次數 12 錯誤次數 13 麥克風太大聲 14 錄音中 15 已錄秒數 16 播放中 17 伴奏擷取電平 18 伴奏有開
// 19 伴奏斷掉次數 20 伴奏緩衝ms 21 麥克風／耳機分開（不同聲卡） 22 耳機緩衝斷掉次數
PAPA_API void papa_status(double* o) {
    Engine& e = E();
    o[0] = e.lv_inp; o[1] = e.lv_mon; o[2] = e.lv_out; o[3] = e.lv_bgm;
    for (int i = 0; i < 5; i++) o[4 + i] = e.info[i];
    o[9] = e.latency_ms;
    o[10] = (double)e.cable_target * 1000.0 / SR;
    o[11] = (double)e.xruns;
    o[12] = (double)e.errors;
    o[13] = e.in_clip;
    o[14] = e.recording ? 1 : 0;
    o[15] = (double)e.rec_n / SR;
    o[16] = e.playing ? 1 : 0;
    o[17] = e.lv_bgm_cap;
    o[18] = e.bgm_on_dev ? 1 : 0;
    o[19] = (double)e.bgm_underruns;
    o[20] = (double)e.bgm_target * 1000.0 / SR;
    o[21] = e.sep_mode ? 1 : 0;
    o[22] = (double)e.mon_underruns;
    o[24] = e.an_bal.load(); o[25] = e.an_corr.load();                       // 伴奏人聲位置（-1 左～+1 右）、左右多像（1＝正中間）
    o[26] = (e.sep_mode && e.mon_excl_on) ? 1 : 0;                          // 耳機獨佔有成功
    o[27] = (double)e.bgm_comp * 1000.0 / SR;                               // 伴奏自動延後多少（對齊人聲）
    o[28] = (e.sep_mode && e.in_excl_on) ? 1 : 0;                           // 麥克風獨佔有成功
    o[29] = e.in_per_ms; o[30] = e.in_min_ms; o[31] = e.in_rate;            // 🎤 Windows 實際：每幾 ms、驅動共用最快幾 ms、格式 Hz
    o[32] = e.mon_per_ms; o[33] = e.mon_min_ms; o[34] = e.mon_rate;         // 🎧 同上
    o[35] = e.in_excl_err; o[36] = e.mon_excl_err;                          // 獨佔沒成功的原因（錯誤碼）
    o[37] = e.in_ex_allow; o[38] = e.in_ex_prio; o[39] = e.in_ex_hr;        // 🎤 Windows 的「允許獨佔」「獨佔優先」、試獨佔的回答
    o[43] = e.bgm_key.load() < 0 ? -1 : e.bgm_key.load() & 255;                                                // 聽伴奏判斷出來的調（-1＝還不知道）
    o[40] = e.mon_ex_allow; o[41] = e.mon_ex_prio; o[42] = e.mon_ex_hr;     // 🎧 同上
    o[23] = (e.lat_fixed + (e.sep_mode ? e.mon_fill : 0.0)) * 1000.0 / SR;   // 耳機現在的延遲（嘴巴→耳朵，估計）
}

PAPA_API void papa_rec_start() {
    Engine& e = E();
    e.playing = false;
    e.recording = false;
    e.wait_rec_idle();
    if (e.rec_wet.size() != e.rec_max) {            // 第一次錄（或剛放掉）：這時才配置，在程式這邊做，不在聲音那條線上
        e.rec_wet.assign(e.rec_max, 0.f); e.rec_dry.assign(e.rec_max, 0.f);
        e.rec_voice.assign(e.rec_max, 0.f); e.rec_bgm.assign(e.rec_max, 0.f);
    }
    e.rec_n = 0; e.rec_len = 0;
    e.recording = true;
}
// 錄好的已經拿走了：放掉記憶體（下次按錄音再配置）
PAPA_API void papa_rec_release() {
    Engine& e = E();
    if (e.recording) return;
    e.wait_rec_idle();
    std::vector<float>().swap(e.rec_wet); std::vector<float>().swap(e.rec_dry);
    std::vector<float>().swap(e.rec_voice); std::vector<float>().swap(e.rec_bgm);
    e.rec_len = 0;
}
PAPA_API double papa_rec_stop() {
    Engine& e = E(); e.recording = false;
    e.wait_rec_idle();              // 等聲音那條線這一小段寫完（最多幾毫秒），長度才準、之後放掉記憶體也安全
    e.rec_len = e.rec_n;
    std::lock_guard<std::mutex> g(e.rec_m);
    if (!e.done_ready.load()) {     // 備用的那組用不到了：放掉記憶體
        std::vector<float>().swap(e.sp_wet); std::vector<float>().swap(e.sp_dry);
        std::vector<float>().swap(e.sp_voice); std::vector<float>().swap(e.sp_bgm); e.spare_ok.store(false);
    }
    return (double)e.rec_len / SR;
}
PAPA_API int papa_rec_has() { return E().rec_len > 0 ? 1 : 0; }

// which: 0=處理後（直播出去的聲音） 1=原聲
PAPA_API int papa_play(int which) {
    Engine& e = E();
    if (!e.running || e.rec_len == 0) return 0;
    std::lock_guard<std::mutex> g(e.play_m);
    e.playing = false;
    const std::vector<float>& s = which == 0 ? e.rec_wet : e.rec_dry;
    if (s.size() < e.rec_len) return 0;
    e.play_buf.assign(s.begin(), s.begin() + e.rec_len);
    e.play_pos = 0;
    e.playing = true;
    return 1;
}
PAPA_API void papa_play_stop() { E().playing = false; }

// 播放任意一段（暫存清單裡的某一段錄音）
PAPA_API int papa_play_buffer(const float* data, int n) {
    Engine& e = E();
    if (!e.running || n <= 0) return 0;
    std::lock_guard<std::mutex> g(e.play_m);
    e.playing = false;
    e.play_buf.assign(data, data + n);
    e.play_pos = 0;
    e.playing = true;
    return 1;
}

// 取得錄音資料（給 Python 存 WAV）which: 0=直播混音 1=原聲 2=處理後人聲 3=伴奏
PAPA_API int papa_rec_copy(int which, float* out, int cap) {
    Engine& e = E();
    const std::vector<float>& s = which == 0 ? e.rec_wet : which == 1 ? e.rec_dry : which == 2 ? e.rec_voice : e.rec_bgm;
    int n = (int)std::min<size_t>(std::min(e.rec_len, s.size()), (size_t)std::max(cap, 0));
    if (n <= 0) return 0;
    std::memcpy(out, s.data(), sizeof(float) * n);
    return n;
}
PAPA_API int papa_rec_len() { return (int)E().rec_len; }
// 錄很久：先準備好備用的一組（在程式這邊配記憶體，不在聲音那條線上做）
PAPA_API void papa_rec_prepare() {
    Engine& e = E();
    std::lock_guard<std::mutex> g(e.rec_m);
    if (e.spare_ok.load() || e.done_ready.load()) return;
    e.sp_wet.assign(e.rec_max, 0.f); e.sp_dry.assign(e.rec_max, 0.f);
    e.sp_voice.assign(e.rec_max, 0.f); e.sp_bgm.assign(e.rec_max, 0.f);
    e.spare_ok.store(true);
}
// 錄滿的那段：長度（0＝沒有）、拿出來、拿完放掉
PAPA_API int papa_rec_done_len() { Engine& e = E(); return e.done_ready.load() ? (int)e.done_len : 0; }
PAPA_API int papa_rec_done_copy(int which, float* out, int cap) {
    Engine& e = E();
    std::lock_guard<std::mutex> g(e.rec_m);
    if (!e.done_ready.load()) return 0;
    const std::vector<float>& s = which == 0 ? e.sp_wet : which == 1 ? e.sp_dry : which == 2 ? e.sp_voice : e.sp_bgm;
    int n = (int)std::min<size_t>(e.done_len, (size_t)cap);
    std::memcpy(out, s.data(), sizeof(float) * (size_t)n);
    return n;
}
PAPA_API void papa_rec_done_release(int keep_spare) {
    Engine& e = E();
    std::lock_guard<std::mutex> g(e.rec_m);
    e.done_ready.store(false);
    if (keep_spare && e.recording.load()) e.spare_ok.store(true);     // 同一組再拿來當備用，不用重配
    else { std::vector<float>().swap(e.sp_wet); std::vector<float>().swap(e.sp_dry);
           std::vector<float>().swap(e.sp_voice); std::vector<float>().swap(e.sp_bgm); e.spare_ok.store(false); }
}
// 測試用：把錄音上限改小（秒）
PAPA_API void papa_test_rec_max(double secs) { Engine& e = E(); e.rec_max = (size_t)(secs * SR); }

// 測試用：模擬「伴奏每次送來 w 個樣本、耳機每次要 r 個樣本」，兩邊時鐘差 ppm，跑 secs 秒，回傳伴奏斷掉次數。
// adaptive=0 用舊的固定緩衝（3 個區塊），1 用新的自動緩衝。
PAPA_API long papa_test_bgm_sim(int block, int r, int w, double ppm, double secs, int adaptive) {
    Ring ring(1 << 16);
    std::vector<float> in(w, 0.5f), out(r);
    size_t target = (size_t)block * 3;
    long under = 0;
    double tw = 0, tr = 0, dw = (double)w / SR * (1 + ppm * 1e-6), dr = (double)r / SR;
    while (tr < secs) {
        if (tw <= tr) { ring.write(in.data(), w); tw += dw; continue; }
        if (adaptive) target = std::min<size_t>(std::max<size_t>({(size_t)block * 3, (size_t)r * 2 + (size_t)w, target}), (size_t)SR / 5);
        long b = ring.underruns;
        ring.read(out.data(), r, target);
        if (ring.underruns > b && tr > 0.5) {   // 開頭 0.5 秒先存緩衝，不算
            under++;
            if (adaptive && target < (size_t)SR / 10) target += (size_t)std::max(block, r);
        }
        tr += dr;
    }
    return under;
}

// 測試用：對時緩衝在某個「耳機延遲」設定下平均存多少（毫秒）、斷幾次（不用真的聲卡，時間是算出來的，每次都一樣）
static long g_test_ring_soft = 0;
PAPA_API long papa_test_ring_soft() { return g_test_ring_soft; }
PAPA_API double papa_test_ring_fill(int r, int w, double ppm, double secs, double jit, double mon_lat, long* under) {
    Ring ring(1 << 16);
    ring.margin = mon_margin(mon_lat); ring.safety = mon_lat;
    std::vector<float> in((size_t)w, 0.1f), o((size_t)r);
    unsigned long long seed = 1234567ULL;
    auto rnd = [&]() { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (double)(seed % 1000003) / 1000003.0; };
    const double pw = (double)w / SR, pr = (double)r / SR * (1 + ppm * 1e-6);
    long kw = 0, kr = 0; double tw = pw, tr = pr * 0.5 + 0.0003;
    double acc = 0; long cnt = 0; long u_half = -1, s_half = 0;
    while (std::min(tw, tr) < secs) {
        if (tw <= tr) { ring.write(in.data(), (size_t)w); kw++; tw = (kw + 1) * pw + rnd() * jit; }
        else {
            if (tr > secs / 2) { if (u_half < 0) { u_half = ring.underruns; s_half = ring.soft; } acc += (double)ring.n; cnt++; }
            ring.read(o.data(), (size_t)r, (size_t)(ml_target(r)));
            kr++; tr = pr * 0.5 + 0.0003 + kr * pr + rnd() * jit;
        }
    }
    if (under) *under = ring.underruns - std::max(0L, u_half);
    g_test_ring_soft = ring.soft - s_half;
    return cnt ? acc / cnt * 1000.0 / SR : 0.0;
}

// 測試用：1 kHz 正弦波經過對時緩衝（寫入每次 w、讀取每次 r，時鐘差 ppm，每次回呼時間有 jit 秒的抖動，不累積），
// 把讀出來的聲音放進 out，回傳樣本數（拿來量音高有沒有在抖）。*under 回傳後半段斷掉次數。
PAPA_API int papa_test_ring_tone(int r, int w, double ppm, double secs, double jit, int target, float* out, int cap, long* under) {
    Ring ring(1 << 16);
    std::vector<float> in(w), o(r);
    unsigned long long seed = 88172645463325252ULL;
    auto rnd = [&]() { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (double)(seed % 1000003) / 1000003.0; };
    const double pw = (double)w / SR, pr = (double)r / SR * (1 + ppm * 1e-6);
    long kw = 0, kr = 0; double tw = pw + rnd() * jit, tr = pr * 0.5 + 0.0003 + rnd() * jit;
    long nin = 0; int nout = 0; long u_half = -1;
    while (true) {
        double tn = std::min(tw, tr);
        if (tn > secs) break;
        if (tw <= tr) {
            for (int i = 0; i < w; i++) in[i] = (float)std::sin(2 * PI * 1000.0 * (double)(nin + i) / SR);
            nin += w;
            ring.write(in.data(), (size_t)w);
            kw++; tw = (kw + 1) * pw + rnd() * jit;
        } else {
            if (u_half < 0 && tr > secs / 2) u_half = ring.underruns;
            ring.read(o.data(), (size_t)r, (size_t)target);
            for (int i = 0; i < r && nout < cap; i++) out[nout++] = o[i];
            kr++; tr = pr * 0.5 + 0.0003 + kr * pr + rnd() * jit;
        }
    }
    if (under) *under = ring.underruns - std::max(0L, u_half);
    return nout;
}
