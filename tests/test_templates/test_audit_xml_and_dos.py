"""Targeted regression tests for AUD-001 (XML correctness) and AUD-002 (ReDoS & filter DoS)."""

import io
import time
import tracemalloc
import zipfile
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from docx import Document
from docxtpl import DocxTemplate, Listing, RichText, RichTextParagraph
from lxml import etree

from apps.core.template_security import (
    MAX_FILTER_CHAIN_DEPTH,
    MAX_JINJA_EXPRESSION_LENGTH,
    MAX_JINJA_EXPRESSIONS,
    MAX_REPLACE_FILTERS_PER_EXPR,
    MAX_XML_TEXT_FRAGMENT_LENGTH,
    TemplateSecurityError,
    extract_docx_jinja_sources,
    render_docx_safely,
)
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.models import BatchStatus, GenerationDocumentStatus
from apps.generation.services import DocumentGenerationService, GenerationError
from apps.mapping.services import MappingService
from apps.templates_manager.services import (
    TemplateInspectionService,
    TemplateService,
    TemplateValidationError,
)
from tests.conftest import make_docx_bytes, make_uploaded_csv


def _assert_all_docx_xml_strictly_valid(docx_bytes: bytes) -> None:
    """Parses every XML/rels part in a DOCX archive strictly (recover=False)."""
    strict_parser = etree.XMLParser(resolve_entities=False, recover=False)
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
        for name in zf.namelist():
            if name.endswith((".xml", ".rels")):
                etree.fromstring(zf.read(name), parser=strict_parser)


def _build_complex_template_docx() -> bytes:
    """Builds a DOCX containing body, table, header, footer, footnote, and core property tags."""
    doc = Document()
    doc.add_paragraph("Компания: {{ company }}")
    doc.add_paragraph("Фрагмент: {{ html_fragment }}")
    doc.add_paragraph("Фильтр upper: {{ company | upper }}")
    doc.add_paragraph("Фильтр trim: {{ padded | trim }}")
    doc.add_paragraph("Фильтр replace: {{ company | replace('&', 'и') }}")
    doc.add_paragraph("Фильтр default: {{ missing_val | default('N/A & <ok>', true) }}")
    doc.add_paragraph("Фильтр d: {{ empty_val | d('Пусто & <0>', true) }}")
    doc.add_paragraph("RichText: {{r rich_val }}")
    doc.add_paragraph("{{p rich_para }}")
    doc.add_paragraph("Listing: {{ listing_val }}")

    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Контрагент"
    table.cell(0, 1).text = "{{ company }}"

    doc.sections[0].header.paragraphs[0].text = "Шапка: {{ header_company }}"
    doc.sections[0].footer.paragraphs[0].text = "Подвал: {{ footer_company }}"
    doc.core_properties.title = "Договор: {{ company }}"

    base_buf = io.BytesIO()
    doc.save(base_buf)

    out_buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(base_buf.getvalue()), "r") as zin,
        zipfile.ZipFile(out_buf, "w") as zout,
    ):
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.replace(
                    b"</Types>",
                    (
                        b'<Override PartName="/word/footnotes.xml" '
                        b'ContentType="application/vnd.openxmlformats-officedocument'
                        b'.wordprocessingml.footnotes+xml"/></Types>'
                    ),
                )
            elif item.filename == "word/_rels/document.xml.rels":
                data = data.replace(
                    b"</Relationships>",
                    (
                        b'<Relationship Id="rId99" '
                        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" '
                        b'Target="footnotes.xml"/></Relationships>'
                    ),
                )
            zout.writestr(item, data)

        footnotes_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:footnote w:id="1"><w:p><w:r><w:t>Сноска: {{ footnote_company }}</w:t></w:r></w:p></w:footnote>'
            "</w:footnotes>"
        )
        zout.writestr("word/footnotes.xml", footnotes_xml.encode("utf-8"))
    return out_buf.getvalue()


