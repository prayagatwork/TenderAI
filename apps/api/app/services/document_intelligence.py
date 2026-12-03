from __future__ import annotations

import csv
import hashlib
import io
import math
import mimetypes
import posixpath
import re
import stat
import time
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import unescape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Callable, Iterable, Sequence
from urllib.parse import quote
from xml.etree import ElementTree


PDF_MIME_TYPES = {"application/pdf"}
DOCX_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
XLSX_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
CSV_MIME_TYPES = {"text/csv", "application/csv", "application/vnd.ms-excel"}
HTML_MIME_TYPES = {"text/html", "application/xhtml+xml"}
ZIP_MIME_TYPES = {"application/zip", "application/x-zip-compressed"}
DOCUMENT_INTELLIGENCE_ENGINE_VERSION = "1.0.0"


class DocumentIntelligenceError(ValueError):
    """Base error for documents that cannot be processed safely or reliably."""


class UnsupportedDocumentType(DocumentIntelligenceError):
    """Raised when a payload is not one of the supported document formats."""


class DocumentLimitExceeded(DocumentIntelligenceError):
    """Raised before a configured resource limit can be exceeded."""


class UnsafeArchiveError(DocumentIntelligenceError):
    """Raised for encrypted, ambiguous, traversing, or bomb-like ZIP content."""


class MalformedDocumentError(DocumentIntelligenceError):
    """Raised when a supported document is structurally invalid."""


@dataclass(frozen=True)
class IntelligenceLimits:
    """Resource limits that should be set per tenant and enforced before parsing."""

    max_input_bytes: int = 50 * 1024 * 1024
    max_member_bytes: int = 32 * 1024 * 1024
    max_total_uncompressed_bytes: int = 128 * 1024 * 1024
    max_archive_entries: int = 1_000
    max_archive_depth: int = 2
    max_documents: int = 250
    max_compression_ratio: float = 200.0
    max_pages: int = 1_000
    max_text_characters: int = 8_000_000
    max_table_rows: int = 20_000
    max_table_columns: int = 256
    max_cell_characters: int = 10_000
    min_pdf_text_characters: int = 24
    ocr_dpi: int = 200
    ocr_timeout_seconds: int = 30
    max_clauses: int = 1_000

    def __post_init__(self) -> None:
        integer_limits = (
            self.max_input_bytes,
            self.max_member_bytes,
            self.max_total_uncompressed_bytes,
            self.max_archive_entries,
            self.max_documents,
            self.max_pages,
            self.max_text_characters,
            self.max_table_rows,
            self.max_table_columns,
            self.max_cell_characters,
            self.ocr_dpi,
            self.ocr_timeout_seconds,
            self.max_clauses,
        )
        if any(value <= 0 for value in integer_limits):
            raise ValueError("All document-intelligence limits must be positive.")
        if self.max_archive_depth < 0:
            raise ValueError("max_archive_depth cannot be negative.")
        if not math.isfinite(self.max_compression_ratio) or self.max_compression_ratio < 1:
            raise ValueError("max_compression_ratio must be finite and at least 1.")


@dataclass(frozen=True)
class Citation:
    source_document: str
    page_number: int | None = None
    sheet_name: str = ""
    row_start: int | None = None
    row_end: int | None = None
    table_index: int | None = None
    paragraph_index: int | None = None
    extraction_method: str = ""
    approximate_page: bool = False

    @property
    def reference(self) -> str:
        fragments: list[str] = []
        if self.page_number is not None:
            key = "page~" if self.approximate_page else "page"
            fragments.append(f"{key}={self.page_number}")
        if self.sheet_name:
            fragments.append(f"sheet={quote(self.sheet_name, safe='')}")
        if self.table_index is not None:
            fragments.append(f"table={self.table_index}")
        if self.row_start is not None:
            row_value = str(self.row_start)
            if self.row_end is not None and self.row_end != self.row_start:
                row_value = f"{row_value}-{self.row_end}"
            fragments.append(f"row={row_value}")
        if self.paragraph_index is not None:
            fragments.append(f"paragraph={self.paragraph_index}")
        return self.source_document + ("#" + "&".join(fragments) if fragments else "")


@dataclass(frozen=True)
class TextBlock:
    text: str
    citation: Citation
    kind: str = "paragraph"
    confidence: float = 1.0


@dataclass(frozen=True)
class ExtractedTable:
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    citation: Citation


@dataclass(frozen=True)
class ExtractedArtifact:
    source_document: str
    detected_format: str
    media_type: str
    sha256: str
    blocks: tuple[TextBlock, ...]
    tables: tuple[ExtractedTable, ...]
    warnings: tuple[str, ...] = ()
    ocr_used: bool = False


@dataclass(frozen=True)
class MoneyThreshold:
    amount_inr: int
    comparator: str
    raw_text: str
    start: int
    end: int
    currency: str = "INR"


@dataclass(frozen=True)
class PeriodConstraint:
    kind: str
    raw_text: str
    start: int
    end: int
    count: int | None = None
    unit: str = ""
    fiscal_years: tuple[tuple[int, int], ...] = ()
    start_date: str = ""
    end_date: str = ""


@dataclass(frozen=True)
class CitedClause:
    clause_id: str
    requirement_type: str
    label: str
    canonical_document: str
    source_text: str
    citation: Citation
    severity: str
    modality: str
    confidence: float
    thresholds: tuple[MoneyThreshold, ...] = ()
    periods: tuple[PeriodConstraint, ...] = ()
    evidence_needed: tuple[str, ...] = ()
    requires_human_review: bool = False


@dataclass(frozen=True)
class DocumentIntelligenceResult:
    artifacts: tuple[ExtractedArtifact, ...]
    clauses: tuple[CitedClause, ...]
    warnings: tuple[str, ...]
    elapsed_ms: int
    engine_version: str = DOCUMENT_INTELLIGENCE_ENGINE_VERSION

    @property
    def blocks(self) -> tuple[TextBlock, ...]:
        return tuple(block for artifact in self.artifacts for block in artifact.blocks)

    @property
    def tables(self) -> tuple[ExtractedTable, ...]:
        return tuple(table for artifact in self.artifacts for table in artifact.tables)


PdfOcrEngine = Callable[[bytes, int], str]


@dataclass
class _ArchiveBudget:
    entries: int = 0
    uncompressed_bytes: int = 0
    documents: int = 0


@dataclass
class _ExtractionContext:
    limits: IntelligenceLimits
    budget: _ArchiveBudget = field(default_factory=_ArchiveBudget)
    text_characters: int = 0
    warnings: list[str] = field(default_factory=list)

    def bounded_text(self, value: str, *, source: str) -> str:
        value = _clean_text(value)
        if not value:
            return ""
        remaining = self.limits.max_text_characters - self.text_characters
        if remaining <= 0:
            raise DocumentLimitExceeded(
                f"Extracted text exceeded {self.limits.max_text_characters} characters."
            )
        if len(value) > remaining:
            value = value[:remaining].rstrip()
            self.warnings.append(f"Text from {source} was truncated at the extraction character limit.")
        self.text_characters += len(value)
        return value

    def register_document(self) -> None:
        self.budget.documents += 1
        if self.budget.documents > self.limits.max_documents:
            raise DocumentLimitExceeded(
                f"Document bundle contains more than {self.limits.max_documents} supported documents."
            )


