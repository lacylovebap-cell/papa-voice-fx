"""PAPA 調音台 - 暫存錄音（錄音清單）存在硬碟，不佔記憶體。

以前每段錄音的四軌（直播混音／原聲／處理後人聲／伴奏）都放在記憶體：
一段 5 分鐘約 230 MB，清單 30 段最多可能吃掉好幾 GB。
現在每段錄好就在背景寫到硬碟（16 位元，跟存檔的品質一樣），記憶體只留清單；
要聽、要存的時候才讀回來。

另外：程式當掉或電腦重開，下次打開會把還沒存的錄音找回來（清單上標「上次沒存」）。
正常關掉調音台時，暫存的錄音跟以前一樣清掉（關掉當下還在錄的那段會留著，下次打開找得回來）。
"""
import json
import os
import queue
import shutil
import threading
import time
import uuid

import numpy as np

SR = 48000
STEMS = ("wet", "dry", "voice", "bgm")
MIN_FREE = 1 << 30          # 硬碟剩不到 1 GB 就不寫，留在記憶體（不會因為寫不進去而弄丟）


def default_root(app="PaPaVoiceFx"):
    d = os.environ.get("PAPA_TAKES_DIR")
    if not d:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        d = os.path.join(base, app, "takes")
    return d


class Take(dict):
    """一段暫存錄音。用起來跟以前的 dict 一樣（t["wet"]、t.get("voice")），聲音需要時才從硬碟讀。"""

    def __init__(self, store, meta, data=None):
        super().__init__(meta)
        self._store = store
        self._mem = {k: v for k, v in (data or {}).items() if v is not None}
        self._lk = threading.Lock()
        self.dir = None
        self.on_disk = False
        self.keep = False          # 關掉調音台時也留著（關掉當下還在錄的那段）

    def _audio(self, k):
        with self._lk:
            a = self._mem.get(k)
        if a is not None:
            return a
        if not self.on_disk or k not in self.get("stems", ()):
            return None
        return self._store._read(self, k)

    def __missing__(self, k):
        if k in STEMS:
            return self._audio(k)
        raise KeyError(k)

    def get(self, k, default=None):
        if k in STEMS:
            a = self._audio(k)
            return default if a is None else a
        return dict.get(self, k, default)

    def _spilled(self):
        with self._lk:
            self._mem.clear()
            self.on_disk = True


