from __future__ import annotations

import io
import re
from dataclasses import dataclass
from html import unescape


@dataclass(frozen=True)
class DocumentPageText:
    source_document: str
    page_number: int
    text: str
    extraction_method: str


@dataclass(frozen=True)
class ExtractedClause:
    clause_id: str
    requirement_type: str
    label: str
    source_text: str
    source_document: str
    page_reference: str
    severity: str
    canonical_document: str
    threshold_inr: int = 0
    period: str = ""
    confidence: int = 0
    evidence_needed: tuple[str, ...] = ()


AMOUNT_MULTIPLIERS = {
    "crore": 10_000_000,
    "crores": 10_000_000,
    "cr": 10_000_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "thousand": 1_000,
}

CLAUSE_PATTERNS = [
    {
        "requirement_type": "financial_turnover",
        "label": "Turnover threshold",
        "canonical_document": "turnover",
        "aliases": ("turnover", "annual turnover", "financial turnover", "average annual turnover"),
        "severity": "critical",
        "evidence_needed": ("CA turnover certificate", "Audited financial statements", "ITR acknowledgement"),
    },
    {
        "requirement_type": "technical_eligibility",
        "label": "Similar work threshold",
        "canonical_document": "experience",
        "aliases": ("similar work", "similar works", "work order", "completion certificate", "past performance", "executed"),
        "severity": "critical",
        "evidence_needed": ("Work order", "Completion certificate", "Client performance certificate"),
    },
    {
        "requirement_type": "emd_tender_fee",
        "label": "EMD / bid security",
        "canonical_document": "emd",
        "aliases": ("emd", "earnest money", "bid security", "tender fee", "processing fee"),
        "severity": "critical",
        "evidence_needed": ("EMD payment proof", "Bid security instrument", "Tender fee receipt"),
    },
    {
        "requirement_type": "statutory_registration",
        "label": "GST registration",
        "canonical_document": "gst",
        "aliases": ("gst", "goods and services tax"),
        "severity": "critical",
        "evidence_needed": ("GST registration certificate",),
    },
    {
        "requirement_type": "statutory_registration",
        "label": "PAN card",
        "canonical_document": "pan",
        "aliases": ("pan card", "permanent account number"),
        "severity": "critical",
        "evidence_needed": ("PAN card",),
    },
    {
        "requirement_type": "statutory_registration",
        "label": "EPFO registration",
        "canonical_document": "epfo",
        "aliases": ("epfo", "epf registration", "provident fund"),
        "severity": "critical",
        "evidence_needed": ("EPFO registration", "Latest EPF challan"),
    },
    {
        "requirement_type": "statutory_registration",
        "label": "ESIC registration",
        "canonical_document": "esic",
        "aliases": ("esic", "esi registration", "employee state insurance"),
        "severity": "critical",
        "evidence_needed": ("ESIC registration", "Latest ESIC challan"),
    },
    {
        "requirement_type": "document_pack",
        "label": "Authorization / power of attorney",
        "canonical_document": "authorization",
        "aliases": ("power of attorney", "authorised signatory", "authorized signatory", "board resolution"),
        "severity": "critical",
        "evidence_needed": ("Power of attorney", "Board resolution", "Authorized signatory letter"),
    },
    {
        "requirement_type": "document_pack",
        "label": "Bank details / cancelled cheque",
        "canonical_document": "bank",
        "aliases": ("cancelled cheque", "cancel cheque", "bank details", "ifsc"),
        "severity": "critical",
        "evidence_needed": ("Cancelled cheque", "Bank account proof"),
    },
    {
        "requirement_type": "document_pack",
        "label": "Affidavit / undertaking",
        "canonical_document": "affidavit",
        "aliases": ("affidavit", "undertaking", "declaration"),
        "severity": "critical",
        "evidence_needed": ("Signed undertaking", "Notarized affidavit"),
    },
    {
        "requirement_type": "document_pack",
        "label": "Non-blacklisting declaration",
        "canonical_document": "blacklisting",
        "aliases": ("blacklisted", "blacklisting", "debarred", "not blacklisted"),
        "severity": "critical",
        "evidence_needed": ("Non-blacklisting declaration",),
    },
    {
        "requirement_type": "document_pack",
        "label": "OEM authorization / MAF",
        "canonical_document": "oem authorization",
        "aliases": ("oem authorization", "manufacturer authorization", "maf"),
        "severity": "critical",
        "evidence_needed": ("OEM authorization", "Manufacturer authorization form"),
    },
    {
        "requirement_type": "joint_venture",
        "label": "JV / consortium clause",
        "canonical_document": "",
        "aliases": ("joint venture", "consortium", "jv"),
        "severity": "critical",
        "evidence_needed": ("JV agreement", "Consortium agreement"),
    },
    {
        "requirement_type": "portal_rule",
        "label": "Signing / upload rule",
        "canonical_document": "dsc",
        "aliases": ("digital signature", "dsc", "signed and stamped", "file size", "upload"),
        "severity": "secondary",
        "evidence_needed": ("DSC", "Signed documents", "Stamped documents"),
    },
]