def _clean_text(value: str) -> str:
    value = unescape(value or "").replace("\x00", " ").replace("\xa0", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _clean_cell(value: object, limit: int) -> str:
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip()
    return cleaned[:limit]


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _safe_xml(content: bytes, source: str) -> ElementTree.Element:
    prefix = content[:4096].upper()
    if b"<!DOCTYPE" in prefix or b"<!ENTITY" in prefix:
        raise MalformedDocumentError(f"DTD/entity declarations are not allowed in {source}.")
    try:
        return ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise MalformedDocumentError(f"Malformed XML in {source}: {exc}.") from exc


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attribute_by_local_name(element: ElementTree.Element, name: str) -> str:
    for key, value in element.attrib.items():
        if _local_name(key) == name:
            return value
    return ""


def _safe_member_name(name: str) -> str:
    if not name or "\x00" in name or len(name) > 512:
        raise UnsafeArchiveError("ZIP member has an invalid or overlong name.")
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise UnsafeArchiveError(f"Unsafe ZIP member path: {name!r}.")
    if re.match(r"^[A-Za-z]:", normalized):
        raise UnsafeArchiveError(f"Drive-qualified ZIP member path is not allowed: {name!r}.")
    return path.as_posix()


def _validated_zip_infos(
    archive: zipfile.ZipFile,
    context: _ExtractionContext,
    *,
    container_name: str,
) -> dict[str, zipfile.ZipInfo]:
    infos: dict[str, zipfile.ZipInfo] = {}
    folded_names: set[str] = set()
    for info in archive.infolist():
        if info.is_dir():
            continue
        safe_name = _safe_member_name(info.filename)
        folded = safe_name.casefold()
        if folded in folded_names:
            raise UnsafeArchiveError(f"Duplicate ZIP member name in {container_name}: {safe_name}.")
        folded_names.add(folded)
        if info.flag_bits & 0x1:
            raise UnsafeArchiveError(f"Encrypted ZIP member is not supported: {safe_name}.")
        unix_mode = info.external_attr >> 16
        if unix_mode and stat.S_ISLNK(unix_mode):
            raise UnsafeArchiveError(f"Symbolic links are not allowed in ZIP files: {safe_name}.")
        if info.file_size < 0 or info.compress_size < 0:
            raise UnsafeArchiveError(f"Invalid ZIP size metadata for {safe_name}.")
        if info.file_size > context.limits.max_member_bytes:
            raise DocumentLimitExceeded(
                f"ZIP member {safe_name} exceeds {context.limits.max_member_bytes} bytes."
            )
        ratio = info.file_size / max(info.compress_size, 1)
        # Small XML files often compress exceptionally well. The byte budgets already
        # bound them, so ratio rejection is reserved for members large enough to matter.
        if info.file_size >= 1024 * 1024 and ratio > context.limits.max_compression_ratio:
            raise UnsafeArchiveError(
                f"ZIP member {safe_name} has suspicious compression ratio {ratio:.1f}:1."
            )
        context.budget.entries += 1
        context.budget.uncompressed_bytes += info.file_size
        if context.budget.entries > context.limits.max_archive_entries:
            raise DocumentLimitExceeded(
                f"ZIP containers exceed {context.limits.max_archive_entries} entries."
            )
        if context.budget.uncompressed_bytes > context.limits.max_total_uncompressed_bytes:
            raise DocumentLimitExceeded(
                "ZIP containers exceed the configured total uncompressed byte limit."
            )
        infos[safe_name] = info
    return infos


def _read_zip_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    limits: IntelligenceLimits,
) -> bytes:
    try:
        with archive.open(info, "r") as member:
            content = member.read(limits.max_member_bytes + 1)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
        raise MalformedDocumentError(f"Could not safely read ZIP member {info.filename}: {exc}.") from exc
    if len(content) > limits.max_member_bytes:
        raise DocumentLimitExceeded(f"ZIP member {info.filename} exceeded its read limit.")
    if len(content) != info.file_size:
        raise UnsafeArchiveError(f"ZIP member size mismatch for {info.filename}.")
    return content


def _open_validated_zip(
    content: bytes,
    context: _ExtractionContext,
    *,
    container_name: str,
) -> tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
        infos = _validated_zip_infos(archive, context, container_name=container_name)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise MalformedDocumentError(f"Invalid ZIP container {container_name}: {exc}.") from exc
    return archive, infos


def detect_document_format(filename: str, content: bytes, media_type: str = "") -> str:
    """Detect the format from bytes first, using metadata only as a safe fallback."""

    media = (media_type or "").split(";", 1)[0].strip().lower()
    lower_name = (filename or "").lower()
    prefix = content[:1024].lstrip()
    if content.startswith(b"%PDF-"):
        return "pdf"
    if content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = {name.replace("\\", "/").lower() for name in archive.namelist()}
        except zipfile.BadZipFile:
            raise MalformedDocumentError(f"{filename} has a ZIP signature but is not a valid ZIP file.")
        if "word/document.xml" in names:
            return "docx"
        if "xl/workbook.xml" in names:
            return "xlsx"
        return "zip"
    lower_prefix = prefix.lower()
    if (
        media in HTML_MIME_TYPES
        or lower_name.endswith((".html", ".htm"))
        or lower_prefix.startswith((b"<!doctype html", b"<html", b"<table"))
    ):
        return "html"
    if media in CSV_MIME_TYPES or lower_name.endswith((".csv", ".tsv")):
        return "csv"
    if media.startswith("text/") or lower_name.endswith((".txt", ".md")):
        return "text"
    if media in PDF_MIME_TYPES or lower_name.endswith(".pdf"):
        raise MalformedDocumentError(f"{filename} is labelled as PDF but has no PDF signature.")
    if media in DOCX_MIME_TYPES or lower_name.endswith(".docx"):
        raise MalformedDocumentError(f"{filename} is labelled as DOCX but is not an OOXML document.")
    if media in XLSX_MIME_TYPES or lower_name.endswith(".xlsx"):
        raise MalformedDocumentError(f"{filename} is labelled as XLSX but is not an OOXML document.")
    if media in ZIP_MIME_TYPES or lower_name.endswith(".zip"):
        raise MalformedDocumentError(f"{filename} is labelled as ZIP but has no ZIP signature.")
    raise UnsupportedDocumentType(f"Unsupported document format for {filename!r}.")


def _expected_format(filename: str, media_type: str) -> str:
    lower = filename.lower()
    media = (media_type or "").split(";", 1)[0].strip().lower()
    if lower.endswith(".pdf") or media in PDF_MIME_TYPES:
        return "pdf"
    if lower.endswith(".docx") or media in DOCX_MIME_TYPES:
        return "docx"
    if lower.endswith(".xlsx") or media in XLSX_MIME_TYPES:
        return "xlsx"
    if lower.endswith(".zip") or media in ZIP_MIME_TYPES:
        return "zip"
    if lower.endswith((".csv", ".tsv")) or media in CSV_MIME_TYPES:
        return "csv"
    if lower.endswith((".html", ".htm")) or media in HTML_MIME_TYPES:
        return "html"
    if lower.endswith((".txt", ".md")) or media.startswith("text/"):
        return "text"
    return ""


def _media_type_for_format(document_format: str, filename: str = "") -> str:
    mapping = {
        "pdf": "application/pdf",
        "docx": next(iter(DOCX_MIME_TYPES)),
        "xlsx": next(iter(XLSX_MIME_TYPES)),
        "csv": "text/csv",
        "html": "text/html",
        "text": "text/plain",
        "zip": "application/zip",
    }
    return mapping.get(document_format, mimetypes.guess_type(filename)[0] or "application/octet-stream")


def _artifact(
    source_document: str,
    document_format: str,
    content: bytes,
    blocks: Sequence[TextBlock],
    tables: Sequence[ExtractedTable],
    *,
    warnings: Sequence[str] = (),
    ocr_used: bool = False,
) -> ExtractedArtifact:
    return ExtractedArtifact(
        source_document=source_document,
        detected_format=document_format,
        media_type=_media_type_for_format(document_format, source_document),
        sha256=hashlib.sha256(content).hexdigest(),
        blocks=tuple(blocks),
        tables=tuple(tables),
        warnings=tuple(dict.fromkeys(warnings)),
        ocr_used=ocr_used,
    )


