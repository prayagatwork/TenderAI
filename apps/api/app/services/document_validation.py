from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.models import CompanyDocument
from app.services.clause_extraction import extract_pages_from_bytes


@dataclass(frozen=True)
class DocumentValidationResult:
    expected_type: str
    detected_type: str
    verdict: str
    confidence: int
    filename_score: int
    content_score: int
    signals: list[str]
    warnings: list[str]
    extracted_text_preview: str


DOCUMENT_TYPE_ALIASES = {
    "GST Registration": {
        "canonical": "gst",
        "aliases": ["gst", "goods and services tax", "gstin", "registration certificate", "taxpayer"],
    },
    "PAN Card": {
        "canonical": "pan",
        "aliases": ["pan", "permanent account number", "income tax department"],
    },
    "EPFO Registration": {
        "canonical": "epfo",
        "aliases": ["epfo", "epf", "provident fund", "employees provident"],
    },
    "ESIC Registration": {
        "canonical": "esic",
        "aliases": ["esic", "esi", "employee state insurance", "employees state insurance"],
    },
    "Experience Certificate": {
        "canonical": "experience",
        "aliases": ["experience", "completion certificate", "work order", "performance certificate", "similar work"],
    },
    "Turnover Certificate": {
        "canonical": "turnover",
        "aliases": ["turnover", "audited", "financial statement", "chartered accountant", "balance sheet", "itr"],
    },
    "Tender Acceptance Letter": {
        "canonical": "acceptance",
        "aliases": ["tender acceptance", "acceptance letter", "terms and conditions"],
    },
    "Affidavit Undertaking": {
        "canonical": "affidavit",
        "aliases": ["affidavit", "undertaking", "declaration", "notary", "notarized"],
    },
    "EMD Proof": {
        "canonical": "emd",
        "aliases": ["emd", "earnest money", "bid security", "challan", "demand draft", "neft", "rtgs"],
    },
    "Bank Details": {
        "canonical": "bank",
        "aliases": ["bank", "cancelled cheque", "ifsc", "account number"],
    },
    "ISO Certificate": {
        "canonical": "iso",
        "aliases": ["iso", "quality management", "9001"],
    },
}


def normalize(value: str) -> str:
    return " ".join("".join(char.lower() if char.isalnum() else " " for char in value or "").split())


def expected_aliases(document_type: str) -> tuple[str, list[str]]:
    doc_text = normalize(document_type)
    for label, config in DOCUMENT_TYPE_ALIASES.items():
        aliases = list(config["aliases"])
        if normalize(label) in doc_text or any(alias in doc_text for alias in aliases):
            return str(config["canonical"]), aliases
    tokens = [token for token in doc_text.split() if len(token) >= 3]
    return doc_text or "unknown", tokens


def score_text(text: str, aliases: list[str]) -> tuple[int, list[str]]:
    normalized = normalize(text)
    signals = [alias for alias in aliases if alias and alias in normalized]
    if not signals:
        return 0, []
    score = min(100, 46 + len(set(signals)) * 18)
    return score, sorted(set(signals))


def extract_document_text(path: Path, filename: str) -> tuple[str, list[str]]:
    if not path.exists() or not path.is_file():
        return "", ["Stored file is missing from local storage."]
    try:
        content = path.read_bytes()
    except Exception:
        return "", ["Stored file could not be read."]
    media_type = "application/pdf" if filename.lower().endswith(".pdf") else "text/plain" if filename.lower().endswith((".txt", ".csv", ".html", ".htm")) else ""
    pages = extract_pages_from_bytes(filename, content, media_type)
    if not pages:
        return "", ["No extractable text was found. Filename signals were still checked."]
    text = "\n".join(page.text for page in pages)
    return text[:12000], []


def detected_label_from_signals(signals: list[str]) -> str:
    signal_text = normalize(" ".join(signals))
    for label, config in DOCUMENT_TYPE_ALIASES.items():
        aliases = list(config["aliases"])
        if any(alias in signal_text for alias in aliases):
            return label
    return "Unknown"


def validate_company_document(document: CompanyDocument) -> DocumentValidationResult:
    expected_type, aliases = expected_aliases(document.document_type)
    filename_score, filename_signals = score_text(document.file_name, aliases)
    content_score = 0
    content_signals: list[str] = []
    warnings: list[str] = []
    extracted_text = ""

    if document.storage_path:
        extracted_text, extraction_warnings = extract_document_text(Path(document.storage_path), document.file_name)
        warnings.extend(extraction_warnings)
        content_score, content_signals = score_text(extracted_text, aliases)
    else:
        warnings.append("No uploaded file is attached; AI check used filename and metadata only.")

    all_signals = sorted(set(filename_signals + content_signals))
    weighted_score = max(filename_score, content_score)
    if content_score:
        weighted_score = min(100, round(content_score * 0.74 + filename_score * 0.26))
    elif filename_score:
        weighted_score = min(72, filename_score)

    if content_score >= 70:
        verdict = "matched"
    elif content_score and content_score < 46:
        verdict = "mismatch"
    elif filename_score >= 64:
        verdict = "filename_match"
    elif not document.storage_path:
        verdict = "needs_file"
    else:
        verdict = "needs_review"

    if not all_signals and document.storage_path:
        verdict = "needs_review"
        warnings.append("The stored file did not contain expected document signals.")

    preview = " ".join(extracted_text.split())[:420]
    return DocumentValidationResult(
        expected_type=expected_type,
        detected_type=detected_label_from_signals(all_signals),
        verdict=verdict,
        confidence=max(0, min(100, weighted_score)),
        filename_score=filename_score,
        content_score=content_score,
        signals=all_signals,
        warnings=warnings,
        extracted_text_preview=preview,
    )
