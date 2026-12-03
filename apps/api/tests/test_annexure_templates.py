from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from app.services.annexure_templates import (
    MissingPlaceholderError,
    TemplateExportError,
    TemplateFormatError,
    TemplatePolicy,
    TemplateSecurityError,
    autofill_docx,
    autofill_xlsx,
    export_docx_template,
    export_xlsx_template,
    render_docx_template,
    render_xlsx_template,
)


WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def _zip_package(parts: dict[str, bytes | str]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value.encode() if isinstance(value, str) else value)
    return output.getvalue()


def _docx_parts() -> dict[str, str]:
    return {
        "[Content_Types].xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="{CONTENT_TYPES_NS}">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""",
        "_rels/.rels": f"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="{REL_NS}">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>""",
        "word/document.xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="{WORD_NS}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" mc:Ignorable="w14"><w:body>
  <!--preserve-package-comment-->
  <w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Bidder: {{{{com</w:t></w:r><w:r><w:t>pany_name}}}}</w:t></w:r></w:p>
  <w:tbl><w:tblPr/><w:tr><w:tc><w:p><w:r><w:t>GST: {{{{ gst }}}}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
  <w:p><w:r><w:t>Repeated {{{{company_name}}}}</w:t></w:r></w:p>
</w:body></w:document>""",
    }


def _xlsx_parts() -> dict[str, str]:
    return {
        "[Content_Types].xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="{CONTENT_TYPES_NS}">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
</Types>""",
        "_rels/.rels": f"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="{REL_NS}">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""",
        "xl/workbook.xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="{SHEET_NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Annexure" sheetId="1" r:id="rId1"/></sheets>
</workbook>""",
        "xl/_rels/workbook.xml.rels": f"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="{REL_NS}">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>
</Relationships>""",
        "xl/sharedStrings.xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<sst xmlns="{SHEET_NS}" count="1" uniqueCount="1"><si>
  <r><rPr><b/></rPr><t>Vendor: {{{{com</t></r><r><t>pany_name}}}}</t></r>
</si></sst>""",
        "xl/worksheets/sheet1.xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="{SHEET_NS}"><sheetData><row r="1">
  <c r="A1" t="s"><v>0</v></c>
  <c r="A2" t="inlineStr"><is><r><t>Contact: {{{{con</t></r><r><t>tact}}}}</t></r></is></c>
  <c r="B1"><f>SUM(1,2)</f><v>3</v></c>
</row></sheetData></worksheet>""",
    }


def _read_zip_member(content: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return archive.read(name)


def test_docx_autofill_handles_split_runs_and_preserves_tables_and_run_formatting():
    source = _zip_package(_docx_parts())

    rendered = render_docx_template(
        source,
        {"company_name": "A & <B>", "gst": "27ABCDE1234F1Z5"},
        output_filename="filled.docx",
    )

    rendered_xml = _read_zip_member(rendered.content, "word/document.xml")
    root = ET.fromstring(rendered_xml)
    text = "".join(node.text or "" for node in root.iter(f"{{{WORD_NS}}}t"))
    assert "Bidder: A & <B>" in text
    assert "Repeated A & <B>" in text
    assert "GST: 27ABCDE1234F1Z5" in text
    assert len(list(root.iter(f"{{{WORD_NS}}}tbl"))) == 1
    assert len(list(root.iter(f"{{{WORD_NS}}}p"))) == 3
    assert len(list(root.iter(f"{{{WORD_NS}}}b"))) == 1
    assert b'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"' in rendered_xml
    assert b"preserve-package-comment" in rendered_xml
    assert rendered.filename == "filled.docx"
    assert rendered.replaced_keys == ("company_name", "gst")
    assert rendered.replacement_count == 3
    assert len(rendered.sha256) == 64


def test_docx_rejects_missing_values_traversal_macros_and_external_relationships():
    parts = _docx_parts()
    source = _zip_package(parts)
    with pytest.raises(MissingPlaceholderError) as missing:
        autofill_docx(source, {"gst": "value"})
    assert missing.value.missing == ("company_name",)

    traversal_parts = _docx_parts()
    traversal_parts["../outside.xml"] = "unsafe"
    with pytest.raises(TemplateSecurityError, match="traversing"):
        autofill_docx(_zip_package(traversal_parts), {"company_name": "A", "gst": "B"})

    macro_parts = _docx_parts()
    macro_parts["word/vbaProject.bin"] = "macro"
    with pytest.raises(TemplateSecurityError, match="Macros"):
        autofill_docx(_zip_package(macro_parts), {"company_name": "A", "gst": "B"})

    external_parts = _docx_parts()
    external_parts["word/_rels/document.xml.rels"] = f"""<Relationships xmlns="{REL_NS}">
      <Relationship Id="rId9" Type="hyperlink" Target="https://attacker.example/" TargetMode="External"/>
    </Relationships>"""
    with pytest.raises(TemplateSecurityError, match="External"):
        autofill_docx(_zip_package(external_parts), {"company_name": "A", "gst": "B"})


def test_docx_rejects_oversize_input_bad_extension_and_xml_controls():
    source = _zip_package(_docx_parts())
    policy = TemplatePolicy(max_input_bytes=len(source) - 1, max_output_bytes=len(source))
    with pytest.raises(TemplateSecurityError, match="input size"):
        autofill_docx(source, {"company_name": "A", "gst": "B"}, policy=policy)

    with pytest.raises(TemplateSecurityError, match="path"):
        autofill_docx(
            source,
            {"company_name": "A", "gst": "B"},
            source_filename="../template.docx",
        )
    with pytest.raises(TemplateFormatError, match=".docx"):
        autofill_docx(
            source,
            {"company_name": "A", "gst": "B"},
            source_filename="template.docm",
        )
    with pytest.raises(ValueError, match="invalid XML"):
        autofill_docx(source, {"company_name": "A\x00B", "gst": "B"})

    expanded_parts = _docx_parts()
    expanded_parts["word/media/padding.bin"] = "A" * 20_000
    expanded_source = _zip_package(expanded_parts)
    expansion_policy = TemplatePolicy(
        max_entry_uncompressed_bytes=4_096,
        max_archive_uncompressed_bytes=16_384,
    )
    with pytest.raises(TemplateSecurityError, match="expansion limit"):
        autofill_docx(
            expanded_source,
            {"company_name": "A", "gst": "B"},
            policy=expansion_policy,
        )


def test_docx_export_is_private_exclusive_and_rejects_output_traversal(tmp_path: Path):
    source = _zip_package(_docx_parts())
    replacements = {"company_name": "Tender Co", "gst": "GST-1"}

    path = export_docx_template(
        source,
        replacements,
        tmp_path,
        output_filename="annexure.docx",
    )

    assert path == tmp_path / "annexure.docx"
    assert path.read_bytes().startswith(b"PK")
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(TemplateExportError, match="already exists"):
        export_docx_template(
            source,
            replacements,
            tmp_path,
            output_filename="annexure.docx",
        )
    with pytest.raises(TemplateSecurityError, match="path"):
        export_docx_template(
            source,
            replacements,
            tmp_path,
            output_filename="../escape.docx",
        )
    assert not (tmp_path.parent / "escape.docx").exists()


def test_xlsx_autofill_handles_shared_and_inline_strings_without_formula_injection():
    source = _zip_package(_xlsx_parts())
    formula_like_value = '=WEBSERVICE("https://attacker.example")'

    rendered = render_xlsx_template(
        source,
        {"company_name": formula_like_value, "contact": "Procurement"},
    )

    shared_root = ET.fromstring(_read_zip_member(rendered.content, "xl/sharedStrings.xml"))
    shared_text = "".join(node.text or "" for node in shared_root.iter(f"{{{SHEET_NS}}}t"))
    sheet_root = ET.fromstring(_read_zip_member(rendered.content, "xl/worksheets/sheet1.xml"))
    inline_text = "".join(node.text or "" for node in sheet_root.iter(f"{{{SHEET_NS}}}t"))
    formulas = [node.text for node in sheet_root.iter(f"{{{SHEET_NS}}}f")]

    assert shared_text == f"Vendor: {formula_like_value}"
    assert inline_text == "Contact: Procurement"
    assert formulas == ["SUM(1,2)"]
    assert len(list(sheet_root.iter(f"{{{SHEET_NS}}}c"))) == 3
    assert rendered.replacement_count == 2


@pytest.mark.parametrize(
    "formula",
    [
        "{{company_name}}+1",
        'WEBSERVICE("https://attacker.example")',
        '_xlfn.WEBSERVICE("https://attacker.example")',
        "'[other.xlsx]Sheet 1'!A1",
        "cmd|' /C calc'!A0",
    ],
)
def test_xlsx_rejects_placeholders_and_external_behaviour_in_formulas(formula: str):
    parts = _xlsx_parts()
    parts["xl/worksheets/sheet1.xml"] = parts["xl/worksheets/sheet1.xml"].replace(
        "SUM(1,2)", formula
    )
    with pytest.raises(TemplateSecurityError, match="formula"):
        autofill_xlsx(
            _zip_package(parts),
            {"company_name": "Safe", "contact": "Buyer"},
        )


def test_xlsx_rejects_external_links_macros_and_wrong_file_type():
    external_parts = _xlsx_parts()
    external_parts["xl/_rels/workbook.xml.rels"] = external_parts[
        "xl/_rels/workbook.xml.rels"
    ].replace(
        "</Relationships>",
        '<Relationship Id="rId9" Type="externalLink" Target="https://example.invalid/book.xlsx" TargetMode="External"/></Relationships>',
    )
    with pytest.raises(TemplateSecurityError, match="External"):
        autofill_xlsx(
            _zip_package(external_parts),
            {"company_name": "Safe", "contact": "Buyer"},
        )

    macro_parts = _xlsx_parts()
    macro_parts["xl/vbaProject.bin"] = "macro"
    with pytest.raises(TemplateSecurityError, match="Macros"):
        autofill_xlsx(
            _zip_package(macro_parts),
            {"company_name": "Safe", "contact": "Buyer"},
        )

    with pytest.raises(TemplateFormatError, match=".xlsx"):
        autofill_xlsx(
            _zip_package(_xlsx_parts()),
            {"company_name": "Safe", "contact": "Buyer"},
            source_filename="annexure.xlsm",
        )


def test_xlsx_export_uses_the_same_exclusive_safe_path_contract(tmp_path: Path):
    source = _zip_package(_xlsx_parts())
    path = export_xlsx_template(
        source,
        {"company_name": "Tender Co", "contact": "Buyer"},
        tmp_path,
        output_filename="commercial-annexure.xlsx",
    )

    assert path == tmp_path / "commercial-annexure.xlsx"
    assert path.read_bytes().startswith(b"PK")
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(TemplateExportError, match="already exists"):
        export_xlsx_template(
            source,
            {"company_name": "Tender Co", "contact": "Buyer"},
            tmp_path,
            output_filename="commercial-annexure.xlsx",
        )