def _custom_ocr(
    engine: PdfOcrEngine,
    content: bytes,
    page_number: int,
) -> tuple[str, str, bool, str]:
    try:
        text = engine(content, page_number)
    except Exception as exc:  # OCR is deliberately isolated from deterministic extraction.
        return "", "custom_ocr", True, f"Custom OCR failed on page {page_number}: {exc}."
    return str(text or ""), "custom_ocr", True, ""


def _default_pdf_ocr(
    content: bytes,
    page_number: int,
    limits: IntelligenceLimits,
) -> tuple[str, str, bool, str]:
    try:
        import pytesseract  # type: ignore
    except ImportError:
        return "", "ocr", False, ""

    image = None
    renderer = ""
    try:
        try:
            import pypdfium2 as pdfium  # type: ignore

            pdf = pdfium.PdfDocument(content)
            page = pdf[page_number - 1]
            image = page.render(scale=limits.ocr_dpi / 72).to_pil()
            renderer = "pypdfium2+tesseract"
        except ImportError:
            try:
                from pdf2image import convert_from_bytes  # type: ignore

                images = convert_from_bytes(
                    content,
                    dpi=limits.ocr_dpi,
                    first_page=page_number,
                    last_page=page_number,
                    fmt="png",
                    single_file=True,
                )
                image = images[0] if images else None
                renderer = "pdf2image+tesseract"
            except ImportError:
                try:
                    import fitz  # type: ignore
                    from PIL import Image  # type: ignore

                    document = fitz.open(stream=content, filetype="pdf")
                    page = document.load_page(page_number - 1)
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(limits.ocr_dpi / 72, limits.ocr_dpi / 72))
                    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                    renderer = "pymupdf+tesseract"
                except ImportError:
                    return "", "ocr", False, ""
        if image is None:
            return "", renderer or "ocr", True, f"OCR renderer returned no image for page {page_number}."
        text = pytesseract.image_to_string(image, timeout=limits.ocr_timeout_seconds)
        return str(text or ""), renderer, True, ""
    except Exception as exc:
        return "", renderer or "tesseract", True, f"OCR failed on page {page_number}: {exc}."
    finally:
        close = getattr(image, "close", None)
        if callable(close):
            close()


def _extract_pdf_tables(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
) -> tuple[list[ExtractedTable], list[TextBlock], str]:
    try:
        import pdfplumber  # type: ignore
    except ImportError:
        return [], [], "PDF table extraction requires the optional pdfplumber package."

    tables: list[ExtractedTable] = []
    blocks: list[TextBlock] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as document:
            for page_number, page in enumerate(document.pages, start=1):
                if page_number > context.limits.max_pages:
                    break
                for table_index, raw_table in enumerate(page.extract_tables() or [], start=1):
                    if not raw_table:
                        continue
                    normalized_rows: list[tuple[str, ...]] = []
                    for raw_row in raw_table[: context.limits.max_table_rows + 1]:
                        values = tuple(
                            _clean_cell(cell, context.limits.max_cell_characters)
                            for cell in (raw_row or [])[: context.limits.max_table_columns]
                        )
                        if any(values):
                            normalized_rows.append(values)
                    if not normalized_rows:
                        continue
                    headers = normalized_rows[0]
                    rows = normalized_rows[1:]
                    citation = Citation(
                        source_document,
                        page_number=page_number,
                        table_index=table_index,
                        extraction_method="pdfplumber",
                    )
                    tables.append(
                        ExtractedTable(
                            title=f"Page {page_number} table {table_index}",
                            headers=headers,
                            rows=tuple(rows),
                            citation=citation,
                        )
                    )
                    header_text = context.bounded_text(
                        " | ".join(value for value in headers if value),
                        source=source_document,
                    )
                    if header_text:
                        blocks.append(
                            TextBlock(
                                header_text,
                                Citation(
                                    source_document,
                                    page_number=page_number,
                                    table_index=table_index,
                                    row_start=1,
                                    row_end=1,
                                    extraction_method="pdfplumber",
                                ),
                                kind="table_header",
                                confidence=0.97,
                            )
                        )
                    for row_number, row in enumerate(rows, start=2):
                        text = _row_text(headers, row)
                        text = context.bounded_text(text, source=source_document)
                        if text:
                            blocks.append(
                                TextBlock(
                                    text,
                                    Citation(
                                        source_document,
                                        page_number=page_number,
                                        table_index=table_index,
                                        row_start=row_number,
                                        row_end=row_number,
                                        extraction_method="pdfplumber",
                                    ),
                                    kind="table_row",
                                    confidence=0.97,
                                )
                            )
    except Exception as exc:
        return tables, blocks, f"PDF table extraction was incomplete: {exc}."
    return tables, blocks, ""


def _extract_pdf(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
    ocr_engine: PdfOcrEngine | None,
) -> ExtractedArtifact:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise DocumentIntelligenceError("PDF extraction requires pypdf.") from exc

    try:
        reader = PdfReader(io.BytesIO(content), strict=True)
        if reader.is_encrypted:
            try:
                unlocked = reader.decrypt("")
            except Exception:
                unlocked = 0
            if not unlocked:
                raise MalformedDocumentError(f"Encrypted PDF cannot be processed: {source_document}.")
        page_count = len(reader.pages)
    except DocumentIntelligenceError:
        raise
    except Exception as exc:
        raise MalformedDocumentError(f"Invalid PDF {source_document}: {exc}.") from exc

    if page_count > context.limits.max_pages:
        raise DocumentLimitExceeded(
            f"PDF {source_document} contains {page_count} pages; maximum is {context.limits.max_pages}."
        )

    blocks: list[TextBlock] = []
    warnings: list[str] = []
    ocr_used = False
    ocr_unavailable_reported = False
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            raw_text = page.extract_text() or ""
        except Exception as exc:
            raw_text = ""
            warnings.append(f"PDF text extraction failed on page {page_number}: {exc}.")
        text = _clean_text(raw_text)
        method = "pypdf"
        confidence = 0.99
        if len(re.sub(r"\s+", "", text)) < context.limits.min_pdf_text_characters:
            if ocr_engine is not None:
                ocr_text, method, available, error = _custom_ocr(ocr_engine, content, page_number)
            else:
                ocr_text, method, available, error = _default_pdf_ocr(content, page_number, context.limits)
            if error:
                warnings.append(error)
            cleaned_ocr = _clean_text(ocr_text)
            if cleaned_ocr:
                text = cleaned_ocr
                confidence = 0.78
                ocr_used = True
            elif not available and not ocr_unavailable_reported:
                warnings.append(
                    "OCR fallback was needed but is unavailable; install pytesseract plus pypdfium2 "
                    "and the Tesseract binary."
                )
                ocr_unavailable_reported = True
        text = context.bounded_text(text, source=f"{source_document} page {page_number}") if text else ""
        if text:
            blocks.append(
                TextBlock(
                    text=text,
                    citation=Citation(
                        source_document,
                        page_number=page_number,
                        extraction_method=method,
                    ),
                    kind="page",
                    confidence=confidence,
                )
            )
        else:
            warnings.append(f"No text could be extracted from page {page_number}.")

    tables, table_blocks, table_warning = _extract_pdf_tables(source_document, content, context)
    if table_warning:
        warnings.append(table_warning)
    blocks.extend(table_blocks)
    return _artifact(
        source_document,
        "pdf",
        content,
        blocks,
        tables,
        warnings=warnings,
        ocr_used=ocr_used,
    )


def _paragraph_segments(
    paragraph: ElementTree.Element,
    current_page: int,
) -> tuple[list[tuple[str, int]], int]:
    segments: list[tuple[str, int]] = []
    parts: list[str] = []
    for element in paragraph.iter():
        name = _local_name(element.tag)
        if name == "t":
            parts.append(element.text or "")
        elif name == "tab":
            parts.append("\t")
        elif name == "br":
            break_type = _attribute_by_local_name(element, "type")
            if break_type == "page":
                value = _clean_text("".join(parts))
                if value:
                    segments.append((value, current_page))
                parts = []
                current_page += 1
            else:
                parts.append("\n")
    value = _clean_text("".join(parts))
    if value:
        segments.append((value, current_page))
    return segments, current_page


