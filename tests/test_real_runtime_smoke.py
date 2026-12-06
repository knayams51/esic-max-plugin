"""Optional read-only smoke tests against the live pre-compiled max_runtime.sqlite."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from mcp_server.config import PluginConfig
from mcp_server.pdf_excerpts import AssetResolver
from mcp_server.retriever import MaxRetriever
from mcp_server.sanitizer import INTERNAL_TOKEN_RE, RefCodec

REAL_DB = Path(
    os.environ.get(
        "MAX_RUNTIME_DB",
        r"C:\Users\Mayank Shekhar\Documents\ESIC_repos\max_telegram_bot\dist\max_runtime.sqlite",
    )
)
REAL_CAS = Path(
    os.environ.get(
        "MAX_LOCAL_CAS_SOURCES",
        r"C:\Users\Mayank Shekhar\Documents\ESIC_repos\max_telegram_bot\dist\local_cas_sources.json",
    )
)

pytestmark = pytest.mark.skipif(not REAL_DB.is_file(), reason="Real max_runtime.sqlite not present locally")


def test_real_stent_precision_pages_and_zero_leaks() -> None:
    codec = RefCodec(b"real-smoke-secret")
    ret = MaxRetriever(REAL_DB, codec)
    res = ret.search_esic_rules("emergency heart stent non-empanelled private hospital", limit=6)

    assert res["total_hits"] >= 3
    titles_low = " | ".join(r["title"].lower() for r in res["results"])
    assert "world environment day" not in titles_low
    assert "international day of yoga" not in titles_low
    assert "वार्षिक समापन" not in titles_low
    assert any(max(r["matched_pages"]) > 1 for r in res["results"])
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(res, ensure_ascii=False))


def test_real_hindi_query() -> None:
    codec = RefCodec(b"real-smoke-secret")
    ret = MaxRetriever(REAL_DB, codec)
    res = ret.search_esic_rules("चिकित्सा अधीक्षक अस्पताल नियम", limit=5)
    assert res["total_hits"] >= 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(res, ensure_ascii=False))


def test_real_temp_supersession_and_blobs_and_pdf(tmp_path: Path) -> None:
    codec = RefCodec(b"real-smoke-secret")
    ret = MaxRetriever(REAL_DB, codec)

    # DOC-0183 has TEMP-NOV2026-0001-EP5 supersession
    tinfo = ret.check_temporal_chain(codec.encode("DOC-0183"))
    assert tinfo["temporal_status"] == "SUPERSEDED"
    assert "2026" in tinfo["superseded_by"]
    assert len(tinfo["operative_successors"]) >= 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(tinfo, ensure_ascii=False))

    # DOC-0129 has processed tables, authority matrix, and forms
    clauses = ret.read_document_clauses(codec.encode("DOC-0129"), keyword="procurement")
    assert len(clauses["tables"]) >= 1
    assert len(clauses["delegations"]) >= 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(clauses, ensure_ascii=False))

    # DOC-0007 has Method B + Method J + K7 links
    graph = ret.explore_legal_graph(codec.encode("DOC-0007"))
    assert len(graph["precedents"]) >= 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(graph, ensure_ascii=False))

    # DOC-0180 sequential page reading + horizontal mesh passes
    seq = ret.read_document_clauses(codec.encode("DOC-0180"), start_page=1, end_page=3)
    assert len(seq["page_texts"]) == 3
    assert [p["page"] for p in seq["page_texts"]] == [1, 2, 3]
    g180 = ret.explore_legal_graph(codec.encode("DOC-0180"), include_horizontal_mesh=True)
    assert len(g180["horizontal_mesh_passes"]) >= 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps([seq, g180], ensure_ascii=False))

    if REAL_CAS.is_file():
        cfg = PluginConfig(
            runtime_db_path=REAL_DB,
            local_cas_sources_path=REAL_CAS,
            assets_dir=None,
            excerpt_out_dir=tmp_path / "real_excerpts",
            crawler_config_path=None,
            ref_secret=b"real-smoke-secret",
            transport="stdio",
            host="127.0.0.1",
            port=8765,
            mount_path="/mcp",
        )
        resolver = AssetResolver(cfg)
        con = ret._connect()
        try:
            ex = resolver.extract_excerpt_for_ref(con, codec, codec.encode("DOC-0129"), pages=[1], radius=0)
        finally:
            con.close()
        assert ex["status"] == "extracted"
        assert Path(ex["excerpt_path"]).is_file()
        assert not INTERNAL_TOKEN_RE.findall(json.dumps(ex, ensure_ascii=False))
