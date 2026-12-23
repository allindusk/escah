"""角色详情页结构化提取：六个信息区 → data/parsed/characters/<name>.json（悬浮窗数据源）。

提取为通用行结构（th/td 单元格序列），不假设各角色页面版式完全一致；
缺失的信息区直接省略。文本保持日文原文，中文由翻译流水线补写 zh 字段。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from bs4 import BeautifulSoup

from . import config
from .logutil import get_logger
from .parser_puki import needs_translation, safe_id
from .registry import extract_characters, load_registry
from . import char_names, i18n
from .retain import is_retain_label, normalize_label
from .snapshot import page_filename

log = get_logger()

SECTION_KEYS = ("プロフィール", "入手方法", "基本ステータス", "詳細ステータス", "必殺技", "固有効果")
# 只有正式卡（SSR/SR/R）参与角色浮窗；支援者/NPC 等既不触发浮窗，也不生成 JSON，
# 避免每次构建白跑提取与回填。
POPUP_RARITIES = ("SSR", "SR", "R")

# ---------------------------------------------------------------------------
# 浮窗字段白名单（唯一规则源）
# 原站 wiki 改版会新增/改名/重排表格单元格。浮窗只接收这里登记过的行标签和列，
# 未登记的一律不进 JSON —— 这样原站加字段时浮窗格式不会跟着变乱。
# 匹配前统一归一化（NFKC、去空白、去尾部冒号），带括注的变体按括号前主名匹配，
# 例如「CV（声優）」「フレーバーテキスト(サポーター【正月ver】)」。
# ---------------------------------------------------------------------------
PROFILE_FIELDS: tuple[str, ...] = (
    "名前", "本名", "レアリティ", "通常攻撃", "所属勢力", "特殊属性", "CV", "イラスト",
)
# 只列浮窗真正要展示的子标题块；SDキャラ 不展示，不进白名单（前端旧过滤仍保留作兜底）
PROFILE_SUBHEADERS: tuple[str, ...] = ("フレーバーテキスト",)
BASIC_STATUS_COLUMNS: tuple[str, ...] = (
    "レベル", "スタミナ", "攻撃力", "防御力", "魔法力", "魔法抵抗力",
)
# 詳細ステータス：固定顺序（每行两对：标签+值）。别名只影响匹配/排序，
# 显示仍保留原标签格文本（如 回避値/回避率）。
DETAIL_STATUS_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("命中力", ("命中力",)),
    ("回避力", ("回避力", "回避値", "回避率")),
    ("連撃率", ("連撃率",)),
    ("反撃率", ("反撃率",)),
    ("スタン発動率", ("スタン発動率",)),
    ("スタン抵抗率", ("スタン抵抗率",)),
    ("移動速度", ("移動速度",)),
    ("出撃速度", ("出撃速度",)),
    ("行動速度", ("行動速度",)),
    ("必殺充填量", ("必殺充填量",)),
)
SKILL_COLUMNS: tuple[str, ...] = ("名称", "効果")

# 「值保留日文原名」的行标签名单统一在 retain.py（本文件、i18n.char_fill_all、
# i18n.render_locale、前端浮窗共用一份），此处不再维护第二份字符串表。
# 注意：名单只约束**值**；标签格永远按词表翻译（CV→声优）。

# 私用区哨兵：用于把 <br> 先替换为占位符，get_text 后再切回换行，
# 从而在收拢空白的同时保留原始 <br> 换行（必殺技/固有効果 多为多行文本）。
_BR_SENTINEL = "\uE000"


def _cell_text(c) -> str:
    """提取单元格文本：保留 <br> 换行（切为多行），逐行收拢多余空白。

    此前用 c.get_text(" ", strip=True) 会把 <br> 也当空白吞掉，导致必殺技/
    固有効果 里本应分两行的文本被合并成一行；浮窗与详情页表现不一致。
    """
    for br in c.find_all("br"):
        br.replace_with(_BR_SENTINEL)
    raw = c.get_text(" ", strip=True)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.split(_BR_SENTINEL)]
    return "\n".join(ln for ln in lines if ln)


def _section_key_of(text: str) -> str | None:
    """表头文本 → 信息区 key。只认**整段表头**：key 本身，或 key 后紧跟括号说明。

    不能再用宽松的 startswith(key)：ボイス 表里的行标签「必殺技1」「固有効果発動1」
    也满足 startswith，会被当成整段表头，于是整段抓到的是一排空的ボイス行，
    浮窗里就出现空白的「必殺技 / 固有效果」块（2026-12 排查：17 个角色）。
    """
    for key in SECTION_KEYS:
        if text == key:
            return key
        if text.startswith(key) and text[len(key)] in ("(", "（"):
            return key
    return None


def _extract_release_dates() -> dict[str, str]:
    """从「キャラクター一覧」解析后的 ja 页前 3 个表（SSR/SR/R）提取 角色名→実装日。

    读 data/parsed/ja/characters.html（parse_all 已先于本函数生成）。
    各表表头相同，実装日列位于第 24 列（索引 23），SR/R 表索引为 22。
    sitegen 解析时已把源站混在実装日单元格里的「常設交換/主线加入」等说明
    规范为纯日期（YYYY/MM/DD）或留空，故此处取到的值直接是规范日期。
    """
    path = config.PARSED_JA_DIR / "characters.html"
    if not path.exists():
        return {}
    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "lxml")
    tables = soup.find_all("table")
    out: dict[str, str] = {}
    for ti in range(min(3, len(tables))):
        ths = [th.get_text("", strip=True) for th in tables[ti].find_all("th")]
        if "実装日" not in ths:
            continue
        idx = ths.index("実装日")
        for r in tables[ti].find_all("tr")[1:]:
            tds = r.find_all("td")
            if len(tds) <= idx:
                continue
            name = tds[1].get_text("", strip=True)
            if not name or name in out:
                continue
            out[name] = tds[idx].get_text("", strip=True)
    return out


def _label_base(text: str) -> str:
    """白名单匹配用：归一化后去掉末尾括注。"""
    s = normalize_label(text)
    i = s.find("(")
    return s[:i] if i >= 0 else s


def _cell_to_dict(c, row_keep_ja: bool) -> dict | None:
    """单个 th/td → 浮窗单元格；纯图片格（立绘）返回 None。"""
    text = _cell_text(c)
    has_img = c.find("img") is not None
    if has_img and not text:
        return None  # 立绘单元格不进入悬浮窗（纯文本要求）
    is_head = c.name == "th"
    cell = {"h": is_head, "t": text}
    if c.get("colspan"):
        cell["cs"] = int(c["colspan"])
    if c.get("rowspan"):
        cell["rs"] = int(c["rowspan"])
    if needs_translation(text):
        cell["tr"] = True
    # 每个单元格独立求译文，zh 必须在本格重新赋值：此前它只在
    # 「非保留行」分支里被赋值，保留行（本名/CV/插画）会直接沿用上一格
    # 的中文，导致「特殊属性=情人节」串到 CV 标签上（全站 100+ 角色）。
    # 保留行只锁「值」不锁「标签」：标签仍按词表译（CV→声优），
    # 标签格额外走站点术语兜底（フレーバーテキスト 等）。
    zh: "str | None" = None
    if is_head:
        zh = i18n.char_label_zh(text)
    elif not row_keep_ja:
        zh = i18n.char_cell_zh(text)
    if zh:
        cell["zh"] = zh
    return cell


def _filter_profile_rows(rows: list[list[dict]]) -> list[list[dict]]:
    """プロフィール：只保留白名单字段行（标签+1 个值格）及其子标题块。"""
    fields = {_label_base(x) for x in PROFILE_FIELDS}
    subs = {_label_base(x) for x in PROFILE_SUBHEADERS}
    out: list[list[dict]] = []
    sub_pending = False
    for row in rows:
        hi = next((i for i, c in enumerate(row) if c.get("h")), None)
        if hi is None:
            if sub_pending and len(row) == 1 and not row[0].get("h"):
                out.append(row)
            sub_pending = False
            continue
        label = _label_base(row[hi].get("t", ""))
        tail = row[hi:]
        sub_pending = False
        if label in fields:
            # 固定 2 格：标签 + 1 个值格。标签前面的非白名单格（如原站把
            # 立绘/附件报错格塞到行首）和后面多出的格都不进入浮窗。
            if len(tail) >= 2 and not tail[1].get("h"):
                out.append(tail[:2])
        elif label in subs and len(tail) == 1:
            out.append(tail)
            sub_pending = True
    return out


def _filter_howto_rows(rows: list[list[dict]]) -> list[list[dict]]:
    """入手方法：只认第一条单格正文（原站改版新增的行/列不进入浮窗）。"""
    for row in rows:
        if len(row) == 1 and not row[0].get("h"):
            return [row]
    return []


def _filter_basic_rows(rows: list[list[dict]]) -> list[list[dict]]:
    """基本ステータス：按表头白名单取列，列顺序固定；新增列/非法行丢弃。"""
    header_idx = next((i for i, r in enumerate(rows) if any(c.get("h") for c in r)), None)
    if header_idx is None:
        return []
    header = rows[header_idx]
    by_label: dict[str, int] = {}
    for i, c in enumerate(header):
        if not c.get("h"):
            continue
        lab = _label_base(c.get("t", ""))
        if lab and lab not in by_label:
            by_label[lab] = i
    cols = [
        (_label_base(name), by_label[_label_base(name)])
        for name in BASIC_STATUS_COLUMNS
        if _label_base(name) in by_label
    ]
    if not cols:
        return []
    level_src = next((src for name, src in cols if name == "レベル"), None)
    out = [[header[src] for _name, src in cols]]
    for r in rows[header_idx + 1:]:
        if any(c.get("h") for c in r):
            continue
        if len(r) <= max(src for _name, src in cols):
            continue
        if level_src is not None and not re.match(r"^\s*\d", r[level_src].get("t", "")):
            continue
        out.append([r[src] for _name, src in cols])
    return out


def _filter_detail_rows(rows: list[list[dict]]) -> list[list[dict]]:
    """詳細ステータス：白名单字段按固定顺序输出，每行两组「标签+值」。"""
    alias_to_canon: dict[str, str] = {}
    for canon, aliases in DETAIL_STATUS_FIELDS:
        for a in aliases:
            alias_to_canon[_label_base(a)] = canon
    found: dict[str, list[dict]] = {}
    for r in rows:
        i = 0
        while i < len(r):
            c = r[i]
            canon = alias_to_canon.get(_label_base(c.get("t", ""))) if c.get("h") else None
            if canon and i + 1 < len(r) and not r[i + 1].get("h"):
                if canon not in found:
                    found[canon] = [c, r[i + 1]]
                i += 2
                continue
            i += 1
    ordered = [found[canon] for canon, _aliases in DETAIL_STATUS_FIELDS if canon in found]
    out: list[list[dict]] = []
    for i in range(0, len(ordered), 2):
        row: list[dict] = []
        for pair in ordered[i:i + 2]:
            row.extend(pair)
        out.append(row)
    return out


def _filter_skill_rows(rows: list[list[dict]]) -> list[list[dict]]:
    """必殺技 / 固有効果：按表头定位「名称/効果」两列并固定顺序，多余列丢弃。"""
    wanted = {_label_base(x): pos for pos, x in enumerate(SKILL_COLUMNS)}
    header_idx = next(
        (i for i, r in enumerate(rows) if len(r) >= 2 and all(c.get("h") for c in r)),
        None,
    )
    if header_idx is None:
        return []
    header = rows[header_idx]
    by_pos: dict[int, int] = {}
    for i, c in enumerate(header):
        pos = wanted.get(_label_base(c.get("t", "")))
        if pos is not None and pos not in by_pos:
            by_pos[pos] = i
    if len(by_pos) < len(SKILL_COLUMNS):
        return []
    idxs = [by_pos[pos] for pos in range(len(SKILL_COLUMNS))]
    out = [[header[i] for i in idxs]]
    for r in rows[header_idx + 1:]:
        if any(c.get("h") for c in r):
            continue
        if len(r) <= max(idxs):
            continue
        out.append([r[i] for i in idxs])
    return out


def _filter_section_rows(section_key: str, rows: list[list[dict]]) -> list[list[dict]]:
    if section_key == "プロフィール":
        return _filter_profile_rows(rows)
    if section_key == "入手方法":
        return _filter_howto_rows(rows)
    if section_key == "基本ステータス":
        return _filter_basic_rows(rows)
    if section_key == "詳細ステータス":
        return _filter_detail_rows(rows)
    if section_key in ("必殺技", "固有効果"):
        return _filter_skill_rows(rows)
    return []


def _rows_to_cells(trs, section_key: str) -> list[list[dict]]:
    """把 <tr> 序列转成浮窗行结构；遇到下一个信息区表头即停止。

    转成通用单元格后按 `section_key` 的字段白名单过滤，未知行/列不会进入浮窗。
    """
    raw_rows: list[list[dict]] = []
    for r in trs:
        # 遇到下一个信息区表头则结束
        r_ths = r.find_all("th", recursive=False)
        if any(_section_key_of(t.get_text(strip=True)) for t in r_ths):
            break
        # 表头为「本名 / CV / イラスト（イラストレーター）」的行：值是固有名词，
        # 项目要求保留日文原名，**值不注入中文**（角色页、角色浮窗、前端共用
        # retain.is_retain_label 这一份名单）。
        row_label = r_ths[0].get_text(strip=True) if r_ths else ""
        if not row_label:
            cells_all = r.find_all(["th", "td"], recursive=False)
            row_label = _cell_text(cells_all[0]) if cells_all else ""
        row_keep_ja = is_retain_label(row_label)
        cells: list[dict] = []
        for c in r.find_all(["th", "td"], recursive=False):
            cell = _cell_to_dict(c, row_keep_ja)
            if cell is not None:
                cells.append(cell)
        if cells:
            raw_rows.append(cells)
    return _filter_section_rows(section_key, raw_rows)


def _section_table(body, key: str):
    """返回该信息区表头所在的 <table>（按严格表头匹配）。"""
    for th in body.find_all("th"):
        if _section_key_of(th.get_text(strip=True)) == key:
            return th.find_parent("table")
    return None


def _recover_titleless_effect(body, sections: dict) -> None:
    """兜底：个别页面（如 ビートボンデージ・ハザクラ）的固有效果表漏写了标题行，
    表头直接是「名称 / 効果」，按表头文字找不到 → 整段丢失，浮窗只剩空白色块。

    判定：必殺技 已识别，且它**后面紧邻**的那张表表头正是「名称 / 効果」。
    """
    btable = _section_table(body, "必殺技")
    if btable is None:
        return
    tables = body.find_all("table")
    try:
        start = tables.index(btable) + 1
    except ValueError:
        return
    for table in tables[start:start + 2]:
        trs = table.find_all("tr")
        if not trs:
            continue
        head = [c.get_text(strip=True) for c in trs[0].find_all(["th", "td"], recursive=False)]
        if head[:2] != ["名称", "効果"]:
            return
        # 这张表自己就以「名称 / 効果」为表头行，整表转行（与其他角色的固有效果
        # 分段结构一致：表头行 + 数据行）。
        rows = _rows_to_cells(trs, "固有効果")
        if rows:
            sections["固有効果"] = {"label": "固有効果", "rows": rows}
        return


def extract_character(name: str, raw_html: str) -> dict | None:
    """从角色详情页提取六个信息区。返回 None 表示结构不匹配。"""
    soup = BeautifulSoup(raw_html, "lxml")
    body = soup.select_one("#body")
    if body is None:
        return None

    sections: dict[str, dict] = {}
    for th in body.find_all("th"):
        th_text = th.get_text(strip=True)
        key = _section_key_of(th_text)
        if key is None:
            # 部分角色页「基本情報」表直接以「名前」开头，没有显式「プロフィール」表头列。
            # 把整张基本情報表归为 プロフィール 模块（含 フレーバーテキスト 人物档案文字），
            # 否则该角色浮窗的「人物档案」模块会整块缺失。
            if th_text == "名前" and "プロフィール" not in sections:
                key = "プロフィール"
            else:
                continue
        if key in sections:
            continue
        tr = th.find_parent("tr")
        table = th.find_parent("table")
        if tr is None or table is None:
            continue
        rows = table.find_all("tr")
        try:
            start = next(i for i, r in enumerate(rows) if r is tr)
        except StopIteration:
            continue
        # 「名前」直接开头的表：th 所在行本身就是数据首行（名前/本名/…），需包含；
        # 常规表：th=プロフィール 是标题行，数据从下一行开始。
        first_is_data = key == "プロフィール" and th_text == "名前"
        out_rows = _rows_to_cells(rows[start + (0 if first_is_data else 1):], key)
        sections[key] = {"label": ("プロフィール" if key == "プロフィール" and th_text != "プロフィール" else th.get_text(strip=True)), "rows": out_rows}

    _recover_titleless_effect(body, sections)

    if not sections:
        return None
    return {"name": name, "sections": sections}


# 依赖这些字段存在，缺任一即视为「历史产物」需要重建（如早期版本没有 release_date）
_REQUIRED_FIELDS = ("rarity", "icon", "name_zh", "release_date")


def _stale_kind(out_path: Path, raw_path: Path, deps: "list[Path]") -> "str | None":
    """增量判断：返回 'full'（须重解析正文）/ 'meta'（只刷新元信息）/ None（最新）。

    旧逻辑是「文件存在且未 force 就跳过」，后果是：源站角色页更新、一览页快照刷新
    （icon/実装日）、glossary/names.yaml 译名订正、以及缺失字段的补齐，全都不会生效，
    必须人工跑 `parse --force`。故改为按依赖判断，但**区分两种依赖**（2026-12-12）：

      - 角色自己的 raw 页更新 / 输出缺失 / 输出损坏 / 缺关键字段 → 'full'，重解析正文；
      - 仅共享依赖（キャラクター一覧 快照、names.yaml、characters_generated.yaml）更新
        → 'meta'，只重算 icon / 実装日 / name_zh / rarity，不碰正文。

    为什么必须分开：共享依赖一变（每周抓取都会刷新一览页快照，git 拉取也会改 mtime），
    旧逻辑会把 459 个角色全部重解析一遍——实测约 4 分钟，而产物与仓库逐字节相同，
    纯属白跑。'meta' 路径是 459 次小 JSON 读改写，秒级完成。
    """
    if not out_path.exists():
        return "full"
    try:
        out_m = out_path.stat().st_mtime
    except OSError:
        return "full"
    try:
        if raw_path.exists() and raw_path.stat().st_mtime > out_m:
            return "full"
    except OSError:
        pass
    try:
        data = json.loads(out_path.read_text(encoding="utf-8"))
    except Exception:
        return "full"
    if any(k not in data for k in _REQUIRED_FIELDS):
        return "full"
    for p in deps:
        try:
            if p.exists() and p.stat().st_mtime > out_m:
                return "meta"
        except OSError:
            continue
    return None


def extract_all_characters(force: bool = False) -> None:
    """批量提取全部角色详情页 → data/parsed/characters/*.json。

    默认增量：只重解析「输出缺失 / 源文件更新 / 字段不全」的角色（见 _needs_update），
    force=True 则全量重建。zh 字段在此只做 glossary 精确匹配，块级整句译文由
    i18n.char_fill_all() 补齐——故调用顺序必须是：本函数 → char_fill_all。
    """
    config.ensure_dirs()
    # 先把 characters.yaml 拼出的角色名表刷新一遍（内容不变则不写盘）。
    # 它既是下面 name_zh 的唯一来源，也是 deps 的 mtime 依据；漏跑就会出现
    # 「characters.yaml 加了新角色、生成表没跟上、浮窗只剩日文名」（2026-12-05 聖夜ヴィアール）。
    if char_names.regenerate():
        i18n.reload_name_glossary()
    entries = [
        e for e in load_registry()
        if e.get("category") == "character-detail" and e.get("rarity") in POPUP_RARITIES
    ]
    # 清理非浮窗角色（支援者/NPC 等）的历史 JSON：既不触发浮窗也不应继续留在产物里
    keep_files = {f"{safe_id(e['name'])}.json" for e in entries}
    removed = 0
    for p in config.PARSED_CHAR_DIR.glob("*.json"):
        if p.name not in keep_files:
            try:
                p.unlink()
                removed += 1
            except OSError as err:
                log.warning("清理旧角色数据失败 %s：%s", p.name, err)
    if removed:
        log.info("清理非浮窗角色数据：%d 个（仅保留 %s）", removed, "/".join(POPUP_RARITIES))
    charlist_raw = config.RAW_DIR / page_filename(config.CHARLIST_PAGE)
    # 增量依赖：这些文件比输出新时，对应角色必须重解析
    # （一览页快照 → icon/実装日；names.yaml / characters_generated.yaml → name_zh 译名）
    deps: "list[Path]" = []
    if charlist_raw.exists():
        deps.append(charlist_raw)
    # 実装日来自解析后的 ja/characters.html（不是 raw 大表），它更新时也要刷新元信息，
    # 否则只重解析了页面却没同步到角色 JSON（2026-12-23 新 SSR 实装日为空即此因）。
    charlist_ja = config.PARSED_JA_DIR / "characters.html"
    if charlist_ja.exists():
        deps.append(charlist_ja)
    for yml in ("names.yaml", "characters_generated.yaml"):
        p = config.ROOT / "glossary" / yml
        if p.exists():
            # 生成表由 tools/gen_char_names.py 产出；漏挂它会出现「i18n 已用新名、
            # 角色 JSON 的 name_zh 还是旧名」的三处不一致（浮窗名/标题/charRefs）。
            deps.append(p)

    # 第一遍只比 mtime 与字段完整性（不解析任何 HTML）→ 无变化时构建零开销
    todo: "list[tuple[str, Path, Path, dict]]" = []
    meta_only: "list[tuple[str, Path, Path, dict]]" = []
    for e in entries:
        name = e["name"]
        raw_path = config.RAW_DIR / page_filename(name)
        if not raw_path.exists():
            continue
        out_path = config.PARSED_CHAR_DIR / f"{safe_id(name)}.json"
        kind = "full" if force else _stale_kind(out_path, raw_path, deps)
        if kind == "full":
            todo.append((name, raw_path, out_path, e))
        elif kind == "meta":
            meta_only.append((name, raw_path, out_path, e))
    if not todo and not meta_only:
        log.info("角色浮窗数据均为最新（%d 个，无需重提取）", len(entries))
        return

    # 头像本地名（img/<sha256>）以当前命名规则从「キャラクター一覧」快照重算，
    # 修正 pages.yaml 中残留的旧命名（attach2/<hex>）导致浮窗头像 404 的问题。
    icon_map: dict[str, str] = {}
    release_map: dict[str, str] = {}
    if charlist_raw.exists():
        try:
            for c in extract_characters(charlist_raw.read_text(encoding="utf-8", errors="replace")):
                icon_map[c["name"]] = c["icon"]
        except Exception as err:  # noqa: BLE001
            log.warning("重算角色头像本地名失败：%s", err)
        # 从「キャラクター一覧」解析后的 ja 页前 3 个表（SSR/SR/R）的「実装日」列
        # 提取 角色名→実装日 映射，写入角色 JSON 供浮窗「人物档案」展示。
        # 必须用解析后的 ja/characters.html（sitegen 已把说明文本规范为纯日期），
        # 不能直接读源站快照大宽表（其实装日列混了「常設交換/主线加入」等说明，非纯日期）。
        try:
            release_map = _extract_release_dates()
        except Exception as err:  # noqa: BLE001
            log.warning("提取角色实装日期失败：%s", err)

    ok = failed = 0
    for i, (name, raw_path, out_path, e) in enumerate(todo, 1):
        try:
            data = extract_character(name, raw_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as err:  # noqa: BLE001
            failed += 1
            log.error("[%d/%d] 角色提取异常 %s：%s", i, len(todo), name, err)
            continue
        if data is None:
            failed += 1
            log.warning("[%d/%d] 角色信息区未匹配 %s", i, len(todo), name)
            continue
        data["rarity"] = e.get("rarity")
        data["icon"] = icon_map.get(name) or e.get("icon")
        data["name_zh"] = i18n.name_zh(name)
        # 实装日期必须**总是**写入（无则空串）：_REQUIRED_FIELDS 里有它，缺字段会被
        # 判成「历史产物」→ 每次增量都重提取（实测每次构建固定重抽 68 个，永远不收敛）。
        data["release_date"] = release_map.get(name, "")
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        ok += 1
    # 只刷新元信息（共享依赖更新，正文未变）：不重解析 HTML，只改四个派生字段。
    # 缺值一律「保留旧值」—— 共享依赖解析失败时 release_map 会是空 dict，
    # 若照 full 路径那样无条件写入，会把已有的実装日整批清空。
    meta_ok = 0
    for name, _raw_path, out_path, e in meta_only:
        try:
            d = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        changed = False
        if e.get("rarity") != d.get("rarity"):
            d["rarity"] = e.get("rarity")
            changed = True
        icon = icon_map.get(name) or e.get("icon")
        if icon and icon != d.get("icon"):
            d["icon"] = icon
            changed = True
        zh = i18n.name_zh(name)
        if zh and zh != d.get("name_zh"):
            d["name_zh"] = zh
            changed = True
        if name in release_map and release_map[name] != d.get("release_date"):
            d["release_date"] = release_map[name]
            changed = True
        if changed:
            out_path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            meta_ok += 1

    log.info("角色提取完成：重提取 %d，元信息刷新 %d，跳过 %d（已是最新），失败 %d",
             ok, meta_ok, len(entries) - len(todo) - len(meta_only), failed)

    # 补第二遍：本次才第一次生成 JSON 的角色，上面重算名表时它还没进列表，
    # 于是 name_zh 取到 None（新角色第一次构建就丢译名）。提取完成后 JSON 已齐全，
    # 再算一次表（有变化才 reload + 回填），保证新角色本轮构建就有中文名。
    if char_names.regenerate():
        i18n.reload_name_glossary()
        fixed = 0
        for name, _raw_path, out_path, _e in todo:
            try:
                d = json.loads(out_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            zh = i18n.name_zh(name)
            if zh and d.get("name_zh") != zh:
                d["name_zh"] = zh
                out_path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
                fixed += 1
        if fixed:
            log.info("补写角色中文名 name_zh：%d 个", fixed)