def clean_text(value: str) -> str:
    value = unescape(value or "")
    value = value.replace("\xa0", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def alias_present(text: str, alias: str) -> bool:
    normalized_alias = normalize(alias)
    if not normalized_alias:
        return False
    if " " not in normalized_alias and len(normalized_alias) <= 3:
        return normalized_alias in set(text.split())
    return normalized_alias in text


def extract_pages_from_bytes(filename: str, content: bytes, media_type: str = "") -> list[DocumentPageText]:
    lower_name = filename.lower()
    media = (media_type or "").lower()
    if lower_name.endswith(".pdf") or "pdf" in media:
        return extract_pdf_pages(filename, content)

    if lower_name.endswith((".txt", ".html", ".htm", ".csv")) or media.startswith("text/"):
        text = clean_text(content.decode("utf-8", errors="replace"))
        return [DocumentPageText(filename, 1, text, "plain_text")]

    return []


def extract_pdf_pages(filename: str, content: bytes) -> list[DocumentPageText]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return []

    try:
        reader = PdfReader(io.BytesIO(content))
    except Exception:
        return []

    pages: list[DocumentPageText] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = clean_text(page.extract_text() or "")
        except Exception:
            text = ""
        if text:
            pages.append(DocumentPageText(filename, index, text, "pypdf"))
    return pages


def sentence_candidates(page: DocumentPageText) -> list[str]:
    text = re.sub(r"\s+", " ", page.text)
    text = re.sub(r"\bRs\.\s*", "Rs ", text, flags=re.IGNORECASE)
    chunks = re.split(r"(?<=[.;:])\s+|\n+|(?<=\))\s+(?=[a-zA-Z]{1,4}\))", text)
    candidates = []
    for chunk in chunks:
        value = clean_text(chunk)
        if len(value) < 18:
            continue
        if len(value) > 900:
            value = value[:900]
        candidates.append(value)
    return candidates


def parse_inr_amount(text: str) -> int:
    value = text.replace(",", "")
    amount_patterns = [
        r"(?:rs\.?|inr|₹)\s*([0-9]+(?:\.[0-9]+)?)\s*(crores?|cr|lakhs?|lacs?|thousand)?",
        r"([0-9]+(?:\.[0-9]+)?)\s*(crores?|cr|lakhs?|lacs?)",
    ]
    for pattern in amount_patterns:
        match = re.search(pattern, value, flags=re.IGNORECASE)
        if not match:
            continue
        amount = float(match.group(1))
        unit = (match.group(2) or "").lower()
        multiplier = AMOUNT_MULTIPLIERS.get(unit, 1)
        return round(amount * multiplier)
    return 0


def parse_period(text: str) -> str:
    match = re.search(
        r"(last|preceding|previous)\s+([0-9]+|one|two|three|four|five|six|seven)\s+(financial\s+)?years?",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        return match.group(0)
    match = re.search(r"within\s+last\s+([0-9]+)\s+years?", text, flags=re.IGNORECASE)
    return match.group(0) if match else ""


def clause_confidence(source_text: str, threshold_inr: int, canonical_document: str) -> int:
    confidence = 70
    if threshold_inr:
        confidence += 14
    if canonical_document:
        confidence += 8
    if len(source_text) >= 60:
        confidence += 5
    return min(confidence, 95)


def extract_clauses_from_pages(pages: list[DocumentPageText], max_clauses: int = 80) -> list[ExtractedClause]:
    clauses: list[ExtractedClause] = []
    seen: set[tuple[str, str, str, int]] = set()

    for page in pages:
        for sentence in sentence_candidates(page):
            normalized = normalize(sentence)
            for pattern in CLAUSE_PATTERNS:
                aliases = pattern["aliases"]
                if not any(alias_present(normalized, alias) for alias in aliases):
                    continue
                threshold = parse_inr_amount(sentence)
                period = parse_period(sentence)
                key = (
                    str(pattern["requirement_type"]),
                    str(pattern["canonical_document"] or pattern["label"]),
                    normalize(sentence)[:140],
                    page.page_number,
                )
                if key in seen:
                    continue
                seen.add(key)
                clauses.append(
                    ExtractedClause(
                        clause_id=f"CLAUSE-{len(clauses) + 1:03d}",
                        requirement_type=str(pattern["requirement_type"]),
                        label=str(pattern["label"]),
                        source_text=sentence,
                        source_document=page.source_document,
                        page_reference=f"{page.source_document}#page={page.page_number}",
                        severity=str(pattern["severity"]),
                        canonical_document=str(pattern["canonical_document"]),
                        threshold_inr=threshold,
                        period=period,
                        confidence=clause_confidence(sentence, threshold, str(pattern["canonical_document"])),
                        evidence_needed=tuple(pattern["evidence_needed"]),
                    )
                )
            if len(clauses) >= max_clauses:
                return clauses
    return clauses


def clauses_to_required_documents(clauses: list[ExtractedClause]) -> str:
    labels = []
    for clause in clauses:
        label = clause.label
        if clause.threshold_inr:
            label = f"{label} >= INR {clause.threshold_inr}"
        if clause.page_reference:
            label = f"{label} [{clause.page_reference}]"
        labels.append(label)
    return " | ".join(dict.fromkeys(labels))
