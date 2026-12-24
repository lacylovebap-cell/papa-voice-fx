"""新效果測試：和聲、合唱、男聲、娃娃音、老唱片、回音、空靈、音色、溫暖、聽伴奏判斷調（只有 C++ 引擎有）。
執行：python test_new_fx.py"""
import ctypes
import sys
import time
import numpy as np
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
    f0 = 440 * 2 ** ((m - 69) / 12)
    y = np.zeros(n)
    for h in range(1, 40):
        f = f0 * h
        a = sum(g / (1 + ((f - c) / bw) ** 2) for c, bw, g in zip(form, (90, 110, 170), (1, .6, .35))) / 1.0 + 0.02 / h
        y += np.where(f < 11000, a, 0) * np.sin(2 * np.pi * h * ph + h * h * 0.4)
    return (y / np.max(np.abs(y)) * 0.4).astype(np.float32)


def run(x, block=256, stereo=False, prep=None, **kw):
    fx = nf.VoiceFx(SR, window_ms=15.0)
    fx.set(**{"comp": 0.0, "verb": 0.0, **kw})
    o, s = np.zeros(len(x), np.float32), np.zeros(len(x), np.float32)
    for i in range(0, len(x) - block + 1, block):
        if prep:
            prep(fx, i / SR)
        o[i:i + block] = fx.process(x[i:i + block])
        s[i:i + block] = fx.side
    return (o, s) if stereo else o


def spec(o):
    N = 32768
    seg = o[-N:]
    return np.fft.rfftfreq(N, 1 / SR), np.abs(np.fft.rfft(seg * np.hanning(N)))


def level(o, midi, cents=35):
    f, S = spec(o)
    c = 440 * 2 ** ((midi - 69) / 12)
    return 20 * np.log10(S[(f > c * 2 ** (-cents / 1200)) & (f < c * 2 ** (cents / 1200))].max() + 1e-9)


