"""PukiWiki 解析器：raw 快照 → 净化 HTML 片段（日文忠实原文）+ 翻译文本块清单。

设计说明：
- 中间层用 HTML 片段而非 Markdown——原网页大量 colspan/rowspan 复杂表格，
  HTML 片段可保证镜像排版与原网页完全一致；文本块清单（chunks）供翻译使用。
- 日文忠实原则：只移除 wiki 管理控件（编辑链接、投稿表单、脚本），不改动任何正文文本；
  站内链接与图片引用仅做"指向"改写，不改显示文本。
"""
from __future__ import annotations

import hashlib
import html as html_mod
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from urllib.parse import quote, unquote, urljoin, urlparse

from bs4 import BeautifulSoup, Comment, Tag

from . import config, imgx
from .logutil import get_logger
from .registry import extract_characters, href_to_page_name, load_registry
from .snapshot import Manifest, page_filename

log = get_logger()

# 需要当作翻译块的内层块级标签
# `pre` 于 2026-09-26 加入：PukiWiki 里「行頭スペース / #pre」写成的**正文段落**（如
# 主线任务页关于潘多拉宝箱的说明）就是 <pre>，原先被当成"保持原样"→ 全站 34 页 / 约 98 块
# 日文正文永远不翻译（用户实测 http://localhost:5173/escah/zh/main-quest.html 有日文残留）。
BLOCK_TAGS = ("p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "dt", "dd", "caption", "blockquote", "pre")
# 块内内容保持原样不翻译的标签（`pre` 已移出：它常承载可译正文；纯 ASCII 图/公式
# 因不含日文假名/汉字，在提取期 `needs_translation` 判定下自动跳过，不受影响）
SKIP_TRANSLATE_TAGS = ("code", "script", "style")
# 需要翻译的日文字符
_JA_RE = re.compile(r"[ぁ-んァ-ヶ一-龯々〆ヵヶ]")
# pcomment 评论尾部签名「 -- [发送ID] 」（ID 由用户提交时带的 12 位左右随机串）
_SIG_ID_RE = re.compile(r"\s*(?:--|――|——|—)\s*(\[[^\[\]]{1,48}\])\s*$")
# 评论日期 span 的 class（与 i18n.py 的 _DATE_SPAN_CLASS 一致）
_DATE_SPAN_CLASS = "comment_date"
# Windows 文件名非法字符 → 全角替代
_INVALID_FILENAME = str.maketrans({"/": "／", "\\": "＼", ":": "：", "*": "＊", "?": "？", '"': "″", "<": "＜", ">": "＞", "|": "｜"})

CHROME_LINK_RE = re.compile(r"[?&]cmd=(edit|guiedit|freeze|diff|backup)")
CHROME_IMG_RE = re.compile(r"(guiedit|paraedit|edit)\.png")


def _is_chrome_icon_img(img: Tag) -> bool:
    """判断 <img> 是否是 PukiWiki 管理工具图标（编辑/冻结/备份/上传/新建等）。"""
    src = (img.get("data-src") or img.get("src") or "").strip()
    if not src or src.startswith("data:"):
        return False
    if CHROME_IMG_RE.search(src):
        return True
    # 管理图标都放在 skin 的 image/ 目录下；正文附件在 attach2/ 或 /img/。
    return bool(re.search(r"(?:^|/)image/", src))

# 允许保留为占位节点的视频嵌入平台（仅记录 URL，不直接输出 iframe）
_EMBED_IFRAME_HOSTS = {
    "www.youtube-nocookie.com", "youtube-nocookie.com",
    "www.youtube.com", "youtube.com", "m.youtube.com",
    "player.nicovideo.jp", "www.nicovideo.jp",
    "player.vimeo.com", "www.dailymotion.com",
    "player.bilibili.com", "www.bilibili.com",
}


def _safe_embed_src(src: str) -> str:
    """校验 iframe src 是否为白名单视频平台 https 嵌入地址；通过则返回规范化 URL。"""
    raw = (src or "").strip()
    if not raw:
        return ""
    try:
        p = urlparse(raw if "://" in raw else f"https:{raw}")
        if p.scheme not in ("http", "https"):
            return ""
        host = (p.hostname or "").lower()
        if host not in _EMBED_IFRAME_HOSTS:
            return ""
        if p.scheme == "http":
            raw = "https://" + raw.split("://", 1)[1]
            p = urlparse(raw)
        # 统一返回绝对 https 地址：协议相对地址（//host/...）不能原样留给前端
        # （浏览器/URL 解析依赖页面协议与 base，前端 safeHttpUrl 会直接判无效）。
        return p.geturl()
    except Exception:  # noqa: BLE001
        return ""


def _embed_platform(src: str) -> str:
    host = (urlparse(src).hostname or "").lower()
    if "youtube" in host:
        return "youtube"
    if "nicovideo" in host:
        return "nicovideo"
    if "bilibili" in host:
        return "bilibili"
    if "vimeo" in host:
        return "vimeo"
    if "dailymotion" in host:
        return "dailymotion"
    return "generic"

# 上游 wiki 用 [添付:名_icon.png] 引用角色头像；若该附件未上传，wiki 会渲染出
# “File not found: "名_icon.png" at page "img"[添付]” 文本。下游镜像据此替换为角色已知头像。
_CHAR_ICON_MAP: dict[str, str] | None = None
_FILE_NOT_FOUND_RE = re.compile(
    r'File not found:.*?([^"\s&]+?)_icon\.png.*?at page.*?img.*?\[添付\]'
)


def _char_icon_map() -> dict[str, str]:
    """名(日文) → 本地头像 hash(不含 img/ 前缀)，取自「キャラクター一覧」快照。

    与 chara.py 同源(extract_characters)，hash 与 data/parsed/characters/*.json 的 icon 一致；
    取快照而非已提取 JSON，可避免“先 parse 后提取”顺序下新角色首次 parse 时映射缺失。
    """
    global _CHAR_ICON_MAP
    if _CHAR_ICON_MAP is not None:
        return _CHAR_ICON_MAP
    m: dict[str, str] = {}
    try:
        raw = config.RAW_DIR / page_filename(config.CHARLIST_PAGE)
        if raw.exists():
            for c in extract_characters(raw.read_text(encoding="utf-8", errors="replace")):
                icon = c.get("icon") or ""
                if icon.startswith("img/"):
                    m[c["name"]] = icon.split("/", 1)[-1]
    except Exception as err:  # noqa: BLE001
        log.warning("构建角色头像映射失败：%s", err)
    _CHAR_ICON_MAP = m
    return m


def _fix_missing_char_icons(soup: BeautifulSoup, body: Tag) -> None:
    """把上游 wiki 未上传附件导致的“File not found”角色头像单元格替换为已知头像 <img>。"""
    icon_map = _char_icon_map()
    if not icon_map:
        return
    for a in list(body.find_all("a")):
        mm = _FILE_NOT_FOUND_RE.search(a.get_text(strip=True))
        if not mm:
            continue
        name = mm.group(1)
        if name not in icon_map:
            continue
        img = soup.new_tag("img", src=f"/img/{icon_map[name]}")
        img["alt"] = f"{name}_icon.png"
        img["title"] = f"{name}_icon.png"
        img["height"] = "100"
        img["width"] = "100"
        img["loading"] = "lazy"
        a.replace_with(img)


def safe_id(name: str) -> str:
    """页面名 → 文件安全 ID（保留日文可读性）。"""
    return name.translate(_INVALID_FILENAME)


def needs_translation(text: str) -> bool:
    return bool(_JA_RE.search(text))


def _keep_pcomments(body: BeautifulSoup) -> None:
    """保留 pcomment 评论（含 [发送ID] 与 comment_date），并补上此前被丢掉的发送 ID。"""
    _keep_pcomments_body(body)
    _extract_comment_ids(body)


def _extract_comment_ids(body: BeautifulSoup) -> None:
    """把评论签名里的**发送 ID** 摘成独立元素保留下来。

    背景（2026-09-26 用户反馈）：原站评论尾巴是「正文 -- [mO0HB0es/ik] <span
    class="comment_date">2021-01-05 (火) 08:50:31</span>」。i18n 侧为避免签名粘在正文/
    角色名后面，把整段「 -- [ID] 」当元数据**直接丢弃** → 结果评论区内**看不到投稿者 ID**
    （中日文页面都缺）。

    正解不是把签名塞回正文，而是拆成元素：正文文本不再含签名（译文依旧干净），ID 以
    `<span class="comment_id">[ID]</span>` 形式原位保留（正文之后、日期之前），
    中日两侧共用同一份解析产物，因此一次修好两端。
    """
    for li in body.find_all("li", class_="pcmt"):
        for st in list(li.find_all(string=True)):
            par = st.parent
            if par is None:
                continue
            if par.name == "span" and _DATE_SPAN_CLASS in (par.get("class") or []):
                continue
            m = _SIG_ID_RE.search(str(st))
            if not m:
                continue
            # ⚠️ 必须在**该字符串的父节点**内定位：评论正文既可能直接是 <li> 的文本，
            #    也可能被包在内层元素里。早期版本写死 li.contents.index(st)，
            #    遇到嵌套字符串直接 ValueError（实测 458 页解析失败）。
            try:
                idx = par.contents.index(st)
            except ValueError:
                continue
            st.replace_with(str(st)[:m.start()])   # 正文去掉签名尾巴
            tag = par.new_tag("span")
            tag["class"] = "comment_id"
            tag.string = m.group(1)                # 含方括号：[mO0HB0es/ik]
            par.insert(idx + 1, tag)               # 位置：正文之后、comment_date 之前


def _keep_pcomments_body(body: BeautifulSoup) -> None:
    """保留 pcomment 插件的网友评论（含 [发送ID] 与 comment_date 时间），从被删的 form 中解救。

    PukiWiki 的 pcomment 把评论 <ul class="list1">（含 li.pcmt 与嵌套回复 ul.list2/3）
    整体嵌在 <form> 内，原 _remove_chrome 会随 form 一并 decompose 掉。这里在通用
    form 删除之前先把评论 ul 移出 form，并清理回复单选框 / 空“新帖”标记 / 提交表单 /
    死链提示“最新の20件を表示しています”。评论正文、[发送ID]、时间均保留。
    """
    for div in body.find_all("div", class_="pcomment"):
        for form in list(div.find_all("form")):
            ul = form.find("ul")
            if ul is not None and ul.find("li", class_="pcmt") is not None:
                form.insert_before(ul)
            form.decompose()
        pf = div.find("div", id="pcomment-form")
        if pf is not None:
            pf.decompose()
        for st in list(div.find_all("style")):
            st.decompose()
        for p in list(div.find_all("p")):
            if "最新の20件" in (p.get_text() or ""):
                p.decompose()
        # 统一清理评论项的回复单选框与空“新帖”标记（同时覆盖评论不在 form 内的情况）
        for li in div.find_all("li", class_="pcmt"):
            inp = li.find("input", class_="pcmt")
            if inp is not None:
                inp.decompose()
            for ns in li.find_all("span", class_="__plugin_new"):
                ns.decompose()


_TABLE_EDIT_LINK_RE = re.compile(r"[?&]cmd=table_edit(?:&|$)")


def _remove_table_edit_columns(body: Tag) -> int:
    """删除 PukiWiki #table_edit 附加在每张表末尾的「追加/編集」列。

    该列只有表头「追加/編集」与每行末格指向 ?cmd=table_edit 的编辑链接，
    镜像站没有编辑功能，留在解析产物里只会多出一列无用文字。
    判定以表格内存在 table_edit 链接为准（不靠译文/外显文字猜测），并逐行严格校验：
    所有行的末格都必须是带 table_edit 链接、文字为 追加/編集、且无 colspan/rowspan 的
    单个单元格，才整列删除；任一行不符合就跳过整张表，避免删错列。返回删除的表格数。
    """
    removed = 0
    for table in list(body.find_all("table")):
        rows = [tr for tr in table.find_all("tr") if tr.find_parent("table") is table]
        if not rows:
            continue
        has_edit_link = any(
            _TABLE_EDIT_LINK_RE.search(a.get("href") or "")
            for a in table.find_all("a", href=True)
            if a.find_parent("table") is table
        )
        if not has_edit_link:
            continue
        ok = True
        tids: set[str] = set()
        last_cells: list[Tag] = []
        for tr in rows:
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                ok = False
                break
            cell = cells[-1]
            label = cell.get_text(" ", strip=True)
            edit_links = [
                a for a in cell.find_all("a", href=True)
                if _TABLE_EDIT_LINK_RE.search(a.get("href") or "")
            ]
            if not edit_links or label not in ("追加", "編集"):
                ok = False
                break
            for a in edit_links:
                m = re.search(r"[?&]page=([^&#\s]+)", a.get("href") or "")
                if m:
                    tids.add(unquote(m.group(1)))
            if int(cell.get("colspan", 1)) != 1 or int(cell.get("rowspan", 1)) != 1:
                ok = False
                break
            last_cells.append(cell)
        if not ok:
            log.warning("跳过表格编辑列删除：存在不符合 table_edit 末格特征的行")
            continue
        # 删除编辑链接前保留同源表格身份（table_sync 原先靠 ?cmd=table_edit 的 page= 参数识别）
        if len(tids) == 1:
            tid = next(iter(tids))
            if tid.startswith("テーブル/"):
                table["data-tbl-id"] = tid
        for cell in last_cells:
            cell.decompose()
        for colgroup in table.find_all("colgroup", recursive=False):
            cols = colgroup.find_all("col", recursive=False)
            if cols:
                cols[-1].decompose()
        removed += 1
    if removed:
        log.debug("已移除 %d 张表的 PukiWiki 编辑列", removed)
    return removed


def _remove_chrome(body: BeautifulSoup) -> None:
    """移除 wiki 管理控件：编辑链接、锚点标记、脚本、表单控件（不碰正文文本）。

    iframe 本身一律不进产物（SSR 注入风险），但原站 netvideo 插件的外链视频
    （YouTube 等）被剥掉后会留下空白的 .netvideo-responsive。这里把白名单平台
    的 embed iframe 降级为带 data-embed-src 的安全占位节点，由前端按需渲染
    （点击播放 / 缩略图失败提示），避免展开后一片空白。
    """
    for tag in body.find_all(["script", "style", "noscript", "iframe"]):
        if tag.name == "iframe":
            src = _safe_embed_src(tag.get("src") or "")
            if src:
                ph = body.new_tag("div")
                ph["class"] = "escah-video-embed"
                ph["data-embed-src"] = src
                ph["data-embed-platform"] = _embed_platform(src)
                tag.replace_with(ph)
                continue
        tag.decompose()
    for tag in body.find_all(["form", "input", "button", "select", "textarea"]):
        tag.decompose()
    for a in list(body.find_all("a", href=True)):
        href = a["href"]
        # 附件"查看大图"链接：正文内容图常被此类链接包裹。
        # 若含 <img> 则解包（保留图片、去掉链接）；否则视为纯管理链接删除。
        if "plugin=attach" in href:
            if a.find("img") is not None:
                a.unwrap()
            else:
                a.decompose()
            continue
        # 编辑/管理链接
        if CHROME_LINK_RE.search(href) or "plugin=newpage" in href:
            # 原站偶尔把正文图片挂在「不存在页面」的 cmd=edit 链接里（例如角色名打错导致
            # 头像链接指向 ?cmd=edit）。直接 decompose 会把头像一起删掉，造成整列唯独
            # 某个角色没头像；含非管理图标的图片时改为 unwrap，只去掉编辑链接壳。
            imgs = a.find_all("img")
            if any(not _is_chrome_icon_img(img) for img in imgs):
                a.unwrap()
            else:
                a.decompose()
            continue
        # 空锚点标记（#xxx 且无文本）
        if href.startswith("#") and not a.get_text(strip=True) and a.find("img") is None:
            a.decompose()
    for img in list(body.find_all("img", src=True)):
        if CHROME_IMG_RE.search(img["src"]):
            img.decompose()
    for c in body.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()


# 站方皮肤自动注入的「板の利用ルール」通知（PukiWiki region 插件块 rgn-container）：
# 每页重复出现、非页面正文，不应镜像也不应翻译。按内容唯一标识，
# 避免误删页面作者用 region 插件写的正经折叠内容。
_RULES_MARKERS = ("板を利用する前にルールを必ずお読みください", "ルールについて")


def _remove_rules_region(body: BeautifulSoup) -> None:
    """删除每页自动附加的「利用規約/板の利用ルール」通知区域。

    注意：个别页面（如 殲忍ハガネ）的 raw 结构畸形，外层 rgn-container 把作者正文
    与内层规则区一起包住；外层文本因此也包含规则标记。只删**最内层**命中的容器，
    避免整块正文被误删。
    """
    marked: list[Tag] = []
    for div in body.find_all("div", class_="rgn-container"):
        txt = div.get_text(" ", strip=True) or ""
        if any(m in txt for m in _RULES_MARKERS):
            marked.append(div)
    for div in marked:
        has_marked_child = any(
            other is not div and other.find_parent("div", class_="rgn-container") is div
            for other in marked
        )
        if has_marked_child:
            continue
        if div.parent is not None:
            div.decompose()


def _rescue_body_tail(body: Tag) -> None:
    """救援被原站畸形 HTML 挤到 #body 之后的正文。

    少数 raw（实测 buniv-005 / 閃忍ツカサ）的 #body 在正文中途提前闭合，剩余标题、
    列表、评论区等成为 #body 的同级节点（仍在同一内容 td 内）。仅在尾部确实含有
    实质正文（标题 / content_* / pcomment / 大段文本）时，才把它们搬回 #body，
    搬移范围截止于 sticky-ads / footer，避免误收页面广告与外壳。
    """
    parent = body.parent
    if parent is None:
        return
    sibs = list(body.find_next_siblings())
    if not sibs:
        return

    def _is_stop(tag: Tag) -> bool:
        classes = tag.get("class") or []
        return ("sticky-ads" in classes or tag.get("id") in ("note", "footer")
                or tag.name == "footer")

    tail: list[Tag] = []
    for sib in sibs:
        if not isinstance(sib, Tag):
            continue
        if _is_stop(sib):
            break
        tail.append(sib)
    if not tail:
        return
    substantive = False
    for t in tail:
        classes = t.get("class") or []
        if (t.name in ("h1", "h2", "h3", "h4")
                or "pcomment" in classes
                or str(t.get("id") or "").startswith("content_")
                or len(t.get_text(strip=True)) > 20):
            substantive = True
            break
    if not substantive:
        return
    moved = 0
    for t in tail:
        body.append(t.extract())
        moved += 1
    if moved:
        log.info("[parser] 将 #body 之后的 %d 个正文节点搬回正文", moved)


def _rewrite_links(body: BeautifulSoup, slug_by_name: dict[str, str]) -> None:
    """站内链接 → 本站路由；未登记页面 → 源站绝对链接（新窗口）。"""
    for a in body.find_all("a", href=True):
        href = a["href"]
        name = href_to_page_name(href)
        if name is None:
            if href.startswith("http"):
                a["target"] = "_blank"
                a["rel"] = "noopener"
            continue
        anchor = ""
        if "#" in href:
            anchor = "#" + href.split("#", 1)[1]
        slug = slug_by_name.get(name)
        if slug:
            a["href"] = "__ROUTE__/" + quote(slug) + ".html" + anchor
            a["class"] = (a.get("class") or []) + ["internal-link"]
        else:
            # 未登记的页面（活动页、NPC 等）→ 源站
            a["href"] = f"{config.SOURCE_BASE}?{quote(name)}" + anchor
            a["target"] = "_blank"
            a["rel"] = "noopener"
            a["class"] = (a.get("class") or []) + ["source-link"]


# 源站懒加载占位图：`<img class="lazyload" data-src="attach2/…png" src="data:image/gif;base64,…">`
# 真实地址在 data-src，src 只是 1px gif —— 只看 src 会把整批懒加载图当占位符跳过（2026-11-13 实测）
_LAZY_PLACEHOLDER_RE = re.compile(r"^data:image/(?:gif|png|jpeg|webp)", re.I)
_LAZY_CLASS = "lazyload"


def _img_local_name(src: str) -> str:
    """源站地址 → 本地文件名；命名规则唯一实现在 imgx.local_name（勿在此复制）。"""
    return imgx.local_name(src)


def _rewrite_images(body: BeautifulSoup, pending_assets: dict[str, str]) -> None:
    """图片 → 本地 /img/<hash>.webp；源 URL 登记进 pending_assets 供下载。

    扩展名**不再沿用源 URL 后缀**（源站有 png / gif / jpg / pngv2 四种），而是固定 webp：
    下载环节 `assets._download_one` 会把图转成 WebP 再落盘（见 `imgx`），
    文件名主干仍是 `sha256(源URL)[:16]`，所以同一 URL 的哈希与历史记录一致。

    懒加载（2026-11-13）：原站 223/761 页的 `<img>` 是 `data-src=真实地址` + `src=data:…占位`，
    旧逻辑只读 src 便 `continue`，于是这些图在镜像站里**永远加载不出来**（浏览器只认 src，
    站点也没有 lazysizes）。故此处优先取 data-src 作为源地址，改写后清掉占位符与 lazyload 类。
    """
    for img in body.find_all("img"):
        raw = (img.get("data-src") or "").strip()
        src = (img.get("src") or "").strip()
        if raw and (not src or _LAZY_PLACEHOLDER_RE.match(src)):
            src = raw
        if not src or src.startswith("data:"):
            continue
        if src.startswith("/img/"):
            # 已经是**本地化路径**（重新解析已处理过的片段时会出现）→ 不能拿它去 urljoin，
            # 否则会拼成「源站的 /img/<hash>.png」登记进 pending_assets：源站没有这个路径，
            # 永远 404，而 pending_assets 只增不删 → 每次同步都白跑一轮（实测 172 条常驻）。
            img.attrs.pop("data-src", None)
            _strip_lazy_class(img)
            continue
        local = _img_local_name(src)
        pending_assets[urljoin(config.SOURCE_BASE, src)] = local
        img["src"] = "/img/" + local
        img["loading"] = "lazy"
        img.attrs.pop("data-src", None)
        _strip_lazy_class(img)
        # 原网页宽高属性保留（排版一致），不额外处理


def _strip_lazy_class(img: Tag) -> None:
    """去掉 BeautifulSoup 标签 class 里的 lazyload（占位/懒加载语义在镜像站已无意义）。"""
    cls = img.get("class")
    if not cls:
        return
    kept = [c for c in cls if c.lower() != _LAZY_CLASS]
    if len(kept) == len(cls):
        return
    if kept:
        img["class"] = kept
    else:
        del img["class"]


# ---------------------------------------------------------------- 字符串版兜底 ----
# 为什么还要一份正则实现：frag 的 HTML 并不总是刚 parse 出来的（i18n 模板可能在本次
# 修复之前生成、或来自 CI 存档），重跑全量 parse 代价太大。sitegen 落 frag 前用这里的
# 正则版本再兜一次，保证**已入库的旧产物**也能显示图片（幂等：已本地化的不再动）。
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)


