#!/usr/bin/env python3
"""修复角色浮窗数据里被「串行泄漏」污染的单元格译文。

背景：chara.py 的 zh 变量未在每个单元格重置，保留日文行（本名/CV/插画）会沿用
上一格（特殊属性）的中文，导致 CV 标签显示成「情人节」「万圣节」等。代码已修，
本脚本清理历史产物：

  1. 标签格（th）：期望值 = i18n.char_label_zh(ja)；有期望且不一致 → 覆盖；
     无期望但该中文等于同页某个「值」单元格的中文 → 判定为泄漏，删除。
  2. 保留日文行的值格：按约定不得带中文，直接删除 zh/tr。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

from escah_pipeline import i18n  # noqa: E402

CHAR_DIR = ROOT / "data/parsed/characters"
RETAIN = {"本名", "CV", "イラスト", "イラストレーター", "声優", "原画"}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    files = sorted(CHAR_DIR.glob("*.json"))
    fixed_label = dropped = keepja = filled = 0
    pages = 0
    samples: list[str] = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        changed = False
        value_zh = {
            c.get("zh")
            for sec in (data.get("sections") or {}).values()
            for row in sec.get("rows", [])
            for c in row
            if not c.get("h") and c.get("zh")
        }
        for sec in (data.get("sections") or {}).values():
            for row in sec.get("rows", []):
                head = next((c.get("t", "").strip() for c in row if c.get("h")), "")
                for c in row:
                    t = c.get("t", "")
                    z = c.get("zh")
                    if c.get("h"):
                        exp = i18n.char_label_zh(t)
                        if exp and z != exp:
                            c["zh"] = exp
                            fixed_label += 1
                            changed = True
                            if z is None:
                                filled += 1
                            elif len(samples) < 8:
                                samples.append(f"{f.stem} | {t}: {z} -> {exp}")
                        elif not exp and z in value_zh:
                            c.pop("zh", None)
                            dropped += 1
                            changed = True
                        continue
                    if not z:
                        continue
                    if head in RETAIN:
                        c.pop("zh", None)
                        c.pop("tr", None)
                        keepja += 1
                        changed = True
        if changed:
            pages += 1
            f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"文件 {len(files)}  修改 {pages}  标签纠正 {fixed_label}（其中补空缺 {filled}）  泄漏删除 {dropped}  保留行清值 {keepja}")
    for s in samples:
        print("  " + s)


if __name__ == "__main__":
    main()