def _docx_cell_text(cell: ElementTree.Element) -> str:
    paragraphs: list[str] = []
    for paragraph in cell.iter():
        if _local_name(paragraph.tag) != "p":
            continue
        text = "".join(
            element.text or "" for element in paragraph.iter() if _local_name(element.tag) == "t"
        )
        text = _clean_text(text)
        if text:
            paragraphs.append(text)
    return " ".join(paragraphs)


def _extract_docx(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
) -> ExtractedArtifact:
    archive, infos = _open_validated_zip(content, context, container_name=source_document)
    try:
        info = infos.get("word/document.xml")
        if info is None:
            raise MalformedDocumentError(f"DOCX {source_document} has no word/document.xml.")
        xml = _read_zip_member(archive, info, context.limits)
    finally:
        archive.close()
    root = _safe_xml(xml, f"{source_document}!/word/document.xml")
    body = next((element for element in root.iter() if _local_name(element.tag) == "body"), None)
    if body is None:
        raise MalformedDocumentError(f"DOCX {source_document} has no document body.")

    blocks: list[TextBlock] = []
    tables: list[ExtractedTable] = []
    paragraph_index = 0
    table_index = 0
    current_page = 1
    for child in list(body):
        name = _local_name(child.tag)
        if name == "p":
            paragraph_index += 1
            segments, current_page = _paragraph_segments(child, current_page)
            for text, page_number in segments:
                text = context.bounded_text(text, source=source_document)
                if text:
                    blocks.append(
                        TextBlock(
                            text,
                            Citation(
                                source_document,
                                page_number=page_number,
                                paragraph_index=paragraph_index,
                                extraction_method="docx_xml",
                                approximate_page=True,
                            ),
                            kind="paragraph",
                            confidence=0.98,
                        )
                    )
        elif name == "tbl":
            table_index += 1
            raw_rows: list[tuple[str, ...]] = []
            for row in (element for element in list(child) if _local_name(element.tag) == "tr"):
                values = tuple(
                    _clean_cell(_docx_cell_text(cell), context.limits.max_cell_characters)
                    for cell in list(row)[: context.limits.max_table_columns]
                    if _local_name(cell.tag) == "tc"
                )
                if any(values):
                    raw_rows.append(values)
                if len(raw_rows) > context.limits.max_table_rows:
                    raise DocumentLimitExceeded(
                        f"DOCX table in {source_document} exceeds {context.limits.max_table_rows} rows."
                    )
            if not raw_rows:
                continue
            headers, rows = raw_rows[0], raw_rows[1:]
            citation = Citation(
                source_document,
                page_number=current_page,
                table_index=table_index,
                extraction_method="docx_xml",
                approximate_page=True,
            )
            tables.append(
                ExtractedTable(
                    title=f"Table {table_index}", headers=headers, rows=tuple(rows), citation=citation
                )
            )
            header_text = context.bounded_text(
                " | ".join(value for value in headers if value),
                source=source_document,
            )
            if header_text:
                blocks.append(
                    TextBlock(
                        header_text,
                        Citation(
                            source_document,
                            page_number=current_page,
                            table_index=table_index,
                            row_start=1,
                            row_end=1,
                            extraction_method="docx_xml",
                            approximate_page=True,
                        ),
                        kind="table_header",
                        confidence=0.98,
                    )
                )
            for row_number, row in enumerate(rows, start=2):
                text = context.bounded_text(_row_text(headers, row), source=source_document)
                if text:
                    blocks.append(
                        TextBlock(
                            text,
                            Citation(
                                source_document,
                                page_number=current_page,
                                table_index=table_index,
                                row_start=row_number,
                                row_end=row_number,
                                extraction_method="docx_xml",
                                approximate_page=True,
                            ),
                            kind="table_row",
                            confidence=0.98,
                        )
                    )
    warning = (
        "DOCX page numbers are logical estimates based on explicit page breaks; use paragraph/table "
        "locators as the authoritative citation."
    )
    return _artifact(source_document, "docx", content, blocks, tables, warnings=(warning,))


def _xlsx_shared_strings(
    archive: zipfile.ZipFile,
    infos: dict[str, zipfile.ZipInfo],
    context: _ExtractionContext,
) -> list[str]:
    info = infos.get("xl/sharedStrings.xml")
    if info is None:
        return []
    root = _safe_xml(
        _read_zip_member(archive, info, context.limits),
        "xl/sharedStrings.xml",
    )
    values: list[str] = []
    for item in root.iter():
        if _local_name(item.tag) != "si":
            continue
        value = "".join(node.text or "" for node in item.iter() if _local_name(node.tag) == "t")
        values.append(_clean_cell(value, context.limits.max_cell_characters))
    return values


def _xlsx_sheet_paths(
    archive: zipfile.ZipFile,
    infos: dict[str, zipfile.ZipInfo],
    context: _ExtractionContext,
) -> list[tuple[str, str]]:
    workbook_info = infos.get("xl/workbook.xml")
    if workbook_info is None:
        raise MalformedDocumentError("XLSX has no xl/workbook.xml.")
    workbook = _safe_xml(
        _read_zip_member(archive, workbook_info, context.limits),
        "xl/workbook.xml",
    )
    relationship_info = infos.get("xl/_rels/workbook.xml.rels")
    relationships: dict[str, str] = {}
    if relationship_info is not None:
        relationship_root = _safe_xml(
            _read_zip_member(archive, relationship_info, context.limits),
            "xl/_rels/workbook.xml.rels",
        )
        for relationship in relationship_root.iter():
            if _local_name(relationship.tag) != "Relationship":
                continue
            relationship_id = relationship.attrib.get("Id", "")
            target = relationship.attrib.get("Target", "")
            target_mode = relationship.attrib.get("TargetMode", "")
            relationship_type = relationship.attrib.get("Type", "").lower()
            if relationship_id and target and target_mode.lower() != "external" and "worksheet" in relationship_type:
                if target.startswith("/"):
                    path = target.lstrip("/")
                else:
                    path = posixpath.normpath(posixpath.join("xl", target))
                path = _safe_member_name(path)
                if path.startswith("xl/worksheets/"):
                    relationships[relationship_id] = path

    sheets: list[tuple[str, str]] = []
    fallback_index = 0
    for sheet in workbook.iter():
        if _local_name(sheet.tag) != "sheet":
            continue
        fallback_index += 1
        name = _clean_cell(sheet.attrib.get("name", f"Sheet{fallback_index}"), 128)
        relationship_id = _attribute_by_local_name(sheet, "id")
        path = relationships.get(relationship_id, f"xl/worksheets/sheet{fallback_index}.xml")
        if path in infos:
            sheets.append((name or f"Sheet{fallback_index}", path))
    return sheets


def _column_index(cell_reference: str) -> int:
    letters = re.match(r"[A-Za-z]+", cell_reference or "")
    if not letters:
        return 0
    result = 0
    for character in letters.group(0).upper():
        result = result * 26 + ord(character) - ord("A") + 1
    return max(0, result - 1)


def _xlsx_cell_value(cell: ElementTree.Element, shared_strings: Sequence[str]) -> str:
    cell_type = cell.attrib.get("t", "")
    if cell_type == "inlineStr":
        return "".join(node.text or "" for node in cell.iter() if _local_name(node.tag) == "t")
    value = next((node.text or "" for node in cell if _local_name(node.tag) == "v"), "")
    if cell_type == "s" and value:
        try:
            return shared_strings[int(value)]
        except (ValueError, IndexError):
            return value
    if cell_type == "b":
        return "TRUE" if value == "1" else "FALSE"
    return value


