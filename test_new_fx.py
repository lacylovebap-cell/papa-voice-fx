"""細微修飾＋修音測試：黃金 EQ、絲滑、餘韻、流行／說唱公式、音色、回音、切換不會啵、聽伴奏判斷調、六種修音風格（只有 C++ 引擎有）。
執行：python test_new_fx.py"""
import ctypes
import sys
import time
import numpy as np
from scipy.ndimage import maximum_filter1d
from scipy.signal import butter, resample_poly, sosfilt
import native_fx as nf

SR = 48000
fails = 0


def check(name, ok, detail=""):
    global fails
    if not ok:
        fails += 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  " + detail if detail else ""))


def voice(midi, sec=1.5, form=(700, 1200, 2700)):
    """像人聲的聲音：聲帶脈衝＋共鳴。midi 可以是數字或每個樣本的音高。"""
    m = np.full(int(SR * sec), float(midi)) if np.isscalar(midi) else np.asarray(midi)
    n = len(m)
    ph = np.cumsum(440 * 2 ** ((m - 69) / 12) / SR)
    f0_ = 440 * 2 ** ((m - 69) / 12)
    y = np.zeros(n)
    for h in range(1, 40):
        f = f0_ * h
        a = sum(g / (1 + ((f - c) / bw) ** 2) for c, bw, g in zip(form, (90, 110, 170), (1, .6, .35))) / 1.0 + 0.02 / h
        y += np.where(f < 11000, a, 0) * np.sin(2 * np.pi * h * ph + h * h * 0.4)
    return (y / np.max(np.abs(y)) * 0.4).astype(np.float32)


def run(x, block=256, stereo=False, prep=None, wet=False, info=False, **kw):
    fx = nf.VoiceFx(SR, window_ms=15.0)
    fx.set(**{"comp": 0.0, "verb": 0.0, **kw})
    o, s, w, inf = np.zeros(len(x), np.float32), np.zeros(len(x), np.float32), np.zeros(len(x), np.float32), []
    for i in range(0, len(x) - block + 1, block):
        if prep:
            prep(fx, i / SR)
        o[i:i + block] = fx.process(x[i:i + block])
        s[i:i + block] = fx.side
        w[i:i + block] = fx.rv_wet
        if info:
            inf.append(fx._info())
    return (o, np.array(inf)) if info else (o, w) if wet else (o, s) if stereo else o


def spec(o):
    N = 32768
    seg = o[-N:]
    return np.fft.rfftfreq(N, 1 / SR), np.abs(np.fft.rfft(seg * np.hanning(N)))


def level(o, midi, cents=35):
    f, S = spec(o)
    c = 440 * 2 ** ((midi - 69) / 12)
    return 20 * np.log10(S[(f > c * 2 ** (-cents / 1200)) & (f < c * 2 ** (cents / 1200))].max() + 1e-9)


def rms(o):
    return float(np.sqrt(np.mean(np.asarray(o, np.float64) ** 2)) + 1e-12)


def dB(a, b):
    return 20 * np.log10(rms(a) / rms(b))


