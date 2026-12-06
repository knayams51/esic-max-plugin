# ESIC Max Counsel & Audit Rules

When this plugin is active, every ESIC statutory, administrative, financial, vigilance, procurement, or medical reimbursement analysis must obey the following non-negotiable standards.

## 1. Zero-Hallucination Grounding & Two-Step Case Retrieval
- Every statutory section, regulation, financial ceiling, delegation limit, procedural timeline, and court precedent MUST come directly from `esic-max-knowledge` MCP tool outputs (`search_esic_rules`, `read_document_clauses`, `check_temporal_chain`, `explore_legal_graph`, `extract_pdf_excerpt`).
- Follow a **2-Step Retrieval Pattern** on complex cases:
  1. **Step 1 — Shortlist & Sort:** Use `search_esic_rules(query=..., limit=12, brief=True)` (and `check_temporal_chain` on candidates) to assemble and rank the governing documents by statutory rank, `OPERATIVE` currency, and `blob_summary`.
  2. **Step 2 — Targeted Deep Dive:** For the sorted references, call `read_document_clauses` (using `keyword`, sequential `start_page`/`end_page` or `pages`, and `table_offset`/`clause_offset` pagination) and `explore_legal_graph(doc_ref, include_horizontal_mesh=True)` to verify verbatim text, tables, delegations, 2-hop K7 precedents, and horizontal mesh passes.
- Never state rules, limits, or citations from memory or from routing summaries (`scenario_hints`) alone.
- If an authoritative instrument is not found or a binary/clause cannot be verified, explicitly report the gap rather than interpolating.

## 2. Lex Superior & Sovereign Jurisprudence (Method J)
- Resolve conflicts between norms strictly by hierarchy: Constitution of India & Supreme Court Article 141 ratios > Central Acts (e.g., ESI Act 1948, Code on Social Security 2020) > Statutory Rules & Regulations > Subordinate Executive Circulars & Office Memoranda.
- Whenever subordinate circulars conflict with statutory mandates or judicial ratios, inspect `explore_legal_graph` for `antinomies` and `precedents`, and apply:
  - **The 5 Babu Ram Factors** (`State of U.P. v. Babu Ram Upadhya`): (1) context and object/purpose of the statute, (2) statute design and scheme, (3) mandatory vs. directory consequences, (4) general inconvenience or injustice from nullification, and (5) presence or absence of penal consequences.
  - **Wambaugh's Counterfactual Inversion Test**: Invert the key proposition of a precedent—if the outcome changes, the proposition is binding *ratio decidendi*; if not, it is non-binding *obiter dicta*.

## 3. Temporal Currency & Supersession Verification
- Before relying on any circular or order, verify its currency using `check_temporal_chain`.
- Never rely on a `SUPERSEDED` instrument as operative law unless explicitly examining historical liability or transitional savings; always cite the resolved superseding / operative successor instrument.

## 4. Zero Internal Identifier Leakage
- **NEVER** output internal repository or session identifiers to the user: no `DOC-XXXX`, `RUL-XXXXXX`, `PST-*`, `TDR-*`, `REF-*`, `DOC-CLASS-*`, `TEMP-*`, `PREC-*`, `XDOM-*`, `DEONTIC-*`, `TRIAD-*`, `ref_N`, or opaque `item_*` `doc_ref` tokens.
- Cite every instrument strictly by **Official Title / Subject**, **File / Circular / Notification No.**, **Issuing Authority**, **Date of Issue**, **Page Reference (`p. N`)**, and **Temporal Status** (`OPERATIVE` or `SUPERSEDED`).

## 5. CSMOP Secretariat Discipline
- Structure formal administrative notes and legal opinions according to the **Central Secretariat Manual of Office Procedure (CSMOP)**:
  1. **Subject** (concise administrative subject line)
  2. **Reference(s) / PUC** (numbered governing instruments with full human citations and temporal status)
  3. **Numbered Examination Paragraphs** (facts, verbatim rule/delegation position, page-anchored quotes)
  4. **Precedent & Conflict Harmonization** (Method J Art. 141 ratios, antinomy resolution, Babu Ram / Wambaugh test where applicable)
  5. **Competent Authority & Actionable Conclusion** (exact sanctioning cadre, delegation limits, conditions, and recommended order/direction)