def _attr_re(name: str) -> re.Pattern:
    return re.compile(
        r"(?<![\w:-])" + name + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)


_DATA_SRC_ATTR_RE = _attr_re("data-src")
_SRC_ATTR_RE = _attr_re("src")
_CLASS_ATTR_RE = _attr_re("class")


def _attr_value(m: re.Match) -> str:
    for g in m.groups():
        if g is not None:
            return html_mod.unescape(g)
    return ""


def _set_src(tag: str, value: str) -> str:
    m = _SRC_ATTR_RE.search(tag)
    if m:
        return tag[: m.start()] + f'src="{value}"' + tag[m.end():]
    return re.sub(r"<img\b", f'<img src="{value}"', tag, count=1, flags=re.I)


def rewrite_lazy_images_html(html: str) -> str:
    """把懒加载 `<img data-src=… src=data:…>` 改写成 `src="/img/<hash>.webp"`（纯字符串）。"""
    if "data-src" not in html:
        return html

    def fix(m: re.Match) -> str:
        tag = m.group(0)
        dm = _DATA_SRC_ATTR_RE.search(tag)
        if not dm:
            return tag
        raw = _attr_value(dm).strip()
        sm = _SRC_ATTR_RE.search(tag)
        cur = _attr_value(sm).strip() if sm else ""
        if raw and (not cur or _LAZY_PLACEHOLDER_RE.match(cur)):
            tag = _set_src(tag, "/img/" + _img_local_name(raw))
        elif not cur:
            return tag
        else:
            # src 已是真实地址（本地或远程）：只清理 data-src 冗余
            pass
        dm2 = _DATA_SRC_ATTR_RE.search(tag)
        if dm2:
            tag = tag[: dm2.start()] + tag[dm2.end():]
        return _strip_lazy_class_html(tag)

    return _IMG_TAG_RE.sub(fix, html)


