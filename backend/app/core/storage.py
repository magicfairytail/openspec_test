"""论文文档与附件安全存储抽象、角色隔离版本化、元数据剥离与双盲流式 ZIP 打包。"""

from __future__ import annotations

import hashlib
import io
import logging
import mimetypes
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterable, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.enums import (
    SINGLE_SLOT_FILE_ROLES,
    FileRole,
)
from app.core.exceptions import BadRequestError, NotFoundError
from app.models.thesis import Thesis, ThesisFile

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".doc", ".docx", ".zip"})
PDF_ONLY_ROLES: frozenset[str] = frozenset(
    {
        FileRole.MAIN_THESIS.value,
        FileRole.PLAGIARISM_REPORT.value,
        FileRole.RECTIFICATION_THESIS.value,
    }
)
ATTACHMENT_ROLES: frozenset[str] = frozenset(
    {
        FileRole.ATTACHMENT.value,
        FileRole.RECTIFICATION_ATTACHMENT.value,
    }
)
ALL_FILE_ROLES: frozenset[str] = PDF_ONLY_ROLES | ATTACHMENT_ROLES
BLIND_MODE_EXCLUDED_ROLES: frozenset[str] = frozenset({FileRole.PLAGIARISM_REPORT.value})
SPOOL_MAX_SIZE_BYTES = 10 * 1024 * 1024

DOCX_SENSITIVE_CORE_FIELDS: frozenset[str] = frozenset(
    {"creator", "lastModifiedBy", "title", "subject", "keywords", "description", "category"}
)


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
    file_role: str | None = None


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


def validate_role_and_extension(file_role: str, ext: str) -> None:
    """按文件角色执行白名单校验：PDF 单槽角色仅允许 .pdf，附件角色允许 .pdf/.doc/.docx/.zip。"""
    if file_role not in ALL_FILE_ROLES:
        raise BadRequestError(f"不支持的文件角色: {file_role}", code=40002)
    if file_role in PDF_ONLY_ROLES and ext != ".pdf":
        raise BadRequestError(
            f"文件角色 {file_role} 仅允许上传 .pdf 文件",
            code=40002,
        )
    if file_role in ATTACHMENT_ROLES and ext not in ALLOWED_EXTENSIONS:
        raise BadRequestError(
            f"附件角色 {file_role} 仅允许上传 .pdf/.doc/.docx/.zip 文件",
            code=40002,
        )


def strip_pdf_metadata(pdf_bytes: bytes) -> bytes:
    """基于 pypdf 清空 PDF 文档属性元数据（Author/Title/Subject/Creator/Producer 等）。"""
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(pdf_bytes))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        # 显式清空全部文档信息字典，避免写入任何作者/标题/创建器等属性
        writer._info = None  # type: ignore[attr-defined]
        try:
            writer.metadata = None  # type: ignore[assignment]
        except Exception:
            pass
        buffer = io.BytesIO()
        writer.write(buffer)
        result = buffer.getvalue()
        if result.startswith(b"%PDF-"):
            return result
        return pdf_bytes
    except Exception as exc:  # 非法/最小化 PDF 兜底不破坏上传流程
        logger.warning("strip_pdf_metadata skipped for unparseable PDF: %s", exc)
        return pdf_bytes