def _extract_xlsx(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
) -> ExtractedArtifact:
    archive, infos = _open_validated_zip(content, context, container_name=source_document)
    try:
        shared_strings = _xlsx_shared_strings(archive, infos, context)
        sheet_paths = _xlsx_sheet_paths(archive, infos, context)
        blocks: list[TextBlock] = []
        tables: list[ExtractedTable] = []
        for table_index, (sheet_name, path) in enumerate(sheet_paths, start=1):
            root = _safe_xml(_read_zip_member(archive, infos[path], context.limits), path)
            normalized_rows: list[tuple[int, tuple[str, ...]]] = []
            for row_element in (node for node in root.iter() if _local_name(node.tag) == "row"):
                excel_row = int(row_element.attrib.get("r", len(normalized_rows) + 1))
                values: list[str] = []
                for cell in (node for node in row_element if _local_name(node.tag) == "c"):
                    index = _column_index(cell.attrib.get("r", ""))
                    if index >= context.limits.max_table_columns:
                        continue
                    while len(values) <= index:
                        values.append("")
                    values[index] = _clean_cell(
                        _xlsx_cell_value(cell, shared_strings),
                        context.limits.max_cell_characters,
                    )
                while values and not values[-1]:
                    values.pop()
                if any(values):
                    normalized_rows.append((excel_row, tuple(values)))
                if len(normalized_rows) > context.limits.max_table_rows:
                    raise DocumentLimitExceeded(
                        f"Worksheet {sheet_name} exceeds {context.limits.max_table_rows} populated rows."
                    )
            if not normalized_rows:
                continue
            header_row_number, headers = normalized_rows[0]
            rows = tuple(row for _, row in normalized_rows[1:])
            tables.append(
                ExtractedTable(
                    title=sheet_name,
                    headers=headers,
                    rows=rows,
                    citation=Citation(
                        source_document,
                        sheet_name=sheet_name,
                        row_start=header_row_number,
                        row_end=normalized_rows[-1][0],
                        table_index=table_index,
                        extraction_method="xlsx_xml",
                    ),
                )
            )
            header_text = context.bounded_text(
                " | ".join(value for value in headers if value),
                source=source_document,
            )
            if header_text:
                blocks.append(
                    TextBlock(
                        header_text,
                        Citation(
                            source_document,
                            sheet_name=sheet_name,
                            row_start=header_row_number,
                            row_end=header_row_number,
                            table_index=table_index,
                            extraction_method="xlsx_xml",
                        ),
                        kind="table_header",
                        confidence=0.99,
                    )
                )
            for excel_row, row in normalized_rows[1:]:
                text = context.bounded_text(_row_text(headers, row), source=source_document)
                if text:
                    blocks.append(
                        TextBlock(
                            text,
                            Citation(
                                source_document,
                                sheet_name=sheet_name,
                                row_start=excel_row,
                                row_end=excel_row,
                                table_index=table_index,
                                extraction_method="xlsx_xml",
                            ),
                            kind="table_row",
                            confidence=0.99,
                        )
                    )
    finally:
        archive.close()
    return _artifact(source_document, "xlsx", content, blocks, tables)


def _row_text(headers: Sequence[str], row: Sequence[str]) -> str:
    parts: list[str] = []
    for index, value in enumerate(row):
        value = str(value or "").strip()
        if not value:
            continue
        header = str(headers[index] or "").strip() if index < len(headers) else ""
        parts.append(f"{header}: {value}" if header else value)
    return " | ".join(parts)


def _extract_delimited(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
) -> ExtractedArtifact:
    text = _decode_text(content)
    sample = text[:8192]
    delimiter = "\t" if source_document.lower().endswith(".tsv") else ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        pass
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    normalized_rows: list[tuple[int, tuple[str, ...]]] = []
    try:
        for row_number, row in enumerate(reader, start=1):
            if len(row) > context.limits.max_table_columns:
                raise DocumentLimitExceeded(
                    f"Delimited row {row_number} exceeds {context.limits.max_table_columns} columns."
                )
            values = tuple(_clean_cell(value, context.limits.max_cell_characters) for value in row)
            if any(values):
                normalized_rows.append((row_number, values))
            if len(normalized_rows) > context.limits.max_table_rows:
                raise DocumentLimitExceeded(
                    f"Delimited document exceeds {context.limits.max_table_rows} populated rows."
                )
    except csv.Error as exc:
        raise MalformedDocumentError(f"Malformed delimited document {source_document}: {exc}.") from exc
    if not normalized_rows:
        return _artifact(source_document, "csv", content, (), ())
    header_row_number, headers = normalized_rows[0]
    rows = tuple(row for _, row in normalized_rows[1:])
    table = ExtractedTable(
        title=source_document,
        headers=headers,
        rows=rows,
        citation=Citation(
            source_document,
            row_start=header_row_number,
            row_end=normalized_rows[-1][0],
            table_index=1,
            extraction_method="csv",
        ),
    )
    blocks: list[TextBlock] = []
    header_text = context.bounded_text(
        " | ".join(value for value in headers if value),
        source=source_document,
    )
    if header_text:
        blocks.append(
            TextBlock(
                header_text,
                Citation(
                    source_document,
                    row_start=header_row_number,
                    row_end=header_row_number,
                    table_index=1,
                    extraction_method="csv",
                ),
                kind="table_header",
                confidence=1.0,
            )
        )
    for row_number, row in normalized_rows[1:]:
        row_value = context.bounded_text(_row_text(headers, row), source=source_document)
        if row_value:
            blocks.append(
                TextBlock(
                    row_value,
                    Citation(
                        source_document,
                        row_start=row_number,
                        row_end=row_number,
                        table_index=1,
                        extraction_method="csv",
                    ),
                    kind="table_row",
                    confidence=1.0,
                )
            )
    return _artifact(source_document, "csv", content, blocks, (table,))


class _TenderHTMLParser(HTMLParser):
    BLOCK_TAGS = {"p", "div", "li", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hidden_depth = 0
        self.text_parts: list[str] = []
        self.paragraphs: list[str] = []
        self.tables: list[list[list[str]]] = []
        self.current_table: list[list[str]] | None = None
        self.current_row: list[str] | None = None
        self.current_cell: list[str] | None = None

    def _flush_text(self) -> None:
        value = _clean_text("".join(self.text_parts))
        if value:
            self.paragraphs.append(value)
        self.text_parts = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "template"}:
            self.hidden_depth += 1
            return
        if self.hidden_depth:
            return
        if tag in self.BLOCK_TAGS:
            self._flush_text()
        elif tag == "br":
            (self.current_cell if self.current_cell is not None else self.text_parts).append("\n")
        elif tag == "table":
            self._flush_text()
            self.current_table = []
        elif tag == "tr" and self.current_table is not None:
            self.current_row = []
        elif tag in {"td", "th"} and self.current_row is not None:
            self.current_cell = []

    def handle_data(self, data: str) -> None:
        if self.hidden_depth:
            return
        if self.current_cell is not None:
            self.current_cell.append(data)
        elif self.current_table is None:
            self.text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "template"}:
            self.hidden_depth = max(0, self.hidden_depth - 1)
            return
        if self.hidden_depth:
            return
        if tag in {"td", "th"} and self.current_cell is not None and self.current_row is not None:
            self.current_row.append(_clean_text("".join(self.current_cell)))
            self.current_cell = None
        elif tag == "tr" and self.current_row is not None and self.current_table is not None:
            if any(self.current_row):
                self.current_table.append(self.current_row)
            self.current_row = None
        elif tag == "table" and self.current_table is not None:
            if self.current_table:
                self.tables.append(self.current_table)
            self.current_table = None
        elif tag in self.BLOCK_TAGS:
            self._flush_text()

    def close(self) -> None:
        super().close()
        self._flush_text()


