#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""译文一致性检查器（只报不改）。

用途：给「以后的大模型做翻译 / 二次精校」一个可执行的对照点。
它不做任何替换，只把「违反《glossary/翻译基准.md》的段落」列出来，
由模型逐条读上下文后自行判断、重写。

规则分三层：
  E*  error   几乎一定是错，必须处理（残留假名、空译、禁用译法、术语被译反）
  W*  warn    很可能是错，需要读上下文确认（技能片段丢了动词、装备名未用官方译名、
              页标题绕过词表、names.yaml 装备条目与 equip key2 不一致）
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
    (r"オルタナスタイン", r"奥尔特纳眩晕|奥尔托纳斯塔|阿尔特纳眩晕|奥尔特纳施泰因", "オルタナスタイン → 奥尔特纳斯坦"),
    (r"オルタナマン", r"Alterna ?Man|Alternaman", "オルタナマン → 奥尔特纳曼"),
    (r"オルタナスキン", r"Alterna ?皮肤", "オルタナスキン → 奥尔特纳皮肤"),
    # 角色/装备专名（names.yaml 权威值）
    (r"コテツ", r"铁哲|虎彻", "コテツ → 铁"),
    (r"ハニカミ(?!噛)", r"蜜咬", "ハニカミ → 哈尼咬（ハニ噛み王子 是装备名，不在此列）"),
    (r"ファンタスマ", r"幻影", "ファンタスマ → 幻境（ファンタズマ 才是幻影）"),
    # 系统词混译
    (r"スタミナゲージ", r"体力量表", "スタミナゲージ → 体力槽"),
    (r"必殺ゲージ", r"必杀能量槽|必杀充能槽", "必殺ゲージ → 必杀槽"),
    # 2026-12-20 用语集/全站统一口径
    (r"ダイビート", r"戴彼特|迪比特", "ダイビート → DIE-BEAT"),
    (r"ビート", r"节拍", "ビート → BEAT"),
    (r"リルカ|りるか", r"莉露香|米露卡", "リルカ/りるか → 瑠理"),
    (r"アナザーマイス", r"另一个麦斯|异鼠", "アナザーマイス → Another Mouse"),
    (r"デイリークエスト", r"每日关卡", "デイリークエスト → 每日任务"),
    (r"メインクエスト", r"主线任务", "メインクエスト → 主线关卡"),
    (r"ネオノロイ", r"尼奥诺罗伊", "ネオノロイ → 新诺罗伊"),
    (r"大アルカナ", r"大秘藏", "大アルカナ → 大阿尔卡纳"),
    (r"ビート・ポータル", r"心动传送门", "ビート・ポータル → BEAT传送门"),
    (r"グランメサイア", r"格兰弥赛亚", "グランメサイア → 格兰梅赛亚"),
    (r"フーマン", r"弗曼", "フーマン → 修曼"),
    (r"フラスト", r"弗拉斯特", "フラスト → 弗拉斯托"),
    (r"ゴウカ", r"豪花", "ゴウカ → 豪香"),
    (r"ののの", r"乃乃", "白蛇ののの → 白蛇诺诺诺"),
    (r"忍者剣士ハルヒーナ|ハルヒーナ", r"晴日奈", "ハルヒーナ → 春雏"),
    (r"シーネル", r"希妮露", "シーネル → 希内尔"),
    (r"邪神ガニ", r"邪神加尼", "邪神ガニ → 邪神蟹"),
    (r"トバルカイン", r"托巴尔卡因", "トバルカイン → 托巴尔凯因"),
    (r"デストナカイ", r"迪斯托纳凯", "デストナカイ → 戴斯托纳凯"),
    (r"ブレイクボール", r"突破球|(?<!突)破球", "ブレイクボール → Break Ball"),
    (r"無音楽団", r"无声乐团", "無音楽団 → 无音乐团"),
    (r"星のリシュリー|リシュリー", r"莉修莉", "リシュリー → 黎希留"),
    (r"接限力", r"接限力", "接限力 → 接现力"),
    (r"鎹市", r"钉市|锁市", "鎹市 → 鎹市（不得写成钉市/锁市）"),
    (r"上弦の里", r"上弦之里|上限之乡", "上弦の里 → 上弦之乡"),
    (r"フママンチウム", r"弗马曼奇姆|修曼曼锑姆", "フママンチウム → 修曼曼奇姆"),
    (r"サンター族", r"圣诞族", "サンター族 → 桑塔族"),
    (r"ビート・ヴィークル", r"彼特载具", "ビート・ヴィークル → BEAT载具"),
    (r"ククーン", r"库昆", "ククーン → Cocoon"),
    (r"カペラ様アイランド", r"卡佩拉大人乐园", "カペラ様アイランド → 卡佩拉大人岛"),
    (r"偽ゆりっぺ|ゆりっぺ", r"伪百合子|百合音", "偽ゆりっぺ → 伪百合佩"),
    (r"状態異常", r"状态异常", "状態異常 → 异常状态"),
    (r"スイート(?!ルーム)", r"套房", "スイート（人名/甜心）→ 斯威特/甜心；スイートルーム才是套房"),
    (r"レジェ(?:ンド|ハルカ|エスカ|エクシ|バフ|固有)", r"传说", "レジェンド → 传奇（角色名：传奇·遥/传奇·艾克希尔/传奇·艾斯卡蕾雅）"),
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


