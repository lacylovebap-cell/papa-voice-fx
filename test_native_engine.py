"""底層引擎整條流程測試（用 miniaudio 的空裝置，不需要真的聲卡；用內建測試音代替麥克風）。"""
import os
import sys
import tempfile
import time
import wave

import ctypes
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import native_engine as ne

ne.LIB.papa_use_null_backend(1)
fails = 0


def check(name, ok, d=""):
    global fails
    fails += (not ok)
    print(("PASS  " if ok else "FAIL  ") + name + ("  " + d if d else ""))


ins, outs = ne.list_devices()
check("讀得到裝置清單", len(ins) >= 1 and len(outs) >= 1, "%s / %s" % (ins, outs))
e = ne.Engine()
e.set_params(mode="off", card=True, comp=0.0, verb=0.0, deess=0.4, color="原本")
for g in ("inp", "mon", "out", "bgm"):
    e.set_gain(g, 1.0)
ne.LIB.papa_set(b"test_tone_hz", 220.0)
e.start(ins[0][0], outs[0][0], outs[0][0], block=128, backing=outs[0][1])
check("引擎啟動", e.running)
time.sleep(1.5)
lv = e.lv
check("麥克風、耳機、直播三條都有聲音", lv["inp"] > 0.1 and lv["mon"] > 0.1 and lv["out"] > 0.1, str({k: round(v, 3) for k, v in lv.items()}))
f, det, tgt = e.info
check("偵測到音高（測試音 220Hz）", abs(f - 220) < 3, "%.1f Hz" % f)
check("聲卡變音生效（移動 +1.5 半音）", abs(e.fx.tuner.cur - 1.5) < 0.05, "%.2f" % e.fx.tuner.cur)
check("延遲估計合理（< 80 ms）", 0 < e.latency_ms < 80, "%.1f ms" % e.latency_ms)

# 即時改參數：開電音
e.set_params(mode="electro", strength=1.0, speed=0.0)
time.sleep(0.5)
check("即時切到電音（有目標音）", e.info[2] is not None, str(e.info))

# 錄音 → 檢查錄到的聲音是升調後的音高
e.start_recording()
time.sleep(1.2)
secs = e.stop_recording()
check("錄音約 1.2 秒", 1.0 < secs < 1.5, "%.2f s" % secs)
wet = e._rec("wet")
dry = e._rec("dry")