def _extract_html(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
) -> ExtractedArtifact:
    parser = _TenderHTMLParser()
    try:
        parser.feed(_decode_text(content))
        parser.close()
    except Exception as exc:
        raise MalformedDocumentError(f"Malformed HTML {source_document}: {exc}.") from exc
    blocks: list[TextBlock] = []
    tables: list[ExtractedTable] = []
    for paragraph_index, value in enumerate(parser.paragraphs, start=1):
        value = context.bounded_text(value, source=source_document)
        if value:
            blocks.append(
                TextBlock(
                    value,
                    Citation(
                        source_document,
                        paragraph_index=paragraph_index,
                        extraction_method="html_parser",
                    ),
                    kind="paragraph",
                    confidence=0.99,
                )
            )
    for table_index, raw_table in enumerate(parser.tables, start=1):
        if len(raw_table) > context.limits.max_table_rows:
            raise DocumentLimitExceeded(
                f"HTML table {table_index} exceeds {context.limits.max_table_rows} rows."
            )
        rows = [
            tuple(
                _clean_cell(cell, context.limits.max_cell_characters)
                for cell in row[: context.limits.max_table_columns]
            )
            for row in raw_table
        ]
        if not rows:
            continue
        headers, data_rows = rows[0], rows[1:]
        tables.append(
            ExtractedTable(
                title=f"Table {table_index}",
                headers=headers,
                rows=tuple(data_rows),
                citation=Citation(
                    source_document,
                    row_start=1,
                    row_end=len(rows),
                    table_index=table_index,
                    extraction_method="html_parser",
                ),
            )
        )
        header_text = context.bounded_text(
            " | ".join(value for value in headers if value),
            source=source_document,
        )
        if header_text:
            blocks.append(
                TextBlock(
                    header_text,
                    Citation(
                        source_document,
                        row_start=1,
                        row_end=1,
                        table_index=table_index,
                        extraction_method="html_parser",
                    ),
                    kind="table_header",
                    confidence=0.99,
                )
            )
        for row_number, row in enumerate(data_rows, start=2):
            value = context.bounded_text(_row_text(headers, row), source=source_document)
            if value:
                blocks.append(
                    TextBlock(
                        value,
                        Citation(
                            source_document,
                            row_start=row_number,
                            row_end=row_number,
                            table_index=table_index,
                            extraction_method="html_parser",
                        ),
                        kind="table_row",
                        confidence=0.99,
                    )
                )
    return _artifact(source_document, "html", content, blocks, tables)


def _extract_text(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
) -> ExtractedArtifact:
    decoded = _decode_text(content).replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[TextBlock] = []
    paragraph_index = 0
    for page_number, page in enumerate(decoded.split("\f"), start=1):
        for paragraph in re.split(r"\n\s*\n", page):
            paragraph_index += 1
            value = context.bounded_text(paragraph, source=source_document)
            if value:
                blocks.append(
                    TextBlock(
                        value,
                        Citation(
                            source_document,
                            page_number=page_number,
                            paragraph_index=paragraph_index,
                            extraction_method="plain_text",
                        ),
                        kind="paragraph",
                        confidence=1.0,
                    )
                )
    return _artifact(source_document, "text", content, blocks, ())


def _extract_archive(
    source_document: str,
    content: bytes,
    context: _ExtractionContext,
    ocr_engine: PdfOcrEngine | None,
    depth: int,
) -> list[ExtractedArtifact]:
    if depth > context.limits.max_archive_depth:
        raise DocumentLimitExceeded(
            f"Archive nesting exceeds maximum depth {context.limits.max_archive_depth}."
        )
    archive, infos = _open_validated_zip(content, context, container_name=source_document)
    artifacts: list[ExtractedArtifact] = []
    try:
        for safe_name in sorted(infos, key=str.casefold):
            info = infos[safe_name]
            member_source = f"{source_document}!/{safe_name}"
            member_content = _read_zip_member(archive, info, context.limits)
            try:
                document_format = detect_document_format(safe_name, member_content)
            except UnsupportedDocumentType:
                context.warnings.append(f"Skipped unsupported archive member {member_source}.")
                continue
            artifacts.extend(
                _extract_by_format(
                    member_source,
                    member_content,
                    document_format,
                    context,
                    ocr_engine,
                    depth=depth,
                )
            )
    finally:
        archive.close()
    return artifacts


def _extract_by_format(
    source_document: str,
    content: bytes,
    document_format: str,
    context: _ExtractionContext,
    ocr_engine: PdfOcrEngine | None,
    *,
    depth: int,
) -> list[ExtractedArtifact]:
    if document_format == "zip":
        return _extract_archive(source_document, content, context, ocr_engine, depth + 1)
    context.register_document()
    if document_format == "pdf":
        return [_extract_pdf(source_document, content, context, ocr_engine)]
    if document_format == "docx":
        return [_extract_docx(source_document, content, context)]
    if document_format == "xlsx":
        return [_extract_xlsx(source_document, content, context)]
    if document_format == "csv":
        return [_extract_delimited(source_document, content, context)]
    if document_format == "html":
        return [_extract_html(source_document, content, context)]
    if document_format == "text":
        return [_extract_text(source_document, content, context)]
    raise UnsupportedDocumentType(f"Unsupported detected format {document_format!r}.")


AMOUNT_MULTIPLIERS: dict[str, Decimal] = {
    "": Decimal(1),
    "rupee": Decimal(1),
    "rupees": Decimal(1),
    "thousand": Decimal(1_000),
    "lakh": Decimal(100_000),
    "lakhs": Decimal(100_000),
    "lac": Decimal(100_000),
    "lacs": Decimal(100_000),
    "crore": Decimal(10_000_000),
    "crores": Decimal(10_000_000),
    "cr": Decimal(10_000_000),
    "million": Decimal(1_000_000),
    "billion": Decimal(1_000_000_000),
}

NUMBER_WORDS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

_NUMERIC_AMOUNT_RE = re.compile(
    r"(?ix)"
    r"(?:"
    r"(?P<currency>₹|rs\.?|inr|rupees?)\s*(?:[:=-]\s*)?"
    r"(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>crores?|cr|lakhs?|lacs?|thousand|million|billion)?"
    r"|"
    r"(?P<number_only>\d+(?:\.\d+)?)\s+(?P<unit_only>crores?|cr|lakhs?|lacs?|million|billion)"
    r")\s*(?:/-|only)?"
)

_WORD_AMOUNT_RE = re.compile(
    r"(?ix)\b(?:rupees?|inr)\s+"
    r"(?P<words>(?:(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|"
    r"fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakh|lakhs|lac|lacs|crore|crores|and)"
    r"(?:[ -]+|\b)){1,18})(?:only\b)?"
)


def _comparator_for(text: str, start: int, raw: str) -> str:
    context = text[max(0, start - 90) : start].lower()
    local_context = re.split(r"[;.!?\n|]", context)[-1]
    rules = (
        (
            r"(?:not\s+(?:less\s+than|below)|no\s+less\s+than|at\s+least|minimum(?:\s+of)?|"
            r"more\s+than\s+or\s+equal\s+to|equal\s+to\s+or\s+more\s+than|>=|≥)\s*$",
            "gte",
        ),
        (
            r"(?:not\s+exceeding|shall\s+not\s+exceed|not\s+more\s+than|at\s+most|"
            r"maximum(?:\s+of)?|up\s*to|less\s+than\s+or\s+equal\s+to|<=|≤)\s*$",
            "lte",
        ),
        (r"(?:more\s+than|greater\s+than|above|exceed(?:ing|s)?|>)\s*$", "gt"),
        (r"(?:less\s+than|below|under|<)\s*$", "lt"),
        (r"(?:exactly|equal\s+to|amount\s+of|fixed\s+at)\s*$", "eq"),
    )
    for pattern, comparator in rules:
        if re.search(pattern, local_context):
            return comparator
    if re.search(r"\bminimum\b.{0,50}$", local_context):
        return "gte"
    if re.search(r"\bmaximum\b.{0,50}$", local_context):
        return "lte"
    if re.search(
        r"\b(?:emd|earnest money|tender fee|bid security)\b",
        local_context + " " + raw.lower(),
    ):
        return "eq"
    return "unspecified"


