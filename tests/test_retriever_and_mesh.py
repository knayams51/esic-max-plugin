"""Unit and integration tests against synthetic SQLite fixtures."""

from __future__ import annotations

import json
from pathlib import Path

from mcp_server.retriever import MaxRetriever, extract_verbatim_excerpts, tokenize
from mcp_server.sanitizer import INTERNAL_TOKEN_RE, RefCodec


def test_dual_and_all_page_markers() -> None:
    txt = (
        "<!-- PAGE 1 OF 20 [OCR Conf: 98.0%] -->\nIntroductory lines.\n"
        "<!-- PAGE 12 OF 20 [OCR Conf: 97.0%] -->\nCoronary stent ceiling clause.\n"
        "<!-- PAGE_BREAK: Page 15 -->\nCGHS tariff rate.\n"
        "--- Page 18 ---\nEmergency certificate format.\n"
        "## Page 19\nFinal signatory block.\n"
    )
    ex1, p1 = extract_verbatim_excerpts(txt, ["stent"], max_excerpts=1)
    assert p1 == [12]
    assert ex1[0].startswith("[p. 12]")

    ex2, p2 = extract_verbatim_excerpts(txt, ["cghs"], max_excerpts=1)
    assert p2 == [15]

    ex3, p3 = extract_verbatim_excerpts(txt, ["certificate"], max_excerpts=1)
    assert p3 == [18]

    ex4, p4 = extract_verbatim_excerpts(txt, ["signatory"], max_excerpts=1)
    assert p4 == [19]


def test_bilingual_hindi_tokenization() -> None:
    toks = tokenize("चिकित्सा अधीक्षक के नियम 1976 और stent-2024")
    assert "चिकित्सा" in toks
    assert "अधीक्षक" in toks
    assert "नियम" in toks
    assert "stent" in toks
    assert "के" not in toks
    assert "और" not in toks


def test_stateless_deterministic_ref_codec_across_restarts(synthetic_env: dict[str, Path]) -> None:
    codec1 = RefCodec(b"test-secret-key")
    codec2 = RefCodec(b"test-secret-key")
    ret1 = MaxRetriever(synthetic_env["db_path"], codec1)
    ret2 = MaxRetriever(synthetic_env["db_path"], codec2)

    ref_a = codec1.encode("DOC-0101")
    ref_b = codec2.encode("DOC-0101")
    assert ref_a == ref_b
    assert ref_a.startswith("item_")
    assert not INTERNAL_TOKEN_RE.search(ref_a)

    # Fresh instance (simulating server restart) decodes token created by prior instance
    clauses = ret2.read_document_clauses(ref_a, keyword="stent")
    assert "error" not in clauses
    assert 9 in clauses["matched_pages"]

    # Raw internal IDs must be rejected as doc_ref
    bad = ret2.read_document_clauses("DOC-0101")
    assert "error" in bad


def test_method_q_lexical_gating_and_deduplication(synthetic_env: dict[str, Path]) -> None:
    codec = RefCodec(b"test-secret-key")
    ret = MaxRetriever(synthetic_env["db_path"], codec)

    res = ret.search_esic_rules("emergency heart stent non-empanelled private hospital", limit=6)
    titles = [r["title"] for r in res["results"]]

    # Drifted retirement/yoga circular DOC-0103 must NOT hijack results
    assert not any("Retirement" in t or "Yoga" in t for t in titles)
    # Relevant cardiac stent circular DOC-0101 MUST appear with humanized title & page 9
    assert any("Emergency Cardiac Stent" in t for t in titles)
    hit_101 = next(r for r in res["results"] if "Emergency Cardiac Stent" in r["title"])
    assert 9 in hit_101["matched_pages"]
    assert "89a090415e03d3e437f31b0994342cae" not in hit_101["title"]
    assert "89a090415e03d3e437f31b0994342cae" not in hit_101["citation"]

    # Duplicate #1 / #2 scenarios deduplicated into 1 hint
    assert len(res["scenario_hints"]) == 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(res, ensure_ascii=False))


