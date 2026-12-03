"""Safe, dependency-free placeholder rendering for DOCX and XLSX templates.

The two formats are ZIP-based OOXML packages.  This module edits only text
nodes; it never evaluates template expressions, formulas, macros, embedded
objects, or relationship targets.  Paragraphs, tables, cells, runs, styles,
and all unrelated package parts are copied unchanged.

Public callers normally use :func:`autofill_docx` / :func:`autofill_xlsx` for
in-memory work and :func:`export_docx_template` /
:func:`export_xlsx_template` when a validated, exclusive file export is
required.  Placeholders use ``{{name}}`` syntax and may span adjacent rich-text
runs (a common occurrence after editing a document in Office).
"""

from __future__ import annotations

import bisect
import copy
import hashlib
import hmac
import io
import math
import os
import posixpath
import re
import stat
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET


DOCX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_WORD_NS: Final = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_SHEET_NS: Final = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_XML_SPACE: Final = "{http://www.w3.org/XML/1998/namespace}space"
ET.register_namespace("w", _WORD_NS)
ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")

_PLACEHOLDER_RE: Final = re.compile(r"{{\s*([A-Za-z][A-Za-z0-9_.-]{0,127})\s*}}")
_KEY_RE: Final = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")
_DRIVE_RE: Final = re.compile(r"^[A-Za-z]:")
_CONTROL_RE: Final = re.compile(r"[\x00-\x1f\x7f]")
_INVALID_XML_RE: Final = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
)
_DANGEROUS_FORMULA_RE: Final = re.compile(
    r"(?i)(?:^|[^A-Z0-9_])(?:(?:_xlfn|_xlws)\.)?"
    r"(?:WEBSERVICE|HYPERLINK|RTD|DDE|CALL|REGISTER\.ID)\s*\("
)
_EXTERNAL_FORMULA_RE: Final = re.compile(
    r"(?i)(?:\[[^\]\r\n]+\][^!\r\n]*!|(?:https?|ftp|file)://|\\\\|\|[^!\r\n]*!)"
)

_DOCX_MAIN_CONTENT_TYPE: Final = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
_XLSX_MAIN_CONTENT_TYPE: Final = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
)


class TemplateError(ValueError):
    """Base error for template validation, rendering, and export."""


class TemplateFormatError(TemplateError):
    """Raised when bytes are not a valid supported OOXML package."""


class TemplateSecurityError(TemplateError):
    """Raised when active content, traversal, or resource abuse is detected."""


class PlaceholderError(TemplateError):
    """Raised when placeholders or replacement values are invalid."""


class MissingPlaceholderError(PlaceholderError):
    """Raised when a template references values that were not supplied."""

    def __init__(self, missing: Sequence[str]) -> None:
        self.missing = tuple(sorted(set(missing)))
        super().__init__(f"Missing replacement values for: {', '.join(self.missing)}")


class TemplateExportError(TemplateError):
    """Raised when an exclusive, traversal-safe export cannot be completed."""


@dataclass(frozen=True, slots=True)
class TemplatePolicy:
    """Resource and substitution limits for untrusted OOXML templates."""

    max_input_bytes: int = 15 * 1024 * 1024
    max_output_bytes: int = 25 * 1024 * 1024
    max_archive_entries: int = 2_500
    max_entry_uncompressed_bytes: int = 25 * 1024 * 1024
    max_archive_uncompressed_bytes: int = 100 * 1024 * 1024
    max_compression_ratio: float = 100.0
    max_placeholders: int = 10_000
    max_replacement_chars: int = 100_000
    max_total_replacement_chars: int = 2_000_000
    reject_external_relationships: bool = True

    def __post_init__(self) -> None:
        integer_fields = (
            "max_input_bytes",
            "max_output_bytes",
            "max_archive_entries",
            "max_entry_uncompressed_bytes",
            "max_archive_uncompressed_bytes",
            "max_placeholders",
            "max_replacement_chars",
            "max_total_replacement_chars",
        )
        for name in integer_fields:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.max_output_bytes < self.max_input_bytes:
            raise ValueError("max_output_bytes cannot be lower than max_input_bytes")
        if self.max_archive_uncompressed_bytes < self.max_entry_uncompressed_bytes:
            raise ValueError(
                "max_archive_uncompressed_bytes cannot be lower than max_entry_uncompressed_bytes"
            )
        if (
            isinstance(self.max_compression_ratio, bool)
            or not isinstance(self.max_compression_ratio, (int, float))
            or not math.isfinite(self.max_compression_ratio)
            or self.max_compression_ratio < 1
        ):
            raise ValueError("max_compression_ratio must be a finite number of at least 1")
        if not isinstance(self.reject_external_relationships, bool):
            raise ValueError("reject_external_relationships must be boolean")


