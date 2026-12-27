#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""超链接位置防回归检查（只报不改）。

覆盖两类此前的真实故障：
1. data/parsed/i18n/*.json 中 links_zh 越界、倒序、重叠、空区间；
2. 渲染产物中链接文字被相邻字符“吞进去”（例如 SR 链接包住 SSR 里的 SR，
   R 链接包住 SR 里的 R），以及旧的句末【显示名】回退链接。

用法：
  python tools/check_links.py                # 数据文件 + 已生成的 zh 片段
  python tools/check_links.py --data-only    # 只查数据文件（无需先 sync-site）
  python tools/check_links.py --render-only  # 只查渲染结果（sync-site 自动调用）
退出码：对应检查范围内发现异常返回 1，否则 0。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

REPO = Path(__file__).resolve().parent.parent
I18N = REPO / "data" / "parsed" / "i18n"
FRAG = REPO / "site" / ".vitepress" / "frag"

ASCII_WORD = re.compile(r"^[A-Za-z]{1,5}$")
ALNUM = re.compile(r"[A-Za-z0-9]")
CHAR_REFS = REPO / "site" / ".vitepress" / "theme" / "charRefs.json"
# 这俩页面整页禁用角色浮窗（MirrorContent.vue SITE_PURES），char-ref 会被剥成纯文本，必须用普通 <a>。
NO_POPUP_PAGES = {"list-supporter", "list-npc"}


def _char_names(errors: list[str] | None = None) -> set[str]:
    """读取前端角色浮窗白名单；不在表内的 data-char 会被 stripPresetCharTags 剥成纯文本。"""
    try:
        refs = json.loads(CHAR_REFS.read_text(encoding="utf-8"))
        names = refs.get("names") or []
        return set(names) if isinstance(names, list) else set()
    except Exception:
        if errors is not None:
            errors.append(f"[数据] 角色表缺失或无法读取：{CHAR_REFS}（请先运行 sync-site）")
        return set()


def check_data(errors: list[str]) -> int:
    checked = 0
    char_names = _char_names(errors)
    for path in sorted(I18N.rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        blocks = data.get("_blocks")
        if not isinstance(blocks, dict):
            continue
        rel = path.relative_to(REPO)
        for bid, blk in blocks.items():
            if not isinstance(blk, dict):
                continue
            spans = blk.get("links_zh")
            if not spans:
                continue
            zh = blk.get("zh") or ""
            checked += len(spans)
            prev_end = -1
            for idx, span in enumerate(spans):
                if not isinstance(span, (list, tuple)) or len(span) < 4:
                    errors.append(f"[数据] {rel} {bid} links_zh[{idx}] 结构非法：{span!r}")
                    continue
                start, end = span[0], span[1]
                if not isinstance(start, int) or not isinstance(end, int):
                    errors.append(f"[数据] {rel} {bid} links_zh[{idx}] 偏移非整数：{span!r}")
                    continue
                if start < 0 or end <= start or end > len(zh):
                    errors.append(
                        f"[数据] {rel} {bid} links_zh[{idx}] 越界/空区间 "
                        f"[{start},{end})，zh 长度 {len(zh)}"
                    )
                    continue
                if start < prev_end:
                    errors.append(
                        f"[数据] {rel} {bid} links_zh[{idx}] 与前一个区间重叠或乱序："
                        f"[{start},{end})"
                    )
                prev_end = max(prev_end, end)
                if not zh[start:end].strip():
                    errors.append(f"[数据] {rel} {bid} links_zh[{idx}] 命中的译文为空")
                # is_char=1 会渲染成 <span class="char-ref" data-char="...">；
                # 前端只保留 charRefs.names 里的角色，其余会被剥成纯文本 → 链接丢失。
                if len(span) >= 5 and int(span[3]) == 1:
                    key = str(span[4])
                    if char_names and key not in char_names:
                        errors.append(
                            f"[数据] {rel} {bid} links_zh[{idx}] data-char {key!r} "
                            f"不在角色表（前端会剥离链接，译文={zh[start:end]!r}）"
                        )
                    if path.stem in NO_POPUP_PAGES:
                        errors.append(
                            f"[数据] {rel} {bid} links_zh[{idx}] 位于整页禁浮窗页面，"
                            f"is_char 必须为 0 普通链接（当前 data-char={key!r}）"
                        )
    return checked


def _link_boundary_issue(anchor, text: str) -> tuple[str, str] | None:
    """短英文标签（SR/R/NPC 等）必须作为独立词出现，不能嵌在 S|SR 等词里。"""
    parent = anchor.parent
    if parent is None:
        return None
    marker = "\ue000"
    anchor.insert(0, marker)
    full = parent.get_text()
    pos = full.find(marker)
    if anchor.contents and getattr(anchor.contents[0], "string", None) == marker:
        anchor.contents[0].extract()
    else:
        # 兜底移除 sentinel 文本节点
        for node in list(anchor.contents):
            if str(node) == marker:
                node.extract()
                break
    if pos < 0:
        return None
    before = full[pos - 1] if pos > 0 else ""
    after_pos = pos + len(marker) + len(text)
    after = full[after_pos] if after_pos < len(full) else ""
    if (before and ALNUM.match(before)) or (after and ALNUM.match(after)):
        return before, after
    return None


def check_rendered(errors: list[str]) -> tuple[int, int]:
    checked = 0
    tail_links = 0
    char_names = _char_names(errors)
    if not FRAG.is_dir():
        errors.append(f"[渲染] 片段目录不存在：{FRAG}（请先运行 sync-site）")
        return 0, 0
    for path in sorted(FRAG.rglob("*.zh.json")):
        try:
            html = json.loads(path.read_text(encoding="utf-8")).get("html") or ""
        except Exception:
            continue
        if 'class="escah-ilink"' not in html and 'class="char-ref"' not in html:
            continue
        soup = BeautifulSoup(html, "lxml")
        if char_names:
            for sp in soup.select("span.char-ref[data-char]"):
                key = sp.get("data-char") or ""
                if key not in char_names:
                    errors.append(
                        f"[渲染] {path.name} 角色链接 data-char {key!r} "
                        f"不在角色表（前端会剥成纯文本）：{sp.get_text()[:30]!r}"
                    )
                if path.name.split(".")[0] in NO_POPUP_PAGES:
                    errors.append(
                        f"[渲染] {path.name} 整页禁浮窗页面仍出现 char-ref span "
                        f"data-char={key!r}（前端会剥成纯文本）：{sp.get_text()[:30]!r}"
                    )
        for anchor in soup.select("a.escah-ilink"):
            checked += 1
            text = anchor.get_text()
            if text.startswith("【") and text.endswith("】"):
                tail_links += 1
                errors.append(
                    f"[渲染] {path.name} 仍存在句末【链接】回退：{text}"
                )
                continue
            if ASCII_WORD.match(text):
                issue = _link_boundary_issue(anchor, text)
                if issue:
                    errors.append(
                        f"[渲染] {path.name} 链接文字 {text!r} 被相邻字符粘连"
                        f"（前={issue[0]!r} 后={issue[1]!r}），疑似边界错位"
                    )
    return checked, tail_links


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--data-only", action="store_true", help="只检查 i18n 数据，不检查渲染片段")
    g.add_argument("--render-only", action="store_true", help="只检查已生成的渲染片段")
    args = ap.parse_args(argv)

    data_errors: list[str] = []
    render_errors: list[str] = []
    data_spans = 0
    rendered = 0
    if not args.render_only:
        data_spans = check_data(data_errors)
    if not args.data_only:
        rendered, _ = check_rendered(render_errors)

    errors = ([] if args.render_only else data_errors) + ([] if args.data_only else render_errors)
    print(f"links_zh 区间 {data_spans} 个，渲染链接 {rendered} 个，异常 {len(errors)} 条")
    for item in errors[:100]:
        print("  " + item)
    if len(errors) > 100:
        print(f"  ... 其余 {len(errors) - 100} 条省略")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())