class TakeStore:
    def __init__(self, root=None):
        self.root = root or default_root()
        self.ok = True
        try:
            os.makedirs(self.root, exist_ok=True)
        except Exception:
            self.ok = False
        self._q = queue.Queue()
        self._cache = (None, {})       # 最近聽的那段（拉進度條、改對齊時不用一直重讀）
        self._ck = threading.Lock()
        self.errors = 0
        self._th = threading.Thread(target=self._worker, daemon=True)
        self._th.start()

    # ---- 新增：先放記憶體，背景寫到硬碟，寫好就把記憶體放掉
    def add(self, data, meta):
        stems = [k for k in STEMS if data.get(k) is not None and len(data.get(k)) > 0]
        meta = dict(meta)
        meta["stems"] = stems
        meta.setdefault("created", time.time())
        t = Take(self, meta, {k: data[k] for k in stems})
        if self.ok:
            t.dir = os.path.join(self.root, "%d_%s" % (int(meta["created"] * 1000), uuid.uuid4().hex[:6]))
            self._q.put(("write", t))
        return t

    def _free_ok(self, need):
        try:
            return shutil.disk_usage(self.root).free > need + MIN_FREE
        except Exception:
            return False

    def _write(self, t):
        with t._lk:
            data = dict(t._mem)
        need = sum(len(a) * 2 for a in data.values())
        if not data or not self._free_ok(need):
            return False
        os.makedirs(t.dir, exist_ok=True)
        scales = {}
        for k, a in data.items():
            a = np.asarray(a, np.float32)
            pk = float(np.max(np.abs(a))) if len(a) else 0.0
            sc = pk if pk > 1.0 else 1.0          # 超過 1 的先縮小再存，讀回來再放大，不會被削掉
            scales[k] = sc
            pcm = np.clip(np.round(a / sc * 32767.0), -32767, 32767).astype("<i2")
            p = os.path.join(t.dir, k + ".pcm")
            pcm.tofile(p + ".tmp")
            os.replace(p + ".tmp", p)
        meta = {k: v for k, v in dict.items(t) if k not in STEMS}
        meta["scales"] = scales
        meta["lens"] = {k: int(len(a)) for k, a in data.items()}
        with open(os.path.join(t.dir, "meta.json.tmp"), "w", encoding="utf8") as f:
            json.dump(meta, f, ensure_ascii=False)
        os.replace(os.path.join(t.dir, "meta.json.tmp"), os.path.join(t.dir, "meta.json"))   # 最後寫：有它才算存好
        dict.__setitem__(t, "scales", scales)
        t._spilled()
        return True

    def _worker(self):
        while True:
            job, t = self._q.get()
            try:
                if job == "write":
                    if not getattr(t, "_removed", False):
                        try:
                            if not self._write(t):
                                t.dir = None                     # 留在記憶體
                        except Exception:
                            self.errors += 1
                            self._rmdir(t.dir)
                            t.dir = None
                    if getattr(t, "_removed", False):
                        self._rmdir(t.dir)
                elif job == "remove":
                    self._rmdir(t.dir)
                elif job == "sync":
                    t.set()
            finally:
                self._q.task_done()

    @staticmethod
    def _rmdir(d):
        if d:
            shutil.rmtree(d, ignore_errors=True)

    def _read(self, t, k):
        with self._ck:
            cid, c = self._cache
            if cid is t and k in c:
                return c[k]
        try:
            a = np.fromfile(os.path.join(t.dir, k + ".pcm"), "<i2").astype(np.float32)
        except Exception:
            return None
        a *= float(t.get("scales", {}).get(k, 1.0)) / 32767.0
        with self._ck:
            cid, c = self._cache
            if cid is not t:
                c = {}
            c[k] = a
            self._cache = (t, c)
        return a

    def remove(self, t):
        if not isinstance(t, Take):
            return
        t._removed = True
        with self._ck:
            if self._cache[0] is t:
                self._cache = (None, {})
        self._q.put(("remove", t))

    def flush(self, timeout=30.0):
        """等背景寫完（關掉前用）。"""
        ev = threading.Event()
        self._q.put(("sync", ev))
        return ev.wait(timeout)

    def bytes_in_memory(self, takes):
        n = 0
        for t in takes:
            m = getattr(t, "_mem", None)
            if m is None:
                m = {k: t.get(k) for k in STEMS if isinstance(t, dict)}
            n += sum(a.nbytes for a in m.values() if a is not None)
        return n

    # ---- 關掉調音台：等寫完，沒有要留的就清掉
    def close(self, takes):
        self.flush()
        keep = set()
        for t in takes:
            if isinstance(t, Take) and t.keep and t.on_disk and t.dir:
                keep.add(os.path.abspath(t.dir))
        if not self.ok:
            return
        for n in os.listdir(self.root):
            p = os.path.abspath(os.path.join(self.root, n))
            if p not in keep:
                self._rmdir(p)

    # ---- 打開調音台：把上次沒存（當掉或關掉時還在錄）的找回來
    def recover(self, limit=30):
        if not self.ok:
            return []
        found = []
        for n in sorted(os.listdir(self.root)):
            d = os.path.join(self.root, n)
            mp = os.path.join(d, "meta.json")
            try:
                with open(mp, encoding="utf8") as f:
                    meta = json.load(f)
                lens = meta.get("lens", {})
                good = bool(meta.get("stems")) and all(
                    os.path.getsize(os.path.join(d, k + ".pcm")) == 2 * int(lens.get(k, -1)) for k in meta["stems"])
            except Exception:
                good = False
            if not good:
                self._rmdir(d)                 # 寫到一半的（沒有 meta.json）不要
                continue
            meta.pop("lens", None)
            t = Take(self, meta)
            t.dir = d
            t.on_disk = True
            t.keep = False
            found.append(t)
        found.sort(key=lambda t: t.get("created", 0))
        for t in found[:-limit] if len(found) > limit else []:
            self._rmdir(t.dir)
        return found[-limit:]
