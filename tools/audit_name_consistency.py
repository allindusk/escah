# -*- coding: utf-8 -*-
"""角色译名一致性审计（只读，不改数据）。

权威真值：data/parsed/characters/*.json 的 name / name_zh。

检查目标：
  1. 词表同键异译：同一日文键在多个 glossary 表中给出不同中文。
  2. 整句缓存旧译：phrases_manual.yaml / phrases.yaml / high_freq.yaml / terms.yaml
     的日文键包含某角色权威日文名，但中文值不含该角色权威中文名。
  3. 页面译文旧译：data/parsed/i18n/**/*.json 的 (ja, zh) 节点同样规则。

用法：
  python tools/audit_name_consistency.py            # 打印报告
  python tools/audit_name_consistency.py --check    # 有冲突时退出码 1（适合作为闸门）
  python tools/audit_name_consistency.py --write-md docs/name_consistency.md
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GLOSSARY = ROOT / "glossary"
I18N_DIR = ROOT / "data" / "parsed" / "i18n"
CHAR_DIR = ROOT / "data" / "parsed" / "characters"


def load_chars() -> dict[str, str]:
    chars: dict[str, str] = {}
    for f in sorted(glob.glob(str(CHAR_DIR / "*.json"))):
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
        except Exception:
            continue
        ja = (d.get("name") or "").strip()
        zh = (d.get("name_zh") or "").strip()
        if ja and zh:
            chars[ja] = zh
    return chars


def walk_i18n(obj, out: list[tuple[str, str]]):
    if isinstance(obj, dict):
        if isinstance(obj.get("ja"), str) and isinstance(obj.get("zh"), str):
            out.append((obj["ja"], obj["zh"]))
        for v in obj.values():
            walk_i18n(v, out)
    elif isinstance(obj, list):
        for v in obj:
            walk_i18n(v, out)


def load_glossary_tables() -> dict[str, dict[str, str]]:
    tables: dict[str, dict[str, str]] = {}
    for path in sorted(GLOSSARY.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for section, value in data.items():
            if not isinstance(value, dict):
                continue
            leaves = {
                k: v for k, v in value.items()
                if isinstance(k, str) and isinstance(v, str)
            }
            if leaves:
                tables[f"{path.name}:{section}"] = leaves
    return tables


def find_name_conflicts(chars: dict[str, str], ja: str, zh: str) -> list[tuple[str, str]]:
    """返回该条译文里「日文含权威名但中文缺权威译名」的角色列表。"""
    if not zh.strip() or zh.strip() == "（该图片在原站缺失）":
        return []
    hits = []
    for cja, czh in chars.items():
        if len(cja) < 3 or cja == czh:
            continue
        if cja in ja and czh not in zh:
            hits.append((cja, czh))
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="发现冲突时返回退出码 1")
    ap.add_argument("--write-md", help="把完整报告写入指定 Markdown 文件")
    args = ap.parse_args()

    chars = load_chars()
    tables = load_glossary_tables()

    # 1) 词表同键异译
    key_rows: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for tname, table in tables.items():
        for k, v in table.items():
            if k.strip() and v.strip():
                key_rows[k].append((tname, v))
    same_key_conflicts = [
        (k, rows) for k, rows in key_rows.items()
        if len({v for _, v in rows}) > 1
    ]

    # 2) 整句缓存/非角色表冲突
    glossary_conflicts: dict[tuple[str, str], list[tuple[str, str, str]]] = collections.defaultdict(list)
    scan_tables = [
        "phrases_manual.yaml:phrases",
        "phrases.yaml:phrases",
        "high_freq.yaml:high_freq",
        "terms.yaml:page_titles",
        "terms.yaml:inline_terms",
    ]
    for tname in scan_tables:
        table = tables.get(tname, {})
        for ja, zh in table.items():
            for cja, czh in find_name_conflicts(chars, ja, zh):
                glossary_conflicts[(cja, czh)].append((tname, ja, zh))

    # 3) 已落盘页面译文冲突
    page_conflicts: dict[tuple[str, str], list[tuple[str, str, str]]] = collections.defaultdict(list)
    page_nodes = 0
    for f in sorted(I18N_DIR.rglob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        pairs: list[tuple[str, str]] = []
        walk_i18n(data, pairs)
        page_nodes += len(pairs)
        rel = str(f.relative_to(ROOT))
        for ja, zh in pairs:
            for cja, czh in find_name_conflicts(chars, ja, zh):
                page_conflicts[(cja, czh)].append((rel, ja, zh))

    gloss_entries = sum(len(v) for v in glossary_conflicts.values())
    page_entries = sum(len(v) for v in page_conflicts.values())

    print(f"角色权威名 {len(chars)} 个；页面 i18n 节点 {page_nodes} 条")
    print(f"1) 词表同键异译：{len(same_key_conflicts)} 组")
    print(f"2) 整句/词表条目角色名不一致：{gloss_entries} 条 / {len(glossary_conflicts)} 个角色名")
    print(f"3) 页面译文角色名不一致：{page_entries} 条 / {len(page_conflicts)} 个角色名")

    def emit_group(title: str, data, top: int = 15):
        print(f"\n=== {title} ===")
        for (cja, czh), rows in sorted(data.items(), key=lambda kv: -len(kv[1]))[:top]:
            sources = collections.Counter(r[0] for r in rows)
            sample = rows[0][2].replace("\n", " ")[:120]
            src_text = ", ".join(f"{k}×{v}" for k, v in sources.most_common(2))
            print(f"  {cja} → {czh}  [{len(rows)} 条; {src_text}]")
            print(f"     样例：{sample}")

    emit_group("整句/词表条目（Top 15）", glossary_conflicts)
    emit_group("页面译文（Top 15）", page_conflicts)

    if args.write_md:
        out = []
        out.append("# 角色译名一致性审计\n")
        out.append(f"- 角色权威名：{len(chars)} 个")
        out.append(f"- 页面 i18n 节点：{page_nodes} 条")
        out.append(f"- 词表同键异译：{len(same_key_conflicts)} 组")
        out.append(f"- 整句/词表条目角色名不一致：{gloss_entries} 条 / {len(glossary_conflicts)} 个角色名")
        out.append(f"- 页面译文角色名不一致：{page_entries} 条 / {len(page_conflicts)} 个角色名\n")

        out.append("## 一、整句/词表条目不一致（按条数排序）\n")
        out.append("| 权威日文名 | 权威中文名 | 条数 | 涉及表层 | 样例译文 |")
        out.append("|---|---|---:|---|---|")
        for (cja, czh), rows in sorted(glossary_conflicts.items(), key=lambda kv: -len(kv[1])):
            sources = collections.Counter(r[0] for r in rows)
            src_text = "、".join(f"{k}×{v}" for k, v in sources.most_common())
            sample = rows[0][2].replace("\n", " ").replace("|", "\\|")[:120]
            out.append(f"| {cja} | {czh} | {len(rows)} | {src_text} | {sample} |")

        out.append("\n## 二、页面译文不一致（按条数排序）\n")
        out.append("| 权威日文名 | 权威中文名 | 条数 | 涉及文件数 | 样例译文 |")
        out.append("|---|---|---:|---:|---|")
        for (cja, czh), rows in sorted(page_conflicts.items(), key=lambda kv: -len(kv[1])):
            files = {r[0] for r in rows}
            sample = rows[0][2].replace("\n", " ").replace("|", "\\|")[:120]
            out.append(f"| {cja} | {czh} | {len(rows)} | {len(files)} | {sample} |")

        if same_key_conflicts:
            out.append("\n## 三、词表同键异译\n")
            for k, rows in sorted(same_key_conflicts, key=lambda x: -len(x[1])):
                vals = "；".join(f"{t}={v}" for t, v in rows)
                out.append(f"- `{k}`：{vals}")

        Path(args.write_md).write_text("\n".join(out) + "\n", encoding="utf-8")
        print(f"\n完整报告已写入：{args.write_md}")

    has_issue = bool(same_key_conflicts or glossary_conflicts or page_conflicts)
    return 1 if (args.check and has_issue) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