def est(x):
    x = x[len(x) // 4: len(x) // 4 + 8192].astype(float)
    lo, hi = 48000 // 900, 48000 // 70
    ac = np.array([np.dot(x, x) / len(x)] + [np.dot(x[:-t], x[t:]) / (len(x) - t) for t in range(1, hi + 2)])
    b = lo + int(np.argmax(ac[lo:hi + 1]))
    for t in range(lo, b):
        if ac[t] > 0.85 * ac[b] and ac[t] >= ac[t - 1] and ac[t] >= ac[t + 1]:
            b = t
            break
    return 48000 / b


fw, fd = est(wet), est(dry)
check("錄到的原聲是 220Hz、直播出去的聲音是升調後", abs(fd - 220) < 4 and fw > 228, "原聲 %.1f／處理後 %.1f" % (fd, fw))
p = os.path.join(tempfile.gettempdir(), "papa_native.wav")
e.save_wav("wet", p)
with wave.open(p) as w:
    check("WAV 存檔正確", w.getframerate() == 48000 and w.getnframes() == len(wet))
check("可以在耳機播放錄音", e.play("wet") and e.playing)
time.sleep(0.3)
e.stop_play()
time.sleep(0.05)
check("停止播放", not e.playing)

# 暫存多段：取出錄音、播放任一段
take = e.get_recording("wet")
check("取出錄音（暫存用）", len(take) == len(wet))
check("播放暫存的某一段", e.play_array(take[:24000]) and e.playing)
time.sleep(0.8)
check("那一段播完自動停", not e.playing)
# 錄好拿走後放掉錄音記憶體（平常不佔 230 MB）；再按錄音會重新準備，照樣錄得到
e.rec_release()
check("放掉錄音記憶體後，引擎裡沒有舊錄音了", not e.has_recording())
e.start_recording()
time.sleep(0.6)
_s2 = e.stop_recording()
_w2 = e._rec("wet")
check("放掉之後再錄一次也正常", 0.4 < _s2 < 0.9 and len(_w2) == int(round(_s2 * 48000)) and float(np.max(np.abs(_w2))) > 0.05,
      "%.2f s、%d 點" % (_s2, len(_w2)))
for _ in range(20):                     # 停錄音當下馬上放掉：不會當掉（以前聲音那條線可能還在寫）
    e.start_recording(); time.sleep(0.003); e.stop_recording(); e.rec_release()
check("一直開關錄音、馬上放掉記憶體也不會當掉", e.running and not e.recording)

# 停止、再開（不同緩衝大小）
for blk in (64, 256, 512):
    e.stop()
    e.start(ins[0][0], outs[0][0], outs[0][0], block=blk)
    ok = False
    for _ in range(40):
        time.sleep(0.05)
        e._cache = None
        if e.lv["mon"] > 0.1 and e.lv["out"] > 0.1:
            ok = True
            break
    check("緩衝 %d 正常運作" % blk, ok)
# 伴奏緩衝：耳機每次要 480（Realtek 常見）時伴奏不能斷；舊的固定緩衝會斷（確認測試真的測得到）
for r, w in ((128, 128), (128, 480), (480, 480), (480, 128), (512, 480)):
    n_new = ne.LIB.papa_test_bgm_sim(128, r, w, 80.0, 30.0, 1)
    check("伴奏不斷：耳機每次 %d、伴奏每次 %d" % (r, w), n_new == 0, "斷 %d 次" % n_new)
check("對時緩衝自己會留夠：就算給很小的固定緩衝也不會斷", ne.LIB.papa_test_bgm_sim(128, 480, 480, 80.0, 30.0, 0) == 0)


# 對時緩衝不能讓音高抖（舊版每 10 毫秒就調一次速度，音高抖 0.2～1.5%，聽起來電電的）
def ring_flutter(r, w, ppm, target=256, secs=12.0, jit=0.0004):
    cap = 48000 * int(secs + 2)
    buf = (ctypes.c_float * cap)()
    u = ctypes.c_long(0)
    n = ne.LIB.papa_test_ring_tone(r, w, ppm, secs, jit, target, buf, cap, ctypes.byref(u))
    y = np.frombuffer(buf, np.float32, n).astype(np.float64)[48000 * 6:]
    t = np.arange(len(y)) / 48000
    z = np.convolve(y * np.exp(-2j * np.pi * 1000 * t), np.ones(48) / 48, mode="valid")
    f = np.diff(np.unwrap(np.angle(z))) * 48000 / (2 * np.pi)
    win = 48000 // 4
    d = (f - np.convolve(f, np.ones(win) / win, mode="same"))[win:-win] / 1000 * 100
    return float(np.percentile(np.abs(d), 99.5)), float(np.min(np.abs(z[win:-win]))), u.value


for r, w, ppm in ((480, 480, 30), (480, 480, -30), (480, 128, 50), (128, 480, 50), (128, 128, 80), (480, 441, 100)):
    fl, amp, un = ring_flutter(r, w, ppm)
    check("對時緩衝音高不抖：讀 %d／寫 %d、時鐘差 %+d ppm" % (r, w, ppm), fl < 0.1 and amp > 0.45 and un == 0,
          "抖動 %.3f%%、最小音量 %.2f、斷 %d 次" % (fl, amp, un))
check("伴奏斷掉次數讀得到", e.bgm_underruns >= 0 and e.bgm_buffer_ms > 0, "%.1f ms" % e.bgm_buffer_ms)
# 唱歌當下（耳機）、存檔（直播混音）一樣大：總音量一起變、耳機拉超過 100% 也不會比存檔大聲
ne.LIB.papa_set(b"g_master", 2.0); ne.LIB.papa_set(b"g_mon", 4.0); ne.LIB.papa_set(b"g_out", 0.5)
time.sleep(0.6); e._cache = None
lm, lo = e.lv["mon"], e.lv["out"]
check("耳機和直播／錄音一樣大（差不到 1 dB）", lo > 0.05 and abs(20 * np.log10(lm / lo)) < 1.0, "耳機 %.3f 直播 %.3f" % (lm, lo))
ne.LIB.papa_set(b"g_master", 1.0); ne.LIB.papa_set(b"g_mon", 1.0); ne.LIB.papa_set(b"g_out", 1.0)
# 耳機伴奏：只有耳機裡的伴奏變大，直播不變
ne.LIB.papa_set(b"test_tone_hz", 0.0)
ne.LIB.papa_set(b"g_monbgm", 1.0); time.sleep(0.4); e._cache = None
o1 = e.lv["out"]
ne.LIB.papa_set(b"g_monbgm", 3.0); time.sleep(0.4); e._cache = None
o3 = e.lv["out"]
check("耳機伴奏拉大：直播的聲音不變", abs(o3 - o1) < 0.02, "%.3f → %.3f" % (o1, o3))
ne.LIB.papa_set(b"g_monbgm", 1.0); ne.LIB.papa_set(b"test_tone_hz", 220.0)
# 麥克風和耳機在不同聲卡：耳機改成各自對時（不會一陣一陣啵啵）
ne.LIB.papa_set(b"force_sep", 1.0)
e.stop()
e.start(ins[0][0], outs[0][0], outs[0][0], block=128, backing=outs[0][1])
ok = False
for _ in range(60):
    time.sleep(0.05)
    e._cache = None
    if e.lv["mon"] > 0.1 and e.lv["out"] > 0.1:
        ok = True
        break
check("不同聲卡模式：耳機和直播都有聲音", ok and e.separate and not e.duplex)
time.sleep(3.0); e._cache = None
u0 = e.mon_underruns          # 剛開始時緩衝自己調整大小，會斷幾次，不算（測試機的假音效卡時間很不準，要等久一點）
time.sleep(3.0); e._cache = None
check("不同聲卡模式：穩定後耳機緩衝很少再斷", e.mon_underruns - u0 <= 2, "開始時 %d 次，之後 3 秒多 %d 次" % (u0, e.mon_underruns - u0))
check("不同聲卡模式：延遲有算進耳機緩衝", e.latency_ms > 3, "%.1f ms" % e.latency_ms)
_dt = e.dev_timing
check("問得到麥克風、耳機實際每幾 ms、格式", all(_dt[k][0] > 0.5 and abs(_dt[k][2] - 48000) < 1 for k in ("in", "mon")), str(_dt))
check("沒勾獨佔：沒有獨佔錯誤碼", e.excl_errors == (0, 0), str(e.excl_errors))
check("沒有獨佔失敗：不用問 Windows（兩個勾都是「沒問」）",
      e.excl_probe == {"in": (-1, -1, 0), "mon": (-1, -1, 0)}, str(e.excl_probe))
check("測試裝置沒有 Windows 裝置代號、也不能改獨佔設定（不會當掉）",
      e.endpoint_id(0) == "" and e.endpoint_id(1) == "" and e.allow_exclusive(0) < 0 and e.allow_exclusive(1) < 0)
check("小幫手給錯的裝置代號：回報失敗、不會當掉", ne.allow_exclusive_id("{not-a-device}") < 0)
# 聲卡預設格式不能獨佔時，引擎自己換別的格式試（用假聲卡測；只有 Windows 有獨佔）
if os.name == "nt":
    import ctypes as _ct
    def _xf(*a):
        n = _ct.c_int(0)
        return ne.LIB.papa_test_excl_format(*a, _ct.byref(n)), n.value
    check("獨佔格式：只收 48000／16 位元雙聲道的卡 → 找得到", _xf(48000, 2, 16, 16, 0, 1)[0] == 4800016)
    check("獨佔格式：只收單聲道 24 位元 → 找得到", _xf(48000, 1, 24, 24, 0, 1)[0] == 4800024)
    check("獨佔格式：24 位元裝在 32 位元裡 → 找得到、引擎看得懂", _xf(48000, 2, 32, 24, 0, 1)[0] == 4800032)
    check("獨佔格式：只收 44100、只認舊式表頭 → 找得到", _xf(44100, 2, 16, 16, 1, 1)[0] == 4410016)
    check("獨佔格式：都不支援 → 說找不到", _xf(22050, 2, 8, 8, 0, 1)[0] == 0)
    check("獨佔格式：Windows 沒勾允許獨佔 → 問一次就停", _xf(48000, 2, 16, 16, 0, 0) == (0, 1))
# 耳機延遲拉桿：拉到「最穩」緩衝多、拉到「最快」緩衝少
ne.LIB.papa_set(b"g_monlat", 1.0); time.sleep(4.0); e._cache = None
slow = e.mon_latency_ms; u_slow = e.mon_underruns + e.health()["headphone"]["patched"]
ne.LIB.papa_set(b"g_monlat", 0.0); time.sleep(8.0); e._cache = None
fast = e.mon_latency_ms; u_fast = e.mon_underruns + e.health()["headphone"]["patched"] - u_slow
# 假音效卡的時間很不準（有時一直斷），只看它「沒有變慢」；最快那段假音效卡自己晚到的話，
# 引擎往上加一點是對的，不算錯。真正比快慢用下面算出來的對時緩衝（每次都一樣、不靠假音效卡）
check("耳機延遲拉桿：拉到最快，不會比最穩慢", fast > 0 and (fast <= slow + 1.0 or u_fast > 0),
      "最穩 %.1f ms → 最快 %.1f ms（最快那段假音效卡晚到 %d 次）" % (slow, fast, u_fast))
for rr, ww in ((480, 480), (480, 128), (128, 480), (128, 128), (441, 480)):
    worst = []
    for jit in (0.0002, 0.0012):
        ua, ub = ctypes.c_long(0), ctypes.c_long(0)
        f_fast = ne.LIB.papa_test_ring_fill(rr, ww, 50.0, 60.0, jit, 0.0, ctypes.byref(ua))
        soft = ne.LIB.papa_test_ring_soft()
        f_slow = ne.LIB.papa_test_ring_fill(rr, ww, 50.0, 60.0, jit, 1.0, ctypes.byref(ub))
        worst.append((f_fast, f_slow, ua.value + ub.value, soft))
    ok = all(ff <= fs + 0.3 and h == 0 and sft <= 3 for ff, fs, h, sft in worst)
    check("耳機延遲「最快」不會比「最穩」慢、也不會斷（讀 %d／寫 %d）" % (rr, ww), ok,
          "；".join("最快 %.1f／最穩 %.1f ms、斷 %d、補 %d" % w_ for w_ in worst))
# 伴奏延後是故意「慢慢跟」的（3 秒平均、差 1.5 ms 以內不動），測試機的假音效卡延遲卻會一直跳
# → 拿最近 3 秒的平均來比，最多等 25 秒；真的沒在跟的話等再久也不會過
time.sleep(3.0)
_h, _ok, _end = [], False, time.time() + 25.0
while not _ok and time.time() < _end:
    time.sleep(0.25); e._cache = None
    _h = (_h + [e.mon_latency_ms])[-12:]
    _ok = len(_h) == 12 and abs(e.bgm_comp_ms - sum(_h) / 12) < 3.0
check("伴奏自動延後跟著耳機實際延遲（3 秒平均差 3 ms 內）", _ok,
      "伴奏延後 %.1f ms、耳機延遲平均 %.1f ms（這 3 秒在 %.1f～%.1f 之間跳）" % (e.bgm_comp_ms, sum(_h) / len(_h), min(_h), max(_h)))
ne.LIB.papa_set(b"g_monlat", 0.5)
ne.LIB.papa_set(b"force_sep", 0.0)
# 錄音滿了不會停：無縫接下一段（測試把上限改成 2 秒）
e.stop()
ne.LIB.papa_test_rec_max(2.0)
e.start(ins[0][0], outs[0][0], outs[0][0], block=128)
time.sleep(0.5)
e.start_recording()
segs = []
t_end = time.time() + 5.2
while time.time() < t_end:
    e.rec_prepare()
    d = e.take_done()
    if d is not None:
        segs.append(len(d["wet"]))
    time.sleep(0.05)
d = e.take_done()
if d is not None:
    segs.append(len(d["wet"]))
last = e.stop_recording()
total = sum(segs) / 48000 + last
check("錄音滿了自動接下一段，不會停、不會漏", len(segs) >= 2 and all(abs(x - 96000) < 2 for x in segs) and total > 4.5,
      "滿的段數 %d、最後一段 %.1f 秒、總共 %.1f 秒" % (len(segs), last, total))
e.stop()
ne.LIB.papa_test_rec_max(300.0)
e.start(ins[0][0], outs[0][0], outs[0][0], block=128)
time.sleep(0.3)
same = lambda x, y: ne.LIB.papa_test_same_card(x.encode("utf8"), y.encode("utf8")) == 1
check("同一張聲卡判斷：G3 麥克風＋G3 喇叭＝同一張", same("五星级的 (Tenlamp G3 SoundCard)", "喇叭 (Tenlamp G3 SoundCard)"))
check("同一張聲卡判斷：G3 麥克風＋Realtek 喇叭＝不同張", not same("五星级的 (Tenlamp G3 SoundCard)", "喇叭 (Realtek High Definition Audio)"))
check("沒有處理錯誤", ne.LIB is not None and e._st()[12] == 0)
e.stop()
check("停止後不再運作", ne.LIB.papa_running() == 0)
# 唱很久：兩張聲卡各走各的，Windows 偶爾卡一下（平均每 25 秒 1～4 毫秒、每 4 分鐘 6～18 毫秒），連續 2 小時
for _ml, _nm in ((0.0, "拉桿最快"), (1.0, "拉桿最穩"), (-1.0, "完全不准多存，每次都用補的")):
    _bad = []
    for _s in range(2):
        _o = (ctypes.c_double * 6)()
        ne.LIB.papa_test_ring_long(120.0, _ml, _s, _o)
        if _o[0] or _o[2] > 0.5 or _o[3] > 1.6 or _o[1] > (25 if _ml >= 0 else 200):
            _bad.append([round(v, 1) for v in _o])
    check("連續直播 2 小時（%s）：沒有空洞、補的地方波形接得起來（不會啵）" % _nm, not _bad, "斷 %d、補 %d 次，最長無聲 %.1f ms，突變 %.1f 倍，平均緩衝 %.1f ms %s" % (_o[0], _o[1], _o[2], _o[3], _o[4], _bad))
# 防破音：音量平滑地降、左右一起、永遠不超過上限；不太大聲時原封不動（只晚 1.3 毫秒）
_FP = ctypes.POINTER(ctypes.c_float)
def _lim(l, r=None, blk=480):
    a = np.array(l, np.float32); b = None if r is None else np.array(r, np.float32)
    ne.LIB.papa_test_limiter(a.ctypes.data_as(_FP), None if b is None else b.ctypes.data_as(_FP), len(a), blk)
    return a if b is None else (a, b)
_x = np.concatenate([np.full(9600, 0.5), np.full(4800, 1.8), np.full(48000, 0.5)]).astype(np.float32)
_g = _lim(_x)[64:] / _x[:-64]
check("防破音：不會一塊一塊跳（以前一個取樣就掉 5 dB，那就是沙沙聲）", float(np.abs(np.diff(_g)).max()) < 0.02 and abs(float(_lim(_x).max()) - 0.89) < 1e-4, "每個取樣最多變 %.3f" % float(np.abs(np.diff(_g)).max()))
check("防破音：大聲過後慢慢放回來", _g[14400 + 1000] < 0.6 and _g[-1] > 0.99, "%.2f → %.2f" % (_g[15400], _g[-1]))
_t = np.arange(48000) / 48000
_l, _r = 1.5 * np.sin(2 * np.pi * 220 * _t), 0.4 * np.sin(2 * np.pi * 330 * _t)
_a, _b = _lim(_l, _r)
_gl = np.abs(_a[24064:40064]).max() / 1.5; _gr = np.abs(_b[24064:40064]).max() / 0.4
check("防破音：左右用同一個音量、都不超過上限", abs(_gl - _gr) < 0.01 and max(np.abs(_a).max(), np.abs(_b).max()) <= 0.8901, "%.3f %.3f" % (_gl, _gr))
_q = (0.5 * np.sin(2 * np.pi * 300 * _t)).astype(np.float32)
check("防破音：不太大聲時完全不動", float(np.abs(_lim(_q)[64:] - _q[:-64]).max()) == 0.0)
check("防破音：一次處理多少都一樣", float(np.abs(_lim(_x, blk=128) - _lim(_x, blk=480)).max()) < 1e-6)
# 完全安靜很久之後（例如降噪全關住、休息時），處理不能突然變很吃電腦（以前混響尾巴掉進「極小數字」會慢 7 倍 → 啵）
import native_fx as _nf
_h = _nf.LIB.papa_fx_create(48000.0, 15.0)
for _k, _v in dict(card=1, mode=1, strength=0.9, speed=0.2, comp=0.45, loud=0.5, clarity=0.5, thick=0.3, widen=0.5, deess=0.6,
                   gate=1.0, dehum=1, rv1_type=6, rv1_mix=0.13, rv1_size=0.9, rv2_type=4, rv2_mix=0.08, rv2_size=1.0,
                   rv3_type=5, rv3_mix=0.05, rv3_size=1.0).items():
    _nf.LIB.papa_fx_set(_h, _k.encode(), float(_v))
_blk = 128
_x = (0.3 * np.sin(2 * np.pi * 330 * np.arange(48000 * 2) / 48000)).astype(np.float32)
for _s in range(0, len(_x), _blk):
    _seg = np.ascontiguousarray(_x[_s:_s + _blk])
    _nf.LIB.papa_fx_process(_h, _seg.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), _blk)
_z = np.zeros(_blk, np.float32)
_p = _z.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
_times = []
for _c in range(15):                    # 安靜 150 秒（以前大約 40 秒後就開始變慢）
    _t0 = time.perf_counter()
    for _ in range(48000 * 10 // _blk):
        _z[:] = 0
        _nf.LIB.papa_fx_process(_h, _p, _blk)
    _times.append(time.perf_counter() - _t0)
_nf.LIB.papa_fx_destroy(_h)
check("安靜很久之後處理不會變慢（極小數字直接當 0）", max(_times[3:]) < 3.0 * min(_times[:3]),
      "前 30 秒每 10 秒 %.2f s，之後最慢 %.2f s" % (min(_times[:3]), max(_times[3:])))
print("\n全部通過" if not fails else "\n%d 項失敗" % fails)
sys.exit(1 if fails else 0)