def test_aud001_xml_special_chars_filters_richtext_and_wordprocessingml_preserved():
    """AUD-001: Ordinary strings with &, <, >, Cyrillic, HTML, filters, and RichText preserve exact text."""
    template_bytes = _build_complex_template_docx()
    company_val = "ООО «Техно & Сервис» <№1>"
    html_val = "AT&T <script>alert(1)</script>"
    header_val = "Johnson & Johnson <HQ>"
    footer_val = "A < B & C > D"
    footnote_val = "Примечание & <ссылка>"
    rt = RichText("Важно: ", bold=True)
    rt.add("R&D <dept>", italic=True, color="FF0000")
    rtp = RichTextParagraph("Абзац RichText & <тег>")
    lst = Listing("Строка 1 & <1>\nСтрока 2 > 0")

    out_stream = render_docx_safely(
        io.BytesIO(template_bytes),
        {
            "company": company_val,
            "html_fragment": html_val,
            "padded": "  <Пробелы & Тест>  ",
            "empty_val": "",
            "header_company": header_val,
            "footer_company": footer_val,
            "footnote_company": footnote_val,
            "rich_val": rt,
            "rich_para": rtp,
            "listing_val": lst,
        },
    )
    out_bytes = out_stream.getvalue()
    _assert_all_docx_xml_strictly_valid(out_bytes)

    rendered = Document(io.BytesIO(out_bytes))
    texts = [p.text for p in rendered.paragraphs]

    assert texts[0] == f"Компания: {company_val}"
    assert texts[1] == f"Фрагмент: {html_val}"
    assert texts[2] == f"Фильтр upper: {company_val.upper()}"
    assert texts[3] == "Фильтр trim: <Пробелы & Тест>"
    assert texts[4] == "Фильтр replace: ООО «Техно и Сервис» <№1>"
    assert texts[5] == "Фильтр default: N/A & <ok>"
    assert texts[6] == "Фильтр d: Пусто & <0>"

    # RichText and RichTextParagraph preserve WordprocessingML runs & styling
    assert texts[7] == "RichText: Важно: R&D <dept>"
    styled_runs = [(r.text, r.bold, r.italic) for r in rendered.paragraphs[7].runs]
    assert ("Важно: ", True, None) in styled_runs
    assert ("R&D <dept>", None, True) in styled_runs
    assert texts[8] == "Абзац RichText & <тег>"
    assert texts[9] == "Listing: Строка 1 & <1>\nСтрока 2 > 0"

    # Table, header, footer, core_properties, and footnotes preserve exact text without double-escaping
    assert rendered.tables[0].cell(0, 1).text == company_val
    assert rendered.sections[0].header.paragraphs[0].text == f"Шапка: {header_val}"
    assert rendered.sections[0].footer.paragraphs[0].text == f"Подвал: {footer_val}"
    assert rendered.core_properties.title == f"Договор: {company_val}"

    with zipfile.ZipFile(io.BytesIO(out_bytes), "r") as zf:
        footnotes_tree = etree.fromstring(zf.read("word/footnotes.xml"))
        footnote_text = "".join(footnotes_tree.itertext())
        assert footnote_text == f"Сноска: {footnote_val}"


def test_aud001_wordprocessingml_injection_is_neutralized():
    """AUD-001: User strings containing WordprocessingML tags cannot inject extra <w:r> elements."""
    payload = "foo</w:t></w:r><w:r><w:t>INJECTED_RUN</w:t></w:r><w:r><w:t>bar"
    template_bytes = make_docx_bytes(["{{ name }}"])

    out_stream = render_docx_safely(io.BytesIO(template_bytes), {"name": payload})
    out_bytes = out_stream.getvalue()
    _assert_all_docx_xml_strictly_valid(out_bytes)

    rendered = Document(io.BytesIO(out_bytes))
    assert len(rendered.paragraphs) == 1
    assert len(rendered.paragraphs[0].runs) == 1
    assert rendered.paragraphs[0].text == payload