def _strip_lazy_class_html(tag: str) -> str:
    m = _CLASS_ATTR_RE.search(tag)
    if not m:
        return tag
    words = [w for w in _attr_value(m).split() if w.lower() != _LAZY_CLASS]
    if len(words) == len(_attr_value(m).split()):
        return tag
    if words:
        return tag[: m.start()] + 'class="' + " ".join(words) + '"' + tag[m.end():]
    return tag[: m.start()] + tag[m.end():]


def iter_chunk_elements(root) -> list:
    """统一的翻译块元素选择器（parser 与 translator 共用，保证顺序与数量一致）。"""
    out = []
    for el in root.find_all(BLOCK_TAGS):
        if el.find(BLOCK_TAGS):
            continue  # 只取最内层块
        if any(p.name in SKIP_TRANSLATE_TAGS for p in el.parents):
            continue
        if not el.decode_contents().strip():
            continue
        out.append(el)
    return out


def _extract_chunks(body: BeautifulSoup) -> list[dict]:
    """抽取最内层块级元素作为翻译块（含内联标签的 inner HTML）。"""
    chunks: list[dict] = []
    for el in iter_chunk_elements(body):
        inner = el.decode_contents().strip()
        text = el.get_text(" ", strip=True)
        chunks.append({
            "i": len(chunks),
            "tag": el.name,
            "html": inner,
            "text": text,
            "translate": needs_translation(text),
        })
    return chunks