DEFAULT_TEMPLATE_POLICY: Final = TemplatePolicy()


@dataclass(frozen=True, slots=True)
class RenderedTemplate:
    """Validated rendered bytes plus export-friendly integrity metadata."""

    content: bytes = field(repr=False)
    filename: str
    media_type: str
    replaced_keys: tuple[str, ...]
    replacement_count: int
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.content, bytes) or not self.content:
            raise ValueError("Rendered template content must be non-empty bytes")
        if self.media_type not in {DOCX_MEDIA_TYPE, XLSX_MEDIA_TYPE}:
            raise ValueError("Rendered template media type is unsupported")
        expected = hashlib.sha256(self.content).hexdigest()
        if not isinstance(self.sha256, str) or not hmac.compare_digest(expected, self.sha256):
            raise ValueError("Rendered template digest does not match its content")


@dataclass(frozen=True, slots=True)
class _ArchiveInspection:
    infos: tuple[zipfile.ZipInfo, ...]
    by_name: Mapping[str, zipfile.ZipInfo]


@dataclass(frozen=True, slots=True)
class _ParsedRenderPart:
    root: ET.Element
    namespaces: tuple[tuple[str, str], ...]


def _validate_simple_filename(filename: str, expected_suffix: str) -> str:
    if not isinstance(filename, str) or not filename or len(filename) > 240:
        raise TemplateSecurityError("Template filename must contain 1 to 240 characters")
    if filename != filename.strip() or _CONTROL_RE.search(filename):
        raise TemplateSecurityError("Template filename contains control or surrounding whitespace")
    if filename in {".", ".."} or "/" in filename or "\\" in filename or _DRIVE_RE.match(filename):
        raise TemplateSecurityError("Template filename must not contain a path")
    if any(character in filename for character in '<>:"|?*'):
        raise TemplateSecurityError("Template filename contains unsafe filesystem characters")
    if not filename.lower().endswith(expected_suffix) or Path(filename).suffix.lower() != expected_suffix:
        raise TemplateFormatError(f"Expected a {expected_suffix} template filename")
    if filename.startswith("."):
        raise TemplateSecurityError("Hidden template filenames are not accepted")
    return filename


def _normalise_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise TemplateSecurityError("OOXML package contains an invalid member name")
    normalised = name.replace("\\", "/")
    if normalised.startswith("/") or normalised.startswith("//") or _DRIVE_RE.match(normalised):
        raise TemplateSecurityError("OOXML package contains an absolute member path")
    parts = normalised.split("/")
    if normalised.endswith("/"):
        parts = parts[:-1]
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise TemplateSecurityError("OOXML package contains a traversing or ambiguous member path")
    return "/".join(parts) + ("/" if normalised.endswith("/") else "")


def _parse_xml(data: bytes, part_name: str) -> ET.Element:
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise TemplateSecurityError(f"OOXML XML declarations are not allowed in {part_name}")
    try:
        return ET.fromstring(data)
    except (ET.ParseError, ValueError) as exc:
        raise TemplateFormatError(f"Malformed XML in OOXML part: {part_name}") from exc