def _word_amount(words: str) -> int:
    tokens = [token for token in re.split(r"[\s-]+", words.lower()) if token and token != "and"]
    if not any(token in {"crore", "crores", "lakh", "lakhs", "lac", "lacs", "thousand"} for token in tokens):
        return 0
    total = 0
    current = 0
    for token in tokens:
        if token in NUMBER_WORDS:
            current += NUMBER_WORDS[token]
        elif token == "hundred":
            current = max(current, 1) * 100
        elif token in {"crore", "crores"}:
            total += max(current, 1) * 10_000_000
            current = 0
        elif token in {"lakh", "lakhs", "lac", "lacs"}:
            total += max(current, 1) * 100_000
            current = 0
        elif token == "thousand":
            total += max(current, 1) * 1_000
            current = 0
    return total + current


def parse_inr_thresholds(text: str) -> tuple[MoneyThreshold, ...]:
    """Parse exact INR amounts without using binary floating-point arithmetic."""

    results: list[MoneyThreshold] = []
    occupied: list[tuple[int, int]] = []
    for match in _NUMERIC_AMOUNT_RE.finditer(text or ""):
        number = match.group("number") or match.group("number_only") or ""
        unit = (match.group("unit") or match.group("unit_only") or "").lower()
        try:
            amount = (Decimal(number.replace(",", "")) * AMOUNT_MULTIPLIERS[unit]).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        except (InvalidOperation, KeyError):
            continue
        if amount < 0 or amount > Decimal("1000000000000000"):
            continue
        raw = match.group(0).strip()
        results.append(
            MoneyThreshold(
                amount_inr=int(amount),
                comparator=_comparator_for(text, match.start(), raw),
                raw_text=raw,
                start=match.start(),
                end=match.end(),
            )
        )
        occupied.append((match.start(), match.end()))

    for match in _WORD_AMOUNT_RE.finditer(text or ""):
        if any(match.start() < end and match.end() > start for start, end in occupied):
            continue
        amount = _word_amount(match.group("words"))
        if not amount:
            continue
        if any(
            item.amount_inr == amount and abs(match.start() - item.end) <= 100
            for item in results
        ):
            continue
        raw = match.group(0).strip()
        results.append(
            MoneyThreshold(
                amount_inr=amount,
                comparator=_comparator_for(text, match.start(), raw),
                raw_text=raw,
                start=match.start(),
                end=match.end(),
            )
        )
    return tuple(sorted(results, key=lambda item: (item.start, item.end)))


def _number_from_token(value: str) -> int | None:
    value = value.lower().strip()
    if value.isdigit():
        return int(value)
    return NUMBER_WORDS.get(value)


