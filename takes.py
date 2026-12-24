"""暫存清單的錄音：記憶體裡用 16 位元存，太多時搬到暫存資料夾（不會把電腦記憶體吃光）。"""
import os

APP = "PaPaVoiceFx"

TAKE_RAM_MB = 600     # 暫存清單放在記憶體裡最多約 600 MB（大約 25 分鐘），更舊的搬到暫存資料夾，要聽／存時再讀


def take_tmp_dir():
    import tempfile
    d = os.path.join(tempfile.gettempdir(), APP, "takes")
    os.makedirs(d, exist_ok=True)
    return d


def clean_take_tmp(mine=False):
    """清暫存資料夾裡的錄音檔：mine＝這次開的程式自己的（關掉時清）；否則清以前沒正常關掉留下的（打開時清）。"""
    try:
        d = take_tmp_dir()
        me = "p%d_" % os.getpid()
        for f in os.listdir(d):
            if f.startswith(me) == bool(mine):
                try:
                    os.remove(os.path.join(d, f))
                except Exception:
                    pass
    except Exception:
        pass


class Stem:
    """一軌錄音。記憶體裡用 16 位元存（跟存出來的 WAV 一樣細，記憶體只要一半），
    太多時搬到暫存資料夾的檔案，要用再讀。用起來跟 numpy 陣列一樣（len、abs、np.asarray）。"""
    _seq = 0

    def __init__(self, arr):
        import numpy as np
        a = np.asarray(arr, np.float32).reshape(-1)
        pk = float(np.max(np.abs(a))) if len(a) else 0.0
        self.scale = (pk if pk > 1e-9 else 1.0) / 32767.0
        self.q = np.round(a / self.scale).astype(np.int16)
        self.n = len(a)
        self.path = None

    @property
    def ram(self):
        return 0 if self.q is None else self.q.nbytes

    def spill(self):
        import numpy as np
        if self.q is None:
            return
        Stem._seq += 1
        path = os.path.join(take_tmp_dir(), "p%d_%d.npy" % (os.getpid(), Stem._seq))
        np.save(path, self.q)
        self.path, self.q = path, None

    def get(self):
        import numpy as np
        q = self.q if self.q is not None else np.load(self.path, mmap_mode="r")
        return q.astype(np.float32) * np.float32(self.scale)

    def drop(self):
        if self.path:
            try:
                os.remove(self.path)
            except Exception:
                pass
        self.q = None

    def __len__(self):
        return self.n

    def __array__(self, dtype=None, copy=None):
        a = self.get()
        return a if dtype is None else a.astype(dtype)

    def __abs__(self):
        import numpy as np
        return np.abs(self.get())


def stem(t, k):
    """暫存的某一段的某一軌（numpy float32）；沒有就 None。"""
    import numpy as np
    v = t.get(k)
    if v is None:
        return None
    return v.get() if isinstance(v, Stem) else np.asarray(v, np.float32)