def f0(o):
    x = o[len(o) // 2:len(o) // 2 + 8192].astype(np.float64)
    lo, hi = SR // 900, SR // 70
    ac = np.array([np.dot(x[:-t], x[t:]) / (np.sqrt(np.dot(x[:-t], x[:-t]) * np.dot(x[t:], x[t:])) + 1e-12) for t in range(lo, hi)])
    k = next(i for i in range(1, len(ac) - 1) if ac[i] > 0.93 * ac.max() and ac[i] >= ac[i - 1] and ac[i] >= ac[i + 1])
    a, b, c = ac[k - 1:k + 2]
    return 69 + 12 * np.log2(SR / (lo + k + 0.5 * (a - c) / (a - 2 * b + c)) / 440)


def center(o):
    f, S = spec(o)
    k = (f > 200) & (f < 5000)
    return float((f[k] * S[k] ** 2).sum() / (S[k] ** 2).sum())


def rms(o):
    return float(np.sqrt(np.mean(np.asarray(o, np.float64) ** 2)) + 1e-12)


x = voice(62)
base = run(x)
# ---- 換聲線：音高、聲線分開
d = run(x, vmix=1.0, vform=4.0)
check("娃娃音：音高不變（唱歌不會走音）", abs(f0(d) - 62) < 0.15, "%.2f" % f0(d))
check("娃娃音：聲線變細（共鳴往上）", center(d) > center(base) * 1.12, "%.0f → %.0f Hz" % (center(base), center(d)))
m = run(x, vmix=1.0, vform=-4.5, vpitch=-12.0)
check("男聲：剛好低八度（還是在歌的調上）", abs(f0(m) - 50) < 0.15, "%.2f" % f0(m))
check("男聲：聲線變粗（共鳴往下）", center(m) < center(base) * 0.9, "%.0f → %.0f Hz" % (center(base), center(m)))
check("換聲線：大小聲跟原本差不多", all(abs(20 * np.log10(rms(o[SR // 2:]) / rms(base[SR // 2:]))) < 3 for o in (d, m)))
# ---- 和聲：C 大調裡，唱 E 疊 G（+3）、唱 C 疊 E（+4）、唱 A 疊 C（+3）
for note, up in ((64, 3), (60, 4), (69, 3), (67, 4)):
    o = run(voice(note, 1.6), mode="electro", strength=1.0, speed=0.05, key_src=2, harm_hi=0.6)
    on, off = level(o, note + up), level(o, note + (7 - up))
    check("和聲：唱 %d 疊上 %+d 半音（在調內的三度）" % (note, up), on > off + 15, "對的 %.0f dB、錯的 %.0f dB" % (on, off))
o = run(voice(64, 1.6), mode="electro", strength=1.0, speed=0.05, key_src=2, harm_lo=0.6)
check("低音和聲：低一點的那個三度（-9）", level(o, 55) > level(o, 56) + 15)
o = run(voice(64, 1.6), mode="electro", strength=1.0, speed=0.05, key_src=1, harm_hi=0.6)
check("還不知道調的時候：先不疊（不會疊錯音）", level(o, 67) < level(o, 64) - 35, "%.0f dB" % (level(o, 67) - level(o, 64)))
# ---- 合唱
c, cs = run(x, stereo=True, choir=0.65, choir_oct=0.45)
check("合唱：有低八度、耳機左右變寬、不破音", level(c, 50) > level(base, 50) + 20 and rms(cs[SR // 2:]) > 0.05 * rms(c[SR // 2:]) and np.max(np.abs(c)) < 1.0)
# ---- 主唱不延遲（和聲、合唱是疊上去的）
q = np.concatenate([np.zeros(SR // 2, np.float32), voice(62, 0.8)])
on0 = np.argmax(np.abs(run(q)) > 0.05)
for nm, kw in (("和聲", dict(harm_hi=0.5, harm_lo=0.4, key_src=2)), ("合唱", dict(choir=0.65, choir_oct=0.45))):
    on1 = np.argmax(np.abs(run(q, **kw)) > 0.05)
    check("%s：主唱不會變慢" % nm, on1 - on0 < 48, "%.2f ms" % ((on1 - on0) / 48))
# ---- 專屬變聲開著時：每個新效果都聽不到原聲（原聲唱 62.0，變聲後是 63.5）
rawv = voice(62, 1.8)
ref_c = run(rawv, card=True)
for nm, kw in (("和聲", dict(harm_hi=0.5, harm_lo=0.4, key_src=2)), ("合唱", dict(choir=0.65, choir_oct=0.45)), ("男聲", dict(vmix=1.0, vform=-4.5, vpitch=-12.0)),
               ("娃娃音", dict(vmix=1.0, vform=4.0)), ("老唱片", dict(vinyl=True, vinyl_wow=0.0, vinyl_noise=0.0)), ("音色＋溫暖", dict(tone=1, warm=0.6))):
    o = run(rawv, card=True, **kw)
    main = max(level(o, 63.5), level(o, 51.5))
    check("%s：不會漏出原聲" % nm, level(o, 62.0) < main - 30, "原聲那個音比輸出小 %.0f dB" % (main - level(o, 62.0)))
# ---- 開關不會啵：開著唱的時候切換，波形不會突然跳
def toggled(kw):
    fx_on = {"v": None}
    def prep(fx, t):
        want = int(t / 0.25) % 2 == 1
        if want != fx_on["v"]:
            fx_on["v"] = want
            fx.set(**{k: (v if want else (False if isinstance(v, bool) else 0)) for k, v in kw.items()})
    o = run(voice(62, 2.0), prep=prep)
    return float(np.max(np.abs(np.diff(o))))
steady = float(np.max(np.abs(np.diff(run(voice(62, 2.0))))))
for nm, kw in (("娃娃音", dict(vmix=1.0, vform=4.0)), ("男聲", dict(vmix=1.0, vform=-4.5, vpitch=-12.0)), ("合唱", dict(choir=0.65, choir_oct=0.45)),
               ("老唱片", dict(vinyl=True, vinyl_noise=0.0)), ("音色", dict(tone=1)), ("溫暖", dict(warm=0.6))):
    j = toggled(kw)
    check("%s：唱到一半切換不會啵" % nm, j < steady * 2.6, "最大跳動 %.2f 倍" % (j / steady))
# ---- 邊唱邊切換效果／一鍵：高頻瞬間尖峰（「啵」）不能比兩邊平常唱的時候大
from scipy.signal import butter, sosfilt
from scipy.ndimage import maximum_filter1d
_hp = butter(4, 5000, "hp", fs=SR, output="sos")
def spikes(o):
    h = np.abs(sosfilt(_hp, o)); return h[:len(h) // 48 * 48].reshape(-1, 48).max(1)
A0 = dict(card=True, mode="off", phone=False, phone_dist=0.25, machine=False, robot_fx=0.0, metal=0.0, electro_fx=0.0, comp=0.42, color="原本", eq_lo=0.0, eq_mid=2.0,
          eq_hi=2.0, loud=0.5, clarity=0.4, thick=0.25, widen=0.6, tone=0, warm=0.0, vmix=0.0, vform=0.0, vpitch=0.0, harm_hi=0.0, harm_lo=0.0, choir=0.0, choir_oct=0.0,
          vinyl=False, vinyl_noise=0.0, key_src=2, rv1_type=6, rv1_mix=0.2, rv1_size=0.72, rv1_bright=0.3, rv1_pre=25.0, rv1_width=1.0, rv1_lowcut=0.0)
CHG = {"機器人": dict(mode="robot", robot_fx=1.0, metal=0.6, comp=0.55, eq_hi=1.0), "電話": dict(phone=True, phone_dist=0.34, eq_mid=0.0, eq_hi=0.0, comp=0.6),
       "答錄機": dict(machine=True, comp=0.6), "電音": dict(mode="electro", electro_fx=0.6, metal=0.3, color="人聲修飾"), "和聲": dict(mode="electro", speed=0.06, harm_hi=0.5, harm_lo=0.4, color="人聲修飾"),
       "合唱": dict(choir=0.65, choir_oct=0.45), "男聲": dict(vmix=1.0, vform=-4.5, vpitch=-12.0), "娃娃音": dict(vmix=1.0, vform=4.0), "老唱片": dict(vinyl=True),
       "一鍵（大廳）": dict(rv1_type=4, rv1_mix=0.22, rv1_size=0.94, rv1_bright=0.7, rv1_pre=70.0, rv1_lowcut=250.0, clarity=0.7, thick=0.55),
       "一鍵（回音＋御姐）": dict(rv1_type=7, rv1_mix=0.14, rv1_size=0.0, rv1_pre=22.0, tone=1, warm=0.45, loud=0.65, thick=0.7, clarity=0.15),
       "同一種混響換設定": dict(rv1_size=0.95, rv1_bright=0.8, rv1_pre=60.0, rv1_lowcut=300.0, rv1_width=0.4), "無效果": dict(comp=0.0, loud=0.0, clarity=0.0, thick=0.0, widen=0.0, eq_mid=0.0, eq_hi=0.0, rv1_mix=0.0)}
vib = 62 + 0.25 * np.sin(2 * np.pi * 5.5 * np.arange(int(SR * 4)) / SR)
sing = voice(vib) * 0.8 + (np.random.default_rng(2).standard_normal(int(SR * 4)) * 0.004).astype(np.float32)
sA = spikes(run(sing, 128, **A0))
for nm, ch in CHG.items():
    B0 = {**A0, **ch}
    st = {"k": None}
    def prep(fx, t):
        k = int(t / 0.37) % 2
        if k != st["k"]:
            st["k"] = k; fx.set(**(B0 if k else A0))
    hi = maximum_filter1d(np.maximum(sA, spikes(run(sing, 128, **B0))), 41)
    o = run(sing, 128, prep=prep)
    r = spikes(o) / (hi[:len(o) // 48] + 0.0015)
    check("唱到一半切「%s」：不會啵" % nm, r[400:].max() < 2.0 and np.max(np.abs(o)) < 1.0, "最大 %.2f 倍" % r[400:].max())
# ---- 換一種混響：舊的尾巴自己響完；關掉再打開：不會冒出很久以前的尾巴
q2 = np.concatenate([voice(62, 1.0), np.zeros(SR * 3, np.float32)])
HALL = dict(rv1_type=5, rv1_mix=0.4, rv1_size=0.9, rv1_bright=0.5, rv1_pre=20.0, rv1_width=1.0, rv1_lowcut=100.0)
def sw(second):
    st = {"k": 0}
    def prep(fx, t):
        if st["k"] == 0: fx.set(**HALL); st["k"] = 1
        if st["k"] == 1 and t >= 1.05: fx.set(**second); st["k"] = 2
        if st["k"] == 2 and t >= 2.5 and "rv1_mix" in second and second["rv1_mix"] == 0: fx.set(**HALL); st["k"] = 3
    return run(q2, 128, prep=prep)
keep, plate, off = run(q2, 128, **HALL), sw(dict(rv1_type=2, rv1_mix=0.05, rv1_size=0.4)), sw(dict(rv1_mix=0.0))
seg = slice(int(SR * 1.2), int(SR * 1.6))
check("換成別種混響：舊的尾巴自然響完（不會突然斷掉）", 0.7 < rms(plate[seg]) / rms(keep[seg]) < 1.3, "%.2f 倍" % (rms(plate[seg]) / rms(keep[seg])))
check("混響關掉：馬上乾淨", np.max(np.abs(off[int(SR * 1.1):int(SR * 2.4)])) < 1e-6)
check("再打開：不會冒出很久以前的尾巴", np.max(np.abs(off[int(SR * 2.5):])) < 1e-6, "%.6f" % np.max(np.abs(off[int(SR * 2.5):])))
# ---- 老唱片
z = np.concatenate([voice(62, 1.5), np.zeros(int(SR * 5), np.float32)])
v = run(z, vinyl=True, vinyl_wow=0.5, vinyl_noise=0.3)
airy = x + (np.random.default_rng(1).standard_normal(len(x)) * 0.02).astype(np.float32)          # 加一點氣音：真人唱歌高音區是氣音
f, S = spec(run(airy, vinyl=True, vinyl_noise=0.0)); f2, S2 = spec(run(airy))
hi = lambda S: np.sqrt((S[(f > 7000) & (f < 12000)] ** 2).sum())
check("老唱片：高音收掉（留聲機的味道）", hi(S) < hi(S2) * 0.4, "%.2f 倍" % (hi(S) / hi(S2)))
check("老唱片：停下來雜音會慢慢消失", rms(v[-SR:]) < 0.0006, "%.5f" % rms(v[-SR:]))
check("老唱片：唱的時候雜音很小（比人聲小 25 dB 以上）", rms(v[int(SR * 1.55):int(SR * 1.8)]) < rms(v[SR // 2:SR]) * 0.056)
# ---- 回音、空靈（混響類型 7、8）
imp = np.zeros(SR * 2, np.float32); imp[100:148] = 0.5
def rv(t, **kw):
    return run(imp, **{"rv1_type": t, "rv1_mix": 0.5, "rv1_width": 0.0, "rv1_lowcut": 0.0, "rv1_bright": 0.8, "rv1_size": 0.4, "rv1_pre": 40.0, **kw})
e = np.abs(rv(7)); pk = [float(e[100 + int(SR * 0.2 * k) - 200:100 + int(SR * 0.2 * k) + 400].max()) for k in (1, 2, 3)]
mid = float(e[100 + int(SR * 0.1):100 + int(SR * 0.18)].max())
check("回音：每 200 ms 一次、一次比一次小", pk[0] > pk[1] > pk[2] > 0 and pk[0] > 20 * mid, " ".join("%.3f" % p for p in pk))
e0 = np.abs(rv(7, rv1_size=0.0))
check("回音：重複 0＝只回一次", float(e0[100 + int(SR * 0.38):].max()) < 0.002)
sh = run(np.concatenate([voice(62, 1.0), np.zeros(SR, np.float32)]), rv1_type=8, rv1_mix=0.4, rv1_size=0.88, rv1_bright=0.65, rv1_pre=20.0, rv1_width=1.0, rv1_lowcut=100.0)
pl = run(np.concatenate([voice(62, 1.0), np.zeros(SR, np.float32)]), rv1_type=5, rv1_mix=0.4, rv1_size=0.88, rv1_bright=0.65, rv1_pre=20.0, rv1_width=1.0, rv1_lowcut=100.0)
ce = lambda o: center(o[:int(SR * 1.9)])
check("空靈：尾巴比一般混響亮（多一層高八度）", ce(sh) > ce(pl) * 1.15, "%.0f / %.0f Hz" % (ce(sh), ce(pl)))
# ---- 音色、溫暖
check("音色 0、溫暖 0：完全不改變聲音", np.array_equal(base, run(x, tone=0, warm=0.0)))
ref = spec(base)[1]
for t, nm in enumerate(("御姐", "戲腔", "耳邊", "電台", "復古"), 1):
    S = spec(run(x, tone=t))[1]
    b = lambda S, lo, hi: 10 * np.log10((S[(f > lo) & (f < hi)] ** 2).sum())
    dif = [b(S, lo, hi) - b(ref, lo, hi) for lo, hi in ((250, 400), (700, 1300), (1400, 2200), (2500, 4000), (6000, 10000))]
    check("音色「%s」聽得出差別" % nm, max(dif) - min(dif) > 3.0, " ".join("%+.0f" % d for d in dif))
# ---- 聽伴奏判斷調
def chord(ns, d=1.2):
    t = np.arange(int(SR * d)) / SR
    return sum(np.sin(2 * np.pi * 440 * 2 ** ((n - 69) / 12) * t * h) / h for n in ns for h in (1, 2, 3)) * np.exp(-t) * 0.05
nf.LIB.papa_test_key.argtypes = [ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_double, ctypes.POINTER(ctypes.c_double)]
def key_of(prog):
    y = np.repeat(np.concatenate([chord(c) for c in prog] * 3).astype(np.float32), 2)
    r = (ctypes.c_double * 2)()
    nf.LIB.papa_test_key(y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(y) // 2, float(SR), r)
    return int(r[0])
C = ([48, 60, 64, 67], [43, 59, 62, 67], [45, 57, 60, 64], [41, 57, 60, 65])                   # C G Am F
F = ([41, 56, 60, 65], [49, 56, 61, 65], [44, 56, 60, 63], [51, 55, 58, 63])                   # Fm Db Ab Eb
check("聽伴奏：C 大調的歌 → C", key_of(C) == 0)
check("聽伴奏：F 小調的歌 → 降 A 大調（音階相同）", key_of(F) == 8)
check("聽伴奏：整首升 5 個半音 → 跟著變", key_of([[n + 5 for n in c] for c in C]) == 5)
# ---- 全部一起開也不吃電腦
big = voice(62, 4.0)
t0 = time.perf_counter()
o = run(big, block=128, card=True, mode="electro", harm_hi=0.5, harm_lo=0.4, harm_oct=0.4, choir=0.7, choir_oct=0.5, vmix=1.0, vform=2.0, vinyl=True,
        tone=1, warm=0.5, loud=0.8, thick=0.5, widen=0.5, key_src=2, rv1_type=8, rv1_mix=0.3, rv2_type=7, rv2_mix=0.3, rv3_type=4, rv3_mix=0.2)
load = (time.perf_counter() - t0) / 4.0
check("全部新效果一起開：電腦忙碌度 < 40%", load < 0.40, "%.0f%%" % (load * 100))
check("全部新效果一起開：聲音有效、不破音", np.all(np.isfinite(o)) and np.max(np.abs(o)) <= 1.0)
print("\n全部通過" if not fails else "\n%d 項失敗" % fails)
sys.exit(1 if fails else 0)
