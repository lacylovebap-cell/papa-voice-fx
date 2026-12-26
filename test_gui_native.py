"""畫面＋C++ 底層引擎：真的開始處理（空裝置＋測試音），確認畫面上的波形、音高、延遲都有更新。"""
import json
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox
import app

fails = 0


def check(name, ok, d=""):
    global fails
    fails += (not ok)
    print(("PASS  " if ok else "FAIL  ") + name + ("  " + d if d else ""))


check("畫面使用 C++ 底層引擎", app.NATIVE)
eng_mod = app.engine
eng_mod.LIB.papa_use_null_backend(1)
eng_mod.LIB.papa_set(b"test_tone_hz", 220.0)
root = tk.Tk()
root.withdraw()
a = app.App(root)
a.refresh_devices(True)
messagebox.showerror = lambda *x, **k: print("錯誤視窗：", x)
a.start_engine(0)
for _ in range(40):
    root.update()
    time.sleep(0.05)
check("按開始後引擎運作中", a.eng.running, a.msg.cget("text"))
check("麥克風、耳機有在跳", a.wave_inp.hist[-1] > 0.05 and a.wave_mon.hist[-1] > 0.05,
      "%.2f %.2f" % (a.wave_inp.hist[-1], a.wave_mon.hist[-1]))
check("狀態面板顯示唱的音", a.st_in.cget("text") not in ("—", ""), a.st_in.cget("text"))
check("顯示延遲數字", "延遲" in a.status.cget("text"), a.status.cget("text").replace("\n", " | "))
check("顯示 Windows 給的模式（麥克風、耳機各每幾 ms）", "Windows 給的" in a.lbl_devmode.cget("text") and "ms" in a.lbl_devmode.cget("text"),
      a.lbl_devmode.cget("text"))
a.preset("electro")
for _ in range(10):
    root.update(); time.sleep(0.05)
check("切到電音後有修正目標音", a.eng.info[2] is not None)
a.preset("electro")
def mon_level(m):
    a.set_listen(m)
    vals = []
    for _ in range(16):
        root.update(); time.sleep(0.05)
        vals.append(a.wave_mon.hist[-1])
    return sum(vals[6:]) / len(vals[6:])
l0, l2 = mon_level(0), mon_level(2)
check("試聽「手機外放」：低音被削掉、耳機聲音有改變", l2 < l0 * 0.9, "%.2f → %.2f" % (l0, l2))
a.set_listen(0)
a.preset("electro")
# 錄兩段，暫存在清單
for k in range(2):
    a.toggle_rec()
    for _ in range(12):
        root.update(); time.sleep(0.05)
    a.toggle_rec()
check("錄兩段都暫存在清單", len(a.takes) == 2 and a.take_list.size() == 2, str([t["name"] for t in a.takes]))
check("每段都有錄到聲音", all(t["secs"] > 0.3 and abs(t["wet"]).max() > 0.05 for t in a.takes))
check("錄音有分開存人聲和伴奏（事後可以對齊）", all(t["voice"] is not None and t["bgm"] is not None and len(t["voice"]) == len(t["wet"]) for t in a.takes))
a.bgm_trim.set(20)
check("播放錄音時改對齊：重新混好的長度正確", len(a.take_mix(a.takes[0])) == len(a.takes[0]["wet"]))
a.bgm_trim.set(0)
a.take_list.selection_clear(0, "end"); a.take_list.selection_set(0)
a.play("wet")
for _ in range(4):
    root.update(); time.sleep(0.05)
check("可以播放第 1 段", a.eng.playing)
a.bgm_trim.set(15); a.on_trim()
for _ in range(6):
    root.update(); time.sleep(0.05)
check("播放中拉對齊：繼續播放", a.eng.playing)
a.bgm_trim.set(0)
# 多層混響＋立體寬度在真的引擎裡跑
a.rv[0]["type"].set("大廳"); a.on_reverb_type(0); a.rv[0]["mix"].set(50)
a.rv[1]["type"].set("人聲板"); a.on_reverb_type(1)
for _ in range(10):
    root.update(); time.sleep(0.05)
