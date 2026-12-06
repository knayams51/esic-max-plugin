"""Generate a formal CSMOP Note Sheet (.docx) from a JSON audit payload.

Usage:
    python export_csmop_docx.py --input audit_payload.json --output CSMOP_Note_Sheet.docx
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from typing import Any, Sequence

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

INTERNAL_TOKEN_RE = re.compile(
    r"\b(?:"
    r"DOC-CLASS-\d+"
    r"|(?:DOC|RUL|PST|TDR|REF)-\d+(?::[A-Za-z0-9_-]+)*(?:-(?:SEC|ART|CL|ITEM)-\d+)?"
    r"|TEMP-(?:PENTAD|TETRAD|NOV\d+)-[A-Z0-9-]+"
    r"|PREC-[A-Z0-9-]+"
    r"|XDOM-Q-[A-Z0-9-]+"
    r"|DEONTIC-[A-Z0-9-]+"
    r"|TRIAD-[A-Z0-9-]+"
    r"|item_[0-9a-f]{8,}"
    r"|ref_\d+"
    r")\b_?",
    flags=re.IGNORECASE,
)


def scrub_internal_ids(text: str) -> str:
    """Ensure no internal repository or session token ever enters a CSMOP DOCX."""
    if not text:
        return ""
    cleaned = INTERNAL_TOKEN_RE.sub("the referenced official instrument", str(text))
    return re.sub(r"[ \t]{2,}", " ", cleaned)


def _set_cell_margins(
    cell: Any,
    top: int = 80,
    bottom: int = 80,
    left: int = 120,
    right: int = 120,
) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def build_csmop_docx(
    subject: str,
    references: Sequence[str],
    paragraphs: Sequence[tuple[str, str]],
    audit_verdict: str,
    gate_rows: Sequence[tuple[str, str, str]],
    out_path: Path,
    case_label: str = "ESIC Administrative Examination",
) -> Path:
    """Create a formal Central Secretariat Manual of Office Procedure (CSMOP) Note Sheet (.docx)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = docx.Document()

    section = doc.sections[0]
    section.page_width = Inches(8.27)
    section.page_height = Inches(11.69)
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.8)
    section.left_margin = Inches(0.9)
    section.right_margin = Inches(0.9)

    navy = RGBColor(0, 51, 102)
    charcoal = RGBColor(34, 34, 34)
    muted = RGBColor(90, 90, 90)

    def _style_run(
        run: Any,
        size: float = 10.5,
        bold: bool = False,
        color: RGBColor = charcoal,
    ) -> None:
        run.font.name = "Calibri"
        run.font.size = Pt(size)
        run.bold = bold
        run.font.color.rgb = color

    # Header Block
    p_hdr = doc.add_paragraph()
    p_hdr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_hdr.paragraph_format.space_after = Pt(8)
    r1 = p_hdr.add_run("EMPLOYEES' STATE INSURANCE CORPORATION\n")
    _style_run(r1, size=13.0, bold=True, color=navy)
    r2 = p_hdr.add_run("NOTE SHEET — CENTRAL SECRETARIAT OFFICE PROCEDURE (CSMOP)\n")
    _style_run(r2, size=10.0, bold=True, color=charcoal)
    r3 = p_hdr.add_run(
        f"Date: {datetime.now().strftime('%d.%m.%Y')}  |  {scrub_internal_ids(case_label)}"
    )
    _style_run(r3, size=9.0, color=muted)

    # Subject & Reference(s) / PUC Box
    tbl = doc.add_table(rows=2, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl._tbl.tblPr.append(
        parse_xml(
            f'<w:tblBorders {nsdecls("w")}>'
            '<w:top w:val="single" w:sz="8" w:space="0" w:color="003366"/>'
            '<w:bottom w:val="single" w:sz="8" w:space="0" w:color="003366"/>'
            '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CCCCCC"/>'
            '<w:left w:val="none"/><w:right w:val="none"/>'
            "</w:tblBorders>"
        )
    )

    _set_cell_margins(tbl.rows[0].cells[0])
    p_sub = tbl.rows[0].cells[0].paragraphs[0]
    _style_run(p_sub.add_run("Subject: "), size=10.5, bold=True, color=navy)
    _style_run(p_sub.add_run(scrub_internal_ids(subject)), size=10.5, bold=True, color=charcoal)

    _set_cell_margins(tbl.rows[1].cells[0])
    p_ref = tbl.rows[1].cells[0].paragraphs[0]
    _style_run(p_ref.add_run("Reference(s) / PUC:\n"), size=9.5, bold=True, color=navy)
    clean_refs = [scrub_internal_ids(r) for r in references if str(r).strip()]
    for idx, ref in enumerate(clean_refs or ["Verified ESIC Statutory Baseline"], 1):
        _style_run(p_ref.add_run(f"  {idx}. {ref}\n"), size=9.0, color=charcoal)

    # Numbered Secretariat Examination Paragraphs
    for idx, (heading, body) in enumerate(paragraphs, 1):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.15
        _style_run(p.add_run(f"{idx}. {scrub_internal_ids(heading)}\n"), size=10.5, bold=True, color=navy)
        _style_run(p.add_run(scrub_internal_ids(body)), size=10.0, color=charcoal)

    # Audit Gates Summary Table
    p_gate_hdr = doc.add_paragraph()
    p_gate_hdr.paragraph_format.space_before = Pt(10)
    _style_run(
        p_gate_hdr.add_run(f"Audit Verification Verdict: {scrub_internal_ids(audit_verdict)}"),
        size=10.5,
        bold=True,
        color=navy,
    )

    if gate_rows:
        gtbl = doc.add_table(rows=len(gate_rows) + 1, cols=3)
        gtbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        gtbl.style = "Table Grid"
        for c_idx, h_txt in enumerate(("Audit Gate", "Status", "Verification Basis")):
            cell = gtbl.rows[0].cells[c_idx]
            _set_cell_margins(cell, top=50, bottom=50, left=80, right=80)
            _style_run(cell.paragraphs[0].add_run(h_txt), size=9.0, bold=True, color=navy)
        for r_idx, (gate, status, basis) in enumerate(gate_rows, 1):
            for c_idx, val in enumerate((scrub_internal_ids(gate), scrub_internal_ids(status), scrub_internal_ids(basis))):
                cell = gtbl.rows[r_idx].cells[c_idx]
                _set_cell_margins(cell, top=40, bottom=40, left=80, right=80)
                _style_run(cell.paragraphs[0].add_run(val), size=8.5, color=charcoal)

    # Signature / Submission Block
    p_sig = doc.add_paragraph()
    p_sig.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_sig.paragraph_format.space_before = Pt(18)
    _style_run(
        p_sig.add_run(
            "Submitted for kind perusal and orders of the Competent Authority.\n\n"
            "(Dealing Hand / Branch Officer)\n"
            "Employees' State Insurance Corporation"
        ),
        size=9.5,
        bold=False,
        color=charcoal,
    )

    doc.save(str(out_path))
    return out_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export CSMOP Note Sheet (.docx) from JSON payload.")
    parser.add_argument("--input", type=Path, required=True, help="Path to JSON payload file.")
    parser.add_argument("--output", type=Path, required=True, help="Output .docx path.")
    args = parser.parse_args(argv)

    data: dict[str, Any] = json.loads(args.input.read_text(encoding="utf-8"))
    raw_paras = data.get("paragraphs") or []
    paragraphs: list[tuple[str, str]] = []
    for p in raw_paras:
        if isinstance(p, dict):
            paragraphs.append((str(p.get("heading", "Examination")), str(p.get("body", ""))))
        elif isinstance(p, (list, tuple)) and len(p) >= 2:
            paragraphs.append((str(p[0]), str(p[1])))

    raw_gates = data.get("audit_gates") or []
    gate_rows: list[tuple[str, str, str]] = []
    for g in raw_gates:
        if isinstance(g, dict):
            gate_rows.append((str(g.get("gate", "")), str(g.get("status", "")), str(g.get("basis", ""))))
        elif isinstance(g, (list, tuple)) and len(g) >= 3:
            gate_rows.append((str(g[0]), str(g[1]), str(g[2])))

    out = build_csmop_docx(
        subject=str(data.get("subject") or "ESIC Administrative Note Sheet"),
        references=[str(r) for r in (data.get("references") or [])],
        paragraphs=paragraphs,
        audit_verdict=str(data.get("audit_verdict") or "RELEASE_WITH_DISCLOSED_LIMITATIONS"),
        gate_rows=gate_rows,
        out_path=args.output,
        case_label=str(data.get("case_label") or "ESIC Administrative Examination"),
    )
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