# ------------------------------------------------------- W3 页标题绕过词表
# page_titles_missing.yaml 的优先级高于 terms.yaml 的 page_titles，
# 渲染出来的 <h1> 走的是这条链，而不是 equip key2 / names.yaml。
# 早前它无人校验，出现过「超昂金帕露西昂（防御）」这类陈旧译名。
GLOSSARY = REPO / "glossary"


def _load_kv_yaml(path: Path):
    kv = {}
    if not path.exists():
        return kv
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        ja, zh = s.split(":", 1)
        ja, zh = ja.strip().strip('"'), zh.strip().strip('"')
        if ja and zh:
            kv[ja] = zh
    return kv


def _load_section_yaml(path: Path, section: str):
    """取 terms.yaml 里 page_titles: 这类顶层段落，按 ja: zh 逐行读。"""
    if not path.exists():
        return {}
    kv, inside = {}, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if re.match(rf"^{section}:\s*$", line):
            inside = True
            continue
        if inside and re.match(r"^[A-Za-z_]+:\s*$", line):
            break
        if not inside:
            continue
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        ja, zh = s.split(":", 1)
        ja, zh = ja.strip().strip("'\""), zh.strip().strip("'\"")
        if ja and zh:
            kv[ja] = zh
    return kv


def _load_equip():
    """返回 {归一ja: (ja, zh, page)}，跳过未翻译（zh==ja）的条目。"""
    equip = {}
    for p in sorted(EQUIP_DIR.glob("equip-*.json")):
        try:
            k2 = (json.loads(p.read_text(encoding="utf-8")).get("key2") or {})
        except Exception:
            continue
        ja, zh = (k2.get("ja") or "").strip(), (k2.get("zh") or "").strip()
        if ja and zh and ja != zh:
            equip[_norm(ja)] = (ja, zh, p.stem)
    return equip


def _load_chars():
    """角色权威名：characters/*.json 的 name → name_zh（精确匹配，不做归一，
    避免 エスカ・アメイズ（艾斯卡·阿梅兹）和 エスカアメイズ（超昂阿梅兹）撞车）。"""
    m = {}
    for p in sorted((REPO / "data" / "parsed" / "characters").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        ja = (d.get("name") or d.get("name_ja") or "").strip()
        zh = (d.get("name_zh") or d.get("name_zh_cn") or "").strip()
        if ja and zh:
            m[ja] = zh
    return m


def check_titles():
    """页标题覆盖表 / names.yaml 装备条目 vs 权威名。"""
    out = []
    equip = _load_equip()
    chars = _load_chars()
    names_kv = _load_kv_yaml(GLOSSARY / "names.yaml")
    tables = [("page_titles_missing.yaml", _load_kv_yaml(GLOSSARY / "page_titles_missing.yaml")),
              ("terms.yaml#page_titles", _load_section_yaml(GLOSSARY / "terms.yaml", "page_titles"))]
    for fname, table in tables:
        for ja, zh in table.items():
            key = _norm(ja)
            src = auth = None
            if key in equip:
                _, auth, page = equip[key]
                src = f"equip key2 ({page})"
            elif ja in chars:
                auth, src = chars[ja], "characters 数据"
            elif ja in names_kv:
                auth, src = names_kv[ja], "names.yaml"
            else:
                base = re.sub(r"[（(]Bユニバース[)）]", "", ja).strip()
                if base in chars:
                    auth, src = chars[base], "characters 数据"
                elif base in names_kv:
                    auth, src = names_kv[base], "names.yaml"
            if not auth:
                continue
            if _norm(auth) not in _norm(zh):
                out.append(("W3", f"titles/{fname}", ja, f"页标题与权威名不一致：应为「{auth}」（{src}）", ja, zh))
    # names.yaml 里的装备条目也要跟 equip key2 对齐
    for ja, zh in names_kv.items():
        key = _norm(ja)
        if key in equip and _norm(equip[key][1]) not in _norm(zh):
            out.append(("W4", "glossary/names.yaml", ja,
                        f"names.yaml 装备名与 equip key2 不一致：应为「{equip[key][1]}」（{equip[key][2]}）", ja, zh))
    # 装备页标题自身未翻译（key2 中日同形）
    for p in sorted(EQUIP_DIR.glob("equip-*.json")):
        try:
            k2 = (json.loads(p.read_text(encoding="utf-8")).get("key2") or {})
        except Exception:
            continue
        ja, zh = (k2.get("ja") or "").strip(), (k2.get("zh") or "").strip()
        if ja and ja == zh and not re.fullmatch(r"[\x00-\x7f]*", ja):
            out.append(("W4", f"i18n/{p.stem}", "key2", "装备页标题未翻译（key2 中日同形）", ja, zh))
    return out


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
    # 已整块译好的块（zh 非空且段数对齐）里的成员 key 不再单独报空译：
    # 渲染走的是块级 zh（块内子键只是行内标签切出来的碎片，本来就不该逐条译），
    # 否则每译一个新块就会凭空多出几条 E2 假阳性（2026-12-15 实测 7 块 +15 条）。
    blocks = data.get("_blocks") or {}
    covered: set = set()
    for bv in blocks.values():
        # 含 img 的块渲染期不走块级回退（成员必须各自有译文），这类块不能被「覆盖」豁免
        if (bv.get("zh") or "").strip() and not bv.get("img"):
            covered.update(bv.get("keys") or [])
    for k, v in data.items():
        if k == "_blocks" or not isinstance(v, dict):
            continue
        if k in covered:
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
    if not args.page:
        rows.extend(check_titles())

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

    order = {"E1": 0, "E2": 1, "E3": 2, "W1": 3, "W2": 4, "W3": 5, "I1": 6}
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
