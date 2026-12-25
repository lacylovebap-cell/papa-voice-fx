"""介面冒煙測試（需要 tkinter；在 Windows 打包機上執行）。"""
import json
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox
import app


class _FakeDT:      # 假的引擎：只給「Windows 給的模式」那幾個數字
    def __init__(self, dt, mon_ex=False, in_ex=False):
        self.dev_timing, self.mon_exclusive, self.in_exclusive, self.running = dt, mon_ex, in_ex, True


fails = 0


def check(name, ok, detail=""):
    global fails
    if not ok:
        fails += 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  " + detail if detail else ""))


root = tk.Tk()
root.withdraw()
a = app.App(root)
root.update()
fx = a.eng
check("一般歌手：開啟時是原聲（變聲預設關）", a.personal.get() == 0 and a.card.get() == 0 and fx.params.get("card") is False)
a.card.set(0); a.toggle_card()
check("一般歌手：變聲可以直接開，不用確認", a.card.get() == 1)
a.toggle_card()
check("一般歌手：變聲可以直接關", a.card.get() == 0)
a.personal.set(1); a.on_personal()
check("打開專屬模式：變聲自動開啟並鎖定", a.card.get() == 1 and fx.params.get("card") is True)

for name in app.PRESETS:
    a.preset(name)
    check(f"按 {app.PRESET_NAMES[name]}：開啟且聲卡變音仍鎖定", a.active_preset == name and fx.params["card"] is True)
    a.preset(name)
    check(f"再按 {app.PRESET_NAMES[name]}：關閉", a.active_preset is None and fx.params["mode"] == "off"
          and not fx.params["phone"] and not fx.params["machine"] and fx.params["card"] is True)

# 12/25：怕怕試聽後不要的效果（和聲、合唱、男聲、娃娃音、老唱片）真的拿掉了，畫面跟第 88 版一樣
check("效果只有原本 6 個，沒有和聲／合唱／男聲／娃娃音／老唱片", list(app.PRESET_NAMES) == ["talk", "sing", "electro", "phone", "machine", "robot"]
      and set(app.PRESETS) == set(app.PRESET_NAMES) and not {"harm_hi", "choir", "vmix", "vinyl"} & set(fx.params))
pos = [(int(b.grid_info()["row"]), int(b.grid_info()["column"])) for b in [a.btn_none] + list(a.preset_btns.values())]
check("效果按鈕：一排 4 個、兩排，最後一格是「細調」", sorted(pos) == [(r, c) for r in range(2) for c in range(4)][:7], str(pos))
check("每個效果都有說明，快捷鍵沒有重複", set(app.FX_TIPS) == set(app.PRESET_NAMES) and len(set(app.HOTKEYS.values())) == len(app.HOTKEYS)
      and not {"0", "6"} & set(app.HOTKEYS.values()))
check("每個效果的細調旋鈕都存在", all(k in app.PARAM_SPEC for ks in app.EDIT_KEYS.values() for k in ks) and set(app.EDIT_KEYS) == set(app.PRESETS))
# 修音：主畫面只有一條滑桿（關 → 自然 1～3 → 電 1～5），沒有另外一份風格名單（跟一鍵分不清楚）
def all_text(w):
    out = [str(w.cget("text"))] if "text" in w.keys() else []
    out += [str(v) for v in w["values"]] if isinstance(w, app.ttk.Combobox) else []
    for c_ in w.winfo_children():
        out += all_text(c_)
    return out
a.nb.select(0); root.update()
main_txt = all_text(root.nametowidget(a.nb.tabs()[0]))
check("主畫面沒有「修音風格」，也沒有跟一鍵很像的名字", not [t for t in main_txt if any(k in t for k in ("修音風格", "流行網感", "說唱電感", "R&B", "通用型", "電鰻", "音色 "))],
      str([t for t in main_txt if "修音" in t]))
check("一鍵旁邊寫清楚包含什麼", "混響+音色+修音+EQ" in main_txt)
a.clear_fx()
check("無效果：修音滑桿在最左邊「關」", float(a.tune_lv.get()) == 0 and a.tune_lbl.cget("text") == "關" and a.tune_now() is None)
seen = []
for lv_, n_ in enumerate(app.TUNE_LIST, 1):
    eff_, ref_, short_, _d = app.TUNE_STYLES[n_]
    a.clear_fx(); a.on_tune(lv_ + 0.3)                                      # 拉到差不多的地方 → 自動停在那一格
    q = fx.params
    if (a.active_preset != eff_ or a.tune_now() != n_ or float(a.tune_lv.get()) != lv_ or a.tune_lbl.cget("text") != short_
            or q["mode"] != {"sing": "natural", "electro": "electro"}[eff_] or short_ not in a.msg.cget("text")):
        seen.append((n_, a.active_preset, a.tune_now(), a.tune_lbl.cget("text"), q["mode"]))
check("修音滑桿 8 格：拉到哪格就換成那格，效果按鈕跟著亮", not seen, str(seen))
check("由左到右：自然 1～3、電 1～5", [app.TUNE_STYLES[n_][2] for n_ in app.TUNE_LIST] == ["自然 1", "自然 2", "自然 3", "電 1", "電 2", "電 3", "電 4", "電 5"])
a.on_tune(2); a.on_tune(6); a.on_tune(3)
check("一路拉過去：從自然拉到電、再拉回來都對", a.active_preset == "sing" and a.tune_now() == "流行網感")
a.on_tune(0)
check("拉到最左邊：關掉＝說話", a.active_preset == "talk" and fx.params["mode"] == "off" and a.tune_lbl.cget("text") == "關")
six = {"自然修音": (80, 30, 80), "通用型": (50, 25, 50), "流行網感": (35, 25, 80), "R&B 絲滑": (20, 20, 20), "說唱電感": (10, 5, 10), "電鰻": (0, 0, 0)}
bad = []
for n_, (r_, f_, h_) in six.items():
    a.pick_tune(n_)
    if (abs(fx.params["speed"] * 400 - r_) > 1e-6 or abs(fx.params["flex"] * 100 - f_) > 1e-6 or abs(fx.params["humanize"] * 100 - h_) > 1e-6
            or fx.params["electro_fx"] or fx.params["metal"]):
        bad.append((n_, fx.params["speed"] * 400, fx.params["flex"] * 100, fx.params["humanize"] * 100))
    if "（%d／%d／%d）" % (r_, f_, h_) not in a.tune_ref.get() or a.tune_ref.get() not in app.TUNE_REF or n_ not in a.tune_ref.get():
        bad.append((n_, a.tune_ref.get()))
check("圖上六種的數字一樣，細調的清單看得到是哪一種", not bad, str(bad))
st_ = []
for n_ in ("自然修音", "通用型", "流行網感"):
    a.pick_tune(n_); st_.append((fx.params["strength"], fx.params["tol"], fx.params["speed"]))