def _normalize_fiscal_year(value: str) -> tuple[int, int] | None:
    match = re.search(r"(20\d{2})\s*[-/\u2013\u2014]\s*(\d{2}|20\d{2})", value)
    if not match:
        return None
    start = int(match.group(1))
    end_raw = match.group(2)
    end = int(end_raw) if len(end_raw) == 4 else (start // 100) * 100 + int(end_raw)
    if end < start:
        end += 100
    if end not in {start, start + 1}:
        return None
    return start, end


def parse_period_constraints(text: str) -> tuple[PeriodConstraint, ...]:
    results: list[PeriodConstraint] = []
    occupied: list[tuple[int, int]] = []
    relative_re = re.compile(
        r"(?ix)\b(?:during\s+the\s+|within\s+the\s+|for\s+the\s+)?"
        r"(?P<prefix>last|previous|past|(?:immediately\s+)?preceding)\s+"
        r"(?P<count>\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+"
        r"(?:completed\s+)?(?P<unit>financial\s+years?|fiscal\s+years?|years?|months?)\b"
    )
    for match in relative_re.finditer(text or ""):
        count = _number_from_token(match.group("count"))
        if count is None:
            continue
        unit_text = match.group("unit").lower()
        if "financial" in unit_text or "fiscal" in unit_text:
            unit = "financial_year"
        elif "month" in unit_text:
            unit = "month"
        else:
            unit = "year"
        results.append(
            PeriodConstraint(
                kind="relative",
                raw_text=match.group(0),
                start=match.start(),
                end=match.end(),
                count=count,
                unit=unit,
            )
        )
        occupied.append((match.start(), match.end()))

    fiscal_matches = list(
        re.finditer(
            r"(?i)(?:\bFY\s*|\bfinancial\s+year\s*)?"
            r"(20\d{2}\s*[-/\u2013\u2014]\s*(?:\d{2}|20\d{2}))",
            text or "",
        )
    )
    fiscal_years: list[tuple[int, int]] = []
    fiscal_spans: list[tuple[int, int]] = []
    for match in fiscal_matches:
        fiscal_year = _normalize_fiscal_year(match.group(1))
        if fiscal_year and fiscal_year not in fiscal_years:
            fiscal_years.append(fiscal_year)
            fiscal_spans.append((match.start(), match.end()))
    if len(fiscal_years) == 2 and fiscal_years[1][0] > fiscal_years[0][0] + 1:
        between = (text or "")[fiscal_spans[0][1] : fiscal_spans[1][0]]
        if re.fullmatch(r"(?is)\s*(?:to|through|until|-)\s*", between):
            fiscal_years = [
                (start_year, start_year + 1)
                for start_year in range(fiscal_years[0][0], fiscal_years[1][0] + 1)
            ]
    if fiscal_years:
        start = min(span[0] for span in fiscal_spans)
        end = max(span[1] for span in fiscal_spans)
        results.append(
            PeriodConstraint(
                kind="fiscal_years",
                raw_text=(text or "")[start:end],
                start=start,
                end=end,
                count=len(fiscal_years),
                unit="financial_year",
                fiscal_years=tuple(fiscal_years),
            )
        )

    date_range_re = re.compile(
        r"(?ix)\b(?:from\s+)?"
        r"(?P<start>\d{1,2}[\s/-]+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|\d{1,2})[\s/-]+\d{2,4})"
        r"\s+(?:to|until|through|-)\s+"
        r"(?P<end>\d{1,2}[\s/-]+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|\d{1,2})[\s/-]+\d{2,4})\b"
    )
    for match in date_range_re.finditer(text or ""):
        if any(match.start() < end and match.end() > start for start, end in occupied):
            continue
        results.append(
            PeriodConstraint(
                kind="date_range",
                raw_text=match.group(0),
                start=match.start(),
                end=match.end(),
                start_date=match.group("start"),
                end_date=match.group("end"),
            )
        )
    return tuple(sorted(results, key=lambda item: (item.start, item.end, item.kind)))


@dataclass(frozen=True)
class _ClauseSpec:
    requirement_type: str
    label: str
    canonical_document: str
    aliases: tuple[str, ...]
    severity: str
    evidence_needed: tuple[str, ...]
    financial: bool = False


CLAUSE_SPECS = (
    _ClauseSpec(
        "financial_turnover",
        "Turnover threshold",
        "turnover",
        ("average annual turnover", "annual turnover", "financial turnover", "turnover"),
        "critical",
        ("CA turnover certificate", "Audited financial statements", "ITR acknowledgement"),
        True,
    ),
    _ClauseSpec(
        "net_worth",
        "Net worth requirement",
        "net_worth",
        ("positive net worth", "net worth"),
        "critical",
        ("CA net worth certificate", "Audited balance sheet"),
        True,
    ),
    _ClauseSpec(
        "solvency",
        "Solvency requirement",
        "solvency",
        ("bank solvency", "solvency certificate", "solvency"),
        "critical",
        ("Bank solvency certificate",),
        True,
    ),
    _ClauseSpec(
        "technical_eligibility",
        "Similar work requirement",
        "experience",
        ("similar work", "similar works", "work order", "completion certificate", "past performance"),
        "critical",
        ("Work order", "Completion certificate", "Client performance certificate"),
        True,
    ),
    _ClauseSpec(
        "emd",
        "EMD / bid security",
        "emd",
        ("earnest money deposit", "earnest money", "bid security", "emd"),
        "critical",
        ("EMD payment proof", "Bid security instrument"),
        True,
    ),
    _ClauseSpec(
        "tender_fee",
        "Tender fee",
        "tender_fee",
        ("tender fee", "bid fee", "processing fee"),
        "secondary",
        ("Tender fee receipt",),
        True,
    ),
    _ClauseSpec(
        "statutory_registration",
        "GST registration",
        "gst",
        ("gst registration", "gstin", "goods and services tax"),
        "critical",
        ("GST registration certificate",),
    ),
    _ClauseSpec(
        "statutory_registration",
        "PAN card",
        "pan",
        ("pan card", "permanent account number"),
        "critical",
        ("PAN card",),
    ),
    _ClauseSpec(
        "statutory_registration",
        "EPFO registration",
        "epfo",
        ("epfo", "epf registration", "provident fund registration"),
        "critical",
        ("EPFO registration", "Latest EPF challan"),
    ),
    _ClauseSpec(
        "statutory_registration",
        "ESIC registration",
        "esic",
        ("esic", "esi registration", "employee state insurance"),
        "critical",
        ("ESIC registration", "Latest ESIC challan"),
    ),
    _ClauseSpec(
        "authorization",
        "Authorization / power of attorney",
        "authorization",
        ("power of attorney", "authorised signatory", "authorized signatory", "board resolution"),
        "critical",
        ("Power of attorney", "Board resolution", "Authorized signatory letter"),
    ),
    _ClauseSpec(
        "blacklisting",
        "Non-blacklisting declaration",
        "blacklisting",
        ("not blacklisted", "non-blacklisting", "blacklisting", "debarred"),
        "critical",
        ("Non-blacklisting declaration",),
    ),
    _ClauseSpec(
        "oem_authorization",
        "OEM authorization / MAF",
        "oem_authorization",
        ("oem authorization", "manufacturer authorization", "manufacturer authorisation", "maf"),
        "critical",
        ("OEM authorization", "Manufacturer authorization form"),
    ),
    _ClauseSpec(
        "joint_venture",
        "JV / consortium clause",
        "",
        ("joint venture", "consortium", "jv"),
        "critical",
        ("JV agreement", "Consortium agreement"),
    ),
    _ClauseSpec(
        "submission_rule",
        "Signing / upload rule",
        "dsc",
        ("digital signature", "digitally signed", "dsc", "signed and stamped", "upload"),
        "secondary",
        ("DSC", "Signed documents", "Stamped documents"),
    ),
)


def _normalize_for_match(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _alias_present(normalized: str, alias: str) -> bool:
    normalized_alias = _normalize_for_match(alias)
    if not normalized_alias:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(normalized_alias)}(?![a-z0-9])", normalized) is not None


def _sentence_candidates(text: str) -> Iterable[str]:
    flattened = re.sub(r"[ \t\r\f\v]+", " ", text or "")
    chunks = re.split(r"\n+|(?<=[;!?])\s+|(?<=[a-z0-9\)])\.\s+(?=[A-Z])", flattened)
    for chunk in chunks:
        value = _clean_text(chunk)
        if len(value) >= 8:
            yield value[:2_000]


def _modality(text: str) -> str:
    normalized = _normalize_for_match(text)
    if re.search(r"\b(?:not allowed|shall not|must not|prohibited)\b", normalized):
        return "prohibited"
    if re.search(r"\b(?:exempted|exemption|not required|waived)\b", normalized):
        return "exempted"
    if re.search(r"\b(?:shall|must|required|mandatory|should have|has to|need to)\b", normalized):
        return "required"
    return "informational"


def extract_cited_clauses(
    blocks: Sequence[TextBlock],
    *,
    max_clauses: int = 1_000,
) -> tuple[CitedClause, ...]:
    clauses: list[CitedClause] = []
    seen: set[tuple[str, str, str, str]] = set()
    for block in blocks:
        for sentence in _sentence_candidates(block.text):
            normalized = _normalize_for_match(sentence)
            for spec in CLAUSE_SPECS:
                if not any(_alias_present(normalized, alias) for alias in spec.aliases):
                    continue
                key = (
                    spec.requirement_type,
                    spec.canonical_document or spec.label,
                    normalized,
                    block.citation.reference,
                )
                if key in seen:
                    continue
                seen.add(key)
                thresholds = parse_inr_thresholds(sentence) if spec.financial else ()
                periods = parse_period_constraints(sentence) if spec.financial else ()
                modality = _modality(sentence)
                confidence = min(0.99, block.confidence)
                if modality == "informational":
                    confidence -= 0.08
                if block.citation.extraction_method in {
                    "custom_ocr",
                    "pypdfium2+tesseract",
                    "pdf2image+tesseract",
                    "pymupdf+tesseract",
                }:
                    confidence = min(confidence, 0.78)
                requires_review = confidence < 0.85 or modality == "informational"
                digest_input = "|".join(
                    (spec.requirement_type, spec.canonical_document, normalized, block.citation.reference)
                )
                clause_id = "CLAUSE-" + hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:16].upper()
                clauses.append(
                    CitedClause(
                        clause_id=clause_id,
                        requirement_type=spec.requirement_type,
                        label=spec.label,
                        canonical_document=spec.canonical_document,
                        source_text=sentence,
                        citation=block.citation,
                        severity=spec.severity,
                        modality=modality,
                        confidence=round(max(0.0, confidence), 3),
                        thresholds=thresholds,
                        periods=periods,
                        evidence_needed=spec.evidence_needed,
                        requires_human_review=requires_review,
                    )
                )
                if len(clauses) >= max_clauses:
                    return tuple(clauses)
    return tuple(clauses)


def extract_document_intelligence(
    filename: str,
    content: bytes,
    media_type: str = "",
    *,
    limits: IntelligenceLimits | None = None,
    ocr_engine: PdfOcrEngine | None = None,
) -> DocumentIntelligenceResult:
    """Extract source-cited blocks, tables, and deterministic eligibility clauses.

    ZIP content is parsed in memory only. No archive member is ever written to disk.
    OCR runs only for PDF pages whose native text is below the configured threshold.
    """

    started = time.perf_counter()
    limits = limits or IntelligenceLimits()
    if not filename or PurePosixPath(filename.replace("\\", "/")).name in {"", ".", ".."}:
        raise DocumentIntelligenceError("A valid source filename is required.")
    if not isinstance(content, bytes):
        raise TypeError("content must be bytes.")
    if not content:
        raise MalformedDocumentError(f"Document {filename!r} is empty.")
    if len(content) > limits.max_input_bytes:
        raise DocumentLimitExceeded(
            f"Input is {len(content)} bytes; maximum is {limits.max_input_bytes} bytes."
        )

    context = _ExtractionContext(limits)
    document_format = detect_document_format(filename, content, media_type)
    expected = _expected_format(filename, media_type)
    if expected and expected != document_format:
        context.warnings.append(
            f"Declared/filename format {expected} did not match detected format {document_format}."
        )
    artifacts = _extract_by_format(
        filename,
        content,
        document_format,
        context,
        ocr_engine,
        depth=0,
    )
    blocks = tuple(block for artifact in artifacts for block in artifact.blocks)
    clauses = extract_cited_clauses(blocks, max_clauses=limits.max_clauses)
    warnings = list(context.warnings)
    for artifact in artifacts:
        warnings.extend(artifact.warnings)
    elapsed_ms = max(0, round((time.perf_counter() - started) * 1_000))
    return DocumentIntelligenceResult(
        artifacts=tuple(artifacts),
        clauses=clauses,
        warnings=tuple(dict.fromkeys(warnings)),
        elapsed_ms=elapsed_ms,
    )


# A short alias is convenient for API and worker integrations.
extract_document = extract_document_intelligence
