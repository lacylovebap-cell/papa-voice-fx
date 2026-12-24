"""PAPA 調音台 - 即時音訊引擎（sounddevice）

麥克風 → VoiceFx → 兩路輸出：監聽（耳機）與直播（虛擬麥克風）。
兩路輸出各自用一條 Ring 緩衝，避免不同裝置的時脈不同步造成爆音。
"""
import threading
import wave
import numpy as np

try:
    import sounddevice as sd
except Exception as e:  # 讓 GUI 能顯示錯誤，而不是直接閃退
    sd = None
    SD_ERROR = e
else:
    SD_ERROR = None

from dsp import VoiceFx, Limiter

try:
    import soundcard as sc   # 用來擷取「別的程式正在播的聲音」（WASAPI loopback）
except Exception as e:
    sc = None
    SC_ERROR = e
else:
    SC_ERROR = None

SR = 48000


def _now():
    import time
    return time.monotonic()


class Ring:
    """單一生產者/單一消費者的對時緩衝（和 native/src/engine.cpp 的 Ring 相同）。

    第 2 版（修「導進來就帶電」）：舊版每個區塊都照「當下」緩衝量決定速度，兩張卡的區塊時間一錯開，
    速度就在 ±0.5% 之間跳 → 音高每 10 毫秒抖一次（電電的）。新版緩衝量先平均、速度慢慢改，內插改成三次。
    """
    KP = 1e-5        # 緩衝多 1 個樣本 → 速度差多少
    MAXR = 0.005     # 速度最多差 0.5%
    SLEW = 0.002     # 速度每秒最多改變多少（很慢 → 聽不出音高在動）
    LO_TC = 6.0      # 低點／高點記多久（秒）：最低的那一下會記住一陣子，不會剛好又低一點就斷
    EXTRA_STEP = 128 # 斷一次就多存多少

    def __init__(self, cap):
        self.cap = cap
        self.buf = np.zeros(cap, np.float32)
        self.r = 0
        self.w = 0
        self.n = 0
        self.lock = threading.Lock()
        self.underruns = 0
        self.frac = 0.0
        self.primed = False
        self._fade_in = False
        self.wmax = 0
        self.lo = self.hi = self.avg = 0.0
        self.dr = 0.0
        self.extra = 0

    def floor_target(self, m):
        """讀取當下緩衝量的最低要求（兩邊區塊時間剛好一樣時多留一個寫入區塊）。"""
        return m + 48.0 + self.extra + max(0.0, self.wmax - (self.hi - self.lo))

    def _drop_to(self, keep):
        keep = int(keep)
        if self.n > keep:
            d = self.n - keep
            self.r = (self.r + d) % self.cap
            self.n -= d

    def write(self, x):
        with self.lock:
            m = len(x)
            if m > self.wmax:
                self.wmax = m
            if m >= self.cap:
                x = x[-self.cap:]
                m = self.cap
            over = self.n + m - self.cap
            if over > 0:
                self.r = (self.r + over) % self.cap
                self.n -= over
            idx = (self.w + np.arange(m)) % self.cap
            self.buf[idx] = x
            self.w = (self.w + m) % self.cap
            self.n += m

    def read(self, m, target):
        """讀 m 個樣本；target＝希望的平均緩衝量（下限）。速度只會很慢地微調，不會「啵」也不會抖。"""
        with self.lock:
            dt = m / SR
            if not self.primed:
                S = max(target, m + 48 + self.extra + self.wmax)
                if self.n < S:                       # 先存夠緩衝再開始播
                    return np.zeros(m, np.float32)
                self.primed = True
                self._fade_in = True                 # 重新開始：慢慢淡入，不會「啵」一下
                if self.n > S:                       # 開始時存太多：先跳掉（這時還沒出聲），不用之後慢慢追
                    self._drop_to(S)
                self.lo = self.hi = self.avg = float(self.n)
            if self.n < m * (1 + abs(self.dr)) + 4:
                # 真的不夠：把剩下的淡出到 0，而不是突然變 0
                out = np.zeros(m, np.float32)
                k = min(max(0, self.n - 1), m)
                if k:
                    idx = (self.r + np.arange(k)) % self.cap
                    out[:k] = self.buf[idx] * np.linspace(1, 0, k)
                    self.r = (self.r + k) % self.cap
                    self.n -= k
                self.underruns += 1
                self.primed = False
                self.extra = min(self.extra + self.EXTRA_STEP, 1536)
                return out
            S = max(target, self.floor_target(m))
            if self.n > 4 * S + 2 * self.wmax + m:   # 累積太多（裝置卡住後一次湧進來）：跳過
                self._drop_to(S)
                self.lo = self.hi = self.avg = float(self.n)
            x = float(self.n)
            a2 = 1 - np.exp(-dt / self.LO_TC)
            a5 = 1 - np.exp(-dt / 0.5)
            self.lo = x if x < self.lo else self.lo + (x - self.lo) * a2
            self.hi = x if x > self.hi else self.hi + (x - self.hi) * a2
            self.avg += (x - self.avg) * a5
            e = min(self.avg - target, self.lo - self.floor_target(m))
            want = max(-self.MAXR, min(self.MAXR, self.KP * e))
            step = self.SLEW * dt
            self.dr += max(-step, min(step, want - self.dr))
            ratio = 1.0 + self.dr
            pos = self.frac + np.arange(m) * ratio
            i0 = np.floor(pos).astype(np.int64)
            t = pos - i0
            b = (self.r + i0) % self.cap
            y0 = self.buf[(b - 1) % self.cap].astype(np.float64)
            y1 = self.buf[b].astype(np.float64)
            y2 = self.buf[(b + 1) % self.cap].astype(np.float64)
            y3 = self.buf[(b + 2) % self.cap].astype(np.float64)
            c1 = 0.5 * (y2 - y0)
            c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3
            c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2)
            out = (((c3 * t + c2) * t + c1) * t + y1).astype(np.float32)
            adv = pos[-1] + ratio
            used = int(np.floor(adv))
            self.frac = adv - used
            used = min(used, self.n)
            self.r = (self.r + used) % self.cap
            self.n -= used
            if getattr(self, "_fade_in", False):
                out = out * np.linspace(0, 1, m, endpoint=False).astype(np.float32)
                self._fade_in = False
            return out


