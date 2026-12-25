"""在打包機上拍畫面截圖（給 Claude 檢查版面用；失敗不影響打包）。"""
import os
import sys
import time
import tkinter as tk
import app

os.makedirs("shots", exist_ok=True)
try:
    from PIL import ImageGrab
except Exception as e:
    print("沒有 PIL，略過截圖", e)
    sys.exit(0)
if app.NATIVE:
    app.engine.LIB.papa_use_null_backend(1)
    app.engine.LIB.papa_set(b"test_tone_hz", 220.0)
    app.engine.LIB.papa_set(b"force_sep", 1.0)     # 跟怕怕一樣：麥克風、耳機不同聲卡（耳機延遲＋獨佔那排會出現）
root = tk.Tk()
a = app.App(root)
root.geometry("+0+0")
a.refresh_devices(True)
a.start_engine(0)
a.refresh_scene_bar()          # 沒存「我的設定」：最上面那條不出現（跟怕怕現在一樣）
a.preset("electro")
a.rv[1]["type"].set("大廳"); a.on_reverb_type(1)
a.alpha.set(100); a.apply()
a.swap_style("爵士", "破碎感"); a.swap_style("搖滾", "御姐說唱")
a.save_custom_style("怕怕一")


def shot(name, win=None):
    win = win or root
    for _ in range(20):
        root.update(); time.sleep(0.05)
    x, y = win.winfo_rootx(), win.winfo_rooty()
    w, h = win.winfo_width(), win.winfo_height()
    print(name, "screen", root.winfo_screenwidth(), root.winfo_screenheight(), "win", x, y, w, h)
    img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    img.save(os.path.join("shots", name + ".png"))
    # 也印成文字（base64 JPEG），方便從紀錄裡取回
    import base64, io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=80)
    b = base64.b64encode(buf.getvalue()).decode()
    print("SHOT-BEGIN %s" % name)
    for i in range(0, len(b), 4000):
        print("SHOT-DATA " + b[i:i + 4000])
    print("SHOT-END %s" % name)


root.lift(); root.attributes("-topmost", True)
shot("1_simple")
# 打開會收起來的東西：去齒音／降噪／避讓、去人聲細調、進階設定
a.toggle_locks(); a.vocal_cut.set(1); a.apply(); a.toggle_adv()
a.canvas.yview_moveto(1.0); shot("2_simple_bottom")
a.toggle_adv(); a.toggle_locks(); a.vocal_cut.set(0); a.apply()
# Windows 擋住麥克風獨佔時：「🔓 幫我打開」那條
_st = a._excl_state
a._excl_state = lambda: [dict(which=0, name="麥克風", page="錄製", err=-202, off=True, busy=False, fmt=False,
                              fixable=True, dev="五星级的 (Tenlamp G3 SoundCard)")]
a._excl_tip(); a.canvas.yview_moveto(0.0); shot("9_excl_fix")
a._excl_state = _st; a._excl_tip()
a.open_mixer("fx"); shot("3_mixer_electro")
a.open_mixer("rv", 1); shot("4_mixer_reverb")
a.open_mixer("polish"); shot("5_mixer_polish")
a.gold_suggest(); a.open_mixer("gold"); shot("5b_mixer_gold")
a.nb.select(0); a.pick_tune("流行網感"); a.apply_style("流行"); shot("5c_simple_gold_on")
a.gold_reset(); a.gold_on.set(0); a.clear_fx(); a.preset("electro")
a.canvas.yview_moveto(0.0); shot("6_simple_top")
a.mini.show(); a.mini.win.geometry("+40+40")
for _ in range(30):
    a.tick() if hasattr(a, "_tick_once") else None
shot("7_mini", a.mini.win)
a.mini.set_scale(1.6); a.mini.win.geometry("+40+40")
shot("8_mini_big", a.mini.win)
a.mini.set_scale(1.0)
a.mini.expand()
a.on_close()
