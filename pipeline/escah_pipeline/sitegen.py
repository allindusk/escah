"""生成 VitePress 站点内容：双语 .md、数据 JSON、侧边栏、图片同步。

数据流：data/parsed/ja（日文片段）+ data/parsed/zh（中文片段/人工覆盖）
      → site/ja、site/zh（生成的 .md，不手工编辑）+ site/public（数据与图片）
"""
from __future__ import annotations

import hashlib
import html as _html
import json
import os
import posixpath
import re
import shutil
from urllib.parse import quote, unquote, unquote_plus, urljoin
import yaml

from bs4 import BeautifulSoup
from lxml import etree
from lxml import html as lxml_html

from . import config
from . import char_names
from . import i18n
from . import pagetitles
from .logutil import get_logger
from .parser_puki import rewrite_lazy_images_html, safe_id
from .registry import load_registry
from .retain import RETAIN_VALUE_LABELS, is_retain_label
from .snapshot import Manifest, page_filename

log = get_logger()

CATEGORY_LABELS = {
    "guide": {"ja": "ゲームガイド", "zh": "游戏指南"},
    "character": {"ja": "キャラクター", "zh": "角色"},
    "system": {"ja": "システム", "zh": "系统"},
    "equipment": {"ja": "装備・アイテム", "zh": "装备与道具"},
    "quest": {"ja": "クエスト・ミッション", "zh": "任务与使命"},
    "misc": {"ja": "その他", "zh": "其他"},
    "character-detail": {"ja": "キャラクター詳細", "zh": "角色详情"},
}
CATEGORY_ORDER = ["guide", "character", "system", "equipment", "quest", "misc"]

# 「收录角色」只统计抽卡角色；サポーター / NPC 有角色页但不是可出战角色
CHAR_RARITIES = ("SSR", "SR", "R")

# ---- 侧边栏显式结构（slug 驱动；顺序即展示顺序）----
# 顶层组 cat 对应 CATEGORY_LABELS；中间节点 slug 既是页也是容器（展开看子项）；
# _SB_DIV 为视觉分隔符。zh 站点部分页需改名（去活动编号 / 加 VIP 说明），见 _SB_OVERRIDE_ZH。
_SB_DIV = "__SB_DIV__"
_SB_OVERRIDE_ZH = {
    "wide-battle": "广域战",
    "annihilation": "歼灭战",
    "shop": "商店（VIP等级）",
}
SIDEBAR_TREE = [
    {"cat": "character", "collapsed": True, "items": [
        {"slug": "characters", "items": [
            {"slug": "rarity-links", "combined": ["list-ssr", "list-sr", "list-r"], "sep": " | "},
        ]},
        {"slug": "list-supporter"},
        {"slug": "list-npc"},
        _SB_DIV,
        {"slug": "skills"},
        {"slug": "unique-effects"},
        {"slug": "special-attributes"},
        _SB_DIV,
        {"slug": "bedroom-scenes"},
        {"slug": "artists"},
        {"slug": "voice-actors"},
        {"slug": "release-history"},
    ]},
    {"cat": "guide", "flat": True, "collapsed": True},
    {"cat": "system", "collapsed": True, "items": [
        {"slug": "battle", "items": [
            {"slug": "raid", "items": [
                {"slug": "raid-recommended"},
                {"slug": "raid-buff-debuff"},
                {"slug": "raid-formations"},
            ]},
        {"slug": "b-universe"},
        {"slug": "wide-battle", "items": [{"slug": "map-list"}]},
        {"slug": "annihilation"},
        ]},
        _SB_DIV,
        {"slug": "limit-break"},
        {"slug": "awakening"},
        {"slug": "level-cap"},
        _SB_DIV,
        {"slug": "treasure-box"},
        {"slug": "exchange"},
        {"slug": "character-exchange"},
        {"slug": "collection"},
        _SB_DIV,
        {"slug": "shop"},
    ]},
    {"cat": "equipment", "collapsed": True, "items": [
        {"slug": "equipment", "items": [{"slug": "super-equipment"}]},
        {"slug": "items", "items": [{"slug": "item-value-guide"}]},
    ]},
    {"cat": "quest", "collapsed": True, "items": [
        {"slug": "main-story", "items": [{"slug": "scenario-order"}]},
        {"slug": "main-quest"},
        {"slug": "daily-quest"},
        {"slug": "missions"},
        _SB_DIV,
        {"slug": "events"},
    ]},
    {"cat": "misc", "flat": True, "collapsed": True},
]
# 「平铺」分类（= 侧栏按 registry 原顺序列出**全部**该分类页）。这意味着**注册表里多一条
# 这类页，左侧导航栏就多一项** —— 用户的硬约束是导航栏不允许新增镜像页（2026-09-27）。
# 其它分类由上面的 SIDEBAR_TREE 用**显式 slug** 列举，新增条目不会自动出现在侧栏里。
# 这里从 SIDEBAR_TREE 派生（单一来源），供 updater 判断"某个 planned 项会不会新增进侧栏"。
SIDEBAR_FLAT_CATEGORIES: tuple[str, ...] = tuple(
    g["cat"] for g in SIDEBAR_TREE if g.get("flat")
)
_MTIME_RE = re.compile(r"Last-modified:\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[^<\n]*)")

MD_TEMPLATE = """---
title: "{title}"
layout: doc
{prevnext}meta:
  sourceUrl: "{source_url}"
  sourceUpdated: "{source_updated}"
  synced: "{synced}"
  reviewed: {reviewed}
  translated: {translated}
---

<h1 class="escah-page-h1">{html_title}</h1>

<script setup>
import frag from "{rel}"
</script>

<MirrorContent :html="frag.html" />
"""


def _html_escape(text: str) -> str:
    """标题落进正文 <h1> 时转义。

    标题来自 glossary 译名，可能含 & < > 或 Vue 插值符号 { }；不转义会让 Vue 模板
    编译报错或把标题吃掉。SEO 上每页必须有一个可见 h1（此前全站 0 个）。
    """
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("{", "&#123;")
        .replace("}", "&#125;")
    )


# lxml.html 会把属性名规范为小写，这里把 SVG 等需要大小写的属性还原回去
_SVG_ATTRS = {
    "viewbox": "viewBox",
    "preserveaspectratio": "preserveAspectRatio",
    "gradientunits": "gradientUnits",
    "gradienttransform": "gradientTransform",
    "clippathunits": "clipPathUnits",
    "clippath": "clipPath",
}


def _sanitize_html(html: str) -> str:
    """规范化 PukiWiki 原始 HTML 片段，使其可被 VitePress/Vue 安全解析。

    PukiWiki 产出的 HTML 常有嵌套错乱/未闭合标签（如 TOC 的 li/ul 层级错位、
    plugin-spoiler 未闭合的 span）与内联事件处理器（onclick）。前者会让 Vue
    模板编译器报 “Element is missing end tag”（其解析器比浏览器严格，不接受
    html.parser 的“修复”结果），后者依赖原站 JS（tglRgn 等）而无意义。

    这里用 lxml.html 以整树方式重新平衡所有标签，输出天然合法的 HTML；
    只做呈现层清洗，不改动 data/parsed 下忠实保留的解析数据。
    """
    if not html:
        return html
    try:
        frag = lxml_html.fragment_fromstring(html, create_parent="div")
    except Exception:
        frag = lxml_html.fromstring(f"<div>{html}</div>")
    for el in frag.iter():
        if not isinstance(el.tag, str):  # 注释/处理指令等
            continue
        for attr in list(el.attrib):
            if attr.lower().startswith("on"):
                del el.attrib[attr]

    # ---- 清理导航/工具类超链接（用户要求：已有目录，不必保留这些导航）----
    _strip_nav_links(frag)

    # ---- 角色链接保留（不再去链接化）----
    # 角色详情页（/zh/characters/名.html，370+ 个）真实存在，站内链接可直接跳转不
    # 会 404。保留正文内「<a href=characters/名.html>」后：i18n 的「句末【链接】」
    # 方案会把它提取到句末【角色名】（统一全站超链接行为）；客户端 tagCharLinks
    # 对其打 data-char，浮窗 hover/点击固定窗照常。不再改写成 <span data-char>，
    # 以免译文被注入替换（用户要求：正文不做注入）。
    _neutralize_char_links(frag)

    # ---- 页内目录（wiki .contents）锚点修正：PukiWiki 的 TOC 链接指向内层
    #      anchor(<a id="y4f8fac5">) 的哈希，而该内层 anchor 已被 _strip_nav_links
    #      剥离（仅保留 <hX id="content_1_0">）。导致页内目录点击无反应。这里按
    #      文本匹配把 TOC 链接重指向真实存在的标题 id，恢复页内跳转。----
    _relink_toc(frag)

    # ---- 剥离 PukiWiki 行署名编辑戳（--[page]YYYY-MM-DD(周X)HH:MM:SS）----
    # 这是 wiki 元数据（谁在何时编辑该行），任何语言页都不应显示，且会污染译文
    # （LLM 把「角色名+编辑戳」整行当句子翻译，导致角色名被错译）。在解析期就删掉。
    _strip_edit_stamps(frag)

    # ---- 表格：去空白表 + 外包横向滚动容器（多列属性/对比表可横滑，避免裁切）----
    for tbl in frag.xpath(".//table"):
        if not (tbl.text_content() or "").strip() and not tbl.xpath(".//img"):
            tbl.drop_tree()
    for tbl in frag.xpath(".//table"):
        wrapper = etree.Element("div", attrib={"class": "table-scroll"})
        tbl.addprevious(wrapper)
        wrapper.append(tbl)

    out = lxml_html.tostring(frag, method="html", encoding="unicode")
    # 去掉为平衡而包的最外层 <div>…</div>
    if out.startswith("<div>") and out.rstrip().endswith("</div>"):
        out = out[len("<div>"):-len("</div>")]
    for low, cam in _SVG_ATTRS.items():
        out = re.sub(rf'\b{low}=', f"{cam}=", out, flags=re.I)
    # 折叠属性值内的换行/多余空白：PukiWiki 会把 style 等属性格式化到多行，
    # 而 Vue 的 HTML 词法分析器无法在带换行的属性值上正确闭合标签，
    # 会误报 “Element is missing end tag”
    out = re.sub(
        r'="([^"]*?)"',
        lambda m: '="{}"'.format(re.sub(r"\s+", " ", m.group(1))),
        out,
    )
    return out


_EDIT_STAMP_RE = re.compile(
    r"--\[[^\]]*\][0-9]{4}-[0-9]{2}-[0-9]{2}\([^)]*\)[0-9]{2}:[0-9]{2}:[0-9]{2}"
)


# ---------------------------------------------------------------- 安全兜底 ----
# 正文来自可公开编辑的第三方 WIKI（PukiWiki），最终以 v-html 注入并由 SSR 写进
# 静态 HTML —— SSR 产物里的 <script> 是**会执行**的（不同于 innerHTML 插入）。
# 因此落 frag 前统一剥掉一切可执行/可改基址/可外联的标签与协议，不依赖上游干净。
_DANGEROUS_TAGS = {"script", "iframe", "object", "embed", "base", "meta", "link", "noscript"}
_DANGEROUS_ATTRS = {"srcdoc", "http-equiv", "formaction", "action"}
_URL_ATTRS = {"href", "src", "xlink:href", "data", "poster", "background"}
_DANGEROUS_SCHEME_RE = re.compile(
    r"^\s*(?:(?:javascript|vbscript)\s*:|data\s*:\s*text/html)", re.I
)
_DANGEROUS_HINT_RE = re.compile(
    r"<\s*(?:script|iframe|object|embed|base|meta|link)\b|javascript\s*:|vbscript\s*:"
    r"|data\s*:\s*text/html|srcdoc\s*=",
    re.I,
)


