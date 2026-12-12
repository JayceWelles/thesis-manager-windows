"""Shared pytest fixtures for isolated backend testing."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import docx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.pdfgen import canvas

from app.core.config import Settings
from app.main import create_app

STRONG_PASSWORD = "Test-Only-Password!2026"


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    return Settings(
        env="test",
        host="127.0.0.1",
        port=8765,
        data_dir=data_dir,
        secret_key="",
        cookie_secure=False,
        max_document_bytes=2 * 1024 * 1024,  # 2MB in tests to test oversize easily
        max_video_bytes=4 * 1024 * 1024,
        max_docx_uncompressed_bytes=2 * 1024 * 1024,
        max_docx_compression_ratio=40.0,
        max_docx_zip_entries=200,
        task_workers=2,
    )


@pytest.fixture()
def app_instance(test_settings: Settings):
    return create_app(test_settings)


@pytest.fixture()
def client(app_instance):
    with TestClient(app_instance) as c:
        yield c


@pytest.fixture()
def auth_client(client: TestClient) -> dict[str, Any]:
    """Initialize primary account via setup wizard and return client + csrf_token."""
    resp = client.post(
        "/api/v1/auth/setup",
        json={
            "username": "admin",
            "display_name": "Admin",
            "password": STRONG_PASSWORD,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    csrf = data["csrf_token"]
    return {
        "client": client,
        "csrf": csrf,
        "headers": {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:8765"},
        "user": data,
    }


def make_sample_pdf(
    *,
    title: str = "Agile Governance in Digital Business Environments",
    author: str = "Zhang Yuhang",
    subject: str = "Abstract: Agile governance and enterprise network ecosystem study.",
    body_lines: list[str] | None = None,
) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setTitle(title)
    c.setAuthor(author)
    c.setSubject(subject)
    c.setKeywords("agile governance, business environment")
    y = 780
    for line in body_lines or [
        "Agile Governance in Digital Business Environments",
        "DOI: 10.1000/baoan.2025.001",
        "Abstract: This paper analyzes agile governance in enterprise network ecosystems in 2025.",
        "Keywords: agile governance; cyber governance; business environment",
    ]:
        c.drawString(50, y, line)
        y -= 20
    c.showPage()
    c.save()
    return buf.getvalue()


def make_sample_docx(
    *,
    title: str = "临江市临江区涉企网络生态敏捷治理调研报告",
    author: str = "李明华",
    paragraphs: list[str] | None = None,
) -> bytes:
    d = docx.Document()
    d.core_properties.title = title
    d.core_properties.author = author
    d.core_properties.subject = "围绕临江区数字部门优化营商环境与涉企网络侵权治理展开实证分析。"
    d.core_properties.keywords = "临江;数字;营商环境;敏捷治理"
    d.add_heading(title, level=1)
    for p in paragraphs or [
        "摘要：本文以临江市临江区为案例，探讨优化营商环境视角下涉企网络生态的敏捷治理机制。",
        "关键词：临江；数字；涉企；敏捷治理",
        "依据临江区政府办〔2025〕12号文件要求，区数据局建立涉企舆情快速响应专班。",
    ]:
        d.add_paragraph(p)
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "治理维度"
    tbl.cell(0, 1).text = "核心举措"
    tbl.cell(1, 0).text = "政企协同"
    tbl.cell(1, 1).text = "24小时涉企侵权处置通道"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_docx_zip_bomb(uncompressed_mb: int = 4) -> bytes:
    """Create a tiny ZIP-compressed .docx containing highly compressible zeroes exceeding limits."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        )
        # Huge zero-filled payload compresses to a few KB -> extreme compression ratio & size > 2MB
        zf.writestr("word/padding.bin_xml_data", b"A" * (uncompressed_mb * 1024 * 1024))
    return buf.getvalue()


def make_docx_with_xxe() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>'
            "<Types>&xxe;</Types>",
        )
        zf.writestr("word/document.xml", "<document/>")
    return buf.getvalue()


def make_docx_with_vba_macro() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/>'
            "</Types>",
        )
        zf.writestr("word/document.xml", "<document/>")
        zf.writestr("word/vbaProject.bin", b"FAKE_VBA_MACRO_PAYLOAD")
    return buf.getvalue()


def make_jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (64, 64), color=(10, 80, 160))
    exif = img.getexif()
    exif[0x010F] = "SecretCameraMake"
    exif[0x0110] = "SecretModel-999"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()
