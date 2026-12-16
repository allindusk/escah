"""「舉辦中活動」抽取：イベント一覧 页的「開催中イベント」区块 → 当期活动条目。

为什么单独成模块（2026-12-11）：
  · `registry.discover` 要**只登记当期活动**（用户要求：从今天起每期不落，历史活动不再回溯）；
  · `sitegen` 的首页「最新收录活动」要展示同一批条目的图 / 名 / 时间。
  两处必须共用同一份解析，否则会出现「登记了但首页没有」「首页有但点不进」这类对不上的状态。

区块结构（原站，实测 2026-12-11）：
    <h3>開催中イベント</h3>
    <p><a href="?イベント96_…" title="イベント96_…"><img data-src="attach2/…banner.jpg"></a><br />
       <a href="?イベント96_…" title="イベント96_…">＜復刻＞ＨＯ！ ＨＯ！ リベリオン</a><br />
       12/09 [水曜] 16:00 ～ 12/16 09:59</p>

所以：区块内每个 <p> 就是一张活动卡（图 + 展示名 + 期间）。标题一换（下一个 h3/h4）就结束，
天然把「開催予定」「過去のイベント」挡在外面 —— 这正是「只抓当期」的判据。
"""
from __future__ import annotations

import re
from urllib.parse import unquote

from bs4 import BeautifulSoup

from .logutil import get_logger

log = get_logger()

#: 活动总表页（导航页，已在注册表里，mode=watch）
EVENTS_PAGE = "イベント一覧"
#: 当期活动区块的标题（日文原文；改版时只需改这里）
SECTION_HEADING = "開催中イベント"

#: 活动页名形如「イベント96_ＨＯ！ ＨＯ！ リベリオン」「イベント12_レイドイベント『…』」
_EVENT_NAME_RE = re.compile(r"^イベント\s*\d+\s*[_＿]")

_WEEKDAY_ZH = {
    "月": "周一", "火": "周二", "水": "周三", "木": "周四",
    "金": "周五", "土": "周六", "日": "周日", "祝": "节假日",
}


def _clean(s: str) -> str:
    """压掉换行与全角空格，只留单空格。"""
    return re.sub(r"[\s\u3000]+", " ", (s or "")).strip()


def _is_event_href(href: str) -> bool:
    if not href or "cmd=" in href:
        return False
    return "?" in href


def _parse_block(p) -> "dict | None":
    """一个 <p> = 一张活动卡。拿不到可靠页名就返回 None（宁缺勿错）。"""
    links = [a for a in p.find_all("a") if _is_event_href(a.get("href", ""))]
    if not links:
        return None

    name = ""
    title = ""
    for a in links:
        t = (a.get("title") or "").strip()
        if t and _EVENT_NAME_RE.match(t):
            name = t
        text = _clean(a.get_text())
        if text and not title:
            title = text
    if not name:
        # 没有 title 属性时退回 href 解码（PukiWiki 的 ?ページ名 形式）
        for a in links:
            href = a.get("href", "")
            cand = unquote(href.split("?", 1)[-1].split("#", 1)[0]).replace("+", " ")
            if _EVENT_NAME_RE.match(cand):
                name = cand.strip()
                break
    if not name:
        return None

    banner = ""
    img = p.find("img")
    if img is not None:
        banner = (img.get("data-src") or img.get("src") or "").strip()
        if banner.startswith("data:"):
            banner = ""

    period = _clean(p.get_text(" "))
    if title:
        period = period.replace(title, " ")
    if name:
        period = period.replace(name, " ")
    period = _clean(period)
    period = re.sub(r"\bEDIT\b", " ", period)
    # 去掉残留的编辑图标文本/多余分隔
    period = _clean(period).strip("|｜")

    return {"name": name, "title": title or name, "banner": banner, "period": period}


def extract_ongoing(html: str) -> "list[dict]":
    """从 イベント一覧 页 HTML 抽「舉辦中」活动条目（保持原站出现顺序）。

    返回：[{name, title, banner, period}]，name 是**页面名**（注册表/抓取用它），
    title 是原站展示名（可能带＜復刻＞前缀），banner 是原站相对路径，period 是日文期间原文。
    """
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    body = soup.find(id="body") or soup

    head = None
    for h in body.find_all(re.compile(r"^h[1-6]$")):
        if SECTION_HEADING in _clean(h.get_text()):
            head = h
            break
    if head is None:
        log.warning("[events] 「%s」区块不存在（原站改版？）", SECTION_HEADING)
        return []

    items: "list[dict]" = []
    seen: "set[str]" = set()
    for el in head.next_elements:
        name = getattr(el, "name", None)
        if name in ("h1", "h2", "h3", "h4"):
            break  # 下一个标题 = 区块结束（開催予定 / 過去のイベント 都在后面）
        if name != "p":
            continue
        it = _parse_block(el)
        if not it or it["name"] in seen:
            continue
        seen.add(it["name"])
        items.append(it)
    return items


def period_zh(period: str) -> str:
    """期间中文化：`12/09 [水曜] 16:00 ～ 12/16 09:59` → `12/09（周三）16:00 ～ 12/16 09:59`。

    只改「星期写法」与全角冒号，**数字、时刻一律不动**（数值是硬规则）。
    """
    s = _clean(period)
    s = re.sub(r"\[([月火水木金土日祝])曜?\]", lambda m: f"（{_WEEKDAY_ZH.get(m.group(1), m.group(1))}）", s)
    # 原站偶有括号写错（如「（12/30]水曜]」），补一条兜底
    s = re.sub(r"（(\d{1,2}/\d{1,2})\]\s*([月火水木金土日祝])曜?\]",
               lambda m: f"（{m.group(1)}（{_WEEKDAY_ZH.get(m.group(2), m.group(2))}）", s)
    s = (s.replace("メンテナンス無し", "无维护").replace("メンテナンス有り", "有维护")
          .replace("メンテナンスなし", "无维护").replace("メンテナンスあり", "有维护"))
    s = s.replace("：", ":")
    # 括号两侧不留空格（中文排版），数字与时刻不动
    s = re.sub(r"\s*（", "（", s)
    s = re.sub(r"）\s*", "）", s)
    return s


def registered_slug(registry: "list[dict]", name: str) -> "str | None":
    """页名 → slug（首页卡片做站内跳转用）。"""
    for e in registry:
        if e.get("name") == name:
            return e.get("slug")
    return None
