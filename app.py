"""PAPA 調音台 - 桌面版（Windows）
執行：python app.py    打包：build.bat
"""
import collections
import datetime
import json
import os
import sys
import time
import traceback
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import updater
from takes import TAKE_RAM_MB, Stem, stem, clean_take_tmp
from mini import MiniWindow

import os as _os
try:
    if _os.environ.get("PAPA_FORCE_PY"):
        raise ImportError("強制使用 Python 引擎")
    import native_engine as engine          # C++ 底層引擎（延遲最低）
    NATIVE = True
except Exception:
    import engine                           # 相容用的 Python 引擎
    NATIVE = False
from dsp import note_name, KEY_NAMES, VOICE_COLORS, REVERB_TYPES, REVERB_NAMES
import mixer

APP = "PaPaVoiceFx"
NONE = "（不使用）"

# 效果：再按一次同一顆＝關閉。聲卡變音是獨立的鎖，不受效果影響。
PRESET_NAMES = {"talk": "🗣 說話", "sing": "🎤 自然修音", "electro": "⚡ 電音", "phone": "📞 電話", "machine": "📼 答錄機", "robot": "🤖 機器人"}
HOTKEYS = {"talk": "1", "sing": "2", "electro": "3", "phone": "4", "machine": "5", "robot": "7"}
# 滑鼠移到效果按鈕上時的一句說明
FX_TIPS = {
    "talk": "不修音，平常聊天、唱歌都可以用",
    "sing": "把走音的地方輕輕拉準，聽不出來有修。要多一點、少一點：拉上面的「修音」",
    "electro": "音會卡在準確的位置。要更電、比較不電：拉上面的「修音」",
    "phone": "像從電話裡傳出來",
    "machine": "像答錄機的小喇叭",
    "robot": "音高固定，像機器人",
}

# 電音風格（名稱: 修正速度 ms, Flex-Tune, Humanize, 雙重唱亮度, 金屬共鳴），由弱到強
EL_STYLES = {
    "微電": (10, 5, 10, 0, 0),
    "電音": (0, 0, 0, 0, 0),
    "強電": (0, 0, 0, 50, 50),
    "爆電（最強）": (0, 0, 0, 90, 100),
}
STYLE_KEYS = ("retune", "flex", "humanize", "electro_fx", "metal", "vibrato")
# Auto-Tune 參考預設（修正速度 ms, Flex-Tune, Humanize, 自然顫音 dB）
AT_REFS = {
    "自然修音（80／30／80）": (80, 30, 80, 0),
    "通用型（50／25／50）": (50, 25, 50, 0),
    "流行網感（35／25／80）": (35, 25, 80, 0),
    "R&B 絲滑（20／20／20）": (20, 20, 20, 0),
    "說唱電感（10／5／10）": (10, 5, 10, 0),
    "電鰻（0／0／0）": (0, 0, 0, 0),
}
# 自然修音系的三種還多兩個數字（修正強度 %、容許誤差 音分）：越後面修得越滿；沒寫的（R&B 以後放在自然修音裡用）＝修滿
AT_SING = {"自然修音（80／30／80）": (90, 10), "通用型（50／25／50）": (95, 5)}
AT_SING_FULL = (100, 3)
NATURAL = AT_REFS["自然修音（80／30／80）"][:3]       # 「自然修音」按鈕的預設：修正速度 ms、Flex、Humanize

# 修音要多少：主畫面只有一條滑桿「修音」，最左邊＝關（說話），越右邊越電。怕怕 12/25：「修音風格」跟一鍵的名字太像、分不出來
# → 名字不放在主畫面，一鍵會自己帶適合的修音（ONE_CLICK 的 tune）。
# 內容＝怕怕給的六張 Auto-Tune 預設圖＋原本的強電、爆電，由最自然排到最電。
# 代號: (哪個效果, 數值從哪來, 主畫面顯示, 說明)。圖上的「說唱電感 10／5／10」＝原本的微電、「電鰻 0／0／0」＝原本的電音
TUNE_STYLES = {
    "自然修音": ("sing", "自然修音（80／30／80）", "自然 1", "把音輕輕修準，聽不出痕跡"),
    "通用型": ("sing", "通用型（50／25／50）", "自然 2", "音準更穩，還是很自然"),
    "流行網感": ("sing", "流行網感（35／25／80）", "自然 3", "修得快又滿，聽起來唱功很好"),
    "R&B 絲滑": ("electro", "R&B 絲滑（20／20／20）", "電 1", "滑順，開始聽得出一點修音"),
    "說唱電感": ("electro", "微電", "電 2", "明顯聽得到電音"),
    "電鰻": ("electro", "電音", "電 3", "整個都是電"),
    "強電": ("electro", "強電", "電 4", "電音＋雙重唱、金屬感"),
    "爆電（最強）": ("electro", "爆電（最強）", "電 5", "最電的一種"),
}
TUNE_LIST = list(TUNE_STYLES)
TUNE_OFF, TUNE_CUSTOM = "關", "自己調"
# 細調裡的參考清單：看得到主畫面的第幾格＝圖上的哪一種
TUNE_REF = {"%s　%s" % (v[2], {"微電": "說唱電感（10／5／10）", "電音": "電鰻（0／0／0）"}.get(v[1], v[1])): k for k, v in TUNE_STYLES.items()}

# 黃金 EQ（怕怕給的「万能EQ混音公式」圖，12/25）：放在專屬變聲後面，每一項 0～100%，0＝沒加。
# 分兩組，跟人聲質感一樣：無效果自己一組（一鍵不會動到）；其他效果共用一組，一鍵會帶適合那種歌的（ONE_CLICK 的 gold）。
# (代號, 名字, 圖上的頻率, 說明)。代號要和 C++ 的 GOLD 一樣（前面加 gq_），絲滑、餘韻除外
GOLD_ADD = [("grain", "溫暖顆粒", "300–400 Hz", "聲音比較厚、有顆粒感"),
            ("near", "貼耳", "500 Hz", "小聲的尾音、氣音自動拉近，像靠在耳邊"),
            ("sweet", "甜點", "1.7–2 kHz", "聲音往前、比較甜"),
            ("clear", "透亮", "3.5–4.5 kHz", "咬字清楚、亮；遇到ㄘㄙ會自動收回來，不會刺"),
            ("air", "空氣感", "10–12 kHz", "很高的地方打開，有呼吸感"),
            ("silk", "絲滑", "", "哪裡突然太尖、太硬就輕輕按住，平常不動"),
            ("bloom", "餘韻", "", "唱的時候混響退後（字很清楚），一句唱完尾巴才浮上來")]
GOLD_CUT = [("low", "低切", "100 Hz 以下", "拿掉低低的轟隆聲、噴麥"),
            ("mud", "去悶", "160–220 Hz", "悶悶的、像蒙著一層布"),
            ("nose", "去鼻音", "250–350 Hz", "鼻音太重時用"),
            ("boom", "去轟頭", "800–1k Hz", "聲音敲頭、轟耳時用"),
            ("box", "去盒子音", "1.3 kHz", "像在紙箱裡講話時用"),
            ("dirt", "去髒感", "15–18 kHz", "最高的地方沙沙、毛毛的時候用")]
GOLD_KEYS = [g[0] for g in GOLD_ADD + GOLD_CUT]
# 建議值：照她的錄音量出來的（低音紮實、1.6 kHz 以上的泛音偏少、不刺）→ 補顆粒、甜、亮、空氣，都只加一點點
GOLD_SUGGEST = dict(grain=35, near=30, sweet=30, clear=40, air=35, silk=45, low=50, boom=10)      # 照怕怕的聲音量出來的；一鍵 CD 也是用這組

# 效果的所有參數（都能在混音台用旋鈕細調）
FX_BASE = dict(mode="off", phone=0, machine=0, robot_fx=0, electro_fx=0, strength=100, retune=0, flex=0, humanize=0, tol=0,
               vibrato=0.0, metal=0, robot_note=57, phone_dist=25, shift=0.0, comp=40, eq_lo=0, eq_mid=0, eq_hi=0)
NEUTRAL = dict(FX_BASE)


# ttk 的拉桿：抓住鈕的邊邊一動，鈕的中心就會先跳到滑鼠下面（短拉桿一跳就差很多，「修音」會跳好幾格）。
# 改成從原本的數值開始算：抓住不動＝完全不變，滑鼠走多少鈕就走多少。其他行為（點空的地方走一格）跟原本一樣。
SCALE_DRAG = r"""
proc ttk::scale::Press {w x y} {
    variable State
    set State(dragging) 0
    switch -glob -- [$w identify $x $y] {
        *track - *trough {
            set inc [expr {([$w get $x $y] <= [$w get]) ^ ([$w cget -from] > [$w cget -to]) ? -1 : 1}]
            ttk::Repeatedly Increment $w $inc
        }
        *slider {
            set State(dragging) 1
            set State(initial) [$w get]
            set State(x0) $x
            set State(y0) $y
            lassign [$w coords [$w cget -from]] xa ya
            lassign [$w coords [$w cget -to]] xb yb
            set range [expr {double([$w cget -to] - [$w cget -from])}]
            set State(kx) [expr {$xb != $xa ? $range / ($xb - $xa) : 0.0}]
            set State(ky) [expr {$yb != $ya ? $range / ($yb - $ya) : 0.0}]
        }
    }
}
proc ttk::scale::Drag {w x y} {
    variable State
    if {$State(dragging)} {
        $w set [expr {$State(initial) + ($x - $State(x0)) * $State(kx) + ($y - $State(y0)) * $State(ky)}]
    }
}
"""


def _style_vals(st):
    r, f, h, e, m = EL_STYLES.get(st, EL_STYLES["電音"])
    return dict(retune=r, flex=f, humanize=h, electro_fx=e, metal=m, vibrato=0.0)


PRESETS = {
    "talk": {**FX_BASE, "comp": 45, "eq_mid": 2, "eq_hi": 2},
    # 自然修音：修 90%、差 10 音分以內不修、80 ms 拉回 → 走音會被拉回來，但不會有電音那種「卡在音上」
    "sing": {**FX_BASE, "mode": "natural", "retune": NATURAL[0], "flex": NATURAL[1], "humanize": NATURAL[2], "strength": 90, "tol": 10,
             "eq_lo": 1, "eq_mid": 1, "eq_hi": 2},
    "electro": {**FX_BASE, "mode": "electro", "comp": 50, "eq_mid": 1, "eq_hi": 2, **_style_vals("電音")},
    "phone": {**FX_BASE, "phone": 1, "comp": 60},
    "machine": {**FX_BASE, "machine": 1, "comp": 60},
    # 機器人：音高固定（不跟著唱）＋環形調變＋金屬共鳴
    "robot": {**FX_BASE, "mode": "robot", "robot_fx": 100, "metal": 60, "comp": 55, "eq_mid": 2, "eq_hi": 1},
}

# 參數：名稱、最小、最大、顯示格式、一格的大小
PARAM_SPEC = {
    "retune": ("修正速度", 0, 400, "{:.0f} ms", 1),
    "flex": ("Flex-Tune", 0, 100, "{:.0f}", 1),
    "humanize": ("Humanize", 0, 100, "{:.0f}", 1),
    "vibrato": ("自然顫音", -12, 12, "{:+.1f} dB", 0.5),
    "strength": ("修正強度", 0, 100, "{:.0f}%", 1),
    "tol": ("容許誤差", 0, 50, "{:.0f} 音分", 1),
    "electro_fx": ("雙重唱亮度", 0, 100, "{:.0f}%", 1),
    "metal": ("金屬共鳴", 0, 100, "{:.0f}%", 1),
    "robot_fx": ("機械感", 0, 100, "{:.0f}%", 1),
    "robot_note": ("機器人音高", 45, 72, lambda v: note_name(v), 1),
    "phone_dist": ("破音感", 0, 100, "{:.0f}%", 1),
    "shift": ("升降調", -12, 12, "{:+.1f} 半音", 0.5),
    "comp": ("壓縮", 0, 100, "{:.0f}%", 1),
    "eq_lo": ("低音", -12, 12, "{:+.1f} dB", 0.5),
    "eq_mid": ("中音", -12, 12, "{:+.1f} dB", 0.5),
    "eq_hi": ("高音", -12, 12, "{:+.1f} dB", 0.5),
}
_COMMON = ["shift", "comp", "eq_lo", "eq_mid", "eq_hi"]
EDIT_KEYS = {
    "talk": _COMMON,
    "sing": ["retune", "flex", "humanize", "vibrato", "strength", "tol"] + _COMMON,
    "electro": ["retune", "flex", "humanize", "vibrato", "electro_fx", "metal"] + _COMMON,
    "phone": ["phone_dist"] + _COMMON,
    "machine": _COMMON,
    "robot": ["robot_note", "robot_fx", "metal", "comp", "eq_lo", "eq_mid", "eq_hi"],
}
RV_FIELDS = ("type", "mix", "size", "bright", "pre", "width", "lowcut")
# 人聲質感（CD 質感）：全部效果共用，預設關閉
POLISH = ("loud", "clarity", "thick", "widen", "duck", "warm")
POLISH_NAMES = {"loud": "響度", "clarity": "清晰度", "thick": "厚度", "widen": "加寬（耳機）", "duck": "伴奏避讓", "warm": "溫暖"}
# 音色：一鍵用的整體聲音個性（EQ），疊在變聲後面，變聲本身不動。編號要和 C++ 的 TONES 一樣
TONE_NAMES = ["原本", "御姐", "耳邊", "電台", "流行", "說唱"]
CD_TEMPLATE = dict(loud=50, clarity=40, thick=25, widen=60, duck=30)

# 一鍵專區：按一下整組換好＝混響 A／B／C＋人聲質感（音色）＋修音（tune＝TUNE_STYLES 的代號，""＝不修音）＋黃金 EQ（gold）。變聲不動。
# 自己按了電音、電話、答錄機、機器人的時候，一鍵不換修音，那個效果照樣開著；自己關掉黃金 EQ 的話，一鍵也不會再打開。
# gold 每一組都照怕怕的測試錄音量過：每個頻段最多加 3～4 dB、ㄘㄙ不會變刺、響度不變。「餘韻」會讓混響變少，所以一鍵都不放（混響份量是她自己調的）。
# 混響每層：(類型, 深度%, 其他要改的旋鈕)；沒寫的旋鈕用那個類型的建議值。B／C 沒寫＝關掉。
ONE_CLICK = {
    "CD": dict(tune="通用型", desc="暗而柔的板式混響＋加寬＋響度，像唱片裡的人聲",
               rv=[("CD 絲滑板式", 20, {})], polish=CD_TEMPLATE,
               gold=GOLD_SUGGEST),
    # 流行、說唱：照怕怕給的「直播唱歌調音公式」圖（12/25），EQ 和壓縮在音色裡（C++ 的 TONES、TONE_COMP）
    # 流行：板式混響 1.2 秒、預延遲 15 ms、發送量 -18 dB　說唱：板式 1.5 秒、發送量 -23 dB
    # 圖上說唱還寫「延遲 300 ms」，做成回音怕怕聽了不要（12/25：後面尾巴的延遲拿掉）→ 說唱、御姐說唱都不放回音，以後也不要加
    "流行": dict(tune="流行網感", desc="照直播調音公式：透亮、有層次，旋律歌都適合",
               rv=[("人聲板", 8.7, dict(size=51, bright=60, pre=15, lowcut=150))],
               polish=dict(loud=50, clarity=0, thick=10, widen=50, duck=35), tone="流行",
               gold=dict(low=40, boom=10, grain=30, near=30, sweet=20, clear=30, air=30, silk=35)),
    "甜歌": dict(tune="流行網感", desc="亮亮的、輕輕的板式混響，聲音甜、有空氣感",
               rv=[("人聲板", 13, dict(size=55, bright=75, pre=15, lowcut=250))],
               polish=dict(loud=50, clarity=60, thick=15, widen=55, duck=30),
               gold=dict(low=50, boom=15, grain=15, near=30, sweet=45, clear=30, air=40, silk=45)),
    "抒情": dict(tune="自然修音", desc="柔順的長殘響＋大廳尾巴，溫暖飽滿",
               rv=[("CD 絲滑板式", 23, dict(size=80, bright=35, pre=30)), ("大廳", 7, dict(size=90, bright=40, pre=45, lowcut=150))],
               polish=dict(loud=45, clarity=35, thick=35, widen=60, duck=30),
               gold=dict(low=40, boom=10, grain=45, near=45, sweet=25, clear=30, air=25, silk=50)),
    # 悲傷、古風：怕怕每次都把「整體混響」拉到 85%，直接固定在裡面（25×85%、10×85%、3×85%）
    "悲傷": dict(tune="自然修音", desc="偏暗、很長的大廳殘響，聲音比較沉、比較遠",
               rv=[("大廳", 21.25, dict(size=95, bright=30, pre=35, lowcut=120)), ("CD 絲滑板式", 8.5, {})],
               polish=dict(loud=40, clarity=25, thick=40, widen=65, duck=30),
               gold=dict(low=40, boom=15, grain=45, near=50, sweet=15, clear=20, air=20, silk=50)),
    "古風": dict(tune="自然修音", desc="空靈的大廳＋板式混響、預延遲長一點，有山谷迴盪的感覺",
               rv=[("大廳", 21.25, dict(size=85, bright=50, pre=40, lowcut=200)), ("CD 絲滑板式", 8.5, {}), ("教堂", 2.55, dict(lowcut=300))],
               polish=dict(loud=45, clarity=50, thick=20, widen=70, duck=25),
               gold=dict(low=55, boom=15, nose=10, grain=20, near=30, sweet=30, clear=35, air=45, silk=45)),
    "說唱": dict(tune="說唱電感", desc="照直播調音公式：低音厚、咬字清楚，混響只有一點點",
               rv=[("人聲板", 4.7, dict(size=63, bright=55, pre=0, lowcut=150))],
               polish=dict(loud=50, clarity=0, thick=10, widen=30, duck=45), tone="說唱",
               gold=dict(low=30, box=20, grain=35, near=20, sweet=20, clear=45, air=35, silk=30)),
    "搖滾": dict(tune="通用型", desc="短房間＋人聲板，聲音有力、比較亮",
               rv=[("房間", 10, dict(bright=70)), ("人聲板", 5, dict(size=50, bright=70))],
               polish=dict(loud=70, clarity=60, thick=40, widen=30, duck=40),
               gold=dict(low=55, boom=15, box=15, grain=30, near=15, sweet=40, clear=40, air=25, silk=35)),
    "爵士": dict(tune="自然修音", desc="溫暖的小房間＋一點柔順殘響，聲音圓潤、像在小酒館",
               rv=[("房間", 13, dict(size=55, bright=40)), ("CD 絲滑板式", 7, {})],
               polish=dict(loud=45, clarity=30, thick=40, widen=40, duck=30),
               gold=dict(low=35, boom=10, grain=50, near=40, sweet=25, clear=25, air=20, silk=50)),
    # 參考「单曲Studio」的混音教學：降噪→修音→兩段壓縮→EQ→空氣感→去齒音→板式＋大廳＋雙軌
    "破碎感": dict(tune="自然修音", desc="破碎少女音：乾淨、空氣感重、有點脆弱，尾巴長長的、人聲比較寬",
                rv=[("CD 絲滑板式", 17, dict(size=75, bright=45, pre=25)), ("大廳", 7, dict(size=85, bright=40, pre=40, lowcut=200))],
                polish=dict(loud=45, clarity=70, thick=30, widen=70, duck=30), deess=60, gate=30,
                gold=dict(low=60, boom=15, nose=15, grain=15, near=50, sweet=30, clear=30, air=40, silk=45)),
    # 12/25 重做：以前跟「說唱」幾乎一樣。現在換成低沉的御姐音色＋溫暖＋雙軌。混響 5% 是怕怕以前說的
    "御姐說唱": dict(tune="通用型", desc="低沉有磁性的御姐聲，貼耳朵、有份量，混響只有一點點",
                 rv=[("房間", 5, dict(size=30, bright=35, pre=0, lowcut=250))],
                 polish=dict(loud=65, clarity=15, thick=70, widen=35, duck=45, warm=45), tone="御姐", deess=55, gate=35,
                 gold=dict(low=40, mud=25, grain=40, near=35, sweet=10, clear=35, air=25, silk=40)),
    "清唱": dict(tune="自然修音", desc="沒有伴奏時用：混響多一點，把空間補起來",
               rv=[("人聲板", 20, dict(size=70, bright=55, pre=20)), ("大廳", 10, dict(size=85, bright=45, pre=35))],
               polish=dict(loud=50, clarity=45, thick=30, widen=60, duck=0),
               gold=dict(low=50, boom=10, grain=40, near=40, sweet=30, clear=35, air=30, silk=50)),
    # ---- 12/25 新的（怕怕試聽後留下這兩個）
    "深夜電台": dict(tune="", desc="低低暖暖、靠得很近，陪大家聊天用，幾乎沒有混響",
                 rv=[("房間", 3, dict(size=25, bright=25, pre=0, lowcut=200))],
                 polish=dict(loud=65, clarity=10, thick=15, widen=20, duck=60, warm=30), tone="電台",
                 gold=dict(low=40, mud=20, grain=40, near=45, sweet=15, clear=25, air=20, silk=45)),
    "耳邊": dict(tune="", desc="像貼在耳朵旁邊輕輕唱，氣音很清楚，小聲唱、哄睡用",
               rv=[("CD 絲滑板式", 4, dict(size=40, bright=40, pre=5, lowcut=300))],
               polish=dict(loud=70, clarity=30, thick=0, widen=45, duck=60), tone="耳邊",
               gold=dict(low=50, mud=20, grain=25, near=55, sweet=20, clear=10, silk=50)),
}
DRY_POLISH = dict(loud=0.0, clarity=0.0, thick=0.0, widen=0.0, duck=0.0, deess=0.0, warm=0.0)   # 無效果預設：乾淨、什麼都不加（連去齒音也不加）
ONE_CLICK_SLOTS = 20      # 一鍵區最多放幾個（一排 5 個、最多 4 排），其他的在「更多 ▾」
ONE_CLICK_COLS = 5
CUSTOM_NAME_MAX = 8       # 自己取的一鍵名字：最多 4 個中文字（或 8 個英文／數字），按鈕才放得下


def name_width(s):
    """中文字算 2、英文數字算 1。"""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in s)
ONE_CLICK_DEFAULT = ["CD", "流行", "甜歌", "抒情", "悲傷", "古風", "說唱", "搖滾", "爵士", "清唱"]
# 怕怕的規矩（11/27）：新的風格一律先放「更多」，每個歌手自己挑要放哪些到一鍵區。這裡只是在「更多」裡標出哪些是新的
ONE_CLICK_NEW = ["深夜電台", "耳邊"]

BGM_HELP = """伴奏怎麼接（只要設定一次）：

① 在 Windows 搜尋「音量混音程式」並打開
   （或：設定 → 系統 → 音效 → 音量混音程式）

② 找到「Google Chrome」，把它的「輸出裝置」
   改成「Realtek Digital Output」
   （這個裝置沒接喇叭，所以伴奏不會從喇叭放出來）

③ 回到調音台，「伴奏」那一行選「Realtek Digital Output」，
   按「開始」，在 Chrome 播伴奏，伴奏那一行就會跳動

之後只要開調音台、在 Chrome 播歌就好，不用再設定。
伴奏不會被變音，會跟你的人聲一起送到耳機和直播。"""

