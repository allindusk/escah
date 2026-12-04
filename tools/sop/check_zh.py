#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""译文一致性检查器（只报不改）。

用途：给「以后的大模型做翻译 / 二次精校」一个可执行的对照点。
它不做任何替换，只把「违反《glossary/翻译基准.md》的段落」列出来，
由模型逐条读上下文后自行判断、重写。

规则分三层：
  E*  error   几乎一定是错，必须处理（残留假名、空译、禁用译法、术语被译反）
  W*  warn    很可能是错，需要读上下文确认（技能片段丢了动词、装备名未用官方译名）
  I*  info    结构提示（块段数不一致，页面可能不显示新译文）

用法：
  python -u tools/sop/check_zh.py                     # 全站，按规则汇总 + 每规则前 N 条
  python -u tools/sop/check_zh.py --page characters/浴衣のシリカ
  python -u tools/sop/check_zh.py --rule E3 --limit 100
  python -u tools/sop/check_zh.py --json out.json     # 机器可读，便于交接
退出码：存在任一 E 级问题 → 1，否则 0。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
I18N = REPO / "data" / "parsed" / "i18n"

KANA = re.compile(r"[\u3041-\u3096\u3099-\u309a\u30a1-\u30fa\u30fc-\u30ff]")

# ---------------------------------------------------------------- E3 禁用译法
# (触发条件, 误译正则, 正确译法说明)。命中即 E。
# ja 条件用于避免误伤：例如「スタンダード」里的「スタン」、「斯坦利」人名。
BAD_TERMS = [
    # スタン 被音译
    (r"スタン(?!ダード|ス|リー|ガン)", r"斯坦", "スタン → 眩晕（不得音译）"),
    (r"スタン(?!ダード|ス|リー|ガン)", r"昏厥|晕眩", "スタン → 眩晕（统一用词）"),
    # 必殺 被当成暴击（同段出现 クリティカル 时不报）
    (r"必殺", r"暴击", "必殺 → 必杀（暴击只对应 クリティカル）", r"クリティカル"),
    # 固有効果 被泛化
    (r"固有効果", r"特殊技能|固有被动|特殊招式", "固有効果 → 固有效果"),
    # 装备 / 道具专名错译（已裁决）
    (r"グナガン", r"格纳冈", "グナガン → 古纳冈"),
    (r"ブライド", r"婚纱", "ブライド → 花嫁"),
    (r"マリナ", r"玛丽娜", "マリナ → 真里奈"),
    (r"エスカセブン|エスカ・セブン", r"塞雯", "エスカセブン → 艾斯卡·77"),
    # エスカ / リバース 系列（组合名必须逐单元统一）
    (r"エスカ", r"艾塞卡|艾伊斯卡|艾斯嘉|伊斯卡", "エスカ → 艾斯卡"),
    (r"リバース", r"里弗斯|反向世界|反折形态|逆袭形态", "リバース → 逆转形态（エスカリバース → 艾斯卡蕾雅·逆转形态）"),
    (r"エスカリバース", r"超昂反向世界|反向世界", "エスカリバース → 艾斯卡蕾雅·逆转形态"),
    # オルタナ 家族（スタイン 是 Stein，不是 スタン）
    (r"オルタナスタイン", r"奥尔特纳眩晕|奥尔托纳斯塔|阿尔特纳眩晕|奥尔特纳斯坦", "オルタナスタイン → 奥尔特纳施泰因"),
    (r"オルタナマン", r"Alterna ?Man|Alternaman", "オルタナマン → 奥尔特纳曼"),
    (r"オルタナスキン", r"Alterna ?皮肤", "オルタナスキン → 奥尔特纳皮肤"),
    # 角色/装备专名（names.yaml 权威值）
    (r"コテツ", r"铁哲|虎彻", "コテツ → 铁"),
    (r"ハニカミ(?!噛)", r"蜜咬", "ハニカミ → 哈尼咬（ハニ噛み王子 是装备名，不在此列）"),
    (r"ファンタスマ", r"幻影", "ファンタスマ → 幻境（ファンタズマ 才是幻影）"),
    # 系统词混译
    (r"スタミナゲージ", r"体力量表", "スタミナゲージ → 体力槽"),
    (r"必殺ゲージ", r"必杀能量槽|必杀充能槽", "必殺ゲージ → 必杀槽"),
]
def _mk(rule):
    ja, zh, note = rule[0], rule[1], rule[2]
    unless = rule[3] if len(rule) > 3 else None
    return (re.compile(ja), re.compile(zh), note, re.compile(unless) if unless else None)


