#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""页面标题 / 角色中文名完整性体检（只读）。

防止两类回退：
  A. site/.vitepress/theme/.gen-data/page-times.json 中页面中文标题仍等于含假名的日文原名
  B. data/parsed/characters/*.json 中角色 name_zh 为空（或仍为含假名的日文名）
用法：python3 tools/check_titles.py
退出码：发现任一遗漏返回 1，否则返回 0。
"""
import json, re, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
KANA = re.compile(r"[\u3041-\u309f\u30a1-\u30ffー]")

issues = []

pt = ROOT / "site/.vitepress/theme/.gen-data/page-times.json"
if not pt.exists():
    issues.append(f"缺少 {pt.relative_to(ROOT)}（需先跑 sync-site）")
else:
    data = json.loads(pt.read_text(encoding="utf-8"))
    pages = [it for items in data.values() if isinstance(items, list) for it in items]
    for it in pages:
        ja = (it.get("ja") or "").strip()
        zh = (it.get("zh") or "").strip()
        if ja and KANA.search(ja) and (not zh or zh == ja):
            issues.append(f"页面标题回退日文：{ja}")
    print(f"页面标题 {len(pages)} 个")

chars = ROOT / "data/parsed/characters"
if not chars.is_dir():
    issues.append(f"缺少 {chars.relative_to(ROOT)}")
else:
    files = sorted(chars.glob("*.json"))
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        name = (d.get("name") or f.stem).strip()
        name_zh = (d.get("name_zh") or "").strip()
        if name and KANA.search(name) and (not name_zh or name_zh == name):
            issues.append(f"角色中文名缺失：{name}")
    print(f"角色文件 {len(files)} 个")

if issues:
    print(f"\n发现 {len(issues)} 处遗漏：")
    for msg in issues:
        print(f"  - {msg}")
    print("\n处理：角色名补 glossary/characters.yaml 后重新生成；其他页面标题补 glossary/page_titles_missing.yaml。")
    sys.exit(1)
print("\nPASS：页面标题与角色中文名均无日文回退")