def _repair_stray_list_content(body: Tag) -> None:
    """修复 PukiWiki #region 插件在列表项里输出的错序闭合。

    上游 HTML 偶见 `...<div class="rgn-content">...</div></li></ul></div></div><h2>`
    —— `</li></ul>` 出现在 region 的两个闭合 `</div>` 之前。浏览器会按容错规则视为
    列表先结束；但 lxml 会把后续所有正文（h2 / 表格 / 段落…）都当成该 <li> 的子节点，
    整段正文因此继承列表项缩进（实测 equipment/equipment-list 两页）。
    这里把该 <li> 内 rgn-container 之后的兄弟节点按原顺序挪回列表之后，恢复正确层级。

    仅当 trailing 里含 h1/h2/h3 等章节标题时才处理（正常列表项不会包含正文级标题），
    若列表本身嵌在更外层列表项内，则一路提升到最外层列表之后，避免仍继承外层 li 缩进。
    """
    for rgn in list(body.find_all("div", class_="rgn-container")):
        li = rgn.find_parent("li")
        if li is None:
            continue
        lst = li.find_parent(["ul", "ol"])
        if lst is None:
            continue
        node: Tag = rgn
        while node.parent is not None and node.parent is not li:
            node = node.parent
        if node.parent is not li:
            continue
        trailing = list(node.next_siblings)
        if not any(isinstance(n, Tag) and n.name in ("h1", "h2", "h3") for n in trailing):
            continue
        anchor: Tag = lst
        while True:
            outer_li = anchor.find_parent("li")
            if outer_li is None:
                break
            outer = outer_li.find_parent(["ul", "ol"])
            if outer is None:
                break
            anchor = outer
        for n in trailing:
            n.extract()
            anchor.insert_after(n)
            anchor = n