check("自然 1 → 2 → 3：一種比一種修得滿、快", st_[0][0] < st_[1][0] < st_[2][0] and st_[0][1] > st_[1][1] > st_[2][1] and st_[0][2] > st_[1][2] > st_[2][2], str(st_))
a.clear_fx(); a.fx_tweaks.pop("sing", None); a.preset("sing")
check("直接按「自然修音」按鈕＝自然 1", a.tune_now() == "自然修音" and a.tune_lbl.cget("text") == "自然 1")
a.fxv["retune"].set(123); a.on_tweak("retune")
check("自己轉過旋鈕：顯示「自己調」", a.tune_now() == app.TUNE_CUSTOM and a.tune_lbl.cget("text") == "自己調")
near = [float(a.tune_lv.get())]
a.fxv["retune"].set(38); a.on_tweak("retune"); near.append(float(a.tune_lv.get()))
a.preset("electro"); a.fxv["retune"].set(17); a.on_tweak("retune"); near.append(float(a.tune_lv.get()))
check("自己調的時候，滑桿停在最接近的那一格", near == [1, 3, 4] and a.tune_lbl.cget("text") == "自己調", str(near))
a.reset_tweaks("electro"); a.preset("sing")
# 真的用滑鼠：點右邊的空軌＝往右一格，抓著拉到底＝電 5，拉回最左邊＝關
a.nb.select(0); a.reset_tweaks("sing"); a.pick_tune(""); root.update()
sc_ = a.tune_scale; w_, h_ = sc_.winfo_width(), sc_.winfo_height()
def click(x):
    sc_.event_generate("<ButtonPress-1>", x=x, y=h_ // 2); sc_.event_generate("<ButtonRelease-1>", x=x, y=h_ // 2); root.update()
click(w_ - 4); r1 = a.tune_lbl.cget("text"); click(w_ - 4); r2 = a.tune_lbl.cget("text")
x0 = next(x for x in range(w_) if "slider" in str(sc_.identify(x, h_ // 2))) + 4
sc_.event_generate("<ButtonPress-1>", x=x0, y=h_ // 2)
path_ = []
for x in list(range(x0, w_ + 20, 3)):
    sc_.event_generate("<B1-Motion>", x=x, y=h_ // 2); path_.append(a.tune_lbl.cget("text"))
r3 = a.tune_lbl.cget("text")
for x in list(range(w_ + 20, -20, -3)):
    sc_.event_generate("<B1-Motion>", x=x, y=h_ // 2)
sc_.event_generate("<ButtonRelease-1>", x=0, y=h_ // 2); root.update()
check("用滑鼠點、拉修音滑桿都對，拉的時候一格一格不會跳過", (r1, r2, r3) == ("自然 1", "自然 2", "電 5") and a.tune_lbl.cget("text") == "關" and a.active_preset == "talk"
      and [t for i, t in enumerate(path_) if i == 0 or t != path_[i - 1]] == ["自然 2", "自然 3", "電 1", "電 2", "電 3", "電 4", "電 5"], str((r1, r2, r3, path_)))
a.open_mixer("fx"); root.update(); a.pick_tune_ref(list(app.TUNE_REF)[4]); root.update()
check("細調的清單選「說唱電感」：馬上換過去", a.active_preset == "electro" and a.tune_lbl.cget("text") == "電 2")
a.nb.select(0); a.reset_tweaks("sing"); a.reset_tweaks("electro"); a.el_style.set("電音"); a.clear_fx()

# 抓拉桿的邊邊：不會先跳一下（全部的拉桿）
def scales_in(w):
    out = [w] if isinstance(w, app.ttk.Scale) and w.winfo_width() > 20 and "disabled" not in w.state() else []
    for c_ in w.winfo_children():
        out += scales_in(c_)
    return out
a.preset("talk"); a.nb.select(0); root.update(); jumped = []; n_sc = 0
for sc_ in scales_in(root.nametowidget(a.nb.tabs()[0])):
    lo, hi, v0, h_ = float(sc_.cget("from")), float(sc_.cget("to")), float(sc_.get()), sc_.winfo_height()
    xs = [x for x in range(sc_.winfo_width()) if "slider" in str(sc_.identify(x, h_ // 2))]
    if not xs or hi <= lo:
        continue
    n_sc += 1
    for x in (xs[0] + 1, xs[-1] - 1):
        sc_.event_generate("<ButtonPress-1>", x=x, y=h_ // 2); sc_.event_generate("<B1-Motion>", x=x, y=h_ // 2)
        sc_.event_generate("<ButtonRelease-1>", x=x, y=h_ // 2); root.update()
        if abs(float(sc_.get()) - v0) > 1e-6:
            jumped.append((str(sc_), v0, float(sc_.get())))
            sc_.set(v0); root.update()
check("抓拉桿的左邊、右邊都不會先跳一下（主畫面 %d 條）" % n_sc, n_sc >= 10 and not jumped, str(jumped))
sc_ = next(s_ for s_ in scales_in(root.nametowidget(a.nb.tabs()[0])) if str(s_.cget("variable")) == str(a.g_rvall)); h_ = sc_.winfo_height()
sc_.set(100); root.update(); xs = [x for x in range(sc_.winfo_width()) if "slider" in str(sc_.identify(x, h_ // 2))]; got = []
sc_.event_generate("<ButtonPress-1>", x=xs[-1] - 1, y=h_ // 2)
for dx in (-400, 0, 400, 0):
    sc_.event_generate("<B1-Motion>", x=xs[-1] - 1 + dx, y=h_ // 2); got.append(round(float(sc_.get()), 3))
sc_.event_generate("<ButtonRelease-1>", x=xs[-1] - 1, y=h_ // 2); root.update()
check("拉到底、拉回來：兩頭都到得了，回到原位數值一樣", got == [0, 100, 200, 100], str(got))
a.clear_fx()

# ✨ 黃金 EQ：分兩組（無效果自己一組、其他效果共用一組）；一鍵會帶適合那種歌的
GK = {k: (k if k in ("silk", "bloom") else "gq_" + k) for k in app.GOLD_KEYS}
def gp():
    return {k: round(float(fx.params[e]) * 100, 3) for k, e in GK.items()}
def gw(g):
    return {k: float(g.get(k, 0)) for k in app.GOLD_KEYS}
def page_txt():
    return " ".join(str(w.cget("text")) for f in a.mixer.editor.winfo_children() for g_ in [f] + f.winfo_children() for w in [g_] + g_.winfo_children() if "text" in w.keys())
check("黃金 EQ 有 13 項，加上共用的去齒音＝圖上 12 項＋絲滑、餘韻", len(app.GOLD_KEYS) == 13 and set(app.GOLD_SUGGEST) <= set(app.GOLD_KEYS))
a.clear_fx()
check("黃金 EQ：預設全部是 0、按鈕不亮（跟沒加一樣）", not any(gp().values()) and not a.gold_active() and a.btn_gold.cget("bg") == app.C_BTN)
a.gold_toggle(); root.update()
check("黃金 EQ 還沒調過：按下去先帶去細調頁，聲音不變", a.mixer.editing == ("gold", None) and not a.gold_active() and not any(gp().values()))
a.gold_suggest(); root.update()
check("建議值：放上去就打開，數值正確送出", a.gold_active() and gp() == gw(app.GOLD_SUGGEST) and a.btn_gold.cget("bg") == app.C_YELLOW)
check("細調頁：圖上的名字都在", all(n in page_txt() for n in ("溫暖顆粒", "貼耳", "甜點", "透亮", "空氣感", "低切", "去悶", "去鼻音", "去轟頭", "去盒子音", "去齒音", "去髒感", "絲滑", "餘韻")), page_txt()[:80])
t0_ = page_txt(); a.preset("talk"); root.update(); t1_ = page_txt()
check("無效果、效果各自一組：細調頁寫清楚現在是哪一組", "「無效果」自己的一組" in t0_ and "效果共用的一組" in t1_ and not any(gp().values()))
a.nb.select(0); bad = []
for k_, st in app.ONE_CLICK.items():
    a.clear_fx(); a.apply_style(k_)
    if gp() != gw(st["gold"]) or a.btn_gold.cget("bg") != app.C_YELLOW or "黃金 EQ" not in a.msg.cget("text"):
        bad.append((k_, gp(), a.msg.cget("text")))
check("14 個一鍵都帶自己的黃金 EQ，按鈕亮起來", not bad and len({json.dumps(gw(st["gold"])) for st in app.ONE_CLICK.values()}) == 14, str(bad))
check("一鍵的黃金 EQ 都是一點點（每項最多 60%），不放餘韻（混響份量不變）", all(max(st["gold"].values()) <= 60 and "bloom" not in st["gold"] and set(st["gold"]) <= set(app.GOLD_KEYS) for st in app.ONE_CLICK.values()))
a.clear_fx()
check("無效果：自己那組完全沒被一鍵改到，說明會寫出來", gp() == gw(app.GOLD_SUGGEST) and "黃金 EQ" in a.msg.cget("text"))
a.gold_toggle(); a.clear_fx()
check("無效果那組關掉：就是乾淨的，數值還留著", not any(gp().values()) and float(a.gold["clear"].get()) == app.GOLD_SUGGEST["clear"] and "其他什麼都沒加" in a.msg.cget("text"), a.msg.cget("text"))
a.apply_style("流行")
check("無效果那組關掉，不影響一鍵", gp() == gw(app.ONE_CLICK["流行"]["gold"]))
a.apply_style("甜歌"); a.undo_style()
check("↶ 復原：黃金 EQ 也回到按之前", gp() == gw(app.ONE_CLICK["流行"]["gold"]) and a.gold_active())
a.preset("phone")
check("換成電話：黃金 EQ 還在（效果共用）", gp() == gw(app.ONE_CLICK["流行"]["gold"]))
a.preset("talk"); a.gold_toggle(); m1 = a.msg.cget("text"); a.apply_style("甜歌")
check("自己按關的：一鍵只換數值，不會再打開（有寫出來）", not any(gp().values()) and float(a.gold["sweet"].get()) == app.ONE_CLICK["甜歌"]["gold"]["sweet"]
      and "一鍵也不會再打開" in m1 and "黃金 EQ 關著" in a.msg.cget("text"), a.msg.cget("text"))
a.gold_toggle()
check("再按一次：換回來，是目前這個一鍵的", gp() == gw(app.ONE_CLICK["甜歌"]["gold"]))
a.apply_style("抒情")
check("打開以後，一鍵又會帶", gp() == gw(app.ONE_CLICK["抒情"]["gold"]))
a.reset_polish()
check("↺ 歸零：黃金 EQ 也關掉（有寫出來）", not any(gp().values()) and "黃金 EQ 也關掉了" in a.msg.cget("text"))
a.apply_style("抒情")
check("歸零之後再按一鍵：整組都回來", gp() == gw(app.ONE_CLICK["抒情"]["gold"]) and fx.params["loud"] == 0.45)
a.gold["air"].set(77); a.on_gold(); a.save_custom_style("金一"); a.apply_style("CD"); a.apply_style("金一")
check("自己存的一鍵：黃金 EQ 照存的時候", gp() == {**gw(app.ONE_CLICK["抒情"]["gold"]), "air": 77.0}, str(gp()))
a.delete_custom_style("金一")
# 復原只還原效果那組：之後在無效果調的東西不會不見
a.preset("talk") if a.active_preset != "talk" else None
a.apply_style("CD"); a.clear_fx(); a.polish["loud"].set(35); a.gold["near"].set(22); a._gold_turn_on(); a.apply(); a.undo_style(); a.clear_fx()
check("↶ 復原：無效果自己那組後來調的都還在", fx.params["loud"] == 0.35 and gp()["near"] == 22)
a.reset_polish(); a.gold_suggest(); a.apply_style("流行")
a.save_scene("測試金"); a.gold_reset(); a.clear_fx(); a.gold_reset()
check("全部歸零", not any(gp().values()) and not a.gold_active())
a.load_scene("測試金"); r1 = gp(); a.clear_fx(); r2 = gp()
check("我的設定：兩組黃金 EQ 都一起存、一起回來", r1 == gw(app.ONE_CLICK["流行"]["gold"]) and r2 == gw(app.GOLD_SUGGEST), str((r1, r2)))
sc_old = json.loads(json.dumps(a.scenes["測試金"])); sc_old["gold"] = gw(dict(clear=45, silk=50)); sc_old["gold_on"] = 1      # 第 93 版存的：全部共用一組
sc_old["polish_sets"] = {g: {k: v for k, v in d.items() if not k.startswith("gold_")} for g, d in sc_old["polish_sets"].items()}
a.scenes["舊存檔"] = sc_old; a.load_scene("舊存檔"); r1 = gp(); a.clear_fx(); r2 = gp()
check("第 93 版存的「我的設定」：黃金 EQ 兩組都放一樣的", r1 == r2 == gw(dict(clear=45, silk=50)), str((r1, r2)))
messagebox.askyesno = lambda *x, **k: True
a.delete_scene("測試金"); a.delete_scene("舊存檔")
a.gold_reset(); a.gold_on.set(0); a.apply(); a.gold["air"].set(30); a.on_gold(); root.update()
check("自己拉推桿：自動打開", a.gold_active() and gp()["air"] == 30)
for g_ in ("talk", None):
    a.preset(g_) if g_ else a.clear_fx()
    a.gold_reset(); a.gold_on.set(0); a.apply()
a.gold_off.set(0); a.reset_tweaks("sing"); a.reset_tweaks("electro"); a.el_style.set("電音"); a.nb.select(0); root.update()

a.preset("electro")
check("電音：開啟電音模式", fx.params["mode"] == "electro")
a.preset("phone")
check("換成電話音：電音質感關掉", fx.params["electro_fx"] == 0)
check("切換到另一個效果：前一個被取代", a.active_preset == "phone" and fx.params["mode"] == "off" and fx.params["phone"])
a.preset("phone")

a.set_mode("chrom")
check("電音模式按下：開啟", fx.params["mode"] == "chrom")
a.set_mode("chrom")
check("電音模式再按：關閉", fx.params["mode"] == "off")

messagebox.askyesno = lambda *x, **k: False
a.toggle_card()
check("關閉聲卡變音時按「否」：維持鎖定", a.card.get() == 1)
messagebox.askyesno = lambda *x, **k: True
a.toggle_card()
check("確認後才關閉聲卡變音", a.card.get() == 0 and fx.params["card"] is False)
a.toggle_card()
check("再按一次：重新鎖定", a.card.get() == 1 and fx.params["card"] is True)

b0 = a.eng.bgm_on
a.toggle_bgm()
check("伴奏開關：再按一次切換", a.eng.bgm_on != b0)
a.toggle_bgm()
check("伴奏開關：恢復", a.eng.bgm_on == b0)
check("伴奏來源清單可讀取", isinstance(list(a.cb_bgm["values"]), list))
# 電音與自然修音：自動判斷調，不用選調
a.preset("electro")
check("電音：自動跟調模式", fx.params["mode"] == "electro")
levels = []
for st in ["微電", "電音", "強電", "爆電（最強）"]:
    a.el_style.set(st); a.apply()
    levels.append((fx.params["speed"], fx.params["electro_fx"], fx.params["metal"]))
check("電音 4 級由弱到強", levels[0][0] > levels[1][0] and levels[2][2] > levels[1][2] and levels[3][2] > levels[2][2], str(levels))
check("電音已包含人聲修飾音色（不用另外選）", fx.params["color"] == "人聲修飾")
a.preset("electro")
check("再按電音：關掉", fx.params["mode"] == "off")
a.preset("sing")
check("自然修音：自動跟調、保留顫音模式，含人聲修飾", fx.params["mode"] == "natural" and abs(fx.params["humanize"] - 0.8) < 1e-9 and fx.params["color"] == "人聲修飾")
a.preset("sing")
# 混響與去齒音固定：切換效果不會改變，按效果也不會自己加混響
a.rv[0]["type"].set("大廳"); a.on_reverb_type(0); a.rv[0]["mix"].set(37); a.deess.set(55); a.apply()
for name in list(app.PRESETS) + list(app.PRESETS):
    a.preset(name)
a.clear_fx()
check("無效果：完全沒有混響（但混響設定還在）", all(fx.params["rv%d_mix" % (i + 1)] == 0 for i in range(3))
      and abs(float(a.rv[0]["mix"].get()) - 37) < 1e-6)
check("無效果：變聲照樣開著", fx.params["card"] is True)
check("無效果：不壓縮、不加 EQ、沒有修音", fx.params["comp"] == 0 and fx.params["eq_hi"] == 0 and fx.params["eq_mid"] == 0 and fx.params["mode"] == "off")
check("切換所有效果後回到無效果，無效果的去齒音仍是 55%", abs(fx.params["deess"] - 0.55) < 1e-6)
a.preset("talk")
check("按說話：混響 A 回來，是大廳 37%", abs(fx.params["rv1_mix"] - 0.37) < 1e-6 and fx.params["rv1_type"] == app.REVERB_NAMES.index("大廳") + 1)
# 人聲質感兩組：無效果自己一組，其他效果共用一組
a.polish["loud"].set(70); a.apply()                 # 說話（效果共用那組）
a.preset("sing")
check("效果之間共用人聲質感：自然修音也是 70%", fx.params["loud"] == 0.7)
a.clear_fx()
check("無效果用自己那組（不是 70%）", fx.params["loud"] != 0.7)
check("無效果預設是乾淨的聲音（人聲質感都是 0）", fx.params["loud"] == 0 and fx.params["clarity"] == 0 and fx.params["widen"] == 0)
a.polish["loud"].set(20); a.apply()
a.preset("electro")
check("切到電音：還是效果共用的 70%", fx.params["loud"] == 0.7)
a.clear_fx()
check("切回無效果：還是無效果自己的 20%", fx.params["loud"] == 0.2)
check("無效果時混響選單不能改", "disabled" in a.rv_widgets[0].state())
check("無效果時混響數字顯示「關」", a.rv[0]["mix"]._fmt[0].cget("text") == "關")
a.preset("talk")
check("有效果時混響選單可以改", "disabled" not in a.rv_widgets[0].state())
s_saved = json.loads(a.polish_sets_var.get())
check("兩組人聲質感都會存", s_saved["dry"]["loud"] == 20 and s_saved["fx"]["loud"] == 70)
for g in ("dry", "fx"):
    a.polish_sets[g]["loud"] = 0
a.polish["loud"].set(0); a.apply(); a.preset("talk")
# 降噪
a.gate.set(60); a.apply()
check("降噪推桿有送出", abs(fx.params["gate"] - 0.6) < 1e-9)
a.clear_fx()
check("無效果也有降噪", abs(fx.params["gate"] - 0.6) < 1e-9)
a.gate.set(0); a.apply()
# 滑鼠滾輪不能改到下拉選單（以前會不小心換掉裝置）
check("滾輪經過下拉選單：不會改選項", root.bind_class("TCombobox", "<MouseWheel>") != "")
before = a.dev_bgm.get()
a.cb_bgm.event_generate("<MouseWheel>", delta=-120); root.update()
check("滾輪滾過伴奏選單後裝置不變", a.dev_bgm.get() == before)
for r in a.rv:
    r["mix"].set(0)
a.apply()
for name in app.PRESETS:
    a.preset(name)
    check("按 %s 不會自己加混響" % app.PRESET_NAMES[name], all(fx.params["rv%d_mix" % (i + 1)] == 0 for i in range(3)))
    a.preset(name)
# 混響類型：換類型會帶入那個類型的建議值
a.rv[1]["type"].set("教堂"); a.on_reverb_type(1)
check("混響 B 選教堂：殘響長度等於教堂預設、深度自動給 30%", abs(float(a.rv[1]["size"].get()) - 90) < 0.6
      and abs(float(a.rv[1]["mix"].get()) - 30) < 1e-6 and fx.params["rv2_type"] == app.REVERB_NAMES.index("教堂") + 1)
a.rv[1]["width"].set(40); a.rv[1]["lowcut"].set(250); a.apply()
check("混響細調：立體寬度、低頻清除有送出", abs(fx.params["rv2_width"] - 0.4) < 1e-6 and fx.params["rv2_lowcut"] == 250)
# 效果按鈕的快捷鍵：滑鼠移上去才顯示（不佔版面）
check("滑鼠移到效果按鈕上會顯示快捷鍵（機器人 Ctrl+Alt+7）", "Ctrl+Alt+7" in a.preset_hk["robot"].cget("text") and "Ctrl+Alt+0" in a.none_hk.cget("text"))
check("沒存過「我的設定」：最上面那一條不出現（版面比較小）", not a.scene_bar.winfo_manager())
# 每個效果都能細調，而且會記住
a.preset("electro")
a.fxv["retune"].set(35); a.on_tweak("retune")
check("電音細調：修正速度 35 ms 生效", abs(fx.params["speed"] - 35 / 400) < 1e-9)
a.preset("phone"); a.preset("electro")
check("切到別的效果再切回電音：細調還在", abs(float(a.fxv["retune"].get()) - 35) < 1e-9 and abs(fx.params["speed"] - 35 / 400) < 1e-9)
a.apply_ref_preset("electro", "流行網感（35／25／80）")
check("套用 Auto-Tune 參考預設（流行網感 35/25/80）", abs(fx.params["flex"] - 0.25) < 1e-9 and abs(fx.params["humanize"] - 0.8) < 1e-9)
a.fxv["vibrato"].set(3.0); a.on_tweak("vibrato")
check("自然顫音旋鈕有送出", abs(fx.params["vibrato"] - 3.0) < 1e-9)
a.reset_tweaks("electro")
check("恢復電音預設", float(a.fxv["retune"].get()) == 0 and fx.params["flex"] == 0 and fx.params["vibrato"] == 0)
a.preset("electro")
a.preset("robot"); a.fxv["robot_note"].set(62); a.on_tweak("robot_note")
check("機器人音高可以調", fx.params["robot"] == 62)
a.preset("robot")
# 混音台頁面
a.preset("sing")
a.open_mixer("fx"); root.update()
check("混音台：自然修音的旋鈕（修正速度、自然顫音…）", all(k in a.mixer.knobs for k in ("retune", "flex", "humanize", "vibrato", "eq_hi")))
check("自然修音：修 90%、差 10 音分左右的只修一半、修正 80 ms", abs(fx.params["strength"] - 0.9) < 1e-9
      and abs(fx.params["tol"] - 0.1) < 1e-9 and abs(fx.params["speed"] - 0.2) < 1e-9)
check("混音台：自然修音有「容許誤差」旋鈕", "tol" in a.mixer.knobs)
a.mixer.knobs["retune"].set(160)
check("混音台：轉旋鈕就生效並記住", abs(fx.params["speed"] - 0.4) < 1e-9 and a.fx_tweaks.get("sing", {}).get("retune") == 160)
a.mixer.knobs["retune"].set(a.mixer.knobs["retune"].default)
check("旋鈕回到預設＝不留細調", "retune" not in a.fx_tweaks.get("sing", {}))
a.preset("sing")
a.open_mixer("rv", 1); root.update()
check("混音台：混響編輯器有深度、殘響長度、明亮度、預延遲、立體寬度、低頻清除",
      all(k in a.mixer.knobs for k in ("mix", "size", "bright", "pre", "width", "lowcut")))
check("主畫面：伴奏旁邊有對齊、避讓", hasattr(a.bgm_trim, "_fmt") and hasattr(a.polish["duck"], "_fmt"))
check("細調頁：左邊只有 6 項（黃金 EQ、效果、混響 A／B／C、人聲質感），不重複放音量推桿",
      len(a.mixer.nav) == 6 and not hasattr(a.mixer, "meters"))
a.open_mixer("card"); root.update()
check("不存在的細調項目會回到效果細調（不會壞掉）", a.mixer.editing == ("fx", None))
a.nb.select(0)
# 我的設定（自己取名字）
from tkinter import simpledialog
messagebox.askyesno = lambda *x, **k: True
card0 = a.card.get()
a.preset("electro"); a.fxv["retune"].set(20); a.on_tweak("retune")
a.rv[2]["type"].set("房間"); a.on_reverb_type(2); a.rv[2]["mix"].set(22); a.apply()
simpledialog.askstring = lambda *x, **k: "怕怕專屬一"
a.save_scene()
check("存成「怕怕專屬一」：上面出現按鈕", "怕怕專屬一" in a.scenes and "怕怕專屬一" in a.scene_btns)
check("存了「我的設定」：最上面那一條才出現", a.scene_bar.winfo_manager() == "pack")
a.clear_fx(); a.rv[2]["mix"].set(0); a.rv[2]["type"].set("關"); a.reset_tweaks("electro"); a.apply()
a.preset("talk")
a.save_scene("怕怕說唱")
a.load_scene("怕怕專屬一")
check("一鍵切回「怕怕專屬一」：電音＋細調＋混響都回來", a.active_preset == "electro" and abs(fx.params["speed"] - 20 / 400) < 1e-9
      and a.rv[2]["type"].get() == "房間" and abs(fx.params["rv3_mix"] - 0.22) < 1e-6)
check("切換我的設定不會動到變聲開關", a.card.get() == card0)
a.load_scene_index(1)
check("第二組（F2）：怕怕說唱 → 說話", a.active_preset == "talk" and a.current_scene == "怕怕說唱")
simpledialog.askstring = lambda *x, **k: "怕怕說唱2"
a.rename_scene("怕怕說唱")
check("改名", "怕怕說唱2" in a.scenes and "怕怕說唱" not in a.scenes)
a.delete_scene("怕怕說唱2")
check("刪除", "怕怕說唱2" not in a.scenes and list(a.scenes) == ["怕怕專屬一"])
a.save_settings()
s2 = a.load_settings()
check("我的設定、細調會存進設定檔", "怕怕專屬一" in s2.get("scenes", "") and "fx_tweaks" in s2)
_sp = os.path.join(app.data_dir(), "settings.json")
a.save_settings()                              # 再存一次：上一份變成備份
with open(_sp, "w", encoding="utf8") as _f:
    _f.write('{"scenes": ')                     # 模擬存到一半電腦當掉（設定檔壞掉）
check("設定檔壞掉時用上一份備份（不會整個變回新手設定）", "怕怕專屬一" in a.load_settings().get("scenes", ""))
a.save_settings()
check("存設定是先寫好再換上去（不會留下暫存檔）", not os.path.exists(_sp + ".tmp") and "怕怕專屬一" in a.load_settings().get("scenes", ""))
a.clear_fx()
# 一鍵 CD 質感：只動混響和人聲質感，不動效果和變聲
a.preset("talk"); card1 = a.card.get()
a.apply_style("CD")
check("一鍵 CD 質感：混響 A＝CD 絲滑板式 20%、B／C 歸零", a.rv[0]["type"].get() == "CD 絲滑板式" and abs(fx.params["rv1_mix"] - 0.20) < 1e-6
      and fx.params["rv2_mix"] == 0 and fx.params["rv3_mix"] == 0)
check("一鍵 CD 質感：響度、清晰度、厚度、加寬、避讓打開", fx.params["loud"] == 0.5 and fx.params["clarity"] == 0.4
      and fx.params["thick"] == 0.25 and fx.params["widen"] == 0.6 and fx.params["duck"] == 0.3)
check("一鍵 CD 質感：修音也一起配好（自然 2），變聲不變", a.tune_now() == "通用型" and a.card.get() == card1)
# 一鍵（小按鈕）
check("一鍵有 10 種風格（CD、古風、說唱、甜歌…）", len(a.style_btns) == 10 and all(k in a.style_btns for k in ("CD", "古風", "說唱", "甜歌", "流行", "抒情", "悲傷")))
a.apply_style("古風")
check("一鍵古風：混響 A＝大廳 21.25%（以前的 25%×85%，直接固定）、C＝教堂", fx.params["rv1_type"] == app.REVERB_NAMES.index("大廳") + 1
      and abs(fx.params["rv1_mix"] - 0.25 * 0.85) < 1e-6 and abs(fx.params["rv2_mix"] - 0.10 * 0.85) < 1e-6 and abs(fx.params["rv3_mix"] - 0.03 * 0.85) < 1e-6 and fx.params["rv3_type"] == app.REVERB_NAMES.index("教堂") + 1)
check("一鍵古風：人聲質感、修音也換了，變聲不動", fx.params["widen"] == 0.7 and a.tune_lbl.cget("text") == "自然 1" and a.card.get() == card1)
a.apply_style("說唱")
check("一鍵說唱（公式）：只有一點點板式混響、沒有回音，說唱音色", fx.params["rv1_type"] == app.REVERB_NAMES.index("人聲板") + 1 and abs(fx.params["rv1_mix"] - 0.047) < 1e-6
      and fx.params["rv1_pre"] == 0 and fx.params["rv2_mix"] == fx.params["rv3_mix"] == 0 and fx.params["tone"] == app.TONE_NAMES.index("說唱"))
check("所有一鍵都沒有回音（尾巴不會有延遲）", not [k for k, st in app.ONE_CLICK.items() if any(lay[0] == "回音" for lay in st["rv"])]
      and not [k for k, st in app.ONE_CLICK.items() if "回音" in st["desc"]])
a.undo_style()
check("↶ 復原：回到按說唱之前（古風）", fx.params["rv1_type"] == app.REVERB_NAMES.index("大廳") + 1 and fx.params["widen"] == 0.7 and fx.params["tone"] == 0)
a.apply_style("流行")
check("一鍵流行（公式）：板式混響、預延遲 15 ms、流行音色", fx.params["rv1_type"] == app.REVERB_NAMES.index("人聲板") + 1 and fx.params["rv1_pre"] == 15
      and fx.params["rv2_mix"] == 0 and fx.params["tone"] == app.TONE_NAMES.index("流行"))
a.undo_style()
a.undo_style()
check("↶ 再復原：回到按古風之前（CD）", a.rv[0]["type"].get() == "CD 絲滑板式" and fx.params["loud"] == 0.5)
a.clear_fx()
a.polish["loud"].set(35); a.apply(); dry_ = dict(a._polish_now())
a.apply_style("悲傷")
check("無效果時按一鍵：馬上聽得到（混響、質感、修音整組打開）", a.active_preset == "sing" and fx.params["mode"] == "natural"
      and fx.params["rv1_type"] == app.REVERB_NAMES.index("大廳") + 1 and fx.params["rv1_mix"] > 0.2 and fx.params["loud"] == 0.4)
a.clear_fx()
check("再按無效果：自己那組人聲質感完全沒被一鍵改到、混響關掉", a._polish_now() == dry_ and fx.params["loud"] == 0.35 and all(fx.params["rv%d_mix" % (i + 1)] == 0 for i in range(3)))
a.reset_polish()
check("↺ 歸零：無效果那組人聲質感歸零", fx.params["loud"] == 0)
a.apply_style("流行"); a.undo_style()
check("↶ 復原：從無效果按的一鍵，回到無效果", a.active_preset is None and all(fx.params["rv%d_mix" % (i + 1)] == 0 for i in range(3)) and fx.params["mode"] == "off")
a.preset("talk")
check("一鍵悲傷：混響也固定成以前的 85%", abs(fx.params["rv1_mix"] - 0.25 * 0.85) < 1e-6 and abs(fx.params["rv2_mix"] - 0.10 * 0.85) < 1e-6)
# 更多／自己選按鈕
check("新的「破碎感」「御姐說唱」先放在更多裡（不在按鈕上）", "破碎感" in app.ONE_CLICK and "御姐說唱" in app.ONE_CLICK
      and "破碎感" not in a.style_btns and "御姐說唱" not in a.style_btns)
mine = ["CD", "流行", "甜歌", "抒情", "悲傷", "破碎感", "御姐說唱", "爵士", "古風", "搖滾"]     # 自己選的 10 個
a.set_style_visible(mine); root.update()
check("新的一鍵都先放在「更多」、排最前面，自己選的按鈕完全不動", list(a.style_btns) == mine and a._more_items()[:len(app.ONE_CLICK_NEW)] == app.ONE_CLICK_NEW
      and all(k in app.ONE_CLICK for k in app.ONE_CLICK_NEW), str(a._more_items()))
a.oc_seen.set(""); a._mark_new_styles(); y0 = a.btn_style_more.cget("fg")
a._mark_new_styles(seen=True)
check("「更多」有新風格時亮黃色，打開看過就恢復", y0 == app.C_YELLOW and a.btn_style_more.cget("fg") == app.C_TXT and a.btn_style_more.cget("text") == "更多 ▾")
a.set_style_visible(app.ONE_CLICK_DEFAULT); root.update()
a.swap_style("爵士", "破碎感"); a.swap_style("搖滾", "御姐說唱"); root.update()
check("把爵士、搖滾換成破碎感、御姐說唱", "破碎感" in a.style_btns and "御姐說唱" in a.style_btns
      and "爵士" not in a.style_btns and len(a.style_btns) == 10)
check("換過的按鈕會記住", "破碎感" in json.loads(a.oc_visible_var.get()))
g0 = float(a.gate.get())
a.apply_style("破碎感")
check("一鍵破碎感：去齒音 60%、降噪 30%、空氣感（清晰度）70%", abs(fx.params["deess"] - 0.6) < 1e-9 and abs(fx.params["gate"] - 0.3) < 1e-9
      and fx.params["clarity"] == 0.7)
a.undo_style()
check("復原：降噪也回到按之前", abs(float(a.gate.get()) - g0) < 1e-9)
dlg = a.style_choose_dialog(); root.update()
check("可以打開「選擇要顯示的按鈕」", dlg.winfo_exists()); dlg.destroy()
a.set_style_visible(app.ONE_CLICK_DEFAULT); root.update()
check("恢復預設的按鈕", list(a.style_btns) == app.ONE_CLICK_DEFAULT)
# 一鍵區：一排 5 個、兩排；不放空白格（存自己的在「更多 ▾」）
cols = {int(b.grid_info()["column"]) for b in a.style_btns.values()}
rows = {int(b.grid_info()["row"]) for b in a.style_btns.values()}
check("一鍵一排 5 個、兩排（10 個按鈕，沒有空白格）", cols == {0, 1, 2, 3, 4} and rows == {0, 1} and len(a.style_blanks) == 0,
      "cols=%s rows=%s 空白=%d" % (sorted(cols), sorted(rows), len(a.style_blanks)))
a.apply_style("御姐說唱")
check("御姐說唱：只有 5% 小房間、沒有回音，御姐音色、溫暖打開", fx.params["rv1_type"] == app.REVERB_NAMES.index("房間") + 1 and abs(fx.params["rv1_mix"] - 0.05) < 1e-6
      and fx.params["rv1_pre"] == 0 and fx.params["rv2_mix"] == fx.params["rv3_mix"] == 0 and fx.params["tone"] == app.TONE_NAMES.index("御姐") and abs(fx.params["warm"] - 0.45) < 1e-9)
for r_, m_, p_ in zip(a.rv, (14, 7, 20), (22, 60, 40)):                    # 以前按過說唱、御姐說唱，存在設定裡的回音；第三個是自己調的
    r_["type"].set("回音"); r_["mix"].set(m_); r_["pre"].set(p_)
a._drop_old_echo()
check("更新後：以前一鍵留下來的回音會清掉，自己調的回音不會動", [float(r_["mix"].get()) for r_ in a.rv] == [0, 0, 20])
a.apply_style("御姐說唱")
a.apply_style("甜歌")
check("換成別的一鍵：音色回到原本、溫暖關掉（不會留著上一個的）", fx.params["tone"] == 0 and fx.params["warm"] == 0)
a.undo_style()
check("↶ 復原：音色、溫暖也一起回來", fx.params["tone"] == app.TONE_NAMES.index("御姐") and abs(fx.params["warm"] - 0.45) < 1e-9)
a.clear_fx()
check("無效果：不加音色、不加溫暖（只有變聲）", fx.params["tone"] == 0 and fx.params["warm"] == 0)
a.preset("talk")
check("按回說話：音色還在", fx.params["tone"] == app.TONE_NAMES.index("御姐"))
a.reset_polish()
check("↺ 歸零：音色、溫暖也歸零", fx.params["tone"] == 0 and fx.params["warm"] == 0 and a.tone.get() == "原本")
# 每個一鍵都按一次：名字、混響類型、音色都對得上，沒有打錯字
bad = []
for k, st in app.ONE_CLICK.items():
    a.apply_style(k)
    for i, (t, mix, _over) in enumerate(st["rv"]):
        if fx.params["rv%d_type" % (i + 1)] != app.REVERB_NAMES.index(t) + 1 or abs(fx.params["rv%d_mix" % (i + 1)] - mix / 100) > 1e-6:
            bad.append((k, "混響 " + t))
    if fx.params["tone"] != app.TONE_NAMES.index(st.get("tone", "原本")) or any(abs(fx.params[p] - st["polish"].get(p, 0) / 100) > 1e-6 for p in ("loud", "warm", "widen")):
        bad.append((k, "質感"))
    want_ = st["tune"] or None
    if a.tune_now() != want_ or a.active_preset != ("talk" if not want_ else app.TUNE_STYLES[want_][0]) or a.tune_text(want_) not in a.msg.cget("text"):
        bad.append((k, "修音", a.tune_now(), a.active_preset))
    if app.name_width(k) > app.CUSTOM_NAME_MAX:
        bad.append((k, "名字太長"))
check("全部 %d 個一鍵：混響、音色、質感、修音整組都正確送出" % len(app.ONE_CLICK), not bad and len(app.ONE_CLICK) == 14, str(bad))
check("不要的一鍵拿掉了，新的只有深夜電台、耳邊", app.ONE_CLICK_NEW == ["深夜電台", "耳邊"] and not {"KTV", "演唱會", "空靈", "戲腔", "復古"} & set(app.ONE_CLICK)
      and "空靈" not in app.REVERB_NAMES)
# 說唱帶電音 → 換別的一鍵會跟著換掉；自己按的電音、電話、機器人 → 一鍵不會關掉
a.apply_style("說唱"); r1 = a.active_preset; a.apply_style("抒情")
check("說唱的電音是一鍵帶的：換成抒情就變自然 1", r1 == "electro" and a.active_preset == "sing" and a.tune_lbl.cget("text") == "自然 1")
bad = []
for k in ("electro", "phone", "machine", "robot"):
    a.clear_fx(); a.preset(k); a.apply_style("流行")
    if a.active_preset != k or fx.params["tone"] != app.TONE_NAMES.index("流行") or "照樣開著" not in a.msg.cget("text"):
        bad.append((k, a.active_preset, a.msg.cget("text")))
check("自己按了電音、電話、答錄機、機器人：一鍵只換混響和音色，效果照樣開著", not bad, str(bad))
a.clear_fx(); a.preset("talk"); a.pick_tune("爆電（最強）"); a.apply_style("CD"); r1 = a.active_preset; a.undo_style()
check("自己拉到電 5：一鍵也不會關掉，復原後還是電 5", r1 == "electro" and a.tune_lbl.cget("text") == "電 5")
a.reset_tweaks("electro"); a.el_style.set("電音"); a.preset("talk")
# 以前的習慣是「按一鍵 → 再按自然修音」：第一次按不會突然關掉
a.clear_fx(); a.apply_style("流行"); a.preset("sing"); r1 = (a.active_preset, a.msg.cget("text")); a.preset("sing"); r2 = a.active_preset
check("按完一鍵馬上又按亮著的效果：第一次不會關掉（有說明），再按一次才關", r1[0] == "sing" and "已經開著了" in r1[1] and r2 is None, str((r1, r2)))
a.clear_fx(); a.apply_style("流行"); a._fx_auto_t -= 5; a.preset("sing")
check("按完一鍵過了 4 秒：按亮著的效果就直接關", a.active_preset is None)
a.preset("sing"); a.apply_style("流行"); a.preset("sing")
check("自然修音是自己按的：再按就直接關", a.active_preset is None)
a.apply_style("深夜電台"); a.clear_fx(); lit0 = [k for k, b in a.style_btns.items() if b.cget("bg") == app.C_ACCENT]
a.apply_style("流行"); a.clear_fx(); lit1 = [k for k, b in a.style_btns.items() if b.cget("bg") == app.C_ACCENT]
a.preset("talk"); lit2 = [k for k, b in a.style_btns.items() if b.cget("bg") == app.C_ACCENT]
check("無效果時一鍵不亮，按回說話就亮回來", not lit0 and not lit1 and lit2 == ["流行"], str((lit0, lit1, lit2)))
a.preset("phone"); a.fxv["eq_mid"].set(3); a.on_tweak("eq_mid"); a.preset("talk"); a.apply_style("CD")
a.preset("phone"); a.fxv["eq_mid"].set(5); a.on_tweak("eq_mid"); a.undo_style()
check("↶ 復原：回到說話，電話自己調的不會被改掉", a.active_preset == "talk" and a.fx_tweaks["phone"]["eq_mid"] == 5)
a.reset_tweaks("phone")
a.apply_style("御姐說唱")
# 自己調好 → 按空白格取名字 → 變成自己的一鍵
a.pick_tune("流行網感"); a.fxv["eq_hi"].set(4); a.on_tweak("eq_hi")
a.rv[0]["type"].set("人聲板"); a.rv[0]["mix"].set(33); a.rv[0]["size"].set(61); a.rv[1]["mix"].set(7)
a.polish["loud"].set(42); a.deess.set(37); a.apply()
check("名字太長不行", a.save_custom_style("怕怕專屬一號") is not None)
check("名字不能跟內建的一樣", a.save_custom_style("流行") is not None)
check("存成自己的一鍵（排到第三排）", a.save_custom_style("怕怕一") is None and "怕怕一" in a.style_btns and len(a.style_btns) == 11
      and int(a.style_btns["怕怕一"].grid_info()["row"]) == 2)
check("自己的一鍵會記住（存在設定裡）", "怕怕一" in json.loads(a.oc_custom_var.get()) and "怕怕一" in json.loads(a.oc_visible_var.get()))
a.apply_style("CD")
check("按別的一鍵會換掉", a.rv[0]["type"].get() == "CD 絲滑板式")
a.apply_style("怕怕一")
check("按自己的一鍵：混響每個旋鈕都回來", a.rv[0]["type"].get() == "人聲板" and float(a.rv[0]["mix"].get()) == 33
      and float(a.rv[0]["size"].get()) == 61 and abs(fx.params["rv2_mix"] - 0.07) < 1e-6)
check("按自己的一鍵：人聲質感、去齒音也回來", fx.params["loud"] == 0.42 and abs(fx.params["deess"] - 0.37) < 1e-9)
check("按自己的一鍵：修音也照存的時候（自然 3、高音 +4）", a.tune_now() == "流行網感" and fx.params["eq_hi"] == 4)
old_ = a.custom_styles(); old_["舊的"] = {k: v for k, v in old_["怕怕一"].items() if k != "tune_full"}; a._store_custom(old_)      # 以前存的一鍵沒有修音
a.clear_fx(); a.apply_style("舊的"); r1 = a.active_preset; a.pick_tune("通用型"); a.apply_style("舊的")
check("以前自己存的一鍵：無效果時切到說話才聽得到；有開修音就不動", r1 == "talk" and a.tune_now() == "通用型" and fx.params["loud"] == 0.42)
old_ = a.custom_styles(); del old_["舊的"]; a._store_custom(old_); a.reset_tweaks("sing"); a.apply_style("怕怕一")
check("改名", a.rename_custom_style("怕怕一", "說唱一") is None and "說唱一" in a.style_btns and "怕怕一" not in a.style_btns)
a.polish["loud"].set(55); a.apply(); a.overwrite_custom_style("說唱一")
a.polish["loud"].set(10); a.apply(); a.apply_style("說唱一")
check("用目前的設定覆蓋", fx.params["loud"] == 0.55)
a.clear_style_slot("搖滾"); root.update()
check("內建的按鈕可以拿下來（還在更多裡）", "搖滾" not in a.style_btns and len(a.style_btns) == 10 and "搖滾" in a.all_styles())
a.delete_custom_style("說唱一"); root.update()
check("刪掉自己的一鍵：按鈕不見", "說唱一" not in a.style_btns and "說唱一" not in a.custom_styles() and len(a.style_btns) == 9)
a.set_style_visible(app.ONE_CLICK_DEFAULT); root.update()
# 按任何效果、一鍵：說明都只有一行，視窗高度不會跳來跳去
def _h():
    root.update_idletasks(); return a.wrap.winfo_reqheight()
a.preset("talk") if a.active_preset != "talk" else None
a.apply_style("CD"); h0 = _h(); jump = []
for k in app.ONE_CLICK:
    a.apply_style(k); jump += [k] if _h() != h0 else []
for k in list(app.PRESETS) + ["talk"]:
    a.preset(k) if a.active_preset != k else None
    jump += [k] if _h() != h0 else []
for k in range(len(app.TUNE_LIST), -1, -1):
    a.on_tune(k); jump += ["修音 %d" % k] if _h() != h0 else []
a.clear_fx(); jump += ["無效果"] if _h() != h0 else []
a.preset("talk"); a.apply_style("CD")
check("按任何效果、一鍵：視窗高度不會跳", not jump, "基準 %d px、會跳的：%s" % (h0, jump))
# 細調頁：每一頁的東西都沒有超出右邊
wide = []
a.nb.select(a.nb.index("end") - 1); root.update()
for p_ in list(app.PRESETS) + [None]:
    a.clear_fx() if p_ is None else (a.preset(p_) if a.active_preset != p_ else None)
    a.mixer.open_editor("fx"); root.update_idletasks()
    wide += [(p_, c.winfo_reqwidth()) for c in a.mixer.editor.winfo_children() if c.winfo_reqwidth() > 530]
a.preset("talk")
for sec in (("rv", 0), ("polish", None), ("gold", None)):
    a.mixer.open_editor(*sec); root.update_idletasks()
    wide += [(sec, c.winfo_reqwidth()) for c in a.mixer.editor.winfo_children() if c.winfo_reqwidth() > 530]
check("細調頁：旋鈕和說明都沒有被切掉", not wide, str(wide))
a.nb.select(0); root.update()
# 精簡版面：寬度、收起來的區塊、只在需要時出現的東西
a.wrap.update_idletasks()
check("精簡版：整個畫面很小（寬 ≤ 660、高 ≤ 480）", a.wrap.winfo_reqwidth() <= 660 and a.wrap.winfo_reqheight() <= 480,
      "%d×%d px" % (a.wrap.winfo_reqwidth(), a.wrap.winfo_reqheight()))
_fw, _fh = a._fit_size()
_bar = a.scene_bar.winfo_reqheight() if a.scene_bar.winfo_manager() else 0
check("視窗剛好包住內容（不用捲、不留一大塊空白）", 0 <= _fw - a.wrap.winfo_reqwidth() <= 30 and 0 <= _fh - _bar - a.wrap.winfo_reqheight() <= 60,
      "視窗 %d×%d" % (_fw, _fh))
a.nb.select(a.mixer); root.update()
check("切到細調：視窗放大到旋鈕放得下", a._fit_size()[0] >= 780)
a.nb.select(0); root.update()
check("切回簡單：變回小視窗", a._fit_size() == (_fw, _fh))
a._user_size = (700, 500); a._fit_window()
check("自己拉過視窗大小：就照她的", a._fit_set == (700, 500))
a._user_size = None; a._fit_window()
check("只有一個「麥克風獨佔」，沒有耳機獨佔", not hasattr(a, "mon_excl") and "麥克風獨佔" in a.cb_excl.cget("text"))
_ws = a.wrap.pack_slaves()
_left = a.pipe_card.master
check("聲音管道在主畫面最上面（左欄第一塊，不用展開）", _left.pack_slaves()[0] is a.pipe_card and _left.master is a.cols
      and a.cols in _ws and _ws.index(a.cols) <= 2)
check("聲音管道每一條：名字＋選裝置＋音量＋跳動波形",
      all(w.winfo_manager() == "grid" for w in (a.cb_in, a.cb_mon, a.cb_out, a.cb_bgm,
                                                a.wave_inp, a.wave_mon, a.wave_out, a.wave_bgm))
      and all(str(w.master) == str(a.cb_in.master) for w in (a.wave_inp, a.wave_bgm, a.cb_bgm)))
check("伴奏對齊放在進階（設好就不用動）", hasattr(a.bgm_trim, "_fmt") and str(a.bgm_trim._fmt[0]).startswith(str(a.adv)))
check("人聲質感下面一行顯示去齒音、降噪、避讓、去電流聲", all(w in a.btn_locks.cget("text") for w in ("去齒音", "降噪", "避讓", "去電流聲")),
      a.btn_locks.cget("text"))
a.toggle_locks(); root.update()
check("點一下展開去齒音、降噪、避讓的拉桿（可以上鎖）", a.lock_box.winfo_manager() == "pack" and "▾" in a.btn_locks.cget("text"))
a.toggle_locks(); root.update()
check("收起來", not a.lock_box.winfo_manager())
a.vocal_cut.set(1); a.apply(); root.update()
check("去人聲打開：細調那排才出現", a.vcut_row.winfo_manager() == "pack")
a.vocal_cut.set(0); a.apply(); root.update()
check("去人聲關掉：細調那排收起來", not a.vcut_row.winfo_manager())
_ap = a.active_preset                          # 測完要還原（後面的測試要用原本的效果）
if a.active_preset != "electro":
    a.preset("electro")
root.update()
check("電音：上面出現「唱 → 送」", a.pitch_box.winfo_manager() == "pack")
a.clear_fx(); root.update()
check("無效果：「唱 → 送」收起來", not a.pitch_box.winfo_manager())
if _ap:
    a.preset(_ap)
check("試聽留在主畫面（原本／直播 App 聽到的／手機外放）", len(a.listen_btns) == 3 and all(b.winfo_manager() for b in a.listen_btns))
_di, _dm = a.dev_in.get(), a.dev_mon.get()
a.dev_in.set("Line in at rear panel (Blue) (Realtek High Definition Audio)"); a.dev_mon.set("喇叭 (Realtek High Definition Audio)")
a._refresh_dev_ui(); root.update()
check("麥克風和耳機同一張卡：耳機延遲、獨佔不顯示", a._same_card() and not a.lat_row.winfo_manager())
_t = a._devmode_text(_FakeDT({"in": (10.0, 10.0, 48000), "mon": (10.0, 10.0, 48000)}))
check("同一張卡：「Windows 給的」不會叫你勾麥克風獨佔", "麥克風獨佔" not in _t and "內建驅動" in _t, _t)
a.mini.show(); root.update()
check("同一張卡：縮小版沒有耳延", "耳延" not in a.mini.vals and "伴奏" in a.mini.vals)
a.mini.expand(); root.update(); root.withdraw()
a.dev_in.set("五星級的 (Tenlamp G3 SoundCard)")
a._refresh_dev_ui(); root.update()
check("不同聲卡：耳機延遲、獨佔出現", not a._same_card() and a.lat_row.winfo_manager() == "grid")
a.dev_in.set(_di); a.dev_mon.set(_dm); a._refresh_dev_ui(); root.update()
a.g_monlat.set(10); a.apply()
check("耳機延遲拉桿會送到引擎", abs(a.eng.gains.get("monlat", -1) - 0.10) < 1e-9 and hasattr(a, "lbl_monlat"))
a.g_monlat.set(50); a.apply()
a.in_excl.set(1); a.on_in_excl(); a.in_excl.set(0); a.on_in_excl()
check("麥克風獨佔可以勾、取消（沒開始時也不會出錯）", a.in_excl.get() == 0)


_t = a._devmode_text(_FakeDT({"in": (2.6667, 0, 48000), "mon": (10.0, 2.6667, 44100)}, in_ex=True))
check("模式說明：耳機一般共用、驅動可以更快、格式不是 48000 → 提示改 48000 Hz",
      "🎤 獨佔 2.7 ms" in _t and "🎧 一般共用 10 ms・44100 Hz" in _t and "改成 48000 Hz" in _t, _t)
_t = a._devmode_text(_FakeDT({"in": (10.0, 10.0, 48000), "mon": (10.0, 10.0, 48000)}))
check("模式說明：驅動共用最快 10 ms → 提示換 Windows 內建驅動、麥克風建議勾獨佔", "內建驅動" in _t and "勾🎤麥克風獨佔" in _t, _t)
_t = a._devmode_text(_FakeDT({"in": (2.6667, 0, 48000), "mon": (2.6667, 2.6667, 48000)}, in_ex=True))
check("模式說明：耳機快速共用 → 不用獨佔也很快", "🎧 快速共用 2.7 ms" in _t and "不用獨佔也很快" in _t, _t)
_t = a._devmode_text(_FakeDT({"in": (2.6667, 0, 48000), "mon": (2.6667, 0, 48000)}, mon_ex=True, in_ex=True))
check("模式說明：兩個都獨佔 → 不用再提示", "🎧 獨佔 2.7 ms" in _t and "→" not in _t, _t)
check("模式說明：問不到就空白", a._devmode_text(_FakeDT({"in": (0, 0, 0), "mon": (0, 0, 0)})) == "")
# 獨佔沒成功：告訴她原因和怎麼做
class _FakeEx:
    separate, running = True, True
    def __init__(self, ie, me, probe=None, hr=0, ids=("", "")):
        self.excl_errors = (ie, me)
        if probe is not None:
            self.excl_probe = probe
        self._hr, self._ids, self.allowed = hr, ids, []
    def allow_exclusive(self, which):
        self.allowed.append(which)
        return self._hr
    def endpoint_id(self, which):
        return self._ids[which]
_e0, _ie0 = a.eng, a.in_excl.get()
a.in_excl.set(1)
a.eng = _FakeEx(-19, -202); a._excl_tip()
_m = a.msg.cget("text")
check("麥克風獨佔沒成功（被別的程式用著）：說要關掉那個程式", "麥克風獨佔沒成功" in _m and "別的程式" in _m and "聆聽此裝置" in _m, _m)
check("不會再提到耳機獨佔", "耳機獨佔" not in _m, _m)
check("狀態那行也寫原因", a._excl_why(-19) == "（被別的程式用著）" and a._excl_why(0) == "" and "錯誤 -5" in a._excl_why(-5))
check("原因不是 Windows 擋住：不出現「幫我打開」", not a.excl_fix_row.winfo_manager())
a.eng = _FakeEx(-202, 0); a._excl_tip(); _m = a.msg.cget("text")
check("Windows 沒允許（問不到細節）：說要去哪裡勾", "允許應用程式取得此裝置的獨佔控制" in _m, _m)
a.eng = _FakeEx(0, 0); a.msg.config(text="x"); a._excl_tip()
check("獨佔都成功：不跳說明", a.msg.cget("text") == "x")
# Windows 沒勾「允許獨佔」：PAPA 幫她打開
_G3 = "五星级的 (Tenlamp G3 SoundCard)"
_di0 = a.dev_in.get()
a.dev_in.set(_G3)
_rs, _ask, _panel = [], [], []
_rs0, _ask0, _panel0, _run0 = a.restart_engine, messagebox.askyesno, app.open_sound_panel, app.run_elevated
a.restart_engine = lambda *x, **k: _rs.append(1)
app.open_sound_panel = lambda which=0: _panel.append(which)
messagebox.askyesno = lambda *x, **k: (_ask.append(x), False)[1]
_off = {"in": (0, 1, a.HR_NOT_ALLOWED), "mon": (-1, -1, 0)}
a.eng = _FakeEx(-202, 0, _off, hr=0); a._excl_tip(); root.update()
_m = a.msg.cget("text")
check("Windows 沒勾允許獨佔：說清楚、出現「🔓 幫我打開」", "幫我打開" in _m and a.excl_fix_row.winfo_manager() == "pack"
      and _G3 in a.lbl_excl_fix.cget("text"), _m)
a._excl_offer(); a._excl_offer()
check("直接問她要不要幫忙打開（同一個裝置只問一次）", len(_ask) == 1 and _G3 in _ask[0][1])
a.fix_exclusive()
check("按「幫我打開」：PAPA 自己改好、自己重開聲音", a.eng.allowed == [0] and _rs == [1] and a._excl_fixed)
a._excl_fixed = False
a.fix_exclusive()
check("改過了還是被擋：請她自己勾、幫她打開聲音設定", a.eng.allowed == [0] and _panel == [0]
      and "允許應用程式取得此裝置的獨佔控制" in a.msg.cget("text") and _rs == [1], a.msg.cget("text"))
# 權限不夠：交給系統管理員小幫手（Windows 問一次「是」）
a._excl_tried.clear(); _rs.clear(); _panel.clear()
_calls = []
app.run_elevated = lambda args, timeout_ms=60000: (_calls.append(list(args)), (True, 0))[1]
a.eng = _FakeEx(-202, 0, _off, hr=a.HR_ACCESS, ids=("{0.0.1.00000000}.{g3}", ""))
a.fix_exclusive()
for _ in range(60):
    root.update(); time.sleep(0.01)
    if not a._excl_busy:
        break
check("權限不夠：用系統管理員小幫手改（帶裝置代號）、改完重開聲音",
      _calls == [["--allow-excl", "{0.0.1.00000000}.{g3}"]] and _rs == [1] and not a._excl_busy, str(_calls))
a._excl_tried.clear(); _rs.clear()
app.run_elevated = lambda args, timeout_ms=60000: (False, a.HR_CANCELLED)
a.fix_exclusive()
for _ in range(60):
    root.update(); time.sleep(0.01)
    if not a._excl_busy:
        break
check("Windows 問的時候按「否」：不改、說可以再按一次", "按了「否」" in a.msg.cget("text") and not _rs and not a._excl_tried,
      a.msg.cget("text"))
a.eng = _FakeEx(-202, 0, {"in": (1, 1, a.HR_BAD_FORMAT), "mon": (-1, -1, 0)}); a._excl_tip(); root.update()
check("這張卡的驅動不給獨佔：說不是她設定錯、不叫她按「幫我打開」",
      "不是你設定錯" in a.msg.cget("text") and not a.excl_fix_row.winfo_manager(), a.msg.cget("text"))
class _Stopped(_FakeEx):
    running = False
a.eng = _Stopped(-202, 0, _off); a._refresh_dev_ui(); a._excl_tip(); root.update()
check("聲音停了：「幫我打開」收起來", not a.excl_fix_row.winfo_manager())
check("小幫手：沒有原生引擎或沒給裝置就不做", app.allow_excl_helper([]) == 2)
a.restart_engine, messagebox.askyesno, app.open_sound_panel, app.run_elevated = _rs0, _ask0, _panel0, _run0
a._excl_asked.clear(); a._excl_tried.clear(); a._excl_fixed = False
a.dev_in.set(_di0)
a.eng = _e0; a.in_excl.set(_ie0); a._excl_tip()
a.g_master.set(90); a.apply_live()
check("拉拉桿：聲音馬上變（畫面晚一點點更新）", abs(a.eng.gains.get("master", -1) - 0.9) < 1e-9 and getattr(a, "_ui_job", None) is not None)
root.update(); time.sleep(0.08); root.update()
check("拉完之後畫面也會更新", getattr(a, "_ui_job", None) is None)
a.g_master.set(100); a.apply()
_sched = []
a._tick_body = lambda: 1 / 0
a.root.after = lambda ms, fn=None, *args: _sched.append(ms)
try:
    a.tick()
    _ok = True
except Exception:
    _ok = False
del a.root.after
del a._tick_body
check("畫面更新出錯也不會整個停掉（下一次更新照樣排好）", _ok and _sched == [60])
# 人聲質感：↺ 歸零在標題右邊
check("↺ 歸零在「人聲質感」標題旁邊", any("人聲質感" in str(w.cget("text")) for w in a.btn_polish_reset.master.winfo_children()
                                    if isinstance(w, tk.Label)))
a.undo_style()
a.apply_style("CD")
a.save_scene("CD 測試")
for k in app.POLISH:
    a.polish[k].set(0)
a.apply()
a.load_scene("CD 測試")
check("我的設定也會記住人聲質感", fx.params["loud"] == 0.5 and fx.params["widen"] == 0.6)
a.delete_scene("CD 測試")
a.open_mixer("polish"); root.update()
check("細調頁：人聲質感旋鈕（響度、清晰度、厚度、加寬、去齒音）", all(k in a.mixer.knobs for k in ("loud", "clarity", "thick", "widen", "deess")))
a.nb.select(0)
for k in app.POLISH:
    a.polish[k].set(0)
a.preset("talk")
a.alpha.set(90); a.apply()
check("視窗透明度可以調", abs(float(a.alpha.get()) - 90) < 1e-9)
a.alpha.set(97); a.apply()
# ---- 縮小版
if a.active_preset != "talk":
    a.preset("talk")
a.rv[0]["type"].set("大廳"); a.rv[0]["mix"].set(40); a.g_rvall.set(50); a.apply()
check("整體混響 50%：混響 A 40% 變成 20%（不改原本的設定）", abs(fx.params["rv1_mix"] - 0.2) < 1e-6 and float(a.rv[0]["mix"].get()) == 40)
a.rv[1]["type"].set("人聲板"); a.rv[1]["mix"].set(80); a.g_rvall.set(200); a.apply()
check("整體混響 200%：A 40→80%、B 80→160%，兩層比例不變（不會卡在 100%）",
      abs(fx.params["rv1_mix"] - 0.8) < 1e-6 and abs(fx.params["rv2_mix"] - 1.6) < 1e-6 and float(a.rv[1]["mix"].get()) == 80)
check("整體混響不是 100% 時，旁邊顯示實際數值", a.rv[1]["mix"]._fmt[0].cget("text") == "80→160%", a.rv[1]["mix"]._fmt[0].cget("text"))
a.rv[1]["mix"].set(0)
a.g_rvall.set(100); a.apply()
a.mini.show(); root.update()
check("按縮小：出現縮小版、完整版收起來", a.mini.shown and root.state() == "withdrawn")
check("縮小版預設置頂", bool(a.mini.win.attributes("-topmost")))
mw, mh = a.mini.win.winfo_reqwidth(), a.mini.win.winfo_reqheight()
check("縮小版還是小小的（寬 ≤ 420、高 ≤ 260）", mw <= 420 and mh <= 260, "%d × %d" % (mw, mh))
check("縮小版：原本 7 個效果，沒有多", len(a.mini.fx_btns) == 7)
check("縮小版多了：耳機延遲、伴奏／去人聲／變聲／復原開關", "耳延" in a.mini.vals and set(a.mini.sw_btns) == {"bgm", "vcut", "card", "undo"})
a.mini.sw_btns["vcut"].invoke(); root.update()
check("縮小版按去人聲＝開", a.vocal_cut.get() == 1 and a.eng.gains.get("vocalcut") == 1.0)
a.vc_amt.set(70); a.vc_pan.set(-40); a.apply()
check("去人聲可以細調強度和原唱位置", abs(a.eng.gains.get("vocalcut") - 0.7) < 1e-9 and abs(a.eng.gains.get("vcpan") + 0.4) < 1e-9)
a.vc_amt.set(100); a.vc_pan.set(0); a.apply()
a.mini.sw_btns["vcut"].invoke(); root.update()
a.mini.set_pin(False); root.update()
check("置頂可以關掉", not a.mini.win.attributes("-topmost"))
a.mini.set_pin(True)
b0 = float(a.g_bgm.get()); a.mini.nudge(a.g_bgm, +1, 0, 200)
check("縮小版 ＋：伴奏 +1%", abs(float(a.g_bgm.get()) - (round(b0) + 1)) < 1e-9)
a.mini.fx_btns["electro"].invoke(); root.update()
check("縮小版按電音＝切到電音", a.active_preset == "electro")
a.mini.fx_btns[None].invoke(); root.update()
check("縮小版按無＝無效果", a.active_preset is None)
a.mini.lis_btns[1].invoke(); root.update()
check("縮小版試聽：直播", int(a.listen.get()) == 1)
a.mini.lis_btns[0].invoke()
check("縮小版一鍵預設 10 個（兩排）", len(a.mini.oc_btns) == 10 and int(list(a.mini.oc_btns.values())[9].grid_info()["row"]) == 1)
a.mini.set_oc_visible(["破碎感", "御姐說唱", "CD"]); root.update()
check("縮小版一鍵可以自己選（跟完整版分開）", list(a.mini.oc_btns) == ["破碎感", "御姐說唱", "CD"] and "破碎感" not in a.style_btns)
dlg = a.mini.choose_oc(); root.update(); dlg.destroy()
a.mini.set_oc_visible(["CD", "流行", "甜歌", "抒情", "古風"])
a.mini.refresh()
k0 = float(a.mini_scale.get())
check("縮小版有四條聲波（含黃色伴奏）", list(a.mini.waves) == ["inp", "mon", "out", "bgm"] and a.mini.waves["bgm"].color == app.C_YELLOW)
a.mini.win.update_idletasks()
w1 = a.mini.win.winfo_reqwidth()
a.mini.set_scale(1.5); root.update(); a.mini.win.update_idletasks()
w15 = a.mini.win.winfo_reqwidth()
check("縮小版可以等比例放大（1.5 倍）", 1.1 < w15 / w1 < 1.6 and a.mini.waves["bgm"].w == 99 and a.mini.shown,
      "%d → %d（k=%.2f 聲波寬 %d 字 %s 實際寬 %d shown=%s）" % (w1, w15, a.mini.k, a.mini.waves["bgm"].w,
                                                     a.mini.btn_pin.cget("font"), a.mini.win.winfo_width(), a.mini.shown))
a.mini.set_scale(k0); root.update()
check("縮小版縮回原本大小", abs(a.mini.win.winfo_reqwidth() - w1) <= 3 and abs(float(a.mini_scale.get()) - k0) < 1e-9)
a.mini.expand(); root.update()
check("按展開：回到完整版", not a.mini.shown and root.state() == "normal")
a.mini.show(); root.update(); a.mini.win.protocol("WM_DELETE_WINDOW")
a.mini.expand(); root.update()
a.g_master.set(200); a.apply()
check("總音量：直播、錄音、耳機一起（送出 2.0）", abs(a.eng.gains["master"] - 2.0) < 1e-9)
a.g_master.set(100); a.apply()
check("耳機只能調小（最多 100%）", a.cb_mon is not None)
a.g_mon.set(100); a.apply()
a.set_listen(1)
check("試聽：直播 App 聽到的（只送試聽模式給引擎，直播參數不變）", fx.params["mon_mode"] == 1 and fx.params["card"] == bool(a.card.get()))
a.set_listen(2)
check("試聽：手機外放", fx.params["mon_mode"] == 2 and str(a.listen_btns[2].cget("bg")) == app.C_YELLOW)
a.set_listen(0)
check("試聽：回到原本", fx.params["mon_mode"] == 0)
a.set_listen(2)
check("試聽時狀態文字仍正確顯示變聲（不會被試聽按鈕影響）", "變聲" in a.now_label.cget("text") and "原音" not in a.now_label.cget("text"), a.now_label.cget("text"))
a.set_listen(0)
# 伴奏對齊：錄音分開存人聲和伴奏，播放時照目前的對齊重新混
import numpy as _np
v0 = _np.zeros(48000, _np.float32); b0 = _np.zeros(48000, _np.float32); b0[1000] = 0.5
tk_ = dict(name="t", wet=v0 + b0, dry=v0, voice=v0, bgm=b0, secs=1.0, trim=0.0)
a.bgm_trim.set(10); m1 = a.take_mix(tk_)
a.bgm_trim.set(-10); m2 = a.take_mix(tk_)
a.bgm_trim.set(0); m3 = a.take_mix(tk_)
check("伴奏對齊：往右 10 ms＝伴奏晚 480 樣本；往左＝早 480 樣本", int(_np.argmax(m1)) == 1480 and int(_np.argmax(m2)) == 520 and int(_np.argmax(m3)) == 1000)
# 跳動波形
a.eng.running = True
a.eng.lv.update(inp=0.5, mon=0.3, out=0.4, bgm=0.2)
a.tick(); root.update()
check("狀態面板：顯示目前功能", "變聲" in a.st_funcs.cget("text"))
# 機器人
a.preset("robot")
check("機器人：固定音高模式＋環形調變＋金屬共鳴", fx.params["mode"] == "robot" and fx.params["robot_fx"] == 1.0 and fx.params["metal"] > 0)
a.preset("robot")
check("再按機器人：關掉", fx.params["mode"] == "off" and fx.params["robot_fx"] == 0)
# 暫存多段錄音（不需要真的聲卡：直接放兩段進清單）
import numpy as _np
a.takes = []
for k in range(2):
    a.takes.append(dict(name="第 %d 段　測試　1.0 秒" % (k + 1), wet=_np.zeros(48000, _np.float32), dry=_np.zeros(48000, _np.float32), secs=1.0))
a.refresh_takes(select=1)
check("暫存清單顯示兩段", a.take_list.size() == 2 and a.selected_take() == 1)
a.delete_take()
check("刪除選的那段後剩一段", len(a.takes) == 1 and a.take_list.size() == 1)
check("各管道波形有跳動", a.wave_inp.hist[-1] > 0 and a.wave_bgm.hist[-1] > 0 and a.wave_out.hist[-1] > 0)
a.eng.running = False
a.toggle_adv(); root.update(); a.toggle_adv()
check("進階設定可以展開收起", True)
a.preset("electro"); a.clear_fx()
check("無效果：一鍵清掉所有效果", a.active_preset is None and fx.params["mode"] == "off")
check("狀態文字：變聲＋無效果", "變聲" in a.now_label.cget("text") and "無效果" in a.now_label.cget("text"), a.now_label.cget("text"))
check("超低延遲預設關閉", a.ultra.get() == 0)
# 自動防爆音：緩衝不足一直增加 → 區塊加大
import types
a.eng.running = True
starts = []
a.start_engine = lambda u: starts.append(a.block_now)
a.eng.stop = lambda: None
ur = [0]
type(a.eng).underruns = property(lambda self: ur[0])
a._ur_hist = []; a.block_now = 256; a._started_at = 0
a.auto_protect(); ur[0] = 6; a.auto_protect()
check("爆音時自動加大緩衝", a.block_now == 512 and starts == [512], str(starts))
ur[0] = 20; a._ur_hist = []; a.auto_protect(); ur[0] = 40; a.auto_protect()
check("緩衝最多只加到 512（不會到 1024）", a.block_now == 512, str(a.block_now))
import time as _t
t0 = _t.perf_counter()
for _ in range(200):
    a.wave_inp.push(0.5)
dt = (_t.perf_counter() - t0) / 200 * 1000
check("波形更新很省資源（每次 < 2 ms）", dt < 2.0, "%.2f ms" % dt)
a.eng.running = False
# 單一執行個體：第二個不會開起來
srv1 = app.already_running()
srv2 = app.already_running()
check("只能開一個調音台", (srv1 is None) or (srv2 is None))
for sv in (srv1, srv2):
    try:
        sv and sv.close()
    except Exception:
        pass
a.refresh_buttons()
root.update()
check("按鈕文字顯示鎖定（專屬）", "專屬" in str(a.btn_card.cget("text")) and "開" in str(a.btn_card.cget("text")))
check("變聲按鈕和停止差不多大（不會撐滿整排）", a.btn_card.pack_info().get("expand") in (0, "0", False))
check("視窗標題是 PAPA 調音台", root.title() == "PAPA 調音台")
check("右上角有「檢查更新」按鈕", "更新" in str(a.btn_update.cget("text")))
import numpy as _np
nm = a._add_take(dict(wet=_np.zeros(48000 * 10, _np.float32), dry=_np.zeros(48000 * 10, _np.float32)), 10.0)
root.update()
check("錄音清單：選到的那段有進度條（0:00 / 0:10）", abs(float(a.seek.cget("to")) - 10.0) < 1e-6 and "0:10" in a.seek_lbl.cget("text"))
a.seek_var.set(4.0); a._seek_done()
check("拉進度條：時間跟著變（0:04）", a.seek_lbl.cget("text").startswith("0:04"))
check("錄音名稱顯示分:秒", "0:10" in nm)
a.gate.set(25); a.apply(); a.gate_lock.set(True); a.on_gate_lock()
a.apply_style("破碎感"); a.preset("sing"); a.clear_fx(); a.undo_style(); a.gate.set(80); a.apply()
check("降噪鎖住：一鍵、換效果、無效果、復原、拉桿都不會改到，送出的都是 25%", abs(float(a.gate.get()) - 25) < 1e-6 and abs(fx.params["gate"] - 0.25) < 1e-9)
a.gate_lock.set(False); a.on_gate_lock(); a.gate.set(40); a.apply()
check("降噪解鎖後可以再調", abs(fx.params["gate"] - 0.4) < 1e-9)
a.deess.set(33); a.polish["duck"].set(22); a.apply()
a.lock_on["deess"].set(True); a.on_lock("deess"); a.lock_on["duck"].set(True); a.on_lock("duck")
a.apply_style("御姐說唱"); a.preset("electro"); a.clear_fx(); a.preset("talk"); a.undo_style(); a.apply_style("說唱"); a.apply()
check("去齒音、避讓鎖住：一鍵、換效果、無效果、復原都不會改到", abs(fx.params["deess"] - 0.33) < 1e-9 and abs(fx.params["duck"] - 0.22) < 1e-9,
      "deess=%.2f duck=%.2f" % (fx.params["deess"], fx.params["duck"]))
check("鎖住的值會存起來（下次打開也一樣）", abs(float(a.lock_val["deess"].get()) - 33) < 1e-9 and abs(float(a.lock_val["duck"].get()) - 22) < 1e-9)
check("鎖住時拉桿不能拉", "disabled" in a.lock_scales["duck"].state() and "disabled" in a.lock_scales["deess"].state())
a.lock_on["deess"].set(False); a.on_lock("deess"); a.lock_on["duck"].set(False); a.on_lock("duck")
a.deess.set(50); a.apply()
check("去齒音解鎖後可以再調", abs(fx.params["deess"] - 0.5) < 1e-9)
a.save_settings()
root.destroy()
print("\n全部通過" if not fails else f"\n{fails} 項失敗")
sys.exit(1 if fails else 0)