def psd(x, N=8192):
    w = np.hanning(N)
    return np.fft.rfftfreq(N, 1 / SR), np.mean([np.abs(np.fft.rfft(x[i:i + N] * w)) ** 2 for i in range(0, len(x) - N, N // 2)], 0)


def resp(noise, **kw):
    """用小聲的雜訊量每個頻率變了多少 dB。"""
    f, A = psd(run(noise)[SR // 2:])
    _, B = psd(run(noise, **kw)[SR // 2:])
    return lambda lo, hi: float(np.mean(10 * np.log10(B[(f >= lo) & (f <= hi)] / A[(f >= lo) & (f <= hi)])))


rng = np.random.default_rng(3)
noise = (rng.standard_normal(SR * 12) * 0.03).astype(np.float32)
x = voice(62)
base = run(x)
GOLD = ("gq_low", "gq_mud", "gq_nose", "gq_boom", "gq_box", "gq_dirt", "gq_grain", "gq_near", "gq_sweet", "gq_clear", "gq_air", "silk", "bloom")
# ---- 黃金 EQ：全部 0＝一模一樣；每一項改的是圖上寫的那一段
check("黃金 EQ 全部 0：聲音一模一樣", np.array_equal(base, run(x, tone=0, warm=0.0, **{k: 0.0 for k in GOLD})))
for k, lo, hi, want, far in (("gq_mud", 170, 210, -7, (900, 6000)), ("gq_nose", 270, 330, -7, (1500, 8000)), ("gq_boom", 830, 970, -7, (4000, 9000)), ("gq_box", 1220, 1380, -7, (5000, 9000)),
                             ("gq_dirt", 16500, 18000, -9.5, (1000, 6000)), ("gq_sweet", 1700, 2000, 7, (90, 400))):
    r = resp(noise, **{k: 1.0}); h = resp(noise, **{k: 0.5})
    check("%s：%d–%d Hz 拉滿 %+d dB、一半大約一半，別的地方不動" % (k, lo, hi, want), abs(r(lo, hi) - want) < 1.4 and 0.35 < h(lo, hi) / r(lo, hi) < 0.65 and abs(r(*far)) < 0.6,
          "%.1f / %.1f / %.1f dB" % (r(lo, hi), h(lo, hi), r(*far)))
r = resp(noise, gq_low=1.0)
check("低切：50 Hz 以下收掉、200 Hz 以上不動", r(25, 50) < -10 and abs(r(220, 5000)) < 0.4, "%.1f / %.1f dB" % (r(25, 50), r(220, 5000)))
# 透亮、空氣感：母音會變亮，ㄙ 出現時自動收回
ss = sosfilt(butter(4, 5500, "hp", fs=SR, output="sos"), rng.standard_normal(SR * 2)).astype(np.float32) * 0.06
vow = voice(62, 2.0) * 0.6 + (rng.standard_normal(SR * 2) * 0.002).astype(np.float32)
hb = lambda o, lo, hi: 10 * np.log10(np.sum([(np.abs(np.fft.rfft(o[i:i + 4096] * np.hanning(4096))) ** 2)[int(lo * 4096 / SR):int(hi * 4096 / SR)].sum() for i in range(SR, len(o) - 4096, 2048)]))
for k, lo, hi in (("gq_clear", 3600, 4400), ("gq_air", 10000, 12000)):
    a = hb(run(vow, **{k: 1.0}), lo, hi) - hb(run(vow), lo, hi); b = dB(run(ss, **{k: 1.0})[SR // 2:], run(ss)[SR // 2:])
    check("%s：母音變亮、ㄙ 不會跟著變刺" % k, a > 4.5 and b < 1.5, "母音 %+.1f、ㄙ %+.1f dB" % (a, b))
# 溫暖顆粒：長出泛音，大聲小聲都一樣多
g = voice(62, 1.5, form=(300, 600, 900))
hm = lambda o, k: level(o, 62 + 12 * np.log2(k), 20)
inc = [[hm(run(g * v, gq_grain=1.0), k) - hm(run(g * v), k) for k in (5, 6, 7, 8)] for v in (1.0, 0.25)]
check("溫暖顆粒：多了一點自己的泛音", np.mean(inc[0]) > 3, " ".join("%+.0f" % v for v in inc[0]))
check("溫暖顆粒：小聲唱也一樣有（比例相同）", abs(np.mean(inc[0]) - np.mean(inc[1])) < 1.0, "%.1f / %.1f dB" % (np.mean(inc[0]), np.mean(inc[1])))
# 字頭（突然有聲音）：泛音不能爆出一個尖峰（第 93 版會，聽起來「啪」一下）
gap_ = np.zeros(SR // 4, np.float32)
on_ = np.concatenate([gap_, voice(60, .5), gap_, voice(65, .5), gap_, voice(57, .5)])
o0, o1 = run(on_, 128, card=True), run(on_, 128, card=True, gq_grain=1.0)
d_ = o1 - o0
f_ = np.sqrt((d_[:len(d_) // 480 * 480].reshape(-1, 480) ** 2).mean(1))
r_ = np.abs(d_).max() / np.median(f_[f_ > f_.max() * .05])
check("溫暖顆粒：字頭不會爆出尖峰", r_ < 6 and np.abs(o1).max() < np.abs(o0).max() * 1.5, "最大瞬間是平常的 %.1f 倍，最高峰 %.2f→%.2f" % (r_, np.abs(o0).max(), np.abs(o1).max()))
# 貼耳：小聲的地方拉近，大聲不動，雜音不拉
q = np.concatenate([voice(62, 2.0), voice(62, 1.0) * 0.12, voice(62, 1.0), (rng.standard_normal(SR) * 0.0006).astype(np.float32)])
o0, o1 = run(q), run(q, gq_near=1.0)
sg = lambda o, a, b: o[int(SR * a):int(SR * b)]
nr = [dB(sg(o1, a, b), sg(o0, a, b)) for a, b in ((1.2, 1.9), (2.4, 2.9), (3.4, 3.9), (4.5, 4.9))]
q_ = np.concatenate([voice(62, 2.0), voice(62, .6) * .15, voice(62, .6)])
oa, ob = run(q_, 128, card=True), run(q_, 128, card=True, gq_near=1.0)
up_ = [dB(ob[int(SR * t):int(SR * (t + .01))], oa[int(SR * t):int(SR * (t + .01))]) for t in (2.61, 2.62, 2.64)]
check("貼耳：小聲接大聲時馬上收手，不會把字頭也推大", up_[0] < 4 and up_[1] < 1.8 and up_[2] < 1.5, "10、20、40 毫秒後還多推 %.1f %.1f %.1f dB" % tuple(up_))
check("貼耳：小聲的地方拉近 3 dB 以上、大聲的地方不變、底噪不變", nr[1] - nr[0] > 3 and abs(nr[2] - nr[0]) < 1 and nr[3] < 1.0, " ".join("%+.1f" % v for v in nr))
# 絲滑：平常不動；突然尖起來才按住
quiet_ = voice(62, 6.0)
pk = butter(2, [2300, 3300], "bp", fs=SR, output="sos")
harsh = quiet_.copy(); harsh[SR * 4:SR * 5] += (4.0 * sosfilt(pk, quiet_)[SR * 4:SR * 5]).astype(np.float32)
s0, s1 = run(harsh), run(harsh, silk=1.0)
b3 = lambda o, a, b: hbs(o[int(SR * a):int(SR * b)])
hbs = lambda y: 10 * np.log10((np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2)[int(2300 * len(y) / SR):int(3300 * len(y) / SR)].sum())
check("絲滑：平常不動、突然尖起來就按住", abs(b3(s1, 3.0, 3.8) - b3(s0, 3.0, 3.8)) < 1.0 and b3(s1, 4.2, 4.9) - b3(s0, 4.2, 4.9) < -3,
      "平常 %+.1f、尖的時候 %+.1f dB" % (b3(s1, 3.0, 3.8) - b3(s0, 3.0, 3.8), b3(s1, 4.2, 4.9) - b3(s0, 4.2, 4.9)))
# 餘韻：唱的時候混響退後、停下來浮上來；人聲本身不變
PL = dict(rv1_type=6, rv1_mix=0.3, rv1_size=0.8, rv1_bright=0.4, rv1_pre=20.0, rv1_width=1.0, rv1_lowcut=0.0)
q3 = np.concatenate([voice(62, 2.0), np.zeros(SR, np.float32)])
(a0, w0), (a1, w1) = run(q3, wet=True, **PL), run(q3, wet=True, bloom=1.0, **PL)
bl = [dB(sg(w1, a, b), sg(w0, a, b)) for a, b in ((1.2, 1.9), (2.5, 2.9))]
check("餘韻：唱的時候混響退 6 dB 以上、唱完浮上來 4 dB 以上", bl[0] < -6 and bl[1] > 4, "%+.1f / %+.1f dB" % tuple(bl))
check("餘韻：人聲本身完全不變", np.max(np.abs((a1 - w1) - (a0 - w0))) < 2e-6)
# ---- 流行、說唱：照圖上的數字
pop, rap = resp(noise, tone=4), resp(noise, tone=5)
z = pop(500, 1000)
got = [pop(lo, hi) - z for lo, hi in ((50, 80), (100, 250), (2000, 5000), (7000, 12000))]
check("流行 EQ：50–80 +2、100–250 +1、500–1k 0、2–5k +3、7–12k +4", all(abs(a - b) < 0.6 for a, b in zip(got, (2, 1, 3, 4))), " ".join("%+.1f" % v for v in got))
z = rap(500, 1500) - 1
got = [rap(lo, hi) - z for lo, hi in ((150, 400), (6000, 15000), (20, 35))]
check("說唱 EQ：60 Hz 低切、150–400 +2、500–1.5k +1、6k 以上 +2", abs(got[0] - 2) < 0.6 and abs(got[1] - 2) < 0.6 and got[2] < -7, " ".join("%+.1f" % v for v in got))
t = np.arange(SR * 5) / SR
sine = np.sin(2 * np.pi * 700 * t) * 0.178                      # 平均 -18 dB 的人聲
step = np.where((t > 3) & (t < 3.3), 2.0, 1.0)
for tn, nm in ((4, "流行"), (5, "說唱")):
    o = run((sine * step).astype(np.float32), 128, tone=tn)
    up = dB(sg(o, 3.12, 3.28), sg(o, 2.5, 2.95)); at = dB(sg(o, 3.001, 3.003), sg(o, 2.5, 2.95))
    check("%s 壓縮 3:1：突然大聲 6 dB 只剩大約 2 dB，前幾 ms 先讓過去" % nm, 1.4 < up < 3.0 and at > 4.5, "%.1f dB（剛開始 %.1f）" % (up, at))
    lo = dB(run((sine).astype(np.float32), 128, tone=tn)[SR * 3:], sine[SR * 3:])
    check("%s 壓縮：平常的音量不變（會自己補回來）" % nm, abs(lo - resp(noise, tone=tn)(650, 750)) < 1.6, "%+.1f dB" % lo)


def rt60(size, bright):
    """混響時間：中音（500–2k Hz）掉 60 dB 要幾秒（混音軟體上的 Decay 就是這個）。"""
    imp = np.zeros(SR * 3, np.float32); imp[100:148] = 0.5
    w = run(imp, rv1_type=3, rv1_mix=0.5, rv1_size=size, rv1_bright=bright, rv1_pre=0.0, rv1_width=0.0, rv1_lowcut=150.0)
    e = np.cumsum(sosfilt(butter(4, [500, 2000], "bp", fs=SR, output="sos"), w.astype(np.float64))[::-1] ** 2)[::-1]
    e = 10 * np.log10(e / e[SR // 20] + 1e-20)
    return 3 * (np.argmax(e < -25) - np.argmax(e < -5)) / SR


rt = rt60(0.51, 0.60), rt60(0.63, 0.55)
check("流行的板式混響 1.2 秒、說唱的 1.5 秒", abs(rt[0] - 1.2) < 0.08 and abs(rt[1] - 1.5) < 0.08, "%.2f / %.2f 秒" % rt)
# ---- 音色、溫暖
f = spec(base)[0]
ref = spec(base)[1]
for t_, nm in enumerate(("御姐", "耳邊", "電台"), 1):
    S = spec(run(x, tone=t_))[1]
    b = lambda S, lo, hi: 10 * np.log10((S[(f > lo) & (f < hi)] ** 2).sum())
    dif = [b(S, lo, hi) - b(ref, lo, hi) for lo, hi in ((250, 400), (700, 1300), (1400, 2200), (2500, 4000), (6000, 10000))]
    check("音色「%s」聽得出差別" % nm, max(dif) - min(dif) > 3.0, " ".join("%+.0f" % d for d in dif))
# ---- 專屬變聲開著：每一樣都聽不到原聲（原聲唱 62.0，變聲後是 63.5），也不會變慢
rawv = voice(62, 1.8)
onset = np.concatenate([np.zeros(SR // 2, np.float32), voice(62, 0.8)])
on0 = np.argmax(np.abs(run(onset, card=True)) > 0.05)
for nm, kw in (("黃金 EQ 全開", {k: 1.0 for k in GOLD}), ("流行", dict(tone=4)), ("說唱", dict(tone=5)), ("音色＋溫暖", dict(tone=1, warm=0.6)),
               ("自然修音", dict(mode="natural", speed=.2, flex=.3, humanize=.8, strength=.9, tol=.1))):
    o = run(rawv, card=True, **kw)
    top = max(level(o, 63.5), level(o, 63.0), level(o, 64.0))
    check("%s：不會漏出原聲" % nm, level(o, 62.0, 15) < top - 30, "原聲那個音比輸出小 %.0f dB" % (top - level(o, 62.0, 15)))
    on1 = np.argmax(np.abs(run(onset, card=True, **kw)) > 0.05)
    check("%s：聲音不會變慢" % nm, on1 - on0 < 48, "%.2f ms" % ((on1 - on0) / 48))
# ---- 邊唱邊切換：高頻瞬間尖峰（「啵」）不能比兩邊平常唱的時候大
_hp = butter(4, 5000, "hp", fs=SR, output="sos")


def spikes(o):
    h = np.abs(sosfilt(_hp, o))
    return h[:len(h) // 48 * 48].reshape(-1, 48).max(1)


A0 = dict(card=True, mode="off", phone=False, phone_dist=0.25, machine=False, robot_fx=0.0, metal=0.0, electro_fx=0.0, comp=0.42, color="原本", eq_lo=0.0, eq_mid=2.0,
          eq_hi=2.0, loud=0.5, clarity=0.4, thick=0.25, widen=0.6, tone=0, warm=0.0, rv1_type=6, rv1_mix=0.2, rv1_size=0.72, rv1_bright=0.3, rv1_pre=25.0,
          rv1_width=1.0, rv1_lowcut=0.0, **{k: 0.0 for k in GOLD})
SUG = dict(gq_grain=.35, gq_near=.35, gq_sweet=.35, gq_clear=.45, gq_air=.35, silk=.5, bloom=.45, gq_low=.5, gq_boom=.2)
CHG = {"機器人": dict(mode="robot", robot_fx=1.0, metal=0.6, comp=0.55, eq_hi=1.0), "電話": dict(phone=True, phone_dist=0.34, eq_mid=0.0, eq_hi=0.0, comp=0.6),
       "答錄機": dict(machine=True, comp=0.6), "電音": dict(mode="electro", electro_fx=0.6, metal=0.3, color="人聲修飾"),
       "一鍵（大廳）": dict(rv1_type=4, rv1_mix=0.22, rv1_size=0.94, rv1_bright=0.7, rv1_pre=70.0, rv1_lowcut=250.0, clarity=0.7, thick=0.55),
       "一鍵（回音＋御姐）": dict(rv1_type=7, rv1_mix=0.14, rv1_size=0.0, rv1_pre=22.0, tone=1, warm=0.45, loud=0.65, thick=0.7, clarity=0.15),
       "一鍵流行": dict(rv1_type=3, rv1_mix=0.087, rv1_size=0.51, rv1_bright=0.6, rv1_pre=15.0, rv1_lowcut=150.0, tone=4, clarity=0.0, thick=0.1),
       "一鍵說唱": dict(rv1_type=3, rv1_mix=0.047, rv1_size=0.63, rv1_bright=0.55, rv1_pre=0.0, rv1_lowcut=150.0, tone=5, clarity=0.0, thick=0.1, widen=0.3),
       "一鍵整組：流行＋自然 3": dict(mode="natural", speed=35 / 400, flex=.25, humanize=.8, strength=1.0, tol=.03, color="人聲修飾", rv1_type=3, rv1_mix=0.087,
                                rv1_size=0.51, rv1_bright=0.6, rv1_pre=15.0, rv1_lowcut=150.0, tone=4, clarity=0.0, thick=0.1),
       "一鍵整組：說唱＋電 2": dict(mode="electro", speed=10 / 400, flex=.05, humanize=.1, strength=1.0, tol=0.0, color="人聲修飾", rv1_type=3, rv1_mix=0.047,
                               rv1_size=0.63, rv1_bright=0.55, rv1_pre=0.0, rv1_lowcut=150.0, tone=5, clarity=0.0, thick=0.1, widen=0.3),
       "黃金 EQ 建議值": SUG, "黃金 EQ 全開": {k: 1.0 for k in GOLD},
       "同一種混響換設定": dict(rv1_size=0.95, rv1_bright=0.8, rv1_pre=60.0, rv1_lowcut=300.0, rv1_width=0.4),
       "無效果": dict(comp=0.0, loud=0.0, clarity=0.0, thick=0.0, widen=0.0, eq_mid=0.0, eq_hi=0.0, rv1_mix=0.0)}
vib = 62 + 0.25 * np.sin(2 * np.pi * 5.5 * np.arange(int(SR * 4)) / SR)
sing = voice(vib) * 0.8 + (np.random.default_rng(2).standard_normal(int(SR * 4)) * 0.004).astype(np.float32)
sA = spikes(run(sing, 128, **A0))
for nm, ch in CHG.items():
    B0 = {**A0, **ch}
    st = {"k": None}

    def prep(fx, t):
        k = int(t / 0.37) % 2
        if k != st["k"]:
            st["k"] = k
            fx.set(**(B0 if k else A0))
    hi = maximum_filter1d(np.maximum(sA, spikes(run(sing, 128, **B0))), 41)
    o = run(sing, 128, prep=prep)
    r = spikes(o) / (hi[:len(o) // 48] + 0.0015)
    check("唱到一半切「%s」：不會啵" % nm, r[400:].max() < 2.0 and np.max(np.abs(o)) < 1.0, "最大 %.2f 倍" % r[400:].max())
# 慢慢拉推桿也不會有雜音
o = run(sing, 128, prep=lambda fx, t: fx.set(**{k: min(1.0, t / 3) for k in GOLD}), card=True)
o2 = run(sing, 128, card=True, **{k: 1.0 for k in GOLD})
r = spikes(o) / (maximum_filter1d(np.maximum(spikes(o2), spikes(run(sing, 128, card=True))), 41) + 0.0015)
check("一邊唱一邊拉黃金 EQ 的推桿：沒有雜音", r[400:].max() < 2.0, "最大 %.2f 倍" % r[400:].max())
# ---- 換一種混響：舊的尾巴自己響完；關掉再打開：不會冒出很久以前的尾巴
q2 = np.concatenate([voice(62, 1.0), np.zeros(SR * 3, np.float32)])
HALL = dict(rv1_type=5, rv1_mix=0.4, rv1_size=0.9, rv1_bright=0.5, rv1_pre=20.0, rv1_width=1.0, rv1_lowcut=100.0)


def sw(second):
    st = {"k": 0}

    def prep(fx, t):
        if st["k"] == 0:
            fx.set(**HALL); st["k"] = 1
        if st["k"] == 1 and t >= 1.05:
            fx.set(**second); st["k"] = 2
        if st["k"] == 2 and t >= 2.5 and "rv1_mix" in second and second["rv1_mix"] == 0:
            fx.set(**HALL); st["k"] = 3
    return run(q2, 128, prep=prep)


keep, plate, off = run(q2, 128, **HALL), sw(dict(rv1_type=2, rv1_mix=0.05, rv1_size=0.4)), sw(dict(rv1_mix=0.0))
seg = slice(int(SR * 1.2), int(SR * 1.6))
check("換成別種混響：舊的尾巴自然響完（不會突然斷掉）", 0.7 < rms(plate[seg]) / rms(keep[seg]) < 1.3, "%.2f 倍" % (rms(plate[seg]) / rms(keep[seg])))
check("混響關掉：馬上乾淨", np.max(np.abs(off[int(SR * 1.1):int(SR * 2.4)])) < 1e-6)
check("再打開：不會冒出很久以前的尾巴", np.max(np.abs(off[int(SR * 2.5):])) < 1e-6, "%.6f" % np.max(np.abs(off[int(SR * 2.5):])))
# ---- 回音（混響類型 7）
imp = np.zeros(SR * 2, np.float32); imp[100:148] = 0.5


def rv(t, **kw):
    return run(imp, **{"rv1_type": t, "rv1_mix": 0.5, "rv1_width": 0.0, "rv1_lowcut": 0.0, "rv1_bright": 0.8, "rv1_size": 0.4, "rv1_pre": 40.0, **kw})


e = np.abs(rv(7)); pk = [float(e[100 + int(SR * 0.2 * k) - 200:100 + int(SR * 0.2 * k) + 400].max()) for k in (1, 2, 3)]
mid = float(e[100 + int(SR * 0.1):100 + int(SR * 0.18)].max())
check("回音：每 200 ms 一次、一次比一次小", pk[0] > pk[1] > pk[2] > 0 and pk[0] > 20 * mid, " ".join("%.3f" % p for p in pk))
e0 = np.abs(rv(7, rv1_size=0.0, rv1_pre=60.0))
check("回音（尾巴長度 0）：剛好 300 ms、只回一次", abs(int(np.argmax(e0[1000:])) + 1000 - 100 - int(SR * 0.3)) < 100 and float(e0[100 + int(SR * 0.45):].max()) < 0.002)


# ---- 聽伴奏判斷調
def chord(ns, d=1.2):
    t = np.arange(int(SR * d)) / SR
    return sum(np.sin(2 * np.pi * 440 * 2 ** ((n - 69) / 12) * t * h) / h for n in ns for h in (1, 2, 3)) * np.exp(-t) * 0.05


D = ctypes.c_double
nf.LIB.papa_test_key.argtypes = [ctypes.POINTER(ctypes.c_float), ctypes.c_int, D, ctypes.POINTER(D), ctypes.POINTER(D), ctypes.c_int, ctypes.c_int]


def key_of(y, every=SR):
    """回傳 (最後判斷的調, 准哪些音, 每一秒的調)。"""
    y = np.repeat(np.asarray(y, np.float32), 2)
    r, tr = (D * 3)(), (D * 2000)()
    n = nf.LIB.papa_test_key(y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(y) // 2, float(SR), r, tr, 1000, every)
    return int(r[0]), int(r[2]), [int(tr[2 * i]) for i in range(n)]


song = lambda prog, times=3, up=0: np.concatenate([chord([n + up for n in c]) for c in prog] * times)
C = ([48, 60, 64, 67], [43, 59, 62, 67], [45, 57, 60, 64], [41, 57, 60, 65])                   # C G Am F
F = ([41, 56, 60, 65], [49, 56, 61, 65], [44, 56, 60, 63], [51, 55, 58, 63])                   # Fm Db Ab Eb
has = lambda m, ns: all(m >> n & 1 for n in ns)
check("聽伴奏：C 大調的歌 → C", key_of(song(C))[0] == 0)
check("聽伴奏：F 小調的歌 → 降 A 大調（音階相同）", key_of(song(F))[0] == 8)
check("聽伴奏：整首升 5 個半音 → 跟著變", key_of(song(C, up=5))[0] == 5)
mix_ = song([C[0], C[1], C[2], C[3], [43, 59, 62, 67], [50, 57, 62, 66]], 3)                      # 有 F 也有升 F（C 跟 G 兩個調都像）
k_, m_, _ = key_of(mix_)
check("聽伴奏：F、升 F 都有的歌 → 兩個音都准，不會硬拉錯", k_ in (0, 7) and has(m_, (0, 2, 4, 5, 6, 7, 9, 11)), "調 %d 准 %s" % (k_, format(m_, "012b")[::-1]))
tr = key_of(np.concatenate([song(C, 6), song(C, 4, up=1)]))[2]
check("聽伴奏：最後一次副歌升 key → 十幾秒內跟上", tr[27] == 0 and tr[-1] == 1 and tr.index(1) - 29 < 14, "花了 %s 秒" % (tr.index(1) - 29 if 1 in tr else "?"))
tr = key_of(np.concatenate([song(C, 3), np.zeros(SR * 6), song(F, 2)]))[2]
check("聽伴奏：一首放完停 4 秒以上 → 下一首重新判斷", tr[13] == 0 and tr[-1] == 8 and -1 in tr[15:24])
def talk(seed, n=20):
    """像有人講話：音高一直滑、停停頓頓。"""
    r = np.random.default_rng(seed)
    t = np.arange(SR * n) / SR
    f = np.clip(r.uniform(170, 240) + sum(r.uniform(20, 60) * np.sin(2 * np.pi * w * t + r.uniform(0, 6)) for w in r.uniform(.2, 2.2, 4)), 110, 420)
    return sum(np.sin(2 * np.pi * k * np.cumsum(f) / SR) / k for k in range(1, 12)) * (np.sin(2 * np.pi * r.uniform(2, 3.5) * t) > -.2) * .06


bad = [i for i in range(5) if any(k >= 0 for k in key_of(talk(i))[2])] + [k for k in key_of(rng.standard_normal(SR * 15) * .05)[2] if k >= 0]
check("聽伴奏：講話聲、雜音不會被當成調", not bad, str(bad))
# ---- 六種修音風格：一種比一種明顯；自然的保留顫音，電的變平
NAT = dict(mode="natural", key_bgm=0)
EL = dict(mode="electro", key_bgm=0, strength=1.0, tol=0.0)
STY = {"自然修音": dict(NAT, speed=80 / 400, flex=.30, humanize=.8, strength=.90, tol=.10), "通用型": dict(NAT, speed=50 / 400, flex=.25, humanize=.5, strength=.95, tol=.05),
       "流行網感": dict(NAT, speed=35 / 400, flex=.25, humanize=.8, strength=1.0, tol=.03), "R&B 絲滑": dict(EL, speed=20 / 400, flex=.20, humanize=.2),
       "說唱電感": dict(EL, speed=10 / 400, flex=.05, humanize=.1), "電鰻": dict(EL, speed=0.0, flex=0.0, humanize=0.0)}


def line(notes, glide=0.05):
    """notes: [(音高, 秒)] → 每個樣本的音高，換音用滑的。"""
    m = np.concatenate([np.full(int(SR * d), float(n)) for n, d in notes])
    w = np.hanning(int(SR * glide)); w /= w.sum()
    return np.convolve(np.pad(m, len(w), "edge"), w, "same")[len(w):-len(w)]


def pitch(o, hop=120, H=256):
    """真的去量送出去的聲音音高（每 10 ms 一格，YIN）。"""
    d = resample_poly(np.asarray(o, np.float64), 1, 4)
    fs, TM, tm, out = SR / 4, 150, 14, []
    for s in range(0, len(d) - H - TM - 1, hop):
        g = d[s:s + H + TM + 1]
        if np.sqrt(np.mean(g[:H] ** 2)) < 0.004:
            out.append(np.nan); continue
        df = np.array([np.sum((g[:H] - g[t:t + H]) ** 2) for t in range(TM + 1)])
        c = np.ones(TM + 1); c[1:] = df[1:] * np.arange(1, TM + 1) / np.maximum(np.cumsum(df[1:]), 1e-12)
        k = np.where(c[tm:TM] < 0.15)[0]
        if not len(k):
            out.append(np.nan); continue
        t = k[0] + tm
        while t + 1 < TM and c[t + 1] < c[t]:
            t += 1
        a, b, e = c[t - 1], c[t], c[t + 1]
        out.append(69 + 12 * np.log2(fs / (t + (a - e) / (2 * (a - 2 * b + e) + 1e-12)) / 440))
    return (np.arange(len(out)) * hop + H / 2) / fs, np.array(out)


def out_pitch(m, **kw):
    """唱的音高 m（每個樣本）→ 實際送出去的聲音，音高是多少。"""
    return pitch(run(voice(m, form=(500, 1000, 2500)), 128, **kw))


err = np.array([.32, -.28, .22, -.35, .30, -.25, .18, -.30])
tune_ = [(60, .5), (62, .24), (64, .5), (65, .24), (67, .5), (69, .24), (67, .5), (64, .24)]
m = line([(n + e, d) for (n, d), e in zip(tune_, err)])
rows = {}
for nm, kw in STY.items():
    t, p = out_pitch(m, **kw)
    k, L, S_ = 0.0, [], []
    for (n, d) in tune_:
        q = p[(t > k + d * .45) & (t < k + d * .92)]
        (L if d > .4 else S_).append(abs(np.nanmedian(q) - n) * 100)
        k += d
    rows[nm] = (np.mean(L), np.mean(S_))
s_ = "　".join("%s %.0f/%.0f" % (k, *v) for k, v in rows.items())
v = list(rows.values())
check("自然修音真的有修：長音偏差從 30 音分修到 10 以內", v[0][0] < 10, s_)
check("六種風格一種比一種準（長音＋短音）", all(sum(v[i]) >= sum(v[i + 1]) - 0.6 for i in range(5)) and sum(v[0]) > 2 * sum(v[5]), s_)
tt = np.arange(int(SR * 2.0)) / SR
vm = 64.25 + 0.35 * np.sin(2 * np.pi * 5.5 * tt)
dep = {}
for nm, kw in STY.items():
    t, p = out_pitch(vm, **kw)
    dep[nm] = float(np.nanstd(p[(t > .9) & (t < 1.9)]) / 0.2475)
check("自然修音、通用型、流行網感：顫音留著 85% 以上", all(dep[k] > 0.85 for k in ("自然修音", "通用型", "流行網感")), " ".join("%s %.0f%%" % (k, d * 100) for k, d in dep.items()))
check("電鰻：顫音被拉平（剩不到一半）", dep["電鰻"] < 0.5)
# 只差半音的兩個音（E→F）：滑上去唱得偏低，要修到 F，不能一直黏在 E（以前會）
m = line([(60, .3), (64, .10), (64.66, .7)], .04)
for nm in ("自然修音", "R&B 絲滑", "電鰻"):
    t, p = out_pitch(m, **STY[nm])
    q = np.nanmedian(p[(t > .75) & (t < 1.05)])
    check("%s：唱 F 唱低一點 → 修到 F，不會被拉去 E" % nm, abs(q - 65) < 0.12, "%.2f" % q)
# 換音的時候不能往反方向推：從低的音跳上去，送出去的音高不可以比唱的還多跑超過 0.25 半音
m = line([(60.2, .4), (64.2, .4), (67.2, .4), (62.2, .4), (69.2, .4)], .06)
for nm in ("自然修音", "通用型", "流行網感"):
    t, p = out_pitch(m, **STY[nm])
    _, inf = run(voice(m), 128, info=True, **STY[nm])
    mv = np.abs(inf[int(SR * .1 / 128):, 4]).max()
    check("%s：換音的時候不會亂推" % nm, mv < 0.35, "偏 0.2 半音，最多移動 %.2f 半音" % mv)
# 專屬變聲開著時：調要用「變聲後」的音高判斷（沒有伴奏、只聽歌聲）
sc = [60, 62, 64, 65, 67, 69, 71, 72, 67, 64, 60, 67, 65, 62, 60, 64]
_, inf = run(voice(line([(n - 1.5, .4) for n in sc])), 128, info=True, card=True, mode="electro", strength=1.0)
check("沒有伴奏：用變聲後的音高判斷調（C 大調）", int(inf[-1][3]) == 0, "調 %d" % int(inf[-1][3]))
_, inf = run(voice(line([(n - 1.5, .4) for n in sc])), 128, info=True, card=True, mode="electro", strength=1.0, key_bgm=8, mask_bgm=0)
check("有伴奏：照伴奏的調", int(inf[-1][3]) == 8)
# ---- 全部一起開也不吃電腦
big = voice(62, 4.0)
t0 = time.perf_counter()
o = run(big, block=128, card=True, mode="electro", tone=4, warm=0.5, loud=0.8, thick=0.5, widen=0.5, clarity=0.5, rv1_type=6, rv1_mix=0.3, rv2_type=7, rv2_mix=0.3,
        rv3_type=4, rv3_mix=0.2, **{k: 1.0 for k in GOLD})
load = (time.perf_counter() - t0) / 4.0
check("全部一起開：電腦忙碌度 < 25%", load < 0.25, "%.0f%%" % (load * 100))
check("全部一起開：聲音有效、不破音", np.all(np.isfinite(o)) and np.max(np.abs(o)) <= 1.0)
# ---- 沙沙聲：去齒音不能一塊一塊跳；很小聲的高音雜聲（降噪開著時）要變小，ㄘㄙ不動
rng_ = np.random.default_rng(5)
hp6 = butter(4, 7000, "hp", fs=SR, output="sos")
hiss_ = sosfilt(hp6, rng_.standard_normal(SR * 3)).astype(np.float32)
ooh_, aah_ = [sosfilt(butter(8, c_, "lp", fs=SR, output="sos"), voice(62, 3.0, form=f_)).astype(np.float32) for c_, f_ in ((2200, (350, 750, 1600)), (6000, (800, 1300, 2900)))]
v_, aah_ = [q_ / np.sqrt((q_ ** 2).mean()) * 0.1 for q_ in (ooh_, aah_)]
soft_ = hiss_ / np.sqrt((hiss_ ** 2).mean()) * 0.1 * 10 ** (-32 / 20)
gate_s = np.zeros(SR * 3, np.float32)
for k_ in range(3):
    gate_s[int(SR * (0.8 + k_ * .7)):int(SR * (0.92 + k_ * .7))] = 1
sss_ = hiss_ / np.sqrt((hiss_ ** 2).mean()) * 0.08 * gate_s
mix_ = (v_ + soft_ + sss_).astype(np.float32)
h_ = lambda o: sosfilt(hp6, o)
o0, o1 = run(mix_, 480, gate=0.0), run(mix_, 480, gate=1.0)
lag_ = np.arange(len(mix_))
quiet_ = (np.roll(gate_s, 900) == 0) & (np.roll(gate_s, -900) == 0) & (lag_ > SR * .5) & (np.roll(gate_s, 3000) == 0)
s_on = (np.roll(gate_s, 1500) == 1) & (np.roll(gate_s, 0) == 1)
d_q, d_s = dB(h_(o1)[quiet_], h_(o0)[quiet_]), dB(h_(o1)[s_on], h_(o0)[s_on])
a0_, a1_ = run((aah_ + soft_).astype(np.float32), 480, gate=0.0), run((aah_ + soft_).astype(np.float32), 480, gate=1.0)
d_a = dB(h_(a1_)[SR:], h_(a0_)[SR:])
check("降噪開著：唱「嗚」高音雜聲少 6 dB 以上、「啊」4 dB 以上；ㄘㄙ不動", d_q < -6 and d_a < -4 and abs(d_s) < 0.8, "嗚 %.1f dB、啊 %.1f dB、ㄘㄙ %.1f dB" % (d_q, d_a, d_s))
half_ = run((aah_ + soft_).astype(np.float32), 480, gate=0.5)
check("降噪拉一半，沙沙就只收一半", 0.35 < dB(h_(half_)[SR:], h_(a0_)[SR:]) / d_a < 0.65, "%.1f dB" % dB(h_(half_)[SR:], h_(a0_)[SR:]))
air_ = hiss_ / np.sqrt((hiss_ ** 2).mean()) * 0.1 * 10 ** (-17 / 20)
b0_, b1_ = run((aah_ + air_).astype(np.float32), 480, gate=0.0), run((aah_ + air_).astype(np.float32), 480, gate=1.0)
check("降噪開著：高音本來就大聲的地方（氣音唱法、輕的子音）不動，不會變悶", abs(dB(h_(b1_)[SR:], h_(b0_)[SR:])) < 1.0, "%.1f dB" % dB(h_(b1_)[SR:], h_(b0_)[SR:]))
lo6 = butter(4, 3000, "lp", fs=SR, output="sos")
check("降噪開著：人聲本體不變", abs(dB(sosfilt(lo6, o1)[SR:], sosfilt(lo6, o0)[SR:])) < 0.1)
d1, d4 = run(mix_, 128, deess=1.0), run(mix_, 480, deess=1.0)
n_ = min(len(d1), len(d4))
check("去齒音：跟一次處理多少無關（以前一塊 10 毫秒跳一次，每個ㄘㄙ頭尾都沙一下）", dB((d1[:n_] - d4[:n_])[SR // 2:], d1[SR // 2:n_]) < -60, "差 %.0f dB" % dB((d1[:n_] - d4[:n_])[SR // 2:], d1[SR // 2:n_]))
r_s = dB(h_(d4)[s_on], h_(o0)[s_on])
check("去齒音：ㄘㄙ有壓下來、母音不動", r_s < -5 and abs(dB(sosfilt(lo6, d4)[quiet_], sosfilt(lo6, o0)[quiet_])) < 0.3, "ㄘㄙ %.1f dB" % r_s)
nh0, nh1 = run((voice(62, 2.0) * np.r_[np.ones(SR), np.full(SR, .15)] + soft_[:SR * 2]).astype(np.float32), 128), run((voice(62, 2.0) * np.r_[np.ones(SR), np.full(SR, .15)] + soft_[:SR * 2]).astype(np.float32), 128, gq_near=1.0)
z_ = slice(int(SR * 1.4), int(SR * 1.9))
check("貼耳：拉近的是聲音本體，沙沙的高音不會跟著變大", dB(sosfilt(lo6, nh1)[z_], sosfilt(lo6, nh0)[z_]) > 3 and dB(h_(nh1)[z_], h_(nh0)[z_]) < dB(sosfilt(lo6, nh1)[z_], sosfilt(lo6, nh0)[z_]) - 2,
      "本體 %+.1f dB、高音 %+.1f dB" % (dB(sosfilt(lo6, nh1)[z_], sosfilt(lo6, nh0)[z_]), dB(h_(nh1)[z_], h_(nh0)[z_])))

print("\n全部通過" if not fails else "\n%d 項失敗" % fails)
sys.exit(1 if fails else 0)