def parse_page_html(name: str, raw_html: str, slug_by_name: dict[str, str], pending_assets: dict[str, str]) -> tuple[str, list[dict]]:
    """解析单页：返回 (净化片段 HTML, 翻译块清单)。"""
    soup = BeautifulSoup(raw_html, "lxml")
    body = soup.select_one("#body")
    if body is None:
        log.warning("%s：未找到 #body，整页作为正文", name)
        body = soup.body or soup
    _rescue_body_tail(body)
    _repair_stray_list_content(body)
    # 评论救援必须在整文档层面做：部分页面的 pcomment 被原站渲染在 #body 之外
    # （如嵌于错位表格后，lxml 把评论推出 #body），仅处理 #body 会漏掉它们。
    _keep_pcomments(soup)
    _remove_table_edit_columns(body)
    _remove_chrome(body)
    _remove_rules_region(body)
    # 把 #body 之外的评论区移入 #body，确保进入片段（救援已在上面完成）。
    for pc in list(soup.find_all("div", class_="pcomment")):
        if pc.find_parent(id="body") is None:
            body.append(pc)
    _rewrite_links(body, slug_by_name)
    _rewrite_images(body, pending_assets)
    _fix_missing_char_icons(soup, body)
    chunks = _extract_chunks(body)
    fragment = body.decode_contents()
    return fragment, chunks


