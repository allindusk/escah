"""页面注册表与发现（discover）与 pages.yaml 读写。

三段发现（2026-10-19 定型）：
  Phase 1  MenuBar → 观察页：**只刷新已登记页**，绝不新增（左侧导航栏是站点骨架，人工维护）。
  Phase 2  角色目录（キャラクター一覧 SSR/SR/R 分区 + サポーター整页 + NPC 整页）
           → 角色详情页（category=character-detail）：**新增角色一律自动登记**。
  Phase 3  装备目录（装備一覧 / 超昂装備 / 装備リスト）→ 装备子页（category=subpage，
           slug=equip-NNN）：**新增装备一律自动登记**。
  两类自动增长页都**不进侧栏**（sitegen 跳过 character-detail / subpage），
  因此不会破坏「导航栏不自动新增」的约束。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote_plus, urljoin, urlparse

import yaml
from bs4 import BeautifulSoup

from . import config, imgx
from .logutil import get_logger

log = get_logger()

# 用户明确的第一阶段清单（观察页），按分类
NAV_CATEGORIES: dict[str, list[str]] = {
    "guide": ["序盤の手引き", "よくある質問", "小ネタ・小ワザ集", "ガチャ"],
    "character": [
        "キャラクター一覧", "SSR", "SR", "R", "サポーター", "NPC",
        "必殺技一覧", "固有効果一覧", "特殊属性一覧", "寝室シーン一覧",
        "原画別索引", "CV一覧", "実装履歴",
    ],
    "system": [
        "戦闘",
        "レイド", "レイドおすすめキャラ", "レイドバフ・デバフ別キャラ一覧", "レイド用編成例",
        "Bユニバース（強敵戦）", "広域戦", "マップリスト", "殲滅戦",
        "限界突破", "覚醒強化", "レベル上限UP",
        "宝箱", "交換所", "キャラクター交換所", "コレクション", "ショップ（VIPランク）",
    ],
    "equipment": ["装備一覧", "超昂装備", "アイテム一覧", "[初心者用]アイテム価値早見表"],
    "quest": [
        "メインストーリー", "全シナリオ実装順", "メインクエスト",
        "デイリークエスト", "ミッション一覧", "イベント一覧",
    ],
    # ⚠️ 2026-09-27 用户约束：**左侧导航栏不允许新增镜像页**。
    #    原先这里被加进了「ゲーム外企画」「事前登録特典」，但 `sitegen._write_sidebars` 对
    #    `misc`（以及 `guide`）是**按 registry 原顺序平铺**的 —— 只要注册表里多一条，
    #    左侧栏就必然多一项 ✗。允许新增的只有**不进侧栏**的类型（character-detail /
    #    subpage，见 sitegen 里 `if e.get("category") in ("character-detail", "subpage"): continue`），
    #    也就是用户说的"角色页、装备页那种不在导航栏的"。
    #    因此本清单只保留**既有**导航页；`discover` 也据此只刷新、不新增（见 discover() 的注释）。
    "misc": ["用語集", "俗語集", "Tips一覧"],
}

# 站点路由 slug 映射（观察页用英文 slug；角色详情页用日文名）
SLUG_MAP: dict[str, str] = {
    "序盤の手引き": "getting-started",
    "よくある質問": "faq",
    "小ネタ・小ワザ集": "tips-tricks",
    "ガチャ": "gacha",
    "キャラクター一覧": "characters",
    "SSR": "list-ssr",
    "SR": "list-sr",
    "R": "list-r",
    "サポーター": "list-supporter",
    "NPC": "list-npc",
    "寝室シーン一覧": "bedroom-scenes",
    "必殺技一覧": "skills",
    "固有効果一覧": "unique-effects",
    "特殊属性一覧": "special-attributes",
    "原画別索引": "artists",
    "CV一覧": "voice-actors",
    "実装履歴": "release-history",
    "戦闘": "battle",
    "レイド": "raid",
    "レイドおすすめキャラ": "raid-recommended",
    "レイドバフ・デバフ別キャラ一覧": "raid-buff-debuff",
    "レイド用編成例": "raid-formations",
    "Bユニバース（強敵戦）": "b-universe",
    "広域戦": "wide-battle",
    "マップリスト": "map-list",
    "殲滅戦": "annihilation",
    "限界突破": "limit-break",
    "覚醒強化": "awakening",
    "レベル上限UP": "level-cap",
    "宝箱": "treasure-box",
    "交換所": "exchange",
    "キャラクター交換所": "character-exchange",
    "コレクション": "collection",
    "ショップ（VIPランク）": "shop",
    "装備一覧": "equipment",
    "超昂装備": "super-equipment",
    "アイテム一覧": "items",
    "[初心者用]アイテム価値早見表": "item-value-guide",
    "メインストーリー": "main-story",
    "全シナリオ実装順": "scenario-order",
    "メインクエスト": "main-quest",
    "デイリークエスト": "daily-quest",
    "ミッション一覧": "missions",
    "イベント一覧": "events",
    "用語集": "glossary",
    "俗語集": "slang",
    "Tips一覧": "tips",
    # 「ゲーム外企画」「事前登録特典」的 slug 于 2026-09-27 连同 NAV_CATEGORIES 里的条目一并移除：
    # 它们是**导航页**（会出现在左侧栏），属于"不允许新增"的那一类（见 NAV_CATEGORIES 注释）。
}

# 菜单名称与实际页面名的差异修正（实测 wikiru 站点结构 2026-07）
ALIAS_MAP: dict[str, str] = {
    "マップリスト": "広域戦マップ/マップリスト",
    "[初心者用]アイテム価値早見表": "SandBox/アイテム価値早見表",
    "全シナリオ実装順": "テーブル/全ストーリー実装順",
    "レイドバフ・デバフ別キャラ一覧": "バフ・デバフ能力キャラ　一覧まとめ",
    "Bユニバース（強敵戦）": "Bユニバース",
    "ショップ（VIPランク）": "ショップ",
    "広域戦": "イベント50_広域戦",
    "殲滅戦": "イベント86_殲滅戦",
    "特殊属性一覧": "絞り込めるカテゴリ一覧",
}

# 排除规则（默认不抓；可在 pages.yaml 中把对应页 include 设为 true 显式开启）
EXCLUDE_PATTERNS = [
    r"^コメント/", r"^テーブル/", r"掲示板", r"^はじめに", r"編集者",
    r"寝室シーン", r"^MenuBar$", r"^SideBar$", r"^ヘッダ", r"^フッタ",
    r"練習", r"雛形", r"^InterWiki", r"^RecentChanges", r"^最近の更新",
    # 2026-10-19：自动登记扩容后必须挡住的两类
    #   ・テンプレート页（如「レイド_各ボステンプレート」）—— 是维基模板，不是攻略内容
    #   ・ゲーム外企画 —— 用户明确不镜像（跟攻略无关，且是导航页）
    r"テンプレート", r"^ゲーム外企画$",
]
_EXCLUDE_RE = [re.compile(p) for p in EXCLUDE_PATTERNS]

RARITY_SECTIONS = ("SSR", "SR", "R")
_HEADING_RE = re.compile(r"^h[1-6]$", re.I)

# ---- 自动增长的角色目录（2026-10-19 用户要求）----
# 「キャラクター一覧」只认 SSR/SR/R 三个分区（页面下方还混着 NPC/サポーター 表，不能全收）；
# 而「サポーター」「NPC」两页各自是**整张表都是角色**，行规则与角色一览相同（含头像的链接行），
# 只是没有稀有度分区 —— 因此按「整页所有 img 链接行」抽取，rarity 记成来源目录名。
CHAR_DIR_SECTIONS: "dict[str, tuple[str, ...] | None]" = {
    config.CHARLIST_PAGE: RARITY_SECTIONS,   # 分区限定
    "サポーター": None,                        # None = 整页
    "NPC": None,
}

# ---- 自动增长的子页目录（装备类）----
# 用户要求：装备类页面有新增就要新增。这里只吃「目录页正文里的站内链接」，
# 再经排除规则与已登记集合过滤；新增项按目录出现顺序分配 equip-NNN。
# 「装備リスト」是 2026-10-07 新增的总表页（由 `装備一覧` 链入，故同一轮即可登记并扫描）。
SUBPAGE_DIRS = ("装備一覧", "超昂装備", "装備リスト")

# ---- 自动增长的子页目录（非装备：B宇宙BOSS / 主线关卡 / 广域战地图）----
# 2026-11-25 用户要求：角色、装备、主线关卡、B宇宙BOSS，有新增都要抓 raw。
# 2026-12-18 用户要求：广域战地图也纳入镜像列表。`イベント50_広域戦` 的
# 「地图清单」按 `広域戦マップ/XXX` 链接到各张地图，新增地图沿用同一规律自动登记。
#
# 后两类此前**完全没有登记规则**（buniv-002 是手工加的），于是新页永远进不了 raw。
# 与 Phase 3 的差别：
#   · 目录页里混着大量角色/活动链接，**不能全收**，必须带名字过滤；
#   · slug 前缀独立编号（buniv-NNN / mq-NNN，接着已有最大号往下排）。
# 约束同前：subpage 类型**不进左侧栏**，导航骨架仍只由人工改。
AUTO_SUBPAGE_RULES: "tuple[dict, ...]" = (
    {
        "dir": "Bユニバース",
        "label": "B宇宙BOSS",
        "prefix": "buniv",
        "subgroup": "b-universe",
        "match": lambda n: n.endswith("（Bユニバース）"),
    },
    {
        "dir": "メインクエスト",
        "label": "主线关卡",
        "prefix": "mq",
        "subgroup": "main-quest",
        "match": lambda n: n.startswith("メインクエスト/"),
    },
    {
        "dir": "イベント50_広域戦",
        "label": "广域战地图",
        "prefix": "wide-map",
        "subgroup": "wide-battle",
        "match": lambda n: n.startswith("広域戦マップ/"),
    },
)

# 需要固定 slug 的目录页/特殊页（避免落进 equip-NNN 编号里，语义与链接都更清楚）
SPECIAL_SUBPAGE_SLUGS = {
    "装備リスト": "equipment-list",
}

# 单轮自动登记上限：防止原站结构一变就把上百个垃圾页拉进 data/raw（宁可少而准）
MAX_AUTO_REGISTER_PER_RUN = 120


def _is_excluded(name: str) -> bool:
    return any(r.search(name) for r in _EXCLUDE_RE)


def _norm(s: str) -> str:
    s = s.strip()
    for a, b in (("（", "("), ("）", ")"), ("・", ""), (" ", ""), ("　", "")):
        s = s.replace(a, b)
    return s.lower()


def _fallback_slug(name: str) -> str:
    return "p-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:10]


# ============================================================================
# 自动更新排除（用户 2026-09-27 指示）
# ----------------------------------------------------------------------------
# 原站有个别页面**永远读不出「最終更新日時」**：典型是反爬挑战页 `公式ヘルプ`
# （实测 manifest 里 `status=challenged`、`wiki_last_modified=None`、sha256 是空串哈希）。
# 后果有两个，都不小：
#   ① 每轮 `sync-stale` / `sync-recent` 都会把它探测一遍 → 报成"失败" → 再进礼貌重试
#      白跑一次：报告里长期挂着假失败，真正的失败被淹没 ✗；
#   ② 它的内容**早已镜像完成**（raw 172 KB、i18n 562 KB，站点照常渲染、也在左侧栏里），
#      我们并不需要它的"更新" —— 继续探测只是徒增请求与噪声。
# 用 `no_auto_update: true` 标记这类页：**站点上照常渲染**，但不进入任何自动抓取/探测流程。
# 与 `update` 里"跳过 status=challenged"的区别：那是**隐式**的、依赖当轮抓取结果；
# 本标记是**显式**的站点配置，且同时挡住 `fetch --force`（否则一次强制重抓会把
# 已经镜像好的快照换成挑战页提示，虽然有 is_challenge_page 兜底，但没必要冒险）。
# ============================================================================
AUTO_UPDATE_FLAG = "no_auto_update"


def is_auto_update(entry: dict) -> bool:
    """该镜像页是否参与自动更新（抓取 / 变更探测）。"""
    return not entry.get(AUTO_UPDATE_FLAG)


def auto_update_entries(pages: "list[dict] | None" = None) -> list[dict]:
    """过滤出参与自动更新的注册表条目（默认取整张注册表）。"""
    src = load_registry() if pages is None else pages
    return [e for e in src if is_auto_update(e)]


def load_registry() -> list[dict]:
    if not config.REGISTRY_FILE.exists():
        return []
    data = yaml.safe_load(config.REGISTRY_FILE.read_text(encoding="utf-8"))
    return data.get("pages", []) if data else []


def save_registry(pages: list[dict]) -> None:
    config.REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "pages": pages}
    config.REGISTRY_FILE.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def href_to_page_name(href: str) -> str | None:
    """把 PukiWiki 链接（?ページ名 / ./?ページ名 / 绝对 URL）解析为页面名，非页面链接返回 None。"""
    href = href.strip()
    name: str | None = None
    if href.startswith("./?"):
        name = unquote_plus(href[3:])
    elif href.startswith("?"):
        name = unquote_plus(href[1:])
    else:
        u = urlparse(href)
        base = urlparse(config.SOURCE_BASE)
        if u.netloc == base.netloc and u.path == base.path and u.query and "=" not in u.query:
            name = unquote_plus(u.query)
    if not name:
        return None
    name = name.split("#")[0].strip()
    if not name or "&" in name or "=" in name:
        return None
    return name


def extract_wiki_links(html: str) -> dict[str, str]:
    """从 HTML 抽取 PukiWiki 站内页面链接：{页面名: 链接文本}（排除 ?cmd= 类参数链接）。"""
    soup = BeautifulSoup(html, "lxml")
    links: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        name = href_to_page_name(a["href"])
        if name is not None:
            links.setdefault(name, a.get_text(strip=True))
    return links


def _resolve_name(want: str, norm_to_actual: dict[str, str]) -> str | None:
    """仅做归一化精确匹配；命名差异一律走 ALIAS_MAP（避免前缀误合并）。"""
    return norm_to_actual.get(_norm(want))


def _icon_exists(icon: str) -> bool:
    """注册表 icon（`img/<hash>.webp`）在本地图库里是否**已入库**。

    为什么需要：懒加载占位符算出的假哈希（如 560a481d94b94be2）一旦写进
    pages.yaml，`icon` 就被认为「已登记」而永不刷新 → 浮窗/表格头像永久 404。

    判据就是「文件存在」（大小为 0 视为损坏）。CI 的 checkout 不拉 LFS 内容，
    图是 130B 左右的指针文本 —— 指针存在即代表这张图**已下载并入库**，
    对「有没有这张图」的答案就是「有」，不该被自愈逻辑覆盖；真正没下载的图
    文件根本不存在，本轮就能被识别并用目录页快照纠正。
    """
    name = (icon or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name:
        return False
    path = config.ASSETS_IMG_DIR / name
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _img_local_name(src: str) -> str:
    """角色头像 → 站内相对路径 `img/<hash>.webp`；命名规则唯一实现在 imgx.local_path。"""
    return imgx.local_path(src)


def extract_char_rows(html: str,
                      sections: "tuple[str, ...] | None" = RARITY_SECTIONS) -> list[dict]:
    """从角色目录页抽角色行：[{name, rarity, icon}]。

    角色行 = <tr> 里含「带头像的链接」（头像链接同时是页面链接，同行给出名字与图标）。

    - `sections` 给定（默认 SSR/SR/R）→ 只收这些分区标题下的行。
      `キャラクター一覧` 必须走这条：该页下方还混着 NPC／サポーター 的表，
      不收分区就会把 55 个 NPC 当成 SSR/SR/R 角色一起收进来。
    - `sections=None` → 收整页所有行，rarity 记为空（`サポーター`／`NPC` 两页整表都是角色）。
    """
    soup = BeautifulSoup(html, "lxml")
    content = soup.select_one("#body") or soup.body or soup
    characters: list[dict] = []
    seen: set[str] = set()
    collect_all = sections is None
    rarity: str | None = None
    for el in content.descendants:
        tag = getattr(el, "name", None)
        if tag and _HEADING_RE.match(tag):
            if collect_all:
                continue
            text = re.sub(r"[^A-Za-z]", "", el.get_text(strip=True)).replace("edit", "")
            rarity = text if text in sections else None
        elif tag == "tr" and (collect_all or rarity):
            img_link = el.find("a", href=True, attrs={"title": True})
            if img_link is None:
                continue
            img = img_link.find("img")
            # 2026-12-16 用户明确：新角色「没有图标也应该登记」。
            # 原站刚加新角色行时，头像可能还没上传，原站会把头像位渲染成
            # 「File not found: "X_icon.png" at page "img"」的文字链接（无 <img>）。
            # 此时该行仍是有效角色行，照常登记、图标留空；但其它无图链接不认，
            # 避免把表格里的说明性链接当角色收进来。
            if img is None and "File not found" not in img_link.get_text(" ", strip=True):
                continue
            name = href_to_page_name(img_link["href"])
            if name is None or name in seen or _is_excluded(name):
                continue
            seen.add(name)
            # 懒加载（2026-11-13 实测 223/761 页）：原站 img 是
            # `<img class="lazyload" data-src="attach2/…png" src="data:image/gif;base64,…">`，
            # 只读 src 会拿到占位符 → 所有角色头像被算成同一个 hash
            # （charRefs.avatarHashes 从 447 掉到 67、浮窗头像全错）。
            # 真实地址在 data-src，故优先取它。
            #
            # 地址为空 / 仍是占位符时**不给 icon**（返回空串），绝不能拿它算哈希：
            # 空串会 urljoin 成站点根，占位符是同一段 data: URI —— 两者都会算出
            # 「所有这类角色共用的假文件名」，写进注册表后永久 404
            # （2026-11-13 实测 ハロウィンミヤビ / メイドハータン = img/560a481d94b94be2.webp）。
            src = ((img.get("data-src") or img.get("src") or "").strip()
                   if img is not None else "")
            if not src or src.startswith("data:"):
                src = ""
            characters.append({
                "name": name,
                "rarity": rarity or None,
                "icon": _img_local_name(src) if src else "",
            })
    return characters


def extract_characters(html: str) -> list[dict]:
    """兼容入口：`キャラクター一覧` 的 SSR/SR/R 分区角色（chara.py 与 sitegen 依赖）。"""
    return extract_char_rows(html, RARITY_SECTIONS)


def extract_content_links(html: str) -> list[str]:
    """目录页正文里的站内页面链接（按出现顺序去重，已过排除规则）。

    只用于「装备子页自动登记」：装备页在 `装備一覧`／`超昂装備` 里就是普通 <a>。
    """
    soup = BeautifulSoup(html, "lxml")
    content = soup.select_one("#body") or soup.body or soup
    out: list[str] = []
    for a in content.find_all("a", href=True):
        name = href_to_page_name(a["href"])
        if not name or _is_excluded(name) or name in out:
            continue
        out.append(name)
    return out


def _next_index(pages: "dict[str, dict]", prefix: str) -> int:
    """下一个可用的 `<prefix>-NNN` 编号（现有最大编号 +1；无则 001）。"""
    pat = re.compile(rf"{re.escape(prefix)}-(\d+)$")
    nums = [int(m.group(1)) for e in pages.values()
            if (m := pat.match(str(e.get("slug", ""))))]
    return (max(nums) + 1) if nums else 1


def _next_equip_index(pages: "dict[str, dict]") -> int:
    """下一个可用的 equip-NNN 编号（现有最大编号 +1；无则 001）。"""
    return _next_index(pages, "equip")


def _nav_names() -> "set[str]":
    """导航栏页名（含别名指向的真实页名）——这些**永不**自动登记，骨架只能人工改。"""
    out: "set[str]" = set()
    for names in NAV_CATEGORIES.values():
        for n in names:
            out.add(ALIAS_MAP.get(n, n))
    return out


# discover 复用"近期已验证快照"的时效窗（小时）。
# 语义：`manifest` 里该页的 `checked_at`/`fetched_at` 在这个窗口内 = 我们刚确认过它是最新版本，
# 再抓一次纯属重复请求。CI 里 `sync-recent` 与 `discover` 前后相差不到一分钟，必然命中；
# 本地隔天单独跑 `discover` 则超出窗口、正常联网刷新。取 24h 是为了让"同一天的多次运行"
# 也不重复抓 —— 镜像本身是周更，一天的滞后没有实际影响。
DISCOVER_REUSE_HOURS = 24


def _checked_recently(manifest, name: str, hours: int = DISCOVER_REUSE_HOURS) -> bool:
    """该页快照是否"近期已被确认是当前版本"（`checked_at` 或 `fetched_at` 任一够新）。

    只认 `status` 为 ok/missing 的条目：`challenged` / `error` 说明上次根本没拿到正文，
    raw 里是**更早**的内容，按"近期已验证"复用会把旧内容当新内容用。
    """
    e = (manifest.page(name) if manifest is not None else None) or {}
    if str(e.get("status") or "") not in ("ok", "missing"):
        return False
    for key in ("checked_at", "fetched_at"):
        ts = str(e.get(key) or "")
        if not ts:
            continue
        try:
            t = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - t <= timedelta(hours=hours):
            return True
    return False


def discover(offline: bool = False) -> None:
    """三段发现：MenuBar → 观察页（只刷新）；角色目录 → 角色详情页（自动新增）；
    装备目录 → 装备子页（自动新增）。详见模块顶部说明。

    `offline=True`：**完全不联网**，只读 data/raw 里已入库的快照，Phase 1 直接跳过
    （MenuBar 不入库）。用途：CI 把新 raw 抓好推回来后，本地立刻登记新页并解析，
    与「CI 抓 raw / 本地零网络重建」的分工一致。
    """
    from .fetcher import PoliteFetcher, fetch_and_record
    from .snapshot import Manifest, page_filename

    config.ensure_dirs()
    pages_by_name: dict[str, dict] = {p["name"]: p for p in load_registry()}
    manifest = Manifest()

    class _NoFetcher:
        def __enter__(self):
            return None

        def __exit__(self, *_a) -> bool:
            return False

    with (_NoFetcher() if offline else PoliteFetcher()) as f:
        def _page_text(name: str) -> "str | None":
            """取目录页正文：**先用已验证的现有快照**，实在没有再抓一次。

            ⚠️ 2026-12-01 用户反馈「sync-recent 抓过的页 discover 又抓一遍，多余」。
            旧的这一路是无条件 `f.get()` + `save_snapshot()`，问题有两层：
              ① 同一轮里目录页被抓两次（实测 6 个页面，多 6 次请求）；
              ② 第二次写入**只改 raw 不记 manifest**，于是 raw 与 manifest 不一致：
                 `parse` 的 `parsed_sha256 == sha256` 会以为"已解析"→ 静默用旧解析结果；
                 下一轮 `_judge` 又因 content_key 不一致判"变了"→ 再抓一次，形成无谓 churn。
            现在判据与动作全部收敛到统一实现：
              · `DISCOVER_REUSE_HOURS` 内被 fetched/checked 过 → 直接读 raw（**0 请求**）；
              · 否则 `fetcher.fetch_and_record()` 抓一次，raw 与 manifest **同时**更新。
            反爬挑战页由 `fetch_and_record` 拦下且不落盘（2026-11-28 那 9 个目录页被验证页
            覆盖的事故，根因也是这一路没有判断）。
            """
            p = config.RAW_DIR / page_filename(name)
            if offline or _checked_recently(manifest, name):
                if not p.exists():
                    log.warning("[discover] 缺少快照，跳过「%s」（offline=%s）", name, offline)
                    return None
                if not offline:
                    log.info("[discover] 「%s」沿用近期快照（已抓/已验），不再重复请求", name)
                return p.read_text(encoding="utf-8", errors="replace")
            if not fetch_and_record(f, manifest, name):
                return None
            manifest.save()          # 立刻落盘：抓了就必须记账，不能等最后一步
            if not p.exists():
                return None
            return p.read_text(encoding="utf-8", errors="replace")

        # ---- Phase 1: MenuBar → 观察页 ----
        menubar_text = "" if offline else _page_text(config.MENUBAR_PAGE)
        if offline:
            log.info("Phase 1: 离线模式跳过（MenuBar 不入库；导航页无需刷新）")
        else:
            log.info("Phase 1: 抓取 MenuBar 解析左侧导航…")
        links = extract_wiki_links(menubar_text or "")

        norm_to_actual: dict[str, str] = {}
        for name in links:
            norm_to_actual.setdefault(_norm(name), name)

        watch_count = 0
        skipped_new: list[str] = []
        # 离线模式不刷新导航页：没有 MenuBar 快照，硬刷会把 slug 退回哈希兜底
        for category, names in ([] if offline else NAV_CATEGORIES.items()):
            for want in names:
                want_resolved = ALIAS_MAP.get(want, want)
                actual = _resolve_name(want_resolved, norm_to_actual)
                if actual is None:
                    if want_resolved != want:
                        actual = want_resolved
                        log.info("「%s」按别名登记为「%s」", want, actual)
                    else:
                        actual = want
                # ⚠️ 2026-09-27 用户约束：**只刷新已登记的导航页，绝不新增**。
                #    上一版此处是 `entry = pages_by_name.get(actual, {})` —— 对未登记的
                #    MenuBar 页也会凭空建条目；而 `sitegen._write_sidebars` 对 `guide`/`misc`
                #    是"按 registry 原顺序平铺"，于是**注册表多一条 = 左侧导航栏多一项** ✗
                #    （实测就是这样混进了「ゲーム外企画」「事前登録特典」）。
                #    导航栏属于站点骨架，新增必须经人工确认（写进 pages.yaml）后才会被刷新；
                #    需要自动增长的只有不进侧栏的类型（character-detail / subpage，见 Phase 2）。
                if actual not in pages_by_name:
                    skipped_new.append(actual)
                    continue
                slug = SLUG_MAP.get(want) or SLUG_MAP.get(actual) or _fallback_slug(actual)
                entry = pages_by_name[actual]
                entry.update({
                    "name": actual,
                    "slug": slug,
                    "category": category,
                    "mode": "watch",
                })
                watch_count += 1
        log.info("Phase 1 完成：刷新观察页 %d 个", watch_count)
        if skipped_new:
            log.warning(
                "Phase 1 跳过 %d 个未登记的导航页（**不会**自动加入，避免左侧栏新增）——"
                "如确需镜像请人工确认后写入 %s：%s",
                len(skipped_new), config.REGISTRY_FILE.name, "、".join(skipped_new[:10]),
            )

        # ---- Phase 2: 角色目录（キャラクター一覧 / サポーター / NPC）→ 角色详情页 ----
        # 2026-10-19 用户要求：新增角色页一律自动登记，三张目录页同等对待。
        # 三者行规则相同，差别只在「要不要按稀有度分区限定」——见 CHAR_DIR_SECTIONS：
        #   ・キャラクター一覧：只收 SSR/SR/R 分区（下方还混着 NPC/サポーター 表）
        #   ・サポーター / NPC：整页都是角色，稀有度记为空、图标照收
        char_new = 0
        for dir_name, sections in CHAR_DIR_SECTIONS.items():
            label = "/".join(sections) + " 分区" if sections else "整页"
            log.info("Phase 2: 读取「%s」解析角色链接（%s）…", dir_name, label)
            text = _page_text(dir_name)
            if text is None:
                continue
            rows = extract_char_rows(text, sections)
            added = 0
            for c in rows:
                name = c["name"]
                entry = pages_by_name.get(name)
                if entry is None:
                    entry = {}
                    added += 1
                # 已登记的（多为 SSR/SR/R 正式角色）不覆盖稀有度/图标，只补缺
                entry.update({
                    "name": name,
                    "slug": entry.get("slug") or f"characters/{name}",
                    "category": "character-detail",
                    "mode": "static",
                })
                # 稀有度以「キャラクター一覧」的 SSR/SR/R 分区为权威：剧情 NPC / 支援者
                # 转正成抽卡角色时（实测 幻魔リシュリー 2026-11-25 由 NPC 变为期间限定 SSR），
                # 旧逻辑「已有 rarity 就不覆盖」会让她永远带 NPC 标签 → charRefs.json 的
                # noPopup 名单据此把她整站排除，名字/头像悬停都不弹角色浮窗。
                # 故允许正式稀有度覆盖非正式标签，并把头像换成角色一览页的抽卡版头像。
                formal_rarity = c.get("rarity") if sections else None
                if formal_rarity and entry.get("rarity") not in RARITY_SECTIONS:
                    entry["rarity"] = formal_rarity
                    if c.get("icon"):
                        entry["icon"] = c["icon"]
                # サポーター / NPC 两类没有稀有度分区，直接用目录名当分类标签
                # （角色数据 JSON 与浮窗的 rarity 字段据此显示「サポーター」「NPC」）
                elif not entry.get("rarity"):
                    entry["rarity"] = c.get("rarity") or dir_name
                # 图标：缺失、**或指向本地不存在的文件**时用目录页快照重算。
                # 2026-11-13：旧逻辑「已有 icon 就永不覆盖」让懒加载占位哈希
                # （img/560a481d94b94be2.webp）一旦入表就永久 404 —— discover 每轮都
                # 看到它、每轮都跳过。改为按「文件是否真实存在」判断，既能自愈，
                # 又不会在目录页数据抖动时乱改正常头像。
                if c.get("icon") and (not entry.get("icon") or not _icon_exists(entry["icon"])):
                    entry["icon"] = c["icon"]
                pages_by_name[name] = entry
            char_new += added
            log.info("Phase 2：%s 抽出 %d 行，新登记 %d", dir_name, len(rows), added)
        log.info("Phase 2 完成：新增角色详情页 %d 个（注册表累计 %d）", char_new, len(pages_by_name))

        # ---- Phase 3: 装备目录（装備一覧 / 超昂装備）→ 新增装备子页 ----
        # 用户要求：装备类页面有新增就要新增。装备页在目录页里只是普通 <a>，
        # 因此抽「正文所有站内链接」再过滤；新增项按目录出现顺序分配 equip-NNN。
        nav_names = _nav_names()
        equip_next = _next_equip_index(pages_by_name)
        sub_new = 0
        for dir_name in SUBPAGE_DIRS:
            log.info("Phase 3: 读取「%s」解析装备子页链接…", dir_name)
            text = _page_text(dir_name)
            if text is None:
                continue
            for name in extract_content_links(text):
                if name in pages_by_name or name in nav_names:
                    continue
                if sub_new >= MAX_AUTO_REGISTER_PER_RUN:
                    log.warning("Phase 3：已达单轮上限 %d，其余候选留待下轮：%s",
                                MAX_AUTO_REGISTER_PER_RUN, name)
                    break
                special = SPECIAL_SUBPAGE_SLUGS.get(name)
                slug = special or f"equip-{equip_next:03d}"
                if not special:
                    equip_next += 1
                pages_by_name[name] = {
                    "name": name,
                    "slug": slug,
                    "category": "subpage",
                    "subgroup": "equipment",
                    "mode": "static",
                }
                sub_new += 1
                log.info("Phase 3：新登记子页 %s → %s", name, slug)
        log.info("Phase 3 完成：新增装备子页 %d 个", sub_new)

        # ---- Phase 4: B宇宙BOSS / 主线关卡 / 广域战地图目录 → 新增子页 ----
        # 与 Phase 3 同款做法，但带名字过滤（目录页里混着角色/活动/攻略链接，不能全收）。
        for rule in AUTO_SUBPAGE_RULES:
            dir_name = rule["dir"]
            log.info("Phase 4: 读取「%s」解析%s链接…", dir_name, rule["label"])
            text = _page_text(dir_name)
            if text is None:
                log.warning("Phase 4：拿不到「%s」的正文（raw 过期或抓取失败）→ 本轮跳过", dir_name)
                continue
            nxt = _next_index(pages_by_name, rule["prefix"])
            added = 0
            for name in extract_content_links(text):
                if not rule["match"](name):
                    continue
                if name in pages_by_name or name in nav_names:
                    continue
                if added >= MAX_AUTO_REGISTER_PER_RUN:
                    log.warning("Phase 4：%s 已达单轮上限 %d，其余候选留待下轮：%s",
                                rule["label"], MAX_AUTO_REGISTER_PER_RUN, name)
                    break
                slug = f"{rule['prefix']}-{nxt:03d}"
                nxt += 1
                pages_by_name[name] = {
                    "name": name,
                    "slug": slug,
                    "category": "subpage",
                    "subgroup": rule["subgroup"],
                    "mode": "static",
                }
                added += 1
                log.info("Phase 4：新登记%s %s → %s", rule["label"], name, slug)
            log.info("Phase 4：%s 新增 %d 个", rule["label"], added)

        # ---- Phase 5: 活动页（**只登记当期**，历史活动不回溯）----
        # 用户要求（2026-12-11）：从今天起每一期新活动都要镜像，过往活动不用补抓。
        # 判据来自 イベント一覧 的「開催中イベント」区块本身（见 events.py）：
        # 该区块只有当期活动，区块一结束就是「開催予定」「過去のイベント」——
        # 所以"只收这个区块"= "只收当期"，不需要维护任何日期表。
        # 新页照旧不进左侧栏（category=subpage），入口是活动一览页里的原站链接。
        from . import events as events_mod

        log.info("Phase 5: 读取「%s」解析当期活动链接…", events_mod.EVENTS_PAGE)
        text = _page_text(events_mod.EVENTS_PAGE)
        if text is None:
            log.warning("Phase 5：拿不到「%s」的正文（raw 缺失或抓取失败）→ 本轮跳过",
                        events_mod.EVENTS_PAGE)
        else:
            nxt = _next_index(pages_by_name, "event")
            added = 0
            for it in events_mod.extract_ongoing(text):
                name = it["name"]
                if name in pages_by_name or name in nav_names:
                    continue
                if added >= MAX_AUTO_REGISTER_PER_RUN:
                    log.warning("Phase 5：已达单轮上限 %d，其余候选留待下轮：%s",
                                MAX_AUTO_REGISTER_PER_RUN, name)
                    break
                pages_by_name[name] = {
                    "name": name,
                    "slug": f"event-{nxt:03d}",
                    "category": "subpage",
                    "subgroup": "event",
                    # watch：活动页在举办期内会持续更新（掉率、追加情报），要跟上增量
                    "mode": "watch",
                }
                # 首页卡片要用展示名/期间；写进注册表便于「历史活动不重抓」时仍能展示旧卡片
                pages_by_name[name]["event_title"] = it["title"]
                pages_by_name[name]["event_period"] = it["period"]
                added += 1
                nxt += 1
                log.info("Phase 5：新登记当期活动 %s → event-%03d（%s）",
                         name, nxt - 1, it["title"])
            log.info("Phase 5 完成：当期活动新增 %d 个（历史活动不登记）", added)

    # 注册表顺序即数据统计/侧栏顺序：保持既有顺序，新条目追加在后（不重排）
    save_registry(list(pages_by_name.values()))
    log.info("注册表已写入 %s（共 %d 页）", config.REGISTRY_FILE, len(pages_by_name))
