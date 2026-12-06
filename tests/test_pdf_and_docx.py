"""Tests for PyMuPDF excerpt extraction and CSMOP DOCX generation."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import docx
import pymupdf

from mcp_server.config import PluginConfig
from mcp_server.pdf_excerpts import AssetResolver
from mcp_server.sanitizer import INTERNAL_TOKEN_RE, RefCodec


def test_pdf_excerpt_from_local_cas_sources(synthetic_env: dict[str, Path]) -> None:
    cfg = PluginConfig(
        runtime_db_path=synthetic_env["db_path"],
        local_cas_sources_path=synthetic_env["cas_sources"],
        assets_dir=None,
        excerpt_out_dir=synthetic_env["excerpt_dir"],
        crawler_config_path=None,
        ref_secret=b"test-secret",
        transport="stdio",
        host="127.0.0.1",
        port=8765,
        mount_path="/mcp",
    )
    codec = RefCodec(cfg.ref_secret)
    resolver = AssetResolver(cfg)
    con = sqlite3.connect(f"file:{cfg.runtime_db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        out = resolver.extract_excerpt_for_ref(con, codec, codec.encode("DOC-0101"), pages=[9], radius=1)
    finally:
        con.close()

    assert out["status"] == "extracted"
    assert out["included_pages"] == [8, 9, 10]
    assert out["total_source_pages"] == 14
    ex_path = Path(out["excerpt_path"])
    assert ex_path.is_file()
    # Must NOT leak MD5 hex or internal IDs in output filename or response
    assert "89a090415e03d3e437f31b0994342cae" not in ex_path.name
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(out))
    with pymupdf.open(str(ex_path)) as pdf:
        assert len(pdf) == 3


def test_pdf_excerpt_assets_dir_fallback_and_metadata_only(synthetic_env: dict[str, Path], tmp_path: Path) -> None:
    # Remove local_cas_sources -> fallback to MAX_ASSETS_DIR
    cfg = PluginConfig(
        runtime_db_path=synthetic_env["db_path"],
        local_cas_sources_path=None,
        assets_dir=synthetic_env["assets_dir"],
        excerpt_out_dir=tmp_path / "ex2",
        crawler_config_path=None,
        ref_secret=b"test-secret",
        transport="stdio",
        host="127.0.0.1",
        port=8765,
        mount_path="/mcp",
    )
    codec = RefCodec(cfg.ref_secret)
    resolver = AssetResolver(cfg)
    con = sqlite3.connect(f"file:{cfg.runtime_db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        out_assets = resolver.extract_excerpt_for_ref(con, codec, codec.encode("DOC-0101"), pages=[9], radius=0)
        out_meta = resolver.extract_excerpt_for_ref(con, codec, codec.encode("DOC-0102"), pages=[4], radius=0)
    finally:
        con.close()

    assert out_assets["status"] == "extracted"
    assert out_assets["included_pages"] == [9]
    assert out_meta["status"] == "metadata_only"
    assert "base64" not in json.dumps(out_meta).lower()


def test_export_csmop_docx_script(tmp_path: Path) -> None:
    payload_path = tmp_path / "payload.json"
    out_docx = tmp_path / "note_sheet.docx"
    payload = {
        "subject": "Emergency Cardiac Stent Reimbursement (DOC-0101 / ref_1)",
        "references": [
            "ESIC Circular No. U-13/14/38/2020-Med.I dated 28.09.2020 (OPERATIVE)",
            "Shiva Kant Jha v. Union of India, (2018) 16 SCC 187",
        ],
        "paragraphs": [
            {
                "heading": "Statutory & Rule Position",
                "body": "Under Section 57 and CGHS schedule [p. 9], reimbursement is payable at CGHS rates.",
            },
            {
                "heading": "Competent Authority & Action",
                "body": "Medical Superintendent may sanction subject to emergency certificate.",
            },
        ],
        "audit_verdict": "RELEASE",
        "audit_gates": [
            ["Factual Grounding Gate", "PASS", "Facts verified"],
            ["Evidence Grounding Gate", "PASS", "Clauses verified at p. 9"],
        ],
    }
    payload_path.write_text(json.dumps(payload), encoding="utf-8")

    script = Path(__file__).resolve().parents[1] / "skills" / "esic-csmop-audit" / "scripts" / "export_csmop_docx.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--input", str(payload_path), "--output", str(out_docx)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out_docx.is_file()
    assert str(out_docx.resolve()) in proc.stdout

    parsed_doc = docx.Document(str(out_docx))
    full_text = "\n".join(p.text for p in parsed_doc.paragraphs) + "\n" + "\n".join(
        cell.text for t in parsed_doc.tables for row in t.rows for cell in row.cells
    )
    assert "Emergency Cardiac Stent Reimbursement" in full_text
    assert not INTERNAL_TOKEN_RE.findall(full_text)