def _strip_dangerous_html(html: str) -> str:
    """剥离可执行/可外联的 HTML 构造，供所有 frag（含 i18n 页）落盘前兜底。

    幂等；只在命中可疑构造时才解析（绝大多数页面直接原样返回，无额外开销）。
    保留 <svg>/<style>（当前两者都用于纯呈现），只处理：
      · 标签：script / iframe / object / embed / base / meta / link / noscript
      · 属性：srcdoc / http-equiv / formaction / action（target 由 noopener 关掉）
      · 协议：href/src 等以 javascript: / vbscript: / data:text/html 开头
    """
    if not html or not _DANGEROUS_HINT_RE.search(html):
        return html
    try:
        frag = lxml_html.fragment_fromstring(html, create_parent="div")
    except Exception:
        return html
    for el in list(frag.iter()):
        if not isinstance(el.tag, str):
            continue
        if el.tag.lower() in _DANGEROUS_TAGS:
            el.drop_tree()
            continue
        for name in list(el.attrib):
            low = name.lower()
            if low in _DANGEROUS_ATTRS:
                del el.attrib[name]
            elif low in _URL_ATTRS and _DANGEROUS_SCHEME_RE.match(el.attrib[name] or ""):
                del el.attrib[name]
    out = lxml_html.tostring(frag, method="html", encoding="unicode")
    if out.startswith("<div>") and out.rstrip().endswith("</div>"):
        out = out[len("<div>"):-len("</div>")]
    return out


def _strip_edit_stamps(frag) -> None:
    """删除 PukiWiki 行署名编辑戳（--[编辑者]YYYY-MM-DD(周X)HH:MM:SS）。

    这是 wiki 元数据，正文不应显示，且会污染译文（LLM 易把「角色名+编辑戳」整行
    当成句子翻译，导致角色名被错译成「已经删掉了——--[...]」之类）。解析期剥离。
    """
    for el in frag.iter():
        if not isinstance(el.tag, str):
            continue
        if el.text:
            new = _EDIT_STAMP_RE.sub("", el.text)
            if new != el.text:
                el.text = new
        if el.tail:
            new = _EDIT_STAMP_RE.sub("", el.tail)
            if new != el.tail:
                el.tail = new


def _strip_nav_links(frag) -> None:
    """删除 wiki 的导航/工具超链接，保留交叉引用链接与内部结构。

    - jumpmenu：回到顶部导航箭头
    - anchor_super：章节编辑锚点（† / 铅笔）
    - internal-link：**保留**（站内交叉引用，如「参考リンク：寝室シーンの開き方」
      指向 faq）。全站扫描确认所有 internal-link 目标均在 registry 内（无死链），
      直接保留 <a> + href + title 即可恢复正文引用超链接；文本仍由 i18n 翻译。
    """
    for el in frag.xpath(".//div[contains(concat(' ', normalize-space(@class), ' '), ' jumpmenu ')]"):
        el.drop_tree()
    for el in frag.xpath(".//a[contains(concat(' ', normalize-space(@class), ' '), ' anchor_super ')]"):
        aid = el.get("id")
        parent = el.getparent()
        if parent is None:
            el.drop_tree()
            continue
        if aid:
            # 保留章节跳转锚点：PukiWiki 的 anchor_super(<a id="...">†</a>) 是正文里
            # #id 链接（如 #drop_list）的唯一真实目标；直接 drop 会让这些跳转失效。
            # 改为占位 <span id="..."> 落回原父元素内（保留锚点，去掉无意义 † 图标）。
            span = etree.Element("span", attrib={"id": aid})
            parent.insert(parent.index(el), span)
        el.drop_tree()


def _neutralize_char_links(frag) -> None:
    """正文内指向角色详情页的 <a href="characters/名.html"> 保留原样。

    角色详情页（/zh/characters/名.html，共 370+ 个）真实存在，站内链接可直接跳转，
    不会 404。保留 <a> 后：
      - i18n「句末【链接】」方案会把句中角色名提取到句末【角色名】（绑定该 href），
        统一全站超链接行为（左键业内跳转、中键新标签）；
      - 客户端 tagCharLinks 对「<a href=characters/名.html>」打 data-char，
        浮窗 hover / 点击固定窗照常生效；
      - 不再把正文角色名改写成 <span data-char>（即「注入替换」），避免译文被改写。
    内联头像（<img>）由 tagAvatars 另行打 data-char，与此无关。
    """
    # 保留 <a>，不做去链接化。此处留空函数以维持调用点稳定（历史去链接化逻辑已废弃）。
    return


def _neutralize_char_links_html(html: str) -> str:
    """HTML 字符串版去链接化：供 pre_sanitized（i18n）页面在 sync-site 落盘前补跑。
    幂等：若已无 a[href*=characters/] 则原样返回。"""
    try:
        tree = lxml_html.fragment_fromstring(html, create_parent="div")
    except Exception:
        return html
    _neutralize_char_links(tree)
    out = lxml_html.tostring(tree, encoding="unicode")
    if out.startswith("<div>") and out.endswith("</div>"):
        out = out[5:-6]
    return out


def _relink_toc(frag) -> None:
    """把 wiki 页内目录(.contents)的锚点链接重指向真实存在的标题 id。

    PukiWiki 的 TOC 项形如 `<a href="#y4f8fac5">标题</a>`，而该哈希来自标题内层
    被剥离的 anchor；真实标题元素为 `<hX id="content_1_0">`。按「链接文本 == 标题
    文本(去空白)」匹配，将 href 改写为 `#content_1_0`，使点击可正确跳转。
    """
    # 建立 去空白标题文本 -> 标题 id 映射（只取带 id 的标题，避免冲突覆盖）
    head_map: dict[str, str] = {}
    for h in frag.xpath(
        ".//*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6]"
    ):
        hid = h.get("id")
        if not hid:
            continue
        # 标题 text 可能含 anchor_super 残留符号（如 †），剥除非 CJK/字母数字符号再
        # 去空白，使其与 TOC 纯文本项（"概要"）匹配，否则 relink 失败、目录仍指向旧 hash。
        txt = re.sub(r"\s+", "", h.text_content() or "")
        txt = re.sub(r"[^\w\u3000-\u9fff\u3040-\u30ff]", "", txt)
        if txt:
            head_map.setdefault(txt, hid)
    if not head_map:
        return
    for block in frag.xpath(
        ".//div[contains(concat(' ', normalize-space(@class), ' '), ' contents ')]"
    ):
        for a in block.xpath(".//a[@href]"):
            href = a.get("href", "")
            if not href.startswith("#"):
                continue
            txt = re.sub(r"\s+", "", a.text_content() or "")
            target = head_map.get(txt)
            if target:
                a.set("href", "#" + target)


def _rel(from_slug: str, to_slug: str) -> str:
    from_dir = posixpath.dirname(from_slug)
    return posixpath.relpath(to_slug + ".html", from_dir or ".")


def _localize_routes(html: str, from_slug: str) -> str:
    def repl(m: re.Match) -> str:
        target = m.group(1)
        anchor = m.group(3) or ""
        return f'href="{_rel(from_slug, target)}{anchor}"'

    return re.sub(r'href="__ROUTE__/([^"#]+?)(\.html)(#[^"]*)?"', repl, html)


# ------------------------------------------------- 站内锚点纠偏 / 脚注重建 ----
# 原站 PukiWiki 里存在两类历史遗留：
#   1) 页内链接直接写 `#hash`，但目标 hash 实际在另一个页面（如 raid-recommended
#      的「こちら」指向 raid-formations 的 #v65b6282）；
#   2) 页码/章节改名后残留的旧 hash（如 FAQ 的 #x194a186）。
# 这里在渲染落盘前统一做一次确定性纠偏：先匹配目标页标题文本，再在
# 「全站 parsed/ja 页面 id 索引」里找唯一归属页并改写成跨页链接。
# 纠偏后仍无法落地的内链由 tools/check_anchors.py 兜底报错，避免后续更新再退化。
_ANCHOR_INDEX_CACHE: "dict[str, set[str]] | None" = None
_ANCHOR_PAGE_IDS_CACHE: "dict[str, set[str]]" = {}
_ANCHOR_HEADINGS_CACHE: "dict[str, list[tuple[str, str]]]" = {}
_ANCHOR_FIX_CACHE: "dict[str, dict[str, str]]" = {}
_ANCHOR_UNRESOLVED: "list[str]" = []
_FOOTNOTES_RAW_CACHE: "dict[str, list[dict]]" = {}
_FOOTNOTES_ZH_CACHE: "dict[str, str] | None" = None
_FOOTNOTE_ID_RE = re.compile(r"^notefoot_(\d+)$")
_FOOTNOTE_NAME_MAP: "tuple[tuple[int, int], dict[str, str]] | None" = None


def _slug_name_map() -> "dict[str, str]":
    """slug → 页名（按 pages.yaml 的 mtime/size 缓存，别每个 slug 重读一遍 YAML）。"""
    global _FOOTNOTE_NAME_MAP
    try:
        st = config.REGISTRY_FILE.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _FOOTNOTE_NAME_MAP is None or _FOOTNOTE_NAME_MAP[0] != stamp:
        _FOOTNOTE_NAME_MAP = (stamp, {e["slug"]: e["name"] for e in load_registry()})
    return _FOOTNOTE_NAME_MAP[1]


def _norm_anchor_text(text: str) -> str:
    txt = re.sub(r"\s+", "", text or "").replace("†", "")
    return re.sub(r"[^\w\u3000-\u9fff\u3040-\u30ff]", "", txt)


