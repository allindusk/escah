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


# 原站每次请求都会变的片段（2026-12-01 实测，连抓两次同页对比得出）：
#   · pcomment 表单的随机 id：`pcmt_3f2a9c1e`（整页出现几十次，每次不同）
#   · 页脚耗时：`HTML convert time: 0.117 sec`
# 只有这两类。其余字节（含 `data-pcrt-key`）逐次稳定。
_NOISE_PCMT = re.compile(rb"pcmt_[0-9a-f]{8}")
_NOISE_CONVERT = re.compile(rb"HTML convert time: [0-9.]+ sec")


def content_key(data: bytes) -> str:
    """抹掉**逐次变化的噪音**后再取 sha256 —— 变更检测专用指纹。

    为什么不直接用原始 sha256：上面那两处噪音每次抓都不同，于是**任何页面每次都被判
    「变了」**。实测 2026-12-01 那轮 69 个候选 100% changed，其中不少页的
    「最終更新日時」根本没动（如 レイドおすすめキャラ 2026-11-20 → 2026-11-20）——
    等于每周白抓 69 页、白提交 69 个文件，`unchanged` 这条捷径从未生效。
    `sha256` 仍然保留（parse 的 `parsed_sha256 == sha256` 靠它判断"要不要重解析"），
    两者用途不同，不要合并。
    """
    if not data:
        return sha256_bytes(data)
    norm = _NOISE_PCMT.sub(b"pcmt_XXXXXXXX", data)
    norm = _NOISE_CONVERT.sub(b"HTML convert time: 0.000 sec", norm)
    return sha256_bytes(norm)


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
