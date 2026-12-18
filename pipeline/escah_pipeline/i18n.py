"""key 化 i18n 引擎（2026-07-27 重构，取代 zh_patch/char_zh 正则替换）。

产物（data/parsed/i18n/）：
- <slug>.template.html : 净化+路由改写后的 HTML 模板，文本节点替换为 {{keyN}} 占位，
                         标签/链接/图片/表格结构原样保留；行内句子块带 data-i18n-blk 标记。
- <slug>.json          : 每页双语字典：
                         { "keyN": {"ja": "原文", "zh": "译文或空"},
                           "_blocks": { "blkN": {"keys": [...], "ja": 整句纯文本, "zh": ""} } }
                         key 为单纯序列递增（文档顺序），与模板同一次遍历产出。

两级粒度（渲染规则）：
- 文本节点级 keyN：结构（链接/加粗/图片）完整保留，逐节点查表替换。
- 行内句子块 blkN（块内全是行内标签且含 ≥2 个日文文本节点）：当块内任一 keyN 缺译
  而整句译文存在时，整块回退为 zh 纯文本（复用旧系统的整句译文，覆盖率不打折）；
  块内 keyN 全部有译时优先节点级（保留行内结构）。

命令（cli.py 的 i18n 子命令）：
- build   : parsed/ja/<slug>.html → 模板 + 双语 JSON（重跑按归一化 ja 文本回贴已有 zh）
- migrate : 按页配对旧 chunks.json 的 [N] 原文与 tools/_translated_texts/<slug>.txt
            的 [N] 译文，回填 zh（一次性存量迁移；禁止旧全局 _manual_zh.json）
- extract : 生成 tools/_todo_translate/new_translation_<YYYYMMDD>.txt（译者手持的待译清单，
            new_translation_ 表意「新增翻译」+ 紧凑 8 位日期，无中文、无连字符）。
            文件开头为翻译指令（用户给定提示词原样）；页面用不可翻译的字母标记
            「===A===」「===B===」… 分隔（A/B/C 纯 ASCII，不进翻译）；页面↔标记映射
            记在 ASCII 元数据行「# MAP A=<slug> …」。条目为「[N] 日文」（N 本页从 1 递增）；
            已译（JSON 有 zh）不出现，已列入的页面不重复追加。同时同目录生成空白
            new_translation_<YYYYMMDD>_translated.txt 供翻译模型产出译文。
- fill    : 从 new_translation_<YYYYMMDD>_translated.txt 取「[N] 中文」按页回填 i18n JSON
            （页面映射取自待译清单的 # MAP 行，[N] 序号与 extract 同源对齐）；
            旧版 _translated_texts/<slug>.txt 的纯数字 [N] 仍走 migrate 配对。
            取成功后把 new_translation_<YYYYMMDD>_translated.txt 移到 tools/_translated_texts/，
            并把待翻译文件 new_translation_<YYYYMMDD>.txt 移到 tools/_texts_for_translation/（保留原文+映射作审计留痕）。
            ⚠️ 译者把译文放进 new_translation_<YYYYMMDD>_translated.txt（沿用 ===X=== 分段与 [N] 序号），然后 fill。

待译判定解耦流程（2026-08-27 定稿，根治评论区漏译）：
  extract 决定是否把一条 i18n 送进待译清单，判定分三层，顺序不可颠倒：
    0) ja 是否为「需译的日文」(_is_japanese_needs_translate)：
         - 空串 / 纯拉丁ASCII数字(如 HP/Lv) / 中日同形词白名单(世界/地上/魔女…) → 不进待译；
         - 含假名/日式扩展汉字，或其余纯汉字(含繁体汉字句、日式专名) → 需译。
    1) 已译判定须「双条件」(_is_translated)：
         zh 非空 且 zh!=ja 且 zh 不含日文残留(_contains_japanese) → 视为已译跳过；
         否则（zh 空 / zh==ja 污染 / zh 仍含日文未翻完）→ 进待译。
         ※ 这是修复核心：旧逻辑只看「zh 非空」就跳过，导致 apply_glossary 的
           同形自填把日文句误填成 zh=ja 后永久漏译。
    2) 词表整串覆盖(_glossary_covers) / 元数据戳·数字模板(_should_skip_extract) → 跳过。
  设计原则：兜底=译。任何拿不准的（纯汉字日语句、繁体汉字句、含假名句）一律进待译，
  绝不靠正则推断「不译」去填 zh=ja。apply_glossary 的旧「同形自填 zh=ja」级已删除，
  同形词改由第 0 层白名单在 extract 环节正确豁免，不再污染 i18n 真值。

渲染：render_locale(slug, locale) → 最终 HTML（查表替换，zh 缺失回退 ja，零正则扫描）。
"""
from __future__ import annotations

import html as _html
import json
import re
import unicodedata
import urllib.parse
import yaml
from pathlib import Path

from lxml import html as lxml_html

from . import config
from . import pagetitles
from .logutil import get_logger
from .retain import is_retain_label
from .textutil import JA_TEXT_RE, KANA_RE

log = get_logger()

I18N_DIR = config.DATA_DIR / "parsed" / "i18n"
TOOLS_DIR = config.ROOT / "tools"
TRANSLATED_DIR = TOOLS_DIR / "_translated_texts"
TODO_DIR = TOOLS_DIR / "_todo_translate"
TEXTS_FOR_TRANS_DIR = TOOLS_DIR / "_texts_for_translation"

# 日文判定统一在 textutil.py（新代码不要再抄正则）
_JA_RE = JA_TEXT_RE
# 匹配文本节点里的 key 占位符 {{keyN}}（build_page 链接壳定型提取显示名 key 用）
_KEY_PH_RE = re.compile(r"\{\{(key\d+)\}\}")
# 假名判定：译文与原文同形时，无假名（中日同形词如 物理/魔法）视为有效翻译
_KANA_RE = KANA_RE
# 模板占位符
_KEY_RE = re.compile(r"\{\{key(\d+)\}\}")
# 站内跨页面跳转链接（非页内锚点）：渲染期统一**不加** target，
# 让浏览器原生行为生效——左键同标签（业内）跳转，中键/Ctrl+点击新标签。
# （浮窗跳角色详情页是例外，由 CharHoverModal.vue 用 target="_blank" 强制新标签。）
_INTLINK_RE = re.compile(r'<a\b[^>]*class="[^"]*internal-link[^"]*"[^>]*href="([^"]*)"[^>]*>')
# 待译/译文 txt 的 [N] / [keyN] / [blkN] 行（条目可跨行，直到下一个标记）
_ENTRY_RE = re.compile(r"^\[(key\d+|blk\d+|\d+)\]\s?", re.M)
# 这些标签内部不做 key 化（保持原样）
# `pre` 于 2026-09-26 移出：PukiWiki 的「行頭スペース / #pre」是**正文段落**的常见写法
# （实测主线任务页关于潘多拉宝箱的说明就在 <pre> 里），原来整块不 key 化 → 永远不翻译。
# 纯 ASCII 图/公式因不含日文，_take 里 `_JA_RE` 判定后自然跳过，不受影响。
# 内部换行在 _take 中按 _BR_PH 处理，使行结构经"分段送译 → 回填"完整保留。
_SKIP_TAGS = {"script", "style", "code"}
# 行内标签集合（判定「句子块」用）
_INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "bdo", "br", "cite", "data", "dfn",
    "em", "font", "i", "img", "ins", "kbd", "mark", "q", "rp", "rt", "ruby",
    "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u",
    "var", "wbr", "del",
}
_BLK_ATTR = "data-i18n-blk"


def _slugify(text: str) -> str:
    """把标题文本转为稳定、可用于锚点 id 的 slug。"""
    text = (text or "").strip()
    text = re.sub(r"<[^>]+>", "", text)  # 去残留标签
    text = unicodedata.normalize("NFKC", text)
    # 保留字母数字、中日韩、空白与连字符；其余去掉
    text = re.sub(r"[^\w\s\-]", "", text, flags=re.UNICODE)
    text = re.sub(r"\s+", "-", text).strip("-").lower()
    return text or "sec"


def _inject_toc(html: str, locale: str, slug: str | None = None) -> str:
    """为 official-help 页面生成两级页内目录（TOC），注入到正文第一个 h2 之前。

    节点层级（对应原站 help 的标题结构，按文档出现顺序构建）：
      L1：<h2>（顶级章节，如「超昂大戦について」「初心者指南」等约 20~30 个）
      L2：<h2 class="help-entry">（小条目标题，挂在最近的上一个 L1 下）
    注意：只取 <h2>，不取 <h3>/<h4>（那些不属于这份两级目录）。
    每个参与标题都会写入稳定 id 锚点；目录块按层级嵌套 <ul> 并加
    toc-l1 / toc-l2 类，便于区分不同节点样式。
    ライセンス 模块已在 build_page 中删除，其父/子标题自然不进入目录。
    zh 站目录标题显示「目录」，ja 站显示「目次」。
    仅 official-help 生效；其它页面原样返回。
    """
    if slug != "official-help":
        return html
    try:
        frag = lxml_html.fragment_fromstring(html, create_parent="div")
    except Exception:
        return html
    # 只取 h2（L1=非 help-entry，L2=help-entry）
    heads = frag.xpath(".//h2")
    if not heads:
        return html

    counter: "dict[str, int]" = {}
    entries: "list[tuple[str, str, int]]" = []
    for h in heads:
        is_help_entry = "help-entry" in (h.get("class") or "")
        txt = "".join(h.itertext()).strip()
        if not txt:
            continue
        base = _slugify(txt)
        n = counter.get(base, 0)
        counter[base] = n + 1
        anchor = base if n == 0 else f"{base}-{n}"
        h.set("id", anchor)
        level = 2 if is_help_entry else 1
        entries.append((anchor, txt, level))

    if not entries:
        return html

    # 两级嵌套：L1 为父，其后的 L2 作为子节点收集到父的 <ul> 内
    cont = lxml_html.Element("div", attrib={"class": "oh-toc"})
    title = lxml_html.Element("p")
    title.text = "目录" if locale == "zh" else "目次"
    cont.append(title)
    root_ul = lxml_html.Element("ul")
    cur_parent_li = None
    cur_child_ul = None
    for anchor, txt, level in entries:
        if level == 1:
            # 收尾上一个 L1 的子列表
            if cur_parent_li is not None and cur_child_ul is not None:
                cur_parent_li.append(cur_child_ul)
            cur_parent_li = lxml_html.Element("li", attrib={"class": "toc-l1"})
            a = lxml_html.Element("a", attrib={"href": f"#{anchor}"})
            a.text = txt
            cur_parent_li.append(a)
            root_ul.append(cur_parent_li)
            cur_child_ul = None
        else:  # level == 2
            if cur_child_ul is None:
                cur_child_ul = lxml_html.Element("ul")
            li = lxml_html.Element("li", attrib={"class": "toc-l2"})
            a = lxml_html.Element("a", attrib={"href": f"#{anchor}"})
            a.text = txt
            li.append(a)
            cur_child_ul.append(li)
    # 最后一个 L1 的子列表收尾
    if cur_parent_li is not None and cur_child_ul is not None:
        cur_parent_li.append(cur_child_ul)
    cont.append(root_ul)
    # 插入到第一个 h2 之前（页面标题 h1 之后、正文之前）
    first = heads[0]
    parent = first.getparent()
    if parent is None:
        return html
    parent.insert(parent.index(first), cont)
    out = lxml_html.tostring(frag, method="html", encoding="unicode")
    if out.startswith("<div>") and out.rstrip().endswith("</div>"):
        out = out[len("<div>"):-len("</div>")]
    return out

# 块级整句（blk.ja / blk.zh）内的换行占位符。
# 提取期把源 HTML 的 <br>（及 <br class="spacer"> 等）替换为该控制字符，
# 使「排版换行」随 blk 字符串一起入库、回填、渲染，不被当空白分隔符吞掉；
# 渲染期在 _set_block_html 内统一还原为 <br>。
# 选用 \x01（SOH）：不属于 \s，不被 _norm/_norm_ns 的 \s+ 折叠，且不会出现在
# 正常译文文本中，避免与正文混淆。
_BR_PH = "\x01"


def _strip_br(s: str) -> str:
    """去掉块整句中的换行占位符（用于记忆匹配时消除排版粒度差异）。"""
    return s.replace(_BR_PH, "")


def _align_br(zh: str, want: int) -> str:
    """把 zh 的换行数调整为 want，与 ja 的排版对齐（**保留译文与已有分段**）。

    设计要点：**只做最小调整，绝不推翻重建。**
      已有的分段位置是翻译时按原文段落对应产生的，通常是可靠的；差异绝大多数只出在
      尾部（ja 有尾随空段而 zh 没译出，或多/少一两个换行）。因此：
        - 换行不足 → 在**末尾**补齐（对应 ja 的尾部空段，这也是最常见的差异成因）
        - 换行过多 → 把多出来的降级为空格，保住全部文字
    不要试图用「按 ja 各段长度比例重新切分 zh」：ja 常含极短段（如「〇結果」），
    比例定位会落进词中间，实测会把译文切得支离破碎（已验证并废弃该做法）。
    """
    parts = zh.split(_BR_PH)
    have = len(parts) - 1
    if have == want:
        return zh
    if have > want:
        # 注意切片：want 个换行需要 want+1 段，写成 parts[:want] 只有 want-1 个换行
        head = _BR_PH.join(parts[:want + 1])
        tail = " ".join(p for p in parts[want + 1:] if p.strip())
        return head + ((" " + tail) if tail else "")
    return zh + _BR_PH * (want - have)

# 例外页：原画索引(artists) / 声优一览(voice-actors) 的带超链接文本块不翻译，
# 直接用日文原文（项目规则，用户 2026-08-04）。这两个页 slug 恒为日文回退，
# 即使日后内容新增也按此处理。
SKIP_LINK_SLUGS = {"artists", "voice-actors"}

# ---------------- 评论区（div.pcomment）专用规则 ----------------
# 评论日期 span（发送日期/时间元数据）：不进待译，照搬原文，仅星期按固定词表替换。
_DATE_SPAN_CLASS = "comment_date"
# 星期词表（沿用既有译文惯例：(月) → (周一)）
_WEEKDAY_JA2ZH = {"月": "周一", "火": "周二", "水": "周三", "木": "周四",
                  "金": "周五", "土": "周六", "日": "周日"}
_WEEKDAY_RE = re.compile(r"([（(])([月火水木金土日])([)）])")
# 评论正文末尾的发送 ID 签名「 -- [xxxx] 」及「-- [ID]日期(曜日)时刻」整段：
# 纯评论元数据，正文/角色名后绝不应显示（见 MEMORY 铁律）。模板生成期直接丢弃，
# 不进翻译、不入模板字面量（旧逻辑曾保留字面量，导致签名硬编码进 HTML 残留）。
_SIG_TAIL_RE = re.compile(r"(\s*(?:--|――|——|—)\s*\[[^\[\]]{1,48}\]\s*)$")
# 旧版块条目尾巴「正文 -- [ID] 日期 (曜日) 时刻」：重建时剥尾入记忆，保住既有译文
_OLD_TAIL_JA_RE = re.compile(
    r"\s*--\s*\[[^\[\]]{1,48}\]\s*\d{4}-\d{2}-\d{2}\s*[（(][月火水木金土日][)）]\s*\d{1,2}:\d{2}(?::\d{2})?\s*$")
_OLD_TAIL_ZH_RE = re.compile(
    r"\s*(?:--|――|——|—)\s*\[[^\[\]]{1,48}\]\s*\d{4}-\d{2}-\d{2}\s*[（(][^（()）]{1,4}[)）]\s*\d{1,2}:\d{2}(?::\d{2})?\s*$")
# 统一剥离评论签名（含带日期时间 / 仅 ID 两种形态），用于模板生成期丢弃尾巴、
# 以及数据 JSON 批量清理。覆盖上面三种正则。
_COMMENT_SIG_CLEAN_RE = re.compile(
    r"\s*(?:--|――|——|—)\s*\[[^\[\]]{1,48}\]\s*"
    r"(?:\d{4}-\d{2}-\d{2}\s*[（(][^（）()]{1,4}[)）]\s*\d{1,2}:\d{2}(?::\d{2})?)?\s*")


def _date_span_zh(ja: str) -> str:
    """日期文本的 zh：原样照搬，仅 (曜日) 按词表换成 (周X)。"""
    return _WEEKDAY_RE.sub(
        lambda m: m.group(1) + _WEEKDAY_JA2ZH[m.group(2)] + m.group(3), ja)


def _is_date_span(el) -> bool:
    return (isinstance(el.tag, str) and el.tag.lower() == "span"
            and _DATE_SPAN_CLASS in (el.get("class") or ""))


def _norm(t: str) -> str:
    """匹配用归一化：NFC + 折叠空白 + 去 PukiWiki 标题尾部 †。"""
    t = re.sub(r"\s+", " ", unicodedata.normalize("NFC", t or "")).strip()
    return re.sub(r"\s*†\s*$", "", t)


def _norm_ns(t: str) -> str:
    """强归一化：在 _norm 基础上去掉全部空白。

    旧 chunks 文本来自 get_text(\" \")（行内标签边界被插空格），
    新模板块文本来自 text_content()（无插空格），日文本身无空格语义，
    因此按「去全部空白」匹配是安全的二级索引。"""
    return re.sub(r"\s+", "", _norm(t))


# ------------------------------------------------- 专有名词（名字）最高优先级替换 ----
# 词表来源：glossary/names.yaml（JA→ZH，由 tools/_todo_translate/name_glossary_20260727.txt
# (+ 同名 _translated.txt) 配对生成）。渲染 zh 时按本表对专有名词做最高优先级替换，
# 覆盖 LLM/机翻的不一致译名；适用于当前与未来所有页面（随 build/渲染自动生效，重建不丢失）。
#
# 三级策略（仅 zh 生效）：
#   1) 独立名词：节点 ja 归一化后恰好等于某名字 → 直接用词表 ZH 覆盖（无视已有 zh）。
#   2) 嵌入式/残留日文：zh 文本中仍含日文名字（LLM 漏译）→ JA→ZH 子串替换。
#   3) 错译名：LLM 把名字翻成了别的汉字（如 艾丝卡蕾雅 vs 艾斯卡蕾雅）→ 从全站 i18n
#      学习「LLM 渲染形 W → 词表 ZH」的纠错映射（W→Z）后整站替换。
_NAME_GLOSSARY_FILE = config.ROOT / "glossary" / "names.yaml"
# 生成式角色名表（tools/gen_char_names.py 从 characters.yaml 生成，手工表优先覆盖）
_GEN_NAMES_FILE = config.ROOT / "glossary" / "characters_generated.yaml"
_NAME_RE: "re.Pattern | None" = None
_NAME_MAP: "dict[str, str] | None" = None
_GLOSSARY_NORM: "dict[str, str] | None" = None
# 2 字假名专名的「假名边界」替换（见 _load_name_glossary 注释）
_SHORT_RE: "re.Pattern | None" = None
_SHORT_MAP: "dict[str, str]" = {}
_CORR_RE: "re.Pattern | None" = None
_CORR_MAP: "dict[str, str] | None" = None
_LEARNED = False

# 角色浮窗单元格翻译（chara.py 注入 zh 字段用）：UI 标签 + 常用游戏术语值
_TERMS_FILE = config.ROOT / "glossary" / "terms.yaml"
_CHAR_LABEL_NORM: "dict[str, str] | None" = None
_CHAR_VALUE_NORM: "dict[str, str] | None" = None

# 站点术语全站最高优先级覆盖（glossary/terms.yaml 的 char_sections / char_labels /
# char_values / inline_terms 合并，JA→ZH，归一化 ja 整词精确匹配）。作用于全站
# （详情页/普通页/表格/大小浮窗），zh 渲染时整词精确覆盖，高于 LLM/机翻 zh。
_TERM_NORM: "dict[str, str] | None" = None
# inline_terms 中含假名（必为日语）的条目 → 子串替换，覆盖正文内嵌称呼/术语
# （如「長官さぁん」出现在「もっときて、長官さぁん！！」句中，整词匹配抓不到）。
# 仅 inline_terms 段参与子串；其余段为结构标签，保持整词精确。
_TERM_SUB_RE: "re.Pattern | None" = None
_TERM_SUB_MAP: "dict[str, str] | None" = None

# 中文译文「指定词汇 → 超链接」配置（glossary/link_terms.yaml）。
# 结构：按 slug 分组，每组 links 列表含 {ja, zh, href}；渲染时按 zh 词精确子串包裹 <a>。
# ja / 整句上下文仅作 LLM 理解/审计用，不参与渲染匹配。详见该 yaml 头部注释。
_LINK_TERMS_FILE = config.ROOT / "glossary" / "link_terms.yaml"
_LINK_TERMS: "dict[str, list[dict]] | None" = None  # slug -> [ {zh, href}, ... ]
# 全局 ja 原文 → zh 译文 索引（所有 slug 合并），供 _wrap_block_links 做 O(1) 查找，
# 避免原实现遍历 _LINK_TERMS.values() 全站条目（大页 N块×M链接×全站条目 = 灾难级耗时）。
_LINK_JA_ZH: "dict[str, str] | None" = None
# 全局 href 基名 → 中文显示名 索引（所有 slug 合并）。用于「句末【】链接标签」的
# 显示名兜底：当 ja_text 在 names/terms/high_freq 都查不到中文时，按链接 href 反查
# link_terms 里配置的中文名（如日文原页 `SSRキャラ` → list-ssr.html → `SSR角色`）。
# 取长度 <=8 且最短的 zh 作为显示名，避免审计长句/一覧变体污染。
_LINK_HREF_ZH: "dict[str, str] | None" = None
# 当前渲染 slug 的 ja→zh 译文映射（render_locale 进入时设置）。用于「句末【】/原地包裹」
# 显示名首选：优先用 i18n 译文的中文（如日文 `SSRキャラ` → 译文 `SSR角色`），
# 这天然「照搬译文」且不依赖 link_terms 的 ja 字段（link_terms 的 ja 多为中文，匹配不上日文原页）。
_CUR_JA_ZH: "dict[str, str] | None" = None
# 按 slug 缓存日文原页解析结果，避免块级回退分支对每个块重复解析 ja 文件（大页性能炸弹）。
_JA_PAIRS_CACHE: "dict[str, list[tuple[str, str]]]" = {}

# 全站高频游戏术语（日→中），render-time 覆盖（glossary/high_freq.yaml）。
# 与 names.yaml 同层，但本节为通用游戏术语（非专有名词）。双层避免污染中文：
#   - 含假名词条 → 子串替换（假名必为日语，安全；覆盖「ダメージ」等句内残留）
#   - 纯汉字词条 → 整词精确匹配（仅在节点 ja 整词命中时替换，绝不子串误改中文）
# 来源：tools/translate_glossary.py build。
_HIGH_FREQ_FILE = config.ROOT / "glossary" / "high_freq.yaml"
_HF_SUB_RE: "re.Pattern | None" = None        # 含假名键：子串替换
_HF_SUB_MAP: "dict[str, str] | None" = None
_HF_EXACT_NORM: "dict[str, str] | None" = None  # 纯汉字键：整词精确（归一化 ja）
_HF_ALL_NORM: "dict[str, str] | None" = None    # 全部键（含假名）：整词精确（供 JA 精确覆盖已翻译 zh）
_HF_SAMESHAPE: "set[str] | None" = None         # 同形词集合（k == v）：词表显式标记「中日同形、无需翻译」
_HF_PRECISE: "set[str] | None" = None            # _precise 白名单（归一化 ja）：仅这些键参与「纠正已译中文」层
_HF_PRECISE_SUB_RE: "re.Pattern | None" = None    # _precise 中「非纯片假名」条目：对 zh 文本做残留日文形→规范中文 子串替换
_HF_PRECISE_SUB_MAP: "dict[str, str] | None" = None
_R18_NORM: "dict[str, str] | None" = None           # R18 专用词表（glossary/r18.yaml）：仅 R18 文本流程使用

# 「保留原文」名单（glossary/retain_ja.yaml，由 i18n retain-scan 自动生成）：
#   人名 / 声优名 / 画师名 / 五十音行标题 这类**本就不该翻译**的串。
#   整串命中即视为「无需翻译」——extract 阶段直接不进待译清单；
#   **不写 zh**（保持空 → 渲染期自然回退日文原文）。
# 为什么独立成文件、而不是塞进 high_freq.yaml 的同形条目：
#   high_freq.yaml 会被 glossary_scan.py 重扫重写，实测 3552 条里只有 985 条能保留
#   （纯汉字同形条目 66/66 全丢）；本表独立、重扫不受影响。
# 为什么不写 zh=ja：zh==ja 会被 _is_translated 判为「未译」而每轮重复导出
#   （旧 apply_glossary「同形自填 zh=ja」的历史坑），本表从机制上避开它。
_RETAIN_FILE = config.ROOT / "glossary" / "retain_ja.yaml"
_RETAIN_SET: "set[str] | None" = None

# 整块/整句译文表（glossary/phrases.yaml）：i18n phrase-fill 直接写进各页 i18n 真值。
# 用途：① 被单元格/换行切碎、单独无法成句的条目（「敵の」+「出現数」这类）按**整块**
#         给一条译文；② 全站复用率高、又不想进（会被重扫的）high_freq.yaml 的词/表头。
# 换行写成 {br}（或 ⏎），注入时还原为 _BR_PH；块必须换行数一致才写。
# 与 retain_ja 的分工：本表 zh != ja（真译文）；zh == ja 的一律走 retain_ja。
_PHRASE_FILE = config.ROOT / "glossary" / "phrases.yaml"
_PHRASE_MAP: "dict[str, str] | None" = None
_PHRASE_TPL: "dict[str, str] | None" = None     # 数值模板：把「速度 2.5」归纳成「速度 <N>」
# 手工逐句表（glossary/phrases_manual.yaml）单独留一份：它是**人工裁定**的译文，
# 渲染期优先级要高于 i18n 里已有的 zh —— 因为后者可能是历史错位产物。
# 实测：`時短チケット`（源 HTML 逐字拆成 時/短/チ/ケ/ッ/ト）在 i18n 里存着
# 「短 / 时 门票」这类错位旧值，而 build 的按 ja 回贴又会把它写回来，
# 于是光「清空 + 写短语」压不住：必须让手工短语在渲染期压过 ent.zh 才稳定。
_PHRASE_MANUAL: "dict[str, str] | None" = None
_RETAIN_TPL: "set[str] | None" = None           # 保留原文的数值模板（如 第<N>部 / ※<N>年<N>月更新）
_RETAIN_RAW: "list[str]" = []                   # 保留名单的原始串（判「已译」时从译文里剥掉）
_RETAIN_RAW_RE: "re.Pattern | None" = None      # 上面那串的长词优先替换正则


def _load_name_glossary() -> None:
    global _NAME_RE, _NAME_MAP, _GLOSSARY_NORM, _SHORT_RE, _SHORT_MAP
    if _NAME_MAP is not None:
        return
    data: dict = {}
    # ① 生成式角色名表（characters_generated.yaml，由 tools/gen_char_names.py 从
    #    glossary/characters.yaml 的 base/prefix/suffix 拼出 450 个形态名）。
    #    只作**打底**：手工 names.yaml 的条目一律覆盖它，保证人工例外始终优先。
    if _GEN_NAMES_FILE.exists():
        try:
            g = yaml.safe_load(_GEN_NAMES_FILE.read_text(encoding="utf-8")) or {}
            data.update(g.get("names", {}) or {})
        except Exception as e:  # 词表损坏不应阻断渲染
            log.warning("[i18n names] 加载 glossary/characters_generated.yaml 失败：%s", e)
    # ② 手工角色名词表（优先级更高）
    if _NAME_GLOSSARY_FILE.exists():
        try:
            loaded = yaml.safe_load(_NAME_GLOSSARY_FILE.read_text(encoding="utf-8")) or {}
            data.update(loaded.get("names", {}) or {})
        except Exception as e:  # 词表损坏不应阻断渲染
            log.warning("[i18n names] 加载 glossary/names.yaml 失败：%s", e)
    # 仅保留「真有替换」的条目（ja==zh 视为无需替换，跳过）
    pairs = [(k, v) for k, v in data.items() if k and v and k != v]
    pairs.sort(key=lambda kv: len(kv[0]), reverse=True)  # 长词优先
    _NAME_MAP = {k: v for k, v in pairs}
    # 子串替换用的正则：**排除「过短的含假名条目」**。
    # 2 字假名条目（リア/アル/エル/キリ…）几乎全是人名片段，做子串会截断更长的专名
    # （实测 レガリア → "レガ莉亚"、アルゴル → "阿尔ゴル"）。这类条目仍参与 _GLOSSARY_NORM
    # 的整词精确匹配，只是不再做句中子串替换。纯汉字条目不受影响（中日同形字 Unicode 不同）。
    # 2026-10-20：2 字假名（マヤ / ニル / ナギ…）不再一律排除，改用**假名边界保护**：
    #   只有在前后都不是假名时才替换（`マヤ` 命中，`マヤエル` 不命中），
    # 既清掉页面残留，又不会像早期那样把 レガリア 劈成「レガ莉亚」。
    sub_pairs = [(k, v) for k, v in pairs if len(k) >= 3 or not _KANA_RE.search(k)]
    _SHORT_KANA = [(k, v) for k, v in pairs if len(k) <= 2 and _KANA_RE.search(k)]
    _SHORT_MAP = dict(_SHORT_KANA)
    _SHORT_RE = (re.compile(
        "|".join(r"(?<![\u3041-\u309f\u30a0-\u30ff])" + re.escape(k) + r"(?![\u3041-\u309f\u30a0-\u30ff])"
                 for k, _v in sorted(_SHORT_KANA, key=lambda kv: -len(kv[0]))))
        if _SHORT_KANA else None)
    _NAME_RE = re.compile("|".join(re.escape(k) for k, _ in sub_pairs)) if sub_pairs else None
    _GLOSSARY_NORM = {_norm(k): v for k, v in pairs}


def reload_name_glossary() -> None:
    """丢弃已加载的专名表并重新加载（char_names.regenerate() 之后必须调用）。

    词表在进程内是「首次使用时加载 + 常驻」，构建期若在运行中途重生成
    characters_generated.yaml（例如本次新加的角色名），不重载就永远用旧表 ——
    实测就是这条导致「渲染已用新名、浮窗 name_zh 仍是 None」。
    """
    global _NAME_RE, _NAME_MAP, _GLOSSARY_NORM, _SHORT_RE, _SHORT_MAP
    _NAME_RE = None
    _NAME_MAP = None
    _GLOSSARY_NORM = None
    _SHORT_RE = None
    _SHORT_MAP = {}
    # 专名替换结果有 lru_cache，词表变了必须一并清掉，否则旧译名照旧返回
    try:
        _correct_text.cache_clear()  # type: ignore[name-defined]
    except (NameError, AttributeError):
        pass
    _load_name_glossary()


# 读音归一化（手动纠正）：names.yaml 读音调整后，旧读音在「变体短语」（如 真夏のメガエル→盛夏梅加艾尔）
# 中以子串形式残留，无法被「整词精确」纠正层捕获。此处按子串纠正（名字唯一，无上下文误伤风险）。
_READING_CORR = {
    "梅加艾尔": "米加尔",
    "玛雅艾尔": "玛雅尔",
}


def _learn_corrections() -> None:
    """从全站 i18n 学习「LLM 渲染形 W → 词表 ZH」纠错映射（处理错译名）。"""
    global _CORR_RE, _CORR_MAP, _LEARNED
    if _LEARNED:
        return
    _LEARNED = True
    # ---- 2026-12-03 关闭「从全站 i18n 反推 错译→正译」的机械学习 ----
    # 口径：词表 glossary/*.yaml 是唯一事实来源（逐条人工/AI 维护），
    # 译文里的错名一律按页改 data/parsed/i18n 原文，不再让构建期自己推断。
    # 起因：两个名字节点残留「天」，据此学到「天→天都」，把「每天/冬天/天津垓」全站改坏。
    corr = {k: v for k, v in _READING_CORR.items() if k != v}
    cp = sorted(corr.items(), key=lambda kv: len(kv[0]), reverse=True)
    _CORR_MAP = {w: z for w, z in cp}
    _CORR_RE = re.compile("|".join(re.escape(w) for w, _ in cp)) if cp else None
    return

    _load_name_glossary()
    _load_high_freq_glossary()
    # 合并 names + high_freq（names 优先，专有名词不被通用术语覆盖），用于 JA 精确匹配学习「错译 ZH → 规范 ZH」
    norm: "dict[str, str]" = {}
    # high_freq：仅 _precise 白名单内的键参与「纠正已译中文」（默认只做渲染期源文替换，安全）。
    if _HF_ALL_NORM and _HF_PRECISE:
        for k, v in _HF_ALL_NORM.items():
            if k in _HF_PRECISE:
                norm[k] = v
    # names：专有名词全量参与纠正（译名无争议，用户规则：固定名字翻译不可变）。
    if _GLOSSARY_NORM:
        norm.update(_GLOSSARY_NORM)
    if not norm:
        return
    corr: "dict[str, str]" = {}
    if I18N_DIR.exists():
        for p in I18N_DIR.glob("*.json"):
            try:
                e = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            for sec in (e.get("_keys") or {}, e.get("_blocks") or {}):
                for v in sec.values():
                    if not isinstance(v, dict):
                        continue
                    for old, new in _node_name_corrections(v.get("ja", ""), v.get("zh"), norm):
                        if old != new:
                            corr[old] = new
            # characters.json 等：key 节点存于顶层（键名 keyN，含 ja/zh 字段），需补扫
            for v in e.values():
                if isinstance(v, dict) and "ja" in v and "zh" in v:
                    for old, new in _node_name_corrections(v.get("ja", ""), v.get("zh"), norm):
                        if old != new:
                            corr[old] = new
    # 读音归一化（手动）：把旧读音残留（变体短语中的子串）纠正为新读音。
    for old, new in _READING_CORR.items():
        if old != new:
            corr[old] = new
    cp = sorted(corr.items(), key=lambda kv: len(kv[0]), reverse=True)
    _CORR_MAP = {w: z for w, z in cp}
    _CORR_RE = re.compile("|".join(re.escape(w) for w, _ in cp)) if cp else None


from functools import lru_cache

@lru_cache(maxsize=4096)
def _correct_text(text: str) -> str:
    """专有名词最高优先级替换（zh 文本）：先 JA→ZH（漏译），再 W→ZH（错译）。

    带 lru_cache：同一文本（如重复出现的通用术语/技能名）只做一次大正则扫描，
    避免 skills/characters 等大页逐 key 重复扫描 _NAME_RE/_CORR_RE（数千次 → 数百次）。
    """
    if not text:
        return text
    _load_name_glossary()
    _learn_corrections()
    if _NAME_RE is not None:
        text = _NAME_RE.sub(lambda m: _NAME_MAP[m.group(0)], text)  # type: ignore[union-attr]
    if _SHORT_RE is not None:
        text = _SHORT_RE.sub(lambda m: _SHORT_MAP[m.group(0)], text)
    if _CORR_RE is not None:
        text = _CORR_RE.sub(lambda m: _CORR_MAP[m.group(0)], text)  # type: ignore[union-attr]
    # 通用高频游戏术语子串替换（覆盖句内残留日语术语）
    text = _high_freq_override(text)
    # _precise 纯汉字/含平假名条目句中子串纠正（强制统一，覆盖句内残留日文形）
    text = _high_freq_precise_sub(text)
    # inline_terms 含假名条目子串替换（覆盖正文内嵌称呼/术语，如「長官さぁん」）
    text = _term_sub_override(text)
    return text


_BLOCK_SEG_NAME_OK = re.compile(r"^[^\s，。、；：!?！？／/（）()【】\[\]「」『』…〜~\-－]{1,12}$")


def _enforce_block_names(blk_ja: str, blk_zh: str) -> str:
    """块级译文按段强制遵循 names.yaml（专名段直接取词表译名）。

    2026-10-20 根因：块级整块回退路径（blk.zh 直接铺进页面）不经过 _name_override，
    机翻把 エスカレイヤー 写成「超昂蕾雅」、閃忍ハルカ 写成「闪忍春香」会直达页面，
    词表完全兜不住。这里按段一一对齐（段数不等则不处理，避免错位），仅对
    「ja 整段就是一个专名」且「zh 段是专名样短串」的段覆盖，不碰正常句子。
    """
    if not blk_ja or not blk_zh:
        return blk_zh
    segs_ja = blk_ja.split(_BR_PH)
    segs_zh = blk_zh.split(_BR_PH)
    if len(segs_ja) != len(segs_zh):
        return blk_zh
    out = list(segs_zh)
    for i, js in enumerate(segs_ja):
        ov = _name_override(js)
        if not ov:
            continue
        cur = out[i].strip()
        if cur == ov:
            continue
        if cur and not _BLOCK_SEG_NAME_OK.match(cur):
            continue
        out[i] = ov
    return _BR_PH.join(out) if out != segs_zh else blk_zh


_NAME_SUFFIX_RE = re.compile(
    r"^(.*?)([（(][^（）()]*[）)]"            # 括号修饰（如 (ユリカ)）
    r"|[　\s]*[RrSsUuNn]+"                    # 稀有度 R/SR/SSR
    r"|[　\s]*※"                              # 注释 ※
    r"|[　][ぁ-んァ-ヶー一-龯]+)$"             # 全角空格+日文描述（如 変身前スキン）
)


def _split_name_suffix(ja: str) -> "tuple[str, str]":
    """拆分 基词 + 尾部修饰。无修饰返回 (ja, '')。

    覆盖：括号 (ユリカ) / 稀有度 R·SR·SSR / 注释 ※ / 全角空格+日文描述（変身前スキン）。
    用途：让「游戏内固定专有名词」即使带后缀也始终落到词表规范译名
    （用户要求：names.yaml 的翻译不可变，前缀后缀都不影响）。"""
    if not ja:
        return ja, ""
    m = _NAME_SUFFIX_RE.match(ja)
    if m and m.group(2):
        return m.group(1), m.group(2)
    return ja, ""