def _anchor_page_ids(slug: str) -> set[str]:
    cached = _ANCHOR_PAGE_IDS_CACHE.get(slug)
    if cached is not None:
        return cached
    path = config.PARSED_JA_DIR / f"{slug}.html"
    ids: set[str] = set()
    if path.exists():
        try:
            ids = set(re.findall(r'\bid="([^"]+)"', path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            ids = set()
    _ANCHOR_PAGE_IDS_CACHE[slug] = ids
    return ids


def _anchor_index() -> dict[str, set[str]]:
    global _ANCHOR_INDEX_CACHE
    if _ANCHOR_INDEX_CACHE is not None:
        return _ANCHOR_INDEX_CACHE
    idx: dict[str, set[str]] = {}
    for e in load_registry():
        slug = e["slug"]
        for aid in _anchor_page_ids(slug):
            idx.setdefault(aid, set()).add(slug)
    _ANCHOR_INDEX_CACHE = idx
    return idx


def _anchor_headings(slug: str) -> list[tuple[str, str]]:
    cached = _ANCHOR_HEADINGS_CACHE.get(slug)
    if cached is not None:
        return cached
    out: list[tuple[str, str]] = []
    path = config.PARSED_JA_DIR / f"{slug}.html"
    if path.exists():
        try:
            soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "lxml")
            for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
                hid = h.get("id")
                if not hid:
                    continue
                txt = _norm_anchor_text(h.get_text(" ", strip=True))
                if txt:
                    out.append((txt, hid))
        except Exception:  # noqa: BLE001
            out = []
    _ANCHOR_HEADINGS_CACHE[slug] = out
    return out


def _match_heading(text: str, slug: str) -> str | None:
    norm = _norm_anchor_text(text)
    if not norm:
        return None
    heads = _anchor_headings(slug)
    exact = [hid for t, hid in heads if t == norm]
    if exact:
        return exact[0]
    # 旧链接文字常带「時は？」等尾巴、或只写了标题前半截；按包含/共同前缀兜底。
    # 命中多个标题时优先最短标题（如「参加報酬」→「討伐参加報酬」优先于
    # 「アイテム各種（討伐参加報酬）」），仍相同则视为歧义不改。
    scored: list[tuple[int, str]] = []
    for t, hid in heads:
        if not t or any(h == hid for _, h in scored):
            continue
        if (norm in t or t in norm) and min(len(t), len(norm)) >= 3:
            scored.append((len(t), hid))
            continue
        n = 0
        for a, b in zip(norm, t):
            if a != b:
                break
            n += 1
        if n >= 4:
            scored.append((len(t) + 100, hid))
    if not scored:
        return None
    scored.sort()
    best_len, best_hid = scored[0]
    # 同分多候选则放弃，避免误跳
    ties = [hid for ln, hid in scored if ln == best_len]
    return best_hid if len(set(ties)) == 1 else None


_PAGE_TITLE_SLUG_CACHE: "dict[str, str] | None" = None


def _page_slug_by_title(text: str) -> str | None:
    """链接文字恰好等于某个已镜像页面的页名时，转成该页链接（如 覚醒強化）。"""
    global _PAGE_TITLE_SLUG_CACHE
    if _PAGE_TITLE_SLUG_CACHE is None:
        m: dict[str, str] = {}
        for e in load_registry():
            key = _norm_anchor_text(e.get("name", ""))
            if key:
                m.setdefault(key, e["slug"])
        _PAGE_TITLE_SLUG_CACHE = m
    return _PAGE_TITLE_SLUG_CACHE.get(_norm_anchor_text(text))


def _split_local_href(href: str, from_slug: str) -> tuple[str | None, str] | None:
    """把本地 href 拆成 (目标 slug | None=同页, 锚点)。非本地页链接返回 None。"""
    if not href or href.startswith(("http://", "https://", "//", "mailto:", "tel:", "javascript:", "data:")):
        return None
    if "#" not in href:
        return None
    path, anchor = href.split("#", 1)
    anchor = unquote(anchor)
    if not path:
        return None, anchor
    path = unquote(path)
    root_rel = False
    if path.startswith("__ROUTE__/"):
        path = path[len("__ROUTE__/"):]
        root_rel = True
    m = re.match(r"^/(?:escah/)?(?:zh|ja)/(.*)$", path)
    if m:
        path = m.group(1)
        root_rel = True
    elif path.startswith("/"):
        return None
    if path.endswith(".html"):
        path = path[:-5]
    elif "." in posixpath.basename(path) and not path.endswith("/"):
        return None
    base = "" if root_rel else posixpath.dirname(from_slug)
    target = posixpath.normpath(posixpath.join(base, path))
    if target == from_slug:
        return None, anchor
    return target, anchor


def _rel_href(from_slug: str, target_slug: str, anchor: str) -> str:
    rel = _rel(from_slug, target_slug)
    if any(ord(c) > 127 for c in rel):
        rel = quote(rel, safe="/")
    return f"{rel}#{anchor}" if anchor else rel


def _ja_source_html(slug: str) -> str:
    if i18n.has_i18n(slug):
        return i18n.render_locale(slug, "ja")
    path = config.PARSED_JA_DIR / f"{slug}.html"
    if not path.exists():
        return ""
    return _localize_routes(path.read_text(encoding="utf-8", errors="replace"), slug)


def _compute_anchor_fixes_from_html(from_slug: str, html: str) -> dict[str, str]:
    """对指定来源 HTML 计算站内锚点纠偏表 {旧 href: 新 href}。

    既用于 sync-site 的渲染兜底，也用于 i18n build 时把原站遗留链接一次性
    固化进模板/JSON，避免每轮构建对同一批老页反复纠偏。
    """
    if not html:
        return {}
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001
        return {}
    own_ids = {t.get("id") for t in soup.find_all(id=True)}
    fixes: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        if "#" not in href:
            continue
        split = _split_local_href(href, from_slug)
        if split is None:
            continue
        target, anchor = split
        if not anchor:
            if href.endswith("#"):
                fixes[href] = _rel_href(from_slug, target, "") if target is not None else href[:-1]
            continue
        if anchor.startswith(("notefoot_", "notetext_")):
            continue
        # 原站每节末尾的「↑」跳转菜单（#navigator）会被 sanitize 阶段剥掉，
        # 不参与 i18n 源链接纠偏，避免无意义的 warning 和错误改写。
        if anchor == "navigator":
            continue
        target_ids = own_ids if target is None else _anchor_page_ids(target)
        if anchor in target_ids:
            continue
        text = a.get_text(" ", strip=True)
        # 1) 先用链接文字去目标页标题里找真实 id（修 TOC / 章节改名遗留 hash）
        hid = _match_heading(text, from_slug if target is None else target)
        if hid:
            fixes[href] = (f"#{hid}" if target is None else _rel_href(from_slug, target, hid))
            continue
        # 2) 链接文字就是另一个已镜像页的页名（如 #v89f55cf「覚醒強化」→ awakening）
        title_slug = _page_slug_by_title(text)
        if title_slug and title_slug != (from_slug if target is None else target):
            fixes[href] = _rel_href(from_slug, title_slug, "")
            continue
        # 3) 再看这个 hash 在全站是否只归属另一个页面（如 #v65b6282 → raid-formations）
        pool = [s for s in _anchor_index().get(anchor, set()) if s != (from_slug if target is None else target)]
        if len(pool) == 1:
            fixes[href] = _rel_href(from_slug, pool[0], anchor)
            continue
        if len(pool) > 1:
            matched = [(s, _match_heading(text, s)) for s in pool]
            matched = [(s, h) for s, h in matched if h]
            if len(matched) == 1:
                fixes[href] = _rel_href(from_slug, matched[0][0], matched[0][1] or anchor)
                continue
        # 4) 原站已失效的旧 hash：退化为目标页链接（至少能打开相关页面，避免死锚）
        fallback_slug = target if target is not None else from_slug
        if fallback_slug:
            fixes[href] = _rel_href(from_slug, fallback_slug, "")
            log.warning("[锚点] %s %s (%s) 原站已无此锚点，回退到页首", from_slug, href, text[:20])
            continue
        _ANCHOR_UNRESOLVED.append(f"{from_slug}: {href} ({text[:30]})")
    if fixes:
        log.info("[锚点] %s 纠正 %d 个链接", from_slug, len(fixes))
    return fixes


def _compute_anchor_fixes(from_slug: str) -> dict[str, str]:
    return _compute_anchor_fixes_from_html(from_slug, _ja_source_html(from_slug))


def normalize_source_anchor_hrefs(from_slug: str, source_html: str,
                                   target_html: str | None = None) -> str:
    """在 i18n build 之前把原站遗留的失效锚点改写为最终目标并写回源模板。

    source_html 用原始 parsed/ja 页面计算旧 href → 新 href 映射（链接文字为
    日文，才能按标题文本匹配）；target_html 则是已经过 sanitize/localize 的
    模板 HTML，只改其中真实保留下来的链接，不会碰到随后会被剥掉的导航链接。

    这些链接多为 PukiWiki 历史遗留（章节改名、旧 hash 落到别页、原站本身
    的死锚点）。只在 i18n build 时做一次、随 template/json 入库；sync-site
    的 _apply_anchor_fixes 仍保留为兜底，用于处理跨页目标改名等运行时情况。
    """
    fixes = _compute_anchor_fixes_from_html(from_slug, source_html)
    html = source_html if target_html is None else target_html
    if not fixes:
        return html
    by_key: dict[tuple[str | None, str], str] = {}
    for old, new in fixes.items():
        split = _split_local_href(old, from_slug)
        if split is not None:
            by_key[split] = new

    def repl(m: re.Match) -> str:
        href = m.group(1)
        if not href:
            return m.group(0)
        split = _split_local_href(href, from_slug)
        if split is not None and split in by_key:
            new = by_key[split]
            return 'href="%s"' % _html.escape(new, quote=True)
        return m.group(0)

    return re.sub(r'\bhref="([^"]*)"', repl, html)


def _anchor_fix_map(from_slug: str) -> dict[str, str]:
    if from_slug not in _ANCHOR_FIX_CACHE:
        _ANCHOR_FIX_CACHE[from_slug] = _compute_anchor_fixes(from_slug)
    return _ANCHOR_FIX_CACHE[from_slug]


def _fragment_needs_anchor_fix(html: str, from_slug: str) -> bool:
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    for m in re.finditer(r'\bhref="([^"]*)"', html):
        href = m.group(1)
        if href.endswith("#"):
            return True
        if "#" not in href:
            continue
        split = _split_local_href(href, from_slug)
        if split is None:
            continue
        target, anchor = split
        if not anchor:
            continue
        target_ids = ids if target is None else _anchor_page_ids(target)
        if anchor not in target_ids:
            return True
    return False


def _load_footnote_zh() -> dict[str, str]:
    global _FOOTNOTES_ZH_CACHE
    if _FOOTNOTES_ZH_CACHE is not None:
        return _FOOTNOTES_ZH_CACHE
    path = config.ROOT / "glossary" / "footnotes_zh.yaml"
    data: dict[str, str] = {}
    if path.exists():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if isinstance(raw, dict):
                data = {str(k).strip(): str(v).strip() for k, v in raw.items()}
        except Exception as e:  # noqa: BLE001
            log.warning("[脚注] glossary/footnotes_zh.yaml 读取失败：%s", e)
    _FOOTNOTES_ZH_CACHE = data
    return data


def _raw_footnotes(slug: str) -> list[dict]:
    if slug in _FOOTNOTES_RAW_CACHE:
        return _FOOTNOTES_RAW_CACHE[slug]
    items: list[dict] = []
    try:
        name = _slug_name_map().get(slug)
        if name:
            raw_path = config.RAW_DIR / page_filename(name)
            if raw_path.exists():
                text = raw_path.read_text(encoding="utf-8", errors="replace")
                # 788 个 raw 页里只有 155 个带脚注区；先做一次字符串判定直接跳过
                # 其余 80%，再用 lxml 原生解析（比 BeautifulSoup 快约 5 倍），
                # 避免每次 sync-site 为这条辅助逻辑白耗一两分钟。
                if 'id="note"' in text:
                    doc = lxml_html.fromstring(text)
                    notes = doc.xpath('//*[@id="note"]')
                    note = notes[0] if notes else None
                    if note is not None:
                        for a in note.xpath(".//a[@id]"):
                            aid = a.get("id", "")
                            if not _FOOTNOTE_ID_RE.match(aid):
                                continue
                            sp = None
                            for sib in a.itersiblings():
                                if sib.tag == "span":
                                    sp = sib
                                    break
                            text_ = " ".join(" ".join(sp.itertext()).split()) if sp is not None else ""
                            if not text_:
                                continue
                            items.append({
                                "id": aid,
                                "href": a.get("href", ""),
                                "marker": " ".join(" ".join(a.itertext()).split()),
                                "ja": text_,
                            })
    except Exception as e:  # noqa: BLE001
        log.warning("[脚注] %s 原始脚注读取失败：%s", slug, e)
    _FOOTNOTES_RAW_CACHE[slug] = items
    return items


def _inject_footnotes(html: str, from_slug: str, locale: str) -> str:
    """把原站 #body 之外的脚注区补回正文尾部，恢复 #notefoot_N / #notetext_N 跳转。"""
    if 'id="note"' in html or "escah-notes" in html:
        return html
    items = _raw_footnotes(from_slug)
    if not items:
        return html
    zh_map = _load_footnote_zh() if locale == "zh" else {}
    parts = ['<div class="escah-notes" id="note"><hr class="note_hr" />']
    for it in items:
        text = zh_map.get(it["ja"], "") if locale == "zh" else it["ja"]
        missing_attr = ""
        if locale == "zh" and not text:
            log.warning("[脚注] %s %s 缺少中文翻译：%s", from_slug, it["id"], it["ja"][:40])
            text = it["ja"]
            missing_attr = ' data-zh-missing="1"'
        href = it["href"] if it["href"].startswith("#") else f"#{it['id']}".replace("notefoot_", "notetext_")
        parts.append(
            f'<a class="note_super" id="{_html.escape(it["id"], quote=True)}" href="{_html.escape(href, quote=True)}">'
            f'{_html.escape(it["marker"])}</a>'
            f'<span class="small"{missing_attr}>{_html.escape(text)}</span><br />'
        )
    parts.append("</div>")
    return html + "".join(parts)


def _apply_anchor_fixes(html: str, from_slug: str, locale: str) -> str:
    html = _inject_footnotes(html, from_slug, locale)
    if not _fragment_needs_anchor_fix(html, from_slug):
        return html
    fixes = _anchor_fix_map(from_slug)
    if not fixes:
        return html
    # 日文源页的 href 多是相对路径；zh 渲染后会带 /escah/zh/ 前缀。
    # 统一按 (目标 slug, 锚点) 做键，避免同一修复在 zh 侧匹配不到。
    by_key: dict[tuple[str | None, str], str] = {}
    for old, new in fixes.items():
        split = _split_local_href(old, from_slug)
        if split is not None:
            by_key[split] = new

    def repl(m: re.Match) -> str:
        href = m.group(1)
        if not href:
            return m.group(0)
        split = _split_local_href(href, from_slug)
        if split is not None and split in by_key:
            return f'href="{by_key[split]}"'
        if href.endswith("#"):
            return f'href="{href[:-1]}"'
        return m.group(0)

    return re.sub(r'\bhref="([^"]*)"', repl, html)


# ------------------------------------------------- 上游表页外链 → 站内小节 ----
# 背景（2026-11-26，用户实测 limit-break）：正文把上游「テーブル/レイドおすすめ
# ヒーラー」这类表格页写成外链，可同样的表格本站早已镜像（raid-recommended 的
# 「おすすめヒーラー」小节），读者却被送出去、脱离中文语境。
# 这里按 glossary/link_aliases.yaml 的映射，在渲染落 frag 前把 href 改成站内
# 锚点（目标页 slug + 小节标题反查出的 id）。映射缺失、或目标页标题改名
# 导致查不到 id 时，一律保留原外链 —— 宁可跳上游，也不生成死锚点。
_LINK_ALIAS_FILE = config.ROOT / "glossary" / "link_aliases.yaml"
_LINK_ALIASES: "dict[str, dict] | None" = None
_HEADING_MAP_CACHE: "dict[str, dict[str, str]]" = {}
_HEADING_RE = re.compile(r"<h([1-6])\b([^>]*)>(.*?)</h\1>", re.S)
_HEADING_ID_RE = re.compile(r'\bid="([^"]+)"')
_ALIAS_A_RE = re.compile(
    r'<a\b[^>]*\bhref="(https://escalationheroines\.wikiru\.jp/\?[^"]*)"[^>]*>', re.I
)


def _plain_heading(text: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", text)).replace("†", "")


def _load_link_aliases() -> "dict[str, dict]":
    global _LINK_ALIASES
    if _LINK_ALIASES is not None:
        return _LINK_ALIASES
    _LINK_ALIASES = {}
    if not _LINK_ALIAS_FILE.exists():
        return _LINK_ALIASES
    try:
        raw = yaml.safe_load(_LINK_ALIAS_FILE.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001 - 配置坏了不应阻塞出站
        log.warning("[表页别名] glossary/link_aliases.yaml 读取失败：%s", e)
        return _LINK_ALIASES
    for item in raw.get("aliases") or []:
        page = (item.get("page") or "").strip()
        slug = (item.get("slug") or "").strip()
        if not page or not slug:
            continue
        _LINK_ALIASES[page] = {"slug": slug, "heading": (item.get("heading") or "").strip()}
    return _LINK_ALIASES


def _heading_ids(slug: str) -> "dict[str, str]":
    """目标页「去标签标题文本 → id」；id 由解析期生成，渲染后原样保留。"""
    if slug in _HEADING_MAP_CACHE:
        return _HEADING_MAP_CACHE[slug]
    out: "dict[str, str]" = {}
    path = config.PARSED_JA_DIR / f"{slug}.html"
    if path.exists():
        text = path.read_text(encoding="utf-8", errors="replace")
        for m in _HEADING_RE.finditer(text):
            hid = _HEADING_ID_RE.search(m.group(2) or "")
            if hid:
                key = _plain_heading(m.group(3))
                if key and key not in out:
                    out[key] = hid.group(1)
    _HEADING_MAP_CACHE[slug] = out
    return out


def _auto_link_targets() -> "dict[str, list[tuple[str, str]]]":
    """{来源页名: [(宿主页 slug, 锚点 id), …]}（table_sync 现算 + 进程内缓存）。"""
    from . import table_sync

    try:
        return table_sync.link_targets()
    except Exception as e:  # noqa: BLE001 自动映射坏了不该阻塞出站
        log.warning("[表页链接] 自动落点计算失败：%s", e)
        return {}


_PAGE_SLUG_BY_NAME: "dict[str, str] | None" = None


def _page_slug_by_name() -> "dict[str, str]":
    """日文页名 → 镜像页 slug（registry 全量，按需缓存）。"""
    global _PAGE_SLUG_BY_NAME
    if _PAGE_SLUG_BY_NAME is None:
        _PAGE_SLUG_BY_NAME = {
            e["name"]: e["slug"]
            for e in load_registry()
            if e.get("name") and e.get("slug")
        }
    return _PAGE_SLUG_BY_NAME


def _rewrite_alias_links(html: str, locale: str, from_slug: str = "") -> str:
    """把指向原站的来源页外链改成本站对应页面的锚点。

    三类落点：
      ① 手写 `glossary/link_aliases.yaml`（可指定任意目标页/小节，优先）；
      ② 自动 `table_sync.link_targets()`：表已镜像进某个宿主页 → 该表所在小节。
         **本页优先**（留在当前页），否则取 provider（内容权威）；
      ③ registry 中已镜像的普通页面（活动页 / 角色页 / 其他）：直接指向镜像页。
    任一路径找不到可靠落点时保持原站外链，不生成死链。
    """
    if not html or "wikiru.jp/?" not in html:
        return html
    aliases = _load_link_aliases()
    auto = _auto_link_targets()
    page_slugs = _page_slug_by_name()
    if not aliases and not auto and not page_slugs:
        return html

    def repl(m: "re.Match") -> str:
        tag = m.group(0)
        href = m.group(1).replace("&amp;", "&")
        rest = href.split("?", 1)[1] if "?" in href else ""
        page_part, sep, frag = rest.partition("#")
        name = unquote_plus(page_part)
        target_slug = ""
        anchor = ("#" + frag) if sep else ""
        conf = aliases.get(name)
        if conf:
            target_slug = conf["slug"]
            anchor = ""
            heading = conf.get("heading") or ""
            if heading:
                hid = _heading_ids(target_slug).get(_plain_heading(heading))
                if not hid:  # 目标页小节改名/被删 → 保守保留外链
                    return tag
                anchor = "#" + hid
        else:
            cands = auto.get(name) or []
            if cands:
                pick = next((c for c in cands if c[0] == from_slug), cands[0])
                target_slug, hid = pick
                anchor = ("#" + hid) if hid else ""
            else:
                # 活动页等已登记镜像页：原站链接 → 本站对应语言页面（保留 #锚点）。
                target_slug = page_slugs.get(name, "")
                if not target_slug:
                    return tag
        if not target_slug:
            return tag
        target = (
            config.SITE_BASE
            + ("zh/" if locale == "zh" else "ja/")
            + quote(target_slug)
            + ".html"
            + anchor
        )
        tag = re.sub(r'(?<=\s)href="[^"]*"', f'href="{target}"', tag, count=1)
        tag = re.sub(r'\s+target="[^"]*"', "", tag)
        tag = re.sub(r'\s+rel="[^"]*"', "", tag)
        return re.sub(r"\bsource-link\b", "internal-link", tag)

    return _ALIAS_A_RE.sub(repl, html)


def _source_mtime(name: str) -> str:
    raw_path = config.RAW_DIR / page_filename(name)
    if not raw_path.exists():
        return ""
    text = raw_path.read_text(encoding="utf-8", errors="replace")
    m = _MTIME_RE.search(text)
    return m.group(1).strip() if m else ""


def _read_fragment(slug: str, locale: str, name: str) -> tuple[str, bool, bool]:
    """读取片段：data/parsed/zh → data/parsed/ja。返回 (html, translated, reviewed)。"""
    if locale == "zh":
        zh_path = config.DATA_DIR / "parsed" / "zh" / f"{slug}.html"
        if zh_path.exists():
            # 注意：角色页「本名/CV/插画」的值保留日文，已在 i18n.render_locale
            # 内部处理（retain.py 唯一规则源），这里不再做二次回滚。
            return zh_path.read_text(encoding="utf-8"), True, False
    ja_path = config.PARSED_JA_DIR / f"{slug}.html"
    if ja_path.exists():
        return ja_path.read_text(encoding="utf-8"), locale == "ja", False
    return "", False, False


# ---- 站点词汇表（日→中）：仅作用于 zh 站点；角色名按约定保留日文 ----
_GLOSSARY: dict | None = None


def _load_glossary() -> dict:
    """读取根目录 glossary/terms.yaml（AI 维护的日→中词汇表）。

    仅含站点 UI 文案（页面标题、侧栏链接文字、角色悬浮窗分段标题），
    不含页面正文（正文由用户手工翻译工作流处理）。
    """
    global _GLOSSARY
    if _GLOSSARY is not None:
        return _GLOSSARY
    data: dict = {}
    path = config.GLOSSARY_FILE
    if path.exists():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            log.warning("词汇表读取失败，zh 站点将回退为日文原文：%s", exc)
            data = {}
    else:
        log.info("未找到词汇表 %s，zh 站点将保留日文标题", path)
    _GLOSSARY = data
    return data


def _page_title_ja2zh(name: str, locale: str) -> str:
    """zh 站点把 WIKI 日文页名翻译成中文；ja 或词表缺条目则保留日文原文。

    页名数据（terms.yaml:page_titles + page_titles_missing.yaml + 主线关卡规则）
    的唯一来源是 pagetitles.py，与站内链接显示名共用，避免两处各兜一次底后不一致。
    """
    if locale != "zh":
        return name
    return pagetitles.title_for(name) or name


def _write_md(path, title: str, fragment: str, from_slug: str, source_url: str, source_updated: str, synced: str, reviewed: bool, translated: bool, locale: str, pre_sanitized: bool = False, no_prevnext: bool = False) -> None:
    # 原始 HTML 片段以 JSON 形式单独落盘，生成时用 import 导入并由 MirrorContent
    # 以 v-html 在 SSR/客户端渲染。选用 JSON 而非 ?raw：VitePress 的 SSR 构建
    # 不会转换 ?raw 导入（导致预渲染内容为空），但会可靠转换 JSON 导入。
    # ⚠️ frag 必须按 locale 分文件（{slug}.ja.json / {slug}.zh.json）：ja 与 zh 的
    # .md 各自 import 自己的那份，否则后生成的 locale 会覆盖共享文件，导致日语页
    # 渲染出中文（或反之）。见 2026-07-25 修复。
    site_root = config.ROOT / "site"
    frag_dir = site_root / ".vitepress" / "frag"
    frag_dir.mkdir(parents=True, exist_ok=True)
    frag_file = frag_dir / f"{from_slug}.{locale}.json"
    frag_file.parent.mkdir(parents=True, exist_ok=True)
    # key 化 i18n 页面（pre_sanitized=True）在 parse/i18n build 阶段已完成
    # 净化+路由改写，此处直接落盘，免去每次 sync-site 的 lxml 重处理。
    # 但角色链接去链接化需再补一次（i18n 模板可能早于该逻辑生成、或正文为
    # 角色详情页内部互链），故 pre_sanitized 也跑轻量的 _neutralize_char_links。
    if pre_sanitized:
        sanitized = _neutralize_char_links_html(fragment)
    else:
        sanitized = _sanitize_html(_localize_routes(fragment, from_slug))
    # 站内锚点纠偏 + 原站脚注补回（恢复跨页 hash 与 #notefoot_N 跳转）
    sanitized = _apply_anchor_fixes(sanitized, from_slug, locale)
    # 懒加载图兜底（2026-11-13）：原站 `<img class="lazyload" data-src="attach2/…png"
    # src="data:image/gif;base64,…">` 在旧产物里 src 仍是占位符 → 浏览器什么都不显示。
    # 这里在落 frag 前统一改写成 /img/<hash>.webp（幂等），历史 i18n 模板无需重跑 parse。
    sanitized = rewrite_lazy_images_html(sanitized)
    # 安全兜底（2026-11-26）：正文源自可公开编辑的第三方 WIKI，落 frag 前统一剥离
    # 可执行标签/协议。i18n 页（pre_sanitized）也要过一遍——它们在 i18n build 时
    # 只经 _sanitize_html（仅剥 on*），这里补白名单。幂等，干净页面无额外开销。
    sanitized = _strip_dangerous_html(sanitized)
    # 上游「テーブル/…」表页外链 → 站内已镜像页面小节（见 _rewrite_alias_links）
    sanitized = _rewrite_alias_links(sanitized, locale, from_slug)
    # 表头规范化统一在生成阶段完成（保留原站窄列意图、最多 3 行、补 title；
    # 角色列表四页额外按每行最多 2 字重排，进一步收窄列宽）
    sanitized = _normalize_table_headers_html(sanitized, from_slug in _HEADER_PAIR_SLUGS)
    frag_file.write_text(
        json.dumps({"html": sanitized}, ensure_ascii=False),
        encoding="utf-8",
    )
    rel = os.path.relpath(frag_file, path.parent).replace(os.sep, "/")
    path.parent.mkdir(parents=True, exist_ok=True)
    # 角色详情页禁用 VitePress 文档页脚 prev/next：其上一/下一篇是相邻角色，
    # 等价于「角色名跳转到角色页」——站点已有浮窗，无需此类跳转（也避免 ja 站
    # 生成 /escah/ja/characters/名.html 互链）。其他页保留上/下页导航。
    prevnext = "prev: false\nnext: false\n" if no_prevnext else ""
    body = MD_TEMPLATE.format(
        title=title.replace('"', "'"),
        html_title=_html_escape(title),
        source_url=source_url,
        source_updated=source_updated,
        synced=synced,
        reviewed=str(reviewed).lower(),
        translated=str(translated).lower(),
        rel=rel,
        prevnext=prevnext,
    )
    # 不再注入 search-index 隐藏块：搜索已禁用（config.ts 整段注释），该块此前每页
    # 冗余内嵌最长 ~258KB 的纯文本，既撑大 md 又让 VitePress 逐页 chunk 与 SSR 处理
    # 巨量无用 HTML，是构建慢/卡的主要加重因素。正文实际渲染仍走 <MirrorContent>。
    path.write_text(body, encoding="utf-8")




# 假名范围：用于判定文本是否仍含日文（需在中文标题后补原词）
_TERM_KANA_RE = re.compile(
    r"[\u3040-\u309F\u30A0-\u30FF\u31F0-\u31FF\uFF65-\uFF9F]"
)
_TAG_RE = re.compile(r"<[^>]+>")


def _has_kana(s: str) -> bool:
    return bool(_TERM_KANA_RE.search(s or ""))


def _augment_term_originals(zh_html: str, ja_html: str) -> str:
    """术语/俗语类页面：在 zh 的 <dt> 中文标题后补上原日文（中文（日文））。

    仅对含 <dl class="list1 list-indent1"> 的词条列表生效；按文档顺序把 zh 与 ja
    的同序 <dt> 配对，若 zh 标题尚未含日文则追加「（日文）」（包一层 .term-ja
    便于弱化样式），已含（如俗语集译者已手写日文）则跳过，保证幂等且不重复。
    """
    if (
        "list1 list-indent1" not in zh_html
        or "list1 list-indent1" not in ja_html
    ):
        return zh_html
    zh_dts = re.findall(r"<dt>(.*?)</dt>", zh_html, re.S)
    ja_dts = re.findall(r"<dt>(.*?)</dt>", ja_html, re.S)
    if len(zh_dts) != len(ja_dts) or not zh_dts:
        return zh_html
    ja_iter = iter(ja_dts)

    def repl(m: "re.Match") -> str:
        zh_txt = m.group(1)
        ja_txt = _TAG_RE.sub("", next(ja_iter, "")).strip()
        if ja_txt and not _has_kana(zh_txt) and _has_kana(ja_txt) and "（" not in zh_txt:
            return (
                f'<dt>{zh_txt}<span class="term-ja">（{ja_txt}）</span></dt>'
            )
        return m.group(0)

    return re.sub(r"<dt>(.*?)</dt>", repl, zh_html, flags=re.S)


# ---- 表头规范化（2026-12-18） -------------------------------------------------
# PukiWiki 表头常用 <br> 把长表头拆成多行以收窄列宽（如「快<br>速<br>扫<br>荡<br>券」），
# 也常用连续空 <br> 垫高表头。这里在生成 frag 时统一处理，避免前端临时猜：
#   · 丢弃空行段（去掉垫高的空 <br>）；
#   · 行段 ≤3 的原样保留（尊重原站断行/列宽意图）；
#   · 行段 >3 的均分合并为最多 3 行（6 个单字 → 快速 / 扫荡 / 券券），限制表头高度；
#   · 保留表头里的 <a>/<strong>/<span> 等行内元素，并补 title 属性显示完整表头。
# 幂等：已处理过的表头再次执行不会继续合并（≤3 段走原样分支）。
_HEADER_CJK_RE = re.compile(r"^[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef·・]$")
_HEADER_MAX_LINES = 3
_TH_RE = re.compile(r"(<th\b[^>]*>)(.*?)(</th>)", re.I | re.S)
_BR_RE = re.compile(r"<br\b[^>]*>", re.I)
_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")
_TH_STYLE_RE = re.compile(r'\sstyle\s*=\s*"([^"]*)"', re.I)
# 角色列表四个页面：表头强制每行最多 2 个汉字（窄列，减少表格总宽）
_HEADER_PAIR_SLUGS = {"characters", "list-ssr", "list-sr", "list-r"}


def _norm_th_segment_html(frag: str) -> str:
    parts = _TAG_SPLIT_RE.split(frag)
    out = []
    for part in parts:
        if not part:
            continue
        if part.startswith("<"):
            out.append(part)
        else:
            out.append(re.sub(r"[\s\u3000]+", " ", part))
    return "".join(out).strip()


def _th_segment_text(frag: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(_TAG_RE.sub("", frag))).strip()


def _join_header_text(segs: list[str]) -> str:
    out = ""
    for seg in segs:
        if out and seg:
            a, b = out[-1], seg[0]
            if not (_HEADER_CJK_RE.match(a) and _HEADER_CJK_RE.match(b)):
                out += " "
        out += seg
    return out


def _header_text_em(text: str) -> float:
    """按字符估算表头文本宽度（单位 em）：CJK/全角 1em，西文数字约 0.55em。"""
    w = 0.0
    for ch in text:
        if ch.isspace():
            w += 0.3
        elif ord(ch) >= 0x2E80:
            w += 1.0
        else:
            w += 0.55
    return w


def _th_add_attr(open_tag: str, name: str, value: str) -> str:
    if re.search(rf"\s{name}\s*=", open_tag, re.I):
        return open_tag
    return open_tag[:-1] + f' {name}="{_html.escape(value, quote=True)}">'


def _th_add_style(open_tag: str, extra: str) -> str:
    m = _TH_STYLE_RE.search(open_tag)
    if m:
        old = m.group(1).strip().rstrip(";")
        merged = f"{old}; {extra}" if old else extra
        return open_tag[:m.start()] + f' style="{merged}"' + open_tag[m.end():]
    return open_tag[:-1] + f' style="{extra}">'


def _th_add_class(open_tag: str, cls: str) -> str:
    m = re.search(r'\sclass\s*=\s*"([^"]*)"', open_tag, re.I)
    if m:
        val = m.group(1).strip()
        if cls not in val.split():
            val = f"{val} {cls}".strip()
        return open_tag[:m.start()] + f' class="{val}"' + open_tag[m.end():]
    return open_tag[:-1] + f' class="{cls}">'


def _normalize_th_html(m: re.Match, wrap_two: bool = False) -> str:
    open_tag, inner, close_tag = m.group(1), m.group(2), m.group(3)
    if re.search(r"<(?:img|table|input|button)\b", inner, re.I):
        return m.group(0)
    # 四个角色列表页：纯文本表头按每 2 个字一行重排（保留标题全文）
    pair_plain = wrap_two and not re.search(r"<(?!br\b)[a-zA-Z]", inner, re.I)
    if pair_plain:
        label = _th_segment_text(inner)
        if not label:
            return open_tag + inner + close_tag
        chars = list(label.replace(" ", ""))
        lines = ["".join(chars[i:i + 2]) for i in range(0, len(chars), 2)]
        new_inner = "<br>".join(_html.escape(x, quote=False) for x in lines)
        open_tag = _th_add_class(open_tag, "escah-th-pair")
        line_based = True
        line_texts = lines
    elif bool(_BR_RE.search(inner)):
        has_br = True
        line_based = True
        raw_segs = _BR_RE.split(inner)
        segs: list[tuple[str, str]] = []
        for raw in raw_segs:
            html_seg = _norm_th_segment_html(raw)
            text = _th_segment_text(html_seg)
            if text:
                segs.append((html_seg, text))
        if not segs:
            return m.group(0)
        n = len(segs)
        if n <= _HEADER_MAX_LINES:
            groups = [[seg] for seg in segs]
        else:
            # 超过 3 段时合并为 3 行：按估算视觉宽度尝试所有相邻切分，选「最宽一行最窄」的方案。
            # 例：快/速/扫/荡/券 → 快速 / 扫荡 / 券；攻击力/（魔力）/行动速度/必杀充能
            # → 攻击力（魔力）/ 行动速度 / 必杀充能（合并相邻的短段，避免某行过长）。
            weights = [_header_text_em(text) for _, text in segs]
            prefix = [0.0]
            for w in weights:
                prefix.append(prefix[-1] + w)
            best: tuple[float, int, int] | None = None
            for a in range(1, n - 1):
                for b in range(a + 1, n):
                    m = max(prefix[a], prefix[b] - prefix[a], prefix[n] - prefix[b])
                    if best is None or m < best[0]:
                        best = (m, a, b)
            assert best is not None
            _, a, b = best
            groups = [segs[:a], segs[a:b], segs[b:]]
        lines_html: list[str] = []
        for group in groups:
            line = ""
            prev_text = ""
            for html_seg, text in group:
                if prev_text and not (
                    _HEADER_CJK_RE.match(prev_text[-1]) and _HEADER_CJK_RE.match(text[0])
                ):
                    line += " "
                line += html_seg
                prev_text = text
            lines_html.append(line)
        new_inner = "<br>".join(lines_html)
        raw_texts = [text for _, text in segs]
        # 单字竖排（快/速/…）合并时不留空格；已有语义词段之间用空格分隔，便于 title 阅读
        if all(len(t) <= 1 for t in raw_texts):
            label = "".join(raw_texts)
        else:
            label = " ".join(raw_texts)
        line_texts = [_th_segment_text(x) for x in lines_html]
    else:
        new_inner = inner
        label = _th_segment_text(inner)
        line_texts = [label]
        line_based = False

    if not label:
        return open_tag + new_inner + close_tag

    open_tag = _th_add_attr(open_tag, "title", label)

    # 防止窄列把表头挤成一字一行：
    #   · 无 <br> 的普通表头：按「最多 3 行」反推最小列宽（同时至少容纳 2 个字符/行），
    #     避免 wiki 内联 width:30px 之类的窄列让「部队补充数」变成每行 1 字；
    #   · 已有 <br> 分组表头（含角色列表的每行 2 字）：按最长一行的宽度给最小列宽。
    if line_based:
        em = max(1, int(max((_header_text_em(t) for t in line_texts), default=0) + 0.999))
    else:
        total_em = _header_text_em(label)
        plain_chars = len(re.sub(r"\s+", "", label))
        if plain_chars <= 1:
            em = 0
        else:
            em = max(2, int(total_em / _HEADER_MAX_LINES + 0.999))
    if em > 0:
        open_tag = _th_add_style(open_tag, f"min-width: calc({em}em + 20px)")
    return open_tag + new_inner + close_tag


def _normalize_table_headers_html(html_str: str, wrap_two: bool = False) -> str:
    if "<th" not in html_str.lower():
        return html_str
    return _TH_RE.sub(lambda m: _normalize_th_html(m, wrap_two), html_str)


def _official_help_tips_fragment(locale: str) -> str | None:
    """Tips 一览页直接引用官方帮助中心的 Tips 区块，避免两页内容不同步。"""
    src = i18n.render_locale("official-help", locale)
    if not src:
        return None
    m = re.search(r"<h2[^>]*>\s*(?:Tips一覧|Tips一览)\s*</h2>", src)
    if not m:
        return None
    nxt = re.search(r"<h2\b", src[m.end():])
    end = m.end() + nxt.start() if nxt else len(src)
    return src[m.start():end].strip()


def sync_site() -> None:
    config.ensure_dirs()
    # 渲染前先刷新角色名表：下面写 md 时 i18n 会加载专名表（进程内常驻），
    # 若此表过期，「渲染已用新名、角色浮窗 name_zh 仍是旧/空」就会长期不一致。
    # 内容没变化时不写盘，不影响 chara 的增量判断。
    if char_names.regenerate():
        i18n.reload_name_glossary()
    entries = load_registry()
    manifest = Manifest()
    now = manifest.data.get("last_update_run") or ""

    # ---- 1. 镜像页 .md（ja/zh）----
    written = 0
    for e in entries:
        name, slug = e["name"], e["slug"]
        route_slug = slug
        synced = (manifest.page(name) or {}).get("fetched_at", "")[:10]
        # 原网页链接优先级：registry(pages.yaml) 显式 url > manifest 抓取 url > SOURCE_BASE 兜底
        source_url = (
            e.get("url")
            or (manifest.page(name) or {}).get("url")
            or f"{config.SOURCE_BASE}?{name}"
        )
        source_updated = _source_mtime(name)
        use_i18n = i18n.has_i18n(slug)
        # 预取 ja 片段，供 zh 词条标题补原日文（术语/俗语页）配对使用
        ja_fragment = None
        if use_i18n:
            ja_fragment = i18n.render_locale(slug, "ja")
        else:
            ja_fragment, _, _ = _read_fragment(slug, "ja", name)
        for locale, site_dir in (("ja", config.SITE_JA_DIR), ("zh", config.SITE_ZH_DIR)):
            if use_i18n:
                # key 化 i18n：模板 {{keyN}} → 语言文本（查表，零正则），已预净化
                if slug == "tips":
                    fragment = _official_help_tips_fragment(locale)
                else:
                    fragment = i18n.render_locale(slug, locale)
                translated = locale == "zh" and i18n.zh_ratio("official-help" if slug == "tips" else slug) > 0
                reviewed = False
            else:
                fragment, translated, reviewed = _read_fragment(slug, locale, name)
            if not fragment:
                continue
            # 角色详情页「本名/CV/插画」的值保留日文：已由 i18n.render_locale
            # 在渲染期处理（规则唯一来源 pipeline/escah_pipeline/retain.py），
            # 此处不再做「渲染完再按行回滚」的二次加工。
            # 术语/俗语类页面：zh 标题补原日文（ja 片段配对，已含则跳过）
            if locale == "zh" and ja_fragment and "list1 list-indent1" in fragment:
                fragment = _augment_term_originals(fragment, ja_fragment)
            md_path = site_dir / f"{route_slug}.md"
            _write_md(md_path, _page_title_ja2zh(name, locale), fragment, route_slug, source_url, source_updated, synced, reviewed, translated, locale, pre_sanitized=use_i18n, no_prevnext=(e.get("category") == "character-detail"))
            written += 1

    # ---- 2. 特殊页：首页 / 更新记录 ----
    special = {
        "updates": "<UpdateRecord />",
        "char-hon": "<CharHonTable />",
        "char-hon-map": "<CharHonMindmap />",
    }
    special_titles = {
        "updates": {"ja": "更新履歴", "zh": "更新记录"},
        # 只做中文版：日文站同名页（语言切换落点）同样渲染中文标题与中文表格
        "char-hon": {"ja": "角色本名分类一览", "zh": "角色本名分类一览"},
        "char-hon-map": {"ja": "角色本名分类思维导图", "zh": "角色本名分类思维导图"},
    }
    for slug_key, component in special.items():
        for locale, site_dir in (("ja", config.SITE_JA_DIR), ("zh", config.SITE_ZH_DIR)):
            title = special_titles[slug_key][locale]
            if slug_key == "char-hon-map":
                # 思维导图用全宽 page 布局，标题与工具栏由组件自绘（不进左侧栏）
                body = (
                    f'---\ntitle: "{title}"\nlayout: page\nsidebar: false\nnavbar: false\n---\n\n{component}\n'
                )
            else:
                body = (
                    f'---\ntitle: "{title}"\nlayout: doc\n---\n\n'
                    f'<h1 class="escah-page-h1">{_html_escape(title)}</h1>\n\n{component}\n'
                )
            (site_dir / f"{slug_key}.md").write_text(body, encoding="utf-8")

    # ---- 3. 首页门户 ----
    stats = _compute_stats(entries)
    for locale, site_dir in (("ja", config.SITE_JA_DIR), ("zh", config.SITE_ZH_DIR)):
        (site_dir / "index.md").write_text(_home_md(locale, stats), encoding="utf-8")

    # ---- 4. 数据 JSON ----
    public_data = config.SITE_PUBLIC_DIR / "data"
    public_data.mkdir(parents=True, exist_ok=True)
    # 同时写入 theme/.gen-data：构建期由 config.ts 的 transformPageData 读取，
    # 仅注入首页 / 更新记录页各自的 pageData（SSR 仍可直接渲染），不要改回在 theme
    # 组件里 import —— 那会把日更数据打进全站共用 theme JS，一页时间变化会让全站版本都变。
    gen_data = config.SITE_DIR / ".vitepress" / "theme" / ".gen-data"
    gen_data.mkdir(parents=True, exist_ok=True)

    def _dump(name: str, obj):
        text = json.dumps(obj, ensure_ascii=False)
        (public_data / name).write_text(text, encoding="utf-8")
        (gen_data / name).write_text(text, encoding="utf-8")

    char_out = public_data / "char"
    char_out.mkdir(exist_ok=True)
    # 浮窗骨架（sections / icon / name_zh / release_date）增量重提取：
    # 只在「源文件更新 / 字段缺失」时才真正重解析，保证每次构建拿到的都是新数据，
    # 不需要人工跑 `parse --force`。必须放在 char_fill_all 之前 —— 提取只做
    # glossary 精确匹配，译文由下一步的 i18n 回填补齐（顺序颠倒会丢译文）。
    try:
        from .chara import extract_all_characters

        extract_all_characters()
    except Exception as err:  # 提取失败不阻断构建，沿用既有 JSON
        log.warning("角色浮窗数据增量提取失败（沿用既有 JSON）：%s", err)
    # 浮窗 JSON 的 zh 必须由「角色自己页面的 i18n 词典」回填（节点级 keyN + 整句块
    # 回退 blkN），与详情页 render_locale 用同一数据源。否则 extract_all_characters
    # 只做了 glossary 精确匹配（无块级回退），浮窗会比详情页少译大量技能/效果文本。
    i18n.char_fill_all()
    copied = 0
    retain_leaks = 0
    for f in config.PARSED_CHAR_DIR.glob("*.json"):
        shutil.copy2(f, char_out / f.name)
        copied += 1
        # 就地自检（便宜）：保留行的「值」不该有 zh。有就说明抽取/回填又跑偏了，
        # 在构建日志里显眼报出来（完整验收见 tools/check_retain_ja.py）。
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 损坏文件交给后续流程处理
            continue
        for sec in (d.get("sections") or {}).values():
            for row in sec.get("rows", []):
                head = next((c.get("t", "") for c in row if c.get("h")), "")
                if is_retain_label(head):
                    retain_leaks += sum(
                        1 for c in row if not c.get("h") and c.get("zh")
                    )
    # 清掉 public/data/char 里已不再生成的旧 JSON（如支援者/NPC），避免残留文件继续被部署
    expected_char_files = {f.name for f in config.PARSED_CHAR_DIR.glob("*.json")}
    for old in char_out.glob("*.json"):
        if old.name not in expected_char_files:
            try:
                old.unlink()
            except OSError:
                pass
    if retain_leaks:
        log.warning(
            "保留日文规则自检：%d 个值格仍带中文（应保留日文原名），详见 tools/check_retain_ja.py",
            retain_leaks,
        )
    _dump("updates.json", _updates_data(entries, manifest))
    _dump("page-times.json", _page_times_data(entries, manifest))
    _dump("char-hon.json", _char_hon_data())
    # 首页「最新收录 SSR」：每次构建按 data/parsed/characters 的实装日重算，
    # 新角色同步进仓库后首页自动跟随，md 里只放组件占位、不写死名单。
    _dump("latest-ssr.json", _latest_ssr_data())
    # 首页「最新收录活动」：数据只认 イベント一覧 的「開催中イベント」区块（见 events.py），
    # 与 registry.discover Phase 5 同一判据 —— 登记与展示不会各自跑偏。
    _dump("latest-events.json", _latest_events_data(entries))
    # site-terms.json：前端浮窗的术语/规则数据源。retain_ja_rows 由 retain.py 生成，
    # 保证「值保留日文」的名单只有一份（后端改名单，前端自动跟随，不再各抄一份）。
    _gloss = _load_glossary()
    _dump("site-terms.json", {
        "char_sections": _gloss.get("char_sections", {}),
        "char_labels": _gloss.get("char_labels", {}),
        "retain_ja_rows": list(RETAIN_VALUE_LABELS),
    })

    # ---- 5. 图片同步 ----
    # 站点只部署 WebP（assets 下载时就转码，见 imgx）。这里全量覆盖拷贝，并**删掉**
    # public/img 里已不在源目录的陈旧文件 —— 否则从 png 迁到 webp 后，旧 png 会一直
    # 留在产物里一起部署（体积白占、还容易被误当成仍在使用的图）。
    img_out = config.SITE_PUBLIC_DIR / "img"
    img_out.mkdir(exist_ok=True)
    img_count = 0
    src_names = set()
    for f in config.ASSETS_IMG_DIR.iterdir():
        if f.is_file():
            shutil.copy2(f, img_out / f.name)
            src_names.add(f.name)
            img_count += 1
    # img_opt（派生变体：*.poster.webp 等）也必须一并部署 —— 正文/角色页里
    # <video poster="/escah/img/<stem>.<sha>.poster.webp"> 直接引用这些派生文件名，
    # 而它们不在 ASSETS_IMG_DIR 里，只拷主目录会让 352 张视频封面 404。
    opt_dir = config.DATA_DIR / "assets" / "img_opt"
    if opt_dir.is_dir():
        for f in opt_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, img_out / f.name)
                src_names.add(f.name)
                img_count += 1
    # 陈旧文件**移走而不是删除**：本机 IDE 注入的 safe-delete 守卫会拦「一次删除 >500 个
    # 文件」（连 Python 的 unlink 也在拦截范围内，实测 sync-site 会直接抛
    # SAFE_DELETE_BULK_CONFIRM_REQUIRED 中断），而 rename/move 不受限制。
    stale_dir = config.DATA_DIR / "assets" / "img_stale"
    stale = 0
    for old in img_out.iterdir():
        if old.is_file() and old.name not in src_names:
            stale_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old), str(stale_dir / old.name))
            stale += 1
    if stale:
        log.info("移走 site/public/img 陈旧文件 %d 个 → %s", stale, stale_dir)

    # ---- 6. 侧边栏 ----
    _write_sidebars(entries)

    # ---- 7. 根跳转页 ----
    # 注意：location 在 SSR 渲染时不可用，必须放到 onMounted 中仅客户端执行，
    # 否则 `vitepress build` 会因 ReferenceError: location is not defined 而失败。
    #
    # SEO：本页对搜索引擎而言是「空白 + JS 跳转」，故由 .vitepress/seo.ts 标记
    # noindex,follow 并把 canonical 指向 /zh/。但百度不执行 JS ⇒ 它在 / 上什么也
    # 看不到，也就发现不了 /zh/、/ja/ ⇒ 下面补一段 <noscript> 真内容（有 JS 时
    # 浏览器不渲染 noscript，用户看不到、不会闪烁）+ 两个语言入口链接，供其抓取发现。
    (config.SITE_DIR / "index.md").write_text(
        '---\n'
        'layout: page\n'
        '# 根页只是跳转壳（onMounted → ./zh/），不需要导航栏。\n'
        '# 另：VitePress 的语言切换器在根页会算错「对应页」链接 —— 根页被归到 ja locale，\n'
        "#     'index.md'.slice('/ja/'.length - 1) 得到 'ex.md' → /zh/ex.html（不存在的页面），\n"
        '#     构建产物里因此留下 2 处死链。关掉 navbar 后该菜单不再渲染。\n'
        'navbar: false\n'
        '---\n'
        '<noscript>\n'
        '<div class="home-hero">\n'
        '  <h1>超昂大戦エスカレーションヒロインズ 攻略 Wiki'
        '（超昂大战 中日双语镜像站）</h1>\n'
        '  <p>本站为原 WIKI（escalationheroines.wikiru.jp）的中日双语镜像，'
        '收录角色、必杀技、觉醒、装备、Raid、活动等攻略资料。</p>\n'
        '  <p><a href="./zh/">简体中文</a> ｜ <a href="./ja/">日本語</a></p>\n'
        '</div>\n'
        '</noscript>\n\n'
        '<script setup>\n'
        "import { onMounted } from 'vue'\n"
        "onMounted(() => { location.replace('./zh/') })\n"
        '</script>\n',
        encoding="utf-8",
    )
    log.info(
        "站点内容生成完成：md %d 页，角色 %d，角色数据 %d，图片 %d",
        written, sum(1 for e in entries if e.get("category") == "character-detail"), copied, img_count,
    )


