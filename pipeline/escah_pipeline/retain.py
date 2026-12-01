"""角色档案表「值保留日文原名」的唯一规则源。

**只在这里改名单**。四个使用方都必须调用本模块，不得各自维护字符串表：

  1. `chara.py`        —— 抽取浮窗 JSON 时决定「值格是否写 zh」
  2. `i18n.char_fill_all` —— 回填浮窗 JSON 时决定「值格是否允许有 zh」（并清理历史脏值）
  3. `i18n.render_locale` —— 渲染中文详情页时，这些行的值格**直接不译**（回退日文）
  4. 前端 `CharHoverModal.vue` —— 名单经 `site-terms.json` 的 `retain_ja_rows` 下发

规则边界（历史踩坑，务必保持）：
  - **只约束「值」，不约束「标签」**。标签格永远按词表翻译（CV→声优、イラスト→插画），
    绝不因为「这一行保留日文」就把标签也冻成日文。上一版把两者混在一个 if 里，
    结果上一格的中文（特殊属性=情人节）串到了 CV 标签上。
  - `名前` **不在**名单里：它是发行名，站点有官方译名（name_zh）且与页面标题同源，
    浮窗/详情页照译；真正的固有名词是它的「本名」。
  - 名单匹配必须归一化（全角→半角、去空白、去尾部冒号、允许「CV（声優）」这类括注），
    否则 `ＣＶ`、`イラスト `、`本名：` 这类写法会静默漏判，中文就漏到本该保留日文的位置。

与 `glossary/retain_ja.yaml` 的分工：那是**文本级**保留（人名/同形词，见
`i18n._is_retained`，由 retain-scan 自动生成）；本模块是**行级**保留（档案表字段约定）。
两者互不覆盖：行级名单命中时连词表译文也不采用。
"""
from __future__ import annotations

import re
import unicodedata

# 值保留日文的行标签（日文原文写法，匹配前会归一化）
RETAIN_VALUE_LABELS: tuple[str, ...] = (
    "本名",
    "CV",
    "イラスト",
    "イラストレーター",
    "声優",
    "原画",
)

_SPACES = re.compile(r"[\s\u3000]+")
# 长词优先：イラストレーター 必须排在 イラスト 前面，否则会被前缀规则吞掉
_LABEL_RE = re.compile(
    r"^(?:" + "|".join(sorted((re.escape(x) for x in RETAIN_VALUE_LABELS), key=len, reverse=True)) + r")(?:\([^()]*\))?$",
    re.IGNORECASE,  # 仅影响 ASCII（cv / CV），日文标签不受影响
)


def normalize_label(text: str) -> str:
    """标签归一化：NFKC（全角→半角）+ 去空白 + 去尾部冒号。仅用于比对，不用于显示。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).strip()
    s = _SPACES.sub("", s)
    return s.rstrip(":")


def is_retain_label(label: str) -> bool:
    """该行标签的值是否保留日文原名。

    接受 `CV` / `ＣＶ` / `cv ` / `本名：` / `CV（声優）` 等写法；
    不接受带其他后缀的标签（如 `CV数`），避免把普通字段误判成固有名词。
    """
    s = normalize_label(label)
    if not s:
        return False
    return bool(_LABEL_RE.match(s))
