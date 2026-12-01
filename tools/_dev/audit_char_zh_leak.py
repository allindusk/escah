#!/usr/bin/env python3
"""诊断角色浮窗数据（data/parsed/characters/*.json）中「单元格 zh 串行泄漏」。

背景：chara.py 原逻辑里 `zh` 变量未在每个单元格重置，row_keep_ja 分支或
char_cell_zh 返回 None 时会沿用上一格的中文，导致 CV 标签显示成「情人节」之类。

判定：某单元格的 zh 与「同一行内另一个单元格的 zh」完全相同，且本格 ja 不同，
即视为泄漏嫌疑；另外单独统计保留日文行（本名/CV/イラスト…）里带 zh 的格。
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHAR_DIR = ROOT / "data/parsed/characters"
RETAIN = {"本名", "CV", "イラスト", "イラストレーター", "声優", "原画"}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    files = sorted(CHAR_DIR.glob("*.json"))
    pages_bad = 0
    cells_bad = 0
    per = Counter()
    examples = []
    retain_zh = Counter()
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        bad_here = 0
        for sec in (data.get("sections") or {}).values():
            for row in sec.get("rows", []):
                head = next((c.get("t", "").strip() for c in row if c.get("h")), "")
                zhs = [c.get("zh") for c in row if c.get("zh")]
                dup = {z for z in zhs if zhs.count(z) > 1}
                for c in row:
                    z = c.get("zh")
                    if z and z in dup and c.get("t") != z:
                        bad_here += 1
                        per[(f.stem, sec.get("label", ""))] += 1
                        if len(examples) < 12:
                            examples.append(f"{f.stem} | {head} | {c.get('t')[:20]} -> {z[:20]}")
                    if c.get("h") and head in RETAIN and z:
                        retain_zh[(head, z)] += 1
        if bad_here:
            pages_bad += 1
            cells_bad += bad_here
    print(f"角色文件 {len(files)}  疑似泄漏页 {pages_bad}  疑似泄漏单元格 {cells_bad}")
    print("保留日文行里仍带 zh 的标签：")
    for (h, z), n in retain_zh.most_common(20):
        print(f"  {h} -> {z}  x{n}")
    print("样例：")
    for e in examples:
        print("  " + e)


if __name__ == "__main__":
    main()