def _compute_stats(entries: list[dict]) -> dict:
    watch = sum(1 for e in entries if e.get("mode") == "watch")
    # 「收录角色」只算抽卡角色（SSR/SR/R）。支援者（サポーター）与 NPC 虽有角色卡页，
    # 但不是可出战角色，混进总数会让首页数字对不上角色一览表的行数（用户 2026-11-13 要求）。
    chars = sum(
        1 for e in entries
        if e.get("category") == "character-detail" and e.get("rarity") in CHAR_RARITIES
    )
    return {"pages": len(entries), "watch": watch, "chars": chars}


def _latest_ssr_data(limit: int = 3) -> dict:
    """首页「最新收录 SSR」数据：按实装日倒序取前 N 个 SSR。

    数据源是 data/parsed/characters/*.json（含 rarity / release_date / icon / name_zh），
    与角色页、浮窗同源；每次 sync-site 重新计算，新角色入库后首页自动更新。
    没写实装日期的 SSR 无法定位「最新」，直接跳过（那 8 个多是开服前的旧角）。
    """
    items: list[dict] = []
    for f in config.PARSED_CHAR_DIR.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 单个坏文件不影响首页
            continue
        if d.get("rarity") != "SSR":
            continue
        date = (d.get("release_date") or "").strip()
        if not date:
            continue
        name = d.get("name") or f.stem
        items.append({
            "name": name,
            "zhName": d.get("name_zh") or name,
            "icon": d.get("icon") or "",
            "date": date.replace("/", "-"),
        })
    items.sort(key=lambda x: (x["date"], x["name"]), reverse=True)
    return {"items": items[:limit]}


