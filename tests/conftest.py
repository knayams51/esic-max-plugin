"""Shared synthetic SQLite and PDF fixtures for esic-max-plugin tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import zlib

import pymupdf
import pytest


SCHEMA_SQL = """
CREATE TABLE runtime_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE documents (
    uid TEXT PRIMARY KEY,
    doc_id TEXT,
    canonical_id TEXT,
    category TEXT NOT NULL,
    sub_category TEXT,
    authority_rank INTEGER,
    instrument_type TEXT,
    clean_title TEXT NOT NULL,
    official_file_no TEXT,
    publish_date TEXT,
    issuing_authority TEXT,
    signatory TEXT,
    display_citation TEXT NOT NULL,
    safe_filename_stem TEXT NOT NULL,
    page_count INTEGER DEFAULT 1,
    temporal_status TEXT DEFAULT 'OPERATIVE',
    superseded_by_uid TEXT,
    asset_sha256 TEXT,
    transcription_text TEXT NOT NULL
);
CREATE VIRTUAL TABLE transcripts_fts USING fts5(
    clean_title, official_file_no, issuing_authority, transcription_text,
    content='documents', content_rowid='rowid', tokenize='porter unicode61'
);
CREATE TABLE asset_blobs (
    sha256 TEXT PRIMARY KEY, ext TEXT NOT NULL, byte_size INTEGER NOT NULL,
    page_count INTEGER DEFAULT 0, cas_rel_path TEXT NOT NULL, oversized_gt_50mb INTEGER DEFAULT 0
);
CREATE TABLE citations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL, source_url TEXT NOT NULL,
    portal_name TEXT, regional_subject TEXT, regional_publish_date TEXT
);
CREATE TABLE doc_processed_blobs (
    uid TEXT PRIMARY KEY, narrative_clauses_z BLOB, table_register_z BLOB,
    authority_matrix_z BLOB, forms_checklists_z BLOB
);
CREATE TABLE method_q_scenarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tier TEXT NOT NULL, scenario_id TEXT NOT NULL,
    title TEXT NOT NULL, intent TEXT NOT NULL, solution TEXT NOT NULL,
    target_uids_json TEXT NOT NULL, domains_json TEXT NOT NULL,
    clauses_json TEXT NOT NULL, pages_json TEXT NOT NULL
);
CREATE VIRTUAL TABLE method_q_fts USING fts5(
    title, intent, solution,
    content='method_q_scenarios', content_rowid='id', tokenize='porter unicode61'
);
CREATE TABLE method_b_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source_uid TEXT NOT NULL, source_clause TEXT,
    target_uid TEXT NOT NULL, target_clause TEXT, relation_type TEXT NOT NULL,
    weight REAL DEFAULT 0.0, rationale TEXT, verbatim_quote TEXT
);
CREATE TABLE method_e_entities (
    entity_id TEXT PRIMARY KEY, canonical_name TEXT NOT NULL,
    entity_class TEXT NOT NULL, aliases_json TEXT NOT NULL
);
CREATE TABLE method_e_doc_links (
    uid TEXT NOT NULL, entity_id TEXT NOT NULL, PRIMARY KEY (uid, entity_id)
);
CREATE TABLE method_r_antinomies (
    antinomy_id TEXT PRIMARY KEY, title TEXT NOT NULL,
    legal_effect TEXT, adjudicated_holding TEXT
);
CREATE TABLE method_r_antinomy_docs (
    uid TEXT NOT NULL, antinomy_id TEXT NOT NULL, PRIMARY KEY (uid, antinomy_id)
);
CREATE TABLE method_r_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, permission_id TEXT, uid TEXT,
    item_number TEXT, authority_cadre TEXT, modality_type TEXT, power_classification TEXT
);
CREATE TABLE method_t_chains (
    chain_id TEXT PRIMARY KEY, subject TEXT NOT NULL,
    supersession_legal_principle TEXT, epochs_json TEXT NOT NULL
);
CREATE TABLE method_t_doc_status (
    uid TEXT NOT NULL, chain_id TEXT, epoch_id TEXT, status TEXT NOT NULL,
    valid_from TEXT, valid_to TEXT, superseded_by TEXT
);
CREATE TABLE method_j_precedents (
    precedent_uid TEXT PRIMARY KEY, case_title TEXT NOT NULL, citation TEXT,
    court TEXT, sector TEXT, controlling_ratio TEXT, wambaugh_inversion TEXT,
    obiter_dicta TEXT, binding_uid TEXT, binding_clause TEXT
);
CREATE TABLE method_j_sector_reports (
    report_name TEXT PRIMARY KEY, content TEXT NOT NULL
);
CREATE TABLE horizontal_mesh_digests (
    digest_name TEXT PRIMARY KEY, pass_level TEXT NOT NULL, content TEXT NOT NULL
);
CREATE TABLE k7_pairwise_edges (
    pair_table TEXT NOT NULL, direction TEXT NOT NULL, src_key TEXT NOT NULL, dst_key TEXT NOT NULL
);
"""


def _make_pdf(path: Path, num_pages: int = 12) -> tuple[str, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for i in range(1, num_pages + 1):
        pg = doc.new_page()
        pg.insert_text((72, 72), f"ESIC Synthetic Official Circular Page {i} of {num_pages}")
    doc.save(str(path))
    doc.close()
    raw = path.read_bytes()
    return hashlib.sha256(raw).hexdigest(), len(raw)


@pytest.fixture()
def synthetic_env(tmp_path: Path) -> dict[str, Path]:
    """Create a rich synthetic max_runtime.sqlite + CAS PDFs + local_cas_sources.json."""
    pdf1 = tmp_path / "src_pdfs" / "sst_cardiac.pdf"
    sha1, size1 = _make_pdf(pdf1, num_pages=14)

    pdf2 = tmp_path / "assets" / sha1[:2] / f"{sha1}.pdf"
    pdf2.parent.mkdir(parents=True, exist_ok=True)
    pdf2.write_bytes(pdf1.read_bytes())

    cas_sources = tmp_path / "local_cas_sources.json"
    cas_sources.write_text(json.dumps({sha1: str(pdf1)}), encoding="utf-8")

    db_path = tmp_path / "max_runtime.sqlite"
    con = sqlite3.connect(str(db_path))
    con.executescript(SCHEMA_SQL)

    long_yaml_header = "---\ncanonical_id: \"RUL-009999\"\n" + "\n".join(
        f"  - url: \"https://esic.gov.in/p/{i}\"" for i in range(55)
    ) + "\n---\n"

    docs = [
        (
            "DOC-0101", "DOC-0101", "RUL-000101", "rules", "sst", 1, "Circular",
            "89a090415e03d3e437f31b0994342cae.pdf", "U-13/14/38/2020-Med.I", "2020-09-28",
            "ESIC Headquarters", "Medical Commissioner",
            "89a090415e03d3e437f31b0994342cae.pdf (No. U-13/14/38/2020-Med.I, dated 2020-09-28)",
            "89a090415e03d3e437f31b0994342cae.pdf", 14, "OPERATIVE", None, sha1,
            long_yaml_header
            + "<!-- PAGE 1 OF 14 [OCR Conf: 98.0%] -->\n"
            + "Subject: Emergency Cardiac Stent & Super Speciality Treatment in Non-Empanelled Private Hospital\n"
            + "General guidelines for SST referral.\n"
            + "<!-- PAGE 9 OF 14 [OCR Conf: 97.5%] -->\n"
            + "In life-threatening emergency heart stent implantation at a non-empanelled private hospital, "
            + "reimbursement is restricted to CGHS package ceiling rates as per DOC-0102.\n",
        ),
        (
            "DOC-0102", "DOC-0102", "RUL-000102", "rules", "sst", 0, "Act",
            "Employees' State Insurance Act, 1948 & CGHS Tariff Schedule", "Act 34 of 1948", "1948-04-19",
            "Parliament of India", "",
            "Employees' State Insurance Act, 1948 & CGHS Tariff Schedule",
            "ESI_Act_1948", 10, "OPERATIVE", None, None,
            "<!-- PAGE_BREAK: Page 4 -->\n"
            "Section 57 provides scale of medical benefit and emergency cardiac reimbursement ceiling.\n",
        ),
        (
            "DOC-0103", "DOC-0103", "RUL-000103", "rules", "retirement", 3, "Circular",
            "Retirement Farewell and Pensioners Yoga Celebration Circular 2024", "A-22/13/2024", "2024-06-15",
            "ESIC Welfare Division", "",
            "Retirement Farewell and Pensioners Yoga Celebration Circular 2024",
            "Yoga_Retirement_2024", 2, "OPERATIVE", None, None,
            "<!-- PAGE 1 OF 2 [OCR Conf: 99.0%] -->\n"
            "Instructions for International Yoga Day and retirement farewell event.\n",
        ),
        (
            "DOC-0104", "DOC-0104", "RUL-000104", "rules", "regulations", 1, "Regulations",
            "Untitled", "N-12/1/2010-P&D", "2010-05-01",
            "ESIC Headquarters", "",
            "Untitled (No. N-12/1/2010-P&D, dated 2010-05-01)",
            "Untitled", 5, "SUPERSEDED", "TEMP-NOV2026-0001-EP2", None,
            "--- Page 3 ---\nSubject: Legacy Medical Reimbursement Regulations 2010\n"
            "Superseded legacy procedure ref_1 and PST-000012.\n",
        ),
        (
            "DOC-0105", "DOC-0105", "RUL-000105", "rules", "regulations", 1, "Regulations",
            "Employees' State Insurance (General) Regulations, 2026", "N-12011/1/2026-P&D", "2026-11-21",
            "ESIC Headquarters", "",
            "Employees' State Insurance (General) Regulations, 2026 (No. N-12011/1/2026-P&D, dated 2026-11-21)",
            "ESI_General_Regulations_2026", 8, "OPERATIVE", None, None,
            "## Page 2\nOperative emergency medical benefit rules under Social Security Code.\n",
        ),
        (
            "DOC-0106", "DOC-0106", "RUL-000106", "rules", "hindi", 2, "Notification",
            "राजभाषा नियम 1976 के अंतर्गत चिकित्सा अधीक्षक कार्यालय अधिसूचना", "H-11/14/2023-Hindi", "2023-08-10",
            "क.रा.बी.नि. मुख्यालय", "",
            "राजभाषा नियम 1976 के अंतर्गत चिकित्सा अधीक्षक कार्यालय अधिसूचना (No. H-11/14/2023-Hindi)",
            "Rajbhasha_Chikitsa_Adhikshak", 4, "OPERATIVE", None, None,
            "<!-- PAGE 1 OF 4 [OCR Conf: 96.0%] -->\nप्रस्तावना।\n"
            "<!-- PAGE 3 OF 4 [OCR Conf: 96.0%] -->\n"
            "चिकित्सा अधीक्षक क.रा.बी.नि. अस्पताल के लिए नियम एवं निर्देश लागू होंगे।\n",
        ),
    ]
    con.executemany(
        "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        docs,
    )
    con.execute(
        "INSERT INTO asset_blobs VALUES (?,?,?,?,?,?)",
        (sha1, ".pdf", size1, 14, f"assets/{sha1[:2]}/{sha1}.pdf", 0),
    )
    con.execute(
        "INSERT INTO citations (uid, source_url, portal_name) VALUES (?,?,?)",
        ("DOC-0101", "https://esic.gov.in/circulars/sst-cardiac-2020.pdf", "HQ"),
    )

    # Processed blobs for DOC-0101 (both 'records' key and 'tables'/'clauses' keys)
    narrative_z = zlib.compress(
        json.dumps(
            {
                "document_id": "DOC-0101",
                "clauses": [
                    {
                        "record_id": "REC-01",
                        "clause_number": "Para 3(b)",
                        "heading": "Emergency Cardiac Stent Ceiling",
                        "page_number": 9,
                        "statutory_modality": "MANDATORY",
                        "modality_rationale": "Capped at CGHS rates per DOC-0102.",
                    }
                ],
            }
        ).encode("utf-8")
    )
    tables_z = zlib.compress(
        json.dumps(
            {
                "document_id": "DOC-0101",
                "tables": [
                    {
                        "table_id": "TBL-001",
                        "canonical_key": "DOC-0101:TBL001",
                        "title_or_context": "Coronary Stent Ceiling Tariff Schedule",
                        "exact_headers": ["Stent Type", "CGHS Ceiling (INR)"],
                        "rows": [["Drug Eluting Stent (DES)", "30,080"]],
                    }
                ],
            }
        ).encode("utf-8")
    )
    auth_z = zlib.compress(
        json.dumps(
            {
                "document_id": "DOC-0101",
                "records": [
                    {
                        "record_key": "DOC-0101:DOP:MS-1",
                        "source_clause": "Para 4",
                        "action_searchable_subject": "Approve emergency cardiac SST ex-post facto",
                        "authority": "Medical Superintendent",
                        "amount_or_ceiling": "Up to CGHS package rate",
                        "conditions": "Subject to emergency certificate",
                    }
                ],
            }
        ).encode("utf-8")
    )
    forms_z = zlib.compress(
        json.dumps(
            {
                "document_id": "DOC-0101",
                "records": [
                    {
                        "canonical_key": "DOC-0101:FORM:SST-1",
                        "form_id_title": "Annexure-I Emergency Essentiality Certificate",
                        "purpose": "Certify emergency admission in non-empanelled hospital",
                    }
                ],
            }
        ).encode("utf-8")
    )
    con.execute(
        "INSERT INTO doc_processed_blobs VALUES (?,?,?,?,?)",
        ("DOC-0101", narrative_z, tables_z, auth_z, forms_z),
    )

    # Method Q with duplicate scenarios and a drifted retirement target DOC-0103!
    q_rows = [
        (
            "APEX", "XDOM-Q-S01-0001",
            "Emergency Cardiac Stent in Non-Empanelled Hospital #1",
            "emergency heart stent non-empanelled private hospital reimbursement",
            "Apply CGHS rates and emergency verification.",
            json.dumps(["DOC-0101", "DOC-0103"]),  # DOC-0103 is DRIFTED!
            json.dumps(["SST"]), "[]", json.dumps([9]),
        ),
        (
            "APEX", "XDOM-Q-S01-0002",
            "Emergency Cardiac Stent in Non-Empanelled Hospital #2",
            "emergency heart stent non-empanelled private hospital reimbursement",
            "Apply CGHS rates and emergency verification.",
            json.dumps(["DOC-0101"]),
            json.dumps(["SST"]), "[]", json.dumps([9]),
        ),
    ]
    con.executemany(
        "INSERT INTO method_q_scenarios "
        "(tier, scenario_id, title, intent, solution, target_uids_json, domains_json, clauses_json, pages_json) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        q_rows,
    )

    # Method B, E, R, T, J, K7
    con.execute(
        "INSERT INTO method_b_edges (source_uid, source_clause, target_uid, target_clause, relation_type, weight, rationale, verbatim_quote) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("DOC-0101", "DOC-0101-CL-3", "DOC-0102", "Sec 57", "GOVERNED_BY", 0.95, "Subordinate to DOC-0102 Act.", "Section 57 governs medical benefit."),
    )
    con.execute(
        "INSERT INTO method_e_entities VALUES (?,?,?,?)",
        ("ENT-0001", "Medical Superintendent", "Authority Cadre", json.dumps(["MS", "चिकित्सा अधीक्षक"])),
    )
    con.execute("INSERT INTO method_e_doc_links VALUES (?,?)", ("DOC-0101", "ENT-0001"))
    con.execute(
        "INSERT INTO method_r_antinomies VALUES (?,?,?,?)",
        ("ANT-001", "Circular Cap vs Life-Saving Emergency Art. 21", "LEX_SUPERIOR_PREVAILS", "Article 21 emergency treatment prevails over administrative delay per DOC-0102."),
    )
    con.execute("INSERT INTO method_r_antinomy_docs VALUES (?,?)", ("DOC-0101", "ANT-001"))
    con.execute("INSERT INTO method_r_antinomy_docs VALUES (?,?)", ("DOC-0102", "ANT-001"))
    con.execute(
        "INSERT INTO method_r_permissions (permission_id, uid, item_number, authority_cadre, modality_type, power_classification) "
        "VALUES (?,?,?,?,?,?)",
        ("PERM-1", "DOC-0101", "Item 12", "Medical Superintendent", "PERMITTED", "Ex-post facto emergency SST sanction up to CGHS rates"),
    )

    epochs = [
        {
            "epoch_id": "TEMP-NOV2026-0001-EP1",
            "era_name": "Era 1: 2010 Legacy Regulations",
            "governing_nodes": ["DOC-0104"],
            "valid_from": "2010-05-01",
            "valid_to": "2026-11-20",
            "status": "SUPERSEDED",
            "superseded_by": "TEMP-NOV2026-0001-EP2",
        },
        {
            "epoch_id": "TEMP-NOV2026-0001-EP2",
            "era_name": "Era 2: 2026 General Regulations",
            "governing_nodes": ["DOC-0105"],
            "valid_from": "2026-11-21",
            "valid_to": None,
            "status": "OPERATIVE",
            "superseded_by": None,
        },
    ]
    con.execute(
        "INSERT INTO method_t_chains VALUES (?,?,?,?)",
        ("TEMP-NOV2026-0001", "Medical Benefit Regulations Lineage", "Code on Social Security 2020 supersedes 2010 rules.", json.dumps(epochs)),
    )
    con.execute(
        "INSERT INTO method_t_doc_status VALUES (?,?,?,?,?,?,?)",
        ("DOC-0104", "TEMP-NOV2026-0001", "TEMP-NOV2026-0001-EP1", "SUPERSEDED", "2010-05-01", "2026-11-20", "TEMP-NOV2026-0001-EP2"),
    )
    con.execute(
        "INSERT INTO method_j_precedents VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            "PREC-S02-SC-001",
            "Shiva Kant Jha v. Union of India",
            "(2018) 16 SCC 187",
            "Supreme Court of India",
            "Sector J2: Health & Art. 21",
            "Right to medical claim cannot be denied solely because non-empanelled hospital was used in emergency.",
            "If emergency was absent, non-empanelled full claim fails; emergency flips outcome.",
            "Administrative streamlining observations.",
            "DOC-0102",
            "Section 57",
        ),
    )
    con.execute(
        "INSERT INTO k7_pairwise_edges VALUES (?,?,?,?)",
        ("A_J", "A_to_J", "DOC-0101", "PREC-S02-SC-001"),
    )
    con.execute(
        "INSERT INTO method_j_precedents VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            "PREC-S02-SC-002",
            "Paschim Banga Khet Mazdoor Samity v. State of West Bengal",
            "(1996) 4 SCC 37",
            "Supreme Court of India",
            "Sector J2: Health & Art. 21",
            "Failure to provide timely emergency medical treatment violates Article 21.",
            "Non-emergency elective care does not trigger Article 21 emergency override.",
            "",
            "DOC-0105",
            "Regulation 1",
        ),
    )
    con.execute(
        "INSERT INTO k7_pairwise_edges VALUES (?,?,?,?)",
        ("B_J", "B_to_J", "DOC-0101->DOC-0102", "PREC-S02-SC-002"),
    )
    con.execute(
        "INSERT INTO method_j_sector_reports VALUES (?,?)",
        ("sector_j2_health_art21_canopy_report.md", "<!-- PAGE 2 OF 5 -->\nShiva Kant Jha Article 21 emergency cardiac stent reimbursement principle."),
    )
    con.execute(
        "INSERT INTO method_j_sector_reports VALUES (?,?)",
        ("audits_orthogonal/chat_session_j2_orthogonal_audit_report.md", "<!-- PAGE 1 OF 3 -->\nOrthogonal audit covering DOC-0101 cardiac emergency ceilings."),
    )
    con.execute(
        "INSERT INTO horizontal_mesh_digests VALUES (?,?,?)",
        ("pass1_bilateral_90deg/audit_01.md", "pass1_bilateral_90deg", "Bilateral pass linking DOC-0101 emergency cardiac stent rules with DOC-0102."),
    )

    con.execute("INSERT INTO transcripts_fts(transcripts_fts) VALUES('rebuild')")
    con.execute("INSERT INTO method_q_fts(method_q_fts) VALUES('rebuild')")
    con.commit()
    con.close()

    return {
        "db_path": db_path,
        "cas_sources": cas_sources,
        "assets_dir": tmp_path / "assets",
        "excerpt_dir": tmp_path / "excerpts",
        "pdf1": pdf1,
    }