def _node_name_corrections(ja_raw: str, zh: "str | None", norm: "dict[str, str]") -> "list[tuple[str, str]]":
    """为一个 i18n 节点生成「旧 zh → 规范 zh」纠错对（供 _learn_corrections 使用）。

    - 节点 ja 整词命中词表 → 直接纠错；
    - 节点 ja 带尾部修饰且基词命中词表 → 基词规范化，并保留 zh 中的对应后缀
      （括号 → 原样保留括号段；全角空格/稀有度描述 → 保留 zh 尾部空格段）。
    全部 JA 精确门控，不子串误伤。"""
    out: "list[tuple[str, str]]" = []
    if not zh:
        return out
    n = _norm(ja_raw)
    if n in norm and zh != norm[n]:
        # 安全阀：纠错学习只在「源 zh 确为该专有名词的某种渲染变体」时成立。
        # 若 zh 与规范译名完全不共享任何字符（如 LLM 把角色名错译成毫不相干的词），
        # 属明显错译数据，跳过——否则会污染全站所有含该 zh 片段的节点。
        if not (set(zh) & set(norm[n])):
            return out
        out.append((zh, norm[n]))
        return out
    base, suffix = _split_name_suffix(ja_raw)
    if base == ja_raw:
        return out
    nb = _norm(base)
    if nb not in norm:
        return out
    canonical = norm[nb]
    # 安全阀：同上，zh 与规范译名零字符重叠时跳过（防错译数据污染全站）。
    if set(zh or "") & set(canonical):
        if re.search(r"[（(][^（）()]*[）)]$", ja_raw):
            mz = re.search(r"[（(][^（）()]*[）)]$", zh or "")
            out.append((zh, canonical + (mz.group(0) if mz else "")))
        elif suffix.startswith("　") or re.match(r"[　\s]*[RrSsUuNn]+|[　\s]*※", suffix):
            if " " in (zh or ""):
                zb, zs = zh.rsplit(" ", 1)  # type: ignore[union-attr]
                out.append((zh, canonical + " " + zs))
            else:
                out.append((zh, canonical))
        else:
            out.append((zh, canonical))
    return out


@lru_cache(maxsize=4096)
def _name_override(ja: str) -> "str | None":
    """专有名词最高优先级覆盖：节点 ja 归一化后恰为 names.yaml 某条目 → 返回词表 ZH。

    否则 None（退回 i18n/LLM 的 zh）。仅 zh 渲染调用。
    容忍尾部修饰（括号/稀有度/※/全角空格+日文描述）后再匹配基词。

    注：原 skills.yaml（必殺技/固有効果 精翻）已于 2026-08-31 移除 —— 它只有整串
    ja→zh 的平译文，无排版信息，且优先级高于 i18n 真值，会把带换行的整句译文
    打回无排版的旧译文（角色浮窗 zh 长期不更新的根因）。其「i18n 漏译」的 35 条
    短技能名已迁移进 i18n 真值，技能/效果译文统一以 i18n 为准（排版随 blk 保留）。
    """
    _load_name_glossary()
    if _GLOSSARY_NORM is None:
        return None
    n = _norm(ja)
    if _GLOSSARY_NORM and n in _GLOSSARY_NORM:
        return _GLOSSARY_NORM[n]
    # 容忍尾部修饰（(ユリカ) / 　R / 　※ / 　変身前スキン）后再匹配基词，
    # 否则「体育祭のクラリス　R」「レガリアの神騎ユリエル(ユリカ)」这类带后缀文本
    # 无法精确匹配 names.yaml，会回退到通用 の→的 转换或保留错译，导致中文名形态
    # 与 charRefs 别名不一致、前端匹配失败、角色浮窗失效。
    base, suffix = _split_name_suffix(ja)
    if base == ja:
        return None
    nb = _norm(base)
    if _GLOSSARY_NORM and nb in _GLOSSARY_NORM:
        name_zh = _GLOSSARY_NORM[nb]
        # 「全角空格 + 日文描述」后缀（変身前スキン／魔界天使スキン／正月スキン）本身
        # 常是词表里的整词：只换基词会把半截日文当最终译文返回，而本函数优先级高于
        # i18n 真值 → 整行日文回退（2026-12-05 exchange 28 行的根因）。后缀只有整词
        # 命中词表才拼进结果（用半角空格连接，与全站已译皮肤行排版一致）；
        # 整词查不到（如「能力別キャラ一覧」）一律返回 None，交给 i18n 真值，
        # 绝不输出「中文名 + 半截日文」的混合串。
        if suffix.startswith("　"):
            tail = suffix[1:]
            tail_zh = (_term_override(tail) or _high_freq_all(tail)
                       or _phrase_zh(tail) or _high_freq_exact(tail))
            if tail_zh:
                return name_zh + " " + tail_zh
            return None
        # 括号读音注 / 稀有度 R / ※：保持原样，只做行内术语替换（读音注不该被翻译）
        return _term_sub_override(name_zh + suffix)
    return None


def name_zh(ja: str) -> "str | None":
    """公开：查 names 专有名词词表返回中文名（无则 None）。供 chara.py 注入角色中文名。"""
    _load_name_glossary()
    if _GLOSSARY_NORM is None:
        return None
    return _GLOSSARY_NORM.get(_norm(ja))


def _link_display_zh(ja: str) -> str:
    """句末【】链接标签的显示名：优先 glossary 专有名词(names)→术语(terms)
    →高频词(high_freq)，全部查不到则回退日文原文（理论上所有超链接词都在词表有精准翻译）。
    仅 zh 渲染调用。与渲染期名词覆盖同源，保证【】显示名与正文译名一致。"""
    z = _name_override(ja)
    if z:
        return z
    z = _term_override(ja)
    if z:
        return z
    z = _high_freq_exact(ja) or _high_freq_all(ja)
    if z:
        return z
    return ja


def _link_zh_by_href(href: str) -> "str | None":
    """按链接 href 反查 link_terms 配置的中文显示名（兜底用）。

    当 ja_text 在 names/terms/high_freq 都查不到中文时（如日文原页 `SSRキャラ`
    对应 list-ssr.html），用 href 基名反查 link_terms 里的中文名（`SSR角色`）。
    查不到返回 None。"""
    if not href:
        return None
    _load_link_terms()
    if not _LINK_HREF_ZH:
        return None
    base = href.split("#", 1)[0].rstrip("/").split("/")[-1]
    return _LINK_HREF_ZH.get(base)


def _disp_name(ja_text: str, href: str, is_char: bool, locale: str = "") -> str:
    """句末【】标签显示名解析优先级：
    0) 站内页面链接（zh 渲染）：一律显示该页中文名，无视原日文锚点词（用户铁律）；
    1) 锚点词命中 names.yaml 专名 → 强制用权威译名（不论 is_char）；
       角色名(is_char) 亦在此层，另兜住 i18n 漏译/错填；
    2) 当前 slug 的 i18n 译文（ja→zh，最权威，天然照搬译文）；
    3) 词表覆盖（names/terms/high_freq，_link_display_zh）；
    4) 普通链接再按 href 反查 link_terms 中文名；
    5) 兜底日文原文。"""
    # 专名显示名必须走 names.yaml 权威译名：i18n JSON 里该名字若漏译/错填（如机翻把
    # エスカレイヤー 写成「超昂蕾雅」），也不应污染【】显示名（用户铁律：译名不可变）。
    # 2026-10-20：原实现只对 is_char 生效，普通链接（如角色页関連キャラクター的
    # characters/xxx.html 内链）会落到 _CUR_JA_ZH 直接取 i18n 错译 → 页面出现错译名。
    nm = _name_override(ja_text)
    if nm:
        return nm
    # 2026-12-08（用户报 list-r：一行里「SSR / SR / R」三种字号，且 SR 变成「SR角色一览」）：
    # 纯拉丁短标签（SSR / SR / R / UR / NPC / D2P …）本身没有语义，它就是导航标签，
    # 必须照抄原文；不能按目标页标题改写（SR → SR角色一览、SSR → SSR角色一览），
    # 否则一行导航里全是长短不一的页面名，视觉上还会因字号/粗细不一致而错位。
    _latin = (ja_text or "").strip()
    if re.fullmatch(r"[A-Za-z0-9]{1,4}", _latin):
        return _latin
    # 站内页面链接（zh 站）→ 显示页面中文名，无视原日文锚点词（D2P/突破极限 等）。
    # ja 站保留日文原貌；角色页走浮窗逻辑不在此处理。
    # ⚠️ 例外：显示名在「保留原文」名单里（人名/声优名/画师名）时**不替换** ——
    #    角色页的 CV/イラスト 单元格是指向 voice-actors.html#xx / artists.html#xx 的
    #    站内锚点链接，显示名就是人名；按页面名替换会渲染成「声优一览」「原画索引」
    #    （实测 bug：全站 370 页的声优/画师格都被人名替换掉了）。
    if locale == "zh" and not _retained_ja(ja_text):
        pg = _page_name_for_href(href)
        if pg:
            return pg
    if _CUR_JA_ZH:
        z = _CUR_JA_ZH.get(ja_text)
        if z:
            return z
    name = _link_display_zh(ja_text)
    if name != ja_text:
        return name
    if not is_char:  # 角色名不按 href 反查（角色页链接无 link_terms 配置）
        zh = _link_zh_by_href(href)
        if zh:
            return zh
    return name


_CHAR_SLUG_CACHE: "frozenset[str] | None" = None


def _char_slugs() -> "frozenset[str]":
    """角色详情页的 slug 集合（data/parsed/i18n/characters/*.json，约 379 个）。

    用途：PukiWiki 源站页面是平铺命名的，正文里指向角色页的链接写成
    `エスカレイヤー.html`；但镜像站里角色页实际落在 `/zh/characters/エスカレイヤー.html`。
    若照搬成 `/zh/エスカレイヤー.html` 就是死链（实测 3248 处 404）。
    这里列出角色页 slug，供 _normalize_link_href 补回 characters/ 路径段。

    与普通页 slug 无交集（实测 0 个重名），故可直接用集合判定。
    """
    global _CHAR_SLUG_CACHE
    if _CHAR_SLUG_CACHE is None:
        try:
            _CHAR_SLUG_CACHE = frozenset(
                p.stem for p in (I18N_DIR / "characters").glob("*.json")
            )
        except Exception:
            _CHAR_SLUG_CACHE = frozenset()
    return _CHAR_SLUG_CACHE


def _insert_char_dir(path: str) -> str:
    """给指向角色详情页的站内路径补上 characters/ 段（保留 #anchor 与原编码）。

    `/zh/エスカレイヤー.html`   → `/zh/characters/エスカレイヤー.html`
    `/escah/ja/FM77.html#x`   → `/escah/ja/characters/FM77.html#x`
    非角色页 / 已带 characters/ 的路径原样返回（幂等）。
    """
    slugs = _char_slugs()
    if not slugs:
        return path
    p, sep, anchor = path.partition("#")
    p = p.split("?", 1)[0]
    m = re.match(r"^(.*/)?([^/]+)\.html$", p)
    if not m:
        return path
    prefix = m.group(1) or ""
    slug_raw = m.group(2)
    if "characters/" in prefix:
        return path
    if urllib.parse.unquote(slug_raw) not in slugs:
        return path
    return prefix + "characters/" + slug_raw + ".html" + (sep + anchor if sep else "")


def _normalize_link_href(href: str) -> "tuple[str, str]":
    """链接 href 归一化：站内 'xxx.html' → '/escah/zh/xxx.html'（带 SITE_BASE 前缀，
    新标签页打开）；外链原样。返回 (href, target)。

    注意：必须带 SITE_BASE 前缀（默认 /escah/），否则在 base 部署下站内绝对链接
    （/zh/xxx.html）会解析为 <base 根>/zh/xxx.html → 404。已带 SITE_BASE 的链接
    （如配置里误写成 /escah/zh/...）不再重复加。"""
    if href.startswith("http://") or href.startswith("https://"):
        return href, ""  # 外链：保留原 href，不加 target（浏览器原生：左键同标签、中键新标签）
    # 已带 SITE_BASE 前缀的站内链接：原样返回（避免重复前缀）
    if href.startswith(config.SITE_BASE):
        return _insert_char_dir(href), ""
    if href.startswith("/"):
        # 以 / 开头的站内绝对路径（如 /zh/faq.html）：补 SITE_BASE 前缀
        return config.SITE_BASE.rstrip("/") + _insert_char_dir(href), ""
    # 站内跳转：faq.html / raid.html → /escah/zh/faq.html
    # 角色页（エスカレイヤー.html）→ /escah/zh/characters/エスカレイヤー.html
    # 不加 target：默认同标签（业内）跳转，中键/Ctrl+点击才新标签页打开。
    # ⚠️ 必须保留 #anchor：原站大量交叉引用指向**目标页的某个小节**
    #    （如 faq.html#j94259ea，锚点由解析期把 anchor_super 落成 <span id>）。
    #    这里原来按 "#" 切段后只取文件名、把锚点整段丢掉，于是中文页所有
    #    「跳某页某小节」的链接都退化成跳页首（用户 2026-12-12 报障：全站
    #    跨页锚点全失效）。锚点原样拼回，交给浏览器/VitePress 定位。
    path, sep, anchor = href.partition("#")
    base = path.rstrip("/").split("/")[-1]
    if not base:
        return href, ""
    frag = (sep + anchor) if sep else ""
    return config.SITE_BASE + _insert_char_dir("zh/" + base + frag), ""


# 站内页面链接（跳到镜像站内页）→ 中文页面名映射。
# 用户要求：所有跳到站内镜像页的超链接文字一律显示该页中文名（如 faq→常见问题），
# 无视原日文锚点词（D2P / 突破极限 等）。仅 zh 渲染生效；ja 站保留日文原貌。
# 角色页（characters）走浮窗逻辑、不跳转，不在此覆盖（避免角色名被改成「角色一览」）。
# ⚠️ 页名数据的唯一来源是 pagetitles.py（页面标题 / 侧栏 / 链接显示名共用）。
# 本文件此前自建一份 `_build_page_slug_zh()`：引用了不存在的 `_load_glossary()`
# 与 `load_registry().SLUG_MAP`，异常被 `except: pass` 吞掉，601 条 page_titles
# 从未生效。不要再在这里复制映射表。
def _page_name_for_href(href: str) -> "str | None":
    """若 href 指向站内镜像页（非外链、非纯锚点、非角色页），返回该页中文名；否则 None。"""
    if not href or href.startswith(("http://", "https://")):
        return None
    path = href.split("#", 1)[0]
    # 角色页走浮窗逻辑、不跳转，绝不能把角色名换成「角色一览」
    if "/characters/" in path or path.rstrip("/").endswith("characters.html"):
        return None
    return pagetitles.name_for_href(href)


def _classify_link(el, href: str) -> "dict[str, str]":
    """解析 <a> 的链接类型与元信息，供 build_page 写入 i18n links 表使用。

    返回 {kind, target_slug, has_img}：
      - kind: anchor(纯锚点#) / char(角色页/data-char) / external(http) /
              site(站内 .html) / other(脚本/编辑等)
      - target_slug: 站内页的 slug（site 类）；其余空
      - has_img: <a> 内含 <img> 则为 "1"
    """
    info: dict[str, str] = {"kind": "other", "target_slug": "", "has_img": ""}
    if el.find(".//img") is not None:
        info["has_img"] = "1"
    cls = (el.get("class") or "").lower()
    if "data-char" in el.attrib or "char-ref" in cls or "plugin-tooltip" in cls:
        info["kind"] = "char"
        return info
    if not href:
        info["kind"] = "anchor"
        return info
    if href.startswith("#"):
        info["kind"] = "anchor"
        return info
    if href.startswith("http://") or href.startswith("https://"):
        info["kind"] = "external"
        return info
    base = href.split("#", 1)[0].rstrip("/").split("/")[-1]
    if base.endswith(".html"):
        slug = base[:-5]
        if slug == "characters" or slug.startswith("characters/"):
            info["kind"] = "char"
        else:
            info["kind"] = "site"
            info["target_slug"] = slug
        return info
    # 其余（?cmd= 编辑/管理类、javascript: 等）→ other（渲染期会过滤）
    return info


# 匹配整段 HTML 标签（<...> 或 </...>），用于将「针」匹配限制在标签外的纯文本区域，
# 避免已包裹链接的显示名（如 <a>SSR</a> 里的 SSR）干扰后续短词（SR/R）的唯一性判断。
_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")


def _strip_tag_pairs(text: str) -> str:
    """递归移除所有 HTML 标签对（含其内部文本），仅保留标签外的纯文本。

    例：'a <a href=x>SSR</a> b' -> 'a  b'（<a>SSR</a> 整体被剔除，
    其显示文本 SSR 不再计入短词匹配）。"""
    prev = None
    cur = text
    while prev != cur:
        prev = cur
        cur = re.sub(r"<[A-Za-z][^>]*>.*?</[A-Za-z][^>]*>", "", cur, flags=re.S)
    return cur


def _count_outside_tags(text: str, sub: str, boundary: bool = False) -> int:
    """统计 sub 在标签外纯文本中的出现次数（标签及其中文本不计）。

    boundary=True 时仅在 sub 前后非 ASCII 字母/数字处计（用于 ASCII 缩写
    互为子串的场景，如 SSR/SR/R，避免 `R` 被 `SSR`/`SR` 内部的 R 误算）。"""
    if not sub:
        return 0
    plain = _strip_tag_pairs(text)
    if not boundary:
        return plain.count(sub)
    cnt = 0
    start = 0
    while True:
        i = plain.find(sub, start)
        if i < 0:
            break
        end = i + len(sub)
        before_ok = i == 0 or not plain[i - 1].isascii() or not plain[i - 1].isalnum()
        after_ok = end >= len(plain) or not plain[end].isascii() or not plain[end].isalnum()
        if before_ok and after_ok:
            cnt += 1
        start = end
    return cnt


