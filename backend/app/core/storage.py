"""论文文档与附件安全存储抽象及本地文件系统实现。"""

from __future__ import annotations

import hashlib
import io
import mimetypes
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterable, Protocol

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, NotFoundError

ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".doc", ".docx", ".zip"})


@dataclass(frozen=True)
class StoredFileMeta:
    object_key: str
    original_name: str
    mime_type: str
    file_size: int
    sha256: str


@dataclass(frozen=True)
class ZipEntrySpec:
    object_key: str
    arcname: str


class StorageBackend(Protocol):
    def save(self, filename: str, content: bytes, mime_type: str | None = None) -> StoredFileMeta:
        ...

    def open_stream(self, object_key: str) -> BinaryIO:
        ...

    def delete(self, object_key: str) -> None:
        ...

    def build_zip_stream(self, entries: Iterable[ZipEntrySpec]) -> io.BytesIO:
        ...


def sanitize_filename(filename: str) -> tuple[str, str]:
    """校验文件名不含路径穿越且扩展名处于白名单内，返回 (安全原始名, 小写扩展名)。"""
    if not filename or not filename.strip():
        raise BadRequestError("文件名不能为空", code=40002)
    raw = filename.strip()
    if ".." in raw or "/" in raw or "\\" in raw or "\x00" in raw:
        raise BadRequestError("非法文件名：禁止包含路径穿越或目录分隔符", code=40002)

    ext = Path(raw).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise BadRequestError(
            f"不支持的文件类型({ext or '无扩展名'})，仅允许：{', '.join(sorted(ALLOWED_EXTENSIONS))}",
            code=40002,
        )
    return raw, ext


class LocalFileStorage:
    """本地磁盘安全存储实现（路径隔离于 STORAGE_ROOT 内部）。"""

    def __init__(self, root_dir: str | Path, max_size_bytes: int) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.max_size_bytes = max_size_bytes
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, object_key: str) -> Path:
        if not object_key or ".." in object_key or object_key.startswith(("/", "\\")) or "\x00" in object_key:
            raise BadRequestError("非法的存储对象键", code=40002)
        target = (self.root_dir / object_key).resolve()
        try:
            target.relative_to(self.root_dir)
        except ValueError as exc:
            raise BadRequestError("非法的存储路径访问", code=40002) from exc
        return target

    def save(self, filename: str, content: bytes, mime_type: str | None = None) -> StoredFileMeta:
        safe_name, ext = sanitize_filename(filename)
        size = len(content)
        if size == 0:
            raise BadRequestError("上传文件内容不能为空", code=40002)
        if size > self.max_size_bytes:
            max_mb = self.max_size_bytes // (1024 * 1024)
            raise BadRequestError(f"上传文件超过大小上限({max_mb}MB)", code=40002)

        now = datetime.now(timezone.utc)
        object_key = f"{now:%Y/%m}/{uuid.uuid4().hex}{ext}"
        target_path = self._resolve_safe_path(object_key)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(content)

        digest = hashlib.sha256(content).hexdigest()
        resolved_mime = mime_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        return StoredFileMeta(
            object_key=object_key,
            original_name=safe_name,
            mime_type=resolved_mime,
            file_size=size,
            sha256=digest,
        )

    def open_stream(self, object_key: str) -> BinaryIO:
        target_path = self._resolve_safe_path(object_key)
        if not target_path.is_file():
            raise NotFoundError("请求的文件不存在")
        return target_path.open("rb")

    def delete(self, object_key: str) -> None:
        target_path = self._resolve_safe_path(object_key)
        if target_path.is_file():
            target_path.unlink()

    def build_zip_stream(self, entries: Iterable[ZipEntrySpec]) -> io.BytesIO:
        """按单篇论文聚合主文档与附件为内存 ZIP 流，无临时磁盘文件残留。"""
        entry_list = list(entries)
        if not entry_list:
            raise NotFoundError("无可打包下载的文件")

        buffer = io.BytesIO()
        used_names: set[str] = set()
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in entry_list:
                target_path = self._resolve_safe_path(item.object_key)
                if not target_path.is_file():
                    raise NotFoundError(f"打包文件缺失: {item.arcname}")
                clean_arc, _ = sanitize_filename(Path(item.arcname).name)
                final_arc = clean_arc
                idx = 1
                while final_arc in used_names:
                    stem = Path(clean_arc).stem
                    suffix = Path(clean_arc).suffix
                    final_arc = f"{stem}_{idx}{suffix}"
                    idx += 1
                used_names.add(final_arc)
                zf.writestr(final_arc, target_path.read_bytes())

        buffer.seek(0)
        return buffer


def get_storage() -> StorageBackend:
    settings = get_settings()
    return LocalFileStorage(
        root_dir=settings.storage_root,
        max_size_bytes=settings.max_upload_size_bytes,
    )