# 配色：Studio One 風格的石墨灰＋藍色重點色
C_BG, C_CARD, C_TXT, C_SUB = "#1b1e22", "#262a2f", "#e6e9ed", "#8e959d"
C_PINK, C_GREEN, C_YELLOW, C_CYAN = "#f06c9b", "#5fd38d", "#f2c14e", "#4fc3f7"
C_BTN = "#363b42"
C_ACCENT = "#3ba4e0"      # Studio One 藍
LEFT_W, FULL_W = 306, 574   # 主畫面左欄、整個畫面放文字的寬度（超過就換行）
C_DEEP = "#15181b"        # 最深的底（波形、清單）
C_LINE = "#3a3f46"        # 邊框
C_DARKTXT = "#0d1013"
FONT = "Microsoft JhengHei UI"


def data_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, APP)
    os.makedirs(d, exist_ok=True)
    return d


def fmt_time(sec):
    sec = max(0, int(sec))
    return "%d:%02d" % (sec // 60, sec % 60)


def rec_dir():
    d = os.path.join(os.path.expanduser("~"), "Documents", APP, "recordings")
    os.makedirs(d, exist_ok=True)
    return d


def write_wav(path, data):
    import wave
    import numpy as np
    pcm = (np.clip(np.asarray(data, np.float64), -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm.tobytes())


def log_error(text):
    try:
        p = os.path.join(data_dir(), "error.log")
        try:
            if os.path.getsize(p) > 1_000_000:          # 太大就換新的一份（舊的留一份），不會越寫越大
                os.replace(p, p + ".old")
        except OSError:
            pass
        with open(p, "a", encoding="utf8") as f:
            f.write("[%s]\n%s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), text))
    except Exception:
        pass


class Wave(tk.Canvas):
    """會跳動的聲音波形：最近約 3 秒的音量。整條用一條線畫，很省電腦資源（不會搶走處理聲音的時間）。"""

    def __init__(self, parent, color, w=210, h=34):
        super().__init__(parent, width=w, height=h, bg=C_DEEP, highlightthickness=0)
        self.w, self.h, self.color = w, h, color
        self.n = w // 3
        self.hist = collections.deque([0.0] * self.n, maxlen=self.n)
        mid = h / 2
        self.base = self.create_line(0, mid, w, mid, fill=C_LINE)
        self.line = self.create_line(*self._points(), fill=color, width=2)

    def _points(self):
        mid = self.h / 2
        pts = []
        for i, v in enumerate(self.hist):
            a = max(0.5, v ** 0.5 * (mid - 2))
            x = i * 3 + 1
            pts += [x, mid - a, x, mid + a, x + 1.5, mid]
        return pts

    def push(self, level):
        self.hist.append(min(1.0, max(0.0, level)))
        self.coords(self.line, *self._points())


class TakeBox(ttk.Combobox):
    """暫存的錄音：一個下拉選單（以前是一大塊清單）。用起來跟清單一樣：insert／delete／curselection／selection_set…"""

    def __init__(self, parent, empty, **kw):
        super().__init__(parent, state="readonly", **kw)
        self.empty, self.items = empty, []
        self.set(empty)

    def _sync(self, i):
        self["values"] = self.items
        if i is None or not (0 <= i < len(self.items)):
            self.set("" if self.items else self.empty)
        else:
            self.current(i)

    def curselection(self):
        i = self.current() if self.items else -1
        return (i,) if i >= 0 else ()

    def size(self):
        return len(self.items)

    def insert(self, index, text):
        sel = self.curselection()
        self.items.append(text)
        self._sync(sel[0] if sel else None)

    def delete(self, first, last=None):
        self.items = []
        self._sync(None)

    def selection_clear(self, first=None, last=None):
        self._sync(None)

    def selection_set(self, i):
        self._sync(int(i))

    def see(self, i):
        pass


class Tip:
    """滑鼠移上去才出現的小說明（取代一直顯示的灰色說明文字，版面比較乾淨）。"""

    def __init__(self, widget, text=""):
        self.widget, self.text, self.tw = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def cget(self, key):
        return self.text if key == "text" else ""

    def config(self, text=None, **kw):
        if text is not None:
            self.text = text
    configure = config

    def show(self, e=None):
        if self.tw is not None or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 8
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            tw = tk.Toplevel(self.widget)
            tw.wm_overrideredirect(True)
            try:
                tw.attributes("-topmost", True)
            except Exception:
                pass
            tk.Label(tw, text=self.text, bg="#101215", fg=C_TXT, font=(FONT, 9), justify="left", wraplength=320,
                     padx=8, pady=4, highlightthickness=1, highlightbackground=C_LINE).pack()
            tw.geometry("+%d+%d" % (x, y))
            self.tw = tw
        except Exception:
            self.tw = None

    def hide(self, e=None):
        if self.tw is not None:
            try:
                self.tw.destroy()
            except Exception:
                pass
            self.tw = None


class App:
    def __init__(self, root):
        self.root = root
        root.title("PAPA 調音台")
        root.configure(bg=C_BG)
        self.eng = engine.Engine()
        self.settings = self.load_settings()
        self.vars = {}
        self.in_map, self.out_map = {}, {}
        self._save_job = None
        self._play_which = None
        self._play_take = None
        self._replay_job = None
        self.active_preset = None
        self._init_vars()
        self._build()
        self.refresh_devices()
        self.apply()
        self.setup_hotkeys()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tick()
        self._update_info = None
        self._mon_warned = False
        if self._mon_migrated:
            self.msg.config(text="🎧 新版：唱歌當下、回放、存檔三個一樣大聲了。耳機先調回 100%；想全部一起大聲就拉「🔊 總音量」，只是耳機太小聲請調 Windows 音量或耳機旋鈕。",
                            fg=C_YELLOW)
        self.root.after(4000, lambda: self.check_update(silent=True))   # 打開後自動看一次有沒有新版
        self.root.after(1500, clean_take_tmp)          # 以前沒正常關掉留下的暫存錄音，清掉

    # ------------------------------------------------------------ 設定
    def load_settings(self):
        # 設定檔壞掉（例如存到一半電腦當掉）就用上一份好的備份，不會整個變回新手設定
        p = os.path.join(data_dir(), "settings.json")
        for f in (p, p + ".bak"):
            try:
                with open(f, encoding="utf8") as fh:
                    d = json.load(fh)
                if isinstance(d, dict) and d:
                    return d
            except Exception:
                pass
        return {}

    def save_settings(self):
        self._save_job = None
        s = {k: v.get() for k, v in self.vars.items()}
        p = os.path.join(data_dir(), "settings.json")
        try:
            # 先寫到暫存檔、寫完整了才換上去（存到一半當機也不會把設定弄壞）；換之前把上一份留成備份
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf8") as f:
                json.dump(s, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(p):
                try:
                    os.replace(p, p + ".bak")
                except OSError:
                    pass
            os.replace(tmp, p)
        except Exception:
            log_error(traceback.format_exc())

    def schedule_save(self):
        if self._save_job is None:
            self._save_job = self.root.after(800, self.save_settings)

    def var(self, name, default, kind=tk.StringVar, remember=True):
        val = self.settings.get(name, default) if remember else default
        try:
            v = kind(value=val)
            v.get()
        except Exception:
            v = kind(value=default)
        self.vars[name] = v
        return v

    def _init_vars(self):
        D = tk.DoubleVar
        self.dev_in, self.dev_mon = self.var("dev_in", ""), self.var("dev_mon", "")
        self.dev_out, self.dev_bgm = self.var("dev_out", ""), self.var("dev_bgm", NONE)
        self.g_in, self.g_mon = self.var("g_in", 100, D), self.var("g_mon", 100, D)
        # 第 38 版起：耳機聽到的人聲／伴奏比例＝直播（錄音）的比例（以前耳機音量只放大人聲）。
        # 舊設定的耳機音量會讓人聲突然大很多，所以換版時先調回 100%。
        # 第 44 版起：直播、錄音、耳機三個永遠一樣大。要一起變大聲用「總音量」；耳機只能調小（最多 100%）。
        self.g_master = self.var("g_master", 100, D)
        self.g_monlat = self.var("g_monlat", 50, D)      # 耳機延遲：0＝最低延遲～100＝最穩（只在麥克風、耳機不同聲卡時有用）
        self.g_monbgm = self.var("g_monbgm", 100, D)    # 只有耳機裡的伴奏（抓節拍用），直播和錄音不變
        self.g_monrv = self.var("g_monrv", 100, D)
        self.oc_visible_var = self.var("oneclick_visible", "")          # 一鍵區要顯示哪些按鈕
        self.oc_custom_var = self.var("oneclick_custom", "")            # 自己調好、取名字存起來的一鍵
        self.oc_seen = self.var("oneclick_seen", "")                    # 看過「更多」裡的新風格了沒（沒看過＝按鈕亮黃色提醒）
        self.g_rvall = self.var("g_rvall", 100, D)          # 整體混響：A／B／C 一起按比例放大縮小（100%＝原樣）
        self.mini_pin = self.var("mini_pin", 1, tk.IntVar)   # 縮小版置頂（永遠在最上面）
        self.mini_geo = self.var("mini_geo", "")             # 縮小版上次的位置
        self.mini_scale = self.var("mini_scale", 1.15, tk.DoubleVar)  # 縮小版放大幾倍（拉邊邊等比例放大縮小）
        if not self.var("mini_bigger_v1", 0, tk.IntVar).get():          # 第 76 版：縮小版預設大一點點
            if abs(float(self.mini_scale.get()) - 1.0) < 1e-6:
                self.mini_scale.set(1.15)
            self.vars["mini_bigger_v1"].set(1)
        self.mini_oc_var = self.var("mini_oneclick", "")     # 縮小版自己的 5 個一鍵      # 只有耳機裡的混響（混響會拖拍，可以自己聽小一點），直播和錄音不變
        self.mon_mix_v3 = self.var("mon_mix_v3", 0, tk.IntVar)
        self._mon_migrated = False
        if not self.mon_mix_v3.get():
            if float(self.g_mon.get()) > 100:
                self.g_mon.set(100)
                self._mon_migrated = True
            self.mon_mix_v3.set(1)
        self.g_out, self.g_bgm = self.var("g_out", 100, D), self.var("g_bgm", 80, D)
        self.bgm_on = self.var("bgm_on", 1, tk.IntVar)
        self.vocal_cut = self.var("vocal_cut", 0, tk.IntVar)   # 🎤 去人聲：伴奏裡有原唱時一鍵消掉
        self.vc_amt = self.var("vc_amt", 100, D)                # 去人聲強度
        self.vc_pan = self.var("vc_pan", 0, D)                  # 原唱位置：-100 左～0 中間～+100 右
        self.in_excl = self.var("in_excl", 0, tk.IntVar)       # 🎤 麥克風獨佔（再少一點延遲；其他程式不能直接用這支麥克風）
        # 專屬模式：開機自動開「變聲」並防誤關（怕怕專用）。舊版使用者（已有設定檔）自動沿用專屬模式。
        self.personal = self.var("personal", 1 if (self.settings and "personal" not in self.settings) else 0, tk.IntVar)
        self.card = self.var("card_general", 0, tk.IntVar, remember=not self.personal.get())
        if self.personal.get():
            self.card.set(1)
        self.ultra = self.var("ultra_v2", 0, tk.IntVar)
        self.alpha = self.var("alpha", 97, D)       # 視窗透明度（微透明）
        self.listen = self.var("listen", 0, tk.IntVar, remember=False)   # 試聽：0 原本／1 直播 App／2 手機外放
        self.block_now = 128 if NATIVE else 256
        self._ur_hist = []
        self.bgm_trim = self.var("bgm_trim", 0, D)
        # 混響 A／B／C：全部效果共用（切換效果不會改變）
        self.rv = []
        old_v = self.settings.get("verb") if ("rv1_type" not in self.settings) else None
        for i in range(3):
            t0 = "經典" if i == 0 else "關"
            d = self.reverb_type_defaults("經典" if i == 0 else ("大廳" if i == 1 else "人聲板"))
            mix0 = 15 if i == 0 else 30
            if i == 0 and old_v is not None:        # 舊版的單一混響 → 第 1 層「經典」，聲音一樣
                mix0 = float(old_v)
                d["size"] = ((0.80 + 0.13 * mix0 / 100) - 0.75) / 0.22 * 100
            elif i == 0:
                d["size"] = ((0.80 + 0.13 * 0.15) - 0.75) / 0.22 * 100
            r = {"type": self.var("rv%d_type" % (i + 1), t0)}
            if r["type"].get() not in ["關"] + REVERB_NAMES:
                r["type"].set(t0)
            r["mix"] = self.var("rv%d_mix" % (i + 1), mix0, D)
            for k in ("size", "bright", "pre", "width", "lowcut"):
                r[k] = self.var("rv%d_%s" % (i + 1, k), d[k], D)
            self.rv.append(r)
        self.no_echo_v1 = self.var("no_echo_v1", 0, tk.IntVar)
        if not self.no_echo_v1.get():           # 第 98 版：說唱、御姐說唱的回音拿掉了
            self._drop_old_echo()
            self.no_echo_v1.set(1)
        self.reverb_names = list(REVERB_NAMES)
        self.polish = {k: self.var("pol_" + k, 0, D) for k in POLISH}
        self.tone = self.var("tone", "原本", tk.StringVar)     # 音色（一鍵用；無效果時不作用）
        if self.tone.get() not in TONE_NAMES:
            self.tone.set("原本")
        self.gold = {k: self.var("gold_" + k, 0, D) for k in GOLD_KEYS}      # 黃金 EQ：跟人聲質感一樣分兩組（無效果自己一組），存在 polish_sets
        self.gold_on = self.var("gold_on", 0, tk.IntVar)
        self.gold_off = self.var("gold_off", 0, tk.IntVar)                   # 1＝自己按關的（效果那組）：一鍵只換數值，不會再打開
        self.deess = self.var("deess", 40, D)
        self.gate = self.var("gate", 0, D)
        self.gate_lock = self.var("gate_lock", False, tk.BooleanVar)   # 🔒 降噪鎖住：一鍵、復原、場景都不會改到降噪
        # 🔒 可以鎖住的旋鈕（鎖住＝每次打開調音台都一樣，一鍵／效果切換／復原／場景都不會改到，直到按「鎖」解開）
        self.lock_on = {"gate": self.gate_lock,
                        "deess": self.var("deess_lock", False, tk.BooleanVar),
                        "duck": self.var("duck_lock", False, tk.BooleanVar)}
        self.lock_val = {k: self.var(k + "_lock_v", -1.0, tk.DoubleVar) for k in self.lock_on}
        self.lock_scales = {}
        self.dehum = self.var("dehum", 1, tk.IntVar)   # 去電流聲（60 Hz 嗡聲），預設開          # 降噪：所有效果（包括無效果）共用，預設 0＝不處理
        # 人聲質感分兩組：「無效果」自己一組；其他效果共用一組。切換時各自記住。
        self.polish_sets_var = self.var("polish_sets", "")
        cur = self._polish_now()
        try:
            ps = json.loads(self.polish_sets_var.get() or "{}")
        except Exception:
            ps = {}
        self.polish_sets = {g: dict(cur, **{k: float(v) for k, v in ps.get(g, {}).items() if k in cur}) for g in ("dry", "fx")}
        # 第 47 版：無效果＝乾淨的聲音。以前無效果那組是從當時的設定（常常是 CD 質感）複製來的，聽起來跟有效果差不多，
        # 所以換版時把無效果那組人聲質感歸零一次（去齒音維持 40%）。
        self.dry_clean_v1 = self.var("dry_clean_v1", 0, tk.IntVar)
        if not self.dry_clean_v1.get():
            self.polish_sets["dry"].update(DRY_POLISH)
            self.dry_clean_v1.set(1)
        # 第 58 版：無效果「啥都不要有」→ 無效果那組的去齒音也歸零一次
        self.dry_clean_v2 = self.var("dry_clean_v2", 0, tk.IntVar)
        if not self.dry_clean_v2.get():
            self.polish_sets["dry"]["deess"] = 0.0
            self.dry_clean_v2.set(1)
        self._polish_group = None       # None＝下次 apply 直接載入目前那組
        self.g_dry = self.var("g_dry", 0, D, remember=False)   # 耳機混原聲：已不需要（變聲延遲很低），固定 0
        self.tune_lv = tk.DoubleVar(value=0)       # 主畫面「修音」滑桿：0＝關、1～8＝TUNE_LIST 第幾個（由目前的效果決定，不用存）
        self.tune_ref = tk.StringVar(value="")     # 細調裡的參考清單現在選到哪個
        self._fx_auto = False                      # 目前的效果是一鍵帶進來的（不是自己按的）→ 下一個一鍵可以換掉它
        self._fx_auto_t = -99.0                    # 上次一鍵換效果的時間
        self.el_style = self.var("el_style3", "電音")
        if self.el_style.get() not in EL_STYLES:
            self.el_style.set("電音")
        self._style_applied = self.el_style.get()
        # 效果的即時參數（由效果按鈕＋細調決定）
        self.fxv = {}
        for k, v in NEUTRAL.items():
            var = self.var(k, v, tk.StringVar if k == "mode" else D, remember=False)
            self.fxv[k] = var
            setattr(self, k, var)
        # 每個效果的細調（只存和預設不同的），會記住
        self.fx_tweaks_var = self.var("fx_tweaks", "{}")
        try:
            self.fx_tweaks = json.loads(self.fx_tweaks_var.get()) or {}
        except Exception:
            self.fx_tweaks = {}
        # 第 77 版：自然修音力度加強 → 以前自己轉過的「修正強度／容許誤差／修正速度／Humanize」回到新預設一次
        self.sing_strong_v1 = self.var("sing_strong_v1", 0, tk.IntVar)
        if not self.sing_strong_v1.get():
            for k in ("strength", "tol", "retune", "humanize"):
                self.fx_tweaks.get("sing", {}).pop(k, None)
            self.sing_strong_v1.set(1)
            self.fx_tweaks_var.set(json.dumps(self.fx_tweaks, ensure_ascii=False))
        # 我的設定（自己取名字的存檔）
        self.scenes_var = self.var("scenes", "{}")
        try:
            self.scenes = json.loads(self.scenes_var.get()) or {}
        except Exception:
            self.scenes = {}
        self.current_scene = None
        self.preset_names = PRESET_NAMES
        self.gold_add, self.gold_cut = GOLD_ADD, GOLD_CUT
        self.tune_refs = list(TUNE_REF)
        self.param_spec = PARAM_SPEC

    # ------------------------------------------------------------ 介面
    def label(self, parent, text, size=10, color=C_TXT, bold=False, **kw):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=(FONT, size, "bold" if bold else "normal"), **kw)

    def button(self, parent, text, cmd, color=C_BTN, fg=C_TXT, size=11, **kw):
        b = tk.Button(parent, text=text, command=cmd, bg=color, fg=fg, activebackground=color, activeforeground=fg,
                      relief="flat", font=(FONT, size, "bold"), cursor="hand2", bd=0, padx=10, pady=6,
                      highlightthickness=1, highlightbackground=C_LINE, highlightcolor=C_LINE, **kw)
        return b

    def _build(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        # ---- 深色主題（分頁、拉桿、下拉選單、捲軸都改成石墨灰）
        st.configure(".", background=C_BG, foreground=C_TXT, bordercolor=C_LINE, lightcolor=C_CARD, darkcolor=C_DEEP,
                     troughcolor=C_DEEP, focuscolor=C_ACCENT, font=(FONT, 9))
        st.configure("TNotebook", background=C_DEEP, borderwidth=0, tabmargins=(6, 3, 6, 0))
        st.configure("TNotebook.Tab", background=C_CARD, foreground=C_SUB, padding=(10, 1), font=(FONT, 9, "bold"),
                     bordercolor=C_LINE, lightcolor=C_CARD)
        st.map("TNotebook.Tab", background=[("selected", C_BG)], foreground=[("selected", C_ACCENT)],
               lightcolor=[("selected", C_ACCENT)])
        for orient in ("Horizontal", "Vertical"):
            st.configure(orient + ".TScale", background="#5d646d", troughcolor=C_DEEP, bordercolor="#101215",
                         lightcolor="#7b838d", darkcolor="#3d434a", sliderthickness=12)
            st.map(orient + ".TScale", background=[("active", "#8a939d")])
        st.configure("TCombobox", fieldbackground=C_DEEP, background=C_BTN, foreground=C_TXT, arrowcolor=C_TXT,
                     bordercolor=C_LINE, lightcolor=C_LINE, darkcolor=C_LINE, selectbackground=C_DEEP, selectforeground=C_TXT)
        st.map("TCombobox", fieldbackground=[("readonly", C_DEEP), ("disabled", C_CARD)],
               foreground=[("disabled", "#5d646d")], background=[("active", "#454b53")])
        st.configure("Dev.TCombobox", postoffset=(0, 0, 190, 0))      # 裝置選單：框框短，打開的清單夠寬，看得到完整名字
        self.root.option_add("*TCombobox*Listbox.background", C_CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", C_TXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", C_ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 9))
        st.configure("Vertical.TScrollbar", background=C_BTN, troughcolor=C_DEEP, arrowcolor=C_SUB, bordercolor=C_DEEP,
                     lightcolor=C_BTN, darkcolor=C_BTN)
        # 微透明（進階設定可以調）
        try:
            self.root.attributes("-alpha", max(0.7, min(1.0, float(self.alpha.get()) / 100)))
        except Exception:
            pass
        # ---- 最上面：我的設定（自己取名字的存檔，一鍵切換）
        self.scene_bar = tk.Frame(self.root, bg=C_DEEP, padx=10, pady=6)      # 有存「我的設定」才出現
        # ---- 兩頁：簡單／混音台
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True)
        page1 = tk.Frame(self.nb, bg=C_BG)
        self.nb.add(page1, text="🏠 簡單")
        # 整個畫面可以用滑鼠滾輪上下捲動（螢幕比較矮時也看得到全部）
        outer = tk.Frame(page1, bg=C_BG)
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, bg=C_BG, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        sb_on = [False]

        def _sb_set(lo, hi):                    # 全部看得到就不顯示捲軸（少佔一條寬度）
            need = float(lo) > 0.0 or float(hi) < 1.0
            if need != sb_on[0]:
                sb_on[0] = need
                if need:
                    sb.pack(side="right", fill="y", before=canvas)
                else:
                    sb.pack_forget()
            sb.set(lo, hi)
        canvas.configure(yscrollcommand=_sb_set)
        canvas.pack(side="left", fill="both", expand=True)
        wrap = tk.Frame(canvas, bg=C_BG, padx=6, pady=4)
        win = canvas.create_window((0, 0), window=wrap, anchor="nw")
        wrap.bind("<Configure>", lambda e: (canvas.configure(scrollregion=canvas.bbox("all")), self._fit_soon()))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        def _page_wheel(e):
            # 只有滑鼠在第一頁時才捲動頁面
            if str(e.widget).startswith(str(wrap)) or e.widget in (canvas, wrap):
                canvas.yview_scroll(int(-e.delta / 120), "units")
        self.root.bind_all("<MouseWheel>", _page_wheel)

        def _no_wheel_change(e):
            # 滾輪經過下拉選單／推桿：只捲動頁面，絕對不改選項（以前會不小心換掉麥克風、伴奏裝置，聲音就斷掉）
            _page_wheel(e)
            return "break"
        for cls in ("TCombobox", "TScale", "Scale"):
            self.root.bind_class(cls, "<MouseWheel>", _no_wheel_change)
        try:
            self.root.tk.eval(SCALE_DRAG)      # 抓拉桿不會先跳一下（全部的拉桿，縮小版也是）
        except tk.TclError:
            pass
        self.canvas = canvas
        self.wrap = wrap
        # 視窗大小：剛好包住內容（_fit_window）；怕怕自己拉過大小就照她的
        self._fit_job, self._fit_set, self._user_size = None, None, None
        self.root.bind("<Configure>", self._on_root_size, add="+")

        # ---- 頂部：開始＋變聲＋（電音／修音時）唱的音→送出去的音＋縮小＋檢查更新
        top = tk.Frame(wrap, bg=C_BG)
        top.pack(fill="x")
        self.btn_start = self.button(top, "▶ 開始", self.toggle, color=C_ACCENT, fg="white", size=9, width=6)
        self.btn_start.config(pady=2, padx=4)
        self.btn_start.pack(side="left", fill="y")
        self.btn_card = self.button(top, "", self.toggle_card, size=9)
        self.btn_card.config(pady=2, padx=7)
        self.btn_card.pack(side="left", padx=4, fill="y")
        self.mini = MiniWindow(self)
        self.btn_update = self.button(top, "⬆ 檢查更新", self.check_update, size=8)
        self.btn_update.config(pady=1, padx=5)
        self.btn_update.pack(side="right", fill="y", padx=(3, 0))
        self.btn_mini = self.button(top, "⤡ 縮小", self.mini.show, size=8)
        self.btn_mini.config(pady=1, padx=5)
        self.btn_mini.pack(side="right", fill="y")
        self.pitch_box = sp = tk.Frame(top, bg=C_DEEP, padx=6, highlightthickness=1, highlightbackground=C_LINE)
        r1 = tk.Frame(sp, bg=C_DEEP)
        r1.pack(anchor="w", expand=True)
        self.label(r1, "唱", 8, C_SUB).pack(side="left")
        self.st_in = self.label(r1, "—", 9, C_CYAN, True, width=4, anchor="w")
        self.st_in.pack(side="left")
        self.label(r1, "→ 送", 8, C_SUB).pack(side="left")
        self.st_out = self.label(r1, "—", 9, C_PINK, True, width=4, anchor="w")
        self.st_out.pack(side="left")
        self.st_diff = self.label(r1, "", 8, C_SUB, anchor="w", width=9)
        self.st_diff.pack(side="left", padx=(2, 0))
        self.st_key = self.label(r1, "", 8, C_SUB, anchor="w", width=8)
        self.st_key.pack(side="left")
        self._pitch_shown = None
        self.msg = self.label(wrap, "戴好耳機，按「開始」。", 8, C_SUB, anchor="w", justify="left", wraplength=FULL_W)
        self.msg.pack(fill="x", pady=(2, 2))

        def card(parent, title=None, color=C_ACCENT):
            f = tk.Frame(parent, bg=C_CARD, padx=6, pady=3)
            f.pack(fill="x", pady=(0, 4))
            hdr = tk.Frame(f, bg=C_CARD)
            if title:
                hdr.pack(fill="x")
                hdr.head = self.label(hdr, title, 8, color, True)
                hdr.head.pack(side="left")
            return f, hdr

        def small(parent, text, cmd, **kw):
            """一格小按鈕（↺、⚙、錄音那排…）。"""
            b = self.button(parent, text, cmd, size=8, **kw)
            b.config(pady=0, padx=4)
            return b

        def srow(parent, r, text, var, lo, hi, color=C_TXT, reset=None, tip=None, cmd=None, length=120):
            """一條短短的拉桿：名字＋拉桿＋數字（＋↺）。拉桿固定短，視窗才能小。"""
            lb = self.label(parent, text, 8, color, True, anchor="w")
            lb.grid(row=r, column=0, sticky="w")
            sc = ttk.Scale(parent, from_=lo, to=hi, variable=var, orient="horizontal", length=length,
                           command=cmd or (lambda v: self.apply_live()))
            sc.grid(row=r, column=1, padx=(6, 4))
            vl = self.label(parent, "", 8, C_SUB, width=5, anchor="w")
            vl.grid(row=r, column=2, sticky="w")
            var._fmt = (vl, "{:.0f}%")
            if reset is not None:
                small(parent, "↺", reset).grid(row=r, column=3, padx=(2, 0), pady=1)
            if tip:
                Tip(lb, tip)
            return sc

        # ---- 左右兩欄：左＝聲音管道、音量；右＝效果、一鍵、混響。下面兩條橫的：人聲質感、錄音
        self.cols = cols = tk.Frame(wrap, bg=C_BG)
        cols.pack(fill="x")
        left = tk.Frame(cols, bg=C_BG)
        left.grid(row=0, column=0, sticky="nsew")
        right = tk.Frame(cols, bg=C_BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        cols.columnconfigure(0, weight=1)
        cols.columnconfigure(1, weight=1)

        # ---- 聲音管道（最上面）：每一條是哪個裝置＋音量＋跳動波形，一眼就知道哪條線接哪裡
        pipe, _ = card(left)
        self.pipe_card = pipe
        box = tk.Frame(pipe, bg=C_CARD)
        box.pack(fill="x")
        box.columnconfigure(1, weight=1)
        self.cb_in = self._row(box, 0, "🎙 麥克風", self.dev_in, self.g_in, 200, C_CYAN, "inp", "你唱的聲音從哪裡進來")
        self.cb_mon = self._row(box, 1, "🎧 耳機", self.dev_mon, self.g_mon, 100, C_GREEN, "mon", "你自己聽的")   # 只能調小：聽到的＝錄到的
        self.cb_out = self._row(box, 2, "📡 直播", self.dev_out, self.g_out, 150, C_PINK, "out", "送去直播 App 的（虛擬線）")
        self.cb_bgm = self._row(box, 3, "🎵 伴奏", self.dev_bgm, self.g_bgm, 150, C_YELLOW, "bgm", "電腦放的歌")
        # 耳機延遲＋麥克風獨佔：只在麥克風、耳機不同聲卡時有用（同一張卡是一條線在跑，用不到就不顯示）
        self.lat_hold = tk.Frame(pipe, bg=C_CARD)
        self.lat_hold.pack(fill="x")
        self.lat_row = lr = tk.Frame(self.lat_hold, bg=C_CARD)
        lr.grid(row=0, column=0, sticky="w", pady=(2, 0))
        lb = self.label(lr, "⏱ 耳機延遲", 8, C_GREEN, True)
        lb.pack(side="left")
        Tip(lb, "往左＝延遲最低，往右＝最穩（有啵聲就往右一點）")
        self.label(lr, "快", 8, C_SUB).pack(side="left", padx=(4, 0))
        ttk.Scale(lr, from_=0, to=100, variable=self.g_monlat, orient="horizontal", length=64,
                  command=lambda v: self.apply_live()).pack(side="left", padx=2)
        self.label(lr, "穩", 8, C_SUB).pack(side="left")
        small(lr, "↺", lambda: (self.g_monlat.set(50), self.apply())).pack(side="left", padx=(3, 0))
        self.cb_excl = tk.Checkbutton(lr, text="🎤 麥克風獨佔", variable=self.in_excl, command=self.on_in_excl,
                                      bg=C_CARD, fg=C_TXT, selectcolor=C_DEEP, activebackground=C_CARD, activeforeground=C_TXT,
                                      font=(FONT, 8, "bold"), bd=0, padx=0, pady=0, highlightthickness=0)
        self.cb_excl.pack(side="left", padx=(8, 0))
        Tip(self.cb_excl, "麥克風只給調音台用，延遲再少一點；直播 App 走虛擬線、耳機聽別的聲音都不受影響")
        self._lat_shown = None
        # 獨佔被 Windows 關掉時：一鍵請 PAPA 幫忙打開（平常不出現）
        self.excl_hold = tk.Frame(pipe, bg=C_CARD)
        self.excl_hold.pack(fill="x")
        self.excl_fix_row = fr = tk.Frame(self.excl_hold, bg=C_DEEP, padx=6, pady=2)
        self.lbl_excl_fix = self.label(fr, "", 8, C_YELLOW, True, anchor="w", justify="left", wraplength=LEFT_W - 90)
        self.lbl_excl_fix.pack(side="left", fill="x", expand=True)
        self.btn_excl_fix = self.button(fr, "🔓 幫我打開", self.fix_exclusive, color=C_ACCENT, fg="white", size=8)
        self.btn_excl_fix.config(pady=1, padx=6)
        self.btn_excl_fix.pack(side="right", padx=(4, 0))
        self._excl_fix_shown = False
        self._excl_asked, self._excl_tried = set(), set()     # 問過／幫忙改過的裝置（這次開著 PAPA 不重複）
        self._excl_busy = self._excl_fixed = False
        self.lbl_monlat = self.label(pipe, "", 8, C_YELLOW, True, anchor="w", justify="left", wraplength=LEFT_W)
        self.lbl_monlat.pack(fill="x")
        self.monlat_tip = Tip(self.lbl_monlat, "")            # Windows 給的詳細模式：滑鼠移上去看（「進階設定」裡也有）
        # 耳機可以更快、而且她自己就能改的時候才出現一句（例如把格式改成 48000 Hz）
        self.lbl_devhint = self.label(pipe, "", 8, C_SUB, anchor="w", justify="left", wraplength=LEFT_W)

        # ---- 音量：伴奏／去人聲＋試聽＋總音量、耳機伴奏、耳機混響
        snd, _ = card(left)
        br = tk.Frame(snd, bg=C_CARD)
        br.pack(fill="x", pady=(1, 2))
        self.btn_bgm = small(br, "", self.toggle_bgm)
        self.btn_bgm.pack(side="left")
        self.btn_vcut = small(br, "", self.toggle_vocal_cut)
        self.btn_vcut.pack(side="left", padx=(3, 0))
        # 試聽：用耳機聽聽看觀眾那邊的樣子（只改耳機，直播不受影響；說明滑鼠移上去才顯示）
        self.listen_btns = []
        for m, txt, tip in ((2, "外放", "手機外放：觀眾用手機喇叭聽起來的樣子"), (1, "直播", "直播 App 聽到的（單聲道）"), (0, "原本", "耳機原本的聲音")):
            b = small(br, txt, lambda mm=m: self.set_listen(mm))
            b.pack(side="right", padx=(1, 0))
            Tip(b, tip + "\n只改你耳機聽到的，直播不受影響")
            self.listen_btns.insert(0, b)
        lb = self.label(br, "👂 試聽", 8, C_TXT, True)
        lb.pack(side="right", padx=(0, 2))
        self.listen_hint = Tip(lb, "只改你耳機聽到的，直播不受影響")
        mixg = tk.Frame(snd, bg=C_CARD)
        mixg.pack(fill="x")
        srow(mixg, 0, "🔊 總音量", self.g_master, 50, 300, C_YELLOW, reset=lambda: (self.g_master.set(100), self.apply()),
             tip="當下、回放、存檔一起變", length=136)
        srow(mixg, 1, "🎧 耳機伴奏", self.g_monbgm, 50, 300, C_GREEN, reset=lambda: (self.g_monbgm.set(100), self.apply()),
             tip="只改你自己耳機裡的伴奏大小（抓節拍用），直播和錄音不變", length=136)
        srow(mixg, 2, "🎧 耳機混響", self.g_monrv, 0, 100, C_GREEN, reset=lambda: (self.g_monrv.set(100), self.apply()),
             tip="只改你自己耳機裡的混響（不被混響拖拍），直播和錄音不變", length=136)
        # 🎤 去人聲細調：只在「去人聲」打開時出現
        self.vcut_row = vr = tk.Frame(snd, bg=C_DEEP, padx=4, pady=2)
        self._vcut_shown = None
        v1 = tk.Frame(vr, bg=C_DEEP)
        v1.pack(fill="x")
        self.label(v1, "強度", 8, C_YELLOW, True).pack(side="left")
        ttk.Scale(v1, from_=0, to=100, variable=self.vc_amt, orient="horizontal", length=60,
                  command=lambda v: self.apply_live()).pack(side="left", padx=(3, 1))
        vl = self.label(v1, "", 8, C_SUB, width=5)
        vl.pack(side="left")
        self.vc_amt._fmt = (vl, "{:.0f}%")
        self.label(v1, "原唱 左", 8, C_SUB).pack(side="left")
        ttk.Scale(v1, from_=-100, to=100, variable=self.vc_pan, orient="horizontal", length=54,
                  command=lambda v: self.apply_live()).pack(side="left", padx=2)
        self.label(v1, "右", 8, C_SUB).pack(side="left")
        small(v1, "置中", lambda: (self.vc_pan.set(0), self.apply())).pack(side="left", padx=(3, 0))
        small(v1, "🎯自動", self.auto_vocal_pos).pack(side="left", padx=(2, 0))
        self.lbl_vpos = self.label(vr, "", 8, C_SUB, anchor="w", justify="left", wraplength=LEFT_W - 10)
        self.lbl_vpos.pack(fill="x")

        # ---- 效果（右欄最上面）
        fxc, fxh = card(right, "效果")
        self.tune_lbl = self.label(fxh, "", 8, C_SUB, width=6, anchor="w")
        self.tune_lbl.pack(side="right")
        self.tune_scale = ttk.Scale(fxh, from_=0, to=len(TUNE_LIST), variable=self.tune_lv, orient="horizontal", length=92, command=self.on_tune)
        self.tune_scale.pack(side="right", padx=(4, 4))
        self.tune_name = self.label(fxh, "修音", 8, C_SUB)
        self.tune_name.pack(side="right")
        self.tune_tip = Tip(self.tune_scale, "")
        self.now_label = self.label(fxh, "", 1, C_CARD)   # 保留給測試用（不顯示）
        g = tk.Frame(fxc, bg=C_CARD)
        g.pack(fill="x", pady=(2, 0))
        self.preset_btns = {}
        self.preset_hk = {}
        cells = [("✋ 無效果", self.clear_fx, "0", None)] + [(txt, (lambda k=key: self.preset(k)), HOTKEYS[key], key)
                                                          for key, txt in PRESET_NAMES.items()]
        for n, (txt, cmd, hk, key) in enumerate(cells):
            b = self.button(g, txt.split(" ", 1)[-1], cmd, size=8)       # 只留字，按鈕才小
            b.config(pady=0, padx=1)
            b.grid(row=n // 4, column=n % 4, sticky="ew", padx=1, pady=1)
            tip = Tip(b, ("只有變聲，沒有混響、沒有修音" if key is None else FX_TIPS[key]) + "\n快捷鍵 Ctrl+Alt+" + hk)     # 滑鼠移上去才顯示（不佔版面）
            if key is None:
                self.btn_none, self.none_hk = b, tip
            else:
                self.preset_btns[key] = b
                self.preset_hk[key] = tip
        tb = self.button(g, "🎛 細調", lambda: self.open_mixer("fx"), color="#2c4a63", size=8)
        tb.config(pady=0, padx=1)
        tb.grid(row=1, column=3, sticky="ew", padx=1, pady=1)
        for c in range(4):
            g.columnconfigure(c, weight=1, uniform="fx")

        # ---- 一鍵：按一下整組換好（混響＋音色＋修音＋黃金 EQ，一排 5 個）
        occ, och = card(right, "⚡ 一鍵", C_YELLOW)
        self.btn_style_undo = tk.Button(och, text="↶ 復原", command=self.undo_style, bg=C_BTN, fg=C_TXT, activebackground=C_BTN,
                                        relief="flat", font=(FONT, 8), cursor="hand2", bd=0, padx=4, pady=0, state="disabled",
                                        highlightthickness=0)
        self.btn_style_undo.pack(side="right")
        self.btn_style_more = tk.Button(och, text="更多 ▾", command=self.style_more_menu, bg=C_BTN, fg=C_TXT, activebackground=C_BTN,
                                        relief="flat", font=(FONT, 8), cursor="hand2", bd=0, padx=4, pady=0, highlightthickness=0)
        self.btn_style_more.pack(side="right", padx=(0, 3))
        self._mark_new_styles()
        self.oc_note = self.label(och, "混響+音色+修音+EQ", 7, C_SUB)      # 一鍵包含什麼，直接寫出來（再長視窗會變寬）
        Tip(self.oc_note, "一鍵＝混響 A／B／C＋音色（人聲質感）＋修音＋黃金 EQ，按一下整組換好。無效果是自己的一組，一鍵不會動到")
        self.oc_note.pack(side="left", padx=(4, 0))
        self.style_grid = tk.Frame(occ, bg=C_CARD)
        self.style_grid.pack(fill="x", pady=(2, 0))
        self.style_btns = {}
        self._style_stack = []
        self._style_now = None
        self._build_style_grid()

        # ---- 混響：整體＋A／B／C。和效果完全分開，切換效果不會改變，按效果也不會自己加混響
        rvc, _ = card(right)
        rg = tk.Frame(rvc, bg=C_CARD)
        rg.pack(fill="x")
        rg.columnconfigure(1, weight=1)
        self.rv_widgets = []
        lb = self.label(rg, "🌫 整體混響", 8, C_ACCENT, True)
        lb.grid(row=0, column=0, columnspan=2, sticky="w")
        self.fx_note = Tip(lb, "")              # 混響和人聲質感怎麼共用：滑鼠移上去才顯示
        sc = ttk.Scale(rg, from_=0, to=200, variable=self.g_rvall, orient="horizontal", length=80, command=lambda _v: self.apply())
        sc.grid(row=0, column=2, padx=2)
        vl = self.label(rg, "", 8, C_SUB, width=8, anchor="w")
        vl.grid(row=0, column=3, sticky="w")
        self.g_rvall._fmt = (vl, "{:.0f}%")
        gb = small(rg, "↺", lambda: (self.g_rvall.set(100), self.apply()))
        gb.grid(row=0, column=4, pady=1, sticky="ew")
        self.rv_widgets += [sc, gb]
        for i in range(3):
            r = i + 1
            self.label(rg, "ABC"[i], 8, C_TXT, True).grid(row=r, column=0, sticky="w")
            cb = ttk.Combobox(rg, textvariable=self.rv[i]["type"], values=["關"] + REVERB_NAMES, state="readonly", width=9, font=(FONT, 8))
            cb.grid(row=r, column=1, padx=(3, 3), sticky="we")
            cb.bind("<<ComboboxSelected>>", lambda e, k=i: self.on_reverb_type(k))
            sc = ttk.Scale(rg, from_=0, to=100, variable=self.rv[i]["mix"], orient="horizontal", length=80,
                           command=lambda _v: self.apply())
            sc.grid(row=r, column=2, padx=2)
            vl = self.label(rg, "", 8, C_SUB, width=8, anchor="w")
            vl.grid(row=r, column=3, sticky="w")
            self.rv[i]["mix"]._fmt = (vl, "{:.0f}%")
            gb = small(rg, "⚙", lambda k=i: self.open_mixer("rv", k))
            gb.grid(row=r, column=4, pady=1, sticky="ew")
            self.rv_widgets += [cb, sc, gb]

        # ---- 人聲質感（一條橫的）：響度、清晰度、厚度；去齒音、降噪、避讓（多半鎖住）＋去電流聲收成一行，點一下展開
        plc, _ = card(wrap)
        pg = tk.Frame(plc, bg=C_CARD)
        pg.pack(fill="x")
        self.label(pg, "🎤 人聲質感", 8, C_ACCENT, True).pack(side="left")
        small(pg, "⚙", lambda: self.open_mixer("polish")).pack(side="right")
        self.btn_polish_reset = small(pg, "↺ 歸零", self.reset_polish)
        self.btn_polish_reset.pack(side="right", padx=(0, 3))
        for k in ("loud", "clarity", "thick"):
            self.label(pg, POLISH_NAMES[k], 8, C_SUB).pack(side="left", padx=(8, 0))
            ttk.Scale(pg, from_=0, to=100, variable=self.polish[k], orient="horizontal", length=72,
                      command=lambda _v: self.apply()).pack(side="left", padx=(3, 2))
            vl = self.label(pg, "", 8, C_SUB, width=5, anchor="w")
            vl.pack(side="left")
            self.polish[k]._fmt = (vl, "{:.0f}%")
        self.lock_open = False
        lkr = tk.Frame(plc, bg=C_CARD)
        lkr.pack(fill="x")
        gb = small(lkr, "⚙", lambda: self.open_mixer("gold"))
        gb.config(highlightthickness=0)           # 這一行跟以前一樣高（視窗不變大）
        gb.pack(side="right", padx=(1, 0))
        Tip(gb, "黃金 EQ 細調：13 個可以拉的項目")
        self.btn_gold = small(lkr, "✨ 黃金 EQ", self.gold_toggle)
        self.btn_gold.config(highlightthickness=0)
        self.btn_gold.pack(side="right")
        self.gold_tip = Tip(self.btn_gold, "")
        self.btn_locks = tk.Button(lkr, text="", command=self.toggle_locks, bg=C_CARD, fg=C_SUB, activebackground=C_CARD,
                                   activeforeground=C_TXT, relief="flat", font=(FONT, 8), cursor="hand2", bd=0, anchor="w",
                                   justify="left", padx=0, pady=0, highlightthickness=0)
        self.btn_locks.pack(side="left", fill="x", expand=True)
        self.lock_box = lk = tk.Frame(plc, bg=C_CARD)
        tips = {"deess": "把刺耳的「斯、嘶」聲壓下去", "gate": "沒出聲時把小雜音壓掉；唱歌、講話時把氣音的沙沙聲也收小，ㄘㄙ不動。覺得太乾淨就往左拉一點（0＝不處理，不增加延遲）",
                "duck": "唱歌時伴奏自動讓開一點，人聲更貼合"}
        for n, (k, var, name) in enumerate((("deess", self.deess, "去齒音"), ("gate", self.gate, "降噪"),
                                            ("duck", self.polish["duck"], "避讓"))):
            c = n * 4
            lb = self.label(lk, name, 8, C_YELLOW if k == "gate" else C_SUB, anchor="w")
            lb.grid(row=0, column=c, sticky="w", padx=(0 if n == 0 else 10, 0))
            Tip(lb, tips[k])
            sc = ttk.Scale(lk, from_=0, to=100, variable=var, orient="horizontal", length=72,
                           command=(lambda v: self.apply_live()) if k == "duck" else (lambda _v: self.apply()))
            sc.grid(row=0, column=c + 1, padx=(3, 2))
            vl = self.label(lk, "", 8, C_SUB, width=5, anchor="w")
            vl.grid(row=0, column=c + 2, sticky="w")
            var._fmt = (vl, "{:.0f}%")
            self.lock_scales[k] = sc
            self._lock_box(lk, k).grid(row=0, column=c + 3, sticky="w")
        self.gate_scale = self.lock_scales["gate"]
        self.btn_dehum = tk.Checkbutton(lk, text="🔌 去電流聲", variable=self.dehum, command=self.apply, bg=C_CARD, fg=C_TXT,
                                        selectcolor=C_DEEP, activebackground=C_CARD, activeforeground=C_TXT, font=(FONT, 8),
                                        bd=0, padx=0, pady=0, highlightthickness=0)
        self.btn_dehum.grid(row=1, column=0, columnspan=6, sticky="w")
        self._refresh_gate_lock()
        self._refresh_dry_ui()

        # ---- 錄音（一條橫的）：錄音、聽、進度條、選哪一段、存檔、刪除
        rc, _ = card(wrap)
        row = tk.Frame(rc, bg=C_CARD)
        row.pack(fill="x")
        self.btn_rec = small(row, "● 錄音", self.toggle_rec, width=8)
        self.btn_rec.pack(side="left")
        Tip(self.btn_rec, "每錄一段先暫存，想存再存")
        self.btn_play_wet = small(row, "▶ 聽", lambda: self.play("wet"), width=5)
        self.btn_play_wet.pack(side="left", padx=(3, 0))
        self.takes = []          # 暫存的錄音：每段 {name, wet, dry, voice, bgm, secs, trim}
        self._take_no = 0
        self.seek_var = tk.DoubleVar(value=0.0)
        self.seek = ttk.Scale(row, from_=0, to=1, variable=self.seek_var, orient="horizontal", length=110)
        self.seek.pack(side="left", padx=(6, 0))
        self.seek.bind("<ButtonPress-1>", lambda e: setattr(self, "_seeking", True))
        self.seek.bind("<ButtonRelease-1>", lambda e: self._seek_done())
        self.seek_lbl = self.label(row, "0:00 / 0:00", 8, C_SUB, width=11)
        self.seek_lbl.pack(side="left", padx=(3, 0))
        self._seeking = False
        small(row, "🗑 刪除", self.delete_take).pack(side="right")
        small(row, "💾 存檔", self.save_rec).pack(side="right", padx=(0, 3))
        self.take_list = TakeBox(row, "還沒錄音", width=20, font=(FONT, 8))
        self.take_list.pack(side="left", fill="x", expand=True, padx=(4, 5))
        self.take_list.bind("<<ComboboxSelected>>", lambda e: self._seek_reset())

        # ---- 進階（預設收起來）；右邊那一小段字＝錄音現在怎樣
        bot = tk.Frame(wrap, bg=C_BG)
        bot.pack(fill="x")
        self.adv_open = False
        self.btn_adv = self.button(bot, "⚙ 進階設定 ▸", self.toggle_adv, color=C_BG, fg=C_SUB, size=8)
        self.btn_adv.config(highlightthickness=0, pady=0, padx=4)
        self.btn_adv.pack(side="left", anchor="n")
        self.rec_label = self.label(bot, "", 8, C_SUB, anchor="w", justify="left", wraplength=FULL_W - 110)
        self.rec_label.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.adv = tk.Frame(wrap, bg=C_CARD, padx=8, pady=6)
        tk.Checkbutton(self.adv, text="超低延遲（有爆音就取消勾選）", variable=self.ultra, bg=C_CARD, fg=C_TXT,
                       selectcolor=C_DEEP, activebackground=C_CARD, font=(FONT, 9)).grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Checkbutton(self.adv, text="專屬模式：開機自動開「變聲」，關掉前會再確認（怕怕專用，其他歌手不用勾）",
                       variable=self.personal, command=self.on_personal, bg=C_CARD, fg=C_TXT, selectcolor=C_DEEP,
                       activebackground=C_CARD, font=(FONT, 9)).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._slider(self.adv, 2, "視窗透明度（微透明）", self.alpha, 70, 100, "{:.0f}%")
        ab = tk.Frame(self.adv, bg=C_CARD)
        ab.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.button(ab, "重新尋找裝置", lambda: self.refresh_devices(True), size=9).pack(side="left")
        self.button(ab, "❓ 伴奏怎麼接", lambda: messagebox.showinfo("伴奏怎麼接", BGM_HELP), size=9).pack(side="left", padx=(6, 0))
        # 伴奏對齊：現在會自動對齊，手動微調放這裡（設好就不用動）
        tr = tk.Frame(self.adv, bg=C_CARD)
        tr.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        lb = self.label(tr, "⏱ 伴奏對齊", 9, C_TXT, True)
        lb.pack(side="left")
        Tip(lb, "現在會自動對齊。要手動時：錄一段邊聽邊拉，人聲比伴奏慢＝往右、快＝往左")
        ttk.Scale(tr, from_=-150, to=150, variable=self.bgm_trim, orient="horizontal", length=120,
                  command=lambda v: self.on_trim()).pack(side="left", padx=(6, 2))
        vl = self.label(tr, "", 8, C_SUB, width=7)
        vl.pack(side="left")
        self.bgm_trim._fmt = (vl, "{:+.0f} ms")
        b = self.button(tr, "↺", lambda: (self.bgm_trim.set(0), self.on_trim()), size=8)
        b.config(pady=0, padx=4)
        b.pack(side="left")
        self.st_funcs = self.label(self.adv, "", 8, C_SUB, anchor="w")
        self.st_funcs.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.status = self.label(self.adv, "", 8, C_SUB, justify="left", anchor="w")
        self.status.grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.lbl_devmode = self.label(self.adv, "", 8, C_SUB, anchor="w", justify="left", wraplength=FULL_W - 20)
        self.lbl_devmode.grid(row=8, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.hint = self.label(self.adv, "快捷鍵 Ctrl+Alt+：0～5、7 效果　6 變聲　B 伴奏　R 錄音　F1～F8 我的設定（有存才有）",
                               8, C_SUB, anchor="w")
        self.hint.grid(row=7, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._refresh_dev_ui()
        # ---- 第二頁：混音台
        self.mixer = mixer.MixerPage(self.nb, self)
        self.nb.add(self.mixer, text="🎛 細調")
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab)
        self.refresh_scene_bar()

    def _row(self, box, r, name, dev_var, gain_var, gmax, color, key, tip):
        """聲音管道的一條：名字＋選哪個裝置＋音量＋跳動波形（一眼看出哪條線接哪裡、有沒有聲音）。"""
        lb = self.label(box, name, 8, C_TXT, True, anchor="w")
        lb.grid(row=r, column=0, sticky="w")
        Tip(lb, tip)
        cb = ttk.Combobox(box, textvariable=dev_var, state="readonly", width=15, font=(FONT, 8), style="Dev.TCombobox")
        cb.grid(row=r, column=1, sticky="we", padx=(4, 3), pady=1)
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        full = Tip(cb, dev_var.get())                         # 框框短：完整名字滑鼠移上去看
        dev_var.trace_add("write", lambda *a: full.config(text=dev_var.get()))
        ttk.Scale(box, from_=0, to=gmax, variable=gain_var, orient="horizontal", length=60,
                  command=lambda v: self.apply_live()).grid(row=r, column=2)
        val = self.label(box, "", 8, C_SUB, width=5)
        val.grid(row=r, column=3)
        gain_var._fmt = (val, "{:.0f}%")
        wv = Wave(box, color, w=54, h=15)
        wv.grid(row=r, column=4, padx=(1, 0))
        setattr(self, "wave_" + key, wv)
        return cb

    # ---- 收起來／展開的區塊
    @staticmethod
    def _hw(name):
        s = name or ""
        a, b = s.rfind("("), s.rfind(")")
        return s[a + 1:b].strip() if a != -1 and b > a else ""

    def _same_card(self):
        """麥克風和耳機是不是同一張聲卡：同一張卡時調音台用一條線在跑，耳機延遲拉桿和獨佔都用不到。"""
        e = getattr(self, "eng", None)
        if e is not None and getattr(e, "running", False) and hasattr(e, "separate"):
            return not bool(e.separate)
        a, b = self._hw(self.dev_in.get()), self._hw(self.dev_mon.get())
        return bool(a) and a == b

    def _refresh_dev_ui(self, auto=False):
        """聲音管道下面那排（耳機延遲＋麥克風獨佔）：麥克風、耳機不同聲卡才出現（同一張卡用不到）。"""
        if not hasattr(self, "lat_row"):
            return
        show_lat = not self._same_card()
        if show_lat != self._lat_shown:
            self._lat_shown = show_lat
            if show_lat:
                self.lat_row.grid()
            else:
                self.lat_row.grid_remove()
            if getattr(self, "mini", None) is not None and self.mini.shown:
                self.mini.set_scale(float(self.mini_scale.get()))      # 縮小版重排（耳延那條跟著出現／消失）
        if not show_lat or not getattr(self.eng, "running", False):
            self._show_excl_fix("")                    # 同一張卡沒有獨佔可以勾／聲音停了：「幫我打開」收起來

    def toggle_locks(self):
        self.lock_open = not self.lock_open
        if self.lock_open:
            self.lock_box.pack(fill="x", pady=(2, 0))
        else:
            self.lock_box.pack_forget()
        self._refresh_lock_summary()

    def _refresh_lock_summary(self):
        """人聲質感下面那一行：去齒音、降噪、避讓（🔒＝鎖住）、去電流聲；點一下展開拉桿。"""
        if not hasattr(self, "btn_locks"):
            return

        def one(name, var, k):
            try:
                v = float(var.get())
            except Exception:
                v = 0.0
            return "%s %.0f%%%s" % (name, v, "🔒" if self.lock_on[k].get() else "")
        t = "%s %s　%s　%s　%s" % ("▾" if self.lock_open else "▸", one("去齒音", self.deess, "deess"), one("降噪", self.gate, "gate"),
                                  one("避讓", self.polish["duck"], "duck"), "去電流聲 開" if self.dehum.get() else "去電流聲 關")
        if self.btn_locks.cget("text") != t:
            self.btn_locks.config(text=t)

    def _slider(self, parent, r, text, var, lo, hi, fmt):
        self.label(parent, text, 9).grid(row=r, column=0, sticky="w", pady=2)
        ttk.Scale(parent, from_=lo, to=hi, variable=var, orient="horizontal", length=200,
                  command=lambda v: self.apply_live()).grid(row=r, column=1, padx=6)
        val = self.label(parent, "", 9, C_SUB, width=7)
        val.grid(row=r, column=2)
        var._fmt = (val, fmt)

    def toggle_adv(self):
        self.adv_open = not self.adv_open
        if self.adv_open:
            self.adv.pack(fill="x", pady=(4, 0))
            self.btn_adv.config(text="⚙ 進階設定 ▾")
        else:
            self.adv.pack_forget()
            self.btn_adv.config(text="⚙ 進階設定 ▸")

    # ------------------------------------------------------------ 裝置
    def refresh_devices(self, rescan=False):
        if rescan and not self.eng.running:
            engine.rescan()
        try:
            ins, outs = engine.list_devices()
        except Exception as e:
            ins, outs = [], []
            self.msg.config(text="讀取裝置失敗：%s" % e)
        self.in_map = {n: i for i, n in ins}
        self.out_map = {n: i for i, n in outs}
        bg = engine.list_backing_sources()
        self.cb_in["values"] = list(self.in_map)
        self.cb_mon["values"] = list(self.out_map)
        self.cb_out["values"] = [NONE] + list(self.out_map)
        self.cb_bgm["values"] = [NONE] + bg

        def pick(var, names, words, fallback):
            if var.get() in names:
                return
            for w in words:
                hit = next((n for n in names if w in n.lower()), None)
                if hit:
                    var.set(hit)
                    return
            var.set(fallback)

        di, do = engine.default_devices()
        names_in, names_out = list(self.in_map), list(self.out_map)
        pick(self.dev_in, names_in, ["tenlamp", "五星", "soundcard"],
             next((n for n, i in self.in_map.items() if i == di), names_in[0] if names_in else ""))
        pick(self.dev_mon, names_out, ["tenlamp", "soundcard"],
             next((n for n, i in self.out_map.items() if i == do), names_out[0] if names_out else ""))
        pick(self.dev_out, names_out, ["cable input", "cable", "vb-audio"], NONE)
        pick(self.dev_bgm, bg, ["digital output", "realtek digital"], NONE)
        self._refresh_dev_ui(auto=True)

    def on_device_change(self):
        self.schedule_save()
        if self.eng.running:
            self.restart_engine()
        self._refresh_dev_ui()

    def toggle(self):
        if self.eng.running:
            if self.eng.recording:
                self.toggle_rec()                 # 錄音中按停止：已錄的先放進清單，不會不見
            self.eng.stop()
            self.btn_start.config(text="▶ 開始")
            self.msg.config(text="已停止。")
            self._refresh_dev_ui()
            return
        self.start_engine(self.ultra.get())

    def start_engine(self, ultra, retried=False):
        try:
            in_dev = self.in_map[self.dev_in.get()]
            mon_dev = self.out_map[self.dev_mon.get()]
            out_dev = self.out_map.get(self.dev_out.get())
        except KeyError:
            messagebox.showerror("裝置", "請先選好「麥克風」和「耳機」。")
            return
        self.apply()
        bgm = self.dev_bgm.get()
        try:
            if ultra:
                self.block_now = 64 if NATIVE else 128
            elif self.block_now < (128 if NATIVE else 256):
                self.block_now = 128 if NATIVE else 256
            if hasattr(self.eng, "set_engine"):
                self.eng.set_engine("mon_excl", 0.0)      # 耳機不獨佔：怕怕要從同一個耳機聽到直播 App 的聲音（12/25 拿掉這個選項）
                self.eng.set_engine("in_excl", 1.0 if self.in_excl.get() else 0.0)
            self.eng.start(in_dev, mon_dev, out_dev, block=self.block_now, low_latency=bool(ultra),
                           backing=None if bgm in ("", NONE) else bgm, ultra=bool(ultra))
        except Exception as e:
            log_error(traceback.format_exc())
            if not retried and ("Invalid device" in str(e) or "-9996" in str(e) or "-9997" in str(e)):
                # 裝置編號過期：重新讀取裝置，用名稱重新對應後再試一次
                self.eng.stop()
                self.refresh_devices(True)
                return self.start_engine(ultra, retried=True)
            if ultra:
                self.ultra.set(0)
                return self.start_engine(0, retried)
            self.msg.config(text="啟動失敗：%s" % e)
            messagebox.showerror("啟動失敗", str(e))
            return
        self.btn_start.config(text="■ 停止")
        self._ur_hist = []
        import time
        self._started_at = time.time()
        self.msg.config(text="運作中。對著麥克風出聲，看「麥克風」那一行有沒有跳動。", fg=C_SUB)
        self._refresh_dev_ui()
        self._excl_tip()
        if self._excl_fixed:
            self._excl_fixed = False
            if not self._excl_state():                  # 幫她打開之後重開：獨佔成功了
                self.msg.config(text="✅ 幫你打開了：獨佔成功，延遲更低。（直接用這支麥克風的其他程式會收不到；"
                                     "直播 App 走虛擬線不受影響）", fg=C_GREEN)
        self.root.after(60, self._excl_offer)           # Windows 擋住獨佔：問她一次要不要幫忙打開

    # ------------------------------------------------------------ 參數
    # ---- 人聲質感兩組（無效果／效果共用）
    def _polish_now(self):
        """目前這組：人聲質感＋去齒音＋黃金 EQ（gold_…）。"""
        d = {k: float(self.polish[k].get()) for k in POLISH}
        d["deess"] = float(self.deess.get())
        d.update({"gold_" + k: float(v.get()) for k, v in self.gold.items()})
        d["gold_on"] = int(self.gold_on.get())
        return d

    def _polish_load(self, d):
        for k, v in d.items():
            if k == "gold_on":
                self.gold_on.set(int(v))
            elif k.startswith("gold_"):
                if k[5:] in self.gold:
                    self.gold[k[5:]].set(v)
            elif k == "deess":
                self.deess.set(v)
            elif k in self.polish:
                self.polish[k].set(v)

    def polish_group(self):
        """無效果＝「dry」：沒有混響、人聲質感用自己那組。其他效果＝「fx」。"""
        return "dry" if self.active_preset is None else "fx"

    def _sync_polish_group(self):
        g = self.polish_group()
        if g != self._polish_group:
            if self._polish_group is not None:
                self.polish_sets[self._polish_group] = self._polish_now()
            self._polish_load(self.polish_sets[g])
            self._polish_group = g
            if hasattr(self, "rv_widgets"):
                self._refresh_dry_ui()
        else:
            self.polish_sets[g] = self._polish_now()
        self.polish_sets_var.set(json.dumps(self.polish_sets, ensure_ascii=False))

    def _drop_old_echo(self):
        """以前按過說唱、御姐說唱的話，那個回音還存在混響 A／B 裡 → 歸零（自己拉過的份量不一樣，不會動到）。"""
        for r in self.rv:
            if r["type"].get() == "回音" and (round(float(r["mix"].get()), 1), round(float(r["pre"].get()), 1)) in ((14, 22), (7, 60)):
                r["mix"].set(0)

    def _refresh_dry_ui(self):
        dry = self.polish_group() == "dry"
        for w in self.rv_widgets:
            try:
                if isinstance(w, (ttk.Scale, ttk.Combobox)):
                    w.state(["disabled"] if dry else (["!disabled", "readonly"] if isinstance(w, ttk.Combobox) else ["!disabled"]))
                else:
                    w.config(state="disabled" if dry else "normal")
            except Exception:
                pass
        if hasattr(self, "fx_note"):
            self.fx_note.config(text=("✋ 無效果：混響 A／B／C 全部是 0（變聲照樣開著）。灰色推桿只是記住有效果時的混響，不會作用。人聲質感是「無效果」自己的一組。"
                                      if dry else "混響和人聲質感：說話、修音、電音等效果共用；無效果另外一組、沒有混響。⚙＝更多細調。"),
                                fg=C_YELLOW if dry else C_SUB)

    def apply(self):
        self._sync_polish_group()
        try:
            hi = float(self.g_master.get()) > 200
        except Exception:
            hi = False
        if hi and not getattr(self, "_mon_warned", True) and hasattr(self, "msg"):
            self._mon_warned = True
            self.msg.config(text="🔊 總音量超過 200%，大聲處會被壓住。只是自己聽太小聲，請調 Windows 音量或耳機旋鈕。",
                            fg=C_YELLOW)
        elif not hi:
            self._mon_warned = False
        for v in self.vars.values():
            fm = getattr(v, "_fmt", None)
            if fm:
                self._set_text(fm[0], fm[1].format(v.get()))      # 一樣的數字就不重畫（拉拉桿時比較順）
        if self.polish_group() == "dry":          # 無效果：混響真的是 0，旁邊的數字也顯示「關」（推桿位置只是記住有效果時的設定）
            for r in self.rv:
                fm = getattr(r["mix"], "_fmt", None)
                if fm:
                    self._set_text(fm[0], "關")
        # 電音風格換了 → 載入那個風格的旋鈕值
        if self.active_preset == "electro" and self.el_style.get() != self._style_applied:
            self._load_style()
        g = lambda k: float(self.fxv[k].get())
        color = "人聲修飾" if self.active_preset in ("sing", "electro") else "原本"
        kw = dict(color=color, mode=self.fxv["mode"].get(), key=0, scale="major",
                  strength=g("strength") / 100, speed=g("retune") / 400, flex=g("flex") / 100,
                  humanize=g("humanize") / 100, vibrato=g("vibrato"), tol=g("tol") / 100, shift=g("shift"), robot=g("robot_note"),
                  metal=g("metal") / 100, robot_fx=g("robot_fx") / 100,
                  phone=bool(g("phone")), phone_dist=g("phone_dist") / 100, machine=bool(g("machine")),
                  eq_lo=g("eq_lo"), eq_mid=g("eq_mid"), eq_hi=g("eq_hi"), comp=g("comp") / 100,
                  card=bool(self.card.get()), electro_fx=g("electro_fx") / 100, deess=float(self.deess.get()) / 100)
        kw["tone"] = TONE_NAMES.index(self.tone.get()) if self.polish_group() == "fx" and self.tone.get() in TONE_NAMES else 0
        if self.polish_group() == "dry":
            kw["comp"] = 0.0             # 無效果：不壓縮、不加 EQ，只剩專屬變聲＋自己設的人聲質感
            kw["eq_lo"] = kw["eq_mid"] = kw["eq_hi"] = 0.0
        for k in POLISH:
            kw[k] = float(self.polish[k].get()) / 100
        self._enforce_locks()
        for k in POLISH:
            kw[k] = float(self.polish[k].get()) / 100
        kw["deess"] = float(self.deess.get()) / 100
        kw["gate"] = float(self.gate.get()) / 100
        kw["dehum"] = bool(self.dehum.get())
        gon = bool(self.gold_on.get())           # 黃金 EQ：目前這組的；關掉＝完全不動
        for k in GOLD_KEYS:
            kw[k if k in ("silk", "bloom") else "gq_" + k] = float(self.gold[k].get()) / 100 if gon else 0.0
        kw["mon_mode"] = int(self.listen.get())
        for i, r in enumerate(self.rv):
            t = r["type"].get()
            n = "rv%d_" % (i + 1)
            kw[n + "type"] = (REVERB_NAMES.index(t) + 1) if t in REVERB_NAMES else 0
            # 整體混響：三層照「各自的設定」一起按比例放大縮小（不設上限，比例永遠不變）
            kw[n + "mix"] = (float(r["mix"].get()) / 100 * float(self.g_rvall.get()) / 100
                             if (t in REVERB_NAMES and self.polish_group() == "fx") else 0.0)   # 無效果：完全沒有混響
            kw[n + "size"] = float(r["size"].get()) / 100
            kw[n + "bright"] = float(r["bright"].get()) / 100
            kw[n + "pre"] = float(r["pre"].get())
            kw[n + "width"] = float(r["width"].get()) / 100
            kw[n + "lowcut"] = float(r["lowcut"].get())
        self.eng.set_params(**kw)
        # 整體混響不是 100% 時，A／B／C 旁邊顯示「自己的設定 → 實際」
        ga = float(self.g_rvall.get())
        for r in self.rv:
            fm = getattr(r["mix"], "_fmt", None)
            if fm and abs(ga - 100) > 0.5 and r["type"].get() in REVERB_NAMES and self.polish_group() == "fx":
                self._set_text(fm[0], "%.0f→%.0f%%" % (float(r["mix"].get()), float(r["mix"].get()) * ga / 100))
        for name, v in (("inp", self.g_in), ("mon", self.g_mon), ("dry", self.g_dry), ("out", self.g_out), ("bgm", self.g_bgm),
                        ("master", self.g_master), ("monbgm", self.g_monbgm), ("monrv", self.g_monrv), ("monlat", self.g_monlat)):
            self.eng.set_gain(name, float(v.get()) / 100)
        self.eng.set_gain("vocalcut", float(self.vc_amt.get()) / 100 if self.vocal_cut.get() else 0.0)
        self.eng.set_gain("vcpan", float(self.vc_pan.get()) / 100)
        self.eng.bgm_on = bool(self.bgm_on.get())
        self.eng.bgm_trim_ms = float(self.bgm_trim.get())
        try:
            al = max(0.7, min(1.0, float(self.alpha.get()) / 100))
            if al != getattr(self, "_alpha_now", None):      # 透明度有變才設（每次都設會讓整個視窗重畫）
                self._alpha_now = al
                self.root.attributes("-alpha", al)
        except Exception:
            pass
        if not getattr(self, "_ui_defer", False):
            if hasattr(self, "btn_card"):
                self.refresh_buttons()
            if hasattr(self, "mixer"):
                self.mixer.refresh()
        self._refresh_lock_summary()
        self.schedule_save()

    def apply_live(self):
        """拉拉桿時用：聲音馬上變；按鈕顏色、細調面板最多每 50 毫秒更新一次（拉起來比較順、不搶電腦）。"""
        self._ui_defer = True
        try:
            self.apply()
        finally:
            self._ui_defer = False
        if not getattr(self, "_ui_job", None):
            self._ui_job = self.root.after(50, self._ui_flush)

    def _ui_flush(self):
        self._ui_job = None
        if hasattr(self, "btn_card"):
            self.refresh_buttons()
        if hasattr(self, "mixer"):
            self.mixer.refresh()

    # ---- 效果與細調
    def edit_keys(self, p):
        return EDIT_KEYS[p]

    def fx_default(self, p, key):
        d = dict(PRESETS[p])
        if p == "electro":
            d.update(_style_vals(self.el_style.get()))
        return d[key]

    def fx_values(self, p):
        d = dict(PRESETS[p])
        if p == "electro":
            d.update(_style_vals(self.el_style.get()))
        d.update(self.fx_tweaks.get(p, {}))
        return d

    def _store_tweaks(self):
        self.fx_tweaks_var.set(json.dumps(self.fx_tweaks, ensure_ascii=False))

    def on_tweak(self, key):
        """旋鈕轉動：記到目前效果的細調裡。"""
        p = self.active_preset
        if p is None:
            return
        v = float(self.fxv[key].get())
        tw = self.fx_tweaks.setdefault(p, {})
        if abs(v - float(self.fx_default(p, key))) < 1e-9:
            tw.pop(key, None)
        else:
            tw[key] = v
        if not tw:
            self.fx_tweaks.pop(p, None)
        self._store_tweaks()
        self.apply()

    def reset_tweaks(self, p):
        self.fx_tweaks.pop(p, None)
        self._store_tweaks()
        if self.active_preset == p:
            for k, v in self.fx_values(p).items():
                self.fxv[k].set(v)
        self.apply()

    def ref_presets(self, p):
        return (list(EL_STYLES) + list(AT_REFS)) if p == "electro" else list(AT_REFS)

    def apply_ref_preset(self, p, name):
        if name in EL_STYLES:
            vals = _style_vals(name)
        elif name in AT_REFS:
            r, f, h, vb = AT_REFS[name]
            vals = dict(retune=r, flex=f, humanize=h, vibrato=vb)
            if p == "electro":
                vals.update(electro_fx=0, metal=0)
            else:
                vals["strength"], vals["tol"] = AT_SING.get(name, AT_SING_FULL)
        else:
            return
        tw = self.fx_tweaks.setdefault(p, {})
        for k, v in vals.items():
            if abs(v - float(self.fx_default(p, k))) < 1e-9:
                tw.pop(k, None)
            else:
                tw[k] = v
        if not tw:
            self.fx_tweaks.pop(p, None)
        self._store_tweaks()
        if self.active_preset == p:
            for k, v in self.fx_values(p).items():
                self.fxv[k].set(v)
        self.apply()

    def tip(self, widget, text):
        return Tip(widget, text)

    # ---- 修音：主畫面一條滑桿（關 → 自然 → 電）
    def _tune_vals(self, name):
        """這一格的旋鈕值（跟目前的旋鈕比對用）。"""
        eff, ref = TUNE_STYLES[name][:2]
        if ref in AT_REFS:
            d = dict(zip(("retune", "flex", "humanize"), AT_REFS[ref][:3]))
            d.update(dict(zip(("strength", "tol"), AT_SING.get(ref, AT_SING_FULL))) if eff == "sing" else dict(electro_fx=0, metal=0))
            return d
        d = _style_vals(ref)
        d.pop("vibrato")
        return d

    def tune_now(self):
        """現在是哪一格：None＝沒在修音；"自己調"＝自己轉過旋鈕；其他＝TUNE_STYLES 的代號。"""
        p = self.active_preset
        if p not in ("sing", "electro"):
            return None
        for n, v in TUNE_STYLES.items():
            if v[0] == p and all(abs(float(self.fxv[k].get()) - x) < 0.05 for k, x in self._tune_vals(n).items()):
                return n
        return TUNE_CUSTOM

    def tune_text(self, name):
        return TUNE_OFF if not name else TUNE_STYLES[name][2] if name in TUNE_STYLES else TUNE_CUSTOM

    def pick_tune(self, name):
        """修音換成這一種：直接切到自然修音或電音（EQ、壓縮自己調過的保留）。"" ＝不修音（說話）。"""
        if not name:
            if self.active_preset != "talk":
                self.preset("talk")
            return
        if name not in TUNE_STYLES:
            return
        eff, ref = TUNE_STYLES[name][:2]
        if ref in EL_STYLES:
            self.el_style.set(ref)
            self._load_style()
        if self.active_preset != eff:
            self.preset(eff)
        self._fx_auto = False
        if ref in AT_REFS:
            self.apply_ref_preset(eff, ref)
        else:
            self.apply()
        self._mixer_fx_changed()
        self.msg.config(text="🎤 修音 %s：%s。" % (self.tune_text(name), TUNE_STYLES[name][3]), fg=C_SUB)

    def pick_tune_ref(self, ref):
        self.pick_tune(TUNE_REF.get(ref, ""))

    def on_tune(self, v):
        """拉主畫面的「修音」：一格一格，拉到哪格就馬上換。"""
        n = int(round(float(v)))
        self.tune_lv.set(n)
        now = self.tune_now()
        cur = 0 if now is None else TUNE_LIST.index(now) + 1 if now in TUNE_STYLES else -1
        if n == cur:
            return
        if n > 0:
            self.pick_tune(TUNE_LIST[n - 1])
        elif self.active_preset in ("sing", "electro"):
            self.preset("talk")
            self.msg.config(text="🗣 修音關掉了（說話）。", fg=C_SUB)

    def _refresh_tune(self):
        now = self.tune_now()
        t = self.tune_text(now)
        near = now
        if now == TUNE_CUSTOM:                 # 自己轉過旋鈕：滑桿停在最接近的那一格（看修正速度）
            r = float(self.fxv["retune"].get())
            near = min((n for n in TUNE_LIST if TUNE_STYLES[n][0] == self.active_preset), key=lambda n: abs(self._tune_vals(n)["retune"] - r))
        n = 0 if near is None else TUNE_LIST.index(near) + 1
        if abs(float(self.tune_lv.get()) - n) > 1e-6:
            self.tune_lv.set(n)
        if self.tune_lbl.cget("text") != t:
            self.tune_lbl.config(text=t, fg=C_SUB if now is None else C_ACCENT)
            self.tune_name.config(fg=C_SUB if now is None else C_ACCENT)
            self.tune_tip.config(text="修音：最左邊＝關，中間＝自然（聽不出有修），越右邊越電。\n一鍵會自己帶適合的，也可以自己拉"
                                 + ("\n現在是「%s」：%s" % (t, TUNE_STYLES[now][3]) if now in TUNE_STYLES else ""))
        ref = next((r for r, k in TUNE_REF.items() if k == now), "")
        if self.tune_ref.get() != ref:
            self.tune_ref.set(ref)

    # ---- 黃金 EQ
    def gold_active(self):
        return bool(self.gold_on.get()) and any(float(v.get()) > 0.5 for v in self.gold.values())

    def _gold_changed(self):
        self.apply()
        if hasattr(self, "mixer") and self.mixer.editing and self.mixer.editing[0] == "gold":
            self.mixer.refresh_gold()

    def gold_toggle(self):
        """主畫面的按鈕：開／關（數值都留著，可以馬上比較有沒有差）。還沒調過＝先打開細調頁。"""
        if not any(float(v.get()) > 0.5 for v in self.gold.values()):
            self.open_mixer("gold")
            self.msg.config(text="✨ 黃金 EQ 還沒調過：可以自己拉，或按「建議值」。", fg=C_SUB)
            return
        on = 0 if self.gold_on.get() else 1
        self.gold_on.set(on)
        fx = self.polish_group() == "fx"
        if fx:
            self.gold_off.set(0 if on else 1)
        self._gold_changed()
        self.msg.config(text="✨ 黃金 EQ：開。" if on else "✨ 黃金 EQ：關（數值都還在，再按一次就換回來%s）。" % ("；一鍵也不會再打開它" if fx else ""), fg=C_SUB)

    def gold_reset(self):
        for v in self.gold.values():
            v.set(0)
        self._gold_changed()
        self.msg.config(text="↺ 黃金 EQ 全部歸零（跟沒加一樣）。", fg=C_SUB)

    def gold_suggest(self):
        for k, v in self.gold.items():
            v.set(GOLD_SUGGEST.get(k, 0))
        self._gold_turn_on()
        self._gold_changed()
        self.msg.config(text="✨ 黃金 EQ：放上建議值了，每一項都可以再自己拉。", fg=C_SUB)

    def on_gold(self, _v=None):
        """拉黃金 EQ 的推桿：有拉就自動打開。"""
        if not self.gold_on.get() and any(float(v.get()) > 0.5 for v in self.gold.values()):
            self._gold_turn_on()
        self.apply_live()

    def _gold_turn_on(self):
        self.gold_on.set(1)
        if self.polish_group() == "fx":
            self.gold_off.set(0)

    def on_style(self):
        self._load_style()
        self.apply()

    def _load_style(self):
        """選了電音風格：風格相關的旋鈕回到該風格的值（EQ、壓縮的細調保留）。"""
        self._style_applied = self.el_style.get()
        tw = self.fx_tweaks.get("electro", {})
        for k in STYLE_KEYS:
            tw.pop(k, None)
        if not tw:
            self.fx_tweaks.pop("electro", None)
        self._store_tweaks()
        if self.active_preset == "electro":
            for k, v in self.fx_values("electro").items():
                self.fxv[k].set(v)
        self._mixer_fx_changed()

    def preset(self, name):
        """效果：再按一次同一顆＝關閉（聲卡變音不受影響）。混響不受效果影響。"""
        auto, self._fx_auto = self._fx_auto, False      # 自己按的：之後一鍵不會把電音、電話…關掉
        if auto and self.active_preset == name and time.monotonic() - self._fx_auto_t < 4:
            # 按完一鍵馬上又按同一顆（以前要按一鍵再按自然修音才有聲音）：不要突然關掉；過 4 秒就跟平常一樣，按一下就關
            self.msg.config(text="「%s」已經開著了（再按一次＝關掉）。" % PRESET_NAMES[name].split(" ", 1)[1], fg=C_SUB)
            return
        if self.active_preset == name:
            vals, self.active_preset = NEUTRAL, None
        else:
            vals, self.active_preset = self.fx_values(name), name
            if name == "electro":
                self._style_applied = self.el_style.get()
        for k, v in vals.items():
            self.fxv[k].set(v)
        self.apply()
        self._mixer_fx_changed()
        self._paint_styles()

    def clear_fx(self):
        for k, v in NEUTRAL.items():
            self.fxv[k].set(v)
        self.active_preset, self._fx_auto = None, False
        self.apply()
        self._mixer_fx_changed()
        self._paint_styles()
        plus = [] if all(abs(v) < 1e-6 for k, v in self._polish_now().items() if not k.startswith("gold_")) else ["自己那組人聲質感"]
        plus += ["黃金 EQ"] if self.gold_active() else []
        self.msg.config(text="✋ 無效果：只剩變聲，其他什麼都沒加。" if not plus else
                        "✋ 無效果：只剩變聲＋%s。" % "＋".join(plus), fg=C_SUB)

    def reset_polish(self):
        """人聲質感歸零（只改目前這組：無效果時改無效果那組），黃金 EQ 也關掉（數值留著）。降噪不動。"""
        gon = self.gold_active()
        self._polish_load(dict(DRY_POLISH, gold_on=0))
        if self.polish_group() == "fx":
            self.tone.set("原本")
        self._gold_changed()
        self.msg.config(text="↺ 人聲質感已歸零（%s那組）%s。" % ("無效果" if self.polish_group() == "dry" else "效果共用", "，黃金 EQ 也關掉了" if gon else ""), fg=C_SUB)

    def set_mode(self, val):
        self.mode.set("off" if self.mode.get() == val else val)
        self.active_preset = None
        self.apply()

    def _mixer_fx_changed(self):
        """效果換了：混音台正在看的頁跟著效果變的話更新它（沒在看就等切過去再更新）。人聲質感、黃金 EQ 分兩組，上面會寫現在是哪一組。"""
        if not hasattr(self, "mixer") or not self.mixer.editing or self.mixer.editing[0] not in ("fx", "polish", "gold"):
            return
        if str(self.nb.select()) == str(self.mixer):
            self.mixer.open_editor(*self.mixer.editing)
        else:
            self.mixer.dirty = True

    # ---- 視窗大小：主畫面剛好包住內容，切到「細調」時放大到旋鈕放得下
    def _fit_soon(self):
        if getattr(self, "_fit_job", None) is None and hasattr(self, "nb"):
            self._fit_job = self.root.after(30, self._fit_window)

    def _fit_size(self):
        """現在這一頁剛好要多大（寬, 高）。"""
        self.root.update_idletasks()
        bar = self.scene_bar.winfo_reqheight() if self.scene_bar.winfo_manager() else 0
        tabs = self.nb.winfo_reqheight() - max(self.nb.nametowidget(t).winfo_reqheight() for t in self.nb.tabs())
        bw = self.nb.winfo_reqwidth() - max(self.nb.nametowidget(t).winfo_reqwidth() for t in self.nb.tabs())
        w, h = self.wrap.winfo_reqwidth(), self.wrap.winfo_reqheight()
        if hasattr(self, "mixer") and str(self.nb.select()) == str(self.mixer):
            w, h = max(w, 780), max(h, self.mixer.winfo_reqheight(), 470)
        top = self.root.winfo_screenheight() - 80
        w += max(0, bw)
        h += max(0, tabs) + bar
        if h > top:                                     # 螢幕不夠高：留捲軸的位置
            w, h = w + 18, top
        return w, h

    def _fit_window(self):
        self._fit_job = None
        mixer_page = hasattr(self, "mixer") and str(self.nb.select()) == str(self.mixer)
        size = self._user_size if self._user_size and not mixer_page else self._fit_size()
        if size != self._fit_set:
            self._fit_set = size
            self.root.geometry("%dx%d" % size)

    def _on_root_size(self, e):
        """分得出「怕怕自己拉的」和「程式調的」：自己拉過，主畫面就照她的大小（這次開著 PAPA 都算）。"""
        if e.widget is not self.root or self._fit_set is None or self._fit_job is not None:
            return
        if self.root.state() != "normal" or not self.root.winfo_viewable():
            return
        if abs(e.width - self._fit_set[0]) <= 3 and abs(e.height - self._fit_set[1]) <= 3:
            self._fit_seen = self._fit_set
        elif getattr(self, "_fit_seen", None) == self._fit_set and str(self.nb.select()) != str(self.mixer):
            self._user_size = self._fit_set = self._fit_seen = (e.width, e.height)     # 到過程式要的大小之後才變的＝她拉的

    def _on_tab(self, e=None):
        self._fit_soon()
        if hasattr(self, "mixer") and str(self.nb.select()) == str(self.mixer) and getattr(self.mixer, "dirty", False):
            self.mixer.dirty = False
            self.mixer.open_editor(*self.mixer.editing)

    def set_listen(self, m):
        """試聽：耳機切換成「直播 App 聽到的（單聲道）」或「手機外放」；直播本身不受影響。"""
        self.listen.set(m)
        self.apply()
        self.msg.config(text=("👂 正在試聽：" + ("直播 App 聽到的（單聲道，加寬和立體寬度會消失）" if m == 1 else "手機外放（低音少、中高音突出）")
                              + "。聽完記得按「🎧 原本」。") if m else "已回到耳機原本的聲音。", fg=C_YELLOW if m else C_SUB)

    def open_mixer(self, kind="fx", idx=None):
        self.nb.select(self.mixer)
        self.mixer.open_editor(kind, idx)

    # ---- 混響
    def reverb_type_defaults(self, name):
        sc, size, bright, pre, width, lowcut = REVERB_TYPES.get(name, REVERB_TYPES["經典"])
        return dict(size=size * 100, bright=bright * 100, pre=pre, width=width * 100, lowcut=lowcut)

    def on_reverb_type(self, i):
        """換混響類型：其他旋鈕回到這個類型的建議值；深度保留（原本是 0 就給 30%）。"""
        r = self.rv[i]
        t = r["type"].get()
        if t in REVERB_NAMES:
            for k, v in self.reverb_type_defaults(t).items():
                r[k].set(round(v, 1))
            if float(r["mix"].get()) <= 0.5:
                r["mix"].set(30)
        self.apply()
        if hasattr(self, "mixer") and self.mixer.editing == ("rv", i):
            self.mixer.open_editor("rv", i)

    # ---- 一鍵專區
    def custom_styles(self):
        """自己調好、取名字存起來的一鍵（名字 → 設定）。"""
        try:
            d = json.loads(self.oc_custom_var.get() or "{}")
        except Exception:
            d = {}
        return {k: v for k, v in d.items() if isinstance(v, dict) and isinstance(v.get("rv_full"), list) and k not in ONE_CLICK}

    def _store_custom(self, d):
        self.oc_custom_var.set(json.dumps(d, ensure_ascii=False))
        self.schedule_save()

    def all_styles(self):
        d = dict(ONE_CLICK)
        d.update(self.custom_styles())
        return d

    def style_visible(self):
        """一鍵區要顯示的按鈕（可以自己換；存在設定裡）。"""
        allst = self.all_styles()
        try:
            v = [k for k in json.loads(self.oc_visible_var.get() or "[]") if k in allst]
        except Exception:
            v = []
        if not v and not self.oc_visible_var.get().strip().startswith("[]"):
            v = list(ONE_CLICK_DEFAULT)
        return v[:ONE_CLICK_SLOTS]

    def set_style_visible(self, names):
        allst = self.all_styles()
        seen = []
        for k in names:
            if k in allst and k not in seen:
                seen.append(k)
        self.oc_visible_var.set(json.dumps(seen[:ONE_CLICK_SLOTS], ensure_ascii=False))
        self._build_style_grid()
        self.schedule_save()

    def _paint_styles(self):
        """目前的一鍵亮起來；無效果時混響和音色都沒有作用，所以不亮（跟縮小版一樣）。"""
        now = self._style_now if self.active_preset is not None else None
        for k, b in getattr(self, "style_btns", {}).items():
            c = C_ACCENT if k == now else C_BTN
            if b.cget("bg") != c:
                b.config(bg=c)

    def _build_style_grid(self):
        grid = self.style_grid
        for w in grid.winfo_children():
            w.destroy()
        self.style_btns = {}
        self.style_blanks = []          # 以前的「＋」空白格：改到「更多 ▾ → 把目前的設定存成自己的一鍵」（不佔版面）
        vis = self.style_visible()
        custom = self.custom_styles()
        for n, name in enumerate(vis):
            row, col = divmod(n, ONE_CLICK_COLS)
            b = tk.Button(grid, text=name, command=lambda k=name: self.apply_style(k), bg=C_BTN,
                          fg=C_YELLOW if name in custom else C_TXT, activebackground=C_ACCENT, relief="flat",
                          font=(FONT, 8, "bold"), cursor="hand2", bd=0, padx=0, pady=0, highlightthickness=0)
            b.bind("<Button-3>", lambda e, k=name: self.style_swap_menu(k, e))
            b.grid(row=row, column=col, sticky="ew", padx=1, pady=1)
            Tip(b, self.all_styles()[name]["desc"] + "\n修音：" + self._style_tune_text(self.all_styles()[name]) + ("　黃金 EQ：有" if "gold" in self.all_styles()[name] else "") + "\n（按右鍵：換成別的／拿下來）")
            self.style_btns[name] = b
        self._paint_styles()
        for c in range(ONE_CLICK_COLS):
            grid.columnconfigure(c, weight=1, uniform="oc")
        if not vis:
            tk.Button(grid, text="＋ 把目前的設定存成自己的一鍵", command=self.custom_style_dialog, bg=C_DEEP, fg=C_SUB,
                      activebackground=C_BTN, relief="flat", font=(FONT, 8), cursor="hand2", bd=0, pady=2).grid(
                row=0, column=0, columnspan=ONE_CLICK_COLS, sticky="ew")

    # ---- 自己的一鍵（空白格）
    def _current_style_data(self):
        """目前的混響 A／B／C（全部旋鈕）＋人聲質感＋黃金 EQ＋降噪＋修音。"""
        d = dict(desc="自己調的（混響＋音色＋修音＋黃金 EQ）", custom=True,
                 rv_full=[{k: r[k].get() for k in RV_FIELDS} for r in self.rv],
                 polish=self._polish_now(), gate=float(self.gate.get()), tone=self.tone.get())
        p = self.active_preset
        if p == "talk":
            d["tune"] = ""
        elif p in ("sing", "electro"):         # 修音的旋鈕整組照存（自己轉過的也在）
            d["tune_full"] = dict(eff=p, el=self.el_style.get(), tweaks=dict(self.fx_tweaks.get(p, {})))
        return d

    def _check_style_name(self, name, allow=None):
        name = (name or "").strip()
        if not name:
            return name, "名字不能空白"
        if name_width(name) > CUSTOM_NAME_MAX:
            return name, "名字最多 4 個中文字（或 8 個英文／數字），按鈕才放得下"
        if name != allow and name in self.all_styles():
            return name, "已經有「%s」了，換一個名字" % name
        return name, None

    def save_custom_style(self, name):
        """把目前的設定存成新的一鍵，放到下一個空白格。成功回傳 None，不行回傳原因。"""
        name, err = self._check_style_name(name)
        if err:
            return err
        vis = self.style_visible()
        if len(vis) >= ONE_CLICK_SLOTS:
            return "一鍵區滿了（%d 格），先在某個按鈕按右鍵「從畫面拿下來」" % ONE_CLICK_SLOTS
        d = self.custom_styles()
        d[name] = self._current_style_data()
        self._store_custom(d)
        self._style_now = name
        self.set_style_visible(vis + [name])
        self.msg.config(text="⭐ 已存成一鍵「%s」（混響＋音色＋修音＋黃金 EQ）。右鍵可以改名、覆蓋或刪掉。" % name, fg=C_SUB)
        return None

    def overwrite_custom_style(self, name):
        d = self.custom_styles()
        if name not in d:
            return
        d[name] = self._current_style_data()
        self._store_custom(d)
        self.msg.config(text="⭐ 一鍵「%s」已換成目前的設定。" % name, fg=C_SUB)

    def rename_custom_style(self, old, new):
        d = self.custom_styles()
        if old not in d:
            return "找不到「%s」" % old
        new, err = self._check_style_name(new, allow=old)
        if err:
            return err
        if new == old:
            return None
        d = {(new if k == old else k): v for k, v in d.items()}
        self._store_custom(d)
        self.oc_visible_var.set(json.dumps([new if k == old else k for k in json.loads(self.oc_visible_var.get() or "[]")],
                                           ensure_ascii=False))
        try:
            self.mini_oc_var.set(json.dumps([new if k == old else k for k in json.loads(self.mini_oc_var.get() or "[]")],
                                            ensure_ascii=False))
        except Exception:
            pass
        if getattr(self, "_style_now", None) == old:
            self._style_now = new
        self._build_style_grid()
        if hasattr(self, "mini"):
            self.mini.refresh_oc()
        self.msg.config(text="⭐ 已把「%s」改名成「%s」。" % (old, new), fg=C_SUB)
        return None

    def delete_custom_style(self, name):
        d = self.custom_styles()
        if name not in d:
            return
        del d[name]
        self._store_custom(d)
        self.set_style_visible([k for k in self.style_visible() if k != name])
        if getattr(self, "_style_now", None) == name:
            self._style_now = None
        if hasattr(self, "mini"):
            self.mini.refresh_oc()
        self.msg.config(text="已刪掉一鍵「%s」。" % name, fg=C_SUB)

    def clear_style_slot(self, name):
        """內建的按鈕：從一鍵區拿下來（還是在「更多」裡），那格變空白。"""
        self.set_style_visible([k for k in self.style_visible() if k != name])
        self.msg.config(text="「%s」已拿下來（在「更多 ▾」裡，想放回來或存自己的也在那裡）。" % name, fg=C_SUB)

    def custom_style_dialog(self, rename=None):
        title = "幫一鍵改名" if rename else "存成自己的一鍵"
        tip = ("新的名字（最多 4 個中文字）：" if rename else
               "幫目前調好的聲音取個名字（最多 4 個中文字）：\n會存：混響 A／B／C＋人聲質感＋黃金 EQ＋降噪＋修音")
        while True:
            name = simpledialog.askstring(title, tip, initialvalue=rename or "", parent=self.root)
            if name is None:
                return
            err = self.rename_custom_style(rename, name) if rename else self.save_custom_style(name)
            if not err:
                return
            messagebox.showinfo(title, err, parent=self.root)

    def style_swap_menu(self, name, e):
        """右鍵一個按鈕：換成別的、拿下來；自己的一鍵還可以覆蓋、改名、刪掉。"""
        m = tk.Menu(self.root, tearoff=0)
        vis = self.style_visible()
        allst = self.all_styles()
        if name in self.custom_styles():
            m.add_command(label="⭐ 用目前的設定覆蓋「%s」" % name, command=lambda: self.overwrite_custom_style(name))
            m.add_command(label="✏ 改名…", command=lambda: self.custom_style_dialog(rename=name))
            m.add_command(label="🗑 刪掉「%s」" % name, command=lambda: self.delete_custom_style(name))
            m.add_separator()
        hidden = [k for k in allst if k not in vis]
        sub = tk.Menu(m, tearoff=0)
        for k in hidden:
            sub.add_command(label=k + "　（" + allst[k]["desc"][:14] + "…）", command=lambda kk=k: self.swap_style(name, kk))
        m.add_cascade(label="把「%s」換成…" % name, menu=sub, state="normal" if hidden else "disabled")
        if name in ONE_CLICK:
            m.add_command(label="從畫面拿下來（還在「更多 ▾」裡）", command=lambda: self.clear_style_slot(name))
        m.add_command(label="⚙ 選擇要顯示的按鈕…", command=self.style_choose_dialog)
        m.tk_popup(e.x_root, e.y_root)

    def swap_style(self, old, new):
        vis = self.style_visible()
        if old in vis and new not in vis:
            vis[vis.index(old)] = new
            self.set_style_visible(vis)
            self.msg.config(text="⚡ 已把「%s」換成「%s」。換下來的在「更多」裡。" % (old, new), fg=C_SUB)

    def _new_key(self):
        return "|".join(ONE_CLICK_NEW)

    def _mark_new_styles(self, seen=False):
        """「更多」裡有還沒看過的新風格：按鈕亮黃色，打開看過一次就恢復。"""
        if seen:
            self.oc_seen.set(self._new_key())
            self.schedule_save()
        new = self.oc_seen.get() != self._new_key()
        self.btn_style_more.config(text="更多・新 ▾" if new else "更多 ▾", fg=C_YELLOW if new else C_TXT)

    def _more_items(self):
        """「更多」裡的風格：新的排最前面。"""
        vis, allst = self.style_visible(), self.all_styles()
        hid = [k for k in allst if k not in vis]
        return [k for k in hid if k in ONE_CLICK_NEW] + [k for k in hid if k not in ONE_CLICK_NEW]

    def style_more_menu(self):
        """更多：沒放在按鈕上的風格也可以直接套用，或選擇要顯示哪些。"""
        m = tk.Menu(self.root, tearoff=0)
        vis = self.style_visible()
        allst = self.all_styles()
        for k in self._more_items():
            m.add_command(label=("✨ " if k in ONE_CLICK_NEW else "⚡ ") + k + "　" + allst[k]["desc"][:18] + "…", command=lambda kk=k: self.apply_style(kk))
        if len(vis) < len(allst):
            m.add_separator()
        m.add_command(label="＋ 把目前的設定存成自己的一鍵…", command=self.custom_style_dialog)
        m.add_command(label="⚙ 選擇要顯示的按鈕（最多 %d 個）…" % ONE_CLICK_SLOTS, command=self.style_choose_dialog)
        m.add_command(label="↺ 恢復預設的按鈕", command=lambda: self.set_style_visible(ONE_CLICK_DEFAULT))
        m.add_separator()
        m.add_command(label="💾 存成「我的設定」（整組效果＋細調＋混響，F1～F8 一鍵切換）…", command=self.save_scene)
        m.add_command(label="💡 小技巧：在一鍵按鈕上按右鍵＝換成別的／拿下來", state="disabled")
        b = self.btn_style_more
        self._mark_new_styles(seen=True)
        m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def style_choose_dialog(self):
        w = tk.Toplevel(self.root)
        w.title("選擇一鍵按鈕")
        w.configure(bg=C_CARD)
        w.transient(self.root)
        self.label(w, "勾選要放在一鍵區的按鈕（最多 %d 個，順序照勾的順序）。沒勾的在「更多 ▾」裡，一樣可以用。" % ONE_CLICK_SLOTS,
                   9, C_TXT, wraplength=460, justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        order = list(self.style_visible())
        vars_ = {}
        cnt = self.label(w, "", 9, C_SUB)

        def toggle(k):
            if vars_[k].get():
                if len(order) >= ONE_CLICK_SLOTS:
                    vars_[k].set(0)
                    cnt.config(text="已經 %d 個了，先取消一個再勾" % ONE_CLICK_SLOTS, fg=C_YELLOW)
                    return
                order.append(k)
            elif k in order:
                order.remove(k)
            cnt.config(text="已選 %d／%d" % (len(order), ONE_CLICK_SLOTS), fg=C_SUB)
        custom = self.custom_styles()
        for k, st in self.all_styles().items():
            v = tk.IntVar(value=1 if k in order else 0)
            vars_[k] = v
            tk.Checkbutton(w, text="%s%s　%s" % ("⭐ " if k in custom else "", k, st["desc"]), variable=v,
                           command=lambda kk=k: toggle(kk), bg=C_CARD, fg=C_TXT,
                           selectcolor=C_DEEP, activebackground=C_CARD, activeforeground=C_TXT, anchor="w",
                           font=(FONT, 9)).pack(fill="x", padx=12)
        cnt.config(text="已選 %d／%d" % (len(order), ONE_CLICK_SLOTS))
        cnt.pack(anchor="w", padx=12, pady=(6, 0))
        row = tk.Frame(w, bg=C_CARD)
        row.pack(fill="x", padx=12, pady=10)
        self.button(row, "✔ 好", lambda: (self.set_style_visible(order), w.destroy()), color=C_ACCENT, size=9).pack(side="right")
        self.button(row, "取消", w.destroy, size=9).pack(side="right", padx=6)
        return w

    # ---- 🔒 鎖住的旋鈕（降噪、去齒音、避讓）
    LOCK_NAMES = {"gate": "降噪", "deess": "去齒音", "duck": "避讓"}

    def _lock_var(self, k):
        return {"gate": self.gate, "deess": self.deess}.get(k) or self.polish[k]

    def _lock_box(self, parent, k):
        return tk.Checkbutton(parent, text="鎖", highlightthickness=0, variable=self.lock_on[k], command=lambda: self.on_lock(k),
                              bg=C_CARD, fg=C_TXT, selectcolor=C_DEEP, activebackground=C_CARD,
                              activeforeground=C_TXT, font=(FONT, 8), bd=0, padx=0, pady=0)

    def _enforce_locks(self):
        """鎖住的旋鈕：不管哪裡改到（一鍵、切效果、復原、場景），都還原成鎖住的值。"""
        for k, on in self.lock_on.items():
            var = self._lock_var(k)
            if on.get():
                lv = float(self.lock_val[k].get())
                if lv < 0:
                    lv = float(var.get())
                    self.lock_val[k].set(lv)
                if abs(float(var.get()) - lv) > 1e-9:
                    var.set(lv)

    def _refresh_gate_lock(self):
        for k, sc in self.lock_scales.items():
            try:
                sc.state(["disabled"] if self.lock_on[k].get() else ["!disabled"])
            except Exception:
                pass

    def on_lock(self, k):
        var = self._lock_var(k)
        self.lock_val[k].set(float(var.get()) if self.lock_on[k].get() else -1.0)
        self._refresh_gate_lock()
        self.schedule_save()
        if hasattr(self, "msg"):
            nm = self.LOCK_NAMES[k]
            self.msg.config(text=("🔒 %s已鎖住在 %.0f%%：所有效果都用這個，下次打開也一樣；一鍵、復原、載入設定都不會改到，按「鎖」才會解開。"
                                  % (nm, float(var.get()))) if self.lock_on[k].get() else "🔓 %s已解鎖。" % nm, fg=C_SUB)
        self.apply()

    def on_gate_lock(self):
        self.on_lock("gate")

    def _set_gate(self, v):
        if not self.gate_lock.get():
            self.gate.set(v)

    def _style_snapshot(self):
        sets = json.loads(json.dumps(self.polish_sets))
        sets[self.polish_group()] = self._polish_now()
        return dict(rv=[{k: r[k].get() for k in RV_FIELDS} for r in self.rv], sets=sets, gate=float(self.gate.get()), tone=self.tone.get(),
                    fx=(self.active_preset, self._fx_auto, self.el_style.get(), json.loads(json.dumps(self.fx_tweaks))))

    def _style_restore(self, snap):
        if "fx" in snap:                       # 一鍵換過效果：回到按之前的效果
            act, auto, el, tw = snap["fx"]
            self.el_style.set(el)
            self._style_applied = el
            for k in ("sing", "electro"):      # 一鍵只會動到這兩個的旋鈕，其他效果的細調不碰
                self.fx_tweaks.pop(k, None)
                if tw.get(k):
                    self.fx_tweaks[k] = dict(tw[k])
            self._store_tweaks()
            if act != self.active_preset:
                if act is None:
                    self.clear_fx()
                else:
                    self.preset(act)
            elif act is not None:
                for k, v in self.fx_values(act).items():
                    self.fxv[k].set(v)
            self._fx_auto = auto
        for r, d in zip(self.rv, snap["rv"]):
            for k, v in d.items():
                r[k].set(v)
        self.polish_sets["fx"] = dict(snap["sets"]["fx"])      # 一鍵只會動到效果那組；無效果自己那組之後調過的留著
        if self.polish_group() == "fx":
            self._polish_load(self.polish_sets["fx"])
        if "gate" in snap:
            self._set_gate(snap["gate"])
        self.tone.set(snap.get("tone", "原本"))

    def _style_tune_text(self, st):
        """這個一鍵的修音（給說明用）。"""
        if "tune_full" in st:
            return "照存的時候"
        return self.tune_text(st["tune"]) if "tune" in st else "不動"

    def _style_tune(self, st):
        """一鍵帶的修音。自己按了電音、電話、答錄機、機器人：照樣開著，不動。回傳有沒有動到。"""
        p, auto = self.active_preset, self._fx_auto
        if p in ("electro", "phone", "machine", "robot") and not auto:
            return False
        if "tune_full" in st:
            t = st["tune_full"]
            eff = t.get("eff") if t.get("eff") in ("sing", "electro") else "sing"
            if eff == "electro":
                self.el_style.set(t.get("el") if t.get("el") in EL_STYLES else "電音")
                self._style_applied = self.el_style.get()
            tw = {k: float(v) for k, v in dict(t.get("tweaks") or {}).items() if k in PRESETS[eff]}
            self.fx_tweaks.pop(eff, None)
            if tw:
                self.fx_tweaks[eff] = tw
            self._store_tweaks()
            if p != eff:
                self.preset(eff)
            else:
                for k, v in self.fx_values(eff).items():
                    self.fxv[k].set(v)
        elif "tune" in st:
            self.pick_tune(st["tune"])
        elif p is None:                        # 以前自己存的一鍵沒有修音：無效果時至少切到說話，才聽得到
            self.preset("talk")
        else:
            return False
        self._fx_auto = auto or self.active_preset != p      # 效果是一鍵換的，不是自己按的
        self._fx_auto_t = time.monotonic()
        return True

    def apply_style(self, name):
        """一鍵：整組換好（混響＋人聲質感＋修音＋黃金 EQ；按「↶ 復原」可以回到按之前）。"""
        st = self.all_styles().get(name)
        if st is None:
            return
        self._style_stack.append((self._style_now, self._style_snapshot()))   # 復原＝回到按這個之前
        del self._style_stack[:-20]
        moved = self._style_tune(st)           # 先換效果（人聲質感才會記到「效果」那組）
        if "rv_full" in st:                    # 自己存的：混響每個旋鈕照存的時候
            for r, d in zip(self.rv, st["rv_full"]):
                for k in RV_FIELDS:
                    if k in d:
                        r[k].set(d[k])
        else:
            layers = list(st["rv"]) + [None] * (len(self.rv) - len(st["rv"]))
            for r, lay in zip(self.rv, layers):
                if lay is None:
                    r["mix"].set(0)
                    continue
                t, mix, over = lay
                r["type"].set(t)
                for k, v in self.reverb_type_defaults(t).items():
                    r[k].set(round(v, 1))
                for k, v in over.items():
                    r[k].set(v)
                r["mix"].set(mix)
        pol = dict(st["polish"])
        pol.setdefault("warm", 0.0)            # 沒寫的＝不加（不會留著上一個一鍵的）
        self.tone.set(st.get("tone", "原本") if st.get("tone", "原本") in TONE_NAMES else "原本")
        if "deess" in st:
            pol["deess"] = st["deess"]
        if "gold" in st:                       # 內建的一鍵：配好的黃金 EQ（自己存的已經在 polish 裡）
            pol.update({"gold_" + k: st["gold"].get(k, 0) for k in GOLD_KEYS}, gold_on=1)
        if self.gold_off.get() and "gold_on" in pol:      # 自己關掉的：只換數值，不打開
            pol["gold_on"] = 0
        self._polish_load({k: float(v) for k, v in pol.items()})
        if "gate" in st:                       # 降噪是所有效果共用（鎖住就不動）
            self._set_gate(st["gate"])
        self._style_now = name
        self.apply()
        self._paint_styles()
        self.btn_style_undo.config(state="normal")
        p = self.active_preset
        t = ("「%s」照樣開著" % PRESET_NAMES[p].split(" ", 1)[1]) if not moved and p in ("electro", "phone", "machine", "robot") else "修音 " + self.tune_text(self.tune_now())
        t += "＋黃金 EQ" if self.gold_active() else "、黃金 EQ 關著" if self.gold_off.get() else ""
        self.msg.config(text="⚡ %s：%s。%s。" % (name, t, st["desc"]), fg=C_SUB)
        if hasattr(self, "mixer") and self.mixer.editing and self.mixer.editing[0] in ("rv", "polish"):
            self.mixer.open_editor(*self.mixer.editing)

    def undo_style(self):
        if not self._style_stack:
            return
        prev_name, snap = self._style_stack.pop()
        self._style_restore(snap)
        self._style_now = prev_name
        self.apply()
        self._paint_styles()
        if not self._style_stack:
            self.btn_style_undo.config(state="disabled")
        self.msg.config(text="↶ 已復原成按「一鍵」之前的樣子。", fg=C_SUB)
        if hasattr(self, "mixer") and self.mixer.editing and self.mixer.editing[0] in ("rv", "polish"):
            self.mixer.open_editor(*self.mixer.editing)

    # ---- 我的設定（自己取名字的存檔）
    def scene_snapshot(self):
        return dict(active=self.active_preset, el_style=self.el_style.get(),
                    tweaks=json.loads(json.dumps(self.fx_tweaks)),
                    reverb=[{k: r[k].get() for k in RV_FIELDS} for r in self.rv],
                    deess=float(self.deess.get()),
                    polish={k: float(self.polish[k].get()) for k in POLISH},
                    polish_sets=json.loads(json.dumps(dict(self.polish_sets, **{self.polish_group(): self._polish_now()}))),
                    gate=float(self.gate.get()), tone=self.tone.get())

    def _store_scenes(self):
        self.scenes_var.set(json.dumps(self.scenes, ensure_ascii=False))
        self.schedule_save()

    def save_scene(self, name=None):
        if name is None:
            name = simpledialog.askstring("存成我的設定", "幫目前這組聲音取個名字（例如：怕怕專屬一、怕怕說唱）：\n"
                                          "會存：效果、所有細調、混響、去齒音（不會動到變聲開關和音量）", parent=self.root)
        if not name or not name.strip():
            return
        name = name.strip()[:20]
        if name in self.scenes and not messagebox.askyesno("已經有這個名字", "「%s」已經存在，要用目前的設定覆蓋嗎？" % name):
            return
        self.scenes[name] = self.scene_snapshot()
        self.current_scene = name
        self._store_scenes()
        self.refresh_scene_bar()
        self.msg.config(text="已存成「%s」，之後按上面的按鈕就能一鍵切回來。" % name, fg=C_SUB)

    def load_scene(self, name):
        s = self.scenes.get(name)
        if not s:
            return
        self.fx_tweaks = json.loads(json.dumps(s.get("tweaks", {})))
        self._store_tweaks()
        st = s.get("el_style", "電音")
        self.el_style.set(st if st in EL_STYLES else "電音")
        self._style_applied = self.el_style.get()
        for i, rr in enumerate(s.get("reverb", [])[:3]):
            for k in RV_FIELDS:
                if k in rr:
                    self.rv[i][k].set(rr[k])
        self.deess.set(s.get("deess", self.deess.get()))
        for k, v in dict({"warm": 0.0}, **s.get("polish", {})).items():      # 舊的存檔沒有「溫暖」「音色」：當作沒加
            if k in self.polish:
                self.polish[k].set(v)
        self.tone.set(s.get("tone", "原本") if s.get("tone", "原本") in TONE_NAMES else "原本")
        if "gate" in s:
            self._set_gate(s["gate"])
        if isinstance(s.get("polish_sets"), dict):
            old = {"warm": 0.0}
            if isinstance(s.get("gold"), dict):       # 第 93 版的存檔：黃金 EQ 還是全部共用 → 兩組都放一樣的。更早的沒有黃金 EQ：不動現在的
                old.update({"gold_" + k: float(s["gold"].get(k, 0)) for k in GOLD_KEYS}, gold_on=int(s.get("gold_on", 0)))
            for g in ("dry", "fx"):
                self.polish_sets[g].update({k: float(v) for k, v in dict(old, **s["polish_sets"].get(g, {})).items() if k in self.polish_sets[g]})
        else:   # 舊的存檔：只有一組，當作「效果共用」那組
            self.polish_sets["fx"] = self._polish_now()
        self._polish_group = None       # 依下面選的效果載入對應那組
        act = s.get("active")
        if act in PRESETS:
            self.active_preset = None
            self.preset(act)
        else:
            self.clear_fx()
        self.current_scene = name
        self.refresh_scene_bar()
        if hasattr(self, "mixer") and self.mixer.editing and self.mixer.editing[0] == "rv":
            self.mixer.open_editor("rv", self.mixer.editing[1])
        self.msg.config(text="已切換到「%s」。" % name, fg=C_SUB)

    def load_scene_index(self, i):
        names = list(self.scenes)
        if i < len(names):
            self.load_scene(names[i])

    def rename_scene(self, name):
        new = simpledialog.askstring("改名", "「%s」要改成什麼名字？" % name, initialvalue=name, parent=self.root)
        if not new or not new.strip() or new.strip() == name:
            return
        new = new.strip()[:20]
        if new in self.scenes:
            messagebox.showinfo("改名", "已經有「%s」了。" % new)
            return
        self.scenes = {(new if k == name else k): v for k, v in self.scenes.items()}
        if self.current_scene == name:
            self.current_scene = new
        self._store_scenes()
        self.refresh_scene_bar()

    def delete_scene(self, name):
        if not messagebox.askyesno("刪除", "確定要刪除「%s」嗎？" % name):
            return
        self.scenes.pop(name, None)
        if self.current_scene == name:
            self.current_scene = None
        self._store_scenes()
        self.refresh_scene_bar()

    def scene_menu(self, name, event):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="用目前的設定覆蓋「%s」" % name, command=lambda: self._overwrite_scene(name))
        m.add_command(label="改名", command=lambda: self.rename_scene(name))
        m.add_command(label="刪除", command=lambda: self.delete_scene(name))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _overwrite_scene(self, name):
        self.scenes[name] = self.scene_snapshot()
        self.current_scene = name
        self._store_scenes()
        self.refresh_scene_bar()

    def refresh_scene_bar(self):
        bar = self.scene_bar
        for w in bar.winfo_children():
            w.destroy()
        self.scene_btns = {}
        info = getattr(self, "_update_info", None)
        if hasattr(self, "btn_update"):
            uc = C_YELLOW if info else C_BTN
            self.btn_update.config(text=("⬆ 有新版" if info else "⬆ 檢查更新"), bg=uc, activebackground=uc,
                                   fg="#1b1b1b" if info else C_TXT)
        if not self.scenes:                # 沒存過「我的設定」：整條不出現（要存在一鍵「更多 ▾」裡）
            bar.pack_forget()
            return
        if not bar.winfo_manager():
            bar.pack(fill="x", before=self.nb)
        tk.Label(bar, text="💾 我的設定", bg=bar["bg"], fg=C_ACCENT, font=(FONT, 9, "bold")).pack(side="left", padx=(0, 8))
        for n, name in enumerate(self.scenes):
            on = name == self.current_scene
            c = C_ACCENT if on else C_BTN
            txt = ("F%d " % (n + 1) if n < 8 else "") + name
            b = tk.Button(bar, text=txt, command=lambda k=name: self.load_scene(k), bg=c, fg="white" if on else C_TXT,
                          activebackground=c, relief="flat", font=(FONT, 9, "bold"), cursor="hand2", bd=0, padx=8, pady=2)
            b.pack(side="left", padx=2)
            b.bind("<Button-3>", lambda e, k=name: self.scene_menu(k, e))
            self.scene_btns[name] = b
        tk.Button(bar, text="＋ 存目前設定", command=self.save_scene, bg="#2c4a63", fg=C_TXT, activebackground="#2c4a63",
                  relief="flat", font=(FONT, 9, "bold"), cursor="hand2", bd=0, padx=8, pady=2).pack(side="left", padx=(8, 4))
        tk.Label(bar, text="按一下＝切換，右鍵＝覆蓋／改名／刪除", bg=bar["bg"], fg=C_SUB, font=(FONT, 8)).pack(side="left")

    def on_personal(self):
        if self.personal.get():
            self.card.set(1)
        self.apply()

    def toggle_card(self):
        if self.card.get():
            if self.personal.get() and not messagebox.askyesno("關閉變聲", "關閉後直播會出現你的原音。\n確定要關閉嗎？"):
                return
            self.card.set(0)
        else:
            self.card.set(1)
        self.apply()

    @staticmethod
    def _ms(v):
        return ("%.1f" % v).rstrip("0").rstrip(".")

    def _devmode_text(self, e):
        """Windows 實際給的模式：🎤／🎧 是獨佔、快速共用還是一般共用、每幾 ms；再加一句耳機怎麼不用獨佔也變快。問不到就空白。"""
        dt = getattr(e, "dev_timing", None)
        if not dt or not getattr(e, "running", False):
            return ""
        parts, hint = [], ""
        same = (not bool(e.separate)) if hasattr(e, "separate") else self._same_card()    # 同一張卡：沒有獨佔可以勾
        for key, icon, excl in (("in", "🎤", bool(getattr(e, "in_exclusive", False))),
                                ("mon", "🎧", bool(getattr(e, "mon_exclusive", False)))):
            per, mn, rate = dt.get(key, (0, 0, 0))
            if per <= 0:
                continue
            kind = "獨佔" if excl else ("快速共用" if per < 9.5 else "一般共用")
            t = "%s %s %s ms" % (icon, kind, self._ms(per))
            if rate and abs(rate - 48000) > 1:
                t += "・%d Hz" % round(rate)
            if key == "in" and not excl and per >= 9.5 and not same:
                t += "（勾🎤麥克風獨佔可再快）"
            parts.append(t)
            if key == "mon" and not excl:
                who = "這張卡（耳機和麥克風）" if same else "耳機"
                if per < 9.5:
                    hint = "→ 不用獨佔也很快" if same else "→ 耳機不用獨佔也很快"
                elif 0 < mn < 9.5:
                    hint = ("→ 把%s的格式改成 48000 Hz，不用獨佔也能變快" % who if rate and abs(rate - 48000) > 1
                            else "→ 這張卡最快可到 %s ms，這次沒拿到，重開調音台再看看" % self._ms(mn))
                elif mn >= 9.5:
                    hint = ("→ 這個驅動共用最快就是 %s ms；要更快得換 Windows 內建驅動" % self._ms(mn) if same
                            else "→ 這個驅動共用最快就是 %s ms；要不獨佔又快，得換 Windows 內建驅動" % self._ms(mn))
        if not parts:
            return ""
        return "Windows 給的：" + "｜".join(parts) + ("　" + hint if hint else "")

    def _write_status(self, e):
        """開始 8 秒後把「實際開成什麼模式」寫進設定資料夾的 status.json；之後每分鐘記一行聲音順不順（只留最近 3 小時）。
        查「啵」「沙沙」不用再猜、不用截圖。沒有錄音、沒有密碼。"""
        import time
        now, t0 = time.time(), getattr(self, "_started_at", 0)
        if now - t0 < 8:
            return
        first = getattr(self, "_status_for", None) != t0
        if not first and now - self._status_t < 60:
            return
        if first:
            self._status_for, self._status_log = t0, []
        self._status_t = now
        try:
            ml = getattr(e, "mon_latency_ms", None)
            d = dict(time=datetime.datetime.now().isoformat(timespec="seconds"), version=updater.VERSION,
                     started=datetime.datetime.fromtimestamp(t0).isoformat(timespec="seconds") if t0 else "",
                     mic=self.dev_in.get(), headphone=self.dev_mon.get(), stream=self.dev_out.get(), backing=self.dev_bgm.get(),
                     separate=bool(getattr(e, "separate", False)), mic_exclusive_wanted=bool(self.in_excl.get()),
                     mic_exclusive=bool(getattr(e, "in_exclusive", False)), exclusive_errors=list(getattr(e, "excl_errors", ())),
                     windows_says=getattr(e, "excl_probe", None), timing=getattr(e, "dev_timing", None),
                     latency_ms=round(float(e.latency_ms if ml is None else ml), 1), pops=int(getattr(e, "mon_underruns", 0)),
                     monlat=float(self.g_monlat.get()), mode=self._devmode_text(e))
            if hasattr(e, "health"):
                h = e.health()
                d["health"] = h
                self._status_log.append([datetime.datetime.now().strftime("%H:%M")] + [h[k][q] for k in ("headphone", "stream", "backing") for q in ("patched", "broke")]
                                        + [h["mic_peak"], h["mic_floor_db"], h["limit_stream_db"], h["limit_headphone_db"], d["latency_ms"], self.active_preset or "", self._style_now or ""])
                del self._status_log[:-180]
                d["log_columns"] = "時間, 耳機補/斷, 直播補/斷, 伴奏補/斷（累計）, 麥克風最大, 底噪dB, 防破音最多壓dB 直播/耳機, 延遲ms, 效果, 一鍵"
                d["log"] = self._status_log
            p = os.path.join(data_dir(), "status.json")
            t = json.dumps({k: v for k, v in d.items() if k != "log"}, ensure_ascii=False, indent=1)
            if "log" in d:                     # 一分鐘一行，好讀
                t = t[:-2] + ',\n "log": [\n  ' + ",\n  ".join(json.dumps(r, ensure_ascii=False) for r in d["log"]) + "\n ]\n}"
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                f.write(t)
            os.replace(p + ".tmp", p)
        except Exception:
            log_error(traceback.format_exc())

    def _show_devhint(self, full):
        """耳機還能更快、而且她自己就能做的（改格式、重開一次）才在主畫面提醒一句；其他的看「進階設定」。"""
        t = full.split("　→ ", 1)[1] if "　→ " in full and ("改成 48000" in full or "重開調音台" in full) else ""
        if t:
            self._set_text(self.lbl_devhint, "💡 " + t)
        if bool(t) != bool(self.lbl_devhint.winfo_manager()):
            if t:
                self.lbl_devhint.pack(fill="x")
            else:
                self.lbl_devhint.pack_forget()

    # 獨佔沒成功的原因（miniaudio 錯誤碼 → 白話）
    EXCL_WHY = {-19: "被別的程式用著", -202: "Windows 或這張卡的驅動不給", -6: "Windows 沒允許獨佔",
                -200: "這張卡獨佔時不支援這個格式", -2: "這張卡不支援這麼小的緩衝"}

    def _excl_why(self, code):
        if not code:
            return ""
        return "（%s）" % self.EXCL_WHY.get(int(code), "錯誤 %d" % int(code))

    # Windows 的原始回答（HRESULT）
    HR_ACCESS = -2147024891          # E_ACCESSDENIED：要系統管理員才能改
    HR_NOT_ALLOWED = -2004287474     # AUDCLNT_E_EXCLUSIVE_MODE_NOT_ALLOWED：沒勾「允許應用程式取得此裝置的獨佔控制」
    HR_IN_USE = -2004287478          # AUDCLNT_E_DEVICE_IN_USE：別的程式正在用
    HR_BAD_FORMAT = -2004287480      # AUDCLNT_E_UNSUPPORTED_FORMAT：這個格式不能獨佔（引擎已經自己換過別的格式試了）
    HR_CANCELLED = 1223              # ERROR_CANCELLED：Windows 問「是否允許」時按了「否」

    def _excl_state(self):
        """勾了獨佔但沒成功的：[{which 0 麥克風, name, page, err, off, busy, fmt, fixable, dev}]
        off＝Windows 沒勾「允許獨佔」；busy＝別的程式在用；fixable＝PAPA 可以幫她把 Windows 那兩個勾打開。"""
        e = self.eng
        if not hasattr(e, "excl_errors") or not getattr(e, "separate", False) or not getattr(e, "running", False):
            return []
        ie = e.excl_errors[0]
        probe = getattr(e, "excl_probe", None) or {}
        out = []
        for which, key, want, err, name, page, dev in ((0, "in", self.in_excl.get(), ie, "麥克風", "錄製", self.dev_in.get()),):
            if not (want and err):
                continue
            allow, prio, hr = probe.get(key, (-1, -1, 0))
            off = allow == 0 or hr == self.HR_NOT_ALLOWED
            busy = not off and (err == -19 or hr == self.HR_IN_USE)
            fmt = not off and not busy and (hr == self.HR_BAD_FORMAT or (err == -202 and allow == 1 and hr >= 0))
            out.append(dict(which=which, name=name, page=page, err=err, off=off, busy=busy, fmt=fmt,
                            fixable=off or (busy and prio == 0), dev=dev))
        return out

    def _excl_tip(self):
        """勾了獨佔但沒成功：告訴她原因和怎麼做（已自動改用一般模式，聲音照常）；Windows 擋住的，出現「🔓 幫我打開」。"""
        items = self._excl_state()
        tips = []
        for x in items:
            name, page = x["name"], x["page"]
            if x["off"]:
                tips.append("%s獨佔沒成功：Windows 沒勾這個%s的「允許應用程式取得此裝置的獨佔控制」。"
                            "按「🔓 幫我打開」，PAPA 會自己改好、自己重開聲音。" % (name, name))
            elif x["busy"] and x["fixable"]:
                tips.append("%s獨佔沒成功：有別的程式正在用這個%s，Windows 又沒讓獨佔優先。按「🔓 幫我打開」讓 PAPA 優先"
                            "（直接用這個%s的其他程式會被擠掉；直播 App 走虛擬線不受影響）。" % (name, name, name))
            elif x["busy"]:
                tips.append("%s獨佔沒成功：有別的程式正在用這個%s（例如 LINE、Discord、雷電、瀏覽器、錄音程式，或 Windows「%s」裡這個裝置勾了「聆聽此裝置」）。"
                            "把那個程式關掉或改用別的裝置，再按停止 → 開始。" % (name, name, page))
            elif x["fmt"]:
                tips.append("%s獨佔沒成功：Windows 有允許，但 PAPA 把常用的格式都試過了，這張卡的驅動都不給獨佔（不是你設定錯）。"
                            "已自動改用一般模式，聲音照常；「%s獨佔」可以不用勾。" % (name, name))
            elif x["err"] in (-202, -6):
                tips.append("%s獨佔沒成功：Windows 沒允許獨佔。控制台「聲音」→「%s」→ 對這個裝置按右鍵「內容」→「進階」→"
                            " 勾「允許應用程式取得此裝置的獨佔控制」，再按停止 → 開始。" % (name, page))
            else:
                tips.append("%s獨佔沒成功%s，已自動改用一般模式（聲音照常）。" % (name, self._excl_why(x["err"])))
        if tips:
            self.msg.config(text="⚠ " + "\n⚠ ".join(tips), fg=C_YELLOW)
        fix = [x for x in items if x["fixable"]]
        self._show_excl_fix("🔒 Windows 不讓 PAPA 獨佔" + "、".join("%s「%s」" % (x["name"], x["dev"]) for x in fix) if fix else "")

    def _show_excl_fix(self, text):
        """聲音管道裡那條「🔓 幫我打開」：有字就出現，空字串就收起來。"""
        if not hasattr(self, "excl_fix_row"):
            return
        show = bool(text)
        if show:
            self._set_text(self.lbl_excl_fix, text)
        if show != self._excl_fix_shown:
            self._excl_fix_shown = show
            if show:
                self.excl_fix_row.pack(fill="x", pady=(4, 0))
            else:
                self.excl_fix_row.pack_forget()

    def _excl_offer(self):
        """勾了獨佔、Windows 卻擋住：直接問她要不要讓 PAPA 幫忙打開（同一個裝置，這次開著 PAPA 只問一次）。"""
        fix = [x for x in self._excl_state() if x["fixable"]]
        new = [x for x in fix if (x["which"], x["dev"]) not in self._excl_asked]
        if not new or self._excl_busy:
            return
        self._excl_asked.update((x["which"], x["dev"]) for x in new)
        what = "、".join("%s「%s」" % (x["name"], x["dev"]) for x in new)
        if messagebox.askyesno("幫你打開獨佔", "Windows 現在不讓 PAPA 獨佔%s。\n\n要讓 PAPA 幫你打開嗎？\n\n"
                               "（就是幫你勾控制台裡的「允許應用程式取得此裝置的獨佔控制」。Windows 如果跳出「要允許此 App 變更您的裝置嗎？」，"
                               "按「是」就好；改完 PAPA 會自己重開聲音。）" % what):
            self.fix_exclusive()

    def fix_exclusive(self):
        """「🔓 幫我打開」：先自己改（PAPA 有系統管理員權限時直接成功）；不夠權限就開系統管理員小幫手（Windows 會問一次）。
        改過了還是不行：請她自己勾，並幫她打開 Windows 的聲音設定。"""
        e = self.eng
        fix = [x for x in self._excl_state() if x["fixable"]]
        if not fix or self._excl_busy or not hasattr(e, "allow_exclusive"):
            return
        done, need, bad = [], [], []
        for x in fix:
            k = (x["which"], x["dev"])
            if k in self._excl_tried:                 # 改過了還是被擋：換她自己勾
                bad.append(x)
                continue
            self._excl_tried.add(k)
            try:
                hr = int(e.allow_exclusive(x["which"]))
            except Exception:
                log_error(traceback.format_exc())
                hr = -1
            if hr >= 0:
                done.append(x)
                continue
            dev_id = e.endpoint_id(x["which"]) if hr == self.HR_ACCESS else ""
            if dev_id:
                need.append((x, dev_id))              # 權限不夠：交給系統管理員小幫手
            else:
                bad.append(x)
        if not need:
            self._excl_done(bool(done), bad)
            return
        self._excl_busy = True
        self.btn_excl_fix.config(state="disabled")
        self.msg.config(text="🔓 正在請 Windows 允許…如果跳出「要允許此 App 變更您的裝置嗎？」，請按「是」。", fg=C_YELLOW)
        res = {}

        def work():
            res["r"] = run_elevated(["--allow-excl"] + [i for _, i in need])

        import threading
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if "r" not in res:
                self.root.after(150, poll)
                return
            self._excl_busy = False
            self.btn_excl_fix.config(state="normal")
            started, code = res["r"]
            if not started and code == self.HR_CANCELLED:
                for x, _ in need:                     # 她按了「否」：下次按「幫我打開」可以再問一次
                    self._excl_tried.discard((x["which"], x["dev"]))
                self.msg.config(text="沒有改：Windows 問「是否允許」時按了「否」。要的話再按一次「🔓 幫我打開」。", fg=C_YELLOW)
                if done:
                    self._excl_done(True, bad)
                return
            ok = started and code == 0
            self._excl_done(ok or bool(done), bad + ([] if ok else [x for x, _ in need]))
        self.root.after(150, poll)

    def _excl_done(self, changed, failed):
        if changed:
            self._excl_fixed = not failed               # 重開聲音後，獨佔成功就跟她說一聲
            if self.eng.running:
                self.restart_engine()                   # 重開才會用新的設定再試一次獨佔
        if failed:
            x = failed[0]
            self.msg.config(text="⚠ %s沒辦法自動打開。請在控制台「聲音」→「%s」→ 這個裝置按右鍵「內容」→「進階」→ 勾「允許應用程式取得此裝置的獨佔控制」"
                                 "和「獨佔模式應用程式優先」→ 確定，再按停止 → 開始。（已經幫你打開聲音設定了）"
                                 % ("、".join(f["name"] for f in failed), x["page"]), fg=C_YELLOW)
            open_sound_panel(x["which"])

    def on_in_excl(self):
        self.schedule_save()
        if hasattr(self.eng, "set_engine"):
            self.eng.set_engine("in_excl", 1.0 if self.in_excl.get() else 0.0)
        self.msg.config(text=("🎤 麥克風獨佔開：這支麥克風只給調音台用（直播 App 走虛擬線不受影響；LINE、Discord 等直接用這支麥克風的會收不到），延遲再少一點。"
                              if self.in_excl.get() else "🎤 麥克風獨佔關：其他程式也可以直接用這支麥克風了。"), fg=C_SUB)
        if self.eng.running:
            self.restart_engine()

    def _vpos_text(self):
        p = getattr(self.eng, "bgm_vocal_pos", None)
        if not p or not self.eng.running:
            return ""
        bal, corr = p
        side = "正中間" if abs(bal) < 0.06 else ("偏右 %d%%" % round(bal * 100) if bal > 0 else "偏左 %d%%" % round(-bal * 100))
        hint = "很適合去人聲" if corr > 0.8 and abs(bal) < 0.15 else ("去得掉一部分" if corr > 0.5 else "左右差很多，可能去不乾淨")
        return "伴奏人聲：%s｜左右相像 %d%%（%s）" % (side, round(max(0.0, corr) * 100), hint)

    def auto_vocal_pos(self):
        p = getattr(self.eng, "bgm_vocal_pos", None)
        if not p or not self.eng.running:
            self.msg.config(text="🎯 先按「開始」並播放伴奏，我才聽得到原唱在哪。", fg=C_SUB)
            return
        bal, corr = p
        pan = 2 * bal / (1 + bal) if bal >= 0 else 2 * bal / (1 - bal)   # 左右大小比 → 交叉相減剛好消掉的位置
        self.vc_pan.set(round(max(-1.0, min(1.0, pan)) * 100))
        if not self.vocal_cut.get():
            self.vocal_cut.set(1)
        self.apply()
        self.msg.config(text="🎯 已把原唱位置設到 %+d（照伴奏過去幾秒聽到的）。不夠乾淨可以左右微調。" % round(float(self.vc_pan.get())), fg=C_SUB)

    def toggle_vocal_cut(self):
        self.vocal_cut.set(0 if self.vocal_cut.get() else 1)
        if hasattr(self, "msg"):
            self.msg.config(text="🎤 去人聲開：伴奏裡站在正中間的原唱會被消掉（左右聲道不一樣的伴奏、原唱的回音可能留一點點）。"
                            if self.vocal_cut.get() else "🎤 去人聲關：伴奏恢復原本。", fg=C_SUB)
        self.apply()

    def toggle_bgm(self):
        self.bgm_on.set(0 if self.bgm_on.get() else 1)
        self.apply()

    def refresh_buttons(self):
        on = bool(self.card.get())
        c = C_PINK if on else (C_YELLOW if self.personal.get() else C_BTN)
        if self.personal.get():
            txt = "🔒 變聲：開（專屬）" if on else "⚠ 變聲關＝原音！"
        else:
            txt = "🎭 變聲：開" if on else "🎭 變聲：關（原聲）"
        self.btn_card.config(text=txt,
                             bg=c, activebackground=c, fg=C_DARKTXT if on else (C_DARKTXT if self.personal.get() else C_TXT))
        b = bool(self.bgm_on.get())
        c = C_GREEN if b else C_BTN
        self.btn_bgm.config(text="🎵 伴奏：開" if b else "🔇 伴奏：關", bg=c, activebackground=c,
                            fg=C_DARKTXT if b else C_TXT)
        v = bool(self.vocal_cut.get())
        c = C_YELLOW if v else C_BTN
        self.btn_vcut.config(text="🎤 去人聲：開" if v else "🎤 去人聲", bg=c, activebackground=c, fg=C_DARKTXT if v else C_TXT)
        if hasattr(self, "vcut_row") and v != self._vcut_shown:      # 去人聲的細調：只在打開時出現
            self._vcut_shown = v
            if v:
                self.vcut_row.pack(fill="x", pady=(4, 0))
            else:
                self.vcut_row.pack_forget()
        pb = self.active_preset in ("electro", "sing")              # 唱的音 → 送出去的音：電音、自然修音才有用
        if hasattr(self, "pitch_box") and pb != self._pitch_shown:
            self._pitch_shown = pb
            if pb:
                self.pitch_box.pack(side="left", fill="y")
            else:
                self.pitch_box.pack_forget()
        if hasattr(self, "listen_btns"):
            for m, lb in enumerate(self.listen_btns):
                sel = int(self.listen.get()) == m
                lc = (C_ACCENT if m == 0 else C_YELLOW) if sel else C_BTN
                lb.config(bg=lc, activebackground=lc, fg=("white" if m == 0 else C_DARKTXT) if sel else C_TXT)
        self._refresh_tune()
        gon = self.gold_active()
        c = C_YELLOW if gon else C_BTN
        self.btn_gold.config(bg=c, activebackground=c, fg=C_DARKTXT if gon else C_TXT)
        self.gold_tip.config(text="黃金 EQ：開。按一下關掉（數值會留著），可以馬上比較" if gon else "黃金 EQ：關。按一下打開；還沒調過會先帶你去調"
                             if self.active_preset is None else "黃金 EQ：關。按一下打開。一鍵會帶適合的，自己關掉的話一鍵就不會再打開")
        none = self.active_preset is None
        c = C_ACCENT if none else C_BTN
        self.btn_none.config(bg=c, activebackground=c, fg="white" if none else C_TXT)
        voice = "變聲" if on else ("⚠ 原音" if self.personal.get() else "原聲")
        fxname = PRESET_NAMES[self.active_preset].split(" ", 1)[1] if self.active_preset else "無效果"
        extra = ""
        if self.active_preset == "electro":
            extra = "（%s）" % self.el_style.get()
        col = ""
        self.now_label.config(text="現在送出去的聲音 ＝ %s ＋ %s%s%s" % (voice, fxname, extra, col))
        mark = lambda ok: "✅" if ok else "⬜"
        kind = {"talk": "說話", "sing": "自然修音", "electro": "電音（%s）" % self.el_style.get(),
                "phone": "電話", "machine": "答錄機", "robot": "機器人"}
        sc = ("　💾 " + self.current_scene) if self.current_scene else ""
        self.st_funcs.config(text="%s 變聲　%s %s　%s 伴奏%s" % (
            mark(on), mark(self.active_preset is not None),
            kind.get(self.active_preset, "無效果"), mark(bool(self.bgm_on.get())), sc),
            fg=C_SUB if (on or not self.personal.get()) else C_YELLOW)
        for k, btn in self.preset_btns.items():
            c = C_ACCENT if self.active_preset == k else C_BTN
            btn.config(bg=c, activebackground=c, fg="white" if self.active_preset == k else C_TXT)
        self.btn_play_wet.config(text="■ 停止" if self.eng.playing else "▶ 聽")

    # ------------------------------------------------------------ 錄音
    def toggle_rec(self):
        if not self.eng.running:
            messagebox.showinfo("錄音", "請先按「開始」。")
            return
        if self.eng.recording:
            self._take_rollover()                          # 錄超過 5 分鐘：前面錄滿的那段先放進清單
            secs = self.eng.stop_recording()
            self.btn_rec.config(text="● 錄音", bg=C_BTN, activebackground=C_BTN)
            wet, dry = self.eng.get_recording("wet"), self.eng.get_recording("dry")
            if wet is None or len(wet) == 0:
                self.rec_label.config(text="沒有錄到聲音")
                return
            voice, bgm = self.eng.get_recording("voice"), self.eng.get_recording("bgm")
            if hasattr(self.eng, "rec_release"):
                self.eng.rec_release()                     # 引擎裡那份已經拿出來了：放掉記憶體
            name = self._add_take(dict(wet=wet, dry=dry, voice=voice, bgm=bgm), secs)
            self.rec_label.config(text="已暫存「%s」，可以再錄下一段" % name.split("　")[0])
        else:
            if self.eng.playing:
                self.eng.stop_play()
            self.eng.start_recording()
            self.btn_rec.config(text="■ 停止錄音", bg="#d9534f", activebackground="#d9534f")

    def _add_take(self, d, secs, cont=False):
        self._take_no += 1
        name = "第 %d 段　%s　%s%s" % (self._take_no, datetime.datetime.now().strftime("%H:%M:%S"), fmt_time(secs),
                                     "（滿 5 分鐘自動接下一段）" if cont else "")
        mk = lambda a: None if a is None else Stem(a)
        self.takes.append(dict(name=name, no=self._take_no, wet=mk(d["wet"]), dry=mk(d["dry"]), voice=mk(d.get("voice")),
                               bgm=mk(d.get("bgm")), secs=secs, trim=float(self.bgm_trim.get()), saved=False))
        while len(self.takes) > 30:                    # 最多暫存 30 段，太舊的自動移除
            self._drop_take(self.takes.pop(0))
        self._limit_take_ram()
        self.refresh_takes(select=len(self.takes) - 1)
        return name

    def _drop_take(self, t):
        for k in ("wet", "dry", "voice", "bgm"):
            if isinstance(t.get(k), Stem):
                t[k].drop()

    def _limit_take_ram(self):
        """暫存清單太佔記憶體時，把最舊的幾段搬到暫存資料夾（電腦記憶體不會被錄音吃光 → 直播不會卡）。"""
        stems = [t[k] for t in self.takes for k in ("wet", "dry", "voice", "bgm") if isinstance(t.get(k), Stem)]
        total = sum(x.ram for x in stems)
        for x in stems:                                # 由舊到新
            if total <= TAKE_RAM_MB * 1024 * 1024:
                break
            r = x.ram
            try:
                x.spill()
                total -= r
            except Exception:
                log_error(traceback.format_exc())
                break

    def _take_rollover(self):
        """錄滿 5 分鐘時引擎會無縫接著錄：把錄滿的那段拿出來放進清單。"""
        d = self.eng.take_done() if hasattr(self.eng, "take_done") else None
        if d and len(d.get("wet", [])):
            self._add_take(d, len(d["wet"]) / engine.SR, cont=True)

    def refresh_takes(self, select=None):
        self.take_list.delete(0, "end")
        for t in self.takes:
            self.take_list.insert("end", t["name"])
        if select is not None and self.takes:
            self.take_list.selection_clear(0, "end")
            self.take_list.selection_set(select)
            self.take_list.see(select)
        if hasattr(self, "seek"):
            self._seek_reset()

    def selected_take(self):
        sel = self.take_list.curselection()
        if sel:
            return sel[0]
        return len(self.takes) - 1 if self.takes else None

    def take_mix(self, t):
        """錄音的直播聲音：如果錄的時候人聲、伴奏有分開存，就照「目前」的伴奏對齊重新混（播放中拉對齊會即時改變）。"""
        import numpy as np
        if t.get("voice") is None or t.get("bgm") is None or len(t["voice"]) == 0 or len(t["voice"]) != len(t["bgm"]):
            return stem(t, "wet")
        d = int(round((float(self.bgm_trim.get()) - float(t.get("trim", 0.0))) * engine.SR / 1000.0))
        if d == 0:
            return stem(t, "wet")
        v, b = stem(t, "voice"), stem(t, "bgm")
        n = len(b)
        if d > 0:
            b2 = np.concatenate((np.zeros(min(d, n), np.float32), b[:max(0, n - d)]))
        else:
            b2 = np.concatenate((b[min(-d, n):], np.zeros(min(-d, n), np.float32)))
        m = v.astype(np.float32) + b2.astype(np.float32)
        pk = float(np.max(np.abs(m))) if len(m) else 0.0
        return m / pk * 0.98 if pk > 0.98 else m

    def play(self, which="wet"):
        import time
        if self.eng.playing:
            self.eng.stop_play()
            self._play_which = None
            self._play_take = None
            self.refresh_buttons()
            return
        if self.eng.recording:
            self.toggle_rec()
        i = self.selected_take()
        if i is None:
            messagebox.showinfo("聽錄音", "還沒有錄音。")
            return
        data = self.take_mix(self.takes[i]) if which == "wet" else stem(self.takes[i], which)
        start = int(max(0.0, float(self.seek_var.get())) * engine.SR) if getattr(self, "_seek_take", None) == i else 0
        if start >= len(data) - 480:
            start = 0
        if not self.eng.play_array(data[start:]):
            messagebox.showinfo("聽錄音", "請先按「開始」才能在耳機播放。")
            return
        self._play_which = which
        self._play_take = (i, time.time(), start)
        self.rec_label.config(text="播放中：" + self.takes[i]["name"] + "（可以邊聽邊拉「伴奏對齊」）")
        self.refresh_buttons()

    def on_trim(self):
        self.apply()
        if getattr(self, "_play_take", None) is not None and self.eng.playing:
            if getattr(self, "_replay_job", None):
                self.root.after_cancel(self._replay_job)
            self._replay_job = self.root.after(150, self._replay_from_pos)

    def _replay_from_pos(self):
        """播放中改了對齊：從目前播到的位置，用新的對齊繼續播。"""
        import time
        self._replay_job = None
        pt = getattr(self, "_play_take", None)
        if pt is None or not self.eng.playing:
            return
        i, t0, off = pt
        if i >= len(self.takes) or self._play_which != "wet":
            return
        pos = off + int((time.time() - t0) * engine.SR)
        mix = self.take_mix(self.takes[i])
        if pos < len(mix) - 480:
            self.eng.play_array(mix[pos:])
            self._play_take = (i, time.time(), pos)

    # ---- 錄音的進度條（可以拉到想聽的地方）
    def _seek_reset(self):
        i = self.selected_take()
        self._seek_take = i
        secs = self.takes[i]["secs"] if i is not None and i < len(self.takes) else 0
        self.seek.config(to=max(0.1, secs))
        self.seek_var.set(0.0)
        self._set_text(self.seek_lbl, "0:00 / %s" % fmt_time(secs))

    def _play_now_pos(self):
        import time
        pt = getattr(self, "_play_take", None)
        if pt is None or not self.eng.playing:
            return None
        i, t0, off = pt
        return i, (off + (time.time() - t0) * engine.SR) / engine.SR

    def _tick_seek(self):
        if not hasattr(self, "seek") or self._seeking:
            return
        p = self._play_now_pos()
        if p is None:
            return
        i, sec = p
        if getattr(self, "_seek_take", None) != i:
            self.take_list.selection_clear(0, "end"); self.take_list.selection_set(i)
            self._seek_reset()
        secs = self.takes[i]["secs"] if i < len(self.takes) else 0
        self.seek_var.set(min(sec, secs))
        self._set_text(self.seek_lbl, "%s / %s" % (fmt_time(sec), fmt_time(secs)))

    def _seek_done(self):
        """放開進度條：播放中就從那裡接著播；沒在播就記住，按「聽」從那裡開始。"""
        import time
        self._seeking = False
        i = self.selected_take()
        if i is None:
            return
        if getattr(self, "_seek_take", None) != i:
            self._seek_take = i
        sec = float(self.seek_var.get())
        secs = self.takes[i]["secs"]
        self._set_text(self.seek_lbl, "%s / %s" % (fmt_time(sec), fmt_time(secs)))
        if self.eng.playing and getattr(self, "_play_take", None) is not None:
            which = self._play_which or "wet"
            data = self.take_mix(self.takes[i]) if which == "wet" else stem(self.takes[i], which)
            pos = int(sec * engine.SR)
            if pos < len(data) - 480:
                self.eng.play_array(data[pos:])
                self._play_take = (i, time.time(), pos)

    def delete_take(self):
        i = self.selected_take()
        if i is None:
            return
        if self.eng.playing:
            self.eng.stop_play()
        t = self.takes.pop(i)
        self._drop_take(t)
        name = t["name"]
        self.refresh_takes(select=min(i, len(self.takes) - 1) if self.takes else None)
        self.rec_label.config(text="已刪除「%s」" % name.split("　")[0])

    def save_rec(self):
        i = self.selected_take()
        if i is None:
            messagebox.showinfo("存檔", "還沒有錄音。")
            return
        t = self.takes[i]
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        d = rec_dir()
        try:
            self._write_take(t, d, stamp)
        except Exception as e:
            log_error(traceback.format_exc())
            messagebox.showerror("存檔失敗", str(e))
            return
        self.rec_label.config(text="「%s」已存到：%s" % (t["name"].split("　")[0], d))
        try:
            os.startfile(d)
        except Exception:
            pass

    def _write_take(self, t, d, stamp):
        no = t.get("no") or (self.takes.index(t) + 1 if t in self.takes else 1)   # 檔名用那一段自己的編號
        write_wav(os.path.join(d, "%s_第%d段_處理後.wav" % (stamp, no)), self.take_mix(t))
        write_wav(os.path.join(d, "%s_第%d段_原聲.wav" % (stamp, no)), stem(t, "dry"))
        t["saved"] = True

    def unsaved_takes(self):
        return [t for t in self.takes if not t.get("saved", True)]

    # ------------------------------------------------------------ 快捷鍵
    def setup_hotkeys(self):
        try:
            from pynput import keyboard
        except Exception:
            return

        def ui(fn, *a):
            return lambda: self.root.after(0, fn, *a)

        hk = {"<ctrl>+<alt>+" + HOTKEYS[k]: ui(self.preset, k) for k in PRESET_NAMES}
        hk.update({"<ctrl>+<alt>+0": ui(self.clear_fx), "<ctrl>+<alt>+6": ui(self.toggle_card),
                   "<ctrl>+<alt>+b": ui(self.toggle_bgm), "<ctrl>+<alt>+r": ui(self.toggle_rec)})
        for n in range(8):      # F1～F8：我的設定
            hk["<ctrl>+<alt>+<f%d>" % (n + 1)] = ui(self.load_scene_index, n)
        try:
            self._hk = keyboard.GlobalHotKeys(hk)
            self._hk.daemon = True
            self._hk.start()
        except Exception:
            log_error(traceback.format_exc())

    # ------------------------------------------------------------ 畫面更新
    def tick(self):
        """畫面每 60 毫秒更新一次。出錯也不能讓更新停掉（以前出一次錯，聲波、狀態就整個不動了）。"""
        try:
            self._tick_body()
        except Exception:
            if not getattr(self, "_tick_err_logged", False):
                self._tick_err_logged = True
                log_error(traceback.format_exc())
        finally:
            self.root.after(60, self.tick)

    def _tick_body(self):
        e = self.eng
        run = e.running
        mini_on = bool(getattr(getattr(self, "mini", None), "shown", False))
        if not mini_on:                     # 縮小版開著時大視窗是藏起來的：不用畫它的聲波（省電腦）
            lv = e.lv if run else None
            for k in ("inp", "mon", "out", "bgm"):
                getattr(self, "wave_" + k).push(lv[k] if run else 0.0)
        try:
            self.mini.refresh()
        except Exception:
            if not getattr(self, "_mini_err_logged", False):    # 記一次就好（每 60 毫秒記一次會把記錄檔塞爆）
                self._mini_err_logged = True
                log_error(traceback.format_exc())

        import time as _t
        slow = _t.monotonic() - getattr(self, "_st_t", 0) > 0.25      # 音名每 0.25 秒更新一次，不會一直閃
        if run and slow:
            self._st_t = _t.monotonic()
            f, det, tgt = e.info
            if det is not None and e.fx is not None:
                outp = det + e.fx.tuner.cur          # 實際送出去的音高 ＝ 唱的音 ＋ 目前移動量
                k = e.fx.tuner.keyt.key
                ks = ("%s 大調" % KEY_NAMES[k]) if (k is not None and self.mode.get() in ("natural", "electro")) else ""
                d = (outp - det) * 100
                self._set_text(self.st_in, note_name(det))
                self._set_text(self.st_out, note_name(outp))
                self._set_text(self.st_diff, "%s%d 音分" % ("+" if d >= 0 else "-", abs(round(d))))
                self._set_text(self.st_key, ks)
            else:
                for w, t in ((self.st_in, "—"), (self.st_out, "—"), (self.st_diff, "（沒有聲音）"), (self.st_key, "")):
                    self._set_text(w, t)
        if not run and hasattr(self, "lbl_devmode"):
            self._set_text(self.lbl_devmode, "")          # 停了就不顯示上次的模式
            self._show_devhint("")
        if run:
            bk = e.backing
            bmsg = ""
            if e.backing_error or (bk is not None and bk.error):
                bmsg = "\n伴奏抓不到：" + str(e.backing_error or bk.error)
            mode = ("C++ 底層引擎・" if NATIVE else "Python 引擎・") + ("收音＋耳機同一條線（最即時）" if e.duplex else "麥克風、耳機不同聲卡：耳機各自對時（不會一陣一陣啵啵）")
            bstat = ("\n伴奏緩衝：%.0f ms，斷掉 %d 次" % (getattr(e, "bgm_buffer_ms", 0), getattr(e, "bgm_underruns", 0))) if e.backing is not None or getattr(e, "bgm_buffer_ms", 0) else ""
            if hasattr(self, "lbl_vpos"):
                self._set_text(self.lbl_vpos, self._vpos_text())
            ml = getattr(e, "mon_latency_ms", None)
            ml = e.latency_ms if ml is None else ml
            if hasattr(self, "lbl_monlat"):
                sep = bool(getattr(e, "separate", False))
                pops = getattr(e, "mon_underruns", 0) if sep else e.underruns
                ex = ""
                errs = getattr(e, "excl_errors", (0, 0))
                fail = False
                if self.in_excl.get() and sep:
                    fail = not getattr(e, "in_exclusive", False)
                    ex = "・麥克風獨佔沒成功" + self._excl_why(errs[0]) if fail else "・麥克風獨佔中"
                bc = getattr(e, "bgm_comp_ms", None)
                self._set_text(self.lbl_monlat, "延遲約 %.0f ms（啵 %d 次）%s%s" % (
                    ml, pops, ex, "・伴奏對齊 %.0f ms" % bc if bc and not fail else ""))
                full = self._devmode_text(e)
                self._set_text(self.lbl_devmode, full)
                self.monlat_tip.config(text="從你唱到耳機聽到的時間；啵＝耳機斷掉的次數" + ("\n" + full if full else ""))
                self._show_devhint(full)
            self._set_text(self.status, "%s\n耳機聽自己的延遲：約 %.0f ms\n直播那條自動緩衝：%.0f ms（不影響耳機）\n耳機爆音次數：%d%s%s"
                               % (mode, ml, e.cable_target / engine.SR * 1000, e.underruns, bstat, bmsg))
            self.auto_protect()
            if getattr(e, "last_error", None):
                self.msg.config(text="⚠ 處理出錯，聲音沒有送出去！請截圖給 Claude：" + str(e.last_error)[:80], fg="#ff7b72")
            elif e.in_clip > 0.5:
                self.msg.config(text="⚠ 麥克風進來就太大聲（破音）！請把聲卡上的麥克風旋鈕轉小一點，或把「麥克風」音量拉小。",
                                fg="#ff7b72")
            elif self.msg.cget("fg") == "#ff7b72":
                self.msg.config(text="運作中。", fg=C_SUB)
            if e.recording:
                rs = e.rec_samples / engine.SR
                if rs > 240 and hasattr(e, "rec_prepare"):
                    e.rec_prepare()                   # 快滿 5 分鐘：先準備好，滿了會無縫接下一段
                self._take_rollover()
                self.rec_label.config(text="錄音中… %s（每 5 分鐘自動分一段，不會停）" % fmt_time(rs))
            self._write_status(e)
            self._tick_seek()
            if not e.playing and self._play_which is not None:
                self._play_which = None
                self._play_take = None
                self.refresh_buttons()

    @staticmethod
    def _set_text(w, t):
        if w.cget("text") != t:      # 一樣就不重畫
            w.config(text=t)

    def auto_protect(self):
        """偵測到爆音就自動加大緩衝重新連線：128 → 256 → 512（最多到 512，避免延遲太大）。"""
        import time
        now = time.time()
        if now - getattr(self, "_started_at", 0) < 4.0:     # 剛開始的幾秒一定會有短暫不穩，不算
            self._ur_hist = []
            return
        self._ur_hist.append((now, self.eng.underruns))
        self._ur_hist = [(t, u) for t, u in self._ur_hist if now - t < 3.0]
        if len(self._ur_hist) < 2:
            return
        grew = self._ur_hist[-1][1] - self._ur_hist[0][1]
        if grew >= 4 and self.block_now < 512:
            self.block_now *= 2
            if self.ultra.get():
                self.ultra.set(0)
            self.restart_engine(0)
            self.msg.config(text="耳機那條來不及處理，已調整緩衝（%d）。如果常出現，請關掉其他吃電腦資源的程式。" % self.block_now)

    # ---- 一鍵更新
    def check_update(self, silent=False):
        """到 GitHub 看有沒有新版（背景執行，不會卡住聲音）。silent＝打開時自動檢查，沒新版就不吵。"""
        import threading

        def work():
            try:
                info = updater.check()
                err = None
            except Exception as ex:
                info, err = None, ex
            try:
                self.root.after(0, lambda: self._after_check(info, err, silent))
            except Exception:          # 視窗已經關了
                pass
        if not silent:
            self.btn_update.config(text="⬆ 檢查中…")
        threading.Thread(target=work, daemon=True).start()

    def _after_check(self, info, err, silent):
        self._update_info = info
        self.refresh_scene_bar()
        if err is not None:
            if not silent:
                messagebox.showinfo("檢查更新", "連不到更新網站，等一下再試。\n（%s）" % str(err)[:120])
            return
        if info is None:
            if not silent:
                messagebox.showinfo("檢查更新", "已經是最新版了（第 %d 版）。" % updater.VERSION
                                    if updater.VERSION else "已經是最新版了。")
            return
        if silent:
            self.msg.config(text="⬆ 有新版（第 %d 版）！按右上角「⬆ 有新版」。直播中可以等下播再更新。" % info["version"], fg=C_YELLOW)
            return
        self._do_update(info)

    def _do_update(self, info):
        if not updater.can_self_update():
            messagebox.showinfo("檢查更新", "有新版（第 %d 版），但現在是用原始碼開的，不能自動更新。" % info["version"])
            return
        notes = info["notes"][:400] or "（沒有說明）"
        if not messagebox.askyesno("有新版：第 %d 版" % info["version"],
                                   "這次更新：\n%s\n\n現在更新嗎？\nPAPA 會先關掉、換好後自動重新打開（約 10～30 秒），"
                                   "設定都會保留。\n⚠ 直播中聲音會中斷，建議下播再更新。" % notes):
            return
        import threading

        def prog(got, total):
            t = "⬇ 下載中 %d%%" % (got * 100 // total) if total else "⬇ 下載中 %.0f MB" % (got / 1e6)
            self.root.after(0, lambda: self.btn_update.config(text=t))

        def work():
            try:
                path = updater.download(info["url"], prog)
                self.root.after(0, lambda: self._finish_update(path))
            except Exception as ex:
                why = str(ex)[:120]             # 先記下來：離開 except 之後 ex 就不見了
                self.root.after(0, lambda: (messagebox.showerror("更新失敗", "下載沒有成功，請再試一次。\n（%s）" % why),
                                            self.refresh_scene_bar()))
        threading.Thread(target=work, daemon=True).start()

    def _finish_update(self, path):
        if not self._confirm_unsaved("更新會先關掉 PAPA，沒存的就沒了"):     # 先問錄音要不要存（取消＝這次先不更新）
            self.refresh_scene_bar()
            return
        try:
            updater.launch_swap(path)
        except Exception as ex:
            messagebox.showerror("更新失敗", str(ex)[:200])
            return
        self.on_close(ask=False)   # 存好設定、停掉聲音、關掉；換檔程式會自動重新打開新版

    def _confirm_unsaved(self, why="關掉就沒了"):
        """錄到一半：先把錄到的放進清單。清單裡還有沒存的 → 問要不要先存。回傳 False＝她按取消（先不要關）。"""
        try:
            if self.eng.running and self.eng.recording:
                self.toggle_rec()
            left = self.unsaved_takes()
            if not left:
                return True
            ans = messagebox.askyesnocancel(
                "還有錄音沒存", "暫存清單裡還有 %d 段錄音沒存檔，%s。\n\n要先全部存起來嗎？\n（是＝存好再繼續、否＝不存、取消＝先不要）"
                % (len(left), why))
            if ans is None:
                return False
            if ans:
                stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                d = rec_dir()
                for t in left:
                    try:
                        self._write_take(t, d, stamp)
                    except Exception:
                        log_error(traceback.format_exc())
        except Exception:
            log_error(traceback.format_exc())
        return True

    def on_close(self, ask=True):
        if ask and not self._confirm_unsaved():
            return
        try:
            if self.mini.shown:
                self.mini_geo.set("+%d+%d" % (self.mini.win.winfo_x(), self.mini.win.winfo_y()))
            self.save_settings()
            self.eng.stop()
        finally:
            for t in self.takes:
                self._drop_take(t)
            clean_take_tmp(mine=True)
            self.root.destroy()

    def restart_engine(self, ultra=None):
        """重新開聲音（換裝置、開關獨佔、自動加大緩衝時）：錄音中的話，已錄的先放進清單，重開後接著錄。"""
        was_rec = bool(self.eng.running and self.eng.recording)
        if was_rec:
            self.toggle_rec()
        self.eng.stop()
        self.start_engine(self.ultra.get() if ultra is None else ultra)
        if was_rec and self.eng.running:
            self.toggle_rec()
            self.rec_label.config(text="聲音重新連線了：前面錄的已放進清單，現在接著錄下一段。")


_INSTANCE_PORT = 47391


def already_running():
    """只允許開一個調音台：用本機的一個連接埠當作「已經開著」的記號。
    如果已經有一個在跑，就通知它跳到最前面，自己結束。"""
    import socket
    try:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", _INSTANCE_PORT))
        srv.listen(1)
        return srv
    except OSError:
        try:
            c = socket.create_connection(("127.0.0.1", _INSTANCE_PORT), timeout=1)
            c.sendall(b"show")
            c.close()
        except Exception:
            pass
        return None


def boost_priority():
    """讓 Windows 優先處理調音台（聲音比較不會被其他程式卡到）。"""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00000080)   # HIGH_PRIORITY_CLASS
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass


def run_elevated(args, timeout_ms=60000):
    """用系統管理員身分再開一個 PAPA（小幫手模式：不開視窗，做完就結束）。
    回傳 (有沒有開起來, 結束碼或錯誤碼)；Windows 問「是否允許」時按「否」＝(False, 1223)。"""
    if os.name != "nt":
        return False, -1
    import ctypes
    import subprocess
    from ctypes import wintypes as wt

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
                    ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
                    ("hIconOrMonitor", wt.HANDLE), ("hProcess", wt.HANDLE)]

    if getattr(sys, "frozen", False):           # 打包好的 PaPaVoiceFx.exe
        exe, params = sys.executable, subprocess.list2cmdline(list(args))
    else:                                       # 開發時：python app.py
        exe, params = sys.executable, subprocess.list2cmdline([os.path.abspath(__file__)] + list(args))
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SEI)]
    shell32.ShellExecuteExW.restype = wt.BOOL
    kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel32.WaitForSingleObject.restype = wt.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    kernel32.GetExitCodeProcess.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x00000040 | 0x00000400         # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = params
    sei.lpDirectory = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    sei.nShow = 0                               # SW_HIDE
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        return False, ctypes.get_last_error()
    if not sei.hProcess:
        return True, -1
    try:
        kernel32.WaitForSingleObject(sei.hProcess, timeout_ms)
        code = wt.DWORD(259)                    # 259＝還在跑（等太久）
        kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
        return True, int(code.value)
    finally:
        kernel32.CloseHandle(sei.hProcess)


def open_sound_panel(which=0):
    """打開 Windows 的聲音設定（which 0＝麥克風→「錄製」分頁、1＝耳機→「播放」分頁）。"""
    if os.name != "nt":
        return
    try:
        import subprocess
        subprocess.Popen(["control", "mmsys.cpl,,%d" % (1 if which == 0 else 0)])
    except Exception:
        log_error(traceback.format_exc())


def allow_excl_helper(ids):
    """系統管理員小幫手（PAPA 用「--allow-excl 裝置代號…」再開一次自己）：
    幫這些裝置打開 Windows 的「允許獨佔」「獨佔優先」，做完就結束。回傳 0＝都成功、1＝有失敗、2＝不能做。"""
    if not NATIVE or not ids:
        return 2
    bad = 0
    for dev_id in ids:
        try:
            hr = engine.allow_exclusive_id(dev_id)
        except Exception:
            log_error(traceback.format_exc())
            hr = -1
        if hr < 0:
            bad += 1
            log_error("幫忙打開獨佔沒成功：%s（0x%08X）" % (dev_id, hr & 0xFFFFFFFF))
    return 1 if bad else 0


def main():
    if "--allow-excl" in sys.argv:              # 系統管理員小幫手：不開視窗、不算第二個調音台，改完就結束
        sys.exit(allow_excl_helper(sys.argv[sys.argv.index("--allow-excl") + 1:]))
    boost_priority()
    srv = already_running()
    if srv is None:
        return
    if engine.sd is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("缺少套件", "找不到 sounddevice 套件：\n%s" % engine.SD_ERROR)
        return
    root = tk.Tk()

    def listen():
        import threading

        def loop():
            while True:
                try:
                    c, _ = srv.accept()
                    c.close()
                    root.after(0, lambda: (root.deiconify(), root.lift(), root.focus_force()))
                except Exception:
                    return
        threading.Thread(target=loop, daemon=True).start()
    listen()
    try:
        App(root)
    except Exception:
        log_error(traceback.format_exc())
        messagebox.showerror("錯誤", "程式啟動失敗，詳情請看：\n" + os.path.join(data_dir(), "error.log"))
        return
    root.mainloop()


if __name__ == "__main__":
    main()