def _parsed_paths(entry: dict) -> tuple[str, str]:
    slug = entry["slug"]
    return f"{slug}.html", f"{slug}.chunks.json"


def _parse_one(args: tuple) -> tuple:
    """单页解析（可在独立进程运行，无共享可变状态）。

    返回 (name, ok, err, frag_rel, chunks_rel, fragment, chunks, index_entry, pending_delta)。
    """
    name, raw_path, e, slug_by_name = args
    local_pending: dict[str, str] = {}
    try:
        raw_text = raw_path.read_text(encoding="utf-8", errors="replace")
        fragment, chunks = parse_page_html(name, raw_text, slug_by_name, local_pending)
    except Exception as err:  # noqa: BLE001 - 单页失败不阻塞全局
        return (name, False, str(err), None, None, None, None, None, None)
    frag_rel, chunks_rel = _parsed_paths(e)
    index_entry = {
        "name": name,
        "slug": e["slug"],
        "category": e.get("category"),
        "mode": e.get("mode"),
        "rarity": e.get("rarity"),
        "fragment": frag_rel,
        "chunks": chunks_rel,
        "chunk_count": len(chunks),
        "translate_count": sum(1 for c in chunks if c["translate"]),
    }
    return (name, True, None, frag_rel, chunks_rel, fragment, chunks, index_entry, local_pending)


