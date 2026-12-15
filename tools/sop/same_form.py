#!/usr/bin/env python3
"""同形词归位：把「译文与原文完全相同」的待译条目登记进 glossary/high_freq.yaml。

为什么需要：extract 的判定是「zh 非空 且 zh≠ja」才算已译——因为它无法区分
「真的一样」和「没翻、把日文抄进 zh」。纯汉字同形词（天界/巫女/凸…）译完 zh 必然
等于 ja，于是每轮都被重新导出、每轮都要再「翻」一次，白烧 token。

本脚本把这类条目变成**显式确认**：只要 zh 已经等于 ja、且 ja 里没有假名、也没有
多行分隔符，就说明译者已经决定「照抄即可」，此时把它写进 high_freq（k==v）即进入
_HF_SAMESHAPE —— 从此既不进待译清单，渲染也直接用原文。

用法：
  python3 tools/sop/same_form.py                 # 处理今天的清单，直接写词表
  python3 tools/sop/same_form.py --dry-run       # 只看会写什么
  python3 tools/sop/same_form.py --date 20261215 --slugs raid-formations
写完后重跑 `python3 -m escah_pipeline.cli i18n extract --per-page` 即可看到清单收缩。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TODO = ROOT / "tools" / "_todo_translate"
I18N = ROOT / "data" / "parsed" / "i18n"
HF = ROOT / "glossary" / "high_freq.yaml"

KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
# 多行块用 \x01 分隔段；条目里出现它说明是块，不是单词，不归位
SEP = "\x01"


def load_hf_keys(text: str) -> set[str]:
    """粗略抓 high_freq 段里已有的键（顶格前、两空格缩进的行）。"""
    keys: set[str] = set()
    for line in text.splitlines():
        m = re.match(r"^  ([^:#][^:]*):\s*(.+?)\s*$", line)
        if m:
            keys.add(m.group(1).strip())
    return keys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None)
    ap.add_argument("--slugs", nargs="*", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if not TODO.is_dir():
        print(f"[错误] 找不到待译目录 {TODO}")
        return 1
    if a.date:
        date = a.date
    else:
        dates = sorted(p.name.rsplit("_", 1)[-1].split(".")[0]
                       for p in TODO.glob("*_????????*.txt"))
        dates = [d for d in dates if re.fullmatch(r"\d{8}", d)]
        date = dates[-1] if dates else datetime.now().strftime("%Y%m%d")
    if not re.fullmatch(r"\d{8}", date or ""):
        print("[错误] 拿不到日期，请用 --date YYYYMMDD")
        return 1

    hf_text = HF.read_text(encoding="utf-8")
    have = load_hf_keys(hf_text)

    added: list[tuple[str, str, str]] = []   # (词, slug, key)
    skipped_kana = skipped_other = 0

    for idx_path in sorted(TODO.glob(f"*_{date}_index.json")):
        slug = idx_path.name[: -(len(date) + len("_index.json") + 1)]
        slug = slug.replace("__", "/")
        if a.slugs and not any(slug == s or slug.split("/")[-1] == s for s in a.slugs):
            continue
        try:
            entries = json.loads((I18N / f"{slug.replace('/', '__')}.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        index = json.loads(idx_path.read_text(encoding="utf-8"))
        for key in index:
            if not key.startswith("key"):      # 块（blkN）不归位
                skipped_other += 1
                continue
            node = entries.get(key) or {}
            ja, zh = node.get("ja") or "", node.get("zh") or ""
            if not ja or zh != ja:
                skipped_other += 1
                continue
            if KANA.search(ja) or SEP in ja:
                skipped_kana += 1
                continue
            if ja.strip() in have:
                continue
            have.add(ja.strip())
            added.append((ja.strip(), slug, key))

    if not added:
        print(f"[空] {date} 没有需要归位的同形词（跳过：含假名 {skipped_kana}、其它 {skipped_other}）")
        return 0

    print(f"[待归位] {date}：{len(added)} 条")
    for w, slug, key in added:
        print(f"  {w}   ← {slug} {key}")

    if a.dry_run:
        print("\n--- dry-run：未写入词表 ---")
        return 0

    block = ["", "  # 中日同形、确认无需翻译（same_form.py 归位；k==v → _HF_SAMESHAPE）"]
    block += [f"  {w}: {w}" for w, _, _ in added]
    HF.write_text(hf_text.rstrip("\n") + "\n" + "\n".join(block) + "\n", encoding="utf-8")
    print(f"[OK] 已写入 {HF.relative_to(ROOT)}；重跑 extract 即可看到清单收缩")
    return 0


if __name__ == "__main__":
    sys.exit(main())