def list_backing_sources():
    """可以擷取伴奏的來源：每個輸出裝置的「正在播放的聲音」。回傳名稱清單。"""
    if sc is None:
        return []
    try:
        return [m.name for m in sc.all_microphones(include_loopback=True) if getattr(m, "isloopback", False)]
    except Exception:
        return []


class BackingCapture:
    """在背景執行緒擷取某個輸出裝置正在播的聲音（伴奏），放進 Ring。"""

    def __init__(self, name, ring, block):
        self.name, self.ring, self.block = name, ring, block
        self.running = False
        self.error = None
        self.level = 0.0
        self.max_chunk = 0
        self.th = None
        self.vc_amt = 0.0
        self.vc_pan = 0.0
        from dsp import Biquad
        self.vc_lp = [Biquad("lp", 160, SR, q=0.707), Biquad("lp", 160, SR, q=0.707)]

    def start(self):
        if sc is None:
            raise RuntimeError("缺少 soundcard 套件：%s" % SC_ERROR)
        self.running = True
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        try:
            try:
                import ctypes
                ctypes.windll.ole32.CoInitializeEx(None, 0)   # 背景執行緒要先初始化 COM
            except Exception:
                pass
            mic = next(m for m in sc.all_microphones(include_loopback=True)
                       if getattr(m, "isloopback", False) and m.name == self.name)
            with mic.recorder(samplerate=SR, channels=2, blocksize=self.block) as rec:
                while self.running:
                    d = rec.record(numframes=self.block)
                    if d is None or len(d) == 0:
                        continue
                    self.max_chunk = max(self.max_chunk, len(d))
                    if d.ndim > 1 and d.shape[1] >= 2:
                        mono = vocal_cut(d[:, 0], d[:, 1], self.vc_amt, self.vc_lp, self.vc_pan).astype(np.float32)
                    else:
                        mono = d.astype(np.float32).reshape(-1)
                    self.level = float(np.max(np.abs(mono)))
                    self.ring.write(mono)
        except Exception as e:
            self.error = repr(e)
            self.running = False

    def stop(self):
        self.running = False
        if self.th is not None:
            self.th.join(timeout=1.0)
        self.th = None


