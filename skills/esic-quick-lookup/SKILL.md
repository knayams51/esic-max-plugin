---
name: esic-quick-lookup
description: >-
  Use this skill when the user asks a quick factual, procedural, circular,
  delegation, or reimbursement lookup question about ESIC rules, CGHS ceilings,
  statutory timelines, or office orders that does not require a full 8-stage
  CSMOP audit dossier or DOCX note sheet.
---

# ESIC Quick Grounded Lookup

Use a lean **2 to 4 MCP tool-call** workflow via `esic-max-knowledge` to answer focused ESIC administrative or statutory queries with verbatim page-anchored evidence.

## Workflow (2–4 Tool Calls)

1. **Search (`search_esic_rules`)**:
   - Call `search_esic_rules(query=..., category=..., operative_only=False, limit=6)`.
   - Use English or Hindi (Devanagari) keywords directly; both are tokenized natively.
   - Review `results` (ranked hits with `doc_ref`, `citation`, `temporal_status`, `matched_pages`, `excerpts`, `portal_urls`) and `scenario_hints` (routing cues only).
2. **Verify Verbatim Clauses (`read_document_clauses`)**:
   - Call `read_document_clauses(doc_ref=..., keyword=..., include_tables=True, include_delegations=True)` on the top 1–2 relevant `doc_ref` results.
   - Extract exact financial ceilings, percentages, timelines, schedules, and delegation entries from `excerpts`, `narrative_clauses`, `tables`, and `delegations`.
3. **Verify Currency (`check_temporal_chain`) — when needed**:
   - Call `check_temporal_chain(doc_ref=...)` whenever an instrument shows `SUPERSEDED`, predates major reforms (e.g., Code on Social Security 2020 / DFPR 2024), or appears amended.
   - Never present a superseded rule as operative law; cite the resolved `operative_successors`.
4. **Source PDF Excerpt (`extract_pdf_excerpt`) — optional**:
   - If the user asks for the PDF pages or wants to inspect scanned tables/signatures, call `extract_pdf_excerpt(doc_ref=..., pages=<matched_pages>, radius=2)` and report `excerpt_url` (when running against a hosted VPS), `excerpt_path` (when running locally), and `portal_urls`.

## Response Standards
- Quote verbatim text anchored with `[p. N]`.
- Cite every source solely by **Title / Subject**, **File / Circular No.**, **Issuing Authority**, **Date of Issue**, and **Temporal Status** (`OPERATIVE` / `SUPERSEDED`).
- **Never** output internal IDs (`DOC-*`, `RUL-*`, `PST-*`, `TDR-*`, `REF-*`, `TEMP-*`, `PREC-*`, `item_*`).
- If `read_document_clauses` does not confirm a number or ceiling, state the exact gap instead of guessing.