BAD_TERMS = [_mk(r) for r in BAD_TERMS]

# ------------------------------------------------------------ W1 片段丢动词
VERB = re.compile(
    r"回复|恢复|造成|赋予|附加|追加|降低|提升|上升|减少|解除|无效|回避|发动|获得|消耗|"
    r"转移|吸收|给予|使|让|将|变为|成为|持续|进入|解除|消耗|增加|削减|削减|重置|清除"
)
# 以助词/形式名词结尾的日文片段：这类段落在页面上是独立一行，中文必须自带动词
FRAG_TAIL = re.compile(r"(を|が|は|に|で|と|へ|より|から|まで|ので|ため|場合|とき|時)$")

# ---------------------------------------------------------------- 数值段
NUM_SEG = re.compile(r"^(?:[\s　]*)(?:[\d０-９]+(?:[.,．][\d０-９]+)?[%％]?|最大|対象)")


# ------------------------------------------------------- W2 装备名单元未统一
# 权威表：equip-*.json 的 key2（装备页标题）。整名与可切分单元都参与比对。
EQUIP_DIR = I18N


def load_equip_pairs():
    pairs = []
    for p in sorted(EQUIP_DIR.glob("equip-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        k2 = d.get("key2") or {}
        ja, zh = (k2.get("ja") or "").strip(), (k2.get("zh") or "").strip()
        if not ja or not zh or ja == zh:
            continue
        if ja in {"分類", "名称", "その他", "分類："}:
            continue
        pairs.append((ja, zh))
        ju = [x for x in re.split(r"[・\s　]+", ja) if x]
        zu = [x for x in re.split(r"[・\s　]+", zh) if x]
        if len(ju) == len(zu) and len(ju) > 1:
            for a, b in zip(ju, zu):
                if len(a) >= 2 and len(b) >= 2:
                    pairs.append((a, b))
    # 长名优先，避免短单元抢先命中
    return sorted(set(pairs), key=lambda x: -len(x[0]))


EQUIP_PAIRS = load_equip_pairs()


def _norm(s: str) -> str:
    """比较前归一：括号/空格/全角符号差异不算错，只比名字本体。"""
    s = re.sub(r"[（）()\s　・·\-－—]", "", s)
    return s.replace("％", "%")


def iter_segments(path: Path):
    """产出 (locator, ja, zh, kind)。locator 形如 key12 或 blk3#2。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    for k, v in data.items():
        if k == "_blocks" or not isinstance(v, dict):
            continue
        ja, zh = v.get("ja") or "", v.get("zh") or ""
        if ja.strip() or zh.strip():
            yield k, ja, zh, "node"
    for bk, bv in (data.get("_blocks") or {}).items():
        ja = (bv.get("ja") or "").split("\x01")
        zh = (bv.get("zh") or "").split("\x01")
        if len(ja) != len(zh):
            yield bk, "", "", "shape"
            continue
        for i, (a, z) in enumerate(zip(ja, zh)):
            if a.strip() or z.strip():
                yield f"{bk}#{i}", a, z, "block"


def check_page(path: Path):
    out = []
    rel = path.relative_to(I18N).as_posix()
    for loc, ja, zh, kind in iter_segments(path):
        if kind == "shape":
            out.append(("I1", rel, loc, "块内 ja/zh 段数不一致，页面不会显示新译文", "", ""))
            continue
        a, z = ja.strip(), zh.strip()
        if a and not z:
            out.append(("E2", rel, loc, "空译（原文有内容、译文为空）", a, z))
            continue
        if not z:
            continue
        if KANA.search(z) and z != a:
            out.append(("E1", rel, loc, "译文残留假名（zh≠ja，说明是漏译不是保留）", a, z))
        for ja_re, zh_re, note, unless in BAD_TERMS:
            if unless and unless.search(a):
                continue
            if ja_re.search(a) and zh_re.search(z):
                out.append(("E3", rel, loc, note, a, z))
                break
        frag = (a.endswith("を") and len(a) >= 6) or (
            len(a) >= 6 and re.search(r"ダメージ|ゲージ|スタミナ|ヘイト", a) and a.endswith(("を", "に", "が"))
        )
        if frag and len(a) <= 40 and not VERB.search(z):
            out.append(("W1", rel, loc, "日文片段以助词结尾，中文没有动词（多半丢了语义）", a, z))
        if z != a and not rel.startswith("equip-"):
            for ja_n, zh_n in EQUIP_PAIRS:
                if ja_n in a and _norm(zh_n) not in _norm(z):
                    out.append(("W2", rel, loc, f"装备名未用官方译名：{ja_n} → {zh_n}", a, z))
                    break
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", help="只查某页，如 characters/浴衣のシリカ 或 battle")
    ap.add_argument("--rule", help="只显示某规则，如 E3")
    ap.add_argument("--limit", type=int, default=8, help="每条规则展示多少行（0=全部）")
    ap.add_argument("--json", help="把结果写成 JSON")
    args = ap.parse_args(argv)

    if not I18N.exists():
        print(f"[err] 找不到 {I18N}")
        return 2

    if args.page:
        p = I18N / (args.page if args.page.endswith(".json") else args.page + ".json")
        files = [p] if p.exists() else []
        if not files:
            print(f"[err] 没有这一页：{p}")
            return 2
    else:
        files = sorted(I18N.rglob("*.json"))

    rows = []
    for f in files:
        rows.extend(check_page(f))

    if args.rule:
        rows = [r for r in rows if r[0] == args.rule]

    by_rule = Counter(r[0] for r in rows)
    by_page = defaultdict(Counter)
    for rule, rel, loc, note, a, z in rows:
        by_page[rel][rule] += 1

    print(f"扫描 {len(files)} 页，命中 {len(rows)} 条")
    for rule in sorted(by_rule):
        print(f"  {rule}: {by_rule[rule]}")
    print()

    order = {"E1": 0, "E2": 1, "E3": 2, "W1": 3, "W2": 4, "I1": 5}
    rows.sort(key=lambda r: (order.get(r[0], 9), r[1], r[2]))
    shown = Counter()
    cur = None
    for rule, rel, loc, note, a, z in rows:
        if args.limit and shown[rule] >= args.limit:
            continue
        if rule != cur:
            print(f"=== {rule} ===")
            cur = rule
        shown[rule] += 1
        print(f"[{rel}] {loc}  {note}")
        print(f"    ja: {a[:110]}")
        print(f"    zh: {z[:110]}")

    if args.limit:
        rest = {k: v - min(v, args.limit) for k, v in by_rule.items() if v > args.limit}
        if rest:
            print("\n未展示：", ", ".join(f"{k}+{v}" for k, v in sorted(rest.items())))

    if len(by_rule) and by_rule.get("E1", 0) + by_rule.get("E2", 0) + by_rule.get("E3", 0):
        print("\n提示：E 级问题必须处理；W1 需读上下文判断（片段在页面上是独立一行时，必须自带动词）。")
        print("口径见 glossary/翻译基准.md —— 只按判断重写，不要整站正则替换。")

    if args.json:
        Path(args.json).write_text(
            json.dumps(
                {
                    "summary": dict(by_rule),
                    "pages": {k: dict(v) for k, v in sorted(by_page.items())},
                    "rows": [
                        {"rule": r, "page": p, "loc": l, "note": n, "ja": a, "zh": z}
                        for r, p, l, n, a, z in rows
                    ],
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        print(f"\n[ok] 已写 {args.json}")

    fatal = by_rule.get("E1", 0) + by_rule.get("E2", 0) + by_rule.get("E3", 0)
    return 1 if fatal else 0


if __name__ == "__main__":
    sys.exit(main())
