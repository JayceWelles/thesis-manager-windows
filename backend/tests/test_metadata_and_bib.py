"""Tests for PDF/DOCX metadata extraction and RIS / BibTeX / EndNote / NoteExpress / CSL-JSON bibliography import."""

from __future__ import annotations

import json

from tests.conftest import make_sample_docx, make_sample_pdf


def test_pdf_and_docx_metadata_extraction(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # Real PDF metadata + DOI + text extraction
    pdf_bytes = make_sample_pdf(
        title="Agile Network Governance in Urban China",
        author="Li Ming; Wang Fang",
        subject="Empirical study of rapid enterprise cyber governance mechanisms.",
    )
    r_pdf = c.post(
        "/api/v1/literature/upload",
        files={"file": ("agile_paper.pdf", pdf_bytes, "application/pdf")},
        headers=hdrs,
    )
    assert r_pdf.status_code == 201, r_pdf.text
    pdf_lit = r_pdf.json()
    assert pdf_lit["title"] == "Agile Network Governance in Urban China"
    assert "Li Ming" in pdf_lit["authors"]
    assert pdf_lit["doi"] == "10.1000/baoan.2025.001"
    assert pdf_lit["has_full_text"] is True

    # Real DOCX metadata + table text extraction
    docx_bytes = make_sample_docx()
    r_docx = c.post(
        "/api/v1/literature/upload",
        files={
            "file": (
                "临江区调研报告.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=hdrs,
    )
    assert r_docx.status_code == 201, r_docx.text
    docx_lit = r_docx.json()
    assert "临江区涉企网络生态敏捷治理" in docx_lit["title"]
    assert "李明华" in docx_lit["authors"]
    assert "临江" in docx_lit["keywords"]
    assert docx_lit["has_full_text"] is True
    assert docx_lit["csl_json"]["title"] == docx_lit["title"]


def test_bibliography_import_all_five_formats(auth_client):
    c = auth_client["client"]
    hdrs = auth_client["headers"]

    # 1. RIS
    ris_text = """TY  - JOUR
TI  - 优化营商环境视角下的政企协同敏捷治理
AU  - 陈明
AU  - 林海
PY  - 2024
JO  - 中国行政管理
VL  - 40
IS  - 5
SP  - 32
EP  - 41
DO  - 10.19735/j.issn.1006-0863.2024.05.04
KW  - 营商环境;敏捷治理;数字治理
AB  - 探讨数字时代地方政府优化涉企网络营商环境的敏捷治理路径。
ER  -
"""
    r_ris = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": ris_text, "format": "ris"},
        headers=hdrs,
    )
    assert r_ris.status_code == 200, r_ris.text
    assert r_ris.json()["imported_count"] == 1

    # 2. BibTeX (.bib)
    bib_text = """@article{wang2025agile,
  title={Platform Ecosystem Regulation and Enterprise Protection},
  author={Wang, Wei and Liu, Jing},
  journal={Public Administration Review},
  year={2025},
  volume={85},
  number={2},
  pages={210--225},
  doi={10.1111/puar.13888},
  keywords={agile governance, digital regulation}
}
"""
    r_bib = c.post(
        "/api/v1/literature/import/bibliography/file",
        files={"file": ("refs.bib", bib_text.encode("utf-8"), "text/plain")},
        headers=hdrs,
    )
    assert r_bib.status_code == 200, r_bib.text
    assert r_bib.json()["detected_format"] == "bibtex"
    assert r_bib.json()["imported_count"] == 1

    # 3. EndNote (.enw)
    enw_text = """%0 Journal Article
%T 临江市临江区涉企网络侵权协同处置案例评析
%A 周强
%D 2025
%J 电子政务
%V 12
%P 55-64
%K 临江;数字;涉企侵权
%X 分析临江区数字部门联合政法、市场监管建立涉企侵权快处机制。
"""
    r_enw = c.post(
        "/api/v1/literature/import/bibliography/file",
        files={"file": ("cnki.enw", enw_text.encode("utf-8"), "text/plain")},
        headers=hdrs,
    )
    assert r_enw.status_code == 200, r_enw.text
    assert r_enw.json()["detected_format"] == "endnote"
    assert r_enw.json()["imported_count"] == 1

    # 4. NoteExpress (.net)
    net_text = """{Reference Type}: Thesis
{Title}: 地方数字部门涉企舆情应对的敏捷治理转型研究
{Author}: 赵敏
{Year}: 2024
{Publisher}: 中山大学
{Keywords}: 数字部门;敏捷治理;营商环境
"""
    r_net = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": net_text, "format": "auto"},
        headers=hdrs,
    )
    assert r_net.status_code == 200, r_net.text
    assert r_net.json()["detected_format"] == "noteexpress"
    assert r_net.json()["imported_count"] == 1

    # 5. CSL-JSON
    csl_payload = json.dumps(
        [
            {
                "type": "report",
                "title": "2025年粤港澳大湾区营商环境蓝皮书",
                "author": [{"literal": "临江市发展改革研究院"}],
                "issued": {"date-parts": [[2025]]},
                "publisher": "临江出版社",
            }
        ],
        ensure_ascii=False,
    )
    r_csl = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": csl_payload, "format": "csl_json"},
        headers=hdrs,
    )
    assert r_csl.status_code == 200, r_csl.text
    assert r_csl.json()["imported_count"] == 1

    # Duplicate import with on_duplicate=skip skips the already imported RIS entry
    r_dup = c.post(
        "/api/v1/literature/import/bibliography",
        json={"content": ris_text, "format": "ris", "on_duplicate": "skip"},
        headers=hdrs,
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["skipped_duplicates"] == 1
    assert r_dup.json()["imported_count"] == 0