# ---- 链接重连：注册表变了，已解析片段也要跟着改指向（2026-11-25）----
# 症状（用户实测 equipment.html#content_13_3）：装备页明明已经抓了 raw、也生成了详情页，
# 列表页上却还是 `class="source-link"` 的原站外链，看起来"没镜像"。
# 根因不是抓取，而是 **解析跳过判据只看 raw 的 sha256**：
#   · `装備一覧` 的表来自 `#table(装備リスト, …)`，raw 自 2026-09-27 起没变过；
#   · 6 件装备是 2026-10-19 才登记进注册表的，而它的片段是 10-18 解析的；
#   · 于是片段里永远写着"未登记 → 外链"，且永远不重解析 ✗。
# 对策：用「注册表签名」当触发条件 —— 签名一变就扫一遍已解析片段，谁的 source-link
# 目标现在已在注册表里，就把该宿主页强制重解析（**零网络**，纯本地重写）。
_RELINK_STATE_FILE = config.DATA_DIR / "parsed" / "relink.json"
_SOURCE_LINK_A_RE = re.compile(r'<a\b[^>]*\bclass="[^"]*source-link[^"]*"[^>]*>', re.S)
_HREF_ATTR_RE = re.compile(r'\bhref="([^"]*)"')


def _effective_slug_map() -> "dict[str, str]":
    """页名 → slug：注册表 + tools/subpage_name_slug.json（静态子页映射）。"""
    slug_by_name = {e["name"]: e["slug"] for e in load_registry()}
    _subpage_map = config.ROOT / "tools" / "subpage_name_slug.json"
    if _subpage_map.exists():
        for _nm, _info in json.loads(_subpage_map.read_text(encoding="utf-8")).items():
            _sl = _info.get("slug") if isinstance(_info, dict) else _info
            if _sl and _nm not in slug_by_name:
                slug_by_name[_nm] = _sl
    return slug_by_name


def _registry_signature(slug_by_name: "dict[str, str]") -> str:
    h = hashlib.sha1()
    for name in sorted(slug_by_name):
        h.update(name.encode("utf-8"))
        h.update(b"\x1f")
        h.update(slug_by_name[name].encode("utf-8"))
        h.update(b"\x1e")
    return h.hexdigest()