def _parse_render_xml(data: bytes, part_name: str) -> _ParsedRenderPart:
    """Parse editable XML while retaining comments and original namespace aliases."""

    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise TemplateSecurityError(f"OOXML XML declarations are not allowed in {part_name}")
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        root = ET.fromstring(data, parser=parser)
        namespace_events = ET.iterparse(io.BytesIO(data), events=("start-ns",))
        namespaces = tuple(dict.fromkeys(value for _, value in namespace_events))
    except (ET.ParseError, ValueError) as exc:
        raise TemplateFormatError(f"Malformed XML in OOXML part: {part_name}") from exc
    return _ParsedRenderPart(root=root, namespaces=namespaces)


def _relationship_source_directory(relationship_part: str) -> str:
    if relationship_part == "_rels/.rels":
        return ""
    marker = "/_rels/"
    if marker not in relationship_part or not relationship_part.endswith(".rels"):
        raise TemplateFormatError("OOXML relationship part has an invalid location")
    prefix, related_name = relationship_part.rsplit(marker, 1)
    if not related_name.removesuffix(".rels"):
        raise TemplateFormatError("OOXML relationship part has an invalid source")
    return prefix


def _validate_relationship_target(target: str, target_mode: str, relationship_part: str) -> bool:
    """Validate a relationship target and return whether it is external."""

    if (
        not target
        or target != target.strip()
        or _CONTROL_RE.search(target)
        or "\\" in target
    ):
        raise TemplateSecurityError("OOXML package contains an invalid relationship target")
    try:
        decoded = unquote(target, errors="strict")
    except (UnicodeDecodeError, ValueError) as exc:
        raise TemplateSecurityError("OOXML relationship target has invalid escaping") from exc
    parsed = urlsplit(decoded)
    mode = target_mode.strip().casefold()
    external = mode == "external" or bool(parsed.scheme or parsed.netloc)
    if mode not in {"", "internal", "external"}:
        raise TemplateSecurityError("OOXML relationship target mode is invalid")
    if external:
        return True
    path = parsed.path
    if path.startswith(("/", "//")) or _DRIVE_RE.match(path):
        raise TemplateSecurityError("OOXML package contains an absolute relationship target")
    source_directory = _relationship_source_directory(relationship_part)
    resolved = posixpath.normpath(posixpath.join(source_directory, path))
    if resolved in {"", ".", ".."} or resolved.startswith("../"):
        raise TemplateSecurityError("OOXML relationship target escapes the package root")
    return False