def _wrap_needles_outside_tags(text: str, pairs: "list[tuple[str, str]]",
                               boundaries: "set[str] | None" = None) -> str:
    """在标签外纯文本中，按 pairs（已按 needle 长度降序）逐词原地包裹。

    每个标签外文本段独立处理：长词优先替换（replace(needle, repl, 1)），
    替换产生的新 <a> 标签在段内不再被短词命中（短词只在段剩余文本查找），
    从而 SR 不会钻进已包裹的 SSR 内部造成嵌套坏链。标签整体原样保留。
    boundaries 集合中的 needle 启用边界匹配（ASCII 缩写防子串误伤）。"""
    if not pairs:
        return text
    boundaries = boundaries or set()

    def _seg_wrap(seg: str) -> str:
        for needle, repl in pairs:
            if not needle or needle not in seg:
                continue
            if needle in boundaries:
                # 边界匹配：仅替换前后非 ASCII 字母数字的首次出现
                m = re.search(r"(?<![A-Za-z0-9])" + re.escape(needle) + r"(?![A-Za-z0-9])", seg)
                if m:
                    seg = seg[:m.start()] + repl + seg[m.end():]
            else:
                seg = seg.replace(needle, repl, 1)
        return seg

    out = []
    last = 0
    for m in _TAG_RE.finditer(text):
        out.append(_seg_wrap(text[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(_seg_wrap(text[last:]))
    return "".join(out)


def _load_char_terms() -> None:
    """角色浮窗 UI 标签 / 常用游戏术语值的 zh 词表（glossary/terms.yaml 的
    char_labels / char_values，JA→ZH，归一化 ja 精确匹配）。"""
    global _CHAR_LABEL_NORM, _CHAR_VALUE_NORM
    if _CHAR_LABEL_NORM is not None:
        return
    labels: dict = {}
    values: dict = {}
    if _TERMS_FILE.exists():
        try:
            loaded = yaml.safe_load(_TERMS_FILE.read_text(encoding="utf-8")) or {}
            labels = loaded.get("char_labels", {}) or {}
            values = loaded.get("char_values", {}) or {}
        except Exception as e:  # 词表损坏不应阻断渲染
            log.warning("[i18n char] 加载 glossary/terms.yaml 失败：%s", e)
    # 仅保留「真有替换」的条目（ja==zh 视为无需替换，跳过）
    _CHAR_LABEL_NORM = {_norm(k): v for k, v in labels.items() if k and v and k != v}
    _CHAR_VALUE_NORM = {_norm(k): v for k, v in values.items() if k and v and k != v}


def char_cell_zh(ja: str) -> "str | None":
    """角色浮窗单元格翻译：先专有名词/技能精翻（名字、必殺技/固有効果 名称与效果），
    再 UI 标签（名前/本名/レアリティ…），最后常用游戏术语值（近距離攻撃(物理)…）。
    命中且 zh≠ja 返回中文，否则 None（保留日文）。供 chara.py 注入单元格 zh 字段。"""
    if not ja:
        return None
    ov = _name_override(ja)
    if ov:
        return ov
    _load_char_terms()
    n = _norm(ja)
    if _CHAR_LABEL_NORM and n in _CHAR_LABEL_NORM:
        return _CHAR_LABEL_NORM[n]
    if _CHAR_VALUE_NORM and n in _CHAR_VALUE_NORM:
        return _CHAR_VALUE_NORM[n]
    return None


def char_label_zh(ja: str) -> "str | None":
    """角色浮窗「行首标签」(th) 译文：先 char_cell_zh（char_labels 标签表），
    再站点术语表兜底（char_sections，如 フレーバーテキスト→角色背景文本）。

    仅用于标签单元格；值单元格仍走 char_cell_zh / 页面 i18n（char_fill_all）。"""
    if not ja:
        return None
    zh = char_cell_zh(ja)
    if zh:
        return zh
    return _term_override(ja)


def _load_site_terms() -> None:
    """站点术语全站最高优先级覆盖词表：合并 glossary/terms.yaml 的
    char_sections / char_labels / char_values / inline_terms（JA→ZH，
    归一化 ja 整词精确匹配，ja==zh 视为无需替换跳过）。"""
    global _TERM_NORM, _TERM_SUB_RE, _TERM_SUB_MAP
    if _TERM_NORM is not None:
        return
    mapping: dict = {}
    sub_pairs: list = []
    if _TERMS_FILE.exists():
        try:
            loaded = yaml.safe_load(_TERMS_FILE.read_text(encoding="utf-8")) or {}
            for sec in ("char_sections", "char_labels", "char_values", "inline_terms"):
                for k, v in (loaded.get(sec, {}) or {}).items():
                    if k and v and k != v:
                        mapping[_norm(k)] = v
            # inline_terms 含假名条目 → 子串层（长词优先）
            for k, v in (loaded.get("inline_terms", {}) or {}).items():
                if k and v and k != v and _KANA_RE.search(k):
                    sub_pairs.append((k, v))
        except Exception as e:  # 词表损坏不应阻断渲染
            log.warning("[i18n terms] 加载 glossary/terms.yaml 失败：%s", e)
    _TERM_NORM = mapping
    sub_pairs.sort(key=lambda kv: len(kv[0]), reverse=True)  # 长词优先
    _TERM_SUB_MAP = {k: v for k, v in sub_pairs}
    _TERM_SUB_RE = re.compile("|".join(re.escape(k) for k, _ in sub_pairs)) if sub_pairs else None


def _load_link_terms() -> None:
    """中文译文「指定词汇 → 超链接」配置（glossary/link_terms.yaml）。

    按 slug 分组，每组 links 列表含 {ja, zh, href}；渲染时按 zh 词精确子串包裹 <a>。
    结构详见该 yaml 头部注释（含给 LLM 的说明）。失败不阻断渲染。"""
    global _LINK_TERMS, _LINK_JA_ZH, _LINK_HREF_ZH
    if _LINK_TERMS is not None:
        return
    _LINK_TERMS = {}
    _LINK_JA_ZH = {}
    _LINK_HREF_ZH = {}
    if not _LINK_TERMS_FILE.exists():
        return
    try:
        loaded = yaml.safe_load(_LINK_TERMS_FILE.read_text(encoding="utf-8")) or []
        for entry in loaded:
            if not isinstance(entry, dict):
                continue
            slug = entry.get("slug")
            links = entry.get("links") or []
            if not slug or not isinstance(links, list):
                continue
            norm_links: "list[dict]" = []
            for ln in links:
                if not isinstance(ln, dict):
                    continue
                ja = (ln.get("ja") or "").strip()
                zh = (ln.get("zh") or "").strip()
                href = (ln.get("href") or "").strip()
                if not zh or not href:
                    continue
                norm_links.append({"ja": ja, "zh": zh, "href": href})
                if ja:  # 建全局 ja→zh 索引（O(1) 查找用）
                    _LINK_JA_ZH[ja] = zh
                # 建全局 href 基名 → 中文显示名 索引（句末【】/原地包裹显示名兜底用）。
                # 两类都收，但「纯 ASCII 短缩写」（如分类页裸链接 `SSR`/`SR`/`R`/`NPC`）
                # 优先级最高——它才是日文原页链接文字本身，应照搬原文显示名；
                # 含 CJK 的变体（如 `SSR角色`/`SSR角色一覧` 这种日语「词」）仅作词表
                # 覆盖来源，绝不可反查覆盖裸缩写链接。同一 href 多条时：
                #  - 纯 ASCII 缩写（len 1-4 全 ASCII）：优先采用，且不被含 CJK 覆盖；
                #  - 含 CJK：取最短有效中文（去审计长句）。
                base = href.split("#", 1)[0].rstrip("/").split("/")[-1]
                if not base or not (1 <= len(zh) <= 8):
                    continue
                is_ascii = bool(re.fullmatch(r"[A-Za-z0-9]+", zh))
                cur = _LINK_HREF_ZH.get(base)
                if is_ascii:
                    # 纯 ASCII 缩写：最高优先，无条件覆盖（含 CJK 旧值也覆盖掉）。
                    if cur is None or not re.fullmatch(r"[A-Za-z0-9]+", cur) or len(zh) < len(cur):
                        _LINK_HREF_ZH[base] = zh
                elif re.search(r"[一-鿿]", zh):
                    # 含 CJK：仅当当前尚无更优（纯 ASCII）值时采用，取最短。
                    if cur is None or (not re.fullmatch(r"[A-Za-z0-9]+", cur) and len(zh) < len(cur)):
                        _LINK_HREF_ZH[base] = zh
            if norm_links:
                _LINK_TERMS.setdefault(slug, []).extend(norm_links)
    except Exception as e:  # 配置损坏不应阻断渲染
        log.warning("[i18n link_terms] 加载 glossary/link_terms.yaml 失败：%s", e)
        _LINK_TERMS = {}
        _LINK_JA_ZH = {}


def _ja_link_pairs_for_slug(slug: str) -> "list[tuple[str, str]]":
    """读取当页日文原页 HTML，返回其中所有正文 <a> 的 (链接文本, href) 列表。

    用于「锚定具体位置」：link_terms 的条目仅当「ja 命中原文某 <a> 文本 **且**
    该 <a> 的 href 与配置 href 一致」时才在中文套链接。这样同时满足：
      - 页面级：只处理本页原文出现的链接；
      - 文本具体位置级：同词在 A 处是链接、B 处是纯文本时，只在 A 处套，
        绝不在 B 处强加（href 双重锚定杜绝跨位置误套）。
    解析失败返回空列表（安全降级：该页不包裹任何 link_terms 链接）。
    结果按 slug 缓存（同 slug 整次 render 只解析一次 ja 文件）。
    """
    if slug in _JA_PAIRS_CACHE:
        return _JA_PAIRS_CACHE[slug]
    from pathlib import Path
    ja_file = Path(__file__).resolve().parent.parent.parent / "data" / "parsed" / "ja" / f"{slug}.html"
    if not ja_file.exists():
        return []
    try:
        # 必须显式 UTF-8 解码，否则日文原页字节被误当 Latin-1 导致匹配失效
        tree = lxml_html.document_fromstring(ja_file.read_text(encoding="utf-8"))
    except Exception:
        return []
    pairs: "list[tuple[str, str]]" = []
    # TOC / 导航 / 页眉页脚容器：其中的 <a> 是页面目录、侧栏导航，并非正文内联链接。
    # 若不过滤，TOC 里的词（如「よくある質問」）会被误判为「原文是链接」，
    # 导致正文标题（h2 里同名纯文本）被强加超链接（gacha.html#content_1_13 同类 bug）。
    # 注意：td/th（表格单元格）内的链接属正文，不可排除。
    _NAV_TAGS = {"nav", "header", "footer", "aside", "menu"}
    for a in tree.iter("a"):
        # 跳过位于导航/TOC 容器内的链接
        p = a.getparent()
        in_nav = False
        while p is not None:
            if p.tag in _NAV_TAGS:
                in_nav = True
                break
            p = p.getparent()
        if in_nav:
            continue
        txt = (a.text_content() or "").strip()
        href = (a.get("href") or "").strip()
        if txt and href:
            pairs.append((txt, href))
    _JA_PAIRS_CACHE[slug] = pairs
    return pairs


def _term_override(ja: str) -> "str | None":
    """站点术语最高优先级覆盖：节点 ja 归一化后恰为某术语 → 返回词表 ZH；否则 None。

    覆盖 char_sections（分段标题）/ char_labels（字段标签）/ char_values（术语值）/
    inline_terms（行内独立术语）。仅 zh 渲染调用。"""
    _load_site_terms()
    if _TERM_NORM is None:
        return None
    return _TERM_NORM.get(_norm(ja))


def _term_sub_override(text: str) -> str:
    """inline_terms 中含假名条目的子串替换（覆盖正文内嵌称呼/术语，如「長官さぁん」）。"""
    if not text:
        return text
    _load_site_terms()
    if _TERM_SUB_RE is not None:
        return _TERM_SUB_RE.sub(lambda m: _TERM_SUB_MAP[m.group(0)], text)  # type: ignore[union-attr]
    return text


def _load_high_freq_glossary() -> None:
    """全站高频游戏术语词表：glossary/high_freq.yaml 的 high_freq（JA→ZH）。

    拆分为两层（见模块常量说明）：
      - 含假名键 → 子串替换（_HF_SUB_RE / _HF_SUB_MAP），长词优先；
      - 纯汉字键 → 整词精确（_HF_EXACT_NORM，归一化 ja 精确匹配）。
    仅保留 ja!=zh 的条目（ja==zh 视为无需替换，跳过）。"""
    global _HF_SUB_RE, _HF_SUB_MAP, _HF_EXACT_NORM, _HF_ALL_NORM, _HF_PRECISE, _HF_PRECISE_SUB_RE, _HF_PRECISE_SUB_MAP
    global _HF_SAMESHAPE
    if _HF_SUB_MAP is not None or _HF_EXACT_NORM is not None:
        return
    data: dict = {}
    if _HIGH_FREQ_FILE.exists():
        try:
            loaded = yaml.safe_load(_HIGH_FREQ_FILE.read_text(encoding="utf-8")) or {}
            data = loaded.get("high_freq", {}) or {}
        except Exception as e:  # 词表损坏不应阻断渲染
            log.warning("[i18n high_freq] 加载 glossary/high_freq.yaml 失败：%s", e)
    sub_pairs: list[tuple[str, str]] = []
    exact_pairs: list[tuple[str, str]] = []
    # 子串替换的最短长度：2 字含假名条目（リア/アル/エル/キリ…）几乎全是人名片段，
    # 做子串会截断更长的专名（实测 レガリア → "レガ莉亚"、アルゴル → "阿尔ゴル"）。
    # 这类条目仍保留在 _HF_ALL_NORM 里做整词精确匹配，只是不参与句中子串替换。
    HF_SUB_MINLEN = 3
    for k, v in data.items():
        if not k or not v or k == v:
            continue
        if _KANA_RE.search(k):
            if len(k) >= HF_SUB_MINLEN:
                sub_pairs.append((k, v))   # 含假名且够长 → 子串
            else:
                exact_pairs.append((k, v))  # 含假名但过短 → 仅整词精确
        else:
            exact_pairs.append((k, v))     # 纯汉字 → 整词精确
    sub_pairs.sort(key=lambda kv: len(kv[0]), reverse=True)  # 长词优先
    _HF_SUB_MAP = {k: v for k, v in sub_pairs}
    _HF_SUB_RE = re.compile("|".join(re.escape(k) for k, _ in sub_pairs)) if sub_pairs else None
    _HF_EXACT_NORM = {_norm(k): v for k, v in exact_pairs}
    # 全量键（含假名）整词精确归一化：供 JA 精确匹配覆盖「已翻译中文」（如 レガリア→圣衣→王权）
    _HF_ALL_NORM = {_norm(k): v for k, v in data.items() if k and v and k != v}
    # 同形词集合（k == v）：词表显式标记「此词中日同形、无需翻译」（如 巫女、限定）。
    # ⚠️ 必须单独收录：上方 _HF_ALL_NORM 用 k != v 过滤掉了它们，导致这类词被判定为
    #   「词表未覆盖」而永久出现在待译清单里 —— 明明词表已经确认不用翻。
    _HF_SAMESHAPE = {_norm(k) for k, v in data.items() if k and v and k == v}
    # _precise 白名单：仅名单内的键参与「纠正已译中文」层（_learn_corrections），
    # 其余 high_freq 键仅做渲染期源文替换（安全，不回改已译中文）。名单键须已存在于 high_freq。
    # 注：ja==zh 的同形词（如 地上/魔女）天然不入 _HF_ALL_NORM，也无需纠正，静默跳过；
    #     仅当 _precise 键根本不在 high_freq 时（拼写错误）才告警。
    all_keys_norm = {_norm(k) for k in data if k}
    precise_list = (loaded.get("_precise") or []) if isinstance(loaded, dict) else []
    _HF_PRECISE = set()
    for key in precise_list:
        nk = _norm(key) if isinstance(key, str) else ""
        if nk and nk in _HF_ALL_NORM:
            _HF_PRECISE.add(nk)
        elif nk and nk not in all_keys_norm:
            log.warning("[i18n high_freq] _precise 键未在 high_freq 中找到，已忽略：%r", key)
    # _precise 非纯片假名条目（纯汉字 / 含平假名，如 神騎/現界/真夏）：对 zh 文本做
    # 「残留日文形 → 规范中文」子串替换，实现「即使在句子中也强制统一」。
    # 纯片假名条目已由上方 _HF_SUB_RE 覆盖（_HF_SUB_MAP），此处不重复，避免双重处理。
    # 安全依据：中日同形字 Unicode 不同（戦≠战、騎≠骑、現≠现…），故只命中残留日文，
    # 不会误改已译中文；长词优先（九大神騎 先于 神騎），避免截断复合词。
    precise_sub = [
        (k, _HF_ALL_NORM[nk])
        for k in _HF_PRECISE
        if (nk := _norm(k)) in _HF_ALL_NORM and nk not in _HF_SUB_MAP
    ]
    precise_sub.sort(key=lambda kv: len(kv[0]), reverse=True)
    _HF_PRECISE_SUB_MAP = {k: v for k, v in precise_sub} or None
    _HF_PRECISE_SUB_RE = (
        re.compile("|".join(re.escape(k) for k, _ in precise_sub)) if precise_sub else None
    )


def _load_r18_glossary() -> None:
    """R18 专用词表：glossary/r18.yaml 的 r18（JA→ZH）。

    来自 cidian/t1.md 的 galgame R18 词典，仅用于 R18 文本翻译流程的
    apply_glossary 覆盖（不进入全站 high_freq，避免污染通用术语表）。
    整词精确归一化：_R18_NORM。
    """
    global _R18_NORM
    if _R18_NORM is not None:
        return
    _R18_NORM = {}
    p = config.ROOT / "glossary" / "r18.yaml"
    if not p.exists():
        return
    try:
        loaded = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        data = loaded.get("r18", {}) or {}
    except Exception as e:
        log.warning("[i18n r18] 加载 glossary/r18.yaml 失败：%s", e)
        return
    for k, v in data.items():
        if k and v and k != v:
            _R18_NORM[_norm(k)] = v


def _load_retain_ja() -> None:
    """载入 glossary/retain_ja.yaml 的「保留原文」名单 → _RETAIN_SET（归一化 ja 集合）。

    容错：文件缺失/损坏只告警不阻断（与其余词表一致）。支持两种写法：
      retain: ["葵渚", ...]         # 列表
      retain: {葵渚: 画师, ...}      # 映射（值只是备注，不参与判定）
    """
    global _RETAIN_SET, _RETAIN_TPL, _RETAIN_RAW, _RETAIN_RAW_RE
    if _RETAIN_SET is not None:
        return
    _RETAIN_SET = set()
    _RETAIN_TPL = set()
    _RETAIN_RAW = []
    if not _RETAIN_FILE.exists():
        return
    try:
        loaded = yaml.safe_load(_RETAIN_FILE.read_text(encoding="utf-8")) or {}
    except Exception as e:
        log.warning("[i18n retain] 加载 glossary/retain_ja.yaml 失败：%s", e)
        return
    items: list = []
    if isinstance(loaded, dict):
        # retain：自动生成的人名/行标题；keep：中日同形短词（两者同等对待）
        for sec in ("retain", "keep"):
            v = loaded.get(sec) or []
            items.extend(v.keys() if isinstance(v, dict) else v)
    for it in items:
        if not (isinstance(it, str) and it.strip()):
            continue
        if any(ord(c) < 0x20 for c in it):
            # 含控制字符（\x01 换行占位等）的串不进名单：YAML 里非法，
            # 且块级「每段都保留」由 _retained_segments_all 逐段判定，无需整串登记。
            log.warning("[i18n retain] 跳过含控制字符的条目：%r", it[:40])
            continue
        n = _norm(it)
        _RETAIN_SET.add(n)
        _RETAIN_RAW.append(it)
        # 含数值的条目额外登记「数值模板」：如「第2部」→ 第<N>部（第3部 也保留原文），
        # 「※26年3月更新」→ ※<N>年<N>月更新。这些串在中文里本就同形，整族保留是正确的。
        if _TPL_NUM_RE.search(n):
            _RETAIN_TPL.add(_num_template(n))
    log.debug("[i18n retain] 保留原文名单 %d 条（数值模板 %d）",
              len(_RETAIN_SET), len(_RETAIN_TPL))
    # 原始串替换正则（长词优先）：判「译文是否已译完」时，先把这些**按站点规矩保留日文**
    # 的专名从译文里剥掉，再查残留假名。否则 ダイビート/アルダーク/ユーノ 这类名字
    # 会被当成「未译完的日文残留」，导致整块每个 run 都被重新导出、反复机翻（实测 2061 条
    # 待译里绝大多数正是这种：块级 zh 早已是中文，只因为句中含有保留日文专名）。
    raw = sorted({s for s in _RETAIN_RAW if s}, key=len, reverse=True)
    _RETAIN_RAW_RE = re.compile("|".join(re.escape(s) for s in raw)) if raw else None


def _retained_ja(ja: str) -> bool:
    """ja 是否在「保留原文」名单内（整串精确，或命中同族的数值模板）。

    命中语义：该串**无需翻译**——不进待译清单、不写 zh、渲染保留日文原文。
    用途：人名/声优名/画师名/五十音行标题（用户规则：这些一律保留日文）。
    """
    if not ja:
        return False
    _load_retain_ja()
    n = _norm(ja)
    if _RETAIN_SET and n in _RETAIN_SET:
        return True
    return bool(_RETAIN_TPL and _num_template(n) in _RETAIN_TPL)


# PukiWiki 插件指令行：`#region(` / `#includex(` / `#endregion` / `#contents` …
# 判定刻意收紧到「已知插件名 + 括号或直接结束」，避免把普通正文（如以 # 开头的标签行）误判。
_PLG_DIRECTIVE_RE = re.compile(
    r"^#(region|endregion|includex|include|contents|html|ref|ls|br|navi|topicpath)(?:\(|$)",
    re.I,
)


def _plugin_directive_block(ja: str) -> bool:
    """整块**每一行**都是 PukiWiki 插件指令（源码示例块）→ 恒保留日文原文。"""
    if not ja:
        return False
    segs = [s.strip() for s in ja.split(_BR_PH) if s.strip()]
    if not segs:
        return False
    return all(_PLG_DIRECTIVE_RE.match(s) for s in segs)


def _retained_segments_all(ja: str) -> bool:
    """块级：整块的**每一段**都在保留名单里（多名字单元格，voice-actors 索引那种）。

    这类块无需翻译：不列进待译清单，渲染期回退节点级、各节点仍渲染日文原文。
    """
    if not ja:
        return False
    segs = [s.strip() for s in ja.split(_BR_PH) if s.strip()]
    return bool(segs) and all(_retained_ja(s) for s in segs)


def _br_ph(s: str) -> str:
    """把 phrases/retain 写法里的可读换行标记 {br}（或导出标记 ⏎）还原为内部占位符。"""
    return (s or "").replace("{br}", _BR_PH).replace("{BR}", _BR_PH).replace(_BR_EXPORT, _BR_PH)


def _load_phrases() -> None:
    """载入 glossary/phrases.yaml 的整块/整句译文表 → _PHRASE_MAP（归一化 ja → zh）。

    同时归纳**数值模板** `_PHRASE_TPL`：表里含数值、且译文占位符个数一致的条目
    （如 `必殺充填11→必杀充能11`）会生成 `必殺充填<N> → 必杀充能<N>`，
    于是同族其它数值（`必殺充填15`）不必逐个登记。
    """
    global _PHRASE_MAP, _PHRASE_TPL, _PHRASE_MANUAL
    if _PHRASE_MAP is not None:
        return
    _PHRASE_MAP = {}
    _PHRASE_TPL = {}
    _PHRASE_MANUAL = {}
    data: dict = {}
    if _PHRASE_FILE.exists():
        try:
            loaded = yaml.safe_load(_PHRASE_FILE.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict) and isinstance(loaded.get("phrases"), dict):
                data = loaded["phrases"]
        except Exception as e:
            log.warning("[i18n phrases] 加载 glossary/phrases.yaml 失败：%s", e)
    # glossary/phrases_manual.yaml：**逐句译文**（整句/整块，人工或助手产出）。
    # 与生成表 phrases.yaml 分开存放：build_phrases.py 会整体重写 phrases.yaml，
    # 逐句译文若混在里面会被下一轮生成清掉。手工表后加载 → 同串时手工表优先。
    manual_file = _PHRASE_FILE.parent / "phrases_manual.yaml"
    if manual_file.exists():
        try:
            mload = yaml.safe_load(manual_file.read_text(encoding="utf-8")) or {}
            mdata = mload.get("phrases", {}) if isinstance(mload, dict) else {}
        except Exception as e:
            log.warning("[i18n phrases] 加载 glossary/phrases_manual.yaml 失败：%s", e)
            mdata = {}
        if isinstance(mdata, dict):
            data = {**data, **mdata}
            log.debug("[i18n phrases] 手工逐句译文 %d 条已并入", len(mdata))
            # 同时留一份**仅手工**的索引：渲染期用它压过可能错位的 ent.zh（见 _PHRASE_MANUAL 注释）
            _PHRASE_MANUAL = {
                _norm(_br_ph(k)): _br_ph(v)
                for k, v in mdata.items()
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
            }
    for k, v in data.items():
        if not (isinstance(k, str) and isinstance(v, str)):
            continue
        if not k.strip() or not v.strip():
            continue
        nk, nv = _norm(_br_ph(k)), _br_ph(v)
        _PHRASE_MAP[nk] = nv
        # 数值模板：原文与译文占位符个数必须一致，否则放弃（宁可漏，不写错）
        if _TPL_NUM_RE.search(nk):
            kt, vt = _num_template(nk), _num_template(nv)
            if kt.count(_TPL_PH) == vt.count(_TPL_PH):
                _PHRASE_TPL.setdefault(kt, vt)
    log.debug("[i18n phrases] 整块译文表 %d 条（数值模板 %d）",
              len(_PHRASE_MAP), len(_PHRASE_TPL))


# 数值模板层：把条目里的数值抽成占位符，同模板不同数值的条目自动共用译法。
# 动机（用户 2026-09-25 指出）：`速度 2.5` / `充填 13.4` / `速度 3.0` 只是数值不同，
# 逐个登记既啰嗦又必然漏；角色名+数值（`四の狩斧ゼブリエル 5秒（覚醒7.5秒）`）同理。
_TPL_PH = "\x02"                                   # 数值占位符（不可能是正常文本）
_TPL_SLOT = "\x03"                                 # 引号槽位占位符
_TPL_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
# 引号槽位：「少」「中」「ハルカ」这类**被引号包起来的值**也在变
#（如「参戦人数「少」で1回戦闘しよう」→「中」「多」「大量」四连）。
# 只取引号内的内容作槽位，括号本身两种语言写法一致，保留在模板里。
_TPL_SLOT_RE = re.compile(r"[「『]([^「」『』]{1,24})[」』]")
_SLOT_RESOLVING = False            # 防递归：槽位解析内部不再走模板层


def _num_template(s: str) -> str:
    """把串里的数值与引号槽位换成占位符，得到「模板」键。"""
    s = _TPL_NUM_RE.sub(_TPL_PH, s or "")
    return _TPL_SLOT_RE.sub(lambda m: m.group(0)[0] + _TPL_SLOT + m.group(0)[-1], s)


def _slot_zh(v: str) -> "str | None":
    """引号槽位值的译文：走既有各层（phrases 精确 / 词表 / 专名 / 保留原文）。

    拿不准就返回 None —— 模板整体放弃，条目留给真正的翻译（宁可漏，不写错）。
    """
    global _SLOT_RESOLVING
    if not v or _SLOT_RESOLVING:
        return None
    _SLOT_RESOLVING = True
    try:
        _load_phrases()
        n = _norm(v)
        if _PHRASE_MAP and n in _PHRASE_MAP:
            return _PHRASE_MAP[n]
        g = _glossary_zh(v)
        if g:
            return g
        nm = name_zh(v)
        if nm:
            return nm
        return v if _retained_ja(v) else None
    finally:
        _SLOT_RESOLVING = False


def _tpl_apply(tpl: "str | None", src: str) -> "str | None":
    """把 src 里的数值与槽位按顺序填回模板译文；个数不符则放弃（宁可漏也不写错）。

    数值统一 NFKC（全角→半角）：语义不变，但中文页里「（２次）」这类全角数字
    应与词表其余条目（「（2次）」）写法一致；小数点等一并归一。
    """
    if not tpl:
        return None
    nums = _TPL_NUM_RE.findall(src or "")
    slots = [m.group(1) for m in _TPL_SLOT_RE.finditer(src or "")]
    if len(nums) != tpl.count(_TPL_PH) or len(slots) != tpl.count(_TPL_SLOT):
        return None
    out = tpl
    for v in nums:
        out = out.replace(_TPL_PH, unicodedata.normalize("NFKC", v), 1)
    for v in slots:
        zh = _slot_zh(v)
        if zh is None:
            return None
        out = out.replace(_TPL_SLOT, zh, 1)
    return out


def _phrase_zh(ja: str) -> "str | None":
    """phrases.yaml 的整串译文（归一化匹配）；未收录返回 None。

    它在本模块里与词表同层生效：extract 跳过、块内分段跳过、fill 补齐分段、渲染期覆盖，
    因此「整块被单元格/换行切碎」的条目（`敵の` + `出現数`、`(期間限定)` 这种）
    在不写 zh 的情况下也能正确渲染，且不会逐段重复出现在待译清单里。

    除整串精确外，还支持**数值模板**兜底（见 _num_template）：表里已有
    `必殺充填11 → 必杀充能11`、`速度 2.5 → 速度 2.5` 这类同模板不同数值的条目时，
    同族的其它数值（`必殺充填15`、`速度 3.0`）自动沿用，不必逐个登记。
    """
    if not ja:
        return None
    _load_phrases()
    if not _PHRASE_MAP:
        return None
    n = _norm(ja)
    hit = _PHRASE_MAP.get(n)
    if hit is not None:
        return hit
    return _tpl_apply(_PHRASE_TPL.get(_num_template(n)), n)


def _phrase_manual_zh(ja: str) -> "str | None":
    """**手工**逐句表（phrases_manual.yaml）的整串译文；未收录返回 None。

    与 `_phrase_zh` 的区别只在**渲染期优先级**：手工条目是人工裁定的，
    要压过 i18n 里可能错位的旧 zh（如「時短チケット」被拆字机翻后存成「短 / 时 门票」），
    否则 build 的按 ja 回贴会把它一直写回来。生成表 phrases.yaml 不参与这个优先级
    （它是从 i18n 反推的，若压过 zh 会把旧值冻住）。
    """
    if not ja:
        return None
    _load_phrases()
    if not _PHRASE_MANUAL:
        return None
    return _PHRASE_MANUAL.get(_norm(ja))


def _high_freq_override(text: str) -> str:
    """含假名高频词子串替换（仅对 zh 文本中的日语假名片段生效，安全不污染中文）。"""
    if not text:
        return text
    _load_high_freq_glossary()
    if _HF_SUB_RE is not None:
        return _HF_SUB_RE.sub(lambda m: _HF_SUB_MAP[m.group(0)], text)  # type: ignore[union-attr]
    return text


def _high_freq_precise_sub(text: str) -> str:
    """_precise 非片假名条目（纯汉字/含平假名）的句中子串纠正：把 zh 文本里残留的日文形
    替换成规范中文（如 神騎→神骑、現界→现界、真夏→盛夏）。

    仅命中残留日文（中日同形字 Unicode 不同，不会误改已译中文）；长词优先。
    纯片假名 _precise 条目已由 _high_freq_override 覆盖，此处不重复。"""
    if not text:
        return text
    _load_high_freq_glossary()
    if _HF_PRECISE_SUB_RE is not None:
        return _HF_PRECISE_SUB_RE.sub(
            lambda m: _HF_PRECISE_SUB_MAP[m.group(0)], text  # type: ignore[union-attr]
        )
    return text


def _high_freq_exact(ja: str) -> "str | None":
    """纯汉字高频词整词精确覆盖：节点 ja 归一化后恰为某纯汉字键 → 返回词表 ZH；否则 None。"""
    _load_high_freq_glossary()
    if _HF_EXACT_NORM is None:
        return None
    return _HF_EXACT_NORM.get(_norm(ja))


def _high_freq_all(ja: str) -> "str | None":
    """全量高频词（含假名键）整词精确覆盖：节点 ja 归一化后恰为某键 → 返回词表 ZH；否则 None。

    与 _high_freq_exact 区别：此处含假名键（如 レガリア），仅用于「节点/单元格 ja 整词精确命中」
    时覆盖已翻译中文，绝不子串替换，故不会污染中文。"""
    _load_high_freq_glossary()
    if _HF_ALL_NORM is None:
        return None
    return _HF_ALL_NORM.get(_norm(ja))


def _tpl_path(slug: str) -> Path:
    return I18N_DIR / f"{slug}.template.html"


def _json_path(slug: str) -> Path:
    return I18N_DIR / f"{slug}.json"


def has_i18n(slug: str) -> bool:
    return _tpl_path(slug).exists() and _json_path(slug).exists()


def load_entries(slug: str) -> dict:
    p = _json_path(slug)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_entries(slug: str, entries: dict) -> None:
    p = _json_path(slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")


# 评论签名模式： -- [发送ID] 或 -- [发送ID] 日期(曜日) 时刻
_COMMENT_SIG_RESIDUAL_RE = re.compile(r"--\s*\[[^\]]+\]")


def _check_comment_sig_residual(entries: dict, slug: str) -> None:
    """build 后扫描 i18n 文本是否残留评论签名「 -- [ID] 」。

    解析期 _take 的 in_cmt 分支用 _COMMENT_SIG_CLEAN_RE 剥离，本函数双保险：
    一旦有残留即告警（不静默），避免签名污染译文或拼进角色名浮窗。
    """
    hits = 0
    for k, ent in _keys_of(entries).items():
        ja = ent.get("ja", "")
        if _COMMENT_SIG_RESIDUAL_RE.search(ja):
            hits += 1
            if hits <= 5:
                log.warning("[评论签名残留] %s %s: %s", slug, k, ja[:60])
    for blk in _blocks_of(entries).values():
        ja = blk.get("ja", "")
        if _COMMENT_SIG_RESIDUAL_RE.search(ja):
            hits += 1
            if hits <= 5:
                log.warning("[评论签名残留] %s blk: %s", slug, ja[:60])
    if hits:
        log.error("[评论签名残留] %s 共 %d 处未剥离，需检查 _COMMENT_SIG_CLEAN_RE", slug, hits)


def _keys_of(entries: dict) -> dict:
    return {k: v for k, v in entries.items() if k.startswith("key") and isinstance(v, dict)}


def _blocks_of(entries: dict) -> dict:
    b = entries.get("_blocks")
    return b if isinstance(b, dict) else {}


# ---------------------------------------------------------------- build ----

_RUN_ATTR = "data-i18n-run"  # 预处理阶段的句子块候选标记（build 后即被替换/移除）


def _inline_only(el) -> bool:
    for d in el.iterdescendants():
        if isinstance(d.tag, str) and d.tag.lower() not in _INLINE_TAGS:
            return False
    return True


def _ja_node_count(el) -> int:
    n = 1 if (el.text and _JA_RE.search(el.text)) else 0
    for d in el.iterdescendants():
        if isinstance(d.tag, str) and d.text and _JA_RE.search(d.text):
            n += 1
        if d.tail and _JA_RE.search(d.tail):
            n += 1
    return n


def _wrap_element_runs(el) -> None:
    """把 el 直接内容中的「行内连续段」（inline run）圈成句子块候选。

    run 以非行内子元素（嵌套 ul 回复等）或评论日期 span 为边界切分；
    run 内含 ≥2 个日文文本节点才成块（单节点本身即完整句子，无需成块）。
    - run 覆盖 el 全部内容 → 直接在 el 打 _RUN_ATTR（与旧行为一致，不加包装）。
    - 否则用 <span data-i18n-run> 包住 run 部分 → 修复评论正文（后跟日期
      span/嵌套回复 ul）与任何「行内文本+块级子元素」混排被拆成孤key 的问题。
    """
    def _boundary(c) -> bool:
        return (not isinstance(c.tag, str) or c.tag.lower() not in _INLINE_TAGS
                or _is_date_span(c) or not _inline_only(c))

    if isinstance(el.tag, str) and el.tag.lower() == "pre":
        # <pre> 承载正文（PukiWiki「行頭スペース / #pre」写法）：内部整段是**一个**
        # 文本节点且换行是字面 \n，按下面「≥2 日文文本节点才成块」的规则判不中 →
        # 会退化成单 key（多行只能挤进一条译文，走已废弃的「整句夹 ⏎」通道）。
        # 这里强制整块成 run：多行在 _walk 里按 _BR_PH 分段，走「分段送译 → 回填 →
        # 渲染还原 <br>」的正规通道。纯 ASCII 图/公式不含日文，成块后也不会被翻译。
        el.set(_RUN_ATTR, "1")
        return

    runs: list[dict] = []
    cur = {"src": None, "kids": [], "ja": 1 if (el.text and _JA_RE.search(el.text)) else 0}

    def _flush():
        nonlocal cur
        if cur and cur["ja"] >= 2:
            runs.append(cur)
        cur = None

    for child in el:
        if _boundary(child):
            _flush()
            cur = {"src": child, "kids": [],
                   "ja": 1 if (child.tail and _JA_RE.search(child.tail)) else 0}
        else:
            cur["kids"].append(child)
            cur["ja"] += _ja_node_count(child)
            if child.tail and _JA_RE.search(child.tail):
                cur["ja"] += 1
    _flush()
    if not runs:
        return

    n_children = len(list(el))
    for run in runs:
        # 覆盖整个元素内容：等价旧的元素级块，直接打标
        if run["src"] is None and len(run["kids"]) == n_children:
            el.set(_RUN_ATTR, "1")
            continue
        w = el.makeelement("span", {_RUN_ATTR: "1"})
        if run["src"] is None:
            w.text = el.text
            el.text = None
            el.insert(0, w)
        else:
            prev = run["src"]
            w.text = prev.tail
            prev.tail = None
            el.insert(el.index(prev) + 1, w)
        for kid in run["kids"]:
            w.append(kid)  # 连同 tail 一起移入


def _wrap_runs(root) -> None:
    """遍历树对每个非行内元素做 run 圈块（跳过 _SKIP_TAGS 与已圈的 run 内部）。"""
    def process(el):
        if isinstance(el.tag, str) and el.tag.lower() in _SKIP_TAGS:
            return
        if (el is not root and isinstance(el.tag, str)
                and el.tag.lower() not in _INLINE_TAGS):
            _wrap_element_runs(el)
        if el.get(_RUN_ATTR) is not None:
            return  # run 内部全为行内内容，无需再处理
        for child in list(el):
            if isinstance(child.tag, str) and child.get(_RUN_ATTR) is None:
                process(child)
    process(root)


_TBL_ID_ATTR = "data-tbl-id"   # table_sync 给同源表格打的标记（テーブル/xxx 子页名）
_EMBED_CLASS = "escah-embed-tbl"


def _excise_embedded_tables(frag, slug: str) -> int:
    """同源表格整块挖掉，留 `<div data-embed>` 占位（译文只留 provider 一份）。

    为什么（2026-11-13 用户反馈「改一处另一处没改」）：
      原站 `#table(テーブル/SSR)` 让 SSR 页与 キャラクター一覧 页显示同一张表，
      数据只有一份。镜像站此前各存一份 HTML + 一份译文 → 两边会漂移。
      这里让**非权威宿主页**不持有表格内容：build 时挖空，渲染时由
      `table_sync.inject_embeds` 把 provider 页渲染出的同一张表塞回来，
      于是数据与译文都只有 provider 那一份。

    2026-11-26 扩展：判据从「characters 聚合页白名单」放宽为「所有同源组里的
      非 provider 成员页」，于是 raid / raid-buff-debuff 的 3 张 3 宿主表也纳入去重。
      ⚠️ 逐表判：一页里还可能有「单宿主来源页」的专属表（raid-buff-debuff 有 10 张）
      —— 它们没有别的宿主能供给，挖掉就没人补，必须原样保留（见 `should_embed`）。
    """
    from . import table_sync

    if slug not in table_sync.embed_targets():
        return 0
    n = 0
    for t in frag.xpath(f".//table[@{_TBL_ID_ATTR}]"):
        tid = t.get(_TBL_ID_ATTR)
        if not tid or not table_sync.should_embed(slug, tid):
            continue
        div = t.makeelement("div", {"class": _EMBED_CLASS, "data-embed": tid})
        div.tail = t.tail
        parent = t.getparent()
        if parent is None:
            continue
        parent.replace(t, div)
        n += 1
    if n:
        log.info("[i18n build] %s：%d 张同源表格改由子页供给（见 table_sync）", slug, n)
    return n


def build_page(slug: str, fresh: bool = False) -> dict | None:
    """parsed/ja/<slug>.html → 模板 + 双语 JSON（净化/路由改写在此一次性完成）。

    `fresh=False`（**默认**）：按 **ja 文本内容**回贴已有译文。
    `fresh=True`：全量重翻，不回贴任何旧译文（zh 全空），用于更换翻译引擎等场景。

    为什么必须按「文本内容」而不是「key 编号」回贴：
      keyN / blkN 的编号由遍历顺序决定。原站只要增删一段，其后所有编号都会整体平移，
      按编号回贴会把 A 句的译文贴到 B 句上，造成大面积张冠李戴。
      按文本内容匹配则达到我们真正想要的效果：
        - 句子没变  → 保住译文（不重复消耗翻译、不丢人工精校成果）
        - 句子变了  → zh 留空，自动进入待译清单等待翻译
      因此 build 可以在每次同步时安全执行，不必再担心「清空全站译文」。
    """
    from .sitegen import _localize_routes, _sanitize_html  # 延迟导入避免环

    src = config.PARSED_JA_DIR / f"{slug}.html"
    if not src.exists():
        return None
    raw = src.read_text(encoding="utf-8")
    sanitized = _sanitize_html(_localize_routes(raw, slug))

    # ---- 旧译文索引：按 ja 文本归一化建立，与 key 编号无关 ----
    _old_key: dict[str, str] = {}   # 节点级：{_norm_ns(ja): zh}
    _old_blk: dict[str, str] = {}   # 块级：{_norm_ns(_strip_br(ja)): zh}（忽略排版差异）
    _old_src: dict[str, str] = {}   # 归一化 ja → 原文（失效报告用）
    _old_zh: dict[str, str] = {}    # 归一化 ja → **旧译文**（失效报告要带出来，见返回处）
    _used: set[str] = set()          # 本次实际命中回贴的归一化 ja
    if not fresh:
        old = load_entries(slug)
        for k, v in old.items():
            if re.match(r"^key\d+$", k) and isinstance(v, dict):
                ja = (v.get("ja") or "").strip()
                zh = (v.get("zh") or "").strip()
                if ja and zh:
                    _old_key.setdefault(_norm_ns(ja), zh)
                    _old_src.setdefault(_norm_ns(ja), ja)
                    _old_zh.setdefault(_norm_ns(ja), zh)
        for bv in (old.get("_blocks") or {}).values():
            if isinstance(bv, dict):
                ja = (bv.get("ja") or "").strip()
                zh = (bv.get("zh") or "").strip()
                if ja and zh:
                    _old_blk.setdefault(_norm_ns(_strip_br(ja)), zh)
                    _old_src.setdefault(_norm_ns(_strip_br(ja)), ja)
                    _old_zh.setdefault(_norm_ns(_strip_br(ja)), zh)

    def _mem(ja: str) -> str:
        """节点级（keyN）回贴：按 ja 文本查节点级索引。"""
        if not ja:
            return ""
        nk = _norm_ns(ja)
        zh = _old_key.get(nk)
        if zh:
            _used.add(nk)
        return zh or ""

    def _mem_blk(plain: str) -> str:
        """块级（blkN）回贴：按块整句查块级索引，再把换行数对齐到 ja。

        ⚠️ 不能靠「ja 是否含 _BR_PH」来区分节点级与块级 —— **多数块并不含换行**，
        用该条件判断会让大量无换行块错误地走节点级索引而查不到（实测丢 20/46）。
        两者必须走各自独立的索引。
        """
        if not plain:
            return ""
        nk = _norm_ns(_strip_br(plain))
        zh = _old_blk.get(nk)
        if zh:
            _used.add(nk)
        else:
            # 单句块：块整句可能恰好等于某个 keyN 的文本，退回节点级索引
            nk2 = _norm_ns(plain)
            zh = _old_key.get(nk2)
            if zh:
                _used.add(nk2)
            if not zh:
                return ""
        return _align_br(zh, plain.count(_BR_PH))

    try:
        frag = lxml_html.fragment_fromstring(sanitized, create_parent="div")
    except Exception:
        frag = lxml_html.fromstring(f"<div>{sanitized}</div>")

    # official-help：页末「ライセンス」模块（第三方著作物/字体商标声明）不展示，
    # 在 build 阶段从 frag 直接移除（含其 h2 标题与后续 infotxt 整块）。
    # 这样无论源 raw 如何变化，i18n build 都不再生该块，删除效果持久。
    if slug == "official-help":
        for h in frag.xpath(".//h2"):
            if (h.text or "").strip() == "ライセンス":
                parent = h.getparent()
                nxt = h.getnext()
                h.drop_tree()
                while nxt is not None:
                    nn = nxt.getnext()
                    nxt.drop_tree()
                    nxt = nn
                break

    # 同源表格：聚合页的表格交由子页供给（数据 + 译文都只有一份，见函数 docstring）
    _excise_embedded_tables(frag, slug)

    _wrap_runs(frag)  # 行内连续段预圈块（含评论正文，边界=日期 span/嵌套块级元素）

    entries: dict[str, dict] = {}
    blocks: dict[str, dict] = {}
    links: dict[str, dict] = {}
    kseq = bseq = lseq = 0

    def _take(text: str, blk: dict | None, in_cmt: bool, in_pre: bool = False) -> str | None:
        """文本节点 → key 占位。评论正文末尾「 -- [ID] 」签名保留字面量不进翻译。"""
        nonlocal kseq
        if not text:
            return None
        if in_pre:
            # <pre> 的换行是**字面 \n**（不是 <br>）：统一换成 _BR_PH，才能走
            # 「分段送译 → 回填 → 渲染还原」这条通道保住行结构（否则 _one_line 会把
            # 换行折成空格，整段挤成一行）。
            text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", _BR_PH)
        body, lit_tail = text, ""
        if in_cmt:
            # 评论正文末尾的发送签名（-- [ID] 或 -- [ID]日期(曜日)时刻）：纯元数据，
            # 正文绝不应显示。直接丢弃，不进翻译、不入模板字面量。
            body = _COMMENT_SIG_CLEAN_RE.sub("", text)
            if body != text:
                lit_tail = ""
        if not _JA_RE.search(body):
            if blk is not None:
                blk["parts"].append(body)  # 块内非日文片段也参与整句拼接
            return None
        kseq += 1
        k = f"key{kseq}"
        entries[k] = {"ja": body, "zh": _mem(body)}
        if blk is not None:
            blk["keys"].append(k)
            blk["parts"].append(body)
        return "{{" + k + "}}"

    def _walk(el, blk: dict | None, in_cmt: bool, in_pre: bool = False) -> None:
        nonlocal kseq, bseq, lseq
        if isinstance(el.tag, str) and el.tag.lower() in _SKIP_TAGS:
            return
        if isinstance(el.tag, str) and el.tag.lower() == "pre":
            in_pre = True   # <pre> 内部换行为字面 \n，按 BR 处理（见 _take）
        cls = el.get("class") or ""
        if "pcomment" in cls or "pcmt" in cls:
            in_cmt = True
        # 评论日期 span：不进待译，zh 照搬 + 星期词表替换（发送 ID/日期/时间元数据）
        if _is_date_span(el):
            if el.text and _JA_RE.search(el.text):
                kseq += 1
                k = f"key{kseq}"
                entries[k] = {"ja": el.text, "zh": _date_span_zh(el.text)}
                el.text = "{{" + k + "}}"
            return
        if not in_cmt and any(_is_date_span(c) for c in el):
            in_cmt = True  # 兜底：pcomment 之外的评论列表（含日期 span 即评论行）
        cur = blk
        if el.get(_RUN_ATTR) is not None:
            del el.attrib[_RUN_ATTR]
            if blk is None:
                bseq += 1
                bid = f"blk{bseq}"
                cur = {"id": bid, "keys": [], "parts": []}
                el.set(_BLK_ATTR, bid)
        ph = _take(el.text, cur, in_cmt, in_pre)
        if ph is not None:
            el.text = ph
        for child in el:
            # <br>（含 <br class="spacer"> 等）：排版换行，提取期原样吞进块整句会丢排版。
            # 改用占位符 _BR_PH 计入块 parts，使 blk.ja/blk.zh 携带换行信息，
            # 渲染期 _set_block_html 还原为 <br>。模板（节点级 {{keyN}}）里的 <br>
            # 由 tostring 原样保留，不受影响。
            if isinstance(child.tag, str) and child.tag.lower() == "br":
                if cur is not None:
                    cur["parts"].append(_BR_PH)
                # 关键：<br> 的 tail 文本（如「<br/>ある日突然終わりを告げた。」）
                # 必须照常收进 key/块，否则会整句丢失。原代码 continue 跳过了 tail 处理。
                ph = _take(child.tail, cur, in_cmt, in_pre)
                if ph is not None:
                    child.tail = ph
                continue
            if isinstance(child.tag, str):
                _walk(child, cur, in_cmt, in_pre)
            ph = _take(child.tail, cur, in_cmt, in_pre)
            if ph is not None:
                child.tail = ph
        # ---- 超链接壳定型（链接相关文本进 i18n links 表，满足「全文本进 i18n」）----
        # 显示名已由上面 _take 落入某个 keyN；此处登记 links[Ln] 指向它，并给 <a> 加
        # data-link 属性，供渲染期句末【显示名】消费。纯锚点仅加 class 隐藏符号。
        if isinstance(el.tag, str) and el.tag.lower() == "a":
            href = el.get("href", "") or ""
            info = _classify_link(el, href)
            if info["kind"] == "anchor":
                el.set("class", (el.get("class") or "") + " escah-anchor")
            else:
                m = _KEY_PH_RE.search(el.text or "")
                disp = m.group(1) if m else None
                if disp:
                    lseq += 1
                    lid = f"L{lseq}"
                    links[lid] = {
                        "href": href,
                        "kind": info["kind"],
                        "target_slug": info["target_slug"],
                        "has_img": info["has_img"],
                        "display_key": disp,
                    }
                    el.set("data-link", lid)
        if cur is not None and cur is not blk:
            plain = _norm("".join(cur["parts"]))
            blocks[cur["id"]] = {"keys": cur["keys"], "ja": plain,
                                 "zh": _mem_blk(plain)}

    _walk(frag, None, False)

    out = lxml_html.tostring(frag, method="html", encoding="unicode")
    if out.startswith("<div>") and out.rstrip().endswith("</div>"):
        out = out[len("<div>"):-len("</div>")]

    # 块内嵌 <img> 标记：渲染期为保图片会跳过这类块的块级回退，成员 key 的节点级译文
    # 才是唯一显示源 → extract/统计必须把成员视为「未被块覆盖」。否则空 zh 的 key
    # 既不进待译队列也不被回填，页面静默露日文（2026-10-18 实测 620 条 / 133 页）。
    try:
        _mfrag = lxml_html.fragment_fromstring(out, create_parent="div")
        for _mel in _mfrag.xpath(f".//*[@{_BLK_ATTR}]"):
            if _mel.xpath(".//img"):
                _mbid = _mel.get(_BLK_ATTR)
                if _mbid in blocks:
                    blocks[_mbid]["img"] = True
    except Exception:
        log.warning("[i18n build] %s 块内 img 标记失败", slug)
    if blocks:
        entries["_blocks"] = blocks
    # 链接壳表（显示名 key 已在 entries，此处仅登记壳+目标元信息，供渲染期/校验消费）
    if links:
        entries["_links"] = links
    # 评论签名残留校验：解析期 _take 的 in_cmt 分支应已剥净「 -- [ID] 」签名尾巴，
    # 若仍残留说明剥离逻辑有漏洞，立即告警（不静默放过，避免签名污染译文/角色名）。
    _check_comment_sig_residual(entries, slug)
    tpl = _tpl_path(slug)
    # 注：专有名词（名字）最高优先级替换在 render_locale 渲染期统一施加，
    # 不在此处改 JSON，以免破坏 LLM 句级翻译；随 build/渲染对所有页面自动生效。
    tpl.parent.mkdir(parents=True, exist_ok=True)
    tpl.write_text(out, encoding="utf-8")
    _save_entries(slug, entries)

    keys = _keys_of(entries)
    filled = sum(1 for e in keys.values() if e.get("zh"))
    # **旧译文失效**（2026-10-19）：旧库里有译文、但本次遍历再也没遇到相同 ja 的条目
    #   —— 原站把那句话改了/删了 → 这些人工译文被静默丢弃。不报出来的话，
    #   「同页更新后 build 了一次」看起来毫无损失，实际上可能丢了几十条精校成果。
    #   `lost_samples` **连旧译文正文一起给出**：重译时能参照原译文改，而不是从零翻
    #   （否则只能去 git 历史里刨）。样例上限 10 条/页，够用又不至于把报告撑爆。
    lost = sorted((set(_old_key) | set(_old_blk)) - _used) if not fresh else []
    lost_samples = [{"ja": (_old_src.get(k, k))[:120], "zh": _old_zh.get(k, "")[:160]}
                    for k in lost[:10]]
    return {"slug": slug, "keys": len(keys), "zh": filled, "blocks": len(blocks),
            "lost": len(lost), "lost_samples": lost_samples}


def build_all(slugs: list[str] | None = None, fresh: bool = False) -> None:
    from . import config as _cfg
    from .registry import load_registry
    from .snapshot import utcnow_iso

    targets = [e["slug"] for e in load_registry()]
    if slugs:
        wanted = set(slugs)
        targets = [s for s in targets if s in wanted or s.split("/")[-1] in wanted]
    ok = miss = reused = 0
    lost_pages: list[dict] = []
    lost_total = 0
    for i, slug in enumerate(targets, 1):
        r = build_page(slug, fresh=fresh)
        if r is None:
            miss += 1
        else:
            ok += 1
            reused += r.get("zh", 0)
            if r.get("lost"):
                lost_total += r["lost"]
                lost_pages.append({"slug": slug, "lost": r["lost"],
                                   "samples": r.get("lost_samples", [])})
        if i % 50 == 0 or i == len(targets):
            log.info("[i18n build] %d/%d（成功 %d，无源 %d，已回贴译文 %d）",
                     i, len(targets), ok, miss, reused)
    log.info("i18n build 完成：%d 页模板+JSON，%d 页无 ja 源，回贴旧译文 %d 条%s",
             ok, miss, reused, "（--fresh：全量重翻，未回贴）" if fresh else "")

    # 失效报告（入库留痕）：原站改了/删掉的句子，其人工译文不会被继承 —— 必须可见。
    if not fresh:
        out_dir = _cfg.DATA_DIR / "upstream"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "build_report.json").write_text(json.dumps({
            "generated_at": utcnow_iso(),
            "pages": ok,
            "keys_zh": reused,
            "lost_total": lost_total,
            "lost_pages": sorted(lost_pages, key=lambda d: -d["lost"])[:50],
            "note": "lost = 旧译文因原站改文/删段而失效；samples 带**旧译文**，重译时据此改",
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        if lost_total:
            top = "、".join(f"{d['slug']}({d['lost']})"
                            for d in sorted(lost_pages, key=lambda d: -d["lost"])[:8])
            log.warning("[i18n build] ⚠️ %d 条旧译文因原站改文/删段而失效（明细见 "
                        "data/upstream/build_report.json）：%s", lost_total, top)


# -------------------------------------------------------------- migrate ----

def _parse_numbered(text: str) -> dict[str, str]:
    """解析 `[标记] 内容`（条目可跨行）→ {标记: 内容}。标记=N/keyN/blkN。

    内容中出现的 `#` 注释行（extract 生成的「# 原文：…」参考）会被剔除，
    以免被误当成译文。旧版 [N] 文件无此类注释行，行为不变。
    """
    out: dict[str, str] = {}
    matches = list(_ENTRY_RE.finditer(text))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        raw = text[m.end():end]
        lines = [ln for ln in raw.split("\n") if not ln.lstrip().startswith("#")]
        out[m.group(1)] = "\n".join(lines).strip()
    return out


def _fill_from_page_map(slug: str, page_map: dict[str, str]) -> dict:
    """按「归一化 ja → zh」词典回填本页节点级与块级 zh（含去空白二级索引）。"""
    ns_map = {_norm_ns(k): v for k, v in page_map.items()}

    def _lookup(ja: str) -> str | None:
        return page_map.get(_norm(ja)) or ns_map.get(_norm_ns(ja))

    entries = load_entries(slug)
    filled = already = 0
    for ent in _keys_of(entries).values():
        if ent.get("zh"):
            already += 1
            continue
        zh = _lookup(ent.get("ja", ""))
        if zh:
            ent["zh"] = zh
            filled += 1
    for blk in _blocks_of(entries).values():
        if blk.get("zh"):
            continue
        zh = _lookup(blk.get("ja", ""))
        if zh:
            blk["zh"] = zh
            filled += 1
    _save_entries(slug, entries)
    empty = _count_untranslated(entries)
    return {"slug": slug, "filled": filled, "already": already,
            "empty": empty, "keys": len(_keys_of(entries))}


def _count_untranslated(entries: dict) -> int:
    """有效待译数：块内 keyN 若可被块级 zh 覆盖则不算缺。

    例外：块内嵌 `<img>`（blk["img"]）时，渲染期 render_locale 为保图片会**跳过该块的
    块级回退**，成员 key 的节点级译文才是唯一显示源 → 这类块**不得**把成员视为已覆盖，
    否则空 zh 的 key 既不进待译队列也不被回填，页面静默露日文（2026-10-18 实测 620 条）。
    """
    keys = _keys_of(entries)
    blocks = _blocks_of(entries)
    covered: set[str] = set()
    for blk in blocks.values():
        if blk.get("zh") and not blk.get("img"):
            covered.update(blk.get("keys", []))
    n = sum(1 for k, e in keys.items() if not e.get("zh") and k not in covered)
    for blk in blocks.values():
        if blk.get("zh"):
            continue
        if all(keys.get(k, {}).get("zh") for k in blk.get("keys", [])):
            continue
        # 含 img 的未译块：块级译文将来也用不上（渲染走节点级），其成员已逐条计入上面，
        # 块本身不再重复计数，避免虚高。
        n += 0 if blk.get("img") else 1
    return n


def _read_translated_source(slug: str) -> str | None:
    """读取某页旧译文源文本：优先 <slug>.txt；不存在时合并 `<base>-N.txt` 拆分文件。

    仅匹配 `^<base>-(\\d+)\\.txt$`（纯数字后缀），避免误吞 `raid-formations-*`、
    `raid-recommended-*` 等独立 slug 的拆分文件；拆分文件 [N] 跨文件连续（0 起），
    按数字序拼接后与 chunks translatable 索引对齐。
    """
    exact = TRANSLATED_DIR / f"{slug}.txt"
    if exact.exists():
        return exact.read_text(encoding="utf-8", errors="replace")
    base = slug.rsplit("/", 1)[-1]
    pat = re.compile(rf"^{re.escape(base)}-(\d+)\.txt$")
    parts = sorted(
        (p for p in TRANSLATED_DIR.glob(f"{base}-*.txt") if pat.match(p.name)),
        key=lambda p: int(pat.match(p.name).group(1)),
    )
    if not parts:
        return None
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in parts
    )


def migrate_page(slug: str) -> dict | None:
    """一次性迁移：旧 chunks.json [N] 原文 × _translated_texts/<slug>.txt（或拆分 <slug>-N.txt）[N] 译文。

    ⚠️ 仅按页配对，禁止旧全局 _manual_zh.json（跨页塌缩 + 错位脏数据）。
    """
    chunks_path = config.PARSED_JA_DIR / f"{slug}.chunks.json"
    if not chunks_path.exists() or not has_i18n(slug):
        return None
    src = _read_translated_source(slug)
    if not src:
        return None
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    translatable = [c for c in chunks if c.get("translate")]
    raw_map = _parse_numbered(src)

    page_map: dict[str, str] = {}
    pairs = 0
    for n, chunk in enumerate(translatable):
        zh = raw_map.get(str(n), "").strip()
        ja = _norm(chunk.get("text", ""))
        zh = re.sub(r"\s*†\s*$", "", zh)
        if not zh or not ja:
            continue
        # 译文与原文同形：含假名 → 视为未译跳过；无假名（中日同形词）→ 有效翻译
        if zh == ja and _KANA_RE.search(ja):
            continue
        # 同页同文重复出现时首译优先（与旧 load_page_override 语义一致）
        page_map.setdefault(ja, zh)
        pairs += 1

    r = _fill_from_page_map(slug, page_map)
    r["pairs"] = pairs
    return r


def migrate_all(slugs: list[str] | None = None) -> None:
    from .registry import load_registry

    targets = [e["slug"] for e in load_registry()]
    if slugs:
        wanted = set(slugs)
        targets = [s for s in targets if s in wanted or s.split("/")[-1] in wanted]
    total_filled = total_empty = pages = 0
    for slug in targets:
        r = migrate_page(slug)
        if r is None:
            continue
        pages += 1
        total_filled += r["filled"]
        total_empty += r["empty"]
        log.info("[migrate] %s：配对 %d，回填 %d，已有 %d，有效待译 %d",
                 r["slug"], r["pairs"], r["filled"], r["already"], r["empty"])
    log.info("迁移完成：%d 页，累计回填 %d，有效待译 %d", pages, total_filled, total_empty)


# -------------------------------------------------------------- extract ----

# 待译清单：译者手持、按日期一份，文件名 new_translation_<YYYYMMDD>.txt
# （new_translation_ 表意「新增翻译」+ 紧凑 8 位日期，无中文、无连字符，不影响执行）
TODO_PREFIX = "new_translation_"
_DATE_RE = re.compile(r"^\d{8}$")                      # YYYYMMDD
_TODO_NAME_RE = re.compile(r"^new_translation_\d{8}$")  # 待译清单文件 stem（不含 _translated 后缀）
_SEP_RE = re.compile(r"^===\s*([A-Za-z]+)\s*===$", re.M)
_ENTRY_LINE_RE = re.compile(r"^\[(\d+)\]\s*(.*)$", re.M)
_MAP_RE = re.compile(r"^# MAP\s+(.*)$", re.M)

# 文件开头固定指令（用户给定提示词原样）。不再附带中文【使用说明】，避免污染翻译。
# 页面用不可翻译的字母标记 ===A===/===B=== 分隔；页面↔标记映射记在 ASCII 行 # MAP（不被翻译）。
_TODO_INSTRUCTION = (
    "你是一名专业的日语翻译简体中文的游戏本地化翻译员，负责游戏《超昂大战》（エスカレーション・ヒロインズ）WIKI 内容翻译。严格遵循：每行格式为 `[N] 日文`，你必须返回 `[N] 中文`，N 与输入完全一致，不得遗漏、合并、重排或增删任何行，翻译的时候需要结合整个文本的上下文翻译。\n"
)


def _label(idx: int) -> str:
    """序号 → 不可翻译的字母标记：0→A, 1→B, …, 25→Z, 26→AA, 27→AB …（纯 ASCII，不进翻译）。"""
    s = ""
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def _parse_map(text: str) -> dict[str, str]:
    """解析 `# MAP A=<slug> B=<slug> …` → {label: slug}。ASCII 元数据行，翻译模型不会改动。"""
    m = _MAP_RE.search(text)
    if not m:
        return {}
    out: dict[str, str] = {}
    for part in m.group(1).split():
        if "=" in part:
            lbl, slug = part.split("=", 1)
            out[lbl] = slug
    return out


def _today() -> str:
    import datetime
    return datetime.date.today().strftime("%Y%m%d")


# 导出待译文件时，把不可见换行占位符 \x01 显示为可见标记 ⏎，
# 既不让翻译者误删/看不见，也不占用多余 token（只占 1 字符）。
# 回填时由 _restore_br 还原回 \x01（JSON 真值须保留 \x01 供渲染期还原 <br>）。
_BR_EXPORT = "⏎"


def _one_line(ja: str) -> str:
    return (ja or "").replace("\r", "").replace("\n", " ") \
        .replace(_BR_PH, _BR_EXPORT).strip()


def _restore_br(zh: str) -> str:
    """回填译文时把可见换行标记 ⏎ 还原为内部占位符 \x01。

    仅用于兼容**旧的**整条式清单（块整句里夹 ⏎）。新清单走段级拆分（_export_lines），
    待译文本里不再出现任何换行标记，本函数对它们是无操作。
    """
    return (zh or "").replace(_BR_EXPORT, _BR_PH)


# 段级条目：[blk12#1] / [blk12#2] —— 多行块按段拆分后的行 id。
#
# 为什么废弃旧的「整句夹 ⏎」方案：
#   它要求译文**精确保留** ⏎ 的数量与位置，而 ⏎ 是个人工/LLM 极易漏掉或多余的字符。
#   实测全站 20949 个已译块中有 427 条（2.04%）因此换行数不符，导致中文页的段落断行
#   与日文原页错位（271 条丢失换行、156 条凭空多出）。要求翻译者维护一个生僻 Unicode
#   标记本就不合理——这是把排版责任错误地压给了翻译环节。
#
# 新方案：extract 侧把多行块**按 \x01 拆成一段一条**，译文只需逐段照译；
#   回填时按段号顺序用 \x01 拼回，段数由 ja 决定并与译文强校验。
#   排版责任回到代码里，翻译者完全无感。
_SEG_ENTRY_RE = re.compile(r"^\[(key\d+|blk\d+)(?:#(\d+))?\]\s?(.*)$")


def _export_lines(tag: str, ja: str) -> "list[str]":
    """把一个待译条目展开为清单中的若干行。

    单行条目（keyN，或不含换行的 blkN）→ 一行 `[tag] 文本`。
    多行块（blkN 且 ja 含 _BR_PH）→ 拆成 `[tag#1]` `[tag#2]` ...，
    每行文本内**不含任何换行标记**；空段也照常输出，以保证段数与 ja 严格一致。
    """
    segs = ja.split(_BR_PH)
    if len(segs) <= 1 or not tag.startswith("blk"):
        return [f"[{tag}] {_one_line(ja)}"]
    # 逐段判断是否需要占用翻译量。三类段**跳过不占行**，段号仍按原始索引保留缺口
    # （如 #1、#3），fill 时按段号拼回、缺失的段按同样口径补齐，段结构不受影响：
    #   1) 空段（连续 <br> 或尾随 <br> 产生）—— 没有内容可翻
    #   2) 词表已整串覆盖的段（如「スタミナ」→「体力」「巫女」同形）
    #      —— 否则一个块里只要有**一个**段没覆盖，整块所有段都会被导出，
    #         翻译者就得把明明词表已有的译文再翻一遍（实测全站数千条这种浪费）。
    #   3) 中日同形 / 无翻译价值的段（「4倍」「30%」「※」「2026年6月26日」等）
    #      —— 这些本就是数字模板或纯符号，中日写法一致，无需人工翻译。
    #   4) 「保留原文」名单里的段（人名/声优名/画师名/五十音行标题）
    #      —— 多名字单元格（voice-actors 索引那种一格一堆名字）不该逐个人名送译；
    #         fill 时这些段由 _glossary_zh 原样回填 ja（见该函数）。
    out = []
    for i, s in enumerate(segs, 1):
        body = _one_line(s)
        if not body:
            continue
        if _glossary_covers(body) or _seg_reuse_as_is(body) or _retained_ja(body):
            continue
        out.append(f"[{tag}#{i}] {body}")
    return out


def _glossary_covers(ja: str) -> bool:
    """ja 整串是否已被词汇表覆盖，渲染期会自动翻，无需列入待译清单。

    覆盖表须与 apply_glossary 第 1 级 gnorm 完全对齐（terms/names/high_freq/r18
    四张；原 skills.yaml 已于 2026-08-31 移除），否则会出现「apply_glossary 已填
    zh、extract 仍送待译」的冗余。仅做「整串精确」判断（归一化 ja 命中词表键），
    不子串匹配——避免把『含 glossary 词但句子本身仍需翻译』的长句误删。
    """
    if not ja:
        return False
    _load_site_terms()
    _load_name_glossary()
    _load_high_freq_glossary()
    _load_r18_glossary()

    def _exact(s: str) -> bool:
        k = _norm(s)
        return bool((_TERM_NORM and k in _TERM_NORM)
                    or (_GLOSSARY_NORM and k in _GLOSSARY_NORM)
                    or (_HF_ALL_NORM and k in _HF_ALL_NORM)
                    or (_HF_SAMESHAPE and k in _HF_SAMESHAPE)   # 词表确认的同形词
                    or (_R18_NORM and k in _R18_NORM)
                    or _phrase_zh(s))                            # glossary/phrases.yaml

    if _exact(ja):
        return True

    # 多行块：整串没命中时，再看是否「每一段」都命中。
    # 块常由多个表格单元格被 <br> 拼成（如「制限\x01時間」、
    # 「単発\x01ガチャ\x01チケット」），拼起来词表当然没有，但拆开后每段词表都有译文。
    # 这种块无需送译 —— 没有 zh 时会走节点级渲染，各单元格 keyN 分别被词表覆盖，
    # 且模板里的 <br> 原样保留，排版不受影响。
    # 否则会导出大量「词表明明有译文却仍要翻一遍」的重复条目（实测全站 4070 条，8.6%）。
    if _BR_PH in ja:
        segs = [s.strip() for s in ja.split(_BR_PH) if s.strip()]
        if segs and all(_exact(s) for s in segs):
            return True

    n = _norm(ja)
    if _TERM_NORM and n in _TERM_NORM:
        return True
    if _GLOSSARY_NORM and n in _GLOSSARY_NORM:
        return True
    if _HF_ALL_NORM and n in _HF_ALL_NORM:
        return True
    if _R18_NORM and n in _R18_NORM:
        return True
    return False


def _seg_reuse_as_is(ja: str) -> bool:
    """段级「中日同形 / 无翻译价值，渲染期原样复用原文」判定。

    专用于多行块**内部**的单个段：extract 跳过（不占翻译量），fill 直接复用 ja。
    整条目层面的 `_should_skip_extract` 管不到块内段，故需此函数补齐。

    与 `_should_skip_extract` 的区别：只保留**复用原文安全**的几条规则，
    刻意不含 `_PUKIWIKI_UI_WORDS` —— 「編集」的中文是「编辑」，并非同形，
    复用原文会把日文漏进中文站。
    """
    if not ja:
        return True
    if not _HAS_CJK_RE.search(ja):          # 纯符号 / 纯数字 / 纯拉丁
        return True
    # 只由中日共用符号组成（「・」单字符格、连续分隔号）：无翻译价值。
    # ⚠ ・(U+30FB) 落在片假名 Unicode 区间，会骗过上面的 _HAS_CJK_RE，
    #   导致「・」这种空壳被当成待译段落逐格导出（实测全站 10 处）。
    if not re.sub(r"[・ーヽヾ\u3000\s]", "", ja).strip():
        return True
    if _DATETIME_RE.match(ja) and re.search(r"\d", ja):
        return True
    if (re.search(r"\d", ja) and _NUMERIC_TEMPLATE_RE.fullmatch(ja)
            and not re.search(r"[぀-ゟ゠-ヿ]", ja)):   # 含假名 → 是真实句子，不跳
        return True
    return False


def _glossary_zh(ja: str) -> str:
    """返回词表中 ja 的**整串**译文；未覆盖返回空串。

    供 fill 回填缺失段使用：extract 会主动跳过词表已覆盖的段（不占翻译量），
    回填时需要按段号把这些段补回来 —— 有译文的用译文；同形词（k == v）则用原文，
    因为词表已确认「这个词中日同形、无需翻译」。

    判定口径必须与 _glossary_covers 的 _exact 完全一致，否则会出现
    「extract 认为已覆盖而跳过、fill 却补不出译文」的空洞。
    """
    if not ja:
        return ""
    if _retained_ja(ja):
        return ja          # 保留原文（人名/声优名/画师名/行标题）：原样复用日文
    ph = _phrase_zh(ja)
    if ph:
        return ph          # glossary/phrases.yaml：整块/整串译文（优先于词表碎片）
    if _seg_reuse_as_is(ja):
        return ja          # 同形 / 无翻译价值：原样复用（如「4倍」「30%」「※」）
    _load_site_terms()
    _load_name_glossary()
    _load_high_freq_glossary()
    _load_r18_glossary()
    n = _norm(ja)
    for tbl in (_TERM_NORM, _GLOSSARY_NORM, _HF_ALL_NORM, _R18_NORM):
        if tbl and n in tbl:
            return tbl[n]
    if _HF_SAMESHAPE and n in _HF_SAMESHAPE:
        return ja          # 同形词：ja 即 zh
    return ""


# 结构化数字模板（中日同形，仅数字变化，无需人工翻译）。
# 形如「第459期」「阶梯抽卡1」「X次」「X-Y(消耗STN)」「灵魂xN」等。
# 这些在 extract 阶段直接跳过（永不再进待译清单），渲染期由模板同形层复用原文。
_NUMERIC_TEMPLATE_RE = re.compile(
    r"(?:"
    r"^第?\d+期$"                    # 第459期（整串，避免吞句子）
    r"|^阶梯抽卡\d+$"                # 阶梯抽卡1
    r"|^\d+次$"                      # 9次 / 19次
    r"|^\d+-\d+（?:\s*消費ST\d+）$"  # 5-6(消費ST15)
    r"|^（?:\s*第\d+段）$"           # （第2段）
    # ⚠️ 已移除原「[^xX]*x\d+$」（本意匹配「灵魂x10」这类「专名 x 数量」）。
    # 该分支的字符类 [^xX]* 可匹配**任意**字符（含日式汉字），导致
    # 「攻撃力上昇x3」这种纯汉字日语句被误判为数字模板而跳过（撃 是日式汉字需译，
    # 且该串不含假名，躲不过 _should_skip_extract 的假名保护）→ **永久缺译**。
    # 改用 fullmatch 也无效（该分支本就要求匹配到行尾）。
    # 按本项目「兜底=译」原则，此类串改为正常送翻：多翻一条的代价远小于永久缺译。
    # 若确需豁免某个具体模板，请新增一条**完整锚定**的分支。
    r"|^[^A-Za-z]*UP期間\d+$"        # 期間限定UP期間1
    r"|^第\d+回$"                    # 第2回 / 第3回（活动届次，中日同形）
    r"|^×\d+(?:\.\d+)?倍?$"          # ×2.5倍 / ×10 / ×75.0倍（倍率，中日同形）
    r"|^\d+(?:\.\d+)?倍$"            # 2.5倍 / 10倍
    r"|^\d+(?:\.\d+)?%$"             # 30% / 12.5%
    r"|^\d+(?:\.\d+)?$"              # 纯数字 0 / 100 / 2.5
    r")"
)
# 纯日期时间（如「2026年6月26日15時40分」「2026/06/26 15:40」）：
# 数字与单位都是中日同形，没有翻译价值，却因含「年月日時分」等汉字被当作日文送译。
_DATETIME_RE = re.compile(
    r"^[\d\s年月日時分秒:/.\-—～~()（）]+$"
)
# 页面元数据 / 编辑戳类（PukiWiki 最后更新时间等），本就不该显示、更不该翻译。
# 拼写变体：最終更新時間 / 最終更新日時 / Last-modified / 第N日：日期区间。
_METADATA_RE = re.compile(
    r"(?:"
    r"最終更新時間|最終更新日時|Last-modified"   # 最后更新时间（多种拼写）
    r"|第?\d+日："                                # 第4日：2025/12/10 〜 ...
    r"|^\s*最終更新"
    r")"
)

# 评论区发送签名（PukiWiki pcomment 插件）：「 -- [发送ID]YYYY-MM-DD(周X)HH:MM:SS 」。
# 这些是评论元数据，正文/角色名后绝不应显示。原站把它们嵌在角色吐槽列表里，
# 易与角色名拼在一起（如「超昂阿梅兹·幻梦……--[cn6xkqHPAqQ]2026-06-10(周三)20:07:20」）。
# 解析期 _strip_edit_stamps 的 _EDIT_STAMP_RE 不含前置空格/「-- 」，漏删这类；
# 渲染期兜底再剥一次，确保不进镜像页正文。
_COMMENT_SIG_RE = re.compile(
    r"\s*--\s*\[[^\]]*\]\d{4}-\d{2}-\d{2}\([^)]*\)\d{2}:\d{2}:\d{2}"
)


def _strip_comment_sig(text: str) -> str:
    """删除评论发送签名（-- [ID]YYYY-MM-DD(周X)HH:MM:SS）。

    同时应用更宽松的 _COMMENT_SIG_CLEAN_RE（覆盖中文破折号前缀
    如「已经删掉了——--[ID]时间」这类 -- 前非空白的变体），
    避免渲染期漏剥导致角色名/正文后拼接评论复发。
    """
    if not text:
        return text
    text = _COMMENT_SIG_RE.sub("", text)
    text = _COMMENT_SIG_CLEAN_RE.sub("", text)
    return text


# 日语句末标点（判断「完整句子」用：以之结尾即视为句子，否则为名词/属性碎片）
_SENT = set("。！？.!?")

def _is_ui_fragment(ja: str) -> bool:
    """UI 单词碎片判定：名词性标签 / 列表项 / 无句末标点的短名词属性词。

    ⚠️ 2026-08-27 起本函数**不再被 `extract` 调用**（8-14「只译完整句子、
    排除 UI 碎片」规则随翻译流程重构作废）。UI 碎片改由词表覆盖
    （`_glossary_covers` 跳过）+ `apply_glossary` 注入 i18n；词表未覆盖的
    进待译清单送谷歌翻译。本函数仅保留备用，不影响 extract 行为。
    """
    if not ja:
        return True
    if ja.startswith("・"):                          # 列表项标签（・栄石x15 等）
        return True
    if ja[-1] not in _SENT and len(ja) <= 10:        # 无句末标点的短名词/属性标签
        return True
    return False


def _should_skip_extract(ja: str, allow_ui_fragments: bool = False) -> bool:
    """extract 阶段直接跳过的串：元数据戳 + 结构化数字同形模板。

    ⚠️ 2026-08-27 起，8-14「只译完整句子、排除 UI 单词碎片」规则已作废
    （翻译流程重构，改用谷歌翻译 + 词表统一术语）。UI 单词碎片**不再**在
    extract 阶段无脑跳过：词表已整串覆盖的由 `_glossary_covers` 跳过（不进
    待译清单、靠 `apply_glossary` 注入 i18n）；词表未覆盖的碎片进入待译清单
    送谷歌翻译，避免再出现「被静默跳过、永远缺译」的情况。

    仅保留几类真正不该进清单的跳过：
      1) `_METADATA_RE`：PukiWiki 页面元数据戳（最后更新时间等），本就不该显示。
      2) `_NUMERIC_TEMPLATE_RE`：含数字、中日同形的数字模板（「第459期」等），
         渲染期模板同形层复用原文，无需逐条翻译。
      3) 无中日文字的串（纯符号 `※`、纯数字 `30%`、纯拉丁 `DMM`）——没有翻译价值。
      4) `_PUKIWIKI_UI_WORDS`：网站框架自带的编辑/查看类链接文字（「編集」等）。
         注意与 8-14 那条「排除 UI 碎片」的旧规则不同：旧规则无差别跳过所有短词，
         会造成永久缺译；这里只跳**确属网站框架**、游戏正文不会用到的少数几个词。

    `allow_ui_fragments` 参数保留兼容 official-help 调用点，但自 2026-08-27 起
    已无意义（UI 碎片不再被 extract 跳过），保留仅为不破坏调用签名。
    """
    if not ja:
        return True
    # 无中日文字 → 纯符号/纯数字/纯拉丁，无需翻译
    if not _HAS_CJK_RE.search(ja):
        return True
    # PukiWiki 网站框架词（「編集」实测 3181 次，是待译清单最大的单一噪音源）
    if _norm(ja) in _PUKIWIKI_UI_WORDS:
        return True
    # 纯日期时间：数字+年月日時分等，中日同形，无需翻译
    if _DATETIME_RE.match(ja) and re.search(r"\d", ja):
        return True
    if _METADATA_RE.search(ja):
        return True
    # 数字模板：含至少一个数字且**整体**形如上述模板（命中即跳过）。
    # 必须用 fullmatch 而非 search：模板中的 `[^xX]*x\d+$` 未锚定开头，用 search 时
    # 会退化成「后缀匹配」，把「攻撃力上昇x3」这类纯汉字日语句误判为数字模板而跳过
    # （撃 是日式汉字需译，且该串无假名，躲不过下面的假名保护）→ 永久缺译。
    if re.search(r"\d", ja) and _NUMERIC_TEMPLATE_RE.fullmatch(ja):
        # 排除含假名的真实句子（如「〜のSTEP」之类），仅纯同形模板才跳过
        if not re.search(r"[぀-ゟ゠-ヿ]", ja):
            return True
    # 5) **孤立单字片假名**：源 HTML 把词逐字拆开时产生（实测 `時短チケット` 被拆成
    #    時/短/チ/ケ/ッ/ト 六段），单独送机翻必然出垃圾 ——「チ→血、ケ→基、ト→到」，
    #    页面上拼成「时短的血基到」✗✗。该字的意义已由同词其余段承载（zh 为「省时券」），
    #    逐字翻译只会破坏它，故直接跳过。
    #    ⚠️ 只跳**单字片假名**（チ/ケ/ッ/ト 这类无独立语义的），不碰单字汉字/平假名 ——
    #    避免重回上面注释里那条「无差别跳过短词 → 永久缺译」的老坑。
    if len(ja.strip()) == 1 and re.fullmatch(r"[ァ-ヺー]", ja.strip()):
        return True
    return False


# 中日同形词白名单（中文里也如此写，渲染期原样复用，不进待译清单、不靠正则推断填 zh=ja）。
# 仅收明确的简体同形短词；繁体汉字句（戰う少女達等）不是同形词，须进待译。
_SAME_SHAPE_WORDS = {"世界", "地上", "魔女", "時間", "日", "月", "火", "水", "木", "金", "土"}

# 日文假名 / 日式扩展汉字范围（用于判断「串里是否仍含未翻的日文」）。
# 含半角片假名 \uff66-\uff9f：中文译文里不会出现 ｽﾀﾐﾅ 这种半角假名，出现即未翻完。
_JA_RESIDUAL_RE = re.compile(r"[぀-ゟ゠-ヿ㐀-䶿\uff66-\uff9f]")

# 上者的「严格版」：排除日中共用符号 ・ (U+30FB)，专供「译文是否已翻完」判定使用。
#   ・ 虽落在片假名 Unicode 区间，却是中日文通用的分隔号，中文译文里合法存在
#     （如「攻击力・魔法力（高）」「「觉醒之木R」・「觉醒之木SR」推荐投入角色」）。
#     若把它当作日文残留，这类**已完成**的译文会被永久判为「未译」→ 每轮同步反复
#     重译 → 谷歌译文覆盖已有优质译文（质量倒退）+ 白烧配额 + 待译清单永不收敛。
#     实测：3159 条「已译却判未译」中，・ 触发 1597 次，是最主要误判来源。
#   ー (U+30FC 长音符) 与 ヽヾ (U+30FD/30FE) **保留**为残留信号：前者几乎只出现在
#     未翻的片假名词里（如 カレーション），后者是日文专用叠字符号，中文不会使用。
_JA_RESIDUAL_STRICT_RE = re.compile(
    r"[぀-ゟ゠-ヺー-ヿ㐀-䶿]"   # 等价于 \u3040-\u309f \u30a0-\u30fa \u30fc-\u30ff \u3400-\u4dbf
)

# 纯拉丁/ASCII/数字（非日文，排除出待译）。
_ASCII_ONLY_RE = re.compile(r"^[\x00-\x7f\s]+$")

# 含「中日文字」的判断：既无假名也无汉字的串（纯符号 ※ / 纯数字 30% / 纯拉丁 DMM）
# 没有翻译价值，不应进待译清单。此前缺失该判断，导致全站数百条纯符号条目被导出。
# ⚠ 必须含**半角片假名** \uff66-\uff9f：源站里大量以半角写的日文（ｽﾀﾐﾅ／ｷｬﾗ／ﾃﾞﾊﾞﾌ／
#   ﾌｨｰﾙﾄﾞ）不含汉字与全角假名，漏掉这一段就会被判成「纯符号」而永远不翻译（静默缺译）。
_HAS_CJK_RE = re.compile(
    r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")

# PukiWiki 页面框架自带的编辑/查看类链接文字（站点 chrome，不是游戏内容）。
# 这些词在原站每个可编辑区块旁都有一份，出现次数极高（「編集」实测 3181 次），
# 若不排除会严重污染待译清单。注意只收**确属网站框架**的词：
# 「完了」「設定」等虽也在 UI 集合里，但游戏正文中同样常见，仍需正常翻译，故不列入。
_PUKIWIKI_UI_WORDS = {"編集", "閲覧", "差分", "履歴", "添付", "凍結"}


def _contains_japanese(s: str) -> bool:
    """串里仍含日文假名/日式扩展汉字 → 说明日文未翻完（或 zh 被污染成 ja）。"""
    return bool(_JA_RESIDUAL_RE.search(s or ""))


def _contains_japanese_strict(s: str) -> bool:
    """同 _contains_japanese，但忽略日中共用符号 ・ (U+30FB)。

    仅用于「译文是否已翻完」的判定（_is_translated）。理由见 _JA_RESIDUAL_STRICT_RE。
    """
    return bool(_JA_RESIDUAL_STRICT_RE.search(s or ""))


# 「中文（日文原文）」标注体例：译者在中文后补日文原词，属**刻意保留**，
# 例：『引擎（エンジン）』『克拉里斯（クラリス）』『黄金蜜妮（ゴールデンハニー）』。
# 实测 2471 条「含日文残留」的译文里 1611 条（65%）属此类，若当作未译去重译，
# 会破坏体例并丢失原文对照信息。判定「是否已译」时应忽略括号内的日文。
_ANNOT_PAREN_RE = re.compile(r"[（(][^（）()]*[）)]")
_CJK_ANY_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]")
# 引号体例（同属「标注」）：中文排版为主的「」『』，以及全角/半角双引号。
# 例：「ちょうこう」（读音）、「たかぶる → 昂る」（输入法转换）、
#     「ジシャフラスト_icon.png」（附件文件名）、「img」（页名）。
# 这些引号内的 kana **是正确译法的一部分**，不应被当成日文残留（详见 _residue_outside_annot）。
_QUOTED_LITERAL_RE = re.compile(r"「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"]*\"")


def _residue_outside_annot(zh: str, ja: str = "") -> bool:
    """括号（标注体例）**之外**是否仍有日文残留 —— 这才是真正的未译。

    2026-09-27 补充：**引号内**的日文同样属「标注体例」，不算残留。实测 83 条
    （`读音为「ちょうこう」`、`文字输入时可用「たかぶる → 昂る」转换`、
    `文件未找到：「ジシャフラスト_icon.png」页面「img」`）——这些 kana 是**故意保留**的
    读音或文件名，对它们是**正确译法**；原先只认 `（…）`，于是这些条目被判未译、
    反复进队列，CI 每次还会把读音/文件名再机翻破坏一遍 ✗。
    退化保护不变：整条只剩引号内日文（如 zh=「日本語」）仍判未译（见下方兜底）。

    2026-10-19 再补充：**译文里与日文原文相同的假名串**同样是刻意保留的专名
    （ダイビート／アルダーク／エスカ・ルビー…），按站点规矩这些名字保留日文原名。
    判定前先把它们剥掉，否则整块每个 run 都被判「未译」而反复重译 ——
    实测 2061 条待译里绝大多数正是这种（块级 zh 早已是中文）。
    """
    outside_annot = _ANNOT_PAREN_RE.sub("", zh or "")
    outside = _QUOTED_LITERAL_RE.sub("", outside_annot)
    # ① 剥「译文中与日文原文相同的假名串」= 译者刻意保留的专名
    if ja:
        ja_runs = set(re.findall(r"[\u30a0-\u30ff\u30fc]{2,}", ja))
        if ja_runs:
            kept = re.compile("|".join(re.escape(r) for r in sorted(ja_runs, key=len, reverse=True)))
            outside = kept.sub(" ", outside)
    # ② 剥词表/保留名单里登记的日文专名（**必须早于单假名剥离**）
    #    原站同一个专名常有多种写法（战部タカムネ：页名タカムネ／正文タカマル・タカムル），
    #    先把整串剥掉，才不会让单假名那一步把「タカムル」逐个字符啃到只剩一个
    #    不在日文里的字（实测残留一个「ム」→ 整块每轮重导出）。
    _load_retain_ja()
    _load_name_glossary()
    if _RETAIN_RAW_RE is not None:
        outside = _RETAIN_RAW_RE.sub(" ", outside)
    if _NAME_RE is not None:
        outside = _NAME_RE.sub(" ", outside)
    # ③ 最后剥单个假名：中文译名里常保留日文助词，如「七の賢腕シャムエル」的「の」。
    if ja:
        ja_kana = set(re.findall(r"[\u3040-\u30ff]", ja))
        if ja_kana:
            outside = "".join(" " if c in ja_kana else c for c in outside)
    if _contains_japanese_strict(outside):
        return True
    # 括号外已干净：仅当整条「只剩括号里的日文」时才仍判未译（退化译文，如 zh=「（テスト）」）。
    # 不可只看「括号外有无中文」——那会误伤大量合法的短括号译文（（1000个）/（※）/（蝴蝶）等）。
    # ⚠️ 兜底用 outside_annot（只剥 `（…）`）而非 outside（连引号一起剥）：
    #    整条被引号包住的合法译文（如 zh=「交给我吧，时贞（トキサダ）君♥」）在 outside 里
    #    会变成空串，用 outside 判定就会被误当成退化译文 ✗。
    return bool(_contains_japanese_strict(zh) and not _CJK_ANY_RE.search(outside_annot))


def _is_japanese_needs_translate(ja: str) -> bool:
    """ja 本身是否为「需译的日文文本」（解耦后待译判定的第 0 层）。

    返回 False（不进待译）的情形：
      - 空串
      - 纯拉丁/ASCII/数字（非日文，如 HP/Lv/STA）
      - 已知中日同形词白名单（世界/地上/魔女…渲染期原样复用）
    返回 True 的情形：
      - 含平假名/片假名/日式扩展汉字 → 是日文需译
      - 其余纯汉字（日式专名/整句，含繁体汉字句）→ 视为需译
    """
    if not ja:
        return False
    if _ASCII_ONLY_RE.fullmatch(ja):
        return False
    if _norm(ja) in _SAME_SHAPE_WORDS:
        return False
    # 兜底=译：走到这里的（含假名的日语句、纯汉字日语句、繁体汉字句、日式专名）
    # 一律视为需译。原实现在此用 if/else 分别 return True，两分支恒等，属无效分支。
    return True


def _numeric_template_zh(ja: str) -> str | None:
    """渲染期模板同形层：对「含数字、中日同形」的串直接复用原文作 zh。

    与 extract 过滤共用 _NUMERIC_TEMPLATE_RE，但这里是「渲染兜底」——
    对 zh 缺失、且命中数字同形模板的节点，返回 ja 本身（中文下数字+汉字与日文
    一致），避免把这类串当作漏译回退成日文整句。含假名的真实句子不命中，
    仍走正常漏译流程。
    """
    if not ja or not re.search(r"\d", ja):
        return None
    if re.search(r"[぀-ゟ゠-ヿ]", ja):
        return None
    # 同样必须 fullmatch，与 extract 侧保持一致（见 _should_skip_extract）。
    if _NUMERIC_TEMPLATE_RE.fullmatch(ja):
        return ja
    return None


def _block_segments_complete(zh: str, ja: str) -> bool:
    """多段块（含 `_BR_PH`）的译文是否**逐段完整**。

    背景（2026-09-26 实测）：块级已译判定只看整块（zh 非空、≠ja、无残留假名），
    于是一旦**某一段为空**，整块就被判「已译」而永不导出 —— 实测全站 205 块 / 288 段 /
    69 页存在这种静默缺口，中文页上那几行要么回退日文、要么整行消失 ✗。
    成因两类：① 机翻对个别段返回残留假名被闸门拦下留空；② 回填时行数错位，
    导致尾段没内容（内容其实挤在上一段里）。

    处理策略：判为**未译 → 整块重导出**（而不是只导出空段）。理由：整块重译后
    `fill` 会按段号把每段写回正确位置，顺带把②这类错位拉正；只补空段则错位仍在。

    段数不一致（ja 4 段 / zh 1 段）视为**未译**：渲染按段号对位，段数不同必然错位。
    空段（ja 自身为空，如连续 <br>）与「词表/同形/保留名单已覆盖」的段不参与判定
    —— 它们的 zh 留空是正常现象（渲染期自动处理）。
    """
    if _BR_PH not in ja:
        return True
    jsegs = ja.split(_BR_PH)
    # ⚠️ 译文里的换行写法不统一：有的用内部占位符 \x01，有的直接写了真换行 \n
    #   （人工翻译时常这样）。两者语义相同，判「逐段完整」前先归一化，否则段数
    #   对不上就被判未译 → 整块每个 run 反复重导出（实测 annihilation/raid 等页
    #   几百条待译正是这么来的）。
    zsegs = (zh or "").replace("\r\n", "\n").replace("\n", _BR_PH).split(_BR_PH)
    # 尾部的空段是「占位符/连续 <br>」的产物，两边都先丢掉再比：
    #   · 译文侧：5 段真译文 + 5 个空占位会被当成 10 段，与日文 6 段永远对不上；
    #   · 日文侧：`A\x01B\x01` 这种尾随占位会让日文多算一段，译文却已经译完。
    while zsegs and not zsegs[-1].strip():
        zsegs.pop()
    while jsegs and not _one_line(jsegs[-1]).strip():
        jsegs.pop()
    if len(zsegs) == len(jsegs):
        for j, z in zip(jsegs, zsegs):
            body = _one_line(j)
            if not body.strip():
                continue
            if _glossary_covers(body) or _seg_reuse_as_is(body) or _retained_ja(body):
                continue
            if _should_skip_extract(body):
                continue
            if not (z or "").strip():
                return False
        return True
    # 段数不一致 ≠ 没译完：人工翻译常把**相邻几段并成一句**，也常把**一句拆成两段**
    # （译文在 <pre> 里按真换行显示，视觉完全正确）。判据：非空译文段数与日文不同，
    # 且译文总字数 ≥ 日文总字数 50% → 认为是「已译完，只是分段不同」，放行。
    # 阈值取 50% 而非更高：日文译成中文字数本就只有 0.55~0.75 倍（汉字信息密度高），
    # 实测 annihilation blk2 完整译文 169 字 / 日文 251 字 = 0.67；只译一半的块
    # 大约在 0.3 左右，仍会被拦下继续进清单。
    jnz = [s for s in jsegs if _one_line(s).strip()]
    znz = [s for s in zsegs if s.strip()]
    if znz and len(znz) != len(jnz):
        jlen = sum(len(_one_line(s)) for s in jnz)
        zlen = sum(len(s.strip()) for s in znz)
        if jlen and zlen >= jlen * 0.5:
            return True
    return False


def _untranslated_items(slug: str, allow_ui_fragments: bool = False) -> list[dict]:
    """本页有效待译条目（确定性顺序），用于生成/回填待译清单。

    先块级整句（blk，整体未译的整句），后独立节点（key，未被已译块覆盖）。
    返回 [{kind:'block'|'key', id, ja}, ...]，顺序即清单中的 [N] 序号（N=index+1）。

    判定「是否进待译」的解耦逻辑（2026-08-27 修正，根治评论区漏译）：
      0) ja 本身是否为需译日文（_is_japanese_needs_translate）：同形词/拉丁排除；
      1) 已译判定须双条件：zh 非空 且 zh!=ja 且 zh 不含日文残留 → 视为已译跳过；
         否则（zh 空 / zh==ja 污染 / zh 含日文未翻完）→ 进待译；
      2) 保留原文名单(_retained_ja)：人名/声优名/画师名/五十音行标题 → 跳过（渲染保留日文）；
      3) 词表整串覆盖(_glossary_covers) → 跳过（渲染期自动翻）；
      4) 元数据戳 / 数字同形模板(_should_skip_extract) → 跳过。
    兜底=译：拿不准的（纯汉字日语句、繁体汉字句、含假名句）一律进待译，
    绝不在本环节靠正则推断「不译」去填 zh=ja（旧 apply_glossary 同形自填级已删除）。
    """
    entries = load_entries(slug)
    keys = _keys_of(entries)
    blocks = _blocks_of(entries)
    covered: set[str] = set()
    items: list[dict] = []

    def _is_translated(zh: str, ja: str) -> bool:
        """zh 是否代表已完成的译文。两种情形算已译：

          1) zh 是真正的译文：非空、≠ ja、且括号外无日文残留
             （放宽点：忽略日中共用分隔号 ・ 与「中文（日文原文）」标注体例，
               见 _JA_RESIDUAL_STRICT_RE / _residue_outside_annot）
          2) zh == ja，但 ja 本身**确实无需翻译**（词表同形词 / 数字日期模板 /
             PukiWiki 框架词 / 非日文串）

        第 2 条不可省：apply_glossary 的「同形自填」会把同形词的 zh 填成 ja，
        若这里一律把 zh == ja 判为未译，同形词就会**永远留在待译清单里死循环** ——
        词表明明已确认「巫女／限定 这类词无需翻译」，却每轮都被导出要求翻译。
        """
        if not zh:
            return False
        if zh != ja:
            return not _residue_outside_annot(zh, ja)
        return (_glossary_covers(ja)
                or _should_skip_extract(ja)
                or not _is_japanese_needs_translate(ja))

    for bid, blk in blocks.items():
        members = blk.get("keys", [])
        zh = blk.get("zh", "")
        ja = blk.get("ja", "")
        if _is_translated(zh, ja) and _block_segments_complete(zh, ja):
            # 含 img 的块：渲染期跳过块级回退，成员必须各自有译文，否则页面露日文
            if not blk.get("img"):
                covered.update(members)
            continue
        # 块 zh 为空、但每个成员 key 都已译好：渲染会走节点级回退，页面并不缺中文，
        # 再把整块送译只是白烧 token（实测 bedroom blk418 成员 6/6、blk539 成员 14/14
        # 全已译，块 zh 空 → 每轮都被当成「整块未译」重新导出）。
        if members and not blk.get("img") and all(
                _is_translated((keys.get(m) or {}).get("zh", ""),
                               (keys.get(m) or {}).get("ja", ""))
                for m in members):
            covered.update(members)
            continue
        if not _is_japanese_needs_translate(ja):
            covered.update(members)
            continue
        if _retained_segments_all(ja):
            # 保留原文（人名等）：整块都不必翻，成员一并标覆盖，避免拆成单节点漏出。
            covered.update(members)
            continue
        if _glossary_covers(ja):
            covered.update(members)
            continue
        if _should_skip_extract(ja, allow_ui_fragments=allow_ui_fragments):
            # ⚠️ 此处**不得**把 members 标为 covered。
            # 元数据戳/数字模板是**块级整句**的属性：只要整句里混进一句「最終更新」，
            # 整块就被跳过；若连带把成员 key 标记为 covered，块内的正文 key 将
            # 再也不会被单独送译 → 静默缺译。正确做法是放行成员，让它们各自判定：
            # 真正的元数据 key 会在下一个循环里被 _should_skip_extract 单独拦下，
            # 而正文 key 得以正常进入待译。
            continue
        items.append({"kind": "block", "id": bid, "ja": ja})
        if not blk.get("img"):
            covered.update(members)
    for k, ent in keys.items():
        if k in covered:
            continue
        zh = ent.get("zh", "")
        ja = ent.get("ja", "")
        if _is_translated(zh, ja):
            continue
        if not _is_japanese_needs_translate(ja):
            continue
        if _retained_ja(ja):
            continue
        if _glossary_covers(ja):
            continue
        if _should_skip_extract(ja, allow_ui_fragments=allow_ui_fragments):
            continue
        items.append({"kind": "key", "id": k, "ja": ja})
    return items


def apply_glossary() -> dict:
    """三级 inject：把词汇表与同形规则直接回填进各页 i18n JSON，使 i18n 成为完整翻译真值。

    注入优先级（只填 zh 为空、幂等、不动已有译文）：
      1) 专名/词表整串命中（names/high_freq/terms 合并 gnorm）
      2) 同形自填：纯 ASCII/全角拉丁串 与 中日同形词 → zh=ja（不进待译）
      3) 符号剥离命中：装饰符号包裹（[出撃設定]/・全員AUTO/◆大型ボス）核心词命中 gnorm
         → 符号原位保留 + 核心词译文
      4) 链接显示名注入：站内页链接 → 页面中文名（pagetitles.slug_titles()）；角色链接 → names 权威译名
         （这两个已是「全文本进 i18n」语义的一部分，绝不在渲染期旁路）
    仅 zh 为空才填，安全幂等。
    """
    from .glossary_scan import _strip_decor as _gs_strip_decor
    _load_name_glossary()
    _load_high_freq_glossary()
    _load_site_terms()  # terms.yaml：全站最高优先级覆盖，inject 时也须纳入
    _load_r18_glossary()  # R18 专用词表：覆盖 R18 文本里的 R18 术语
    _load_phrases()   # glossary/phrases.yaml：整块/整串译文（与词表同层注入）
    gnorm: "dict[str, str]" = {}
    if _PHRASE_MAP:
        gnorm.update(_PHRASE_MAP)
    if _TERM_NORM:
        gnorm.update(_TERM_NORM)
    if _GLOSSARY_NORM:
        gnorm.update(_GLOSSARY_NORM)
    if _HF_ALL_NORM:
        gnorm.update(_HF_ALL_NORM)
    if _R18_NORM:
        gnorm.update(_R18_NORM)
    if not gnorm:
        return {"pages": 0, "filled": 0, "skipped": 0}
    from .registry import load_registry
    targets = [e["slug"] for e in load_registry()]
    total_filled = 0
    pages = 0
    for slug in targets:
        if not has_i18n(slug):
            continue
        entries = load_entries(slug)
        filled = 0

        def _inject_one(ja: str) -> "str | None":
            """返回应填入的 zh；不满足任何一级则返回 None。

            仅填「确定正确」的译文：
              1) 专名/词表整串命中 → 译文
              3) 符号剥离命中 → 符号 + 译文
            注：旧第 2 级「同形自填 zh=ja」已于 2026-08-27 删除——
            它靠正则推断「不译」会把含平假名/繁体汉字的日文句误填成 ja 原文，
            导致 extract 误判已译而永久漏译。同形词改由 _untranslated_items
            的 _is_japanese_needs_translate 白名单在待译环节正确豁免，
            不再以「填 zh=ja」方式污染 i18n 真值。
            """
            # 1) 专名/词表整串命中
            z = gnorm.get(_norm(ja))
            if z:
                return z
            # 3) 符号剥离命中：核心词命中 gnorm → 符号 + 译文
            if ("[" in ja or "【" in ja or "・" in ja or "◆" in ja or "※" in ja):
                core = _gs_strip_decor(ja)
                if core and core != ja:
                    cz = gnorm.get(_norm(core))
                    if cz:
                        return ja.replace(core, cz)
            return None

        for ent in _keys_of(entries).values():
            if ent.get("zh"):
                continue
            zh = _inject_one(ent.get("ja", ""))
            if zh:
                ent["zh"] = zh
                filled += 1
        for blk in _blocks_of(entries).values():
            if blk.get("zh"):
                continue
            zh = _inject_one(blk.get("ja", ""))
            if zh:
                blk["zh"] = zh
                filled += 1
        # 4) 链接显示名注入（站内页/角色页，不进待译清单）
        for ln in (entries.get("_links") or {}).values():
            if ln.get("kind") == "site":
                dk = ln.get("display_key")
                if not dk or dk not in entries or entries[dk].get("zh"):
                    continue
                # 人名链接（角色页的 CV/イラスト 格）保留日文，绝不写成页面名：
                # 否则 370 页的声优/画师值会集体变成「声优一览」「原画索引」。
                if _retained_ja(entries[dk].get("ja", "")):
                    continue
                pg = pagetitles.slug_titles().get(ln.get("target_slug", ""))
                if pg:
                    entries[dk]["zh"] = pg
                    filled += 1
            elif ln.get("kind") == "char":
                dk = ln.get("display_key")
                if dk and dk in entries and not entries[dk].get("zh"):
                    disp_ja = entries[dk].get("ja", "")
                    nm = _name_override(disp_ja)
                    if nm:
                        entries[dk]["zh"] = nm
                        filled += 1
        if filled:
            _save_entries(slug, entries)
            total_filled += filled
            pages += 1
    return {"pages": pages, "filled": total_filled, "skipped": len(targets) - pages}


def cmd_glossary_fill(args) -> int:
    """i18n glossary-fill：把词汇表已覆盖的词填进各页 i18n（一次性真值）。"""
    res = apply_glossary()
    log.info("[i18n glossary-fill] 回填 %d 个词，涉及 %d 页（跳过 %d 页）",
             res["filled"], res["pages"], res["skipped"])
    print(f"glossary-fill: 回填 {res['filled']} 个词 / {res['pages']} 页")
    return 0


# --------------------------------------------------- phrases（整块真值注入）-----
# 为什么需要这条通道（而不是把词塞进 glossary/high_freq.yaml）：
#   · high_freq.yaml 会被 glossary_scan.py 重扫重写，实测现有 3552 条里只有 985 条
#     能保留（纯汉字同形条目 66/66 全丢）—— 往里加内容随时会被冲掉；
#   · _glossary_covers 只做「整串精确」（外加按 \x01 分段精确），救不了被单元格切断的
#     条目，而这类条目单独翻每一段都翻不出中文（「敵の」+「出現数」）；
#   · 直接写进 i18n 真值后，条目在 _is_translated 那层就是「已译」——下一轮 extract
#     自然不再导出，且块内成员 key 一并 covered，不会残留半句。
def phrase_fill(slugs: "list[str] | None" = None, apply: bool = True,
                revert: bool = False) -> dict:
    """把 glossary/phrases.yaml 的译文写进各页 i18n 真值（keys + blocks）。

    - 只填空 zh（幂等；绝不覆盖已有译文）；块要求换行数一致才写，否则跳过并告警；
    - revert=True 时反向：把 zh 恰好等于本表译文的条目清空（用于回退误注入）；
    - apply=False 时只统计与打印，不写盘（dry-run）。
    """
    from .registry import load_registry

    _load_phrases()
    if not _PHRASE_MAP:
        return {"hit": 0, "pages": 0, "br_mismatch": 0, "cleared": 0}
    targets = list(slugs) if slugs else [e["slug"] for e in load_registry()]
    hit = pages = br_bad = cleared = same = 0
    for slug in targets:
        if not has_i18n(slug):
            continue
        entries = load_entries(slug)
        changed = False
        for ent in list(_keys_of(entries).values()) + list(_blocks_of(entries).values()):
            ja = ent.get("ja") or ""
            zh = ent.get("zh") or ""
            want = _PHRASE_MAP.get(_norm(ja))
            if want is None:
                continue
            if revert:
                if zh and zh == want:
                    ent["zh"] = ""
                    cleared += 1
                    changed = True
                continue
            if _norm(want) == _norm(ja):
                # 本表只放**真译文**；同形/保留原文走 glossary/retain_ja.yaml 的 keep 段。
                # 若真按 zh==ja 写入，_is_translated 会判「未译」而每轮重复导出（历史坑）。
                same += 1
                continue
            if zh and _norm(zh) != _norm(ja):
                continue          # 已有真译文 → 绝不覆盖
            # zh 为空、或残留 zh==ja 污染（未译）→ 都可以用本表译文修正
            if ja.count(_BR_PH) != want.count(_BR_PH):
                log.warning("[phrases] 换行数不符，跳过：%s %r（ja %d / 表 %d）",
                            slug, ja[:40], ja.count(_BR_PH), want.count(_BR_PH))
                br_bad += 1
                continue
            if not apply:
                log.info("[phrases][dry] %s %r → %r", slug, ja[:40], want[:60])
                hit += 1
                continue
            ent["zh"] = want
            hit += 1
            changed = True
        if changed and apply:
            _save_entries(slug, entries)
            pages += 1
    return {"hit": hit, "pages": pages, "br_mismatch": br_bad,
            "cleared": cleared, "same_shape_skipped": same}


def cmd_phrase_fill(args) -> int:
    """i18n phrase-fill：把 glossary/phrases.yaml 注入各页 i18n（默认 dry-run）。"""
    res = phrase_fill(slugs=getattr(args, "pages", None),
                      apply=getattr(args, "apply", False),
                      revert=getattr(args, "revert", False))
    if getattr(args, "revert", False):
        print(f"phrase-fill(revert): 清空 {res['cleared']} 条 / {res['pages']} 页")
    elif getattr(args, "apply", False):
        print(f"phrase-fill: 写入 {res['hit']} 条 / {res['pages']} 页"
              f"（换行数不符跳过 {res['br_mismatch']}；同形条目跳过 {res['same_shape_skipped']}）")
    else:
        print(f"phrase-fill(dry-run): 将写入 {res['hit']} 条"
              f"（换行数不符跳过 {res['br_mismatch']}；同形条目跳过 {res['same_shape_skipped']}）；"
              f"加 --apply 才写盘")
    return 0


# ------------------------------------------------------------ 保留原文名单 -----
# 人名/声优名/画师名/五十音行标题 → glossary/retain_ja.yaml（不进清单、渲染保留日文）。
# 抽取只依赖**结构信号**，不做字符串形态猜测（曾经想按「短、无句末标点」筛，会漏也会误收）。
_RETAIN_INDEX_SLUGS = ("artists", "voice-actors")
# 从名单里排除的少数串：它们是**标签/占位**而非人名，中文该有对应写法，
# 归 glossary/phrases.yaml 处理（非公開→未公开 等），不能因为出现在人名位置就保留日文。
_RETAIN_SCAN_EXCLUDE = {"非公開", "【非公開】", "原画:【非公開】"}
# 历史 bug 的污染值：页面名被注入成人名格子的 zh（见 _page_name_for_href 的注释）。
# --apply 时顺带清掉，避免这些错值被其它消费方（浮窗/审计）读到。
_RETAIN_POLLUTION_ZH = {"声优一览", "原画索引"}


def retain_scan(apply: bool = False) -> dict:
    """扫描并生成「保留原文」名单（glossary/retain_ja.yaml）。

    三个来源，全部是结构信号：
      1) artists / voice-actors 两页里「页内锚点链接 href="#…"」的显示文本
         —— 这两页是画师/声优索引，锚点链接的显示名就是人名（含 あ行…わ行 行标题，
            行标题同样保留日文，否则按五十音排的索引对中文读者失去对应关系）；
      2) 全站 i18n 里 target_slug ∈ {artists, voice-actors} 的站内链接显示名
         —— 角色页 CV/イラスト 两格，与 (1) 同一批人名（双保险）；
      3) artists 页里形如「原画:<名单人名>」的标题 —— 原画二字中日同形，整串保留即可，
         否则同一批人名要和前缀组合出几十条待译项。
    """
    from .registry import load_registry

    names: "dict[str, str]" = {}   # ja → 来源备注

    def _add(text: str, src: str) -> None:
        t = (text or "").strip()
        if not t or len(t) > 30:
            return
        if t in _RETAIN_SCAN_EXCLUDE:
            return                      # 该译的标签（见常量注释），归 phrases.yaml
        if not (_HAS_CJK_RE.search(t) or re.search(r"[A-Za-z]", t)):
            return                      # 纯符号（↑ 等）不进名单
        names.setdefault(t, src)

    # (1) 索引页的页内锚点链接显示名
    ja_dir = config.DATA_DIR / "parsed" / "ja"
    for slug in _RETAIN_INDEX_SLUGS:
        p = ja_dir / f"{slug}.html"
        if not p.exists():
            log.warning("[retain-scan] 未找到 %s，跳过来源(1)", p)
            continue
        try:
            doc = lxml_html.document_fromstring(p.read_text(encoding="utf-8", errors="replace"))
        except Exception as e:
            log.warning("[retain-scan] 解析 %s 失败：%s", p, e)
            continue
        for el in doc.xpath('//a[starts-with(@href,"#")]'):
            _add(el.text_content(), f"{slug}锚点")

    # (2) 角色页等站内链接指向 artists/voice-actors 的显示名
    for e in load_registry():
        slug = e["slug"]
        if not has_i18n(slug):
            continue
        entries = load_entries(slug)
        keys = _keys_of(entries)
        for ln in (entries.get("_links") or {}).values():
            if ln.get("kind") != "site" or ln.get("target_slug") not in _RETAIN_INDEX_SLUGS:
                continue
            dk = ln.get("display_key")
            if dk and dk in keys:
                _add(keys[dk].get("ja", ""), f"{ln.get('target_slug')}链接")

    # (3) artists 页的「原画:<人名>」
    ap = I18N_DIR / "artists.json"
    if ap.exists():
        aent = load_entries("artists")
        for ent in list(_keys_of(aent).values()) + list(_blocks_of(aent).values()):
            ja = (ent.get("ja") or "").strip()
            if ja.startswith("原画:") and ja[3:].strip() in names:
                _add(ja, "artists原画标题")

    # 报告（无论是否写盘都产出，便于人工复核）
    rep = config.ROOT / "tools" / "_dev" / "_retain_scan.txt"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("\n".join(f"{k}\t{v}" for k, v in
                             sorted(names.items(), key=lambda kv: (-len(kv[0]), kv[0]))),
                   encoding="utf-8")

    header = (
        "# ============================================================================\n"
        "# 保留原文名单（不翻译、不进待译清单、渲染保留日文）  ESCH 双语镜像站\n"
        "# ----------------------------------------------------------------------------\n"
        "# 用途：人名 / 声优名 / 画师名 / 五十音行标题 —— 用户规则：这些一律用日文。\n"
        "# 机制：i18n._retained_ja 整串命中 → extract 跳过（不写 zh，渲染回退原文）。\n"
        "# 生成：python -m escah_pipeline.cli i18n retain-scan --apply（结构化抽取，见函数注释）\n"
        "# 维护：人名增减后重跑即可；本文件独立于 high_freq.yaml，不会被 glossary_scan 重写。\n"
        "# 复核清单：tools/_dev/_retain_scan.txt（每条附来源）\n"
        "# ============================================================================\n"
        "retain:\n"
    )
    body = "".join(f'  - "{k}"\n' for k, _ in sorted(names.items()))
    # keep 段（中日同形短词，由 tools/_dev/build_phrases.py 写入）必须原样保留 ——
    # 重跑本命令只更新 retain 段，绝不能冲掉 keep。
    old_keep: list = []
    if _RETAIN_FILE.exists():
        try:
            old = yaml.safe_load(_RETAIN_FILE.read_text(encoding="utf-8")) or {}
            k = (old or {}).get("keep") or []
            old_keep = list(k.keys()) if isinstance(k, dict) else list(k)
        except Exception:
            old_keep = []
    keep_all = sorted({k for k in old_keep if isinstance(k, str) and k.strip()
                       and not any(ord(c) < 0x20 for c in k)})
    keep_body = "".join(f'  - "{k}"\n' for k in keep_all)
    if not apply:
        print(f"retain-scan(dry-run): 候选 {len(names)} 条（keep 段保留 {len(keep_all)} 条）；"
              f"明细 {rep}；加 --apply 才写盘")
        return {"count": len(names)}

    _RETAIN_FILE.write_text(header + body + "\nkeep:\n" + keep_body, encoding="utf-8")
    global _RETAIN_SET
    _RETAIN_SET = None          # 让后续调用重新加载
    # 顺带清理历史污染：人名格子里被注入的页面名（「声优一览」「原画索引」）清空，
    # 使渲染回退日文原文。只清精确匹配的错值，不碰任何真实译文。
    cleaned = 0
    for e in load_registry():
        slug = e["slug"]
        if not has_i18n(slug):
            continue
        entries = load_entries(slug)
        changed = False
        for ent in list(_keys_of(entries).values()) + list(_blocks_of(entries).values()):
            if ent.get("zh") in _RETAIN_POLLUTION_ZH and _retained_ja(ent.get("ja", "")):
                ent["zh"] = ""
                cleaned += 1
                changed = True
        if changed:
            _save_entries(slug, entries)
    print(f"retain-scan: 写入 {len(names)} 条 → {_RETAIN_FILE}；"
          f"顺带清理人名格子的页面名污染 {cleaned} 条")
    return {"count": len(names), "cleaned": cleaned}


def cmd_retain_scan(args) -> int:
    """i18n retain-scan：结构化抽取「保留原文」名单（默认 dry-run）。"""
    retain_scan(apply=getattr(args, "apply", False))
    return 0


def _todo_present_slugs(text: str) -> set[str]:
    """已出现在待译清单中的页面 slug 集合（合并时跳过已有页面，避免冲掉译文）。"""
    return set(_parse_map(text).values())


def extract_todo(slugs: list[str] | None = None, date: str | None = None) -> str:
    """生成/追加待译清单 tools/_todo_translate/new_translation_<YYYYMMDD>.txt，并在同目录生成空白 new_translation_<YYYYMMDD>_translated.txt。

    - 文件开头固定为翻译指令（用户给定提示词原样，无中文使用说明）。
    - 页面用不可翻译的字母标记分隔：`===A===` `===B===` …（纯 ASCII，不进翻译）。
      页面↔标记 的映射记在 ASCII 元数据行 `# MAP A=<slug> B=<slug> ...`（不会被翻译）。
    - 条目为老格式「[N] 日文」（N 本页从 1 递增）；已译（JSON 有 zh）不出现；
      已列入的页面不重复追加（合并时只追加尚未列入的页面整段，续接字母标记）。
    - 同时创建空白的 `<日期>_translated.txt`：翻译模型把「[N] 中文」写进该文件
      （沿用同样的 ===X=== 分段与 [N] 序号），fill 从中取译文。
    """
    from .registry import load_registry

    if date is None:
        date = _today()
    if not _DATE_RE.match(date):
        raise ValueError(f"日期格式应为 YYYYMMDD（8 位，如 20260727），收到：{date}")

    reg = load_registry()
    targets = [e["slug"] for e in reg]
    if slugs:
        wanted = set(slugs)
        targets = [s for s in targets if s in wanted or s.split("/")[-1] in wanted]

    todo_path = TODO_DIR / f"{TODO_PREFIX}{date}.txt"
    translated_path = TODO_DIR / f"{TODO_PREFIX}{date}_translated.txt"

    # 既有页面（含标记）映射，用于增量追加时续接字母标记、跳过已有页面
    existing_map: dict[str, str] = {}
    if todo_path.exists():
        existing_map = _parse_map(
            todo_path.read_text(encoding="utf-8", errors="replace"))
    present = set(existing_map.values())
    idx = len(existing_map)  # 续接字母：已用到第 idx 个

    new_sections: list[str] = []
    map_pairs: list[str] = []
    pages = total = 0
    for slug in targets:
        if slug in present or not has_i18n(slug):
            continue
        # official-help 的基础 UI 词需用户亲自翻译，不跳过碎片
        items = _untranslated_items(slug, allow_ui_fragments=(slug == "official-help"))
        if not items:
            continue
        label = _label(idx)
        idx += 1
        lines = [f"[{i + 1}] {_one_line(it['ja'])}" for i, it in enumerate(items)]
        new_sections.append(f"\n==={label}===\n" + "\n".join(lines) + "\n")
        map_pairs.append(f"{label}={slug}")
        pages += 1
        total += len(lines)

    TODO_DIR.mkdir(parents=True, exist_ok=True)
    translated_path.touch()  # 空白译文文件（翻译模型产出后由 fill 取用）

    if not new_sections:
        log.info("无新增待译页面（或均已列入）：%s", todo_path)
        return str(todo_path)

    if todo_path.exists():
        cur = todo_path.read_text(encoding="utf-8", errors="replace")
        if cur and not cur.endswith("\n"):
            cur += "\n"
        # 续接 # MAP 行（合并已有映射 + 新页面映射）
        combined = dict(existing_map)
        for p in map_pairs:
            l, s = p.split("=", 1)
            combined[l] = s
        new_map_line = "# MAP " + " ".join(f"{l}={s}" for l, s in combined.items())
        cur = _MAP_RE.sub(lambda m: new_map_line, cur, count=1)
        todo_path.write_text(cur + "".join(new_sections), encoding="utf-8")
    else:
        header = _TODO_INSTRUCTION + "# MAP " + " ".join(map_pairs) + "\n"
        todo_path.write_text(header + "".join(new_sections), encoding="utf-8")
    log.info("待译清单已生成/追加：%s（%d 页 %d 条）", todo_path, pages, total)
    return str(todo_path)


# ----------------------------------------------------- dedup todo ------------
# 跨页去重待译清单：同一 ja 只在清单里出现一次，译文回填时按出现位置写回所有页。
# 产物：tools/_todo_translate/dedup_<YYYYMMDD>.txt（每个唯一 ja 一次，全局 [N]）
#       tools/_todo_translate/dedup_<YYYYMMDD>_index.json（N → [{slug,kind,id,ja}]）
_DEDUP_PREFIX = "dedup_"


def extract_dedup(date: str | None = None) -> str:
    """生成跨页去重待译清单：同一 ja 只列一次（你只需译一次），回填时按位置写回各页。

    词汇表（names/high_freq/terms/r18）已整串覆盖的词不列入——这些由 apply_glossary 填真值。
    """
    if date is None:
        date = _today()
    if not _DATE_RE.match(date):
        raise ValueError(f"日期格式应为 YYYYMMDD（8 位），收到：{date}")
    from .registry import load_registry

    reg = load_registry()
    targets = [e["slug"] for e in reg]

    # 归一化 ja -> 首次出现原文 + 出现位置列表
    seen_order: list[str] = []          # 去重后 ja（原文，_norm 后的键）
    occ: "dict[str, list[dict]]" = {}   # norm(ja) -> [{slug, kind, id, ja}]
    for slug in targets:
        if not has_i18n(slug):
            continue
        for it in _untranslated_items(slug):
            n = _norm(it["ja"])
            if n not in occ:
                occ[n] = []
                seen_order.append(n)
            occ[n].append({"slug": slug, "kind": it["kind"], "id": it["id"], "ja": it["ja"]})

    TODO_DIR.mkdir(parents=True, exist_ok=True)
    txt_path = TODO_DIR / f"{_DEDUP_PREFIX}{date}.txt"
    idx_path = TODO_DIR / f"{_DEDUP_PREFIX}{date}_index.json"

    lines = [_TODO_INSTRUCTION,
             "# 跨页去重清单：同一日文只译一次，译文回填时自动写回所有出现页。",
             f"# 共 {len(seen_order)} 条唯一待译（已排除词汇表已覆盖的词）。\n"]
    index = {}
    for i, n in enumerate(seen_order):
        lst = occ[n]
        ja0 = lst[0]["ja"]
        lines.append(f"[{i + 1}] {_one_line(ja0)}")
        index[str(i + 1)] = [
            {"slug": o["slug"], "kind": o["kind"], "id": o["id"]} for o in lst
        ]
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    idx_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    multi = sum(1 for n in seen_order if len(occ[n]) > 1)
    log.info("[i18n dedup] %s：%d 条唯一（其中 %d 条跨页重复），索引 %s",
             txt_path, len(seen_order), multi, idx_path)
    print(f"dedup: {len(seen_order)} 条唯一待译（{multi} 条跨页重复）-> {txt_path.name}")
    return str(txt_path)


def cmd_extract_dedup(args) -> int:
    """i18n extract-dedup：生成跨页去重待译清单。"""
    date = getattr(args, "date", None)
    extract_dedup(date=date)
    return 0


def apply_dedup(date: str | None = None) -> dict:
    """读 dedup_<date>.txt 译文，按 ja 回填到索引中所有出现位置的页 i18n JSON。

    仅填 zh 为空的 key/blk（不覆盖已有译文）；幂等，可重跑。
    """
    if date is None:
        # 取最新 dedup 文件
        cands = sorted(TODO_DIR.glob(f"{_DEDUP_PREFIX}*.txt"))
        if not cands:
            raise FileNotFoundError("未找到 dedup 清单，请先运行 i18n extract-dedup")
        txt_path = cands[-1]
        date = txt_path.stem[len(_DEDUP_PREFIX):]
    else:
        txt_path = TODO_DIR / f"{_DEDUP_PREFIX}{date}.txt"
    idx_path = TODO_DIR / f"{_DEDUP_PREFIX}{date}_index.json"
    if not txt_path.exists():
        raise FileNotFoundError(f"未找到 {txt_path}")
    if not idx_path.exists():
        raise FileNotFoundError(f"未找到索引 {idx_path}（清单生成时未产出索引）")

    index = json.loads(idx_path.read_text(encoding="utf-8"))
    # 解析译文：N -> zh
    trans: "dict[int, str]" = {}
    for line in txt_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\[(\d+)\]\s?(.*)$", line)
        if m:
            trans[int(m.group(1))] = m.group(2).strip()

    # 按页聚合：slug -> {kind_id: zh}，避免重复 load/save 同页
    by_page: "dict[str, list[tuple[str, str, str]]]" = {}
    for n_str, locs in index.items():
        zh = trans.get(int(n_str))
        if not zh:
            continue
        for loc in locs:
            by_page.setdefault(loc["slug"], []).append(
                (loc["kind"], loc["id"], zh))

    filled = 0
    saved_pages = 0
    for slug, edits in by_page.items():
        if not has_i18n(slug):
            continue
        entries = load_entries(slug)
        changed = False
        for kind, kid, zh in edits:
            target = (_keys_of(entries).get(kid) if kind == "key"
                      else _blocks_of(entries).get(kid))
            if target and not target.get("zh"):
                # dedup 清单仍是「块整句夹 ⏎」的旧格式，译文若未保留 ⏎ 会导致中文页
                # 排版与日文原页错位。这里做换行数强校验：宁可跳过不填，也绝不写入
                # 错位数据（缺失的译文下一轮 extract 会重新提出来）。
                ja = target.get("ja", "") or ""
                zh_restored = _restore_br(zh)
                if zh_restored.count(_BR_PH) != ja.count(_BR_PH):
                    log.warning("[dedup] %s[%s] 换行数不符（ja %d，zh %d）→ 跳过",
                                slug, kid, ja.count(_BR_PH), zh_restored.count(_BR_PH))
                    continue
                target["zh"] = zh_restored
                filled += 1
                changed = True
        if changed:
            _save_entries(slug, entries)
            saved_pages += 1
    return {"filled": filled, "pages": saved_pages}


def cmd_apply_dedup(args) -> int:
    """i18n apply-dedup：把去重译文回填到所有出现页。"""
    date = getattr(args, "date", None)
    try:
        res = apply_dedup(date=date)
    except FileNotFoundError as e:
        log.error("%s", e)
        print(f"错误：{e}")
        return 1
    print(f"apply-dedup: 回填 {res['filled']} 处 / {res['pages']} 页")
    return 0


# ----------------------------------------------------------------- fill ----

def _parse_labeled_sections(text: str) -> dict[str, dict[int, list[str]]]:
    """解析 `===X===` 分段 → {label: {N: [行...]}}。

    用 finditer 定位分隔符，避免 re.split 捕获组把标记本身塞进结果。
    文件头的翻译指令与 `# MAP` 行不含 [N] 条目，不会误当译文。
    """
    matches = list(_SEP_RE.finditer(text))
    sections: dict[str, dict[int, list[str]]] = {}
    for i, m in enumerate(matches):
        label = m.group(1)
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        nmap: dict[int, list[str]] = {}
        for mm in _ENTRY_LINE_RE.finditer(body):
            nmap.setdefault(int(mm.group(1)), []).append(mm.group(2))
        sections[label] = nmap
    return sections


def fill_todo(filename: str, slugs: list[str] | None = None) -> None:
    """从 new_translation_<YYYYMMDD>_translated.txt 取「[N] 中文」回填各页 i18n JSON；成功后把该文件移到 _translated_texts/。

    - filename 为待译清单（new_translation_<YYYYMMDD>.txt）；译文取自同目录同名 + _translated 的文件
      （里面是翻译模型产出的 ===X=== 分段 + [N] 中文）。
    - 页面↔标记 映射从待译清单的 `# MAP` 行读取（ASCII，不会被翻译）。
    - 每页按 _untranslated_items 顺序对齐 [N]（N=index+1）；同一 N 多行跳过与 ja 相同的行，取最后不同行。
    - 中日同形如仍含假名（=未译）跳过；译文写回 keyN.zh / blkN.zh。
    """
    path = Path(filename)
    if not path.is_absolute():
        path = TODO_DIR / filename
    if not path.exists():
        log.error("待译清单不存在：%s", path)
        return
    todo_text = path.read_text(encoding="utf-8", errors="replace")
    label_to_slug = _parse_map(todo_text)
    if not label_to_slug:
        log.error("待译清单缺少 # MAP 行，无法定位页面：%s", path)
        return

    translated_path = path.with_name(path.stem + "_translated" + path.suffix)
    if not translated_path.exists():
        log.error("译文文件不存在：%s（请先让翻译模型产出该文件）", translated_path)
        return
    sections = _parse_labeled_sections(
        translated_path.read_text(encoding="utf-8", errors="replace"))

    wanted = set(slugs) if slugs else None
    total_filled = 0
    for label, slug in label_to_slug.items():
        if wanted and slug not in wanted and slug.split("/")[-1] not in wanted:
            continue
        if not has_i18n(slug):
            log.warning("跳过（无 i18n 数据）：%s", slug)
            continue
        nmap = sections.get(label)
        if not nmap:
            continue
        # 与 extract 对称：official-help 清单生成时 allow_ui_fragments=True
        # （含 UI 单词碎片），fill 须用同一模式，否则 [N] 整体错位导致 0 回填。
        items = _untranslated_items(slug, allow_ui_fragments=(slug == "official-help"))
        entries = load_entries(slug)
        keys = _keys_of(entries)
        blocks = _blocks_of(entries)
        filled = 0
        for i, it in enumerate(items):
            N = i + 1
            raws = nmap.get(N)
            if not raws:
                continue
            ja_norm = _norm(it["ja"])
            cands = [r for r in raws if _norm(r) != ja_norm]
            if not cands:
                continue
            zh = cands[-1].strip()
            if not zh:
                continue
            if zh == ja_norm and _KANA_RE.search(zh):
                continue  # 中日同形如仍含假名 → 视为未译
            target = blocks.get(it["id"]) if it["kind"] == "block" else keys.get(it["id"])
            if not target:
                continue
            target["zh"] = _restore_br(re.sub(r"\s*†\s*$", "", zh))
            filled += 1
        if filled:
            _save_entries(slug, entries)
            total_filled += filled
            log.info("[fill] %s：回填 %d", slug, filled)

    if total_filled:
        log.info("fill 完成：累计回填 %d 条（来源 %s）", total_filled, translated_path.name)
        # 取成功后把译文文件移到 _translated_texts（已消费，移出待译目录）
        dest = TRANSLATED_DIR / translated_path.name
        TRANSLATED_DIR.mkdir(parents=True, exist_ok=True)
        translated_path.replace(dest)
        log.info("译文文件已移至：%s", dest)
        # 待翻译文件（<日期>.txt，含 # MAP 与 ===X=== 原文）同样移出待译目录，
        # 归档到 _texts_for_translation（保留原文 + 页面映射，作审计留痕）
        TEXTS_FOR_TRANS_DIR.mkdir(parents=True, exist_ok=True)
        todo_dest = TEXTS_FOR_TRANS_DIR / path.name
        if path.exists():
            path.replace(todo_dest)
            log.info("待翻译文件已移至：%s", todo_dest)
    else:
        log.info("fill：未回填任何条目（来源 %s）", translated_path.name)


# --------------------------------------------------- v2 按页 key 模式 ------
# 与旧 [N] 位置模式并存：新流程脚本/CI 用此模式，按页_日期命名、单页>1万字符切卷、
# 条目直接用 keyN/blkN（非位置序号），fill 按 key id 精确写回，彻底规避错位。
_PERPAGE_VOL_LIMIT = 10000  # 单卷字符上限


def extract_todo_per_page(date: str | None = None,
                          slugs: list[str] | None = None,
                          pages_file: str | None = None) -> "list[str]":
    """按页_日期生成待译清单（v2 key 模式）。

    - 每页：tools/_todo_translate/<slug>_<YYYYMMDD>.txt（条目 [keyN]/[blkN] 日文）
    - 单页累计 > 1万字符 → 切卷 _A/_B/...（每卷独立文件，卷内仍按 key id）
    - 每页伴随 <slug>_<YYYYMMDD>_index.json：{id: {ja, vol}}（key↔卷 映射）
    - pages_file：.workbuddy/diff_pages.json（action 用，[{"slug":...},...]）或 ["slug",...]
    返回生成的清单文件路径列表。
    """
    from .registry import load_registry
    if date is None:
        date = _today()
    if not _DATE_RE.match(date):
        raise ValueError(f"日期格式应为 YYYYMMDD（8 位），收到：{date}")

    if pages_file:
        pf = Path(pages_file)
        if not pf.is_absolute():
            pf = config.ROOT / pages_file
        if not pf.exists():
            raise FileNotFoundError(f"pages_file 不存在：{pf}")
        data = json.loads(pf.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            targets = [e.get("slug") for e in data.get("pages", data.get("added", [])) if e.get("slug")]
        elif isinstance(data, list):
            targets = [e.get("slug") if isinstance(e, dict) else e for e in data]
        else:
            targets = []
    else:
        targets = [e["slug"] for e in load_registry()]
    if slugs:
        wanted = set(slugs)
        targets = [s for s in targets if s in wanted or s.split("/")[-1] in wanted]

    TODO_DIR.mkdir(parents=True, exist_ok=True)
    generated: list[str] = []
    # —— 跨页/跨块去重（本次运行内）——
    # 同一文本（同 kind + 同归一化 ja）只在**首次出现的那一页**列出一次，其余出现位置
    # 不重复占用翻译量；回填时由 fill_todo_per_page 的「按 ja 广播」写回所有位置。
    # 实测全站待译 31661 次出现里只有 10275 条唯一文本（65% 是重复），
    # 同一页内也大量重复（annihilation 一页 490 行里 296 行是纯重复）。
    # 用 kind 参与键：块的 zh 带换行占位符，与节点级译文不可互换。
    seen: "dict[tuple[str, str], str]" = {}
    dup_skipped = 0
    for slug in targets:
        if not has_i18n(slug):
            # 该页已无 i18n 真值 → 同样属于「不再有待译」，也要清旧清单，
            # 否则上一轮的文件会永远留在目录里（实测：raid-002 的旧清单 54 行
            # 在引擎侧只剩 1 条待译时仍旧一直显示）。
            _remove_stale_todo(slug, date)
            continue
        items = _untranslated_items(slug, allow_ui_fragments=(slug == "official-help"))
        if not items:
            # ⚠️ 本页已无待译 → 必须**清掉上一轮的旧清单文件**。
            # 否则条目被词表/保留名单/phrases 覆盖后，旧清单仍留在目录里，让人以为
            # 「这些词还没处理」（实测：equip-022 的 攻撃力+20％、mq-047 的 第1部/Area46
            #  早已被覆盖，旧清单里却一直显示，用户一抽查就看到）。
            _remove_stale_todo(slug, date)
            continue
        kept: list[dict] = []
        for it in items:
            key = (it["kind"], _norm(it["ja"]))
            if key in seen:
                dup_skipped += 1
                continue
            seen[key] = slug
            kept.append(it)
        items = kept
        # ⚠️ 段级覆盖再筛一次：多行块若**每一段**都已被词表 / 中日同形 / 保留名单覆盖，
        #    `_export_lines` 一个 [id] 行都不会产出，但 items 仍非空 → 会写出「只有表头注释
        #    + 一份 index.json」的空清单（实测 raid / raid-formations / raid-buff-debuff /
        #    shop / skills / unique-effects 六页常驻这种空文件：用户一抽查以为还有待译，
        #    progress 也把文件名当清单计数）。
        #    按「实际是否产出行」过滤后，这类页会落到下面的 _remove_stale_todo 分支被清掉。
        items = [it for it in items if _export_lines(it["id"], it["ja"])]
        if not items:
            # ⚠️ 本页已无待译 → 必须**清掉上一轮的旧清单文件**。
            # 否则页面条目被词表/保留名单/phrases 覆盖后，旧清单仍留在目录里，
            # 让人以为「这些词还没处理」（实测踩过：mq-046 的 key2 早已被保留名单覆盖，
            # 旧清单里却一直显示 第2部Area1）。
            _remove_stale_todo(slug, date)
            continue
        # 分卷：按顺序累计字符，超 1万切新卷
        safe = slug.replace("/", "__")  # slug 含 /（如 characters/xxx）不能作路径，安全化
        vols: list[list[dict]] = [[]]
        cur = 0
        for it in items:
            c = len(it["ja"]) + 8  # 估算 [keyN] 前缀
            if cur + c > _PERPAGE_VOL_LIMIT and vols[-1]:
                vols.append([])
                cur = 0
            vols[-1].append(it)
            cur += c
        for vi, vitems in enumerate(vols):
            suffix = f"_{chr(ord('A') + vi)}" if len(vols) > 1 else ""
            fname = f"{safe}_{date}{suffix}.txt"
            fpath = TODO_DIR / fname
            lines = [_TODO_INSTRUCTION,
                     f"# 页 {slug} 卷 {vi + 1}/{len(vols)}（v2 key 模式：条目 [keyN]/[blkN] 直接对应 i18n id；"
                     f"多行块拆成 [blkN#1] [blkN#2] ... 逐段翻译，文本内无换行标记）\n"]
            for it in vitems:
                tag = it["id"]  # keyN 或 blkN，已是 i18n 真 id
                lines.extend(_export_lines(tag, it["ja"]))
            fpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
            generated.append(str(fpath))
        # index.json
        index: dict[str, dict] = {}
        for vi, vitems in enumerate(vols):
            suffix = f"_{chr(ord('A') + vi)}" if len(vols) > 1 else ""
            fname = f"{safe}_{date}{suffix}.txt"
            for it in vitems:
                index[it["id"]] = {"ja": it["ja"], "vol": fname, "kind": it["kind"]}
        idx_path = TODO_DIR / f"{safe}_{date}_index.json"
        idx_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
        log.info("[i18n extract v2] %s：%d 条 → %d 卷，index %s", slug, len(items), len(vols), idx_path.name)
    print(f"extract v2: 生成 {len(generated)} 个清单文件（按页_日期，key 模式）"
          f"；跨页/跨块去重跳过重复条目 {dup_skipped} 条"
          f"（同一文本只列一次，fill 时按内容广播回填）")
    return generated


def _remove_stale_todo(slug: str, date: str) -> int:
    """删除某页在指定日期下的旧清单文件（清单/index/分卷），不动 *_translated.txt。

    只匹配「<safe>_<date>[_[A-Z]].txt」与「<safe>_<date>[_[A-Z]]_index.json」两种确切形态，
    所以译文文件（..._translated.txt）与其它日期/其它页的文件都不会被误删。
    """
    safe = slug.replace("/", "__")
    removed = 0
    pats = [f"{safe}_{date}.txt", f"{safe}_{date}_index.json"]
    for ch in "ABCDEFGH":
        pats += [f"{safe}_{date}_{ch}.txt", f"{safe}_{date}_{ch}_index.json"]
    for name in pats:
        p = TODO_DIR / name
        if p.exists():
            try:
                p.unlink()
                removed += 1
            except OSError as e:
                log.warning("[i18n extract] 清理旧清单失败 %s：%s", p, e)
    if removed:
        log.info("[i18n extract] %s 已无待译 → 清理旧清单 %d 个", slug, removed)
    return removed


def fill_todo_per_page(date: str | None = None, slugs: list[str] | None = None) -> None:
    """v2 key 模式回填：读 <slug>_<date>_translated.txt（[keyN]/[blkN] 中文）+ _index.json，
    按 id 精确写回 i18n JSON（非位置 [N]，无错位风险）。

    译文文件由翻译模型产出（与 extract 同 stem + _translated 后缀），格式同 extract。
    """
    if date is None:
        date = _today()
    if not _DATE_RE.match(date):
        raise ValueError(f"日期格式应为 YYYYMMDD（8 位），收到：{date}")
    from .registry import load_registry
    targets = [e["slug"] for e in load_registry()]
    if slugs:
        wanted = set(slugs)
        targets = [s for s in targets if s in wanted or s.split("/")[-1] in wanted]

    total = 0
    broadcast = 0
    id_filled = 0
    ja2zh: "dict[str, str]" = {}      # 归一化 ja → 已回填译文（供按内容广播）
    for slug in targets:
        safe = slug.replace("/", "__")
        idx_path = TODO_DIR / f"{safe}_{date}_index.json"
        if not idx_path.exists():
            continue
        index = json.loads(idx_path.read_text(encoding="utf-8"))
        # 收集本页所有卷的译文文件（_A_translated.txt / _B_translated.txt / 无卷 _translated.txt）
        # 只收本页本日期**正文卷**的译文：必须排除 `<stem>_translate_failed_translated.txt`
        # 这类由失败报告二次翻出来的垃圾文件 —— 它的 `[keyN]` 行会被这里读走、并因排序靠后
        # **覆盖**同 key 的正常译文（实测：閃忍ホーネット 的 key194 被写成「闪宺大薯bee」）。
        trans_files = [p for p in sorted(TODO_DIR.glob(f"{safe}_{date}*_translated.txt"))
                       if "_failed" not in p.name]
        if not trans_files:
            continue
        # 解析中文（多卷合并）：
        #   zmap   —— 整条译文（单行条目，或旧格式清单里夹 ⏎ 的块整句）
        #   segmap —— 段级译文 {id: {段号: 译文}}（新格式，多行块按段拆分）
        zmap: dict[str, str] = {}
        segmap: dict[str, dict[int, str]] = {}
        for tf in trans_files:
            for line in tf.read_text(encoding="utf-8").splitlines():
                m = _SEG_ENTRY_RE.match(line)
                if not m:
                    continue
                tid, segno, body = m.group(1), m.group(2), m.group(3).strip()
                if segno:
                    segmap.setdefault(tid, {})[int(segno)] = _restore_br(body)
                else:
                    zmap[tid] = _restore_br(body)
        if not zmap and not segmap:
            continue
        if not has_i18n(slug):
            continue
        entries = load_entries(slug)
        keys = _keys_of(entries)
        blocks = _blocks_of(entries)
        filled = 0
        for tid, meta in index.items():
            meta_ja = meta.get("ja", "")
            if tid in segmap:
                # 段级译文：按段号拼回 \x01。段数由 ja 决定，与译文无关 —— 这正是
                # 新方案的要点：翻译者无需保留任何换行标记，排版由代码保证。
                segs_d = segmap[tid]
                expect = meta_ja.count(_BR_PH) + 1
                # 允许段号有缺口（空段在 extract 时被跳过、不占行），
                # 只要求段号都落在 [1, expect] 范围内。缺失的段号按空串补齐。
                if any(i < 1 or i > expect for i in segs_d):
                    log.warning("[fill v2] %s[%s] 段号越界（期望 1..%d，实得 %s）→ 跳过，避免排版错位",
                                slug, tid, expect, sorted(segs_d))
                    continue
                # 缺失的段号（extract 主动跳过、未占翻译量的段）需补回：
                #   空段 → 空串；词表已覆盖段 → 词表译文；同形词段 → 原文
                ja_segs = meta_ja.split(_BR_PH)
                parts: list[str] = []
                for i in range(1, expect + 1):
                    if i in segs_d:
                        parts.append(segs_d[i])
                    else:
                        src = ja_segs[i - 1] if i - 1 < len(ja_segs) else ""
                        parts.append(_glossary_zh(src))
                zh = _BR_PH.join(parts)
            else:
                zh = zmap.get(tid)
            if not zh:
                continue
            ja_norm = _norm(meta_ja)
            if _norm(zh) == ja_norm and _KANA_RE.search(zh):
                continue  # 中日同形如仍含假名 → 未译
            target = blocks.get(tid) if meta.get("kind") == "block" else keys.get(tid)
            if target and not target.get("zh"):
                target["zh"] = _restore_br(re.sub(r"\s*†\s*$", "", zh))
                filled += 1
                # 记录 ja → zh：供下方「按 ja 广播」把同一文本写回所有其它出现位置
                ja2zh.setdefault(ja_norm, target["zh"])
        if filled:
            _save_entries(slug, entries)
            total += filled
            log.info("[fill v2] %s：回填 %d", slug, filled)

    # —— 按 ja 广播 ——
    # extract 已做跨页/跨块去重（同一文本只列一次），因此译文必须按**内容**写回
    # 所有出现位置，否则被去重掉的那些格子永远拿不到译文。
    # 只填空 zh；换行数必须与 ja 一致（宁可漏填，也不写错位数据）。
    id_filled = total
    if ja2zh:
        for slug in targets:
            if not has_i18n(slug):
                continue
            entries = load_entries(slug)
            changed = False
            for ent in list(_keys_of(entries).values()) + list(_blocks_of(entries).values()):
                if ent.get("zh"):
                    continue
                ja = ent.get("ja") or ""
                want = ja2zh.get(_norm(ja))
                if not want:
                    continue
                if ja.count(_BR_PH) != want.count(_BR_PH):
                    continue
                ent["zh"] = want
                broadcast += 1
                changed = True
            if changed:
                _save_entries(slug, entries)
                total += broadcast

    if total:
        print(f"fill v2: 累计回填 {total} 条（按 key id {id_filled} 条 + 按内容广播 "
              f"{broadcast} 条，无错位）")
    else:
        # 显式告警：按页模式找不到产物时是静默跳过，不提示容易被误当成「没有待译内容」
        print(f"fill v2: 未回填任何条目（日期 {date}）。"
              f"请确认已先执行 `i18n extract --per-page --date {date}` 并由翻译模型产出 "
              f"*_translated.txt；若译文在旧的位置序号清单里，请用 "
              f"`--no-per-page` 或 `i18n migrate` 处理。")


# --------------------------------------------------------- repair --------
# 假名字符类（用于「词边界」判定与筛选纯日文词条）
_KANA_CLASS_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
# 档名 token（PukiWiki「找不到文件」提示里的素材名，如 ダンスクイーン・ピカ_sd.gif）。
# 档名是**真实素材标识**，必须保持日文原样；一旦被译名替换就会指向不存在的档案。
# 注意字符集必须同时含 ・(U+30FB 片假名中点) 与 ·(U+00B7 间隔号)：译名里常用 · 作分隔，
# 漏掉 U+00B7 会让 token 从中间断开、配对错位。
_FILE_TOKEN_RE = re.compile(
    r"[\w\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff\u30fb\u00b7\-\.]+\.(?:gif|png|jpe?g|webp)",
    re.IGNORECASE,
)


def _load_repair_terms() -> "list[tuple[str, str, str]]":
    """载入可用于替换的日文词条 [(日文, 中文, 来源文件)]，长词优先。

    只取**含假名**的词条：纯汉字键多为中日同形（可能/左/遁…），在中文译文里做
    子串替换会大面积误改，必须排除。
    """
    out: "list[tuple[str, str, str]]" = []
    for fn in ("names.yaml", "terms.yaml", "high_freq.yaml", "r18.yaml"):
        p = config.ROOT / "glossary" / fn
        if not p.exists():
            continue
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as e:  # 词表损坏不应阻断
            log.warning("[repair] 解析 %s 失败：%s", fn, e)
            continue
        pairs: "list[tuple[str, str]]" = []
        if isinstance(data, dict):
            for k, v in data.items():
                if k.startswith("_"):
                    continue
                if isinstance(v, str):
                    pairs.append((k, v))
                elif isinstance(v, dict):
                    for kk, vv in v.items():
                        if isinstance(vv, str):
                            pairs.append((kk, vv))
        for k, v in pairs:
            if k and v and k != v and _KANA_CLASS_RE.search(k):
                out.append((k, v, fn))
    out.sort(key=lambda t: len(t[0]), reverse=True)  # 长词优先，避免截断复合词
    return out


def _replace_term_safe(text: str, src: str, tgt: str) -> "tuple[str, int]":
    """在 text 中替换 src→tgt，返回 (新文本, 替换次数)。三重安全约束：

      1) 假名边界：匹配前后若仍是假名则跳过。
         否则短词会命中长词内部（ション 命中 カレーション → 误译成「…射精」）。
      2) 跳过括号内：「引擎（エンジン）」是刻意标注体例，改写会破坏体例与原文对照。
      3) 跳过档名 token：「找不到文件："ダンスクイーン・ピカ_sd.gif"」里的档名是真实
         素材标识，译名替换后会指向不存在的档案（曾实际造成过此问题）。
      4) 只替换正文，不动键名/结构。
    """
    spans = [m.span() for m in _ANNOT_PAREN_RE.finditer(text)]
    spans += [m.span() for m in _FILE_TOKEN_RE.finditer(text)]
    out: "list[str]" = []
    pos = 0
    n = 0
    while True:
        i = text.find(src, pos)
        if i < 0:
            out.append(text[pos:])
            break
        j = i + len(src)
        before = text[i - 1] if i > 0 else ""
        after = text[j] if j < len(text) else ""
        boundary_ok = (not _KANA_CLASS_RE.match(before)) and (not _KANA_CLASS_RE.match(after))
        in_paren = any(s <= i < e for s, e in spans)
        if boundary_ok and not in_paren:
            out.append(text[pos:i])
            out.append(tgt)
            n += 1
        else:
            out.append(text[pos:j])
        pos = j
    return "".join(out), n


def repair_glossary_residue(apply: bool = False) -> dict:
    """一次性修复「已译但残留日文术语」的译文：按词表把残留日文替换成规范中文。

    背景（S3 根因）：apply_glossary 只在 zh 为空时注入。译文一旦落地，词表里
    新增/修正的术语就再也回不到已有译文里；这些条目随后被 _is_translated 判为
    未译 → 每轮同步反复重译 → 谷歌译文覆盖已有优质译文（质量倒退）+ 白烧配额
    + 待译清单永不收敛。

    本函数把词表**回补**到已有译文上，从源头消除这部分重复重译。

    幂等：替换后的译文不再含该日文词，重跑无副作用。
    默认 dry-run，需显式 --apply 才写盘。
    """
    terms = _load_repair_terms()
    if not terms:
        return {"scanned": 0, "changed": 0, "replacements": 0}

    scanned = changed = replacements = 0
    details: "list[str]" = []
    for jf in sorted(I18N_DIR.rglob("*.json")):
        # ⚠️ slug 必须由**相对路径**推导，不能用 jf.stem。
        # data/parsed/i18n/ 下同时存在 <name>.json 与 characters/<name>.json（198 个重名），
        # 角色页的正确 slug 是 "characters/<name>"；若用 stem，两者都变成同一个 slug，
        # 后处理的会把先处理的内容覆写掉（曾实际造成数据损坏）。
        rel = jf.relative_to(I18N_DIR).with_suffix("")
        slug = str(rel).replace("\\", "/")
        try:
            entries = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(entries, dict):
            continue
        targets: "list[tuple[str, dict]]" = []
        for k, v in entries.items():
            if re.match(r"^key\d+$", k) and isinstance(v, dict):
                targets.append((k, v))
        for bk, bv in (entries.get("_blocks") or {}).items():
            if isinstance(bv, dict):
                targets.append((bk, bv))
        dirty = False
        for tid, ent in targets:
            zh = ent.get("zh", "") or ""
            ja = ent.get("ja", "") or ""
            if not zh or zh == ja:
                continue
            scanned += 1
            if not _residue_outside_annot(zh):
                continue
            new_zh, n = zh, 0
            for src, tgt, _fn in terms:
                if src not in new_zh:
                    continue
                new_zh, c = _replace_term_safe(new_zh, src, tgt)
                n += c
            if n and new_zh != zh:
                replacements += n
                changed += 1
                dirty = True
                if len(details) < 25:
                    details.append(f"  [{slug}][{tid}] {n} 处\n"
                                   f"      {zh[:80]}\n   ->  {new_zh[:80]}")
                ent["zh"] = new_zh
        if dirty and apply:
            _save_entries(slug, entries)

    print(f"[repair] 扫描 {scanned} 条已译条目，命中 {changed} 条，替换 {replacements} 处")
    for d in details:
        print(d)
    if not apply:
        print("[repair] dry-run：未写盘。确认无误后加 --apply 执行。")
    else:
        print(f"[repair] 已写盘：{changed} 条译文更新。")
    return {"scanned": scanned, "changed": changed, "replacements": replacements}


# ------------------------------------------------- fix-br（段结构规范化）----
# 允许自动对齐的段数差异上限。超过该值说明原文段落结构变化较大，
# 原译文已无法与 ja 的段落一一对应（翻译时合并/重排过），任何算法都
# 无法凭空恢复缺失的段落 —— 应清空重翻，而不是硬切把译文切碎。
_FIX_BR_MAX_DIFF = 2


def fix_block_breaks(apply: bool = False) -> dict:
    """一次性规范化：把「zh 换行数与 ja 不一致」的块重新分段，使全站段结构对齐。

    目的（根治而非兜底）：
      段结构一旦对齐，i18n build 的回贴就是纯粹的「按 ja 文本匹配」，
      _align_br 退化为永不触发的保险 —— 不会再出现「build 一次就错位一次、
      最终只能全量重翻」的连锁问题。

    默认 dry-run；--apply 写盘。幂等，可重跑。
    """
    scanned = aligned = requeued = skipped = 0
    by_diff: dict = {}
    details: list[str] = []
    requeue_list: list[str] = []
    for jf in sorted(I18N_DIR.rglob("*.json")):
        # ⚠️ slug 必须由**相对路径**推导：i18n/ 下同时存在 <name>.json 与
        # characters/<name>.json（角色页正确 slug 是 "characters/<name>"）。
        # 用 jf.stem 会让两者都解析成同一个 slug，写入时把 characters/ 的内容
        # 覆盖到顶层、并凭空造出游离文件（曾实际造成过此问题）。
        rel = jf.relative_to(I18N_DIR).with_suffix("")
        slug = str(rel).replace("\\", "/")
        try:
            entries = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(entries, dict):
            continue
        blocks = entries.get("_blocks") or {}
        dirty = False
        for bid, blk in blocks.items():
            if not isinstance(blk, dict):
                continue
            ja, zh = blk.get("ja", "") or "", blk.get("zh", "") or ""
            if not ja or not zh:
                continue
            scanned += 1
            nj, nz = ja.count(_BR_PH), zh.count(_BR_PH)
            if nj == nz:
                continue
            diff = nz - nj
            by_diff[diff] = by_diff.get(diff, 0) + 1

            if abs(diff) > _FIX_BR_MAX_DIFF:
                # 段落结构差异过大：原译文已无法与 ja 对应，清空让它进待译重翻
                requeued += 1
                dirty = True
                if len(requeue_list) < 10:
                    requeue_list.append(f"  [{slug}][{bid}] ja段={nj+1} zh段={nz+1}（差 {diff:+d}）")
                if apply:
                    blk["zh"] = ""
                continue

            new_zh = _align_br(zh, nj)
            if new_zh.count(_BR_PH) != nj or new_zh == zh:
                skipped += 1
                continue
            aligned += 1
            dirty = True
            if len(details) < 10:
                details.append(f"  [{slug}][{bid}] 差 {diff:+d}\n"
                               f"      zh旧: {zh[:76]!r}\n"
                               f"      zh新: {new_zh[:76]!r}")
            blk["zh"] = new_zh
        if dirty and apply:
            _save_entries(slug, entries)

    print(f"[fix-br] 扫描已译块 {scanned}")
    print(f"[fix-br] 段数不一致 {sum(by_diff.values())}；"
          f"自动对齐 {aligned}，清空重翻 {requeued}，无需处理 {skipped}")
    print(f"[fix-br] 差异分布（zh段数-ja段数）: {dict(sorted(by_diff.items()))}")
    print(f"[fix-br] 自动对齐阈值 |差| <= {_FIX_BR_MAX_DIFF}")
    if details:
        print("\n--- 自动对齐样例 ---")
        for d in details:
            print(d)
    if requeue_list:
        print("\n--- 差异过大，将清空重翻 ---")
        for d in requeue_list:
            print(d)
    if not apply:
        print("\n[fix-br] dry-run：未写盘。确认无误后加 --apply。")
    else:
        print(f"\n[fix-br] 已写盘：对齐 {aligned}，清空重翻 {requeued}。")
    return {"scanned": scanned, "aligned": aligned,
            "requeued": requeued, "skipped": skipped}


def verify_link_parity() -> dict:
    """全站链接数量一致性校验（铁律：zh 链接数量/结构须与日文一一对应）。

    对每页渲染 ja / zh 两种 locale，统计 <a> 数量（含 escah-anchor 锚点），
    不一致则告警（不静默）。返回 {checked, mismatch:[...]}。
    """
    from .registry import load_registry
    targets = [e["slug"] for e in load_registry()]
    mismatch: list[str] = []
    checked = 0
    for slug in targets:
        if not has_i18n(slug):
            continue
        try:
            ja_html = render_locale(slug, "ja")
            zh_html = render_locale(slug, "zh")
        except Exception as e:  # 渲染失败的单页不阻断整体
            log.warning("[link-parity] %s 渲染异常跳过：%s", slug, e)
            continue
        ja_n = ja_html.count("<a")
        zh_n = zh_html.count("<a")
        checked += 1
        if ja_n != zh_n:
            mismatch.append(f"{slug}: ja={ja_n} zh={zh_n}")
            log.error("[link-parity] %s 链接数不一致 ja=%d zh=%d", slug, ja_n, zh_n)
    if mismatch:
        log.error("[link-parity] 共 %d 页不一致", len(mismatch))
    else:
        log.info("[link-parity] 全站 %d 页链接数量 ja↔zh 一致", checked)
    print(f"link parity: 检查 {checked} 页，不一致 {len(mismatch)} 页")
    return {"checked": checked, "mismatch": mismatch}


def compute_translation_progress(slug: str) -> "float | None":
    """翻译进度%：该页 i18n 已填 zh 的 key/blk 占比（0~100）。无 i18n 返回 None。

    口径（与用户确认）：zh 非空比例 ≥ 95% 视为「已翻译」；低于则行高亮。
    """
    if not has_i18n(slug):
        return None
    entries = load_entries(slug)
    keys = _keys_of(entries)
    blocks = _blocks_of(entries)
    # 父 block 已有译文（zh 非空）时，其成员 key 视为已译——
    # 渲染期整段用 block.zh，无需逐 key 翻译；进度口径须与此一致，
    # 否则会出现「进度低却无待译」的悖论（block 覆盖的空 key 被计入未译）。
    block_covered: set[str] = set()
    for blk in blocks.values():
        # 含 img 的块渲染期不走块级回退（见 _count_untranslated 注释），不能算覆盖
        if blk.get("zh") and not blk.get("img"):
            block_covered.update(blk.get("keys", []))
    total = 0
    done = 0
    for kid, ent in keys.items():
        ja = ent.get("ja")
        if not ja:
            continue
        total += 1
        if ent.get("zh") or kid in block_covered:
            done += 1
    for blk in blocks.values():
        ja = blk.get("ja")
        if not ja:
            continue
        total += 1
        if blk.get("zh"):
            done += 1
    if total == 0:
        return 100.0
    return round(done / total * 100, 1)


def fill_latest_todo(slugs: list[str] | None = None) -> None:
    """应用 _todo_translate/ 下最新一份 new_translation_<YYYYMMDD>.txt（供一键 translate 调用）。"""
    files = sorted(
        f for f in TODO_DIR.glob(f"{TODO_PREFIX}*.txt")
        if _TODO_NAME_RE.match(f.stem)
    )
    if not files:
        log.info("无待译清单可应用（_todo_translate/ 为空）")
        return
    fill_todo(files[-1].name, slugs)


# ------------------------------------------------------------ char-fill ----

# 值保留日文的表头名单统一在 retain.py（chara.py / 本函数 / render_locale / 前端共用）。
# 只约束「值」：标签格仍按词表翻译；名前 不在此列（发行名有官方译名，照译）。


def _page_dict(slug: str) -> dict[str, str]:
    """本页 i18n JSON → 强归一化 ja → zh 词典（keys + blocks）。

    blocks 的 ja 用 \\x01(_BR_PH) 标记排版换行，而浮窗单元格 t 用真实换行 \\n；
    \\x01 不是空白，_norm_ns 不会去掉它，直接比对必然不等（多句单元格 100% 漏命中）。
    因此 blocks 额外建两条索引，命中后统一把 zh 的 \\x01 还原为 \\n（排版随译文带出）：
      ① \\x01 原样索引：与同样带 \\x01 的候选对齐；
      ② 去 \\x01 索引：与「浮窗整串 t（\\n 被 _norm_ns 当空白去掉）」对齐。
    """
    entries = load_entries(slug)
    d: dict[str, str] = {}
    for ent in _keys_of(entries).values():
        if ent.get("zh"):
            d.setdefault(_norm_ns(ent.get("ja", "")), ent["zh"])
    for blk in _blocks_of(entries).values():
        zh = blk.get("zh")
        if not zh:
            continue
        ja = blk.get("ja", "")
        zh_nl = zh.replace(_BR_PH, "\n")  # 换行占位符 → 真实换行（浮窗按 \n 渲染）
        d.setdefault(_norm_ns(ja), zh_nl)
        d.setdefault(_norm_ns(_strip_br(ja)), zh_nl)
    return d


def _tidy_lines(s: str) -> str:
    """浮窗译文排版规整：换行前后空白去掉、连续空行压到最多一个、去首尾空白。

    块级译文的换行占位符已还原为 \\n（对应原 wiki 的换行），LLM 偶尔会在换行处
    留下多余空格或空行；不规整会在浮窗里显示为参差的缩进与大片空白。
    """
    s = re.sub(r"[ \t\u3000]*\n[ \t\u3000]*", "\n", s or "")
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def char_fill_all() -> None:
    """角色数据 JSON（data/parsed/characters/*.json，悬浮窗数据源）补 zh。

    取代 char_zh.py：用该角色自己页面的 i18n 词典查表（按页隔离，无跨页塌缩）。
    命中则写/覆盖 zh；未命中保留原有 zh（旧成果不丢）。
    """
    char_dir = config.DATA_DIR / "parsed" / "characters"
    total = hit = 0
    files = sorted(char_dir.glob("*.json"))
    for i, f in enumerate(files, 1):
        data = json.loads(f.read_text(encoding="utf-8"))
        name = data.get("name") or f.stem
        d = _page_dict(f"characters/{name}")
        if not d:
            continue
        changed = False
        for sec in (data.get("sections") or {}).values():
            for row in sec.get("rows", []):
                head = next((c.get("t", "").strip() for c in row if c.get("h")), "")
                for cell in row:
                    t = cell.get("t", "")
                    if not cell.get("h") and is_retain_label(head):
                        # 人名/声优/画师/本名 的值按约定保留日文原名。
                        # 不能只 continue —— 历史遗留的 zh 会一直留着（增量抽取不重写、
                        # 本函数又只覆盖不删除），页面就显示成中文。这里顺手删掉，自愈。
                        # 注意：本名常是纯汉字（露木冥子），没有假名，所以这一步必须放在
                        # 「含假名才处理」的判断**之前**，否则这类行永远清不掉。
                        if cell.pop("zh", None) is not None:
                            changed = True
                        if cell.pop("tr", None) is not None:
                            changed = True
                        continue
                    if not t or not _JA_RE.search(t):
                        continue
                    total += 1
                    zh = d.get(_norm_ns(t))
                    if zh is None and ("\n" in t or "\r" in t):
                        # 多句单元格回退：整句未命中时逐行查本页节点级译文。
                        # 必须「全部行命中」才拼接 —— 半句新译 + 半句旧译会破坏语义连贯，
                        # 宁可保留旧译文整体不动。
                        parts = [d.get(_norm_ns(x)) for x in re.split(r"\r?\n", t)]
                        if all(p is not None for p in parts):
                            zh = "\n".join(parts)
                    # 站点术语 / 专有名词 / 纯汉字高频词 最高优先级覆盖（覆盖旧 LLM 译）
                    ov = _term_override(t)
                    if ov is None:
                        ov = _name_override(t)
                    if ov is None:
                        ov = _high_freq_exact(t)
                    if ov is None:
                        ov = _high_freq_all(t)
                    if ov is not None:
                        zh = ov
                    # 含假名高频词 / inline_terms 子串替换（覆盖单元格内残留日语术语与称呼）
                    if zh:
                        zh = _high_freq_override(zh)
                        zh = _term_sub_override(zh)
                        zh = _tidy_lines(zh)
                    if zh and zh != cell.get("zh"):
                        cell["zh"] = zh
                        cell["tr"] = True
                        changed = True
                        hit += 1
        if changed:
            # 与 chara.py 提取时的缩进保持一致（indent=1），避免每次回填都重排版全量文件
            f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        if i % 100 == 0 or i == len(files):
            log.info("[char-fill] %d/%d", i, len(files))
    log.info("char-fill 完成：%d 文件，命中更新 %d / 候选 %d", len(files), hit, total)


# --------------------------------------------------------------- render ----

_TAIL_VOID_TAGS = frozenset({"br", "img", "wbr", "hr", "input", "meta", "source", "col"})
_TAIL_BLOCK_TAGS = frozenset({
    "li", "td", "th", "tr", "p", "div", "ul", "ol", "dl", "dd", "dt", "table",
    "tbody", "thead", "tfoot", "blockquote", "section", "article", "figure",
    "h1", "h2", "h3", "h4", "h5", "h6",
})


def _insert_tail_before_tag(html: str, tail: str) -> str:
    """把句尾片段 tail 落到 html 的「正文末尾」，不钻进行内元素内部。

    设计意图（与用户确认）：句尾链接/角色浮窗应贴着正文末尾，且只跨过**尾部的
    结构标签**：
      - 块尾是 <br class="spacer"> 或 </li>/</td>/</ul> 等 → tail 落在其之前，
        仍属同一段落/列表项，不被吞、不越界；
      - 块尾是纯文本 → 直接追加到末尾；
      - 块尾是行内元素（<a>…</a>、<span>、<strong> …）→ **追加在其后**。

    2026-12-08 修复（用户报「圣剑科斯莫斯【幻境】」）：旧实现用 rfind('<') 一刀切，
    当正文中段有内链、行尾又是纯文本时，最后一个 '<' 其实是那个内链的 `</a>`，
    于是整块的【角色名】浮窗全被塞进「圣剑科斯莫斯」这个链接内部，并堆在一起
    （raid-recommended 表、以及所有「一格多链接」的格子都中招）。现在只从尾部
    向前跨越结构标签，遇到行内标签立刻停手。
    """
    if not tail:
        return html
    i = len(html)
    while True:
        lt = html.rfind("<", 0, i)
        if lt < 0:
            break
        gt = html.find(">", lt, i)
        # 尾部这个 '<' 必须正好构成收尾的完整标签，否则说明它属于行内元素内部
        if gt != i - 1:
            break
        tag = html[lt + 1:gt].strip()
        closing = tag.startswith("/")
        name = re.split(r"[\s/]", tag.lstrip("/").strip())[0].lower()
        if (not closing and name in _TAIL_VOID_TAGS) or (closing and name in _TAIL_BLOCK_TAGS):
            i = lt
            continue
        break
    return html[:i] + tail + html[i:]


# 行内排版标签：块级整块回退（blk.zh 纯文本铺满）时原文的粗体/斜体/删除线/
# 彩色 span 会全部丢失。原站大量表格用粗体标注数值（如 raid-recommended
# 「(太字は覚醒後)」的觉醒后数值），压平后与原文不一致（用户 2026-12-04 反馈）。
_FMT_TAGS = frozenset({
    "strong", "b", "em", "i", "u", "s", "del", "ins", "strike",
    "sub", "sup", "mark", "big", "small", "code", "kbd", "font",
})


def _fmt_el_of(e) -> bool:
    """该元素是否是「行内排版」（保留粗体等外观）而非结构容器。

    span 只在带 style 且不带 class 时算排版：class=char-ref / plugin-tooltip /
    escah-ilink 等是功能壳，不能当成排版套回译文。
    """
    if not isinstance(e.tag, str):
        return False
    t = e.tag.lower()
    if t in _FMT_TAGS:
        return True
    return t == "span" and bool(e.get("style")) and not e.get("class")


def _start_tag(e) -> str:
    attrs = "".join(
        f' {k}="{_html.escape(v, quote=True)}"' for k, v in e.attrib.items()
    )
    return f"<{e.tag}{attrs}>"


# 匹配用的字符折叠（1:1，不改变长度，便于把命中位置映射回原文）：
# 全角英数/括号/标点、英文大小写在中日译文里经常互换，折叠后才能对上。
_FMT_FOLD = str.maketrans(
    {"　": " "}
    | {chr(0xFF01 + i): chr(0x21 + i) for i in range(94)}   # 全角 ASCII → 半角
    | {chr(0x41 + i): chr(0x61 + i) for i in range(26)}     # A-Z → a-z
)


def _fmt_norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").translate(_FMT_FOLD))


# 括号对：原文与译文的措辞不同，但括号结构是**同顺序**的（「[確定]」→「[必定]」、
# 「[スタミナ]」→「〔体力〕」）。按「同段里第 k 个括号组」对齐，就不受译法差异影响。
_BRACKET_PAIRS = {
    "[": "]", "(": ")", "「": "」", "【": "】", "〔": "〕", "{": "}",
}


def _bracket_groups(text: str) -> "list[tuple[int, int]]":
    """返回 text 里所有最外层括号组的 (start, end)，按出现顺序。"""
    out: "list[tuple[int, int]]" = []
    stack: "list[tuple[str, int]]" = []
    for i, ch in enumerate(text or ""):
        if ch in _BRACKET_PAIRS:
            stack.append((ch, i))
        elif ch in _BRACKET_PAIRS.values() and stack:
            _op, start = stack.pop()
            if not stack:
                out.append((start, i + 1))
    return out


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "")


_FMT_OVERRIDES_FILE = config.DATA_DIR / "fmt_overrides.json"


@lru_cache(maxsize=1)
def _load_fmt_overrides() -> dict:
    """离线核对过的「句中排版」定位表（data/fmt_overrides.json）。

    块级整块回退用的是**块级整句译文**，句中排版片段的 key 级译文常与它措辞不同
    （「[確定]」块译「[必定]」、「スタミナ」块译「体力」），纯文本匹配找不到。
    这些条目由离线逐条核对生成，命中时作为首选候选；找不到对应中文片段就静默
    跳过，绝不影响正文与其它排版。

    结构：{"<slug>": {"runs": {"<片段 ja>": "<译文片段>" | ["候选1", "候选2"]},
                      "segments": [{"seg": "...", "run": "...", "zh": "..."}]}}
    同一个 ja 片段在不同句子里译法不同时，给 runs 值一个候选数组，
    渲染时按「当前译文段里实际出现的那个」优先选用。
    """
    try:
        data = json.loads(_FMT_OVERRIDES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict = {}
    for slug, spec in (data or {}).items():
        if not isinstance(spec, dict):
            continue
        runs: "dict[str, tuple[str, ...]]" = {}
        for run, zh in (spec.get("runs") or {}).items():
            vals = [zh] if isinstance(zh, str) else list(zh or [])
            vals = tuple(v for v in (_fmt_norm(x) for x in vals) if v)
            if vals:
                runs[_fmt_norm(run)] = vals
        segs: "dict[tuple[str, str], tuple[str, ...]]" = {}
        for it in spec.get("segments") or []:
            seg = _fmt_norm(it.get("seg") or "")
            run = _fmt_norm(it.get("run") or "")
            zh = _fmt_norm(it.get("zh") or "")
            if seg and run and zh:
                segs[(seg, run)] = (zh,)
        if runs or segs:
            out[slug] = {"runs": runs, "segs": segs}
    return out


def _collect_fmt_runs(el: "_Element", keys: dict, blk_ja: str = "", slug: str = "") -> list:
    """压平块之前，抽出原文里每个「带排版的文本段」→ (候选文本, 开标签, 闭标签)。

    文本段按文档顺序记录。候选文本有三种：
      - 普通文本节点 → 该节点解析成中文后的串（block 级译文里按它定位）；
      - 整个段（两个换行之间）都被某个排版元素包住 → 段号（int），
        匹配时直接用块级译文对应段，避免 key 级与块级措辞不同导致对不上
        （实测「[10秒間、自軍全体の与ダメ20％アップ]」key 译「[10秒内…]」
        与 blk 译「持续10秒…」不一致，粗体就套不回去）；
      - 离线核对表（data/fmt_overrides.json）给出的译文片段（句中散文类）。
    空白与全半角差异在匹配时忽略（见 _fmt_norm）。
    """
    # 绝大多数块里没有任何行内排版（纯文字/表格链接）→ 直接返回，避免逐块遍历
    # 文本节点拖慢 sync-site（渲染全站 790 页，这点开销会被放大）。
    if not any(_fmt_el_of(d) for d in el.iterdescendants() if isinstance(d.tag, str)):
        return []
    seg_norms = [_fmt_norm(s) for s in (blk_ja or "").split(_BR_PH)]
    seg_map: "dict[str, list[int]]" = {}
    for i, s in enumerate(seg_norms):
        if s:
            seg_map.setdefault(s, []).append(i)
    overrides = _load_fmt_overrides().get(slug, {}) if slug else {}
    runs: "list[tuple[list, str, str]]" = []

    def resolve(text: str, field: str) -> str:
        def repl(m):
            ent = keys.get("key" + m.group(1)) or {}
            return ent.get(field) or ""
        return _KEY_RE.sub(repl, text)

    def tags(chain) -> "tuple[str, str]":
        opens = "".join(_start_tag(c) for c in chain)
        closes = "".join(f"</{c.tag}>" for c in reversed(chain))
        return opens, closes

    def add_text(text, chain) -> None:
        if not chain or not text:
            return
        cands: "list" = []
        for val in (_fmt_norm(_correct_text(resolve(text, "zh"))),
                    _fmt_norm(resolve(text, "ja"))):
            if val and val not in cands:
                cands.append(val)
        jn = _fmt_norm(resolve(text, "ja"))
        if jn:
            si = -1
            for i, seg in enumerate(seg_norms):
                if jn in seg:
                    si = i
                    break
            if si >= 0:
                # 离线核对表优先：句中散文片段（译法与 key 级不同）按人工确认的位置加粗。
                vals = (overrides.get("segs", {}).get((seg_norms[si], jn))
                        or overrides.get("runs", {}).get(jn))
                if vals:
                    cands.insert(0, ("ov", si, vals))
                # 该文本节点若恰好是原段里的一个完整括号组，按「同段第 k 组」对齐：
                # 中文译文里的第 k 个括号组就是它（措辞不同也能对上）。
                for gi, (s, e) in enumerate(_bracket_groups(seg_norms[si])):
                    if seg_norms[si][s:e] == jn:
                        digits = tuple(re.findall(r"\d+", jn))
                        cands.insert(0, ("brk", si, gi, digits))
                        break
        if cands:
            opens, closes = tags(chain)
            runs.append((cands, opens, closes))

    def match_segments(jn: str):
        """把「排版元素覆盖整段/连续多段」的 ja 文本映射到段号。

        返回 (i, j, digits)：段区间 i..j 与区间内数字串（用于错位校验）。
        单段优先并消费段不再复用；多段用拼接比对（整段粗体跨多个 <br> 很常见，
        如 raid-recommended 的「觉醒后说明」整块加粗）。
        """
        idxs = seg_map.get(jn)
        if idxs:
            i = idxs.pop(0)
            return (i, i, tuple(re.findall(r"\d+", seg_norms[i])))
        n = len(seg_norms)
        for i in range(n):
            acc = ""
            for j in range(i, n):
                acc += seg_norms[j]
                if acc == jn:
                    digits = tuple(re.findall(r"\d+", acc))
                    return (i, j, digits)
                if len(acc) >= len(jn):
                    break
        return None

    def walk(node, chain, covered: bool) -> None:
        if node.text and not covered:
            add_text(node.text, chain)
        for ch in node:
            if not isinstance(ch.tag, str):
                continue
            nchain, ncov = chain, covered
            if _fmt_el_of(ch):
                nchain = chain + [ch]
                if not covered:
                    # 只在「没有嵌套排版子元素」时按整元素对齐：若 span 里还套着
                    # strong/del，整元素对齐会用外层链（丢内层标签，如标签色 span
                    # 里的 strong 会消失），必须继续下钻按文本节点处理。
                    has_fmt_child = any(
                        _fmt_el_of(d) for d in ch.iterdescendants() if isinstance(d.tag, str)
                    )
                    jn = "" if has_fmt_child else _fmt_norm(resolve(ch.text_content() or "", "ja"))
                    seg = match_segments(jn) if jn else None
                    if seg is not None:
                        opens, closes = tags(nchain)
                        runs.append(([("seg",) + seg], opens, closes))
                        ncov = True
            walk(ch, nchain, ncov)
            if ch.tail and not covered:
                add_text(ch.tail, chain)

    _kids = [c for c in el if isinstance(c.tag, str)]
    if (len(_kids) == 1 and _kids[0].tag == "span" and _fmt_el_of(_kids[0])
            and not (el.text or "").strip() and not (_kids[0].tail or "").strip()):
        # 2026-12-08：整块被单一排版 span 包住（原站常见的「整行 18px」包裹）。
        # 这种 span 不能按文本片段还原：块级译文与原文长度不同，片段 needle 会错位，
        # 出现「SS + 加粗 R」「| 被单独放大」这种同一行三种字号的结果
        # （用户报 list-r 相关页面行）。改为把字号/行高/颜色并入块元素，子节点继承，
        # 外层 span 不再产出片段 run；内层 <strong> 等仍按文本还原。
        _style = _kids[0].get("style") or ""
        _keep = [p.strip() for p in _style.split(";")
                 if p.strip() and p.split(":")[0].strip().lower()
                 in ("font-size", "line-height", "text-indent", "color",
                     "font-weight", "font-family")]
        if _keep:
            _cur = (el.get("style") or "").rstrip(";")
            el.set("style", (_cur + ";" if _cur else "") + ";".join(_keep))
            walk(_kids[0], [], False)
            return runs

    walk(el, [], False)
    return runs


def _wrap_text_range(el: "_Element", s: int, e: int, opens: str, closes: str) -> int:
    """把 el 子树里字符区间 [s,e)（按纯文本偏移）用 opens/closes 包起来。

    只切文本节点，不移动任何文本内容 → 包装前后纯文本完全一致，上层记录的
    偏移量继续有效，可连续处理多个区间。跨多个文本节点的区间逐段各包一次
    （视觉等价于一个连续的粗体）。
    """
    slots: "list[tuple[_Element, str, str]]" = []

    def collect(node) -> None:
        if node.text:
            slots.append((node, "text", node.text))
        for ch in node:
            if isinstance(ch.tag, str):
                collect(ch)
            if ch.tail:
                slots.append((ch, "tail", ch.tail))

    collect(el)
    off = 0
    wrapped = 0
    for node, attr, text in slots:
        t0, t1 = off, off + len(text)
        off = t1
        if t1 <= s or t0 >= e:
            continue
        a = max(s, t0) - t0
        b = min(e, t1) - t0
        mid = text[a:b]
        if not mid:
            continue
        try:
            new = lxml_html.fragment_fromstring(
                opens + _html.escape(mid, quote=False) + closes, create_parent="span"
            )
        except Exception:
            continue
        wrap_el = new[0] if len(new) else None
        if wrap_el is None:
            continue
        before, after = text[:a], text[b:]
        if attr == "text":
            node.text = before
            node.insert(0, wrap_el)
            wrap_el.tail = after
        else:
            node.tail = before
            parent = node.getparent()
            if parent is None:
                continue
            parent.insert(parent.index(node) + 1, wrap_el)
            wrap_el.tail = after
        wrapped += 1
    return wrapped


def _apply_fmt_runs(el: "_Element", runs: list, blk_zh: str = "") -> int:
    """按文档顺序在压平后的块里，把原文的行内排版标签套回对应文本。

    候选文本按顺序尝试：普通节点用其 zh 再退 ja；整段排版用块级译文对应段。
    """
    if not runs:
        return 0
    segs_zh = [_fmt_norm(_strip_tags(s)) for s in (blk_zh or "").split(_BR_PH)]
    segs_grp: "dict[int, list[tuple[int, int]]]" = {}
    slots: "list[str]" = []

    def collect(node) -> None:
        if node.text:
            slots.append(node.text)
        for ch in node:
            if isinstance(ch.tag, str):
                collect(ch)
            if ch.tail:
                slots.append(ch.tail)

    collect(el)
    concat = "".join(slots)
    nmap = []
    nchars = []
    for i, ch in enumerate(concat):
        folded = ch.translate(_FMT_FOLD)
        if folded.isspace():
            continue
        nmap.append(i)
        nchars.append(folded)
    ntext = "".join(nchars)

    matches: "list[tuple[int, int, str, str]]" = []
    used: "list[tuple[int, int]]" = []

    def overlaps(s: int, e: int) -> bool:
        return any(not (e <= us or s >= ue) for us, ue in used)

    def cand_needles(cand) -> "list[str]":
        """把一个候选展开成若干可尝试的译文片段（离线核对表可能有多个变体）。"""
        if isinstance(cand, tuple):
            if cand[0] == "ov":
                _, si, vals = cand
                if 0 <= si < len(segs_zh):
                    zs = segs_zh[si]
                    present = [v for v in vals if v in zs]
                    if present:
                        return present
                # 当前段里找不到（块级译文个别段错位）时，仅对「带数字/括号」这种
                # 可以确认不会撞车的片段回退到全段搜索；散文片段宁可不加粗。
                if any(re.search(r"[\d\[\]()【】「」〔〕]", v) for v in vals):
                    return list(vals)
                return []
            if cand[0] == "brk":
                _, si, gi, digits = cand
                if si >= len(segs_zh):
                    return []
                grps = segs_grp.get(si)
                if grps is None:
                    grps = _bracket_groups(segs_zh[si])
                    segs_grp[si] = grps
                if gi >= len(grps):
                    return []
                gs, ge = grps[gi]
                needle = segs_zh[si][gs:ge]
                # 数字是跨语言最可靠的锚点：原文括号里有数字而译文括号里没有
                # （或对不上）说明段/括号错位，宁可不加粗。
                if digits:
                    zh_digits = set(re.findall(r"\d+", needle))
                    if any(d not in zh_digits for d in digits):
                        return []
                return [needle]
            _, i, j, seg_digits = cand
            if i >= len(segs_zh):
                return []
            needle = "".join(segs_zh[i:j + 1])
            # 段级错位校验：块级译文偶尔漏段/串段（zh 段比 ja 段少一条），
            # 按段号对齐会把粗体套到完全无关的句子上。数字集合对不上就放弃。
            if seg_digits:
                zh_digits = set(re.findall(r"\d+", needle))
                if any(d not in zh_digits for d in seg_digits):
                    return []
            return [needle]
        if isinstance(cand, int):
            return [segs_zh[cand]] if cand < len(segs_zh) else []
        return [cand] if cand else []

    cursor = 0
    for cands, opens, closes in runs:
        hit = None
        for cand in cands:
            for needle in cand_needles(cand):
                if not needle:
                    continue
                # 优先从游标往后找（保持句内顺序）；找不到再回退到全段搜索。
                # 块级译文个别段错位（zh 段与 ja 段不同步）时，回退能把该明确的
                # 片段补回去；重叠检查保证不会重复包裹同一段文字。
                positions: "list[int]" = []
                p = ntext.find(needle, cursor)
                while p >= 0:
                    positions.append(p)
                    p = ntext.find(needle, p + 1)
                if cursor:
                    p = ntext.find(needle, 0)
                    while 0 <= p < cursor:
                        positions.append(p)
                        p = ntext.find(needle, p + 1)
                for pos in positions:
                    start, end = nmap[pos], nmap[pos + len(needle) - 1] + 1
                    # 2026-12-08（用户报 list-r「SSR / SR / R」字体三种大小）：
                    # 短拉丁串（R / SR / NPC …）必须整词命中。旧逻辑 find("r") 会撞进
                    # 「SSR」里把粗体套到第三个字母上，导致 SSR 被拆成 SS + 加粗 R。
                    if (len(needle) <= 3 and needle.isascii() and needle.isalnum()
                            and ((pos > 0 and ntext[pos - 1].isalnum())
                                 or (pos + len(needle) < len(ntext)
                                     and ntext[pos + len(needle)].isalnum()))):
                        continue
                    if not overlaps(start, end):
                        hit = (pos, start, end, needle)
                        break
                if hit:
                    break
            if hit:
                break
        if hit is None:
            continue
        pos, start, end, needle = hit
        matches.append((start, end, opens, closes))
        used.append((start, end))
        if pos >= cursor:
            cursor = pos + len(needle)
    matches.sort(key=lambda m: m[0])
    n = 0
    for start, end, opens, closes in matches:
        n += _wrap_text_range(el, start, end, opens, closes)
    return n


def _set_block_html(el: "_Element", html_str: str, fmt_runs=None, fmt_zh: str = "") -> None:
    """把含 <a> 的 HTML 片段解析后写入 el，避免直接赋值 el.text 导致标签被实体转义。

    先清空 el（文本与子节点），再把 html_str 解析为 fragments 依次挂回。
    html_str 中的换行占位符 _BR_PH 在此统一还原为 <br>（排版随 blk 字符串携带）。
    fmt_runs：压平前用 _collect_fmt_runs 抽出的行内排版记号，写入后按文本套回；
    fmt_zh：该块的整段译文（按 _BR_PH 分段），供「整段排版」候选定位。

    ⚠️ 块内 id 锚点必须存活：原站把每个小节的跳转目标写成
    `<a class="anchor_super" id="j94259ea">†</a>`（sitegen 已换成 `<span id>`），
    整块纯文本化会把这些 id 一起清掉 —— 于是「跳到某页某小节」的链接虽然带
    `#id`，落地页却找不到目标，只能停在页首（用户 2026-12-12 报障「锚点被删」）。
    这里把块内原有的 id 以空 <span> 的形式补回块首（视觉零影响），保证任何
    指向该块的锚点都能定位。
    """
    # 换行占位符 → 真实 <br>：让「排版」成为 blk 字符串自身属性，与句尾链接/
    # 角色名浮窗等后处理彻底正交（链接只在下一个标签 '<' 之前插入，互不干扰）。
    html_str = html_str.replace(_BR_PH, "<br>")
    # 收集将被清掉的 id 锚点（el 自身的 id 保留在元素上，不重复补）
    keep_ids = []
    for node in el.iter():
        if node is el:
            continue
        nid = node.get("id")
        if nid and f'id="{nid}"' not in html_str and nid not in keep_ids:
            keep_ids.append(nid)
    for child in list(el):
        el.remove(child)
    el.text = None
    if keep_ids:
        html_str = "".join(
            f'<span id="{_html.escape(i, quote=True)}"></span>' for i in keep_ids
        ) + html_str
    frags = lxml_html.fragments_fromstring(html_str)
    # fragments_fromstring 在片段以文本开头时会把首个文本节点作为列表首项
    first = True
    for frag in frags:
        if isinstance(frag, str):
            if first:
                el.text = frag
            else:
                # 后续纯文本：挂到最后一个子元素之后
                kids = list(el)
                if kids:
                    kids[-1].tail = (kids[-1].tail or "") + frag
                else:
                    el.text = (el.text or "") + frag
        else:
            el.append(frag)
        first = False
    if fmt_runs:
        try:
            _apply_fmt_runs(el, fmt_runs, fmt_zh)
        except Exception:
            log.warning("[i18n render] 行内排版还原失败")


def _wrap_block_links(blk_zh: str, src_links: "list[tuple[str, str]]") -> str:
    """块级锚定套链接：在 blk_zh 纯文本里，仅为「原块内真实存在的 <a>」补回链接。

    src_links: 原块内每个内链 <a> 的 (href, 日文链接文本)。对每个：
      1. 用 link_terms / glossary 把 ja_text 翻成中文 zh_text（查不到则用 ja_text 本身）；
      2. 在 blk_zh 中把首次出现的 zh_text 包成 <a href>。
    每个原 <a> 只包一次，长词优先避免嵌套。绝不给原块没有链接的位置强加链接
    （位置一一对应原文 <a>，满足「原日文无超链接的中文位置不加链接」原则）。
    返回包裹后的 HTML 片段字符串。
    """
    if not blk_zh or not src_links:
        return blk_zh
    _load_link_terms()
    # 构造 (zh_text, href) 候选，长词优先
    cands = []
    for href, ja_text in src_links:
        zh_text = None
        # 2026-12-08（用户报 list-r「SR角色一览」顶替「SR」）：链接文字本身就是
        # 无语义的短拉丁标签（SSR / SR / R / NPC / UR …）时，一律照抄原文，
        # 不查 link_terms，避免被目标页标题（SR角色一览）替换掉。
        if re.fullmatch(r"[A-Za-z0-9]{1,4}", (ja_text or "").strip()):
            cands.append((ja_text.strip(), href))
            continue
        # link_terms 配置：ja 精确命中（用全局 ja→zh 索引 O(1) 查找，避免遍历全站）
        if _LINK_JA_ZH and ja_text in _LINK_JA_ZH:
            cand = _LINK_JA_ZH[ja_text]
            # 鲁棒性：索引里的中文在 blk_zh 里找不到（如某 slug 段有损坏/字形漂移
            # 的重复条目覆盖了全局索引）→ 不能盲目采用，回退再试别的中文来源，
            # 避免单条坏数据毁掉整页链接。
            if cand and cand in blk_zh:
                zh_text = cand
        # glossary 专名/术语覆盖（也能跳过坏索引）
        if zh_text is None:
            ov = _name_override(ja_text) or _term_override(ja_text)
            if ov:
                zh_text = ov
        if zh_text is None:
            zh_text = ja_text  # 中日同形或查不到：用原文（专名保留）
        cands.append((zh_text, href))
    cands.sort(key=lambda c: len(c[0]), reverse=True)
    # 按候选在 blk_zh 中的位置切分包裹；每个候选只包一次
    used = [False] * len(cands)
    # 收集所有匹配区间
    segs = []  # (start, end, idx)
    for i, (zt, _h) in enumerate(cands):
        if not zt:
            continue
        start = 0
        while True:
            idx = blk_zh.find(zt, start)
            if idx < 0:
                break
            segs.append((idx, idx + len(zt), i))
            start = idx + len(zt)
    if not segs:
        return blk_zh
    segs.sort()
    out = []
    pos = 0
    for s, e, i in segs:
        if used[i]:
            continue  # 同一原 <a> 只包一次（取首个匹配）
        if s < pos:
            continue  # 与已包区间重叠，跳过（长词优先已排序，短词让位）
        out.append(_html.escape(blk_zh[pos:s], quote=False))
        zt, href = cands[i]
        attrib = {"href": href}
        a = lxml_html.Element("a", attrib=attrib)
        a.text = zt
        out.append(lxml_html.tostring(a, encoding="unicode"))
        used[i] = True
        pos = e
    out.append(_html.escape(blk_zh[pos:], quote=False))
    result = "".join(out)
    # 兜底：原块内真实存在、但 blk_zh 文本中无法匹配重建的链接（如 blk.zh 回退日文、
    # 或显示名在 blk_zh 里被拆分）→ 在块末强制追加【显示名】跳转链接（class=escah-ilink），
    # 保证「zh 链接数量/结构须与 ja 一一对应」铁律（绝不因回退而丢链接）。
    lost = [cands[i] for i in range(len(cands)) if not used[i] and cands[i][0]]
    if lost:
        tail = "".join(
            f'<a class="escah-ilink" href="{_html.escape(h, quote=True)}">【{_html.escape(zt, quote=False)}】</a>'
            for zt, h in lost
        )
        result = result + tail
    # inline_terms 含假名子串覆盖（如正文内嵌「Bユニバース」→「B宇宙」）。
    # 仅替换文本节点里的子串，标签（<a href=...>）不受波及。
    return _term_sub_override(result)


def _fill_block_keep_links(el, blk: dict, keys: dict, blk_zh: str, locale: str, sub, slug: str = "") -> None:
    """含链接(<a>)且块级译文完整、但部分子 key 节点级缺译（zh 为空）的块。

    两条铁律（用户 2026-08-04 明确）：
    - 节点级 key 有译文 → 必须显示译文，绝不可回退日文。
    - 节点级 key 无译文（空 zh）但有块级译文 blk_zh → 用块级译文，绝不露日文；
      若原块含 <a> 跳转，尽量保留链接（单 <a> 时把 blk_zh 放进 <a>；多 <a>/复杂
      时整块纯文本 blk_zh，链接丢失但显示中文，待 link_terms 精修）。

    实现：
    1. 收集块内所有文本节点中的 {{keyN}}，判断节点级译文是否齐备。
    2. 齐备 → 逐节点用 sub 替换（保留 <a> 内各自译文 + href）。
    3. 不齐备 → 用 blk_zh：
       - 块内恰好单个 <a>：保留 <a> 壳，blk_zh 进 <a>.text（链接零丢失）。
       - 否则：整块纯文本 blk_zh（链接丢失但显示译文，不露日文）。
    """
    if not blk_zh:
        # 块级译文缺失的极端情况：退而逐 key 回退日文原文（不制造错乱，但会露日文）。
        # 理论上不会发生（调用方已保证 blk_zh 存在），仅作防御。
        return
    # 收集块内文本节点（el.text + 各子元素 text/tail）里的所有 {{keyN}}
    node_texts = [el.text]
    for child in el.iter():
        node_texts.append(child.text)
        node_texts.append(child.tail)
    blob = " ".join(t for t in node_texts if t)
    key_nums = set(_KEY_RE.findall(blob))
    missing = [n for n in key_nums if not keys.get(f"key{n}", {}).get("zh")]
    if blk.get("keys"):
        # 块有节点级 keys：blk_zh 是权威中文整句译文。
        # 块级锚定套链接：先收集原块内真实存在的 <a>（仅内链，外链走特例），
        # 整块纯文本化为 blk_zh 后，仅对「原块有链接的位置」用 _wrap_block_links
        # 精确补回 <a>。绝不跨位置强加（满足「原日文无链接的中文位置不加链接」）。
        # 不逐节点（缺译 key 会回退日文碎片，导致「日文混中文」）。
        # 特例：块内含外链 <a>（href 以 http 开头）→ 保留外链壳（内文日文，专名/站名），
        # 否则纯文本化会丢失外链。块其余文本仍用 blk_zh 中文（含内链锚定补回）。
        ext_links = [a for a in el.iter() if a.tag == "a"
                     and str(a.get("href") or "").lower().startswith("http")]
        if ext_links:
            for child in list(el):
                el.remove(child)
            el.text = blk_zh
            for a in ext_links:
                na = lxml_html.Element("a", attrib={"href": a.get("href")})
                na.text = (a.text or "").strip() or (a.get("title") or "")
                el.append(na)
            return
        # 收集块内内链 <a> 的 (href, 日文链接文本)，用于块级锚定补回
        src_links = []
        for a in el.iter("a"):
            href = (a.get("href") or "").strip()
            if href.lower().startswith("http"):
                continue
            ja_text = (a.text_content() or "").strip()
            m = _KEY_RE.search(ja_text)
            if m:
                k = "key" + m.group(1)
                ja_text = keys.get(k, {}).get("ja", ja_text) or ja_text
            if ja_text and href:
                src_links.append((href, ja_text))
        # 回退：块内 <a> 壳在 i18n 提取时可能丢失（仅留纯文本），
        # 此时改从「日文原页真实内链」补回锚点——link_terms 只含原文有链接的词，
        # 不会给原文无链接的位置强加链接。
        if not src_links and slug:
            src_links = [(h, t) for (t, h) in _ja_link_pairs_for_slug(slug)]
        for child in list(el):
            el.remove(child)
        _set_block_html(el, _wrap_block_links(blk_zh, src_links))
        return
    # 块无 keys（纯整块块）：节点级有缺译 → 用块级译文 blk_zh。
    links = [a for a in el.iter() if a.tag == "a"]
    if len(links) == 1:        # 单链接：保留 <a> 壳及其祖先结构（<strong> 等），blk_zh 整体进 <a>。
        # 注意：<a> 通常不是 el 的直接子节点（可能嵌套在 <strong> 内），
        # 故只改 <a> 自身文本、清掉 <a> 尾部兄弟文本，不移除 el 的子节点。
        a = links[0]
        for c in list(a):
            a.remove(c)
        a.text = _term_sub_override(blk_zh)
        a.tail = None  # 清掉 <a> 后的兄弟文本（如 </a>{{key58}}）
    else:
        # 多链接/复杂结构：同样用块级锚定套链接保留 <a> 壳（绝纯文本化丢失链接），
        # 满足铁律「zh 链接数量/结构须与 ja 一一对应」。
        src_links = []
        for a in el.iter("a"):
            href = (a.get("href") or "").strip()
            if href.lower().startswith("http"):
                continue
            ja_text = (a.text_content() or "").strip()
            m = _KEY_RE.search(ja_text)
            if m:
                k = "key" + m.group(1)
                ja_text = keys.get(k, {}).get("ja", ja_text) or ja_text
            if ja_text and href:
                src_links.append((href, ja_text))
        if not src_links and slug:
            src_links = [(h, t) for (t, h) in _ja_link_pairs_for_slug(slug)]
        for c in list(el):
            el.remove(c)
        _set_block_html(el, _wrap_block_links(blk_zh, src_links))


def _fill_block_ja_links(el, blk: dict, locale: str) -> None:
    """例外页（artists / voice-actors）专用：带超链接的文本块回退日文原文。

    项目规则（用户 2026-08-04）：原画索引 / 声优一览两个页面的带超链接文本块
    不需要翻译，直接用日文原文即可。本函数保留 <a> 链接壳与 href，仅把链接
    内文与块级文本替换为日文（blk['ja']），不套任何 glossary / 译文覆盖。
    无论当前块是否齐备译文都走此分支，保证「带链接块恒为日文原文」。

    关键：清空块容器 el 的非链接文本残留（el.text / 各 <a> 的 tail），否则块级
    分支之后顶层 _KEY_RE.sub(_sub) 会把残留的 {{keyN}} 翻译，破坏「恒为日文」。
    """
    blk_ja = blk.get("ja") or ""
    if not blk_ja:
        return
    links = [a for a in el.iter() if a.tag == "a"]
    if len(links) == 1:
        # 单链接：保留 <a> 壳（含祖先 <strong> 等结构），日文整体进 <a>；
        # 同时清掉块容器 el 的 el.text 与 <a>.tail，避免残留 {{keyN}} 被顶层 _sub 翻译。
        el.text = None
        a = links[0]
        for c in list(a):
            a.remove(c)
        a.text = blk_ja
        a.tail = None
    else:
        # 多链接/复杂结构：保留每个 <a> 壳（href 不动、内文设为日文），
        # 清空块容器 <a> 之外的所有文本与子节点（外层纯文本回退日文，避免残留 {{keyN}}）。
        el.text = None
        for a in links:
            for c in list(a):
                a.remove(c)
            a.text = blk_ja
            a.tail = None
        # 移除非 <a> 的直接子节点（保留嵌套在 <a> 内的结构）
        for child in list(el):
            if child.tag != "a":
                el.remove(child)


def _wrap_ph_in_element(el, ph: str, html_str: str) -> bool:
    """在 el 子树里把**第一次出现的占位符文本** `ph` 原地包成 `html_str`（含 ph）。

    用于「块内链接壳被 drop 后、块级回退又没走」的补救：把 `{{keyN}}` 包成
    `<a class="escah-ilink">…</a>` 或 `<span class="char-ref">…</span>`，
    随后的节点级渲染会把占位符替换成中文显示名，于是链接/浮窗在原位恢复。
    返回是否包裹成功。
    """
    for node in el.iter():
        if node.text and ph in (node.text or ""):
            head, _, tail = node.text.partition(ph)
            node.text = head
            new = lxml_html.fragment_fromstring(html_str)
            node.insert(0, new)
            if tail:
                new.tail = tail
            return True
    return False


def _rewrap_block_links(el, links: "list[tuple[str, str, bool, str]]") -> int:
    """把「块内被 drop 的链接」按原占位符位置补回链接壳（无块级回退时的兜底）。

    为什么需要（实测事故）：zh 分支会把块内 `<a>` 壳 drop 掉，收集到 `block_links[bid]`，
    指望块级回退阶段（句末【】/单元格特例）重建。但**没有 blk.zh 的块**（内容靠词表覆盖
    而非块级整句译文）在 `if not blk.get("zh"): continue` 处直接跳过 → 收集到的链接
    再也没人处理，被静默吞掉。实测 unique-effects 整页 537 个链接（含全部角色跳转）
    在 zh 侧全部消失，而 glossary 等同结构页正常（它有 blk.zh）→ 属漏路径而非设计。
    返回补回的链接数。
    """
    n = 0
    for href, ja_text, is_char, ph in links:
        if not ph:
            continue
        if is_char:
            html_str = (f'<span class="char-ref" data-char="'
                        f'{_html.escape(ja_text, quote=True)}">{ph}</span>')
        else:
            href2, target = _normalize_link_href(href)
            html_str = (f'<a href="{_html.escape(href2, quote=True)}"{target}'
                        f' class="escah-ilink">{ph}</a>')
        if _wrap_ph_in_element(el, ph, html_str):
            n += 1
    return n


# 「值保留日文」行值格的渲染期标记（渲染结束前剥掉，不进入产物）
_RETAIN_ATTR = "data-retain-jp"


def _retain_value_cells(frag, keys: dict):
    """产出模板里「值保留日文」行的值格元素。

    判定：每个 <tr> 的第一个 <th>（没有 th 则第一个单元格）是行标签；标签命中
    retain.is_retain_label 时，其后所有单元格就是「值格」。标签列写法千奇百怪
    （{{keyN}} 占位、纯文本、带括注），统一在这里解析一次，调用方不再各自比对。
    """
    for tr in frag.iter("tr"):
        cells = [c for c in tr if isinstance(c.tag, str) and c.tag in ("th", "td")]
        if len(cells) < 2:
            continue
        label_i = next((i for i, c in enumerate(cells) if c.tag == "th"), 0)
        label = _KEY_RE.sub(
            lambda m: keys.get("key" + m.group(1), {}).get("ja", ""),
            cells[label_i].text_content(),
        )
        if not is_retain_label(label):
            continue
        yield from cells[label_i + 1:]


def _apply_retain_ja(slug: str, tpl: str, keys: dict) -> "tuple[str, frozenset[str]]":
    """渲染前给「值保留日文」的单元格打标记，返回其中不可翻译的 key 集合。

    为什么不再沿用 sitegen._retain_ja_char_rows（渲染成中文后再整格回滚日文）：
      - 那种做法把同一条规则实现了两遍，且依赖「zh/ja 片段 <tr> 行数一致 + 逐格整串
        相等」，页面结构一变（嵌套表、rowspan、标签被译）就静默失效；
      - 更要命的是它只修「已渲染出来的中文」，块级回退、链接显示名各走各的路，漏一个
        就是中文漏进本该保留日文的位置（真实事故：CV 标签显示了「情人节」）。
    现在改为渲染前标记：节点译（_sub）、块级回退（data-i18n-blk 被摘掉）、块外链接
    显示名三处都认这个标记，规则只存在于 retain.py 与这里。
    """
    keep: "set[str]" = set()
    try:
        frag = lxml_html.fragment_fromstring(tpl, create_parent="div")
        for cell in _retain_value_cells(frag, keys):
            cell.set(_RETAIN_ATTR, "1")
            # 摘掉块级标记：否则块级回退会整块换成中文，覆盖值格的「不译」
            cell.attrib.pop(_BLK_ATTR, None)
            raw = lxml_html.tostring(cell, method="html", encoding="unicode")
            keep.update("key" + n for n in _KEY_RE.findall(raw))
        out = lxml_html.tostring(frag, method="html", encoding="unicode")
        if out.startswith("<div>") and out.rstrip().endswith("</div>"):
            out = out[len("<div>"):-len("</div>")]
        return out, frozenset(keep)
    except Exception as err:  # noqa: BLE001 —— 规则失败不应阻断整页渲染
        log.warning("[i18n retain] %s 保留日文标记失败（按全译处理）：%s", slug, err)
        return tpl, frozenset()


def render_locale(slug: str, locale: str) -> str | None:
    """模板 → 最终 HTML。节点级查表替换；zh 局部缺译时块级整句回退。"""
    if not has_i18n(slug):
        return None
    tpl = _tpl_path(slug).read_text(encoding="utf-8")
    entries = load_entries(slug)
    keys = _keys_of(entries)
    blocks = _blocks_of(entries)
    global _CUR_JA_ZH
    # 保留原文（人名/声优名/画师名/五十音行标题）**不进**渲染映射：历史上这些格子
    # 被填过「声优一览」「原画索引」（_page_name_for_href 注入的 bug）或与本人不符的
    # 机翻（实测 はっせん→「破线」、ドスラニアン→「多斯拉尼亚不祥之血+」），
    # 排除后一律回退日文原文，符合「人名用日文」规则，且不改动存量数据。
    _CUR_JA_ZH = {v.get("ja"): v.get("zh") for v in keys.values()
                  if v.get("ja") and v.get("zh") and not _retained_ja(v.get("ja", ""))}

    # 「值保留日文」的行（本名/CV/插画…，名单见 retain.py）：渲染前给值格打标记，
    # 让节点译、块级回退、链接显示名三处统一不译。仅角色详情页有此版式。
    keep_ja_keys: "frozenset[str]" = frozenset()
    if locale == "zh" and slug.startswith("characters/"):
        tpl, keep_ja_keys = _apply_retain_ja(slug, tpl, keys)

    # 单个节点级 key 的 zh 取值（含 glossary 覆盖）。提前定义以便块级回退分支复用。
    def _sub(m: "re.Match") -> str:
        ent = keys.get(f"key{m.group(1)}")
        if not ent:
            return m.group(0)
        if locale == "zh":
            ja = ent.get("ja", "")
            if f"key{m.group(1)}" in keep_ja_keys:
                # 「值保留日文」行：词表/译文一律不采用，直接回退原文
                return _html.escape(ja, quote=False)
            # PukiWiki 页面元数据（最后更新时间等）：按铁律永不显示、永不翻译。
            # 解析期未剥离的残留（拼写变体最終更新時間），渲染期直接隐藏该节点。
            if _METADATA_RE.search(ja) or _METADATA_RE.search(ent.get("zh", "")):
                return ""
            # 保留原文（人名等）优先于一切词表/译文覆盖：一律回退日文原文。
            # 理由同 _CUR_JA_ZH 处的注释（历史误注入与错译都不可见化）。
            if _retained_ja(ja):
                return _html.escape(ja, quote=False)
            ov = _term_override(ja)  # 站点术语最高优先级覆盖
            if ov is not None:
                base = _html.escape(ov, quote=False)
            else:
                ov = _name_override(ja)
                if ov is not None:
                    base = _html.escape(ov, quote=False)  # 独立名词直接覆盖
                else:
                    ov = _high_freq_exact(ja)  # 纯汉字高频词整词精确覆盖
                    if ov is None:
                        ov = _high_freq_all(ja)  # 含假名词条整词精确覆盖（如 レガリア）
                    if ov is not None:
                        base = _html.escape(ov, quote=False)
                    else:
                        # 结构化数字模板（中日同形，仅数字变化）：直接复用原文作 zh，
                        # 无需人工翻译。覆盖「第N期 / X次 / X-Y(消耗STN) / 灵魂xN」等，
                        # 也兜住已入库但 zh 缺失的历史残留。
                        tpl_zh = _numeric_template_zh(ja)
                        if tpl_zh is not None:
                            base = _html.escape(tpl_zh, quote=False)
                        else:
                            # zh 为空时用 glossary/phrases.yaml 的整串译文兜底
                            # （仅为空才用，绝不覆盖已有真译文）
                            # 渲染优先级：**手工逐句表** > 已存 zh > 生成表 phrases > 原文。
                            # 手工表放最前是刻意的：拆字段落的 i18n zh 常是错位旧值，
                            # 而 build 的按 ja 回贴会反复写回它，只清空压不住（实测）。
                            text = (_phrase_manual_zh(ja) or ent.get("zh")
                                    or _phrase_zh(ja) or ja)
                            text = _correct_text(text)  # 漏译/错译纠正 + 含假名高频词子串替换
                            text = _strip_comment_sig(text)  # 评论签名兜底剥离
                            base = _html.escape(text, quote=False)
            return base
        return _html.escape(ent.get("ja", ""), quote=False)

    # —— 新链接方案（句末【】标签，替代旧「句中切割注入」）——
    # 收集模板内所有正文 <a>（规范化 href + 日文链接文本），按所属块(_BLK_ATTR) 归属记录；
    # 随后 drop 掉 <a> 壳（链接不再在句中注入，改到句末【】标签）。
    # 链接绑定原日文 href（不依赖中文名匹配 → 译名不准也不丢跳转）。
    # 显示名取 glossary 中文译名（优先 names→terms→high_freq，兜底日文原文）。
    # 角色链接（href 指向 characters/，或 <span data-char> 角色名）为「独立处理逻辑」：
    # 生成【角色名】浮窗标签（class=char-ref，无 href，不跳转），与正常跳转超链接
    # （class=escah-ilink，点击跳转）严格区分。
    from collections import defaultdict
    block_links: "dict[str, list[tuple[str, str, bool, str]]]" = defaultdict(list)
    # 链接源：①正文 <a>（站内跳转/外链）；②角色名 <span data-char="日文名">
    # （sitegen 把指向角色详情页的 <a> 去链接化为 data-char，在此还原成句末【链接】）。
    # 块内 <a> drop 句中壳（不注入），统一在块级回退阶段句末追加/原地包裹。
    _HAS_LINK_SRC = ("<a" in tpl) or ('data-char=' in tpl)
    # 过滤 PukiWiki 编辑/管理类链接（?cmd=edit / table_edit / backup / source 等）：
    # 这些是 wiki 后台编辑入口（如表格「編集」按钮指向 ?cmd=table_edit&page=テーブル/SSR），
    # 对镜像站读者无意义。中日两版都剥离，保证「照搬」的是内容超链接而非编辑后台。
    if _HAS_LINK_SRC:
        try:
            _efrag = lxml_html.fragment_fromstring(tpl, create_parent="div")
            _EDIT_LINK_RE = re.compile(
                r"cmd=(edit|table_edit|backup|source|freeze|unfreeze|upload|referer|log|guiedit)")
            # PukiWiki 在**每张表末尾**单独加一行「編集」（除这一个编辑链接外整行都是空格子）。
            # 只把链接去壳会留下一条空行：行数徽标因此比实际条数多 1（角色一览 SSR/SR/R
            # 合计 393 而首页「收录角色」是 390），页面上也多一条空行。整行删除。
            _edit_rows = []
            for _etr in _efrag.xpath(".//tr"):
                _elinks = [_ea for _ea in _etr.xpath(".//a")
                           if _EDIT_LINK_RE.search((_ea.get("href") or "").strip())]
                if len(_elinks) != 1 or len(_elinks[0]):
                    continue  # 一行多个编辑链接 / 链接里还夹着图片文字 → 不是纯编辑行
                _pure = True
                for _ecell in _etr.xpath("./td|./th"):
                    if (_ecell.text or "").strip():
                        _pure = False
                        break
                    _kids = list(_ecell)
                    if _kids and (len(_kids) > 1 or _kids[0] is not _elinks[0]):
                        _pure = False
                        break
                    if (_ecell.tail or "").strip():
                        _pure = False
                        break
                if _pure:
                    _edit_rows.append(_etr)
            for _etr in _edit_rows:
                _etr.getparent().remove(_etr)
            for _ea in _efrag.xpath(".//a"):
                _eh = (_ea.get("href") or "").strip()
                if _EDIT_LINK_RE.search(_eh):
                    _ea.drop_tag()
            _etpl = lxml_html.tostring(_efrag, method="html", encoding="unicode")
            if _etpl.startswith("<div>") and _etpl.rstrip().endswith("</div>"):
                _etpl = _etpl[len("<div>"):-len("</div>")]
            tpl = _etpl
        except Exception:
            log.warning("[i18n render] %s 编辑链接剥离失败", slug)

    # 仅 zh 走「句末【】」方案：drop 块内 <a> 壳、收集链接、块级回退时句末重造/原地包裹。
    # 日文分支不进此逻辑 —— 保留模板 <a> 壳（href + 内文日文原文），忠实照搬原站链接，
    # 绝不 drop（否则日文页超链接全部丢失，与中文页结构不一致，违背「中文链接照搬日文」）。
    if _HAS_LINK_SRC and locale == "zh":
        try:
            lfrag = lxml_html.fragment_fromstring(tpl, create_parent="div")

            _seen_per_block: "dict[str, set]" = defaultdict(set)  # bid -> {(disp,is_char)}

            def _collect_link(href: str, ja_text: str, el) -> None:
                # 先留存**占位符原文**（ja_text 稍后会被替换成 key 的日文原文，不能再当锚点用）
                ph = (ja_text or "").strip()
                # PukiWiki 阅读链接（?page=XXX，非编辑类 cmd=edit 等）：保留 <a> 壳，
                # 与 ja 分支一致（ja 不 drop、原样 ?page= 链接）。否则 zh 会丢这 101 个
                # 链接，违反「zh 链接数量须与 ja 一一对应」铁律。href 保留原 ?page= 形式
                # （与 ja 同源，部署时这些链接由 sitegen 层处理）。
                if "?page=" in href and "cmd=" not in href:
                    if ja_text:
                        el.text = _disp_name(ja_text, href, False, locale)
                        el.set("class", "escah-ilink")
                    return
                if not ja_text:
                    el.drop_tag()
                    return
                # 过滤 PukiWiki 编辑/管理类链接（?cmd=edit / table_edit / backup / source /
                # freeze 等）：这些是 wiki 后台编辑入口（如表格「編集」按钮指向
                # ?cmd=table_edit&page=テーブル/SSR），对镜像站读者无意义，不照搬。
                # 仅保留「阅读」链接（?page= 内容页 / list-*.html 分类页 / 角色详情页）。
                if re.search(r"cmd=(edit|table_edit|backup|source|freeze|unfreeze|upload|referer|log|guiedit)", href):
                    el.drop_tag()
                    return
                is_char = bool(re.search(r"characters/([^ \"#'?]+?)\.html", href))
                m = _KEY_RE.search(ja_text)
                if m:
                    k = "key" + m.group(1)
                    ja_text = keys.get(k, {}).get("ja", ja_text) or ja_text
                disp = _disp_name(ja_text, href, is_char, locale)
                bid = None
                p = el.getparent()
                while p is not None:
                    if _BLK_ATTR in p.attrib:
                        bid = p.get(_BLK_ATTR)
                        break
                    p = p.getparent()
                # 去重只对**块内**链接生效：那是给「一句话里同一角色反复出现」用的，
                # 避免句末堆一串重复标签。块外链接（bid=None，典型是表格单元格里的角色名）
                # 没有"同一句"的概念 —— 原来把它们全塞进共享桶 "__top__"，导致同页第二次
                # 出现的同一角色直接丢链接（实测 unique-effects：537 个内链只剩 366 个，
                # 与 ja 不再一一对应）。块外一律不去重。
                if bid is not None and is_char:
                    # 块内去重仅针对角色链接（同一句里同一角色反复出现，避免句末堆
                    # 重复标签）；普通内链（装备/页面）按原文次数一一保留，确保 zh
                    # 与 ja 链接数量一致（如 equip-124 同一句两次「风火二轮·B」）。
                    if (disp, is_char) in _seen_per_block[bid]:
                        el.drop_tag()
                        return
                    _seen_per_block[bid].add((disp, is_char))
                if bid:
                    # 块内链接：drop 句中壳，统一到块级回退阶段处理（句末【】/原地包裹）。
                    # 第 4 项 `ph` 记录**模板占位符原文**（如 `{{key59}}`）：无 blk.zh 的块
                    # 走不到块级回退，必须靠它在原地把链接壳补回来（见 _rewrap_block_links）。
                    block_links[bid].append((href, ja_text, is_char, ph))
                    el.drop_tag()
                else:
                    # 块级外链接（如 h2 标题里的并列链接）：保留 <a> 壳，原地中文化，
                    # 行内并列显示（与日文原页结构一致，避免 drop 后凭空重造/嵌套）。
                    # 角色名（is_char）降级为不跳转浮窗：去掉 href，加 data-char。
                    if is_char:
                        # 头像图标链接（<a><img></a>）：原页面图片列就只有头像图，
                        # 没有名字文本。把 <img> 提升为独立图片（移到 <a> 之前），
                        # 然后直接 drop 掉 <a> 壳，绝不凭空添加名字 span。
                        imgs = el.xpath(".//img")
                        if imgs:
                            for img in imgs:
                                el.addprevious(img)
                            el.drop_tag()
                        else:
                            # ⚠️ 纯文字的块外角色链接（<a>…</a> 里没有 <img>）**绝不能 drop**：
                            #    这里原来是无条件 `el.drop_tag()`，于是表格里成百上千个角色跳转
                            #    在 zh 侧净丢失、也没有任何替代标签（实测 unique-effects：
                            #    ja 有 537 个 characters/ 内链 → zh 0 个，用户无法点进角色页；
                            #    同结构的 glossary 正常，所以一直没被发现）。
                            #    与「块外普通链接」保持一致：原地中文化并保留 href（zh 链接数
                            #    必须与 ja 一一对应，这是项目铁律）。
                            el.text = disp
                            href2, target = _normalize_link_href(href)
                            el.set("href", href2)
                            if target:
                                el.set("target", target.lstrip())
                            el.set("class", "escah-ilink")
                    else:
                        el.text = disp
                        href2, target = _normalize_link_href(href)
                        el.set("href", href2)
                        if target:
                            el.set("target", target.lstrip())
                        el.set("class", "escah-ilink")

            for a in lfrag.xpath(".//a"):
                href = (a.get("href") or "").strip()
                # 「值保留日文」行里的链接（CV→声优一览、插画→原画索引）：整段照搬日文页，
                # href / class / 显示名都不动。保持 `<a class="internal-link">` 原壳，
                # 与 ja 一侧结构完全一致（改成 escah-ilink 会丢原站样式与 data-link）。
                if a.xpath(f"ancestor::*[@{_RETAIN_ATTR}]"):
                    continue
                # 页内锚点（目录 .contents / 正文 #id 链接）：保留 <a> 壳，
                # 让点击能跳转。drop 会移除 href 使目录变纯文本无法点击（回归 bug）。
                if href.startswith("#"):
                    continue
                if not href:
                    a.drop_tag()
                    continue
                # 含图片的 <a>（如角色头像链接 <a><img></a>）：这是图片不是纯文字链接，
                # 用户铁律「图片绝不动」——原样保留整个 <a><img></a>（图片 + 跳转都在），
                # 不参与 drop / 句末【】逻辑，照搬日文结构。
                if a.xpath(".//img"):
                    continue
                # 角色详情页链接（可能带 __ROUTE__ 前缀或相对路径）：规范化为
                # /zh/characters/<名>.html，避免 _normalize_link_href 后半段丢失 characters/。
                cm = re.search(r"characters/([^ \"#'?]+?)\.html", href)
                if cm:
                    href = "/zh/characters/" + urllib.parse.quote(
                        urllib.parse.unquote(cm.group(1))
                    ) + ".html"
                _collect_link(href, (a.text_content() or "").strip(), a)
            # 角色名：<span data-char="日文名"> 原位转 char-ref（不移动、不句末追加）。
            # 原站角色名（如 b-universe 的「角色吐槽」结构）位于 <ul> 评论列表之前，
            # 必须保留原位——整块替换会把它丢到块末（ul 之后），违背原排版。
            # → 仅把 span 原地升级为 class=char-ref（浮窗接管、不跳转），文本由后续
            #   节点级渲染填中文显示名；绝不收进 src_links 做句末【】追加。
            for sp in lfrag.xpath(".//span[@data-char]"):
                # 「值保留日文」行里的名字：保持日文原文与原始结构，不升级成浮窗标签
                # （与 ja 页一致；升级会把显示名换成中文）。
                if sp.xpath(f"ancestor::*[@{_RETAIN_ATTR}]"):
                    continue
                # 原站角色 tooltip（class=plugin-tooltip）内的名字是装饰性蓝色气泡，
                # 不作为链接源收集/丢弃；前端 collectBlockCharTags 会把它当纯文本角色名
                # 在块末追加一次【角色名】浮窗标签（保留原 span 不重复处理）。
                if sp.get("class") and "plugin-tooltip" in sp.get("class"):
                    continue
                # 头像图标 span（内部是 <img>，无文字）：这是行内头像图片，不是超链接/
                # 角色名文本，用户明确要求"图片不要动"。原样保留整个 span（含 img），
                # 不收集、不 drop、不让前端在句末重复追加文字【角色名】。
                if sp.xpath(".//img"):
                    continue
                name = (sp.get("data-char") or "").strip()
                if not name:
                    continue
                # 原位升级为 char-ref：保留 data-char（日文 key）、浮窗不跳转、不句末追加。
                sp.set("class", "char-ref")
                sp.set("data-char", name)
                # 文本（{{keyN}} 占位）交由节点级渲染替换为中文显示名，此处不动。
                # 不调用 _collect_link → 不进入 src_links，块级回退也不整块替换（见下）。
            tpl = lxml_html.tostring(lfrag, method="html", encoding="unicode")
            if tpl.startswith("<div>") and tpl.rstrip().endswith("</div>"):
                tpl = tpl[len("<div>"):-len("</div>")]
        except Exception:
            log.warning("[i18n render] %s 模板链接收集失败", slug)

    # 块级回退：zh 且块内有缺译且块级译文存在 → 整块换为纯文本 zh + 句末【】标签
    if _BLK_ATTR in tpl:
        try:
            frag = lxml_html.fragment_fromstring(tpl, create_parent="div")
            for el in frag.xpath(f".//*[@{_BLK_ATTR}]"):
                bid = el.get(_BLK_ATTR)
                el.attrib.pop(_BLK_ATTR, None)
                blk = blocks.get(bid)
                if not blk or locale != "zh":
                    continue
                # PukiWiki 插件指令块（#region/#includex/#endregion …）：整块**每一行**都是
                # 插件指令 → 这是**Wiki 源码**不是正文（special-attributes「編集例」就是把
                # 源码当示例贴出来），必须整块照抄日文原文。翻译不仅没意义，还会被
                # _correct_text 的高频词子串替换二次破坏（キャラ一覧→角色一覧、フェス→盛典），
                # 让示例彻底失效。
                if _plugin_directive_block(blk.get("ja", "")):
                    _set_block_html(el, blk.get("ja", ""))
                    continue
                # 压平前抽出行内排版（粗体/删除线/彩色 span），压平后按文本套回，
                # 保证 zh 页与原 WIKI raw 的加粗位置一致（见 _collect_fmt_runs）。
                fmt_runs = _collect_fmt_runs(el, keys, blk.get("ja", ""), slug)
                # 块内含角色名标记（char-ref / data-char / plugin-tooltip，排除头像 img）：
                # 整块纯文本替换会丢失其原位（被丢到块末 ul 之后），违背原排版，
                # 且会清空 plugin-tooltip 结构导致浮窗丢失、块级 blk.zh 残留的评论签名
                # （-- [ID]时间）拼进角色名。默认退回节点级渲染，保留原位角色名
                # （缺译 key 兜底显示日文），插件 tooltip 由前端升级为 char-ref 浮窗。
                char_span_in_block = el.xpath(
                    ".//span[(@data-char or contains(concat(' ', normalize-space(@class), ' '), ' char-ref ') or contains(concat(' ', normalize-space(@class), ' '), ' plugin-tooltip '))]"
                    "[not(.//img)]"
                )
                if char_span_in_block:
                    # 节点级全译 → 维持原位 char-ref 浮窗（正常情况，行为不变）。
                    node_keys = blk.get("keys", [])
                    _all_trans = bool(node_keys) and all(
                        (keys.get(k, {}).get("zh") or "").strip() for k in node_keys
                    )
                    if _all_trans:
                        continue
                    # 节点级有缺译、但块级 blk.zh 完整：用块级中文作正文、句末补【角色名】
                    # 浮窗，避免整块回退日文（用户反馈 raid-formations 等页因此露日文）。
                    blk_zh_full = (blk.get("zh") or "").strip()
                    if blk_zh_full:
                        blk_zh_out = _strip_comment_sig(
                            _enforce_block_names(blk.get("ja", ""), _correct_text(blk_zh_full))
                        )
                        extra = ""
                        _seen_disp = set()
                        for _sp in char_span_in_block:
                            _cls = _sp.get("class") or ""
                            if "plugin-tooltip" in _cls:
                                # 插件 tooltip：前端 collectBlockCharTags 会按原 span 在块末
                                # 追加一次【角色名】浮窗，这里不再重复收集。
                                continue
                            if _sp.xpath(".//img"):
                                continue
                            _name = (_sp.get("data-char") or "").strip()
                            if not _name:
                                continue
                            _disp = _disp_name(_name, "", True, locale)
                            if not _disp:
                                continue
                            # 2026-12-08：正文里已经写出这个角色名（非链接）时不再追加【名】徽标。
                            # 徽标的作用是「中文正文没提到该角色时补一个可浮窗的名字」；名字已经
                            # 在句中出现，再挂一个【幻境】只会变成噪声（用户报 raid-recommended
                            # 表格句末多出「【幻境】」）。缺名时仍然补，浮窗功能不变。
                            if _disp in blk_zh_out or _disp in _seen_disp:
                                continue
                            _seen_disp.add(_disp)
                            extra += (
                                f'<span class="char-ref" data-char="'
                                f'{_html.escape(_name, quote=True)}">'
                                f'【{_html.escape(_disp, quote=False)}】</span>'
                            )
                        _set_block_html(
                            el, _insert_tail_before_tag(blk_zh_out, extra),
                            fmt_runs, blk_zh_out,
                        )
                        continue
                    # 块级也无译文 → 退回节点级（日文兜底， unavoidable）
                    continue
                # 块内含图片（<span data-char><img> 或 <a><img> 等任意 img）：
                # 图片用户要求不动，整块纯文本替换会清空 img，因此跳过块级回退、
                # 退回节点级渲染（节点级只替换 {{keyN}} 文本，保留 img 原样）。
                if el.xpath(".//img"):
                    continue
                src_links = block_links.get(bid, [])
                # 例外页（artists / voice-actors）：带链接块恒为日文原文，
                # 句末追加【日文名】（保留 href，不翻译内文）。
                if slug in SKIP_LINK_SLUGS:
                    if not blk.get("ja"):
                        continue
                    blk_ja = blk["ja"]
                    if src_links:
                        extra = ""
                        seen_links = set()
                        for href, ja_text, is_char, *_ in src_links:
                            disp = _disp_name(ja_text, href, is_char, locale)
                            if (disp, is_char) in seen_links:
                                continue
                            seen_links.add((disp, is_char))
                            if is_char:
                                extra += (
                                    f'<span class="char-ref" data-char="'
                                    f'{_html.escape(ja_text, quote=True)}">'
                                    f'【{_html.escape(disp, quote=False)}】</span>'
                                )
                            else:
                                href2, target = _normalize_link_href(href)
                                extra += (
                                    f'<a href="{_html.escape(href2, quote=True)}"{target}'
                                    f' class="escah-ilink">【{_html.escape(disp, quote=False)}】</a>'
                                )
                        _set_block_html(el, _insert_tail_before_tag(blk_ja, extra))
                    else:
                        _set_block_html(el, blk_ja)
                    continue
                if not blk.get("zh"):
                    # ⚠️ 不能直接 continue：块内链接壳已被 drop 进 block_links[bid]（见
                    # _collect_link 的 `if bid:` 分支），此处是**没有 blk.zh 的块**唯一的
                    # 收尾机会。原地补回链接/浮窗，否则链接被静默吞掉
                    # （实测 unique-effects 整页 537 个链接全丢；glossary 因有 blk.zh 而正常）。
                    _rewrap_block_links(el, block_links.get(bid, []))
                    continue
                # 节点级全有译文也走整块 blk_zh 替换（blk_zh 是完整中文整句）；
                # 链接统一在句末追加（block_links[bid]），不再保留行内 <a> 壳。
                blk_zh = blk["zh"]
                # 安全阀：blk.zh 明显短于 blk.ja（且 ja 含多行/多句）时，判定为
                # 「短词冒充整句」的损坏数据（fill 错位所致）。此时绝不整块替换清空正文，
                # 退回「保留日文节点级渲染 + 仅句末追加链接」（句尾链接本质属插件，
                # 不影响译文与排版）。原文正文原样保留，仅丢链接，符合铁律。
                blk_ja_safe = blk.get("ja", "")
                # ⚠️ 比长度时必须先剥掉评论签名与残留的 [ID]：那些是纯 ASCII，会把日文串
                #    撑长 20～40 字，短评的合法中文译文（中文普遍只有日文的 4～6 成）
                #    就会被下面这道「短词冒充整句」安全阀误判，整块回退日文
                #    （实测 raid-buff-debuff 评论区一条两行短评长期露日文：ja 46 字 /
                #     zh 22 字 = 0.48，恰好被 0.5 门槛拦住）。
                #    阈值同时放宽到 0.35 且要求 ja 有足够长度 —— 该阀只该拦
                #    「一个短词冒充整段」那种明显损坏，不该拦正常的中文缩写。
                _ja_len_ref = _strip_comment_sig(blk_ja_safe)
                _ja_len_ref = re.sub(r"[\[［][A-Za-z0-9._/]{6,}[\]］]", "", _ja_len_ref)
                _ja_len_ref = _ja_len_ref.strip()
                if (blk_ja_safe.count("\n") + blk_ja_safe.count(_BR_PH)
                        and len(_ja_len_ref) >= 30
                        and len(blk_zh) < len(_ja_len_ref) * 0.35):
                    extra_safe = ""
                    for href, ja_text, is_char, *_ in src_links:
                        disp = _disp_name(ja_text, href, is_char, locale)
                        if is_char:
                            extra_safe += (
                                f'<span class="char-ref" data-char="'
                                f'{_html.escape(ja_text, quote=True)}">'
                                f'【{_html.escape(disp, quote=False)}】</span>'
                            )
                        else:
                            href2, target = _normalize_link_href(href)
                            extra_safe += (
                                f'<a href="{_html.escape(href2, quote=True)}"{target}'
                                f' class="escah-ilink">【{_html.escape(disp, quote=False)}】</a>'
                            )
                    _set_block_html(el, _insert_tail_before_tag(blk_ja_safe, extra_safe))
                    continue
                ov = _name_override(blk.get("ja", ""))
                if ov is not None:
                    blk_zh = ov
                else:
                    blk_zh = _enforce_block_names(blk.get("ja", ""), _correct_text(blk["zh"]))
                # 评论发送签名（-- [ID]YYYY-MM-DD(周X)HH:MM:SS）兜底剥离：
                # 节点级路径(2514)已剥离，但无链接块级整块替换路径此前漏剥离，
                # 导致正文/角色名后拼接评论复发。此处统一兜底。
                blk_zh = _strip_comment_sig(blk_zh)
                if not src_links:
                    _set_block_html(el, blk_zh, fmt_runs, blk_zh)  # 无链接：整块纯文本替换（清空内部残留占位）
                    continue
                # 表格单元格特例：单元格纯文本恰为该单链接词（原文就只有这个词）
                # → 直接【中文名】，不显示括号外译文（单元格文本本身就是译文）。
                blk_ja = blk.get("ja", "")
                if len(src_links) == 1 and _norm_ns(blk_ja) == _norm_ns(src_links[0][1]):
                    href, ja_text, is_char, *_ = src_links[0]
                    name = _disp_name(ja_text, href, is_char, locale)
                    if is_char:
                        # 单元格纯文本恰为角色名 → 无括号「角色名」浮窗标签（隐藏原位，只显示浮窗名）
                        _set_block_html(
                            el,
                            f'<span class="char-ref" data-char="'
                            f'{_html.escape(ja_text, quote=True)}">'
                            f'{_html.escape(name, quote=False)}</span>',
                        )
                    else:
                        href2, target = _normalize_link_href(href)
                        _set_block_html(
                            el,
                            f'<a href="{_html.escape(href2, quote=True)}"{target}'
                            f' class="escah-ilink">【{_html.escape(name, quote=False)}】</a>',
                        )
                    continue
                # 普通句子：翻译文本 + 链接
                # 规则（照搬日文、不重复、不丢失）：
                #  - 角色名(is_char) 恒为句末【角色名】浮窗（不跳转），原位保留不替换。
                #  - 普通链接：若正文 blk_zh 已含该链接的「日文原词」或「中文显示名」，
                #    则原地包成可点击 <a>（日文词中文化 / 中文词加壳），不句末追加，防重复；
                #    否则句末追加【中文名】（忠实照搬日文：日文句末才有的链接，中文也句末出现）。
                extra = ""
                seen_links = set()
                # 评论发送签名（-- [ID]时间）兜底剥离，避免拼进正文/角色名。
                blk_zh_out = _strip_comment_sig(blk_zh)
                # 原地包裹对：(needle, 替换后<a>串)；needle 优先日文原词(ja_text)，
                # 其次中文显示名(disp)，且要求该针在「初始」正文标签外纯文本中仅出现一次
                # （避免短词误伤）。所有对收集后按 needle 长度降序一次性包裹，
                # 长词优先可避免 SR/R 钻进已包裹的 SSR 内部造成嵌套坏链。
                wrap_pairs: "list[tuple[str, str]]" = []
                wrap_boundaries: "set[str]" = set()
                for href, ja_text, is_char, ph, *_ in src_links:
                    disp = _disp_name(ja_text, href, is_char, locale)
                    # 去重只对块内角色链接生效（同句同角色重复出现时只留一个浮窗）；
                    # 普通内链按原文出现次数保留（如 equip-124 同句两处「风火二轮·B」）。
                    if is_char:
                        if (disp, is_char) in seen_links:
                            continue
                        seen_links.add((disp, is_char))
                    # 2026-12-18（用户报角色页顶栏「SSR角色一览 | SR角色一览 | R角色一览」断链并重复）：
                    # 原块内链接由 {{keyN}} 承载时，优先用该 key 的节点级中文译文作为锚定文本与显示名。
                    # 角色页 key 译作「SSR角色一览」，而 _disp_name 走 link_terms 只给「SSR角色」，
                    # 后者是前者的前缀，先包走「SSR角色」导致「一览」裸露；且「SR角色」又在
                    # 「SSR角色」里子串命中，最终未包上的链接以【SR角色】【R角色】兜底追加到行尾。
                    key_zh = ""
                    if not is_char:
                        _km = _KEY_RE.search(ph or "")
                        if _km:
                            key_zh = (keys.get("key" + _km.group(1), {}).get("zh") or "").strip()
                    if is_char:
                        # 2026-12-08（用户报「圣剑科斯莫斯【幻境】」）：
                        #   ① 名字在正文里只出现一次 → 原位包成浮窗，不另挂徽标；
                        #   ② 出现多次 → 什么也不加（句末堆两三个【名】比不加更吵）；
                        #   ③ 正文没提到这名角色 → 仍按旧行为句末补【名】徽标，
                        #      保留浮窗入口（这是徽标原本的唯一用途）。
                        cnt_disp = _count_outside_tags(blk_zh, disp) if disp else 0
                        cnt_ja = _count_outside_tags(blk_zh, ja_text) if ja_text else 0
                        needle = None
                        if cnt_disp == 1:
                            needle = disp
                        elif cnt_ja == 1:
                            needle = ja_text
                        if needle:
                            wrap_pairs.append((
                                needle,
                                f'<span class="char-ref" data-char="'
                                f'{_html.escape(ja_text, quote=True)}">'
                                f'{_html.escape(disp, quote=False)}</span>',
                            ))
                        elif cnt_disp == 0 and cnt_ja == 0:
                            extra += (
                                f'<span class="char-ref" data-char="'
                                f'{_html.escape(ja_text, quote=True)}">'
                                f'【{_html.escape(disp, quote=False)}】</span>'
                            )
                        continue
                    needle = None
                    for cand in ((key_zh, ja_text, disp) if key_zh else (ja_text, disp)):
                        # 以 ASCII 字母/数字开头的锚定文本（如 SSR/SR/R、SSR角色一览）
                        # 启用左边界匹配，避免「SR角色一览」被算进「SSR角色一览」内部、
                        # 「R角色一览」被算进「SR角色一览」内部而导致计数 >1 或错包。
                        need_boundary = bool(cand and cand[0].isascii() and cand[0].isalnum())
                        cnt = (_count_outside_tags(blk_zh, cand, boundary=True) if need_boundary
                               else _count_outside_tags(blk_zh, cand))
                        if cand and cnt == 1:
                            needle = cand
                            if need_boundary:
                                wrap_boundaries.add(cand)
                            break
                    if needle:
                        # 锚定文本若是 key 的完整中文译文（如「SSR角色一览」），
                        # 链接内文也用它，不能只写短名「SSR角色」而吞掉后面的「一览」。
                        anchor_label = key_zh if key_zh and needle == key_zh else disp
                        wrap_pairs.append((
                            needle,
                            f'<a href="{_html.escape(_normalize_link_href(href)[0], quote=True)}"'
                            f'{_normalize_link_href(href)[1]}'
                            f' class="escah-ilink">{_html.escape(anchor_label, quote=False)}</a>',
                        ))
                    else:
                        href2, target = _normalize_link_href(href)
                        label = key_zh or disp
                        extra += (
                            f'<a href="{_html.escape(href2, quote=True)}"{target}'
                            f' class="escah-ilink">【{_html.escape(label, quote=False)}】</a>'
                        )
                if wrap_pairs:
                    wrap_pairs.sort(key=lambda p: -len(p[0]))
                    blk_zh_out = _wrap_needles_outside_tags(blk_zh_out, wrap_pairs, wrap_boundaries)
                _set_block_html(el, _insert_tail_before_tag(blk_zh_out, extra), fmt_runs, blk_zh_out)
            tpl = lxml_html.tostring(frag, method="html", encoding="unicode")
            if tpl.startswith("<div>") and tpl.rstrip().endswith("</div>"):
                tpl = tpl[len("<div>"):-len("</div>")]
        except Exception:
            log.warning("[i18n render] %s 块级回退失败，退回节点级渲染", slug)

    def _apply_config_links(html: str, ja_link_words: "set[str]") -> str:
        """zh 镜像页：按 glossary/link_terms.yaml 配置，把指定中文词包裹成 <a>。

        与已废弃的整句链接方案不同，本函数做「词级精确子串匹配」：
        对当前 slug 的配置条目，在生成的 zh HTML 文本里找到 links[].zh 词，
        用 <a href=...> 包裹（外链用原 href，站内 'xxx.html' 归一化为 /zh/xxx.html）。
        安全约束：已处于某 <a> 内部的词不再重复包裹；不误改标签属性值里的相同字串；
        同一 slug 内相互包含的 zh 词按长词优先，避免嵌套坏链。找不到匹配词静默跳过。

        每页独立判断：link_terms 的 ja 词仅当在当页日文原文里本身是 <a> 链接时，
        中文译文才包裹超链接（ja_link_words 为该页 ja 原文所有链接文本集合）。
        这保留了「同词跨页复用配置」的便利，又避免中文页出现原页没有的强加链接。
        """
        _load_link_terms()
        if not _LINK_TERMS:
            return html
        # 当前页 slug 条目 + 全局 "*" 条目合并（全局条目对所有页面生效，
        # 用于「同一个词跨多页出现、只精修一次」的场景）。
        entries = list(_LINK_TERMS.get(slug, [])) + list(_LINK_TERMS.get("*", []))
        if not entries:
            return html
        # 每页独立判断：仅保留「当页日文原文该 ja 词本身是链接」的条目。
        # ja 为空的兼容条目（无 ja 溯源）一律保留，向后兼容。
        if ja_link_words:
            entries = [
                e for e in entries
                if not e.get("ja") or e["ja"] in ja_link_words
            ]
            if not entries:
                return html
        # 长词优先（避免「问题」被先包、再包「常见问题」导致嵌套）
        entries = sorted(entries, key=lambda e: len(e["zh"]), reverse=True)
        try:
            frag = lxml_html.fragment_fromstring(html, create_parent="div")
        except Exception:
            return html

        def wrap_text(node, word, href, target):
            """在 node 的文本节点里，把 word 出现的首次位置包成 <a>（已含 <a> 则跳过）。"""
            if node.text and word in node.text:
                # 若本节点自身已在 <a> 内则不动
                if node.tag == "a":
                    return False
                idx = node.text.index(word)
                before = node.text[:idx]
                after = node.text[idx + len(word):]
                attrib = {"href": href}
                a = lxml_html.Element("a", attrib=attrib)
                a.text = word
                # 把 node 的文本切分：before 保留，a 插入，after 成为 a.tail
                node.text = before
                node.insert(0, a)
                a.tail = after
                return True
            return False

        def walk(el):
            changed_any = False
            # 标题标签（h1-h6）内不包 link_terms 链接：原站标题通常是纯文本 + 锚点，
            # 正文中同名词的业务链接会被「每页独立判断」误判，导致标题被强加跨页链接
            # （如 faq 各 h3「宝箱/限界突破」、gacha h2「常见问题」）。镜像忠实性原则下
            # 标题不加业务链接。标题内的 <a>（如 † 锚点）子节点仍递归但不在此处理。
            is_heading = el.tag in ("h1", "h2", "h3", "h4", "h5", "h6")
            # 先处理自身文本（标题跳过）
            if not is_heading:
                for e in entries:
                    href, target = _normalize_link_href(e["href"])
                    if wrap_text(el, e["zh"], href, target):
                        changed_any = True
                        break  # 一个文本节点只处理一次（长词优先已排序）
            # 递归子节点（跳过已包好的 <a> 内部，避免嵌套）
            if el.tag != "a":
                for child in list(el):
                    walk(child)
            return changed_any

        walk(frag)
        out = lxml_html.tostring(frag, method="html", encoding="unicode")
        if out.startswith("<div>") and out.rstrip().endswith("</div>"):
            out = out[len("<div>"):-len("</div>")]
        return out

    html = _KEY_RE.sub(_sub, tpl)
    # zh 镜像页链接补回：已由块级 _wrap_block_links（在 _fill_block_keep_links 内）接管，
    # 仅对「原块内真实存在的 <a>」做块级锚定包裹，绝不跨位置强加（满足「原日文无链接
    # 的中文位置不加链接」原则）。整页级 _apply_config_links 已废弃（其全文词级匹配会
    # 在同词多处时强加链接，违背锚定原则），保留函数定义仅作参考、不再调用。
    # 例外页（artists / voice-actors）：带链接块恒为日文原文，不套中文链接包裹（见上分支）。
    # 站内跨页面跳转（internal-link 且非页内锚点）一律新标签页打开，避免打断阅读。
    # 例外：跳到「当前页」（同名文件，含带 #anchor 的同页锚点）则不新开，原地跳转。
    if _INTLINK_RE is not None:
        def _strip_target(m: "re.Match") -> str:
            # 站内跨页面跳转链接默认同标签（业内）打开；中键/Ctrl+点击才新标签。
            # 兜底：清除任何残留的 target/rel，确保渲染期统一行为。
            tag = m.group(0)
            tag = re.sub(r'\s+target="[^"]*"', "", tag)
            tag = re.sub(r'\s+rel="[^"]*"', "", tag)
            return tag
        html = _INTLINK_RE.sub(_strip_target, html)
    # 末尾读音归一化（zh 仅）：部分页面（数据表/散文）的文本经自定义渲染落地，
    # 不经过节点级 _correct_text，导致旧读音（梅加艾尔/玛雅艾尔）以子串残留。
    # 此处对整段 html 做子串纠正（名字唯一，无误伤风险）。
    if locale == "zh" and _READING_CORR:
        for old, new in _READING_CORR.items():
            if old in html:
                html = html.replace(old, new)
    # 同源表格回填（聚合页）：build 期挖掉的表格，用 provider 页（list-ssr 等）渲染出的
    # 同一张表塞回。译文因此只有子页那一份 —— 改一处，两处同步（2026-11-13）。
    if _EMBED_CLASS in html:
        from . import table_sync

        html = table_sync.inject_embeds(html, slug, locale)
    # 页内目录（仅 official-help 生效）
    html = _inject_toc(html, locale, slug)
    # 剥掉「保留日文」标记：它只是渲染期路标，不进产物
    if _RETAIN_ATTR in html:
        html = html.replace(f' {_RETAIN_ATTR}="1"', "")
    return html


def zh_ratio(slug: str) -> float:
    """本页有效 zh 覆盖率（块级译文覆盖块内 key）。"""
    entries = load_entries(slug)
    keys = _keys_of(entries)
    if not keys:
        return 0.0
    covered: set[str] = set()
    for blk in _blocks_of(entries).values():
        # 含 img 的块渲染期不走块级回退（见 _count_untranslated 注释），不能算覆盖
        if blk.get("zh") and not blk.get("img"):
            covered.update(blk.get("keys", []))
    done = sum(1 for k, e in keys.items() if e.get("zh") or k in covered)
    return done / len(keys)