@pytest.mark.django_db
def test_aud001_batch_generation_with_special_xml_chars_in_headers_and_body(
    admin_user, settings, tmp_path: Path
):
    """AUD-001: End-to-end batch generation with &, <, > in body, table, and header succeeds cleanly."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc = Document()
    doc.add_paragraph("Организация: {{ org_name }}")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "{{ org_name | upper }}"
    doc.sections[0].header.paragraphs[0].text = "{{ org_name }}"
    buf = io.BytesIO()
    doc.save(buf)

    doc_type = DocumentType.objects.create(name="Договор спецсимволов")
    tpl = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=SimpleUploadedFile("special.docx", buf.getvalue()),
        name="Спецсимволы",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="Компании",
        uploaded_file=make_uploaded_csv(
            "companies.csv",
            rows=[
                ["Компания"],
                ["ООО «Техно & Сервис» <VIP>"],
                ["Johnson & Johnson"],
            ],
        ),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг компаний",
        template=tpl,
        data_source=ds,
        rules_data=[
            {"template_variable": "org_name", "source_column": "Компания", "required": True}
        ],
        user=admin_user,
    )

    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(ds.records.order_by("row_number")),
        user=admin_user,
    )
    assert batch.status == BatchStatus.COMPLETED
    assert batch.successful_records == 2
    assert batch.failed_records == 0

    docs = list(batch.documents.order_by("id"))
    assert all(d.status == GenerationDocumentStatus.SUCCESS for d in docs)

    doc1_bytes = Path(docs[0].file.path).read_bytes()
    _assert_all_docx_xml_strictly_valid(doc1_bytes)
    parsed1 = Document(io.BytesIO(doc1_bytes))
    assert parsed1.paragraphs[0].text == "Организация: ООО «Техно & Сервис» <VIP>"
    assert parsed1.tables[0].cell(0, 0).text == "ООО «ТЕХНО & СЕРВИС» <VIP>"
    assert parsed1.sections[0].header.paragraphs[0].text == "ООО «Техно & Сервис» <VIP>"

    doc2_bytes = Path(docs[1].file.path).read_bytes()
    _assert_all_docx_xml_strictly_valid(doc2_bytes)
    parsed2 = Document(io.BytesIO(doc2_bytes))
    assert parsed2.sections[0].header.paragraphs[0].text == "Johnson & Johnson"


def test_aud002_malformed_delimiters_rejected_before_patch_xml_in_linear_time(monkeypatch):
    """AUD-002: Unclosed/nested Jinja delimiters are rejected quickly before docxtpl.patch_xml runs."""
    patch_called = False

    def _fail_if_called(self, src_xml: str) -> str:
        nonlocal patch_called
        patch_called = True
        raise AssertionError("docxtpl.patch_xml must not run on malformed/unbalanced XML")

    monkeypatch.setattr(DocxTemplate, "patch_xml", _fail_if_called)

    # Classic AUD-002 ReDoS payload: thousands of unclosed '{{ ' inside a single <w:t>
    redos_payload = "{{ " * 8000
    for bad_text in (
        redos_payload,
        "{{ unclosed_var",
        "{% unclosed_block",
        "{# unclosed_comment",
        "{{ nested {{ inner }} }}",
        "{{ mismatched %}",
        "}} stray_close",
    ):
        docx_bytes = make_docx_bytes([bad_text])
        t0 = time.perf_counter()
        with pytest.raises(TemplateValidationError):
            TemplateInspectionService.inspect_file(io.BytesIO(docx_bytes), filename="bad.docx")
        elapsed = time.perf_counter() - t0
        assert elapsed < 0.5
        assert patch_called is False

        with pytest.raises(GenerationError):
            DocumentGenerationService.render_template_to_stream(io.BytesIO(docx_bytes), {})
        assert patch_called is False

    # Split-node flood across > MAX_RAW_TAG_NODES_SPAN tags
    split_flood = make_docx_bytes([["{{"] + [""] * 140 + ["name", "}}"]])
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(io.BytesIO(split_flood), filename="split_flood.docx")
    assert patch_called is False


def test_aud002_oversized_fragments_and_expressions_rejected():
    """AUD-002: Oversized <w:t> fragments, oversized expressions, and excessive tag counts are rejected."""
    huge_fragment = make_docx_bytes(["A" * (MAX_XML_TEXT_FRAGMENT_LENGTH + 1)])
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(io.BytesIO(huge_fragment), filename="huge_frag.docx")

    oversized_expr = make_docx_bytes(["{{ " + "a" * (MAX_JINJA_EXPRESSION_LENGTH + 10) + " }}"])
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(
            io.BytesIO(oversized_expr), filename="huge_expr.docx"
        )

    too_many_exprs = make_docx_bytes(["{{ x }} " * (MAX_JINJA_EXPRESSIONS + 1)])
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(
            io.BytesIO(too_many_exprs), filename="many_exprs.docx"
        )

    # Direct extract_docx_jinja_sources check
    with pytest.raises(TemplateSecurityError):
        extract_docx_jinja_sources(DocxTemplate(io.BytesIO(oversized_expr)))


def test_aud002_chained_replace_amplification_blocked_without_memory_exhaustion():
    """AUD-002: Both excessive replace chains and runtime string amplification are blocked safely."""
    # 1. Excessive chained replace count in AST rejected at inspection and rendering
    excessive_chain = " | ".join(["replace('a', 'b')"] * (MAX_REPLACE_FILTERS_PER_EXPR + 1))
    chain_docx = make_docx_bytes([f"{{{{ name | {excessive_chain} }}}}"])
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(io.BytesIO(chain_docx), filename="chain.docx")
    with pytest.raises(GenerationError):
        DocumentGenerationService.render_template_to_stream(io.BytesIO(chain_docx), {"name": "aaa"})

    # 2. Excessive general filter chain depth rejected at AST level
    deep_filters = " | ".join(["trim"] * (MAX_FILTER_CHAIN_DEPTH + 1))
    deep_docx = make_docx_bytes([f"{{{{ name | {deep_filters} }}}}"])
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(io.BytesIO(deep_docx), filename="deep_filters.docx")

    # 3. Two-step exponential amplification (passes AST count limit, blocked BEFORE allocating huge string)
    s50 = "a" * 50
    s2000 = "a" * 2000
    # 50 * 2000 = 100,000 -> second replace would allocate 200,000,000 chars (~200 MB) if unchecked
    amp_docx = make_docx_bytes(
        [f"{{{{ seed | replace('a', '{s2000}') | replace('a', '{s2000}') }}}}"]
    )
    tracemalloc.start()
    try:
        with pytest.raises(GenerationError):
            DocumentGenerationService.render_template_to_stream(io.BytesIO(amp_docx), {"seed": s50})
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 15 * 1024 * 1024

    # 4. Empty-needle replace amplification also blocked before allocation
    empty_needle_docx = make_docx_bytes([f"{{{{ seed | replace('', '{s2000}') }}}}"])
    with pytest.raises(GenerationError):
        DocumentGenerationService.render_template_to_stream(
            io.BytesIO(empty_needle_docx), {"seed": "a" * 60}
        )


def test_aud002_normal_templates_with_allowed_replace_chains_work():
    """AUD-002: Normal templates with legitimate split runs and chained replace filters still render."""
    normal_docx = make_docx_bytes(
        [
            ["{{ ", "full_name", " | trim | upper }}"],
            "Код: {{ code | replace('-', '_') | replace(' ', '') }}",
        ]
    )
    vars_found = TemplateInspectionService.inspect_file(io.BytesIO(normal_docx), filename="ok.docx")
    assert vars_found == ["code", "full_name"]

    out = render_docx_safely(
        io.BytesIO(normal_docx),
        {"full_name": "  Иван Петров  ", "code": "AB-12 34"},
    )
    doc = Document(out)
    assert doc.paragraphs[0].text == "ИВАН ПЕТРОВ"
    assert doc.paragraphs[1].text == "Код: AB_1234"
