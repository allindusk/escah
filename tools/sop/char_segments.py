# -*- coding: utf-8 -*-
"""角色详情页正文段落的导出/回写工具（自动排除评论区）。

用法：
  python tools/sop/char_segments.py dump characters/浴衣のシリカ
      -> 打印 JSON：{"page":..., "nodes":{key:{"ja":..,"zh":..}}, "blocks":{"blk2#4":{...}}}
  python tools/sop/char_segments.py dump characters/浴衣のシリカ --out a.json
  python tools/sop/char_segments.py apply characters/浴衣のシリカ patch.json
      patch.json 形如 {"key30":"新译文","blk2#4":"新译文"}；只改给出的位置，段数保持不变。

排除规则：最后一个「コメントフォーム」节点及其之后的节点；含「コメントフォーム / 過去ログ /
には、下位層のページがありません」的块，以及它之后的所有块；以日期时间开头的评论块。
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
I18N = ROOT / "data" / "parsed" / "i18n"

DATE = re.compile(r"^\d{4}-\d{2}-\d{2} ")
COMMENT_MARK = ("コメントフォーム", "過去ログ", "下位層のページがありません", "コメント/")


def _load(page):
    p = I18N / f"{page}.json"
    if not p.exists():
        raise SystemExit(f"页面不存在: {p}")
    return p, json.loads(p.read_text(encoding="utf-8"))


def _comment_key_start(d):
    keys = []
    for k, v in d.items():
        if k == "_blocks" or not isinstance(v, dict):
            continue
        if (v.get("ja") or "").strip() == "コメントフォーム":
            m = re.search(r"(\d+)$", k)
            if m:
                keys.append(int(m.group(1)))
    return max(keys) if keys else None


def extract(d, mode="body"):
    """mode: body=正文（默认，排除评论区）｜comments=只取评论区｜all=全页"""
    limit = _comment_key_start(d)
    nodes = {}
    for k, v in d.items():
        if k == "_blocks" or not isinstance(v, dict):
            continue
        m = re.search(r"(\d+)$", k)
        num = int(m.group(1)) if m else None
        if limit is not None and num is not None:
            if mode == "body" and num >= limit:
                continue
            if mode == "comments" and num < limit:
                continue
        ja, zh = v.get("ja") or "", v.get("zh") or ""
        if not ja.strip() and not zh.strip():
            continue
        nodes[k] = {"ja": ja, "zh": zh}

    blocks = {}
    ordered = sorted(d.get("_blocks", {}), key=lambda x: int(re.sub(r"\D", "", x) or 0))
    cut = None
    if limit is not None:
        # 用「块段文字 == 某节点文字」把块段对回节点，从而判断是否落在评论区
        text2key = {}
        for k, v in d.items():
            if k == "_blocks" or not isinstance(v, dict):
                continue
            t = (v.get("ja") or "").strip()
            if t:
                text2key.setdefault(t, k)

        def keynum(k):
            m = re.search(r"(\d+)$", k)
            return int(m.group(1)) if m else 0

        for bk in ordered:
            bv = d["_blocks"][bk]
            ja = (bv.get("ja") or "").split("\x01")
            for s in ja:
                k = text2key.get(s.strip())
                if k and keynum(k) >= limit:
                    cut = bk
                    break
            if cut:
                break

    if cut is not None and mode != "all":
        cutn = int(re.sub(r"\D", "", cut) or 0)
        if mode == "body":
            ordered = [b for b in ordered if int(re.sub(r"\D", "", b) or 0) < cutn]
        else:
            ordered = [b for b in ordered if int(re.sub(r"\D", "", b) or 0) >= cutn]

    for bk in ordered:
        bv = d["_blocks"][bk]
        ja = (bv.get("ja") or "").split("\x01")
        zh = (bv.get("zh") or "").split("\x01")
        if len(ja) != len(zh):
            continue
        for i, (a, z) in enumerate(zip(ja, zh)):
            if not a.strip() and not z.strip():
                continue
            blocks[f"{bk}#{i + 1}"] = {"ja": a, "zh": z}
    return {"nodes": nodes, "blocks": blocks}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["dump", "apply"])
    ap.add_argument("page")
    ap.add_argument("patch", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--with-comments", action="store_true", help="整页（含评论区）")
    ap.add_argument("--comments-only", action="store_true", help="只导出评论区")
    args = ap.parse_args()

    path, d = _load(args.page)
    mode = "comments" if args.comments_only else ("all" if args.with_comments else "body")

    if args.action == "dump":
        data = extract(d, mode)
        data = {"page": args.page, **data}
        text = json.dumps(data, ensure_ascii=False, indent=1)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"写出 {args.out}：节点 {len(data['nodes'])}，块段 {len(data['blocks'])}")
        else:
            print(text)
        return

    patch = json.loads(Path(args.patch).read_text(encoding="utf-8"))
    changed = 0
    for loc, new in patch.items():
        if "#" in loc:
            bk, idx = loc.split("#")
            bv = d["_blocks"].get(bk)
            if not bv:
                print(f"[跳过] 无块 {loc}")
                continue
            zh = bv["zh"].split("\x01")
            i = int(idx) - 1
            if i >= len(zh):
                print(f"[跳过] 越界 {loc}")
                continue
            if zh[i] != new:
                zh[i] = new
                bv["zh"] = "\x01".join(zh)
                changed += 1
        else:
            v = d.get(loc)
            if not isinstance(v, dict):
                print(f"[跳过] 无节点 {loc}")
                continue
            if (v.get("zh") or "") != new:
                v["zh"] = new
                changed += 1
    path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入 {args.page}：{changed} 段")


if __name__ == "__main__":
    main()