def _inspect_archive(
    archive: zipfile.ZipFile,
    *,
    kind: str,
    policy: TemplatePolicy,
) -> _ArchiveInspection:
    try:
        infos = tuple(archive.infolist())
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise TemplateFormatError("Template is not a readable OOXML ZIP package") from exc
    if not infos or len(infos) > policy.max_archive_entries:
        raise TemplateSecurityError("OOXML package entry count exceeds the configured limit")

    by_name: dict[str, zipfile.ZipInfo] = {}
    seen_casefold: set[str] = set()
    total_uncompressed = 0
    total_compressed = 0
    for info in infos:
        name = _normalise_member_name(info.filename)
        folded = name.casefold()
        if folded in seen_casefold:
            raise TemplateSecurityError("OOXML package contains duplicate or case-conflicting members")
        seen_casefold.add(folded)
        by_name[name] = info

        unix_mode = info.external_attr >> 16
        if unix_mode and stat.S_ISLNK(unix_mode):
            raise TemplateSecurityError("OOXML package must not contain symbolic links")
        if info.flag_bits & 0x1:
            raise TemplateSecurityError("Encrypted OOXML package members are not supported")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise TemplateSecurityError("OOXML package uses an unsupported compression method")
        if info.file_size < 0 or info.compress_size < 0:
            raise TemplateSecurityError("OOXML package contains invalid member sizes")
        if info.file_size > policy.max_entry_uncompressed_bytes:
            raise TemplateSecurityError("An OOXML package member exceeds the expansion limit")
        ratio = info.file_size / max(info.compress_size, 1)
        if info.file_size and ratio > policy.max_compression_ratio:
            raise TemplateSecurityError("An OOXML package member has an unsafe compression ratio")
        total_uncompressed += info.file_size
        total_compressed += info.compress_size

    if total_uncompressed > policy.max_archive_uncompressed_bytes:
        raise TemplateSecurityError("OOXML package expansion exceeds the configured limit")
    if total_uncompressed and total_uncompressed / max(total_compressed, 1) > policy.max_compression_ratio:
        raise TemplateSecurityError("OOXML package has an unsafe aggregate compression ratio")

    required = {"[Content_Types].xml", "_rels/.rels"}
    required.add("word/document.xml" if kind == "docx" else "xl/workbook.xml")
    if not required.issubset(by_name):
        raise TemplateFormatError("OOXML package is missing required document parts")

    content_types = _read_member(archive, by_name["[Content_Types].xml"], policy)
    content_types_lower = content_types.lower()
    expected = _DOCX_MAIN_CONTENT_TYPE if kind == "docx" else _XLSX_MAIN_CONTENT_TYPE
    main_part = "/word/document.xml" if kind == "docx" else "/xl/workbook.xml"
    content_types_root = _parse_xml(content_types, "[Content_Types].xml")
    overrides = {
        node.attrib.get("PartName", ""): node.attrib.get("ContentType", "")
        for node in content_types_root.iter()
        if node.tag.rsplit("}", 1)[-1] == "Override"
    }
    if overrides.get(main_part, "").casefold() != expected.casefold():
        raise TemplateFormatError(f"OOXML package is not a supported {kind.upper()} document")

    lower_names = set(by_name)
    lower_names = {name.casefold() for name in lower_names}
    active_markers = (
        "vbaproject.bin",
        "vbadata.xml",
        "/activex/",
        "/embeddings/",
        "customui/",
        "_xmlsignatures/",
    )
    if any(any(marker in f"/{name}" for marker in active_markers) for name in lower_names):
        raise TemplateSecurityError("Macros, embedded active content, and signed packages are not accepted")
    if any(
        marker in content_types_lower
        for marker in (b"macroenabled", b"vbaproject", b"activex", b"oleobject")
    ):
        raise TemplateSecurityError("Macro-enabled or active OOXML content is not accepted")

    if kind == "xlsx" and any(
        name.startswith(("xl/externallinks/", "xl/querytables/"))
        or name in {"xl/connections.xml", "xl/webquery.xml"}
        for name in lower_names
    ):
        raise TemplateSecurityError("Spreadsheet external links and data connections are not accepted")

    for name, info in by_name.items():
        if not name.casefold().endswith(".rels"):
            continue
        relationships = _parse_xml(_read_member(archive, info, policy), name)
        for relation in relationships.iter():
            if relation.tag.rsplit("}", 1)[-1] != "Relationship":
                continue
            target = relation.attrib.get("Target", "")
            external = _validate_relationship_target(
                target,
                relation.attrib.get("TargetMode", ""),
                name,
            )
            if external and policy.reject_external_relationships:
                raise TemplateSecurityError("External OOXML relationships are not accepted")

    return _ArchiveInspection(infos=infos, by_name=by_name)


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, policy: TemplatePolicy) -> bytes:
    try:
        data = archive.read(info)
    except (OSError, EOFError, RuntimeError, zipfile.BadZipFile) as exc:
        raise TemplateFormatError(f"Unable to read OOXML part: {info.filename}") from exc
    if len(data) != info.file_size or len(data) > policy.max_entry_uncompressed_bytes:
        raise TemplateSecurityError("OOXML member size does not match its validated directory entry")
    return data