def strip_docx_metadata(docx_bytes: bytes) -> bytes:
    """剥离 .docx 附件 docProps/core.xml 中的 creator/lastModifiedBy/title/subject 等属性。"""
    try:
        src = zipfile.ZipFile(io.BytesIO(docx_bytes), "r")
    except zipfile.BadZipFile:
        return docx_bytes

    with src:
        names = src.namelist()
        core_name = "docProps/core.xml"
        if core_name not in names:
            return docx_bytes
        out_buffer = io.BytesIO()
        with zipfile.ZipFile(out_buffer, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == core_name:
                    try:
                        root = ET.fromstring(data)
                        for elem in root.iter():
                            local = elem.tag.rsplit("}", 1)[-1]
                            if local in DOCX_SENSITIVE_CORE_FIELDS:
                                elem.text = ""
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    except ET.ParseError:
                        pass
                dst.writestr(item, data)
        return out_buffer.getvalue()


def scan_zip_sensitive_names(file_bytes: bytes, keywords: Iterable[str]) -> None:
    """扫描 .zip 压缩包条目文件名，命中敏感身份关键词立即抛 40002 拦截上传。"""
    keyword_list = [kw.strip().lower() for kw in keywords if kw and kw.strip()]
    try:
        zf = zipfile.ZipFile(io.BytesIO(file_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise BadRequestError("上传的 .zip 附件不是合法压缩包", code=40002) from exc
    with zf:
        for name in zf.namelist():
            normalized = name.replace("\\", "/")
            if ".." in normalized.split("/") or normalized.startswith("/"):
                raise BadRequestError("压缩包内存在非法路径穿越条目", code=40002)
            lowered = normalized.lower()
            for keyword in keyword_list:
                if keyword in lowered:
                    raise BadRequestError(
                        "压缩包内条目文件名包含敏感身份信息（学生姓名/学号/导师/学院/校名等），已拒绝上传",
                        code=40002,
                    )


def _anonymous_arcname(anon: str, role: str | None, ext: str, index: int) -> str:
    if role == FileRole.MAIN_THESIS.value:
        return f"{anon}_main.pdf"
    if role == FileRole.RECTIFICATION_THESIS.value:
        return f"{anon}_rectification.pdf"
    if role == FileRole.ATTACHMENT.value:
        return f"{anon}_attachment_{index}{ext}"
    if role == FileRole.RECTIFICATION_ATTACHMENT.value:
        return f"{anon}_rectification_attachment_{index}{ext}"
    return f"{anon}_{index}{ext}"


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

    def save(
        self,
        filename: str,
        content: bytes,
        mime_type: str | None = None,
        *,
        file_role: str | None = None,
        sensitive_keywords: Iterable[str] | None = None,
    ) -> StoredFileMeta:
        safe_name, ext = sanitize_filename(filename)
        if file_role is not None:
            validate_role_and_extension(file_role, ext)

        size = len(content)
        if size == 0:
            raise BadRequestError("上传文件内容不能为空", code=40002)
        if size > self.max_size_bytes:
            max_mb = self.max_size_bytes // (1024 * 1024)
            raise BadRequestError(f"上传文件超过大小上限({max_mb}MB)", code=40002)

        final_content = content
        # .zip 附件条目敏感词扫描
        if ext == ".zip" and sensitive_keywords is not None:
            scan_zip_sensitive_names(final_content, sensitive_keywords)
        # main_thesis PDF 落盘剥离文档属性元数据
        if file_role == FileRole.MAIN_THESIS.value and ext == ".pdf":
            final_content = strip_pdf_metadata(final_content)
        # .docx 附件落盘剥离 OOXML 核心文档属性
        if ext == ".docx":
            final_content = strip_docx_metadata(final_content)

        # 剥离元数据后再次执行体积上限校验
        size = len(final_content)
        if size > self.max_size_bytes:
            max_mb = self.max_size_bytes // (1024 * 1024)
            raise BadRequestError(f"上传文件超过大小上限({max_mb}MB)", code=40002)

        now = datetime.now(timezone.utc)
        object_key = f"{now:%Y/%m}/{uuid.uuid4().hex}{ext}"
        target_path = self._resolve_safe_path(object_key)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(final_content)

        digest = hashlib.sha256(final_content).hexdigest()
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

    def build_thesis_zip_stream(
        self,
        entries: Iterable[ZipEntrySpec],
        *,
        blind_mode: bool = False,
        thesis_code: str | None = None,
    ) -> BinaryIO:
        """使用 SpooledTemporaryFile 流式聚合论文文件。

        blind_mode=True 时：彻底剔除 plagiarism_report 查重报告，所有条目使用不含学校/学院/学生/导师
        信息的匿名编号文件名，并对 main_thesis 再次执行 PDF 元数据剥离防御。
        """
        entry_list = list(entries)
        if blind_mode:
            filtered: list[ZipEntrySpec] = []
            for item in entry_list:
                role = item.file_role
                if role is None:
                    lower_name = item.arcname.lower()
                    if "plagiarism" in lower_name or "查重" in item.arcname:
                        continue
                    if "main" in lower_name or "论文" in item.arcname:
                        role = FileRole.MAIN_THESIS.value
                    elif "rectification" in lower_name or "整改" in item.arcname:
                        role = FileRole.RECTIFICATION_THESIS.value
                if role in BLIND_MODE_EXCLUDED_ROLES:
                    continue
                if role != item.file_role:
                    item = ZipEntrySpec(object_key=item.object_key, arcname=item.arcname, file_role=role)
                filtered.append(item)
            entry_list = filtered
        if not entry_list:
            raise NotFoundError("无可打包下载的文件")

        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_MAX_SIZE_BYTES, mode="w+b")
        used_names: set[str] = set()
        safe_code = "".join(ch for ch in (thesis_code or "ANONYMOUS") if ch.isalnum() or ch in "-_") or "ANONYMOUS"
        role_sequence: dict[str, int] = {}
        with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in entry_list:
                target_path = self._resolve_safe_path(item.object_key)
                if not target_path.is_file():
                    raise NotFoundError(f"打包文件缺失: {item.arcname}")
                if blind_mode:
                    role_sequence[item.file_role or ""] = role_sequence.get(item.file_role or "", 0) + 1
                    idx = role_sequence[item.file_role or ""]
                    ext = Path(item.arcname).suffix.lower() or ".bin"
                    final_arc = _anonymous_arcname(safe_code, item.file_role, ext, idx)
                else:
                    clean_arc, _ = sanitize_filename(Path(item.arcname).name)
                    final_arc = clean_arc
                idx = 1
                base_arc = final_arc
                while final_arc in used_names:
                    stem = Path(base_arc).stem
                    suffix = Path(base_arc).suffix
                    final_arc = f"{stem}_{idx}{suffix}"
                    idx += 1
                used_names.add(final_arc)
                if blind_mode and item.file_role == FileRole.MAIN_THESIS.value and final_arc.endswith(".pdf"):
                    stripped_pdf = strip_pdf_metadata(target_path.read_bytes())
                    zf.writestr(final_arc, stripped_pdf)
                else:
                    zf.write(target_path, arcname=final_arc)

        spool.seek(0)
        return spool


def build_thesis_zip_stream(
    storage: LocalFileStorage,
    entries: Iterable[ZipEntrySpec],
    *,
    blind_mode: bool = False,
    thesis_code: str | None = None,
) -> BinaryIO:
    """模块级便捷封装：委托给 LocalFileStorage.build_thesis_zip_stream。"""
    return storage.build_thesis_zip_stream(entries, blind_mode=blind_mode, thesis_code=thesis_code)


def create_thesis_file_record(
    db: Session,
    *,
    thesis: Thesis,
    file_role: str,
    meta: StoredFileMeta,
    uploaded_by: int,
    mime_type: str | None = None,
) -> ThesisFile:
    """写入 thesis_files 并按角色执行版本化策略。

    - 单槽角色（main_thesis / plagiarism_report / rectification_thesis）：同角色槽位独立递增 version，
      旧版本置 is_current=False 并记录 replaced_by_id，保留历史证据；整改稿绝不失效原主文档。
    - 多文件追加角色（attachment / rectification_attachment）：多份并存均保持 is_current=True 互不覆盖。
    """
    if file_role not in ALL_FILE_ROLES:
        raise BadRequestError(f"不支持的文件角色: {file_role}", code=40002)

    existing = list(
        db.scalars(
            select(ThesisFile).where(
                ThesisFile.thesis_id == thesis.id,
                ThesisFile.file_role == file_role,
            )
        )
    )
    if file_role in SINGLE_SLOT_FILE_ROLES:
        next_version = max((item.version or 0 for item in existing), default=0) + 1
        current_items = [item for item in existing if item.is_current]
    else:
        next_version = 1
        current_items = []

    record = ThesisFile(
        thesis_id=thesis.id,
        file_role=file_role,
        original_name=meta.original_name,
        object_key=meta.object_key,
        mime_type=mime_type or meta.mime_type,
        file_size=meta.file_size,
        sha256=meta.sha256,
        uploaded_by=uploaded_by,
        version=next_version,
        is_current=True,
        replaced_by_id=None,
    )
    db.add(record)
    db.flush()
    if file_role in SINGLE_SLOT_FILE_ROLES:
        for old in current_items:
            old.is_current = False
            old.replaced_by_id = record.id
            db.add(old)
        db.flush()
    return record


# 语义别名，便于跨轨道复用
save_thesis_file_record = create_thesis_file_record


def get_storage() -> StorageBackend:
    settings = get_settings()
    return LocalFileStorage(
        root_dir=settings.storage_root,
        max_size_bytes=settings.max_upload_size_bytes,
    )
