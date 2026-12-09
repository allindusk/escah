"""快照写入与 manifest 维护：sha256 变更检测、断点续抓。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import config


def page_filename(name: str) -> str:
    """页面名 → 安全的快照文件名（URL 编码，规避 Windows 日文文件名与路径长度风险）。

    当编码后超过 180 字符（叠加 data/raw 前缀易超 Windows 默认 MAX_PATH 260）时，
    回退为「sha1 前 16 位 + .html」的短名，保证确定性（同一 name 永远映射到同一文件），
    因此 parse/chara/sitegen/i18n 用同一函数读取不会失配。
    """
    enc = quote(name, safe="") + ".html"
    if len(enc) <= 180:
        return enc
    import hashlib
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:16] + ".html"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# 原站每页都会内嵌、且**每次请求都在变**的区块（2026-12-01 / 2026-12-08 两轮实测）：
#   · pcomment 表单的随机 id：`pcmt_3f2a9c1e`（整页出现几十次，每次不同）
#   · 页脚耗时：`HTML convert time: 0.117 sec`
#   · 在线人数：`<p>現在、<strong>207人</strong>が閲覧中です</p>`
#   · 「更新履歴」区块（相对分组「1時間以内に更新」，每次抓都不同）
#   · 「カウンター」区块（合計/今日/昨日 访问计数）
#   · AdSense 广告块（每次随机插到不同 h2 之前，连带挪动 `<br>`）
#   · 「New!」徽标（`#new` 插件按天数显隐，会自己过期）
# 只抹前两类是不够的（2026-12-08 那轮 77 个候选仍然 100% 判「变了」）：广告块挪位、
# 履歴区块换行，字节层面永远不等。因此这里改成**按要素取指纹**——正文文本 + 链接地址
# + 图片地址，见 `content_key`。raw 仍按原样入库，指纹只用于判"要不要落快照"。
_NOISE_PCMT = re.compile(rb"pcmt_[0-9a-f]{8}")
_NOISE_CONVERT = re.compile(rb"HTML convert time: [0-9.]+ sec")
_WS = re.compile(r"\s+")


def _strip_volatile(soup) -> None:
    """就地删掉与正文无关、且会逐次变化 / 自行过期的节点（内容指纹专用）。"""
    from bs4 import Comment

    for tag in soup.find_all(["script", "style", "noscript"]):
        tag.decompose()
    for node in soup.find_all(string=lambda s: isinstance(s, Comment)):
        node.extract()
    # 「New!」徽标：`#new` 插件按"最近 N 天"显隐，会自己消失 → 不是正文改动
    for span in soup.select("span.new1, span.new5, span.__plugin_new"):
        span.decompose()
    for p in soup.find_all("p"):
        if "人が閲覧中です" in p.get_text():
            p.decompose()
    # 「更新履歴」「カウンター」两节：从自己的 h2 一直删到下一个 h2 之前
    # （`カウンター` 往往在文末，删到末尾也没关系——页脚各页一致）
    for h2 in soup.find_all("h2"):
        title = h2.get_text(" ", strip=True)
        if not (title.startswith("更新履歴") or title.startswith("カウンター")):
            continue
        node = h2
        while True:
            nxt = node.next_sibling
            if nxt is None or getattr(nxt, "name", None) == "h2":
                break
            nxt.extract()
        h2.decompose()


def content_key(data: bytes) -> str:
    """抹掉**逐次变化的噪音**后取指纹 —— 变更检测专用（不是 raw 的 sha256）。

    为什么不直接用原始 sha256：原站每页都内嵌在线人数 / 更新履歴 / カウンター / 广告，
    这些都逐次变化，于是**任何页面每次都被判「变了」**（2026-12-08 实测：77 个候选
    77 个 changed，其中 73 页的「最終更新日時」一字未动）。等于每周白提交几十个文件，
    `unchanged` 这条捷径从未生效。
    所以指纹只取**正文要素**：`div#body` 的可见文本 + 全部链接 href + 全部图片 src。
    广告挪位、`<br>` 漂移、属性洗牌都不影响；正文改一个字、换一张图就变。
    `sha256` 仍然保留（parse 的 `parsed_sha256 == sha256` 靠它判断"要不要重解析"），
    两者用途不同，不要合并。
    """
    if not data:
        return sha256_bytes(data)
    norm = _NOISE_PCMT.sub(b"pcmt_X", data)
    norm = _NOISE_CONVERT.sub(b"HTML convert time: 0 sec", norm)
    try:
        from bs4 import BeautifulSoup
    except ImportError:      # 理论不会发生（requirements 里有 beautifulsoup4）
        return sha256_bytes(norm)
    try:
        soup = BeautifulSoup(norm, "lxml")
    except Exception:        # noqa: BLE001 没有 lxml 时退回纯 Python 解析器
        soup = BeautifulSoup(norm, "html.parser")
    _strip_volatile(soup)
    body = soup.find("div", id="body") or soup
    lines = [
        line for line in (
            _WS.sub(" ", raw_line).strip()
            for raw_line in body.get_text("\n").splitlines()
        ) if line
    ]
    refs = [a.get("href") or "" for a in body.find_all("a")]
    refs += [img.get("src") or "" for img in body.find_all("img")]
    return sha256_bytes(("\n".join(lines) + "\n#REFS#\n" + "\n".join(refs)).encode("utf-8"))


def save_snapshot(name: str, content: bytes) -> Path:
    config.RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = config.RAW_DIR / page_filename(name)
    path.write_bytes(content)
    return path


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Manifest:
    """data/manifest.json：记录每页 URL、抓取时间、sha256、Last-Modified、状态。"""

    def __init__(self) -> None:
        self.path = config.MANIFEST_FILE
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.data = {"pages": {}, "assets": {}, "last_update_run": None}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def page(self, name: str) -> dict | None:
        return self.data["pages"].get(name)

    def record_page(
        self,
        name: str,
        url: str,
        content: bytes,
        status: str = "ok",
        error: str | None = None,
        http_last_modified: str | None = None,
        wiki_last_modified: str | None = None,
    ) -> dict:
        entry = {
            "name": name,
            "url": url,
            "file": f"raw/{page_filename(name)}",
            "sha256": sha256_bytes(content),
            "content_key": content_key(content),
            "http_last_modified": http_last_modified,
            "wiki_last_modified": wiki_last_modified,
            "fetched_at": utcnow_iso(),
            "checked_at": utcnow_iso(),
            "status": status,
        }
        if error:
            entry["error"] = error
        self.data["pages"][name] = entry
        return entry

    def record_asset(self, url: str, digest: str, filename: str) -> None:
        self.data["assets"][url] = {
            "sha256": digest,
            "file": f"assets/img/{filename}",
            "fetched_at": utcnow_iso(),
        }