def _normalise_replacements(
    replacements: Mapping[str, object], policy: TemplatePolicy
) -> dict[str, str]:
    if not isinstance(replacements, Mapping):
        raise PlaceholderError("Replacement values must be supplied as a mapping")
    clean: dict[str, str] = {}
    total = 0
    for key, value in replacements.items():
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise PlaceholderError("Replacement keys must use letters, numbers, dots, dashes, or underscores")
        if value is None:
            rendered = ""
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (datetime, date)):
            rendered = value.isoformat()
        elif isinstance(value, Decimal):
            if not value.is_finite():
                raise PlaceholderError(f"Replacement value for {key!r} must be finite")
            rendered = format(value, "f")
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise PlaceholderError(f"Replacement value for {key!r} must be finite")
            rendered = str(value)
        elif isinstance(value, (str, int)) and not isinstance(value, bytes):
            rendered = str(value)
        else:
            raise PlaceholderError(f"Replacement value for {key!r} has an unsupported type")
        if _INVALID_XML_RE.search(rendered):
            raise PlaceholderError(f"Replacement value for {key!r} contains invalid XML characters")
        if len(rendered) > policy.max_replacement_chars:
            raise PlaceholderError(f"Replacement value for {key!r} exceeds the configured limit")
        total += len(rendered)
        if total > policy.max_total_replacement_chars:
            raise PlaceholderError("Replacement values exceed the aggregate configured limit")
        clean[key] = rendered
    return clean


def _text_nodes(container: ET.Element, qualified_text_tag: str) -> list[ET.Element]:
    return [node for node in container.iter(qualified_text_tag)]


def _matches_for_nodes(nodes: Sequence[ET.Element]) -> tuple[str, list[re.Match[str]]]:
    combined = "".join(node.text or "" for node in nodes)
    return combined, list(_PLACEHOLDER_RE.finditer(combined))


def _set_text(node: ET.Element, value: str) -> None:
    node.text = value
    if value[:1].isspace() or value[-1:].isspace():
        node.set(_XML_SPACE, "preserve")
    else:
        node.attrib.pop(_XML_SPACE, None)


def _replace_across_nodes(
    nodes: Sequence[ET.Element],
    matches: Sequence[re.Match[str]],
    replacements: Mapping[str, str],
) -> None:
    texts = [node.text or "" for node in nodes]
    starts: list[int] = []
    ends: list[int] = []
    cursor = 0
    for text in texts:
        starts.append(cursor)
        cursor += len(text)
        ends.append(cursor)

    for match in reversed(matches):
        start_index = bisect.bisect_right(ends, match.start())
        end_index = bisect.bisect_right(ends, match.end() - 1)
        if start_index >= len(texts) or end_index >= len(texts):
            raise TemplateFormatError("Placeholder text could not be mapped to OOXML runs")
        start_offset = match.start() - starts[start_index]
        end_offset = match.end() - starts[end_index]
        replacement = replacements[match.group(1)]
        if start_index == end_index:
            texts[start_index] = (
                texts[start_index][:start_offset] + replacement + texts[start_index][end_offset:]
            )
        else:
            texts[start_index] = texts[start_index][:start_offset] + replacement
            for index in range(start_index + 1, end_index):
                texts[index] = ""
            texts[end_index] = texts[end_index][end_offset:]

    for node, text in zip(nodes, texts, strict=True):
        _set_text(node, text)


def _docx_text_parts(names: Sequence[str]) -> tuple[str, ...]:
    patterns = (
        re.compile(r"^word/document\.xml$"),
        re.compile(r"^word/(?:header|footer)\d+\.xml$"),
        re.compile(r"^word/(?:footnotes|endnotes|comments)\.xml$"),
        re.compile(r"^word/glossary/document\.xml$"),
    )
    return tuple(name for name in names if any(pattern.fullmatch(name) for pattern in patterns))


def _collect_docx_containers(root: ET.Element) -> list[list[ET.Element]]:
    paragraph_tag = f"{{{_WORD_NS}}}p"
    text_tag = f"{{{_WORD_NS}}}t"
    containers: list[list[ET.Element]] = []
    for paragraph in root.iter(paragraph_tag):
        nodes = _text_nodes(paragraph, text_tag)
        if nodes:
            containers.append(nodes)
    return containers


