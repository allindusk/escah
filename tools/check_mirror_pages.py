# -*- coding: utf-8 -*-
"""宿主页 ↔ 引用页 译文一致性校验。

背景（2026-12-18）：广域战的 5 张地图在站内有**两份呈现**——
  · 宿主页 `map-list`（地图列表）：把每张图的正文整块嵌进同一页；
  · 引用页 `wide-map-001…005`：同一批原文单独成页（wide-battle 的「地图清单」链过去）。
两份都来自同一段日文原文，但各自有一套 i18n key，**分别翻译就会漂移**
（2026-12-18 实测：`カクセイの木・小x1` 在引用页译成「觉醒之木·小x1」、宿主页译成「觉醒之树·小x1」；
`ハニー諸島` 一处「哈尼诸岛」一处「哈尼群岛」）。key 级比对会被块级译文干扰
（块 zh 覆盖 key、空 key 也照样渲染），所以本脚本直接比对**渲染结果**：

    frag/map-list.zh.json 的某个 <h2> 小节  ↔  frag/<引用页>.zh.json 全文

比对口径：
  · 先切掉「概要」之前的内容（宿主页有地图图的图注，引用页没有）和评论表单之后的内容
    （两页的评论各是各的），只比正文+表格；
  · 再去掉标题、标签、所有空白（<br> 怎么切不影响判定）；
  · 按中英文句末标点切成句子集合比对，只报「这页有、那页没有」的句子。

用法：
  python3 tools/check_mirror_pages.py            # 只报告，退出码 0=一致 / 1=有漂移
  python3 tools/check_mirror_pages.py -v         # 额外打印每组的句子差异（默认最多 6 条）

新增同类「一页嵌多页」的页面时，往 PAIRS 里加一行即可。
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
FRAG = ROOT / "site" / ".vitepress" / "frag"

# (宿主页, 宿主页里的 <h2 id>, 下一个 <h2 id>, 引用页)
PAIRS: "list[tuple[str, str, str, str]]" = [
    ("map-list", "content_1_1", "content_1_2", "wide-map-002"),  # 新手教程
    ("map-list", "content_1_2", "content_1_3", "wide-map-001"),  # 闩市
    ("map-list", "content_1_3", "content_1_4", "wide-map-003"),  # 哈尼诸岛
    ("map-list", "content_1_4", "content_1_5", "wide-map-004"),  # 鹿之都
    ("map-list", "content_1_5", "content_1_6", "wide-map-005"),  # 天下四分
]
LOCALE = "zh"
SENT_SPLIT = re.compile(r"(?<=[。！？；!?;])")


def _load(frag_name: str) -> str:
    p = FRAG / f"{frag_name}.{LOCALE}.json"
    if not p.exists():
        return ""
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("html", "") or ""
    except Exception:
        return ""


def _slice(html: str, start_id: str, end_id: str) -> str:
    """切出宿主页某个 <h2 id=...> 小节：从该 h2 开标签之后，到下一个 h2 开标签之前。"""
    m = re.search(rf'<h2[^>]*id="{re.escape(start_id)}"[^>]*>', html)
    if not m:
        return ""
    a = m.end()
    b = re.search(rf'<h2[^>]*id="{re.escape(end_id)}"[^>]*>', html[a:])
    return html[a: a + b.start()] if b else html[a:]


def _body(html: str) -> str:
    """正文切片：去掉图注前缀与评论表单之后的内容。"""
    i = html.find("概要")
    if i > 0:
        html = html[i:]
    for stop in ('<div class="pcomment"', "评论表单", "コメント"):
        j = html.find(stop)
        if j > 0:
            html = html[:j]
    return html


def _sentences(html: str) -> "Counter[str]":
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    s = re.sub(r"<h[1-6][^>]*>.*?</h[1-6]>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    return Counter(x for x in SENT_SPLIT.split(s) if x)


def main(argv: "list[str]") -> int:
    verbose = "-v" in argv or "--verbose" in argv
    host_cache: "dict[str, str]" = {}
    bad = 0
    checked = 0
    for host, start_id, end_id, ref in PAIRS:
        if host not in host_cache:
            host_cache[host] = _load(host)
        h = host_cache[host]
        r = _load(ref)
        if not h or not r:
            print(f"[SKIP] {host}/{start_id} ↔ {ref}：frag 缺失（先跑 local-sync）")
            continue
        checked += 1
        A = _sentences(_body(_slice(h, start_id, end_id)))
        B = _sentences(_body(r))
        only_a = A - B
        only_b = B - A
        if not only_a and not only_b:
            continue
        bad += 1
        na = sum(only_a.values())
        nb = sum(only_b.values())
        print(f"[DRIFT] {host}#{start_id} ↔ {ref}：宿主页独有 {na} 句 / 引用页独有 {nb} 句")
        if verbose:
            for label, bag in (("宿主页", only_a), ("引用页", only_b)):
                for sent, n in list(bag.items())[:6]:
                    print(f"  {label}×{n}: {sent[:110]}")
    if bad:
        print(f"mirror pages: 比对 {checked} 组，{bad} 组不一致")
        if not verbose:
            print("  加 -v 看句子差异；同一句日文两边必须同一种译法，改完再跑一次。")
        return 1
    print(f"mirror pages: 比对 {checked} 组，全部一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))