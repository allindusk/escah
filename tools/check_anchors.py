#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""全站站内锚点校验：检查每个本地链接的 #fragment 在目标页真实存在。

覆盖：
1. 页内/跨页链接的目标页面是否存在、目标 id 是否存在；
2. 空锚点（xxx.html#）；
3. zh 页面脚注区是否缺中文翻译（data-zh-missing）。

用法：
  python tools/check_anchors.py
  python tools/check_anchors.py --quiet
退出码：发现异常返回 1，否则 0。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import urllib.parse
from collections import Counter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRAG_DIR = os.path.join(REPO, "site", ".vitepress", "frag")
ID_RE = re.compile(r'\bid="([^"]+)"')
A_RE = re.compile(r'<a\b[^>]*?\bhref="([^"]*)"[^>]*>(.*?)</a>', re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")


def _resolve(path: str, base_slug: str, locale: str) -> tuple[str, str]:
    p = urllib.parse.unquote(path).split("?", 1)[0]
    m = re.match(r"^/(?:escah/)?(zh|ja)/(.*)$", p)
    if m:
        tloc, rest = m.group(1), m.group(2)
    else:
        tloc = locale
        if p.startswith("__ROUTE__/"):
            p = p[len("__ROUTE__/"):]
        rest = os.path.normpath(os.path.join(os.path.dirname(base_slug), p)).replace("\\", "/")
        while rest.startswith("../"):
            rest = rest[3:]
    if rest.endswith(".html"):
        rest = rest[:-5]
    return tloc, rest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--quiet", action="store_true", help="只输出汇总")
    args = ap.parse_args(argv)

    pages: dict[tuple[str, str], set[str]] = {}
    for path in glob.glob(os.path.join(FRAG_DIR, "**", "*.json"), recursive=True):
        bn = os.path.basename(path)
        if bn.endswith(".zh.json"):
            loc, slug = "zh", os.path.relpath(path, FRAG_DIR)[:-8].replace("\\", "/")
        elif bn.endswith(".ja.json"):
            loc, slug = "ja", os.path.relpath(path, FRAG_DIR)[:-8].replace("\\", "/")
        else:
            continue
        try:
            html = json.loads(open(path, encoding="utf-8").read()).get("html", "")
        except Exception:
            continue
        pages[(loc, slug)] = set(ID_RE.findall(html))

    errors: list[str] = []
    counts = Counter()
    checked = 0
    for loc, slug in sorted(pages):
        html = json.loads(open(os.path.join(FRAG_DIR, f"{slug}.{loc}.json"), encoding="utf-8").read()).get("html", "")
        if loc == "zh" and 'data-zh-missing="1"' in html:
            errors.append(f"[脚注] {slug}: 存在未翻译脚注")
            counts["FOOTNOTE_ZH_MISSING"] += 1
        for m in A_RE.finditer(html):
            href = m.group(1).strip()
            if not href or href.startswith(("http://", "https://", "//", "mailto:", "tel:", "javascript:", "data:")):
                continue
            if "#" not in href:
                continue
            path, anchor = href.split("#", 1)
            anchor = urllib.parse.unquote(anchor)
            text = TAG_RE.sub("", m.group(2)).strip()[:30]
            if not anchor:
                errors.append(f"[空锚点] {loc}/{slug}: {href} ({text})")
                counts["EMPTY_ANCHOR"] += 1
                continue
            tloc, tslug = (loc, slug) if not path else _resolve(path, slug, loc)
            if (tloc, tslug) not in pages:
                errors.append(f"[缺目标页] {loc}/{slug}: {href} ({text}) -> {tloc}/{tslug}")
                counts["PAGE_MISSING"] += 1
                continue
            checked += 1
            if anchor not in pages[(tloc, tslug)]:
                errors.append(f"[缺锚点] {loc}/{slug}: {href} ({text}) -> {tloc}/{tslug}#{anchor}")
                counts["ANCHOR_MISSING"] += 1

    print(f"锚点检查：{len(pages)} 页，站内 #锚点链接 {checked} 个，异常 {len(errors)} 条 {dict(counts) or ''}".rstrip())
    if not args.quiet:
        for e in errors[:80]:
            print("  " + e)
        if len(errors) > 80:
            print(f"  ... 其余 {len(errors) - 80} 条省略")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