def _collect_xlsx_containers(part_name: str, root: ET.Element) -> list[list[ET.Element]]:
    text_tag = f"{{{_SHEET_NS}}}t"
    if part_name == "xl/sharedStrings.xml":
        item_tag = f"{{{_SHEET_NS}}}si"
        return [nodes for item in root.iter(item_tag) if (nodes := _text_nodes(item, text_tag))]
    inline_tag = f"{{{_SHEET_NS}}}is"
    return [nodes for inline in root.iter(inline_tag) if (nodes := _text_nodes(inline, text_tag))]


def _validate_spreadsheet_formulas(root: ET.Element, part_name: str) -> None:
    for node in root.iter():
        local_name = node.tag.rsplit("}", 1)[-1]
        if local_name not in {"f", "definedName"}:
            continue
        formula = node.text or ""
        if _PLACEHOLDER_RE.search(formula):
            raise TemplateSecurityError(
                f"Placeholders are not allowed inside spreadsheet formulas ({part_name})"
            )
        if _DANGEROUS_FORMULA_RE.search(formula) or _EXTERNAL_FORMULA_RE.search(formula):
            raise TemplateSecurityError(f"Potentially external spreadsheet formula rejected ({part_name})")


def _expanded_namespace(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith("{") or "}" not in value:
        return None
    return value[1:].split("}", 1)[0]


def _serialise_xml(root: ET.Element, namespaces: Sequence[tuple[str, str]]) -> bytes:
    # ElementTree otherwise renames or drops namespace aliases.  In real Office
    # files aliases are also referenced by values such as mc:Ignorable, so the
    # original declarations must survive even when they occur nowhere in a tag.
    used_uris: set[str] = set()
    for node in root.iter():
        uri = _expanded_namespace(node.tag)
        if uri:
            used_uris.add(uri)
        for attribute in node.attrib:
            uri = _expanded_namespace(attribute)
            if uri:
                used_uris.add(uri)

    selected_prefixes: dict[str, str] = {}
    for prefix, uri in namespaces:
        if uri not in used_uris or uri in selected_prefixes:
            continue
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            continue
        selected_prefixes[uri] = prefix

    declared_aliases: set[str] = set()
    for prefix, uri in namespaces:
        if selected_prefixes.get(uri) == prefix or prefix in declared_aliases:
            continue
        attribute = "xmlns" if not prefix else f"xmlns:{prefix}"
        root.set(attribute, uri)
        declared_aliases.add(prefix)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True, short_empty_elements=True)