def vocal_cut(L, R, amt, lps, pan=0.0):
    """🎤 去人聲：原唱左右交叉相減消掉，低音用低通補回來（和 C++ 引擎相同）。
    amt 0＝原本；pan＝原唱在哪（-1 左、0 正中間、+1 右）。"""
    mid = 0.5 * (L + R)
    low = lps[1](lps[0](mid))
    if amt <= 0.001:
        return mid
    gl, gr = min(1.0, 1.0 - pan), min(1.0, 1.0 + pan)
    return (1.0 - amt) * mid + amt * (0.5 * (gr * L - gl * R) * 1.4 + low)


def rescan():
    """重新讀取 Windows 的音效裝置（插拔裝置、安裝 VB-Cable 之後，舊的編號會失效）。"""
    if sd is None:
        return
    try:
        sd._terminate()
        sd._initialize()
    except Exception:
        pass


def list_devices():
    """回傳 (輸入清單, 輸出清單)，每項 (index, 名稱)。Windows 只列 WASAPI，避免重複。"""
    if sd is None:
        return [], []
    devs = sd.query_devices()
    apis = sd.query_hostapis()
    wasapi = [i for i, a in enumerate(apis) if "WASAPI" in a["name"]]

    def pick(key):
        res = []
        for i, d in enumerate(devs):
            if d[key] > 0 and (not wasapi or d["hostapi"] in wasapi):
                res.append((i, d["name"]))
        return res

    return pick("max_input_channels"), pick("max_output_channels")


def default_devices():
    try:
        di, do = sd.default.device
        return (di if di is not None and di >= 0 else None), (do if do is not None and do >= 0 else None)
    except Exception:
        return None, None


