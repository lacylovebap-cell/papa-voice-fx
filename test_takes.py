"""錄音清單存硬碟的測試（只需要 numpy）。"""
import os
import shutil
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import takes

fails = 0


def check(name, ok, d=""):
    global fails
    fails += (not ok)
    print(("PASS  " if ok else "FAIL  ") + name + ("  " + d if d else ""))


root = tempfile.mkdtemp(prefix="papa_takes_")
try:
    st = takes.TakeStore(root)
    n = 48000 * 3
    rng = np.random.default_rng(1)
    wet = (rng.standard_normal(n) * 0.2).astype(np.float32)
    loud = wet * 6.0                                   # 超過 1 的也要存得回來
    t = st.add(dict(wet=wet, dry=wet * 0.5, voice=loud, bgm=None), dict(name="第 1 段", secs=3.0, trim=0.0))
    check("剛加進去就能聽（還在記憶體）", t["wet"] is not None and len(t["wet"]) == n)
    st.flush()
    check("背景寫好硬碟後，記憶體放掉", t.on_disk and not t._mem, str(t.dir))
    check("沒有的軌（伴奏）回傳 None", t.get("bgm") is None)
    w2, v2 = t["wet"], t["voice"]
    check("讀回來的聲音跟原本一樣（16 位元誤差內）", len(w2) == n and float(np.max(np.abs(w2 - wet))) < 1e-4,
          "%.2e" % float(np.max(np.abs(w2 - wet))))
    check("超過 1 的大聲音軌不會被削掉", float(np.max(np.abs(v2 - loud))) < 1e-3, "最大 %.2f" % float(np.max(np.abs(v2))))
    check("名稱、秒數、對齊值都留著", t["name"] == "第 1 段" and t["secs"] == 3.0 and t.get("trim") == 0.0)
    check("一段 3 秒在硬碟約 0.8 MB（16 位元三軌）", 0.7e6 < sum(os.path.getsize(os.path.join(t.dir, f)) for f in os.listdir(t.dir)) < 0.95e6)

    # 當掉：不呼叫 close，下次打開找得回來
    t2 = st.add(dict(wet=wet[:48000], dry=wet[:48000]), dict(name="第 2 段", secs=1.0, trim=5.0))
    st.flush()
    os.makedirs(os.path.join(root, "壞掉的"), exist_ok=True)          # 寫到一半的（沒有 meta.json）
    st2 = takes.TakeStore(root)
    got = st2.recover()
    check("當掉後找得回來兩段（照錄的順序）", [x["name"] for x in got] == ["第 1 段", "第 2 段"], str([x["name"] for x in got]))
    check("找回來的聲音正確", got and float(np.max(np.abs(got[0]["wet"] - wet))) < 1e-4 and got[1].get("trim") == 5.0)
    check("寫到一半的資料夾被清掉", not os.path.exists(os.path.join(root, "壞掉的")))

    # 刪除
    st2.remove(got[1]); st2.flush()
    check("刪除後硬碟上也不見", not os.path.exists(got[1].dir))

    # 正常關掉：沒有要留的就清空；標 keep 的（關掉時還在錄）留著
    t3 = st2.add(dict(wet=wet[:4800]), dict(name="關掉時還在錄", secs=0.1, trim=0.0))
    t3.keep = True
    st2.close(got + [t3])
    left = sorted(os.listdir(root))
    check("正常關掉：只留下「關掉時還在錄」那段", len(left) == 1 and os.path.abspath(os.path.join(root, left[0])) == os.path.abspath(t3.dir), str(left))
    st3 = takes.TakeStore(root)
    check("下次打開找得回「關掉時還在錄」", [x["name"] for x in st3.recover()] == ["關掉時還在錄"])

    # 一般 dict（舊格式）也能用 bytes_in_memory
    check("記憶體估算：存好硬碟的不算", st3.bytes_in_memory(st3.recover()) == 0)

    # 硬碟滿了：留在記憶體，不會弄丟
    old = takes.MIN_FREE
    takes.MIN_FREE = 1 << 62
    t4 = st3.add(dict(wet=wet), dict(name="硬碟滿", secs=3.0, trim=0.0))
    st3.flush()
    takes.MIN_FREE = old
    check("硬碟空間不夠：留在記憶體照樣能聽", (not t4.on_disk) and t4["wet"] is not None and len(t4["wet"]) == n)
finally:
    shutil.rmtree(root, ignore_errors=True)

print("\n全部通過" if not fails else "\n%d 項失敗" % fails)
sys.exit(1 if fails else 0)