check("開兩層混響後仍正常運作", a.eng.running and a.wave_mon.hist[-1] > 0.05)
a.play("wet")
a.toggle()   # 停止
check("按停止後停止", not a.eng.running)
for _ in range(5):
    root.update(); time.sleep(0.05)
check("停止後不顯示上次的模式", a.lbl_devmode.cget("text") == "" and all(v == 0 for v in a.eng.dev_timing["mon"]))
check("錄好的段落用 16 位元存（記憶體只要一半）", all(type(t["wet"]).__name__ == "Stem" and t["wet"].q.dtype.name == "int16" for t in a.takes))
check("還沒存的段落會被記住（關掉前會問）", len(a.unsaved_takes()) == 2)
import tempfile as _tf
_d = _tf.mkdtemp()
a._write_take(a.takes[0], _d, "test")
check("存檔：檔名用那一段自己的編號、存完就不算沒存", any("第%d段" % a.takes[0]["no"] in f for f in os.listdir(_d)) and len(a.unsaved_takes()) == 1,
      str(os.listdir(_d)))
import app as _app
_old = _app.TAKE_RAM_MB
_app.TAKE_RAM_MB = 0.0000001
a._limit_take_ram()
check("記憶體太多時，舊的段落搬到暫存資料夾，還是聽得到", a.takes[0]["wet"].q is None and os.path.exists(a.takes[0]["wet"].path)
      and len(a.take_mix(a.takes[0])) == len(a.takes[0]["wet"]))
_app.TAKE_RAM_MB = _old
a._status_for = None; a._started_at = time.time() - 9
a._write_status(a.eng)
import json as _js
_sf = os.path.join(app.data_dir(), "status.json")
_st = _js.load(open(_sf, encoding="utf-8")) if os.path.exists(_sf) else {}
check("實際開成什麼模式會記在 status.json", "mic_exclusive" in _st and _st.get("latency_ms", 0) > 0 and "mode" in _st, str(_st)[:200])
check("status.json 每分鐘記一行順不順（補幾次、斷幾次），最多留 3 小時", _st.get("health", {}).get("headphone", {}).get("broke", -1) >= 0 and len(_st.get("log", [])) == 1 and len(_st["log"][0]) == 14, str(_st.get("log"))[:200])
for _k in range(200):
    a._status_t = 0; a._write_status(a.eng)
_st = json.load(open(_sf, encoding="utf-8"))
check("status.json 不會越長越大", len(_st["log"]) == 180 and os.path.getsize(_sf) < 40000, str(os.path.getsize(_sf)))
for t in a.takes:
    t["saved"] = True
a.on_close()
# 幫忙打開獨佔用的「系統管理員小幫手」：真的用系統管理員身分再開一個 PAPA（不開視窗），給不存在的裝置要回報失敗
check("小幫手：給不存在的裝置代號 → 回報失敗（不會當掉）", app.allow_excl_helper(["{0.0.1.00000000}.{00000000-0000-0000-0000-000000000000}"]) == 1)
if os.name == "nt":
    import threading as _th
    _r = {}
    _t0 = time.time()
    _w = _th.Thread(target=lambda: _r.setdefault("r", app.run_elevated(
        ["--allow-excl", "{0.0.1.00000000}.{00000000-0000-0000-0000-000000000000}"], timeout_ms=90000)), daemon=True)
    _w.start(); _w.join(120)
    if "r" not in _r:
        print("SKIP  系統管理員小幫手：這台打包機等太久（沒辦法用系統管理員身分開）")
    elif not _r["r"][0]:
        print("SKIP  系統管理員小幫手：這台打包機不能用系統管理員身分開（錯誤 %s）" % _r["r"][1])
    else:
        check("系統管理員小幫手：開得起來、做完自己結束、回報失敗（結束碼 1）", _r["r"][1] == 1,
              "結束碼 %s，%.1f 秒" % (_r["r"][1], time.time() - _t0))
print("\n全部通過" if not fails else "\n%d 項失敗" % fails)
sys.exit(1 if fails else 0)