def test_hindi_search_and_untitled_humanization(synthetic_env: dict[str, Path]) -> None:
    codec = RefCodec(b"test-secret-key")
    ret = MaxRetriever(synthetic_env["db_path"], codec)

    hres = ret.search_esic_rules("चिकित्सा अधीक्षक नियम", limit=5)
    assert hres["total_hits"] >= 1
    assert hres["results"][0]["matched_pages"] == [3]

    # Untitled DOC-0104 humanized in search & temporal check
    ures = ret.search_esic_rules("Legacy Medical Reimbursement Regulations 2010", limit=5)
    assert any("Legacy Medical Reimbursement Regulations 2010" in r["title"] for r in ures["results"])
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(ures, ensure_ascii=False))


def test_processed_blobs_temporal_chains_and_legal_graph(synthetic_env: dict[str, Path]) -> None:
    codec = RefCodec(b"test-secret-key")
    ret = MaxRetriever(synthetic_env["db_path"], codec)

    ref_101 = codec.encode("DOC-0101")
    clauses = ret.read_document_clauses(ref_101, keyword="stent")
    assert len(clauses["narrative_clauses"]) == 1
    assert len(clauses["tables"]) == 1
    assert len(clauses["delegations"]) == 1
    assert clauses["delegations"][0]["authority"] == "Medical Superintendent"
    assert len(clauses["forms_checklists"]) == 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(clauses, ensure_ascii=False))

    # TEMP-* supersession resolution for DOC-0104 -> DOC-0105
    ref_104 = codec.encode("DOC-0104")
    tinfo = ret.check_temporal_chain(ref_104)
    assert tinfo["temporal_status"] == "SUPERSEDED"
    assert "Regulations, 2026" in tinfo["superseded_by"]
    assert len(tinfo["operative_successors"]) == 1
    assert "Regulations, 2026" in tinfo["operative_successors"][0]["citation"]
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(tinfo, ensure_ascii=False))

    # Legal graph (Method B, R, E, J + K7 A_J + 2-hop B_J + sector/orthogonal report + horizontal mesh)
    graph = ret.explore_legal_graph(ref_101, include_horizontal_mesh=True)
    assert len(graph["cross_references"]) == 1
    assert len(graph["antinomies"]) == 1
    assert len(graph["permissions"]) == 1
    assert len(graph["entities"]) == 1
    assert len(graph["precedents"]) == 1
    assert graph["precedents"][0]["case_title"] == "Shiva Kant Jha v. Union of India"
    assert len(graph["edge_precedents"]) == 1
    assert graph["edge_precedents"][0]["case_title"] == "Paschim Banga Khet Mazdoor Samity v. State of West Bengal"
    assert len(graph["sector_reports"]) >= 2
    assert len(graph["horizontal_mesh_passes"]) == 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(graph, ensure_ascii=False))


def test_two_step_shortlist_and_sequential_page_reading(synthetic_env: dict[str, Path]) -> None:
    codec = RefCodec(b"test-secret-key")
    ret = MaxRetriever(synthetic_env["db_path"], codec)

    # Step 1: brief shortlist across case
    shortlist = ret.search_esic_rules("emergency heart stent", limit=12, brief=True)
    assert shortlist["total_hits"] >= 1
    hit_101 = next(r for r in shortlist["results"] if "Emergency Cardiac Stent" in r["title"])
    assert hit_101["blob_summary"]["has_tables"] is True
    assert hit_101["blob_summary"]["has_delegations"] is True

    # Step 2: sequential page-range reading on sorted ref
    deep = ret.read_document_clauses(hit_101["doc_ref"], start_page=1, end_page=9)
    pages_returned = {p["page"]: p["text"] for p in deep["page_texts"]}
    assert 1 in pages_returned and 9 in pages_returned
    assert "General guidelines for SST referral" in pages_returned[1]
    assert "CGHS package ceiling rates" in pages_returned[9]
    assert deep["blob_totals"]["tables"] == 1
    assert deep["blob_totals"]["delegations"] == 1
    assert not INTERNAL_TOKEN_RE.findall(json.dumps(deep, ensure_ascii=False))
