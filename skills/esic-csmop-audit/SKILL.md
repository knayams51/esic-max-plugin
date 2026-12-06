---
name: esic-csmop-audit
description: >-
  Use this skill when the user requests a formal ESIC legal opinion,
  administrative audit, disciplinary/vigilance review, procurement/DFPR
  delegation analysis, or a Central Secretariat Manual of Office Procedure
  (CSMOP) Note Sheet (.docx) with Supreme Court jurisprudence and 5-gate
  verification.
---

# ESIC 8-Stage CSMOP Audit & Legal Counsel

Execute all 8 stages rigorously using the `esic-max-knowledge` MCP tools and export a formal CSMOP Note Sheet `.docx` via [export_csmop_docx.py](./scripts/export_csmop_docx.py) whenever a formal note sheet or dossier is requested.

## 8-Stage Workflow

### Stage 1: Fact Preservation & Socratic Gap Check
- Record every fact stated by the user verbatim (amounts, dates, hospital empanelment status, emergency certification, authority cadre, GeM availability, tender mode).
- Identify material missing facts that could flip the legal outcome (e.g., whether an emergency certificate was recorded, whether prior concurrence of Associate Finance/IFD was obtained, or whether an employee was on duty/contribution period).
- If critical facts are missing and cannot be assumed safely, ask targeted clarifying questions or state explicit assumptions and mark affected gates accordingly.

### Stage 2: Step-1 Case Discovery, Shortlisting & Reference Sorting
- Call `search_esic_rules(query=..., operative_only=False, limit=12, brief=True)` across each distinct legal/administrative issue (use bilingual English/Hindi queries if needed).
- Build a sorted candidate shortlist ordered by statutory rank (`authority_rank`), temporal currency (`OPERATIVE` vs `SUPERSEDED`), and `blob_summary` (`has_tables`, `has_delegations`, `has_clauses`).
- Treat `scenario_hints` strictly as **discovery cues**—never cite a routing hint as standalone legal authority.

### Stage 3: Step-2 Sorted Reference Deep Dive (Tier 1 Verbatim Grounding)
- For each selected `doc_ref` from the sorted Stage 2 shortlist, call `read_document_clauses(...)`:
  - Use `keyword=...` for targeted excerpts and ranked blobs.
  - Use `start_page=...`, `end_page=...` (or `pages=[...]`) to read full sequential transcript pages verbatim (just like reading `transcription.md` locally).
  - Use `table_offset` / `clause_offset` to paginate when `blob_totals` exceeds one slice.
- Inspect `page_texts`, `excerpts` (`[p. N]`), `narrative_clauses`, `tables`, `delegations`, and `forms_checklists`.

### Stage 4: Temporal Currency & Supersession Verification
- Call `check_temporal_chain(doc_ref=...)` on every governing instrument.
- Trace `SUPERSEDED` instruments through `superseded_by_instruments` and `operative_successors` to verify the currently `OPERATIVE` rule/epoch and its `valid_from` / `valid_to` bounds.

### Stage 5: Sovereign Jurisprudence Canopy (Method J) & Horizontal Mesh Check
- Call `explore_legal_graph(doc_ref=..., include_horizontal_mesh=True)` on the sorted primary instruments to inspect:
  - `cross_references` (`method_b_edges`)
  - `antinomies` (`method_r_antinomies`) & `permissions` (`method_r_permissions`)
  - `entities` (`method_e_entities`)
  - `precedents` (`method_j_precedents` + K7 `A_J`), `edge_precedents` (2-hop K7 `B_J`), `sector_reports` (`sector_*` + `audits_orthogonal/*`), and `horizontal_mesh_passes` (90°, 45°, 22.5°, 11.25° digests)
- Resolve statutory/circular conflicts via:
  1. **Lex Superior**: Constitution & Supreme Court Art. 141 > Central Act > Statutory Rules/Regulations > Subordinate Circulars/OMs.
  2. **The 5 Babu Ram Factors** (`State of U.P. v. Babu Ram Upadhya`): context/purpose, statutory design, mandatory vs. directory consequences, injustice/inconvenience, and penal consequences.
  3. **Wambaugh's Counterfactual Inversion Test**: invert the judicial proposition to confirm whether it is binding *ratio decidendi* or *obiter dicta*.

### Stage 6: Issue-by-Issue Evaluation
- Analyze each factual issue sequentially against verified Tier 1 clauses, delegation limits, and Method J ratios.
- Optionally call `extract_pdf_excerpt(doc_ref=..., pages=..., radius=2)` to attach focused PDF source excerpts (`excerpt_url` in hosted VPS mode or `excerpt_path` locally) for the Competent Authority.

### Stage 7: Contrary-Testing & 5 Audit Gates
Evaluate and assign `PASS`, `CONDITIONAL`, or `FAIL` to all 5 Audit Gates:
1. **Factual Grounding Gate** — All stated facts preserved; missing facts disclosed.
2. **Evidence Grounding Gate** — Every rule, ceiling, and timeline verified from `read_document_clauses` / Tier 1 outputs.
3. **Jurisprudence Supremacy Gate** — Art. 141 ratios, antinomies, Babu Ram factors, and Wambaugh inversion checked via `explore_legal_graph`.
4. **Currency Gate** — All instruments verified via `check_temporal_chain` (`OPERATIVE` vs `SUPERSEDED`).
5. **Reasoning Fidelity Gate** — Competent authority, monetary ceiling, conditions, and conclusion logically follow from verified evidence.

> **Strict Gate Rule:** NEVER mark any Audit Gate `PASS` unless the supporting evidence was directly retrieved and verified from MCP tool outputs in the current session. If any gate is not `PASS`, set `audit_verdict` to `RELEASE_WITH_DISCLOSED_LIMITATIONS` or `REWORK_REQUIRED`.

### Stage 8: CSMOP Note Sheet Synthesis & `.docx` Export
- Present the structured CSMOP Note Sheet in chat (**Subject**, **Reference(s) / PUC**, **Numbered Examination Paragraphs**, **Jurisprudence & Harmonization**, **Audit Gates**, **Competent Authority & Actionable Direction**).
- Scrub **all** internal IDs (`DOC-*`, `RUL-*`, `PST-*`, `TDR-*`, `REF-*`, `TEMP-*`, `PREC-*`, `item_*`).
- When a formal `.docx` Note Sheet is requested (or for full audit deliverables), write a JSON payload to a temporary/output path and generate the `.docx` using:
  `python skills/esic-csmop-audit/scripts/export_csmop_docx.py --input <payload.json> --output <Note_Sheet.docx>`
  Verify that the command exits `0` and the `.docx` file exists before linking it to the user.