def _render_package(
    content: bytes,
    replacements: Mapping[str, object],
    *,
    kind: str,
    source_filename: str,
    output_filename: str | None,
    policy: TemplatePolicy,
) -> RenderedTemplate:
    if not isinstance(content, bytes):
        raise TemplateFormatError("Template content must be bytes")
    if not content or len(content) > policy.max_input_bytes:
        raise TemplateSecurityError("Template input size exceeds the configured limit")
    if not content.startswith(b"PK\x03\x04"):
        raise TemplateFormatError("Template is not an OOXML ZIP package")
    suffix = ".docx" if kind == "docx" else ".xlsx"
    source_filename = _validate_simple_filename(source_filename, suffix)
    rendered_filename = _validate_simple_filename(output_filename or source_filename, suffix)
    clean_replacements = _normalise_replacements(replacements, policy)

    input_buffer = io.BytesIO(content)
    try:
        archive = zipfile.ZipFile(input_buffer, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise TemplateFormatError("Template is not a readable OOXML ZIP package") from exc

    with archive:
        inspection = _inspect_archive(archive, kind=kind, policy=policy)
        updates: dict[str, bytes] = {}
        all_matches: list[re.Match[str]] = []
        parsed_parts: list[
            tuple[str, ET.Element, tuple[tuple[str, str], ...], list[list[ET.Element]]]
        ] = []

        if kind == "docx":
            part_names = _docx_text_parts(tuple(inspection.by_name))
            for part_name in part_names:
                parsed = _parse_render_xml(
                    _read_member(archive, inspection.by_name[part_name], policy), part_name
                )
                containers = _collect_docx_containers(parsed.root)
                parsed_parts.append((part_name, parsed.root, parsed.namespaces, containers))
        else:
            part_names = tuple(
                name
                for name in inspection.by_name
                if name == "xl/sharedStrings.xml"
                or (name.startswith("xl/worksheets/") and name.endswith(".xml"))
            )
            formula_part_names = tuple(
                name
                for name in inspection.by_name
                if name.startswith("xl/") and name.endswith(".xml")
            )
            formula_roots: dict[str, _ParsedRenderPart] = {}
            for part_name in formula_part_names:
                parsed = _parse_render_xml(
                    _read_member(archive, inspection.by_name[part_name], policy), part_name
                )
                _validate_spreadsheet_formulas(parsed.root, part_name)
                formula_roots[part_name] = parsed
            for part_name in part_names:
                parsed = formula_roots.get(part_name)
                if parsed is None:
                    parsed = _parse_render_xml(
                        _read_member(archive, inspection.by_name[part_name], policy), part_name
                    )
                containers = _collect_xlsx_containers(part_name, parsed.root)
                parsed_parts.append((part_name, parsed.root, parsed.namespaces, containers))

        matched_names: list[str] = []
        matches_by_container: list[tuple[list[ET.Element], list[re.Match[str]]]] = []
        for _, _, _, containers in parsed_parts:
            for nodes in containers:
                _, matches = _matches_for_nodes(nodes)
                if matches:
                    all_matches.extend(matches)
                    matched_names.extend(match.group(1) for match in matches)
                    matches_by_container.append((nodes, matches))
        if len(all_matches) > policy.max_placeholders:
            raise PlaceholderError("Template placeholder count exceeds the configured limit")
        missing = sorted(set(matched_names).difference(clean_replacements))
        if missing:
            raise MissingPlaceholderError(missing)

        for nodes, matches in matches_by_container:
            _replace_across_nodes(nodes, matches, clean_replacements)
        for part_name, root, namespaces, _ in parsed_parts:
            updates[part_name] = _serialise_xml(root, namespaces)

        output = io.BytesIO()
        try:
            with zipfile.ZipFile(output, "w", allowZip64=False) as rendered_archive:
                rendered_archive.comment = archive.comment
                for info in inspection.infos:
                    name = _normalise_member_name(info.filename)
                    data = updates.get(name)
                    if data is None:
                        data = _read_member(archive, info, policy)
                    rendered_archive.writestr(copy.copy(info), data)
                    if output.tell() > policy.max_output_bytes:
                        raise TemplateSecurityError("Rendered template exceeds the configured output limit")
        except TemplateError:
            raise
        except (OSError, RuntimeError, ValueError, zipfile.LargeZipFile) as exc:
            raise TemplateFormatError("Unable to produce a valid rendered OOXML package") from exc

    rendered_content = output.getvalue()
    if not rendered_content or len(rendered_content) > policy.max_output_bytes:
        raise TemplateSecurityError("Rendered template exceeds the configured output limit")
    media_type = DOCX_MEDIA_TYPE if kind == "docx" else XLSX_MEDIA_TYPE
    return RenderedTemplate(
        content=rendered_content,
        filename=rendered_filename,
        media_type=media_type,
        replaced_keys=tuple(sorted(set(matched_names))),
        replacement_count=len(all_matches),
        sha256=hashlib.sha256(rendered_content).hexdigest(),
    )


def render_docx_template(
    content: bytes,
    replacements: Mapping[str, object],
    *,
    source_filename: str = "template.docx",
    output_filename: str | None = None,
    policy: TemplatePolicy = DEFAULT_TEMPLATE_POLICY,
) -> RenderedTemplate:
    """Validate and render a DOCX template without evaluating executable syntax."""

    return _render_package(
        content,
        replacements,
        kind="docx",
        source_filename=source_filename,
        output_filename=output_filename,
        policy=policy,
    )


def render_xlsx_template(
    content: bytes,
    replacements: Mapping[str, object],
    *,
    source_filename: str = "template.xlsx",
    output_filename: str | None = None,
    policy: TemplatePolicy = DEFAULT_TEMPLATE_POLICY,
) -> RenderedTemplate:
    """Validate and render XLSX shared/inline text while leaving formulas untouched."""

    return _render_package(
        content,
        replacements,
        kind="xlsx",
        source_filename=source_filename,
        output_filename=output_filename,
        policy=policy,
    )


def autofill_docx(
    content: bytes,
    replacements: Mapping[str, object],
    *,
    source_filename: str = "template.docx",
    policy: TemplatePolicy = DEFAULT_TEMPLATE_POLICY,
) -> bytes:
    """Return only the rendered DOCX bytes for simple in-memory integrations."""

    return render_docx_template(
        content, replacements, source_filename=source_filename, policy=policy
    ).content


def autofill_xlsx(
    content: bytes,
    replacements: Mapping[str, object],
    *,
    source_filename: str = "template.xlsx",
    policy: TemplatePolicy = DEFAULT_TEMPLATE_POLICY,
) -> bytes:
    """Return only the rendered XLSX bytes for simple in-memory integrations."""

    return render_xlsx_template(
        content, replacements, source_filename=source_filename, policy=policy
    ).content


def export_rendered_template(
    rendered: RenderedTemplate,
    export_directory: str | os.PathLike[str],
    *,
    filename: str | None = None,
) -> Path:
    """Create a private export file exclusively beneath an existing trusted directory.

    The leaf name is always a single validated component.  Existing files and
    symlinks are never followed or overwritten.
    """

    if not isinstance(rendered, RenderedTemplate):
        raise TemplateExportError("A validated RenderedTemplate is required for export")
    suffix = ".docx" if rendered.media_type == DOCX_MEDIA_TYPE else ".xlsx"
    leaf_name = _validate_simple_filename(filename or rendered.filename, suffix)
    try:
        root = Path(export_directory).resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise TemplateExportError("Export directory does not exist or cannot be resolved") from exc
    if not root.is_dir():
        raise TemplateExportError("Export destination must be an existing directory")

    directory_flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        directory_flags |= os.O_DIRECTORY
    file_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        file_flags |= os.O_NOFOLLOW

    directory_fd: int | None = None
    file_fd: int | None = None
    created = False
    try:
        directory_fd = os.open(root, directory_flags)
        file_fd = os.open(leaf_name, file_flags, 0o600, dir_fd=directory_fd)
        created = True
        with os.fdopen(file_fd, "wb", closefd=True) as handle:
            file_fd = None
            handle.write(rendered.content)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise TemplateExportError("Export destination already exists") from exc
    except OSError as exc:
        if created and directory_fd is not None:
            try:
                os.unlink(leaf_name, dir_fd=directory_fd)
            except OSError:
                pass
        raise TemplateExportError("Unable to write template export safely") from exc
    finally:
        if file_fd is not None:
            os.close(file_fd)
        if directory_fd is not None:
            os.close(directory_fd)
    return root / leaf_name


def export_docx_template(
    content: bytes,
    replacements: Mapping[str, object],
    export_directory: str | os.PathLike[str],
    *,
    output_filename: str,
    source_filename: str = "template.docx",
    policy: TemplatePolicy = DEFAULT_TEMPLATE_POLICY,
) -> Path:
    """Render and exclusively export a DOCX beneath ``export_directory``."""

    rendered = render_docx_template(
        content,
        replacements,
        source_filename=source_filename,
        output_filename=output_filename,
        policy=policy,
    )
    return export_rendered_template(rendered, export_directory)


def export_xlsx_template(
    content: bytes,
    replacements: Mapping[str, object],
    export_directory: str | os.PathLike[str],
    *,
    output_filename: str,
    source_filename: str = "template.xlsx",
    policy: TemplatePolicy = DEFAULT_TEMPLATE_POLICY,
) -> Path:
    """Render and exclusively export an XLSX beneath ``export_directory``."""

    rendered = render_xlsx_template(
        content,
        replacements,
        source_filename=source_filename,
        output_filename=output_filename,
        policy=policy,
    )
    return export_rendered_template(rendered, export_directory)