# 首页「最新收录活动」区块里附带的外部情报卡：**不是本站镜像页**，点击跳外站（新窗口）。
# 只放长期有效、需要反复引用的官方渠道；文案在这里改，改完 sync-site 即生效。
# kind=external 的卡在前端换成另一种排版（无期间、target=_blank；卡面不写「官方」字样）。
EXTERNAL_CARDS: "list[dict]" = [
    {
        "kind": "external",
        "href": "https://pd.qq.com/s/czzd32n48i",
        "name": "序列号＆外部活动",
        "title": "序列号＆外部活动",
        "zhName": "游戏序列号 ＆ 外部活动",
        "jaName": "ゲーム公式シリアル＆外部イベント",
        "zhNote": "由AI机器人定期维护",
        "jaNote": "AI ボットが定期更新",
        "zhNote2": "收录：博客 / 广播局 / BugBugNews 的序列号，以及 FANZA 等外部联动",
        "jaNote2": "ブログ／ラジオ／BugBugNews のシリアル、FANZA などの外部連動",
        "zhCta": "前往频道 ↗",
        "jaCta": "チャンネルを開く ↗",
    },
]


def _latest_events_data(entries: "list[dict] | None" = None) -> dict:
    """首页「最新收录活动」数据：当期活动（開催中イベント 区块）+ 固定外部情报卡。

    与 registry.discover Phase 5 共用 `events.extract_ongoing`：登记与首页展示同一判据，
    结构上不可能出现「登记了但首页没有」。历史活动不会出现在这里（用户 2026-12-11 要求）。
    """
    from . import events as events_mod

    raw = config.RAW_DIR / page_filename(events_mod.EVENTS_PAGE)
    if not raw.exists():
        log.warning("[sitegen] 缺 %s 的 raw 快照 → 首页本轮只给外部情报卡", events_mod.EVENTS_PAGE)
        return {"items": [dict(c) for c in EXTERNAL_CARDS]}
    try:
        html = raw.read_text(encoding="utf-8", errors="replace")
    except OSError as err:  # noqa: BLE001
        log.warning("[sitegen] 读 %s 失败：%s", raw.name, err)
        return {"items": [dict(c) for c in EXTERNAL_CARDS]}

    reg = entries if entries is not None else load_registry()
    # 图名映射来自 pending_assets.json（CI 的 assets 步把原站图存成 <hash>.webp）
    pending: dict = {}
    pending_path = config.DATA_DIR / "pending_assets.json"
    if pending_path.exists():
        try:
            pending = json.loads(pending_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 清单坏了不该拖垮构建
            pending = {}

    items: "list[dict]" = []
    for it in events_mod.extract_ongoing(html):
        name = it["name"]
        banner = it.get("banner") or ""
        local = pending.get(urljoin(config.SOURCE_BASE, banner), "") if banner else ""
        items.append({
            "name": name,
            "title": it["title"],
            "zhName": pagetitles.title_for(name) or it["title"],
            "slug": events_mod.registered_slug(reg, name) or "",
            "icon": f"img/{local}" if local else "",
            "period": it["period"],
            "periodZh": events_mod.period_zh(it["period"]),
        })
    # 外部情报卡固定排在当期活动之后；即使本轮 events 页没抓到，官方渠道入口也照常给出
    items.extend({**dict(c), "kind": "external"} for c in EXTERNAL_CARDS)
    return {"items": items}


def _home_md(locale: str, stats: dict) -> str:
    if locale == "zh":
        hero_title, hero_tag = "超昂大战 Escalation Heroines", "攻略 Wiki 中日双语镜像站"
        pages_label, chars_label = "镜像页面", "收录角色"
        latest_ssr = "最新收录 SSR"
        latest_events = "最新收录活动"
        about = """## 关于本站

本站是日文攻略 Wiki「超昂大戦エスカレーションヒロインズ 攻略 Wiki」（escalationheroines.wikiru.jp）的非官方**中日双语镜像**：把原站的攻略页面同步过来并译成中文，角色数据、必杀技 / 固有特效一览、觉醒与装备、Raid 与活动、用语对照等都能直接在这里查。

- 内容版权归原 Wiki 及各位投稿者所有，本站只做搬运与中文化；数据如有出入，请以[原站](https://escalationheroines.wikiru.jp/)为准。
- 页面排版照搬原站，中文为AI翻译，难免仍有生硬或漏译之处，见谅。
- 本站对比原站点增加了鼠标移动到角色名字或头像时浮窗展示属性的功能，更方便查看角色信息。

::: tip 更新节奏
本站是个人业余爱好作品：非官方、非商业，由个人借助 AI 搭建与翻译。平时利用空闲时间维护，更新随缘：原站改版、新角色实装或手头有空时，才会同步内容、修正翻译，没有固定频率，也不保证及时跟进。想第一时间看到最新数据，可以关注原站。
:::

"""
    else:
        hero_title, hero_tag = "超昂大戦エスカレーションヒロインズ", "攻略 Wiki 日中バイリンガルミラー"
        pages_label, chars_label = "ミラーページ", "収録キャラクター"
        latest_ssr = "新着SSR"
        latest_events = "開催中のイベント"
        about = """## このサイトについて

当サイトは「超昂大戦エスカレーションヒロインズ 攻略 Wiki」（escalationheroines.wikiru.jp）の非公式**日中バイリンガルミラー**です。原作 Wiki の攻略ページを同期し、中国語訳を併記しています。キャラクターデータ、必殺技／固有効果一覧、覚醒・装備、レイド・イベント、用語対照表などをそのまま閲覧できます。

- 内容の著作権は原作 Wiki および各投稿者に帰属します。当サイトは転載と中国語化のみを行っており、数値などの正確性は[原作 Wiki](https://escalationheroines.wikiru.jp/) が優先です。
- ページ構成は原作 Wiki に準拠しています。中国語はAI翻訳のため、不自然な表現や未訳が残ることがあります。ご了承ください。
- 原作 Wiki にはない追加機能として、キャラクター名やアイコンにマウスを合わせるとステータスがポップアップ表示され、キャラクター情報を確認しやすくなっています。

::: tip 更新ペース
当サイトは**個人の趣味**で運営している非公式・非営利のサイトです。AI を活用して構築・翻訳しており、時間が取れたときにだけ手を入れています。そのため**気まぐれ更新**——原作 Wiki の改編、新キャラクターの実装、あるいは手が空いたタイミングでまとめて同期するので、更新頻度は一定ではなく、鮮度も保証しません。最新情報は原作 Wiki をご確認ください。
:::

"""
    # 中文标题里的英文名单独包一层：手机端整段换行，避免「Escalation / Heroines」
    # 这种从中间断开的观感（2026-12-12 用户要求）。桌面端仍是同一行。
    hero_title_html = hero_title
    if locale == "zh":
        hero_title_html = '超昂大战<span class="hero-en">Escalation Heroines</span>'
    else:
        hero_title_html = '超昂大戦<span class="hero-ja">エスカレーションヒロインズ</span>'

    return f"""---
title: "{hero_title}"
layout: doc
---

<div class="home-hero">
  <h1>{hero_title_html}</h1>
  <p>{hero_tag}</p>
  <div class="home-stats">
    <div class="stat"><b>{stats['pages']}</b><span>{pages_label}</span></div>
    <div class="stat"><b>{stats['chars']}</b><span>{chars_label}</span></div>
  </div>
</div>

<CategoryCards />

<HomeLatest />

{about}"""


def _updates_data(entries: list[dict], manifest: Manifest) -> dict:
    """更新记录表数据（扁平全量 watch 页）。

    每条 page：
      name/zhName/slug/date（镜像抓取日期）
      type: "new"（镜像尚无 i18n 译文）→ "updated"
      latest: 本期 run 抓到的页（fetched_at 日期 == 最近一次 run 日期）
      progress: 译文进度%（无 i18n 为 None）
      wikiTime/mirrorTime: 原站最后编辑 / 镜像抓取时间
    stats 给出各类型/状态计数，供表格顶栏摘要。
    """
    last_run = manifest.data.get("last_update_run") or ""
    run_date = last_run[:10]
    glossary_titles = pagetitles.titles()

    pages: list[dict] = []
    for e in entries:
        name = e["name"]
        m = manifest.page(name)
        if not m or m.get("status") != "ok":
            continue
        fetched = m.get("fetched_at") or ""
        date = fetched[:10]
        if not date:
            continue
        zh_name = glossary_titles.get(name, name)
        progress = i18n.compute_translation_progress(e["slug"])
        has_tr = progress is not None
        pages.append({
            "name": name,
            "zhName": zh_name,
            "slug": e["slug"],
            "date": date,
            "type": "new" if not has_tr else "updated",
            "latest": date == run_date,
            "progress": progress,
            "wikiTime": (m.get("wiki_last_modified") or "")[:16].replace("T", " "),
            "mirrorTime": fetched[:16].replace("T", " "),
        })
    # 按镜像抓取时间倒序（最新在前）；同日按日文名
    pages.sort(key=lambda p: (p["date"], p["name"]), reverse=True)

    watch_count = sum(1 for e in entries if e.get("mode") == "watch")
    stats = {
        "total": len(pages),
        "new": sum(1 for p in pages if p["type"] == "new"),
        "updated": sum(1 for p in pages if p["type"] == "updated"),
        "latest": sum(1 for p in pages if p["latest"]),
        "translated": sum(1 for p in pages if p["progress"] is not None and p["progress"] >= 95),
        "untranslated": sum(1 for p in pages if p["progress"] is None or p["progress"] < 95),
    }
    return {
        "lastRun": last_run,
        "watchCount": watch_count,
        "stats": stats,
        "pages": pages,
    }


_CHAR_HON_AFF_JA = {"神骑": "神騎", "闪忍": "閃忍", "战士": "戦士", "魔女": "魔女"}
_CHAR_HON_CAMP_JA = {
    "天界": "天界", "地上": "地上", "想破": "想破", "久世": "久世",
    "异界": "異界", "现界": "現界",
}


def _char_hon_label_ja(aff_name: str, camp_name: str) -> str:
    if aff_name == "魔女":
        if camp_name == "未归类":
            return "魔女・その他"
        return f"魔女・{camp_name}"
    camp = _CHAR_HON_CAMP_JA.get(camp_name, camp_name)
    aff = _CHAR_HON_AFF_JA.get(aff_name, aff_name)
    return f"{camp}{aff}"


def _char_hon_data() -> dict:
    """「角色本名分类一览」表格数据：每个本名一行，数据源为 data/char_hon_groups.json。

    该 JSON 由《超昂大战角色思维导图.html》的 DATA 抽取（226 个本名、394 个变身形态）。
    所属列按用户指定口径生成：天界神骑 / 地上神骑 / 想破闪忍 / 久世闪忍 /
    异界战士 / 现界战士 / 魔女XX派 / 魔女其他归类。
    """
    path = config.DATA_DIR / "char_hon_groups.json"
    if not path.exists():
        log.warning("[sitegen] 缺 %s → 角色本名分类一览为空", path)
        return {"v": 3, "rows": [], "groups": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as err:  # noqa: BLE001
        log.warning("[sitegen] 读取 %s 失败：%s", path.name, err)
        return {"v": 3, "rows": [], "groups": []}

    # 本名与变身形态名称动态取自镜像站角色详情页数据（data/parsed/characters/<日文名>.json）：
    # 本名读角色档案「本名」行，形态日文名读 name、中文名读 name_zh，避免导图旧译名与详情页不一致。
    char_cache: dict[str, dict] = {}

    def _char_json(name_ja: str) -> dict:
        if name_ja not in char_cache:
            jp = config.PARSED_CHAR_DIR / f"{name_ja}.json"
            try:
                char_cache[name_ja] = (
                    json.loads(jp.read_text(encoding="utf-8")) if jp.exists() else {}
                )
            except Exception:  # noqa: BLE001 单个文件异常回退导图原值
                char_cache[name_ja] = {}
        return char_cache[name_ja]

    def _profile_hon(d: dict) -> str:
        for sec in (d.get("sections") or {}).values():
            for row in sec.get("rows") or []:
                if row and (row[0].get("t") or "").strip() == "本名" and len(row) > 1:
                    return " ".join((row[1].get("t") or "").split())
        return ""

    extra_teams_map: dict[str, list[str]] = raw.get("extraTeams") or {}
    rows: list[dict] = []
    groups: list[dict] = []
    seen_groups: set[str] = set()
    for aff in raw.get("affiliations", []):
        aff_name = aff.get("name") or ""
        for camp in aff.get("camps", []):
            camp_name = camp.get("name") or ""
            if aff_name == "魔女":
                group_zh = "魔女其他归类" if camp_name == "未归类" else f"魔女NAU{camp_name}"
            else:
                group_zh = f"{camp_name}{aff_name}"
            group_ja = _char_hon_label_ja(aff_name, camp_name)
            if group_zh not in seen_groups:
                seen_groups.add(group_zh)
                groups.append({
                    "key": group_zh,
                    "zh": group_zh,
                    "ja": group_ja,
                    "color": camp.get("color") or aff.get("color") or "#4f82c4",
                })
            for team in camp.get("teams", []):
                for ch in team.get("chars", []):
                    if ch.get("ref"):
                        continue
                    forms = []
                    for f in ch.get("forms", []):
                        key_ja = f.get("ja") or ""
                        cd = _char_json(key_ja)
                        f_ja = (cd.get("name") or key_ja).strip()
                        f_zh = (cd.get("name_zh") or "").strip() or f_ja
                        forms.append({
                            "ja": f_ja,
                            "zh": f_zh,
                            "icon": f.get("icon") or "",
                            "first": bool(f.get("first")),
                            "date": f.get("date") or "",
                        })
                    base_form = next(
                        (f for f in ch.get("forms", []) if f.get("first")),
                        (ch.get("forms") or [{}])[0],
                    )
                    hon_canon = (
                        _profile_hon(_char_json(base_form.get("ja") or ""))
                        or (ch.get("hon") or "")
                    )
                    rows.append({
                        "hon": hon_canon,
                        "avatar": ch.get("avatar") or "",
                        "forms": forms,
                        "group": group_zh,
                        "groupJa": group_ja,
                        "color": camp.get("color") or aff.get("color") or "#4f82c4",
                        "teamLines": list(team.get("lines") or []),
                        # 跨编队补充归属（思维导图 supplement 汇总括号里【本名】名单推导出的其它编队）
                        "extraTeams": list(extra_teams_map.get(ch.get("hon") or "", [])),
                    })
    # 所属顺序：异界战士→现界战士→想破闪忍→久世闪忍→天界神骑→地上神骑→魔女XX派→魔女其他归类。
    # 稳定排序保留每个所属内部原有的编队/本名顺序；表格行顺序与所属/编队下拉筛选项都按此排。
    gmap = {g["zh"]: g for g in groups}
    base_order = ["异界战士", "现界战士", "想破闪忍", "久世闪忍", "天界神骑", "地上神骑"]
    ordered_keys = [k for k in base_order if k in gmap]
    witch_factions = [
        g["zh"] for g in groups
        if g["zh"].startswith("魔女") and g["zh"] != "魔女其他归类"
    ]
    ordered_keys += witch_factions
    other = [
        g["zh"] for g in groups
        if g["zh"] not in ordered_keys and g["zh"] != "魔女其他归类"
    ]
    ordered_keys += other
    if "魔女其他归类" in gmap:
        ordered_keys.append("魔女其他归类")
    rank = {k: i for i, k in enumerate(ordered_keys)}
    rows.sort(key=lambda r: rank.get(r["group"], len(ordered_keys)))
    groups = [gmap[k] for k in ordered_keys]
    return {"v": 3, "rows": rows, "groups": groups}


def _page_times_data(entries: list[dict], manifest: "Manifest") -> dict:
    """更新记录页数据：按「攻略 / 角色」分两组，每组四列
    （日文名 / 中文名 / 原WIKI最后编辑时间 / 镜像站点更新时间）。

    - 日文名与中文名固定展示，不随中日站点切换翻译。
    - 攻略组按导航栏默认顺序（分类序 + 名称）排序。
    - 角色组按「キャラクター一覧」页表格的固有顺序排序（SSR→SR→R→…）。
    - 时间取自 manifest：wiki_last_modified（原站）、fetched_at（镜像）。
    """
    # 角色 canonical 顺序：解析 キャラクター一覧 页表格里 characters/名.html 的出现顺序
    order: dict[str, int] = {}
    try:
        chtml = (config.PARSED_JA_DIR / "characters.html").read_text(
            encoding="utf-8", errors="replace"
        )
        for i, m in enumerate(re.finditer(r"characters/([^ \"#'?]+\.html)", chtml)):
            nm = unquote(m.group(1))[:-5]  # 去掉 .html
            order.setdefault(nm, i)
    except Exception:
        pass

    guide_rows: list[tuple[int, dict]] = []
    char_rows: list[tuple[int, dict]] = []
    for e in entries:
        name = e["name"]
        cat = e.get("category", "misc")
        m = manifest.page(name) or {}
        wiki = (m.get("wiki_last_modified") or "")[:16].replace("T", " ")
        mirror = (m.get("fetched_at") or "")[:16].replace("T", " ")
        row = {
            "ja": name,
            "zh": _page_title_ja2zh(name, "zh"),
            "wiki": wiki,
            "mirror": mirror,
        }
        if cat == "character-detail":
            char_rows.append((order.get(name, 10 ** 9), row))
        else:
            ci = CATEGORY_ORDER.index(cat) if cat in CATEGORY_ORDER else len(CATEGORY_ORDER)
            guide_rows.append((ci, row))
    guide_rows.sort(key=lambda t: (t[0], t[1]["ja"]))
    char_rows.sort(key=lambda t: t[0])
    return {
        "guide": [t[1] for t in guide_rows],
        "characters": [t[1] for t in char_rows],
    }


def _sb_combined_node(node, locale: str, slug_index: dict, explicit: set) -> dict | None:
    """合并多个列表页为一个侧边栏文本节点，内含多个链接：例如 "SSR | SR | R"。"""
    parts = []
    for s in node["combined"]:
        e = slug_index.get(s)
        if e is None:
            return None
        explicit.add(s)
        label = (_SB_OVERRIDE_ZH[s] if locale == "zh" and s in _SB_OVERRIDE_ZH
                 else _page_title_ja2zh(e["name"], locale))
        parts.append(f'<a href="/{locale}/{s}.html">{label}</a>')
    return {
        "text": node.get("sep", " | ").join(parts),
        "collapsible": False,
    }


def _sb_node(node, locale: str, slug_index: dict, explicit: set) -> dict | None:
    """把 SIDEBAR_TREE 的一个节点递归展开成 VitePress sidebar item。"""
    if node == _SB_DIV:
        # 视觉分隔符：VitePress 会丢弃「纯 hash 链接」(#xxx) 的 sidebar item（客户端渲染
        # 时直接跳过），所以这里用「一个真实存在页面 + #__SB_DIV__ 锚点」作为 link，
        # 确保渲染出 <a href="...#__SB_DIV__">。custom.css 隐藏文字、用 border-top 画实线。
        return {"text": "—", "link": f"/{locale}/characters.html#__SB_DIV__"}
    if isinstance(node, dict) and node.get("combined"):
        return _sb_combined_node(node, locale, slug_index, explicit)
    slug = node["slug"]
    explicit.add(slug)
    e = slug_index.get(slug)
    if e is None:
        return None
    text = (_SB_OVERRIDE_ZH[slug] if locale == "zh" and slug in _SB_OVERRIDE_ZH
            else _page_title_ja2zh(e["name"], locale))
    item = {"text": text, "link": f"/{locale}/{slug}.html"}
    kids = node.get("items")
    if kids:
        sub = []
        for k in kids:
            n = _sb_node(k, locale, slug_index, explicit)
            if n is not None:
                sub.append(n)
        # 中间节点不折叠（用户要求全部展开，不要可折叠/展开）。
        item["items"] = sub
    return item


def _write_sidebars(entries: list[dict]) -> None:
    gen_dir = config.SITE_DIR / ".vitepress" / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)
    # slug -> entry 索引（跳过角色详情页与子页面，不进侧边栏）
    slug_index: dict[str, dict] = {}
    for e in entries:
        if e.get("category") in ("character-detail", "subpage"):
            continue
        slug_index[e["slug"]] = e
    for locale in ("ja", "zh"):
        sidebar: list[dict] = []
        explicit: set[str] = set()
        for grp in SIDEBAR_TREE:
            cat = grp["cat"]
            label = CATEGORY_LABELS[cat][locale]
            if grp.get("flat"):
                # 游戏指南 / 其他：保持 registry 原顺序平铺
                items = [{
                    "text": _page_title_ja2zh(e["name"], locale),
                    "link": f"/{locale}/{e['slug']}.html",
                } for e in entries
                    if e.get("category") == cat and e.get("category") not in ("character-detail", "subpage")]
            else:
                items = []
                for node in grp["items"]:
                    if isinstance(node, dict) and node.get("combined"):
                        n = _sb_combined_node(node, locale, slug_index, explicit)
                        if n is not None:
                            items.append(n)
                        continue
                    n = _sb_node(node, locale, slug_index, explicit)
                    if n is not None:
                        items.append(n)
                # fallback：该分类下未显式列出的页面（含未来新增）追加到组末尾
                for s, e in slug_index.items():
                    if e.get("category") == cat and s not in explicit:
                        items.append({
                            "text": _page_title_ja2zh(e["name"], locale),
                            "link": f"/{locale}/{s}.html",
                        })
            if cat == "misc":
                # 站点栏目：角色本名分类一览 / 更新记录（非 registry 条目）
                items.append({
                    "text": "角色本名分类一览",
                    "link": f"/{locale}/char-hon.html",
                })
                items.append({
                    "text": "更新履歴" if locale == "ja" else "更新记录",
                    "link": f"/{locale}/updates.html",
                })
            sidebar.append({
                "text": label,
                "collapsed": bool(grp.get("collapsed", False)),
                "items": items,
            })
        (gen_dir / f"sidebar.{locale}.json").write_text(
            json.dumps(sidebar, ensure_ascii=False, indent=1), encoding="utf-8"
        )