class Engine:
    def __init__(self):
        self.fx = None
        self.streams = []
        self.running = False
        self.params = {}
        self.gains = dict(inp=1.0, mon=1.0, dry=0.0, out=1.0, bgm=0.8, master=1.0, monbgm=1.0, monrv=1.0)
        self.backing = None
        self.bgm_ring = None
        self.bgm_fifo = np.zeros(0)
        self.backing_error = None
        self.in_clip = 0.0
        self.bgm_on = True
        self.duplex = False
        self._mon_now = None
        self.xruns = 0
        self._t_started = None
        self.cable_target = 512
        self.bgm_target = 768
        self.bgm_underruns = 0
        self.out_target = 512          # 輸出緩衝目標（樣本）
        self.bgm_comp = 0              # 伴奏延後量（樣本），讓直播裡伴奏和人聲對齊
        self.bgm_trim_ms = 0.0         # 使用者微調
        self.duck_db = 0.0             # 伴奏避讓目前壓低的量
        self.bgm_fifo = np.zeros(0)
        self.level = 0.0
        self.lv = dict(inp=0.0, mon=0.0, out=0.0, bgm=0.0)   # 各管道音量（給畫面的跳動波形用）
        self.info = (0.0, None, None)
        self.block = 256
        self.mon_ring = None
        self.out_ring = None
        self.latency_ms = 0.0
        self.status_msgs = 0
        # 錄音／回放
        self.recording = False
        self.rec_wet = []
        self.rec_dry = []
        self.rec_voice = []
        self.rec_bgm = []
        self.rec_samples = 0
        self.rec_max = SR * 60 * 5  # 最長 5 分鐘
        self.rec_data = {"wet": None, "dry": None}
        self.play_data = None
        self.play_pos = 0

    # ---- 錄音／回放
    def start_recording(self):
        self.stop_play()
        self.rec_wet, self.rec_dry, self.rec_samples = [], [], 0
        self.rec_voice, self.rec_bgm = [], []
        self.recording = True

    def stop_recording(self):
        """停止錄音，回傳錄到的秒數。"""
        self.recording = False
        for k, lst in (("wet", self.rec_wet), ("dry", self.rec_dry), ("voice", self.rec_voice), ("bgm", self.rec_bgm)):
            self.rec_data[k] = np.concatenate(lst) if lst else None
        self.rec_wet, self.rec_dry, self.rec_voice, self.rec_bgm = [], [], [], []
        d = self.rec_data["wet"]
        return 0.0 if d is None else len(d) / SR

    def has_recording(self):
        return self.rec_data["wet"] is not None

    def rec_prepare(self):
        pass

    def take_done(self):
        d = getattr(self, "_done", None)
        if not d:
            return None
        self._done = None
        return {k: (np.concatenate(v) if v else np.zeros(0, np.float32)) for k, v in d.items()}

    def play(self, which="wet"):
        """在監聽（耳機）播放錄音。which: 'wet'＝處理後，'dry'＝原聲。"""
        d = self.rec_data.get(which)
        if d is None or not self.running:
            return False
        self.play_pos = 0
        self.play_data = d
        return True

    def stop_play(self):
        self.play_data = None
        self.play_pos = 0

    @property
    def playing(self):
        return self.play_data is not None

    def get_recording(self, which):
        d = self.rec_data.get(which)
        return None if d is None else d.copy()

    def release_recording(self):
        """錄音已經放進清單：放掉這邊留的那份。"""
        if not self.recording:
            self.rec_data = {"wet": None, "dry": None}

    def play_array(self, arr):
        if not self.running:
            return False
        self.play_pos = 0
        self.play_data = np.asarray(arr, np.float32)
        return True

    def save_wav(self, which, path):
        d = self.rec_data.get(which)
        if d is None:
            raise RuntimeError("沒有錄音可存")
        pcm = (np.clip(d, -1.0, 1.0) * 32767).astype("<i2")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())

    # ---- 參數
    def set_params(self, **kw):
        self.params.update(kw)
        if self.fx is not None:
            self.fx.set(**kw)

    def set_gain(self, name, value):
        self.gains[name] = float(value)
        if name == "vocalcut" and self.backing is not None:
            self.backing.vc_amt = float(value)
        if name == "vcpan" and self.backing is not None:
            self.backing.vc_pan = float(value)

    # ---- 回呼
    def _in_cb(self, indata, frames, time_info, status):
        if status:
            self.status_msgs += 1
        try:
            x = indata[:, 0].astype(np.float64) * self.gains["inp"]
            dry = x.astype(np.float32)
            self.lv["inp"] = float(np.max(np.abs(indata[:, 0]))) if len(x) else 0.0
            if self.lv["inp"] > 0.97:          # 聲卡進來就已經太大聲（破音）
                self.in_clip = 1.0
            else:
                self.in_clip *= 0.995
            y = self.fx.process(x)
            self.info = self.fx.info
            self.level = float(np.max(np.abs(y))) if len(y) else 0.0
            # 伴奏：不經過任何變音處理，直接混進監聽與直播
            if self.bgm_ring is not None:
                # 伴奏緩衝跟著「耳機每次要多少」「伴奏每次送來多少」自動加大（Realtek 耳機常一次 480 個樣本）
                bk = self.backing
                w_max = bk.max_chunk if bk is not None else 0
                self.bgm_target = min(max(self.block * 3, len(y) * 2 + w_max, self.bgm_target), SR // 5)
                ub = self.bgm_ring.underruns
                bg = self.bgm_ring.read(len(y), self.bgm_target).astype(np.float64)
                if self.bgm_ring.underruns > ub:
                    self.bgm_underruns += 1
                    if self.bgm_target < SR // 10:
                        self.bgm_target += max(self.block, len(y))
                # 伴奏雜訊門：比 -54 dB 還小＝沒在放歌，只剩裝置的底噪／嗡嗡聲 → 慢慢靜音；一放歌立刻打開
                lvl = float(np.sqrt(np.mean(bg ** 2))) if len(bg) else 0.0
                g0 = getattr(self, "_bgm_gate", 0.0)
                self._bgm_gate = 1.0 if lvl > 0.002 else g0 * float(np.exp(-len(bg) / (SR * 0.15)))
                bg *= np.linspace(g0, self._bgm_gate, len(bg) + 1)[1:]
                bg *= self.gains["bgm"] if self.bgm_on else 0.0
                # 伴奏延後：你是聽著耳機裡的伴奏唱的，人聲回到電腦時已經晚了「一圈延遲」，
                # 所以把伴奏同樣延後，直播裡兩者才會剛好對齊
                want = max(0, int(self.bgm_comp + self.bgm_trim_ms * SR / 1000))
                fifo = np.concatenate((self.bgm_fifo, bg))
                if len(fifo) < want + len(y):
                    fifo = np.concatenate((np.zeros(want + len(y) - len(fifo)), fifo))
                elif len(fifo) > want + len(y):
                    fifo = fifo[len(fifo) - (want + len(y)):]
                bg_mix = fifo[:len(y)]
                self.bgm_fifo = fifo[len(y):]
                bg_mon = bg          # 耳機裡的伴奏不延後（越早聽到越好）
                self.lv["bgm"] = float(np.max(np.abs(bg))) if len(bg) else 0.0
            else:
                bg_mix = bg_mon = 0.0
            # 伴奏避讓：依人聲大小把伴奏壓低一點
            duck = float(self.params.get("duck", 0.0))
            if self.bgm_ring is not None and (duck > 0.001 or abs(self.duck_db) > 1e-4):
                vdb = 20 * np.log10(np.sqrt(np.mean(y * y)) + 1e-9)
                k = min(1.0, max(0.0, (vdb + 45.0) / 20.0))
                want = -6.0 * duck * k
                tau = 0.02 if want < self.duck_db else 0.3
                nw = self.duck_db + (want - self.duck_db) * (1 - np.exp(-len(y) / (SR * tau)))
                g = 10 ** ((self.duck_db + (nw - self.duck_db) * np.arange(1, len(y) + 1) / len(y)) / 20)
                self.duck_db = float(nw)
                bg_mix = bg_mix * g
                bg_mon = bg_mon * g
            gma = self.gains.get("master", 1.0)     # 總音量：直播、錄音、耳機一起
            out_mix = self.lim_out.process((y * self.gains["out"] + bg_mix) * gma)
            if self.recording and self.rec_samples >= self.rec_max:     # 錄滿 5 分鐘：這段交出去，接著錄下一段
                self._done = dict(wet=self.rec_wet, dry=self.rec_dry, voice=self.rec_voice, bgm=self.rec_bgm)
                self.rec_wet, self.rec_dry, self.rec_voice, self.rec_bgm, self.rec_samples = [], [], [], [], 0
            if self.recording and self.rec_samples < self.rec_max:
                self.rec_wet.append(out_mix.astype(np.float32))
                self.rec_dry.append(dry.copy())
                self.rec_voice.append((y * self.gains["out"] * gma).astype(np.float32))
                self.rec_bgm.append(((np.zeros(len(y)) + bg_mix) * gma).astype(np.float32))
                self.rec_samples += len(y)
            pd = self.play_data
            if pd is not None:
                # 回放中：耳機只聽錄音，不聽即時聲音（直播輸出不受影響）
                chunk = pd[self.play_pos:self.play_pos + len(y)]
                self.play_pos += len(y)
                mon = np.zeros(len(y), np.float32)
                mon[:len(chunk)] = chunk * min(self.gains["mon"], 1.0)   # 回放＝存檔的聲音，不會比檔案大聲
                if self.play_pos >= len(pd):
                    self.play_data = None
            else:
                # 耳機聽到的人聲／伴奏比例＝直播（錄音）的比例；耳機音量只是整體大小
                gm = min(self.gains["mon"], 1.0)      # 耳機＝和直播／錄音一樣的混音，耳機音量只能調小
                rw = getattr(self.fx, "rv_wet", None)
                ym = y - (1.0 - self.gains.get("monrv", 1.0)) * rw if (rw is not None and len(rw) == len(y)) else y   # 耳機混響
                mon = self.lim_mon.process((ym * self.gains["out"] + bg_mon * self.gains.get("monbgm", 1.0)) * gma * gm
                                           + dry * (self.gains["dry"] * gm))   # 耳機伴奏：只有自己聽到的伴奏變大／變小
                if int(self.params.get("mon_mode", 0)) == 2:     # 試聽：手機外放
                    if getattr(self, "_phone_sim", None) is None:
                        from dsp import Biquad
                        self._phone_sim = [Biquad("hp", 380, SR, q=0.8), Biquad("hp", 380, SR, q=0.8),
                                           Biquad("peaking", 2800, SR, 4.0, q=1.0), Biquad("lp", 9000, SR, q=0.7)]
                    for f in self._phone_sim:
                        mon = f(mon)
                    mon = self.lim_mon.process(mon * 1.4)
            self.lv["mon"] = float(np.max(np.abs(mon))) if len(mon) else 0.0
            mon = np.clip(mon, -1.0, 1.0).astype(np.float32)
            if self.duplex:
                self._mon_now = mon                 # 同一條線：直接送到耳機，不經過緩衝
            else:
                self.mon_ring.write(mon)
            if self.out_ring is not None:
                o_ = out_mix
                self.lv["out"] = float(np.max(np.abs(o_))) if len(o_) else 0.0
                self.out_ring.write(o_.astype(np.float32))
        except Exception as e:  # 回呼內不可丟例外，否則串流會停
            self.last_error = repr(e)
            self.error_count = getattr(self, "error_count", 0) + 1
            if self.error_count == 1:
                try:
                    import traceback, os, datetime
                    base = os.environ.get("APPDATA") or os.path.expanduser("~")
                    os.makedirs(os.path.join(base, "PaPaVoiceFx"), exist_ok=True)
                    with open(os.path.join(base, "PaPaVoiceFx", "error.log"), "a", encoding="utf8") as f:
                        f.write("[%s] 處理錯誤\n%s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), traceback.format_exc()))
                except Exception:
                    pass

    def _duplex_cb(self, indata, outdata, frames, time_info, status):
        """聲卡收音＋耳機輸出在同一條線（同一個時鐘）：處理完直接送耳機，延遲最低、不會因時鐘不同步爆音。"""
        if status and (getattr(status, "input_overflow", False) or getattr(status, "output_underflow", False)):
            if time_info is None or self._t_started is None or _now() - self._t_started > 1.5:
                self.xruns += 1
        self._mon_now = None
        self._in_cb(indata, frames, time_info, None)
        m = self._mon_now
        if m is None or len(m) != frames:
            outdata.fill(0)
            return
        outdata[:, 0] = m
        if outdata.shape[1] > 1:
            outdata[:, 1] = m

    def _cable_cb(self, outdata, frames, time_info, status):
        """送直播（CABLE）：不夠時只讓這條多存一點，耳機不受影響。"""
        r = self.out_ring
        before = r.underruns
        y = r.read(frames, self.cable_target)
        if r.underruns > before and self.cable_target < self.block * 8:
            self.cable_target += self.block
        outdata[:, 0] = y
        if outdata.shape[1] > 1:
            outdata[:, 1] = y

    def _make_out_cb(self, ring):
        def cb(outdata, frames, time_info, status):
            y = ring.read(frames, self.out_target)
            outdata[:, 0] = y
            if outdata.shape[1] > 1:
                outdata[:, 1] = y
        return cb

    # ---- 啟動／停止
    def start(self, in_dev, mon_dev, out_dev, block=256, exclusive=False, low_latency=False, backing=None, ultra=False):
        if sd is None:
            raise RuntimeError("找不到 sounddevice 套件：%s" % SD_ERROR)
        self.stop()
        self.block = int(block)
        self.last_error = None
        self.error_count = 0
        self.out_target = (self.block + 64) if ultra else self.block * 2
        self.fx = VoiceFx(SR, low_latency or ultra)
        self.status_msgs = 0
        self.lim_out = Limiter(SR)
        self.lim_mon = Limiter(SR)
        self.in_clip = 0.0
        self.fx.set(**self.params)
        cap = self.block * 16
        self.mon_ring = Ring(cap)
        self.out_ring = Ring(max(cap, self.block * 24)) if out_dev is not None else None
        self.cable_target = self.block * 2
        self.xruns = 0
        self._t_started = None
        self.duplex = False

        def extra(excl):
            try:
                return sd.WasapiSettings(exclusive=excl, auto_convert=not excl)
            except Exception:
                return None

        opened = []
        try:
            main = None
            try:
                # 優先：收音＋耳機同一條線
                main = sd.Stream(device=(in_dev, mon_dev), channels=(1, 2), samplerate=SR, blocksize=self.block,
                                 dtype="float32", latency="low", callback=self._duplex_cb,
                                 extra_settings=(extra(exclusive), extra(exclusive)))
                self.duplex = True
            except Exception:
                main = None
                self.duplex = False
            if main is not None:
                opened.append(main)
            else:
                inp = sd.InputStream(device=in_dev, channels=1, samplerate=SR, blocksize=self.block,
                                     dtype="float32", latency="low", callback=self._in_cb,
                                     extra_settings=extra(exclusive))
                opened.append(inp)
                mon = sd.OutputStream(device=mon_dev, channels=2, samplerate=SR, blocksize=self.block,
                                      dtype="float32", latency="low", callback=self._make_out_cb(self.mon_ring),
                                      extra_settings=extra(exclusive))
                opened.append(mon)
            if out_dev is not None:
                out = sd.OutputStream(device=out_dev, channels=2, samplerate=SR, blocksize=self.block,
                                      dtype="float32", latency="low", callback=self._cable_cb,
                                      extra_settings=extra(False))
                opened.append(out)
            # 先啟動輸出，再啟動輸入
            for s in reversed(opened):
                s.start()
        except Exception:
            for s in opened:
                try:
                    s.close()
                except Exception:
                    pass
            raise
        self.streams = opened
        self._t_started = _now()
        self.running = True
        self.backing_error = None
        self.bgm_target = self.block * 3
        self.bgm_underruns = 0
        if backing:
            try:
                self.bgm_ring = Ring(max(self.block * 32, SR // 2))
                self.backing = BackingCapture(backing, self.bgm_ring, self.block)
                self.backing.vc_amt = self.gains.get("vocalcut", 0.0)
                self.backing.vc_pan = self.gains.get("vcpan", 0.0)
                self.backing.start()
            except Exception as e:
                self.backing_error = str(e)
                self.backing = None
                self.bgm_ring = None
        self.bgm_fifo = np.zeros(0)
        try:
            shifter = self.fx.tuner.SHIFT_LAT
            if self.duplex:
                li, lo = opened[0].latency
                rt = (li + lo) * SR + shifter
            else:
                rt = (opened[0].latency + opened[1].latency) * SR + self.out_target + shifter
            self.latency_ms = rt * 1000.0 / SR
            self.bgm_comp = int(rt)
        except Exception:
            self.latency_ms = 0.0

    def stop(self):
        self.running = False
        self.recording = False
        if self.backing is not None:
            self.backing.stop()
        self.backing = None
        self.bgm_ring = None
        self.bgm_fifo = np.zeros(0)
        self.play_data = None
        for s in self.streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        self.streams = []
        self.level = 0.0
        for k in self.lv:
            self.lv[k] = 0.0

    @property
    def underruns(self):
        """耳機那條真的來不及的次數（直播那條會自己調整，不算在這裡）。"""
        if self.duplex:
            return self.xruns
        n = self.status_msgs if isinstance(self.status_msgs, int) else 0
        if self.mon_ring is not None:
            n += self.mon_ring.underruns
        return n

    @property
    def bgm_buffer_ms(self):
        return self.bgm_target * 1000.0 / SR

    @property
    def cable_underruns(self):
        return self.out_ring.underruns if self.out_ring is not None else 0