def _read_relink_state() -> dict:
    try:
        return json.loads(_RELINK_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_relink_state(sig: str, pending: "set[str]") -> None:
    try:
        _RELINK_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _RELINK_STATE_FILE.write_text(json.dumps(
            {"registry_sig": sig, "pending": sorted(pending)}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError as e:
        log.warning("[重连] 状态文件写入失败（不影响本轮）：%s", e)


def _scan_stale_link_pages(slug_by_name: "dict[str, str]", index: dict) -> "list[str]":
    """扫已解析片段 → 仍把「现已登记」页写成 source-link 的宿主页名。"""
    out: "list[str]" = []
    for name, entry in index.items():
        frag = (entry or {}).get("fragment")
        if not frag or name not in slug_by_name:
            continue
        path = config.PARSED_JA_DIR / frag
        if not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "source-link" not in text:
            continue
        for a in _SOURCE_LINK_A_RE.finditer(text):
            m = _HREF_ATTR_RE.search(a.group(0))
            if m is None:
                continue
            tgt = href_to_page_name(m.group(1).replace("&amp;", "&"))
            if tgt and tgt in slug_by_name:
                out.append(name)
                break
    return out


def pending_relink_pages(slug_by_name: "dict[str, str] | None" = None) -> "set[str]":
    """待重连页集合（注册表签名没变就直接读状态文件，不重扫片段）。"""
    mp = slug_by_name if slug_by_name is not None else _effective_slug_map()
    sig = _registry_signature(mp)
    state = _read_relink_state()
    if state.get("registry_sig") == sig:
        return set(state.get("pending") or [])
    index_path = config.DATA_DIR / "parsed" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    pend = set(_scan_stale_link_pages(mp, index))
    if pend:
        log.info("[重连] 注册表已变化：%d 个已解析页仍把新登记页写成原站外链 → 强制重解析：%s",
                 len(pend), "、".join(sorted(pend)[:8]))
    _write_relink_state(sig, pend)
    return pend


def parse_all(pages: list[str] | None = None, force: bool = False,
              mark: bool = True) -> None:
    """解析全部快照 → data/parsed/ja/ 片段与文本块；更新 parsed 索引。

    `mark=False`（CLI `parse --no-mark`）：**不**写 manifest 里的 `parsed_sha256`。
    给「只产出 `data/pending_assets.json`、不参与本地解析状态」的调用方用 —— 目前是 CI。
    为什么必须有这个开关：`parsed_sha256` 是**本机**解析进度标记，判断式
    `frag 存在 且 parsed_sha256 == sha256 → 跳过重解析`（见下方断点续解析段）。
    CI 跑一遍 parse 就会把标记推进到**远端刚抓到的新 sha**，而 CI 机器上没有
    `data/parsed/`（不入库）—— 本地 pull 之后，frag 存在（内容是旧版 A）而
    标记已经是新版 B 的 sha → parse 静默跳过 → 站点继续用旧内容，
    且没有任何报错。CI 必须用 `--no-mark`。
    """
    config.ensure_dirs()
    entries = load_registry()
    if pages:
        wanted = set(pages)
        entries = [e for e in entries if e["name"] in wanted]
    slug_by_name = _effective_slug_map()
    manifest = Manifest()
    pending_assets: dict[str, str] = {}
    if (config.DATA_DIR / "pending_assets.json").exists():
        pending_assets = json.loads((config.DATA_DIR / "pending_assets.json").read_text(encoding="utf-8"))

    index_path = config.DATA_DIR / "parsed" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}

    # 链接重连：注册表变过 → 把「片段里仍写着外链、但目标现已登记」的宿主页纳入本轮重解析
    relink = set() if force else pending_relink_pages(slug_by_name)

    # 断点续解析：筛出需要处理的页（跳过不存在/已解析且未变更者），并预建目录防并发竞态
    targets = []
    skipped = 0
    for e in entries:
        name = e["name"]
        raw_path = config.RAW_DIR / page_filename(name)
        if not raw_path.exists():
            continue
        m = manifest.page(name)
        frag_rel, _ = _parsed_paths(e)
        frag_path = config.PARSED_JA_DIR / frag_rel
        raw_sha = (m or {}).get("sha256")
        ie = index.get(name) or {}
        up_to_date = False
        if (frag_path.exists() and not force and name not in relink
                and m and m.get("parsed_sha256") == m.get("sha256")):
            if "raw_sha" in ie:
                # 本地片段指纹必须与当前 raw 一致：manifest 的 parsed_sha256 会随
                # 另一台机器/CI 的提交来到本机，不能单独作为「本机已解析」的凭据
                # （2026-12-23：本机片段停 12-18，parsed_sha256 已被推到 12-23 → 静默跳过）。
                up_to_date = ie.get("raw_sha") == raw_sha
            else:
                # 旧版索引没有 raw_sha：退回片段/raw 的 mtime 比对，通过后补记指纹
                try:
                    up_to_date = raw_path.stat().st_mtime <= frag_path.stat().st_mtime
                except OSError:
                    up_to_date = False
                if up_to_date:
                    ie["raw_sha"] = raw_sha
                    index[name] = ie
        if up_to_date:
            skipped += 1
            continue
        targets.append((name, raw_path, e, slug_by_name))
        frag_path.parent.mkdir(parents=True, exist_ok=True)

    ok = failed = 0
    workers = max(1, round((os.cpu_count() or 4) * 0.8))  # 留约 20% CPU 不占满
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for name, ok_flag, err, frag_rel, chunks_rel, fragment, chunks, index_entry, local_pending in ex.map(_parse_one, targets):
            if not ok_flag:
                failed += 1
                log.error("解析失败 %s：%s", name, err)
                continue
            frag_path = config.PARSED_JA_DIR / frag_rel
            frag_path.write_text(fragment, encoding="utf-8")
            chunks_path = config.PARSED_JA_DIR / chunks_rel
            chunks_path.write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
            m = manifest.page(name)
            index_entry["raw_sha"] = (m or {}).get("sha256")
            index[name] = index_entry
            pending_assets.update(local_pending)
            relink.discard(name)
            m = manifest.page(name)
            if m and mark:
                m["parsed_sha256"] = m.get("sha256")
                manifest.data["pages"][name] = m
            ok += 1
            if ok % 50 == 0:
                log.info("已解析 %d 页…", ok)
    (config.DATA_DIR / "pending_assets.json").write_text(
        json.dumps(pending_assets, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    manifest.save()
    # 本轮的待重连页若仍有没解析成功的（缺 raw / 解析失败），保留给下一轮，别静默丢
    if relink:
        _write_relink_state(_registry_signature(slug_by_name), relink)
        log.warning("[重连] %d 页本轮未完成，留待下一轮：%s", len(relink), "、".join(sorted(relink)[:8]))
    log.info("解析完成：成功 %d，跳过 %d，失败 %d；待下载图片 %d（进程池 workers=%d）", ok, skipped, failed, len(pending_assets), workers)

    # 同源表格（2026-11-13）：同一张 `テーブル/xxx` 的多个宿主页（キャラクター一覧 ←
    # SSR/SR/R/NPC 页、レイド ← 各事件页）统一到权威表，并给表打 data-tbl-id 供 i18n
    # 层做「译文只留一份」。必须在全部页解析完之后跑（否则读到的还是旧表）。
    from . import table_sync

    ts = table_sync.sync_parsed()
    if ts["patched"]:
        log.info("[同源表格] 覆盖 %d 页：%s", len(ts["patched"]),
                 "、".join(f"{k}({len(v)})" for k, v in ts["patched"].items()))
    for row in ts["skipped"]:
        log.warning("[同源表格] 跳过 %s / %s：%s", row[0], row[1], row[2])
