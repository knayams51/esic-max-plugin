"""Read-only QABERT-J SQLite retrieval engine for ESIC Max MCP tools."""

from __future__ import annotations

from bisect import bisect_right
import json
import re
import sqlite3
import zlib
from pathlib import Path
from typing import Any, Optional, Sequence

from mcp_server.sanitizer import RefCodec, sanitize_payload, sanitize_user_text

STOPWORDS: set[str] = {
    # English
    "the", "is", "at", "which", "on", "for", "to", "a", "an", "in", "and", "or",
    "of", "by", "with", "as", "from", "that", "it", "are", "be", "this", "was",
    "have", "has", "had", "can", "could", "shall", "should", "would", "may",
    "under", "per", "into", "when", "where", "what", "who", "how", "why",
    "non", "pre", "post", "sub", "ex",
    # Hindi function words / postpositions
    "के", "की", "को", "का", "में", "से", "पर", "है", "हैं", "था", "थी", "थे",
    "और", "तथा", "एवं", "या", "एक", "यह", "वह", "इस", "उस", "कि", "जो",
    "हो", "ही", "भी", "नहीं", "द्वारा", "लिए", "हेतु",
}

EXPANSION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "stent": ("sst", "super speciality", "cghs", "emergency", "non-empanelled", "cardiac"),
    "heart": ("cardiac", "sst", "super speciality", "emergency", "reimbursement"),
    "cardiac": ("heart", "stent", "sst", "super speciality", "cghs"),
    "surgery": ("sst", "super speciality", "cghs", "tariff", "emergency"),
    "empanelled": ("sst", "tie-up", "reimbursement", "cghs", "referral"),
    "private": ("non-empanelled", "tie-up", "reimbursement", "emergency"),
    "45a": ("45a", "assessment", "show cause", "c-18", "santhakumar"),
    "85b": ("85b", "damages", "31c", "mens rea", "hmt"),
    "39": ("interest", "31a", "goetze", "12%"),
    "gem": ("gem", "non-availability", "pac", "gfr", "procurement"),
    "procurement": ("dfpr", "gfr", "gem", "tender", "sanction"),
    "ms": ("medical superintendent", "delegation", "dfpr"),
    "transfer": ("transfer", "rotation", "policy", "tenure"),
    "macp": ("macp", "upgradation", "dopt", "screening"),
    "vigilance": ("cvc", "rule 14", "disciplinary", "karunakar", "jankiraman"),
    "maternity": ("maternity", "benefit", "confinement", "section 50"),
}

PAGE_MARKER_RE = re.compile(
    r"<!--\s*PAGE\s+(\d+)\s+OF\s+\d+.*?-->"
    r"|<!--\s*PAGE_BREAK\s*:\s*Page\s+(\d+)\s*-->"
    r"|(?:^|\n)\s*---\s*Page\s+(\d+)\s*---"
    r"|(?:^|\n)\s*#{1,3}\s*Page\s+(\d+)\b",
    re.IGNORECASE,
)
HTML_COMMENT_RE = re.compile(r"<!--[^>]*-->")
HEX_FILENAME_RE = re.compile(r"^[0-9a-f]{20,}(?:[\s·._-]+[a-z0-9]{2,5})*$", re.IGNORECASE)
INTERNAL_ONLY_TITLE_RE = re.compile(r"^(?:DOC|RUL|PST|TDR|REF)-\d+$", re.IGNORECASE)
SUBJECT_LINE_RE = re.compile(
    r"(?:^|\n)\s*(?:Subject|Sub\.?|विषय)\s*[:\-–]\s*([^\n]{8,160})",
    re.IGNORECASE,
)
TOKEN_RE = re.compile(r"[\w\u0900-\u097F]{2,}")
ALNUM_DEVA_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]")


def _strip_frontmatter(text: str) -> str:
    if not text or not text.startswith("---"):
        return text
    lines = text.splitlines()
    for idx in range(1, min(len(lines), 600)):
        if lines[idx].strip() == "---":
            return "\n".join(lines[idx + 1 :])
    return text


def humanize_title(clean_title: str, transcript_text: str = "") -> str:
    """Replace MD5-hex, Untitled, or raw ID titles using subject/header extraction."""
    raw = (clean_title or "").strip()
    needs_humanize = (
        not raw
        or HEX_FILENAME_RE.match(raw) is not None
        or "untitled" in raw.lower()
        or INTERNAL_ONLY_TITLE_RE.match(raw) is not None
    )
    if not needs_humanize:
        return raw

    if transcript_text:
        body = _strip_frontmatter(transcript_text)
        head = HTML_COMMENT_RE.sub("", body[:3000])
        m = SUBJECT_LINE_RE.search(head)
        if m:
            subj = re.sub(r"\s+", " ", m.group(1)).strip(" .:-–_|")
            if len(subj) >= 8 and len(ALNUM_DEVA_RE.findall(subj)) >= 5 and not HEX_FILENAME_RE.match(subj):
                return subj[:140]
        for line in head.splitlines():
            s = re.sub(r"\s+", " ", line).strip(" .:-–#*_|@'\"")
            low = s.lower()
            if (
                len(s) >= 12
                and len(ALNUM_DEVA_RE.findall(s)) >= 6
                and "ocr conf" not in low
                and not HEX_FILENAME_RE.match(s)
                and not re.search(r"\b[0-9a-f]{24,}\b", low)
                and not low.startswith(
                    (
                        "http",
                        "page ",
                        "canonical_id",
                        "title:",
                        "url:",
                        "portal:",
                        "date:",
                        "---",
                        "category:",
                        "sha256:",
                        "pdf_rel_path:",
                        "[incomplete_source",
                        "regd.",
                        "rni ",
                    )
                )
            ):
                return s[:140]
    return "ESIC Regional Circular / Order"


def humanize_title_and_citation(
    clean_title: str,
    display_citation: str,
    transcript_text: str = "",
) -> tuple[str, str]:
    """Return consistent humanized (title, display_citation)."""
    raw_title = (clean_title or "").strip()
    raw_cit = (display_citation or raw_title).strip()
    nice_title = humanize_title(raw_title, transcript_text)
    if nice_title != raw_title and raw_title and raw_title in raw_cit:
        nice_cit = raw_cit.replace(raw_title, nice_title, 1)
    elif nice_title != raw_title:
        nice_cit = nice_title
    else:
        nice_cit = raw_cit
    return nice_title, nice_cit


def tokenize(text: str) -> list[str]:
    """Extract normalized English + Devanagari (Hindi) tokens."""
    raw = TOKEN_RE.findall((text or "").lower())
    seen: list[str] = []
    for tok in raw:
        clean = tok.replace('"', "").strip("_")
        if len(clean) < 2:
            continue
        if clean not in STOPWORDS and clean not in seen:
            seen.append(clean)
    return seen


def _expanded_synonyms(tokens: Sequence[str]) -> list[str]:
    expanded: list[str] = []
    for tok in tokens:
        for syn in EXPANSION_SYNONYMS.get(tok, ()):
            for part in TOKEN_RE.findall(syn.lower()):
                clean = part.replace('"', "").strip("_")
                if len(clean) >= 2 and clean not in tokens and clean not in STOPWORDS and clean not in expanded:
                    expanded.append(clean)
    return expanded


def build_fts_queries(tokens: list[str]) -> tuple[str, str, str]:
    """Return strict (all AND), focused (top-3 specific AND), and broad (OR) FTS5 queries."""
    if not tokens:
        return "", "", ""
    core = tokens[:8]
    strict_expr = " AND ".join(f'"{t}"' for t in core)
    specific = sorted(core, key=len, reverse=True)[:3]
    focus_expr = " AND ".join(f'"{t}"' for t in specific) if len(specific) >= 2 else strict_expr

    expanded = list(core) + _expanded_synonyms(core)
    broad_expr = " OR ".join(f'"{t}"' for t in expanded[:18])
    return strict_expr, focus_expr, broad_expr


def parse_page_markers(transcript_text: str) -> list[tuple[int, int]]:
    """Return sorted (char_offset, page_number) pairs for all supported page markers."""
    markers: list[tuple[int, int]] = []
    for m in PAGE_MARKER_RE.finditer(transcript_text):
        pg_str = next((g for g in m.groups() if g is not None), None)
        if pg_str is not None:
            markers.append((m.start(), int(pg_str)))
    return markers


def extract_page_range(
    transcript_text: str,
    page_numbers: Sequence[int],
    max_chars: int = 16000,
    max_pages: int = 6,
) -> list[dict[str, Any]]:
    """Extract full verbatim text for specific 1-based page numbers sequentially."""
    if not transcript_text:
        return []
    body = _strip_frontmatter(transcript_text)
    markers = parse_page_markers(body)
    wanted = [int(p) for p in page_numbers if int(p) >= 1]
    if not wanted:
        return []

    if not markers:
        if 1 not in wanted:
            return []
        cleaned = HTML_COMMENT_RE.sub("", body).strip()
        truncated = len(cleaned) > max_chars
        return [{"page": 1, "text": cleaned[:max_chars], "truncated": truncated}]

    # Map each page number to its (start, end) character span in body
    spans: dict[int, tuple[int, int]] = {}
    for idx, (start_pos, pg_num) in enumerate(markers):
        end_pos = markers[idx + 1][0] if idx + 1 < len(markers) else len(body)
        if pg_num not in spans:
            spans[pg_num] = (start_pos, end_pos)
        else:
            prev_lo, _ = spans[pg_num]
            spans[pg_num] = (prev_lo, end_pos)

    out: list[dict[str, Any]] = []
    remaining = max_chars
    for pg in wanted:
        if pg not in spans or remaining <= 0 or len(out) >= max_pages:
            continue
        lo, hi = spans[pg]
        raw_slice = PAGE_MARKER_RE.sub("", body[lo:hi])
        raw_slice = HTML_COMMENT_RE.sub("", raw_slice)
        cleaned = re.sub(r"\n{3,}", "\n\n", raw_slice).strip()
        truncated = len(cleaned) > remaining
        out.append(
            {
                "page": pg,
                "text": cleaned[:remaining],
                "truncated": truncated,
            }
        )
        remaining -= min(len(cleaned), remaining)
    return out


def extract_verbatim_excerpts(
    transcript_text: str,
    tokens: Sequence[str],
    max_excerpts: int = 3,
    window_chars: int = 440,
) -> tuple[list[str], list[int]]:
    """Extract verbatim transcript excerpts and accurate 1-based page numbers."""
    if not transcript_text:
        return [], []
    transcript_text = _strip_frontmatter(transcript_text)

    text_lower = transcript_text.lower()
    page_markers = parse_page_markers(transcript_text)
    marker_offsets = [pos for pos, _ in page_markers]

    def _page_at(pos: int) -> int:
        if not page_markers:
            return 1
        idx = bisect_right(marker_offsets, pos) - 1
        return page_markers[idx][1] if idx >= 0 else page_markers[0][1]

    search_tokens = list(tokens[:10])
    for syn in _expanded_synonyms(tokens[:6]):
        if syn not in search_tokens and len(search_tokens) < 14:
            search_tokens.append(syn)

    candidates: list[tuple[int, int]] = []
    for tok in search_tokens:
        start = 0
        hits_for_tok = 0
        while hits_for_tok < 4:
            idx = text_lower.find(tok, start)
            if idx == -1:
                break
            candidates.append((idx, len(tok)))
            start = idx + max(120, len(tok))
            hits_for_tok += 1

    if not candidates:
        clean_head = HTML_COMMENT_RE.sub("", PAGE_MARKER_RE.sub(" ", transcript_text[:window_chars]))
        clean_head = re.sub(r"\s+", " ", clean_head).strip()
        first_pg = page_markers[0][1] if page_markers else 1
        return ([f"[p. {first_pg}] {clean_head}"] if clean_head else []), [first_pg]

    scored: list[tuple[int, int]] = []
    seen_buckets: set[tuple[int, int]] = set()
    core_set = list(tokens[:10])
    for pos, _ in candidates:
        pg = _page_at(pos)
        bucket = (pg, pos // 350)
        if bucket in seen_buckets:
            continue
        seen_buckets.add(bucket)
        win_lo = max(0, pos - 120)
        win_hi = min(len(transcript_text), pos + window_chars)
        slice_low = text_lower[win_lo:win_hi]
        score = sum(2 for t in core_set if t in slice_low) + sum(1 for t in search_tokens if t in slice_low)
        scored.append((score, pos))

    scored.sort(key=lambda x: (-x[0], x[1]))
    excerpts: list[str] = []
    pages: list[int] = []
    for _, pos in scored[:max_excerpts]:
        lo = max(0, pos - 120)
        hi = min(len(transcript_text), pos + window_chars)
        snippet = PAGE_MARKER_RE.sub(" ", transcript_text[lo:hi])
        snippet = HTML_COMMENT_RE.sub(" ", snippet)
        snippet = re.sub(r"\s+", " ", snippet).strip()
        if snippet:
            pg = _page_at(pos)
            excerpts.append(f"[p. {pg}] {snippet}")
            if pg not in pages:
                pages.append(pg)

    return excerpts, (pages or [page_markers[0][1] if page_markers else 1])


def _normalize_scenario_key(tier: str, title: str, intent: str) -> tuple[str, str, str]:
    clean_t = re.sub(r"(?:\(\s*ref\s*#\d+\s*\)|#\d+\b)", "", title or "", flags=re.IGNORECASE)
    clean_t = re.sub(r"\s+", " ", clean_t).strip().lower()
    clean_i = re.sub(r"(?:\(\s*ref\s*#\d+\s*\)|#\d+\b)", "", intent or "", flags=re.IGNORECASE)
    clean_i = re.sub(r"\s+", " ", clean_i).strip().lower()[:140]
    return (tier.upper(), clean_t, clean_i)


class MaxRetriever:
    """Strictly read-only deterministic retrieval engine over max_runtime.sqlite."""

    def __init__(self, runtime_db_path: Path, codec: RefCodec) -> None:
        self.db_path = runtime_db_path
        self.codec = codec

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.is_file():
            raise FileNotFoundError(f"Runtime database not found: {self.db_path}")
        con = sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con

    def _safe_fts_rows(
        self,
        con: sqlite3.Connection,
        sql: str,
        params: Sequence[Any],
    ) -> list[sqlite3.Row]:
        try:
            return con.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []

    def _resolve_supersession(
        self,
        con: sqlite3.Connection,
        uid: str,
        superseded_by_uid: Optional[str],
        uid_to_citation: dict[str, str],
    ) -> dict[str, Any]:
        """Resolve DOC-* or TEMP-* supersession pointers via documents + method_t_chains."""
        sup_raw = (superseded_by_uid or "").strip()
        resolved_nodes: list[dict[str, Any]] = []
        operative_nodes: list[dict[str, Any]] = []
        chains_out: list[dict[str, Any]] = []

        # Collect method_t_doc_status entries for this uid
        status_rows = con.execute(
            "SELECT chain_id, epoch_id, status, valid_from, valid_to, superseded_by "
            "FROM method_t_doc_status WHERE uid = ? LIMIT 10",
            (uid,),
        ).fetchall()

        chain_ids: list[str] = []
        for sr in status_rows:
            cid = sr["chain_id"]
            if cid and cid not in chain_ids and cid != "TEMPORAL_ROUTER":
                chain_ids.append(cid)
            if not sup_raw and sr["superseded_by"]:
                sup_raw = str(sr["superseded_by"]).strip()

        if sup_raw and not chain_ids and sup_raw.upper().startswith("TEMP-"):
            for cr in con.execute(
                "SELECT chain_id FROM method_t_chains WHERE epochs_json LIKE ? LIMIT 5",
                (f"%{sup_raw}%",),
            ):
                if cr["chain_id"] not in chain_ids:
                    chain_ids.append(cr["chain_id"])

        def _doc_summary(target_uid: str) -> Optional[dict[str, Any]]:
            row = con.execute(
                "SELECT uid, clean_title, display_citation, publish_date, temporal_status, transcription_text "
                "FROM documents WHERE uid = ?",
                (target_uid,),
            ).fetchone()
            if not row:
                return None
            _, nice_cit = humanize_title_and_citation(
                row["clean_title"], row["display_citation"], row["transcription_text"]
            )
            uid_to_citation[target_uid] = nice_cit
            return {
                "doc_ref": self.codec.encode(target_uid),
                "citation": nice_cit,
                "publish_date": row["publish_date"] or "",
                "temporal_status": row["temporal_status"] or "OPERATIVE",
            }

        # Case 1: sup_raw is directly a document UID
        if sup_raw and not sup_raw.upper().startswith("TEMP-"):
            ds = _doc_summary(sup_raw)
            if ds:
                resolved_nodes.append(ds)

        # Case 2: Inspect method_t_chains epochs
        seen_resolved_refs: set[str] = {n["doc_ref"] for n in resolved_nodes}
        seen_op_refs: set[str] = set()
        for cid in chain_ids:
            crow = con.execute(
                "SELECT chain_id, subject, supersession_legal_principle, epochs_json "
                "FROM method_t_chains WHERE chain_id = ?",
                (cid,),
            ).fetchone()
            if not crow:
                continue
            try:
                epochs = json.loads(crow["epochs_json"] or "[]")
            except Exception:
                epochs = []

            ep_by_id = {
                str(ep.get("epoch_id") or ""): ep
                for ep in epochs
                if isinstance(ep, dict) and ep.get("epoch_id")
            }

            # Follow sup_raw epoch pointer
            if sup_raw and sup_raw in ep_by_id:
                target_ep = ep_by_id[sup_raw]
                for gn in target_ep.get("governing_nodes") or []:
                    ds = _doc_summary(str(gn))
                    if ds and ds["doc_ref"] not in seen_resolved_refs:
                        seen_resolved_refs.add(ds["doc_ref"])
                        resolved_nodes.append(ds)

                # Walk forward to terminal/operative epoch
                cur_ep = target_ep
                visited: set[str] = {sup_raw}
                while cur_ep:
                    st = str(cur_ep.get("status") or "").upper()
                    nxt_id = str(cur_ep.get("superseded_by") or "")
                    if st in {"OPERATIVE", "IN_FORCE"} or not nxt_id or nxt_id in visited or nxt_id not in ep_by_id:
                        for gn in cur_ep.get("governing_nodes") or []:
                            ds = _doc_summary(str(gn))
                            if ds and ds["doc_ref"] not in seen_op_refs:
                                seen_op_refs.add(ds["doc_ref"])
                                operative_nodes.append(ds)
                        break
                    visited.add(nxt_id)
                    cur_ep = ep_by_id[nxt_id]

            # Build sanitized timeline for this chain
            clean_epochs: list[dict[str, Any]] = []
            for ep in epochs:
                if not isinstance(ep, dict):
                    continue
                gov_list: list[dict[str, Any]] = []
                for gn in ep.get("governing_nodes") or []:
                    ds = _doc_summary(str(gn))
                    if ds:
                        gov_list.append(ds)
                clean_epochs.append(
                    {
                        "era_name": ep.get("era_name") or "",
                        "status": ep.get("status") or "OPERATIVE",
                        "valid_from": ep.get("valid_from") or "",
                        "valid_to": ep.get("valid_to") or "",
                        "governing_instruments": gov_list,
                    }
                )
            chains_out.append(
                {
                    "subject": crow["subject"] or "",
                    "legal_principle": crow["supersession_legal_principle"] or "",
                    "epochs": clean_epochs,
                }
            )

        # Fallback: if operative_nodes still empty, grab OPERATIVE epochs from chains
        if not operative_nodes and chains_out:
            for ch in chains_out:
                for ep in ch["epochs"]:
                    if str(ep.get("status", "")).upper() in {"OPERATIVE", "IN_FORCE"}:
                        for gov in ep.get("governing_instruments", []):
                            if gov["doc_ref"] not in seen_op_refs:
                                seen_op_refs.add(gov["doc_ref"])
                                operative_nodes.append(gov)

        # If resolved_nodes empty, use operative_nodes
        if not resolved_nodes and operative_nodes:
            resolved_nodes = list(operative_nodes)

        summary_cit = "; ".join(n["citation"] for n in resolved_nodes[:2])
        return {
            "superseded_by_instruments": resolved_nodes,
            "superseded_by_citation": summary_cit,
            "operative_successors": operative_nodes,
            "status_records": [
                {
                    "status": sr["status"],
                    "valid_from": sr["valid_from"] or "",
                    "valid_to": sr["valid_to"] or "",
                }
                for sr in status_rows
            ],
            "chains": chains_out,
        }

    def search_esic_rules(
        self,
        query: str,
        category: Optional[str] = None,
        operative_only: bool = False,
        limit: int = 6,
        brief: bool = False,
    ) -> dict[str, Any]:
        """Search ESIC documents via bilingual FTS5 + lexically gated Method Q/B + Method T."""
        safe_limit = max(1, min(int(limit), 20))
        tokens = tokenize(query)
        strict_q, focus_q, broad_q = build_fts_queries(tokens)
        if not tokens:
            return {
                "query": query,
                "normalized_tokens": [],
                "total_hits": 0,
                "results": [],
                "scenario_hints": [],
            }

        con = self._connect()
        try:
            doc_scores: dict[str, float] = {}
            doc_methods: dict[str, set[str]] = {}
            doc_hint_pages: dict[str, list[int]] = {}
            uid_to_citation: dict[str, str] = {}

            def _add_doc(uid: str, score: float, method: str) -> None:
                if not uid:
                    return
                doc_scores[uid] = doc_scores.get(uid, 0.0) + score
                doc_methods.setdefault(uid, set()).add(method)

            # 1. Method A: FTS5/BM25 over Tier 1 transcripts
            method_a_best: dict[str, float] = {}
            want_aux = any(
                w in tokens for w in ("tender", "bid", "rfp", "transfer", "posting", "relieving")
            )
            for expr, mult in ((strict_q, 3.0), (focus_q, 2.0), (broad_q, 0.85)):
                if not expr:
                    continue
                sql = """
                    SELECT d.uid, d.category, d.authority_rank, d.temporal_status,
                           d.clean_title, d.transcription_text,
                           bm25(transcripts_fts, 5.0, 3.0, 2.0, 1.0) AS rscore
                    FROM transcripts_fts f
                    JOIN documents d ON d.rowid = f.rowid
                    WHERE transcripts_fts MATCH ?
                """
                params: list[Any] = [expr]
                if category:
                    sql += " AND d.category = ?"
                    params.append(category)
                if operative_only:
                    sql += " AND (d.temporal_status IS NULL OR d.temporal_status != 'SUPERSEDED')"
                sql += " ORDER BY rscore LIMIT ?"
                params.append(max(24, safe_limit * 4))

                for row in self._safe_fts_rows(con, sql, params):
                    uid = row["uid"]
                    nice_title = humanize_title(row["clean_title"], row["transcription_text"])
                    s = max(0.1, -float(row["rscore"])) * mult
                    title_low = nice_title.lower()
                    title_hits = sum(1 for t in tokens if t in title_low)
                    if title_hits:
                        s *= 1.0 + 0.35 * title_hits
                    if row["category"] == "rules":
                        s *= 1.35
                    elif not category and not want_aux:
                        s *= 0.45
                    if row["authority_rank"] in (0, 1):
                        s *= 1.15
                    elif row["authority_rank"] == 4 and HEX_FILENAME_RE.match(
                        (row["clean_title"] or "").strip()
                    ):
                        s *= 0.70
                    if row["temporal_status"] == "SUPERSEDED":
                        s *= 0.15
                    if s > method_a_best.get(uid, 0.0):
                        method_a_best[uid] = s
                if expr in (strict_q, focus_q) and len(method_a_best) >= max(8, safe_limit * 2):
                    break

            for uid, sc in method_a_best.items():
                _add_doc(uid, sc, "Method A (FTS5/BM25)")

            # 2. Method Q: Deduplicated & Lexically Gated Scenario Routing
            syns = _expanded_synonyms(tokens)
            scenario_hints: list[dict[str, Any]] = []
            seen_scenario_keys: set[tuple[str, str, str]] = set()
            method_q_best: dict[str, float] = {}
            cand_cache: dict[str, Optional[sqlite3.Row]] = {}

            def _get_doc_row(uid: str) -> Optional[sqlite3.Row]:
                if uid not in cand_cache:
                    cand_cache[uid] = con.execute(
                        "SELECT uid, category, authority_rank, temporal_status, clean_title, "
                        "display_citation, transcription_text FROM documents WHERE uid = ?",
                        (uid,),
                    ).fetchone()
                return cand_cache[uid]

            for q_expr, q_mult in ((focus_q, 1.5), (broad_q, 0.9)):
                if not q_expr:
                    continue
                q_sql = """
                    SELECT m.tier, m.scenario_id, m.title, m.intent, m.solution,
                           m.target_uids_json, m.pages_json,
                           bm25(method_q_fts, 3.0, 2.0, 1.0) AS qscore
                    FROM method_q_fts f
                    JOIN method_q_scenarios m ON m.id = f.rowid
                    WHERE method_q_fts MATCH ?
                    ORDER BY qscore
                    LIMIT 16
                """
                for qr in self._safe_fts_rows(con, q_sql, (q_expr,)):
                    s_key = _normalize_scenario_key(qr["tier"], qr["title"], qr["intent"])
                    targets = json.loads(qr["target_uids_json"] or "[]")
                    pages = json.loads(qr["pages_json"] or "[]")
                    tier_mult = {"APEX": 1.6, "MESO": 1.3, "MICRO": 1.15}.get(qr["tier"], 1.0)
                    raw_q = min(18.0, max(0.5, -float(qr["qscore"]))) * tier_mult * q_mult

                    any_target_passed = False
                    for idx_t, t_uid in enumerate(targets):
                        drow = _get_doc_row(str(t_uid))
                        if not drow:
                            continue
                        if category and drow["category"] != category:
                            continue
                        if operative_only and drow["temporal_status"] == "SUPERSEDED":
                            continue

                        nice_title = humanize_title(drow["clean_title"], drow["transcription_text"])
                        title_low = nice_title.lower()
                        text_low = (drow["transcription_text"] or "").lower()

                        core_title_hits = sum(1 for t in tokens if t in title_low)
                        core_text_hits = sum(1 for t in tokens if t in text_low)
                        syn_text_hits = sum(1 for s in syns if s in text_low)

                        # Strict lexical gate: prevents drifted APEX/MESO targets (e.g. Yoga/Environment Day)
                        if len(tokens) >= 2:
                            passes_gate = (
                                core_title_hits >= 1
                                or core_text_hits >= 2
                                or (core_text_hits >= 1 and syn_text_hits >= 1)
                            )
                        else:
                            passes_gate = core_title_hits >= 1 or core_text_hits >= 1

                        if not passes_gate:
                            continue

                        any_target_passed = True
                        pos_mult = 1.0 if idx_t == 0 else 0.75
                        lex_mult = 0.55 + 0.45 * (core_text_hits / max(1, len(tokens))) + 0.30 * core_title_hits
                        cat_mult = 1.25 if drow["category"] == "rules" else (0.55 if not category and not want_aux else 1.0)
                        temp_mult = 0.15 if drow["temporal_status"] == "SUPERSEDED" else 1.0
                        sc_val = raw_q * pos_mult * lex_mult * cat_mult * temp_mult
                        if sc_val > method_q_best.get(t_uid, 0.0):
                            method_q_best[t_uid] = sc_val
                        if pages:
                            doc_hint_pages.setdefault(t_uid, []).extend(
                                int(p) for p in pages if isinstance(p, int) or str(p).isdigit()
                            )

                    if any_target_passed and s_key not in seen_scenario_keys and len(scenario_hints) < 5:
                        seen_scenario_keys.add(s_key)
                        scenario_hints.append(
                            {
                                "tier": qr["tier"],
                                "title": qr["title"],
                                "intent": (qr["intent"] or "")[:240],
                                "solution": (qr["solution"] or "")[:360],
                            }
                        )

            for uid, sc in method_q_best.items():
                _add_doc(uid, sc, "Method Q (Lexically Gated)")

            # 3. Method B: 1-hop cross-domain expansion (also lexically gated)
            top_seeds = [
                uid for uid, _ in sorted(doc_scores.items(), key=lambda kv: kv[1], reverse=True)[:4]
            ]
            for seed in top_seeds:
                for edge in con.execute(
                    "SELECT target_uid, weight FROM method_b_edges "
                    "WHERE source_uid = ? ORDER BY weight DESC LIMIT 3",
                    (seed,),
                ):
                    t_uid = edge["target_uid"]
                    drow = _get_doc_row(t_uid)
                    if not drow:
                        continue
                    if category and drow["category"] != category:
                        continue
                    if operative_only and drow["temporal_status"] == "SUPERSEDED":
                        continue
                    nice_title = humanize_title(drow["clean_title"], drow["transcription_text"])
                    hay_low = f"{nice_title}\n{drow['transcription_text'][:12000]}".lower()
                    if not any(t in hay_low for t in tokens):
                        continue
                    w = float(edge["weight"] or 0.5)
                    if drow["temporal_status"] == "SUPERSEDED":
                        w *= 0.15
                    _add_doc(t_uid, 1.5 * w, "Method B (Cross-Domain)")

            ranked_uids = [
                uid
                for uid, _ in sorted(doc_scores.items(), key=lambda kv: kv[1], reverse=True)[:safe_limit]
            ]

            results: list[dict[str, Any]] = []
            for uid in ranked_uids:
                row = con.execute(
                    """
                    SELECT d.*, b.ext, b.byte_size, b.cas_rel_path, b.oversized_gt_50mb
                    FROM documents d
                    LEFT JOIN asset_blobs b ON b.sha256 = d.asset_sha256
                    WHERE d.uid = ?
                    """,
                    (uid,),
                ).fetchone()
                if not row:
                    continue

                nice_title, nice_cit = humanize_title_and_citation(
                    row["clean_title"], row["display_citation"], row["transcription_text"]
                )
                uid_to_citation[uid] = nice_cit
                if brief:
                    excerpts, pages = extract_verbatim_excerpts(
                        row["transcription_text"], tokens, max_excerpts=1, window_chars=200
                    )
                else:
                    excerpts, pages = extract_verbatim_excerpts(
                        row["transcription_text"], tokens, max_excerpts=3
                    )
                hint_pgs = [p for p in doc_hint_pages.get(uid, []) if 1 <= p <= max(1, int(row["page_count"] or 1))]
                merged_pages = list(dict.fromkeys([*pages, *hint_pgs]))[:6]
                urls = [
                    r["source_url"]
                    for r in con.execute(
                        "SELECT source_url FROM citations WHERE uid = ? "
                        "AND source_url LIKE 'http%' LIMIT 3",
                        (uid,),
                    )
                ]
                blob_row = con.execute(
                    "SELECT narrative_clauses_z IS NOT NULL AS has_clauses, "
                    "table_register_z IS NOT NULL AS has_tables, "
                    "authority_matrix_z IS NOT NULL AS has_delegations, "
                    "forms_checklists_z IS NOT NULL AS has_forms "
                    "FROM doc_processed_blobs WHERE uid = ?",
                    (uid,),
                ).fetchone()
                blob_summary = {
                    "has_clauses": bool(blob_row["has_clauses"]) if blob_row else False,
                    "has_tables": bool(blob_row["has_tables"]) if blob_row else False,
                    "has_delegations": bool(blob_row["has_delegations"]) if blob_row else False,
                    "has_forms": bool(blob_row["has_forms"]) if blob_row else False,
                }

                sup_citation = ""
                if row["temporal_status"] == "SUPERSEDED" or row["superseded_by_uid"]:
                    sup_info = self._resolve_supersession(
                        con, uid, row["superseded_by_uid"], uid_to_citation
                    )
                    sup_citation = sup_info["superseded_by_citation"]

                results.append(
                    {
                        "doc_ref": self.codec.encode(uid),
                        "citation": nice_cit,
                        "title": nice_title,
                        "official_file_no": row["official_file_no"] or "",
                        "publish_date": row["publish_date"] or "",
                        "issuing_authority": row["issuing_authority"] or "",
                        "signatory": row["signatory"] or "",
                        "category": row["category"],
                        "instrument_type": row["instrument_type"] or "",
                        "authority_rank": row["authority_rank"],
                        "page_count": int(row["page_count"] or 1),
                        "temporal_status": row["temporal_status"] or "OPERATIVE",
                        "superseded_by": sup_citation,
                        "score": round(doc_scores[uid], 3),
                        "matched_pages": merged_pages,
                        "excerpts": excerpts,
                        "portal_urls": urls,
                        "has_local_asset": bool(row["asset_sha256"]),
                        "asset_ext": row["ext"] or "",
                        "asset_bytes": int(row["byte_size"] or 0),
                        "blob_summary": blob_summary,
                        "source_methods": sorted(doc_methods.get(uid, set())),
                    }
                )

            payload = {
                "query": query,
                "normalized_tokens": tokens,
                "total_hits": len(results),
                "results": results,
                "scenario_hints": scenario_hints,
            }
            return sanitize_payload(payload, uid_to_citation)
        finally:
            con.close()

    def read_document_clauses(
        self,
        doc_ref: str,
        keyword: str = "",
        pages: Optional[Sequence[int]] = None,
        start_page: Optional[int] = None,
        end_page: Optional[int] = None,
        include_tables: bool = True,
        include_delegations: bool = True,
        clause_offset: int = 0,
        table_offset: int = 0,
    ) -> dict[str, Any]:
        """Extract page-anchored clauses, sequential verbatim page ranges, and paginated doc_processed_blobs."""
        con = self._connect()
        try:
            uid = self.codec.decode(doc_ref, con)
            if not uid:
                return {"error": "Invalid or unknown doc_ref."}

            doc = con.execute(
                "SELECT uid, clean_title, official_file_no, publish_date, issuing_authority, "
                "signatory, display_citation, temporal_status, page_count, transcription_text "
                "FROM documents WHERE uid = ?",
                (uid,),
            ).fetchone()
            if not doc:
                return {"error": "Document not found."}

            nice_title, nice_cit = humanize_title_and_citation(
                doc["clean_title"], doc["display_citation"], doc["transcription_text"]
            )
            uid_map = {uid: nice_cit}

            requested_pages: list[int] = []
            if pages:
                requested_pages.extend(int(p) for p in pages if int(p) >= 1)
            if start_page is not None:
                lo = max(1, int(start_page))
                hi = max(lo, int(end_page if end_page is not None else lo))
                for p in range(lo, min(hi, lo + 19) + 1):
                    if p not in requested_pages:
                        requested_pages.append(p)

            page_texts = (
                extract_page_range(doc["transcription_text"], requested_pages)
                if requested_pages
                else []
            )

            kw_tokens = tokenize(keyword) if keyword.strip() else tokenize(nice_title)
            excerpts, matched_pages = extract_verbatim_excerpts(
                doc["transcription_text"],
                kw_tokens,
                max_excerpts=5,
                window_chars=600,
            )

            blob = con.execute(
                "SELECT narrative_clauses_z, table_register_z, authority_matrix_z, forms_checklists_z "
                "FROM doc_processed_blobs WHERE uid = ?",
                (uid,),
            ).fetchone()

            narrative_clauses: list[dict[str, Any]] = []
            tables_out: list[dict[str, Any]] = []
            delegations_out: list[dict[str, Any]] = []
            forms_out: list[dict[str, Any]] = []
            blob_totals = {"clauses": 0, "tables": 0, "delegations": 0, "forms": 0}
            c_off = max(0, int(clause_offset))
            t_off = max(0, int(table_offset))

            def _rank_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
                if not kw_tokens:
                    return items
                scored = []
                for idx, item in enumerate(items):
                    blob_txt = json.dumps(item, ensure_ascii=False).lower()
                    hits = sum(1 for t in kw_tokens if t in blob_txt)
                    scored.append((-hits, idx, item))
                scored.sort(key=lambda x: (x[0], x[1]))
                return [x[2] for x in scored]

            if blob:
                if blob["narrative_clauses_z"]:
                    ndata = json.loads(zlib.decompress(blob["narrative_clauses_z"]).decode("utf-8"))
                    raw_clauses = [x for x in (ndata.get("clauses", []) if isinstance(ndata, dict) else []) if isinstance(x, dict)]
                    blob_totals["clauses"] = len(raw_clauses)
                    for c in _rank_items(raw_clauses)[c_off : c_off + 10]:
                        clean_c = {
                            k: (v[:450] if isinstance(v, str) else v)
                            for k, v in c.items()
                            if k not in ("document_id", "record_id", "canonical_key")
                        }
                        narrative_clauses.append(clean_c)

                if include_tables and blob["table_register_z"]:
                    tdata = json.loads(zlib.decompress(blob["table_register_z"]).decode("utf-8"))
                    raw_tables = [x for x in (tdata.get("tables", []) if isinstance(tdata, dict) else []) if isinstance(x, dict)]
                    blob_totals["tables"] = len(raw_tables)
                    for t in _rank_items(raw_tables)[t_off : t_off + 5]:
                        clean_t: dict[str, Any] = {}
                        for k, v in t.items():
                            if k in ("document_id", "canonical_key", "table_id"):
                                continue
                            if isinstance(v, str):
                                clean_t[k] = v[:1500]
                            elif isinstance(v, list):
                                clean_t[k] = v[:20]
                            else:
                                clean_t[k] = v
                        tables_out.append(clean_t)

                if include_delegations and blob["authority_matrix_z"]:
                    adata = json.loads(zlib.decompress(blob["authority_matrix_z"]).decode("utf-8"))
                    raw_dels = [
                        x
                        for x in (
                            (adata.get("records") or adata.get("delegations") or adata.get("authorities") or [])
                            if isinstance(adata, dict)
                            else []
                        )
                        if isinstance(x, dict)
                    ]
                    blob_totals["delegations"] = len(raw_dels)
                    for d_item in _rank_items(raw_dels)[:10]:
                        clean_d = {
                            k: (v[:400] if isinstance(v, str) else v)
                            for k, v in d_item.items()
                            if k not in ("document_id", "record_key", "canonical_key")
                        }
                        delegations_out.append(clean_d)

                if blob["forms_checklists_z"]:
                    fdata = json.loads(zlib.decompress(blob["forms_checklists_z"]).decode("utf-8"))
                    raw_forms = [
                        x
                        for x in (
                            (fdata.get("records") or fdata.get("forms") or fdata.get("checklists") or [])
                            if isinstance(fdata, dict)
                            else []
                        )
                        if isinstance(x, dict)
                    ]
                    blob_totals["forms"] = len(raw_forms)
                    for f_item in _rank_items(raw_forms)[:5]:
                        clean_f = {
                            k: (v[:350] if isinstance(v, str) else v)
                            for k, v in f_item.items()
                            if k not in ("document_id", "canonical_key", "record_key")
                        }
                        forms_out.append(clean_f)

            payload = {
                "doc_ref": doc_ref,
                "citation": nice_cit,
                "title": nice_title,
                "official_file_no": doc["official_file_no"] or "",
                "publish_date": doc["publish_date"] or "",
                "issuing_authority": doc["issuing_authority"] or "",
                "temporal_status": doc["temporal_status"] or "OPERATIVE",
                "page_count": int(doc["page_count"] or 1),
                "matched_pages": matched_pages,
                "excerpts": excerpts,
                "page_texts": page_texts,
                "blob_totals": blob_totals,
                "narrative_clauses": narrative_clauses,
                "tables": tables_out if include_tables else [],
                "delegations": delegations_out if include_delegations else [],
                "forms_checklists": forms_out,
            }
            return sanitize_payload(payload, uid_map)
        finally:
            con.close()

    def check_temporal_chain(self, doc_ref: str) -> dict[str, Any]:
        """Inspect document currency, resolved superseding instruments, and Method T chains."""
        con = self._connect()
        try:
            uid = self.codec.decode(doc_ref, con)
            if not uid:
                return {"error": "Invalid or unknown doc_ref."}

            doc = con.execute(
                "SELECT uid, clean_title, display_citation, publish_date, temporal_status, "
                "superseded_by_uid, transcription_text FROM documents WHERE uid = ?",
                (uid,),
            ).fetchone()
            if not doc:
                return {"error": "Document not found."}

            nice_title, nice_cit = humanize_title_and_citation(
                doc["clean_title"], doc["display_citation"], doc["transcription_text"]
            )
            uid_map = {uid: nice_cit}
            sup = self._resolve_supersession(con, uid, doc["superseded_by_uid"], uid_map)

            payload = {
                "doc_ref": doc_ref,
                "citation": nice_cit,
                "title": nice_title,
                "publish_date": doc["publish_date"] or "",
                "temporal_status": doc["temporal_status"] or "OPERATIVE",
                "superseded_by": sup["superseded_by_citation"],
                "superseded_by_instruments": sup["superseded_by_instruments"],
                "operative_successors": sup["operative_successors"],
                "status_records": sup["status_records"],
                "temporal_chains": sup["chains"],
            }
            return sanitize_payload(payload, uid_map)
        finally:
            con.close()

    def explore_legal_graph(
        self,
        doc_ref: str,
        include_horizontal_mesh: bool = True,
    ) -> dict[str, Any]:
        """Explore Method B/R/E/J, 2-hop K7 links, sector & orthogonal reports, and horizontal mesh digests."""
        con = self._connect()
        try:
            uid = self.codec.decode(doc_ref, con)
            if not uid:
                return {"error": "Invalid or unknown doc_ref."}

            doc = con.execute(
                "SELECT uid, clean_title, display_citation, transcription_text "
                "FROM documents WHERE uid = ?",
                (uid,),
            ).fetchone()
            if not doc:
                return {"error": "Document not found."}

            nice_title, nice_cit = humanize_title_and_citation(
                doc["clean_title"], doc["display_citation"], doc["transcription_text"]
            )
            uid_map: dict[str, str] = {uid: nice_cit}

            def _doc_ref_entry(target_uid: str) -> Optional[dict[str, str]]:
                r = con.execute(
                    "SELECT uid, clean_title, display_citation, temporal_status, transcription_text "
                    "FROM documents WHERE uid = ?",
                    (target_uid,),
                ).fetchone()
                if not r:
                    return None
                _, cit = humanize_title_and_citation(
                    r["clean_title"], r["display_citation"], r["transcription_text"]
                )
                uid_map[target_uid] = cit
                return {
                    "doc_ref": self.codec.encode(target_uid),
                    "citation": cit,
                    "temporal_status": r["temporal_status"] or "OPERATIVE",
                }

            # 1. Method B edges (outgoing + incoming)
            b_outgoing = []
            for e in con.execute(
                "SELECT target_uid, source_clause, target_clause, relation_type, weight, rationale, verbatim_quote "
                "FROM method_b_edges WHERE source_uid = ? ORDER BY weight DESC LIMIT 8",
                (uid,),
            ):
                entry = _doc_ref_entry(e["target_uid"])
                if not entry:
                    continue
                b_outgoing.append(
                    {
                        **entry,
                        "direction": "outgoing",
                        "relation_type": e["relation_type"],
                        "weight": round(float(e["weight"] or 0.0), 3),
                        "source_clause": sanitize_user_text(e["source_clause"] or "", uid_map),
                        "target_clause": sanitize_user_text(e["target_clause"] or "", uid_map),
                        "rationale": (e["rationale"] or "")[:320],
                        "verbatim_quote": (e["verbatim_quote"] or "")[:320],
                    }
                )

            b_incoming = []
            for e in con.execute(
                "SELECT source_uid, source_clause, target_clause, relation_type, weight, rationale "
                "FROM method_b_edges WHERE target_uid = ? ORDER BY weight DESC LIMIT 8",
                (uid,),
            ):
                entry = _doc_ref_entry(e["source_uid"])
                if not entry:
                    continue
                b_incoming.append(
                    {
                        **entry,
                        "direction": "incoming",
                        "relation_type": e["relation_type"],
                        "weight": round(float(e["weight"] or 0.0), 3),
                        "source_clause": sanitize_user_text(e["source_clause"] or "", uid_map),
                        "target_clause": sanitize_user_text(e["target_clause"] or "", uid_map),
                        "rationale": (e["rationale"] or "")[:320],
                    }
                )

            # 2. Method R antinomies + permissions
            antinomies: list[dict[str, Any]] = []
            for ar in con.execute(
                """
                SELECT DISTINCT a.antinomy_id, a.title, a.legal_effect, a.adjudicated_holding
                FROM method_r_antinomy_docs l
                JOIN method_r_antinomies a ON a.antinomy_id = l.antinomy_id
                WHERE l.uid = ? LIMIT 8
                """,
                (uid,),
            ):
                co_docs = []
                for cr in con.execute(
                    "SELECT uid FROM method_r_antinomy_docs WHERE antinomy_id = ? AND uid != ? LIMIT 5",
                    (ar["antinomy_id"], uid),
                ):
                    de = _doc_ref_entry(cr["uid"])
                    if de:
                        co_docs.append(de)
                antinomies.append(
                    {
                        "title": ar["title"] or "",
                        "legal_effect": ar["legal_effect"] or "",
                        "adjudicated_holding": ar["adjudicated_holding"] or "",
                        "co_referenced_instruments": co_docs,
                    }
                )

            permissions = [
                {
                    "item_number": pr["item_number"] or "",
                    "authority_cadre": pr["authority_cadre"] or "",
                    "modality_type": pr["modality_type"] or "",
                    "power_classification": pr["power_classification"] or "",
                }
                for pr in con.execute(
                    "SELECT item_number, authority_cadre, modality_type, power_classification "
                    "FROM method_r_permissions WHERE uid = ? LIMIT 8",
                    (uid,),
                )
            ]

            # 3. Method E entities (direct + K7 A_E)
            entities_seen: set[str] = set()
            entities: list[dict[str, Any]] = []
            for er in con.execute(
                """
                SELECT DISTINCT e.canonical_name, e.entity_class, e.aliases_json
                FROM method_e_doc_links l
                JOIN method_e_entities e ON e.entity_id = l.entity_id
                WHERE l.uid = ?
                UNION
                SELECT DISTINCT e.canonical_name, e.entity_class, e.aliases_json
                FROM k7_pairwise_edges k
                JOIN method_e_entities e ON e.entity_id = k.dst_key
                WHERE k.pair_table = 'A_E' AND k.direction = 'A_to_E' AND k.src_key = ?
                LIMIT 12
                """,
                (uid, uid),
            ):
                cname = er["canonical_name"]
                if cname in entities_seen:
                    continue
                entities_seen.add(cname)
                try:
                    aliases = json.loads(er["aliases_json"] or "[]")
                except Exception:
                    aliases = []
                entities.append(
                    {
                        "name": cname,
                        "entity_class": er["entity_class"] or "",
                        "aliases": aliases[:5],
                    }
                )

            # 4. Method J precedents (direct binding_uid + K7 A_J)
            precs_seen: set[str] = set()
            precedents: list[dict[str, Any]] = []
            sectors: set[str] = set()
            for pr in con.execute(
                """
                SELECT precedent_uid, case_title, citation, court, sector,
                       controlling_ratio, wambaugh_inversion, obiter_dicta, binding_clause
                FROM method_j_precedents WHERE binding_uid = ?
                UNION
                SELECT p.precedent_uid, p.case_title, p.citation, p.court, p.sector,
                       p.controlling_ratio, p.wambaugh_inversion, p.obiter_dicta, p.binding_clause
                FROM k7_pairwise_edges k
                JOIN method_j_precedents p ON p.precedent_uid = k.dst_key
                WHERE k.pair_table = 'A_J' AND k.direction = 'A_to_J' AND k.src_key = ?
                LIMIT 10
                """,
                (uid, uid),
            ):
                puid = pr["precedent_uid"]
                if puid in precs_seen:
                    continue
                precs_seen.add(puid)
                if pr["sector"]:
                    sectors.add(str(pr["sector"]))
                precedents.append(
                    {
                        "case_title": pr["case_title"] or "",
                        "citation": pr["citation"] or "",
                        "court": pr["court"] or "",
                        "sector": pr["sector"] or "",
                        "controlling_ratio": (pr["controlling_ratio"] or "")[:500],
                        "wambaugh_inversion": (pr["wambaugh_inversion"] or "")[:360],
                        "obiter_dicta": (pr["obiter_dicta"] or "")[:280],
                        "binding_clause": pr["binding_clause"] or "",
                    }
                )

            # 5. K7 pairwise edge counts + 2-hop B_J / B_R edge links
            k7_counts = {
                f"{r['pair_table']}:{r['direction']}": int(r["cnt"])
                for r in con.execute(
                    "SELECT pair_table, direction, COUNT(*) AS cnt "
                    "FROM k7_pairwise_edges WHERE src_key = ? GROUP BY pair_table, direction",
                    (uid,),
                )
            }

            edge_precedents: list[dict[str, Any]] = []
            for pr in con.execute(
                """
                SELECT DISTINCT p.precedent_uid, p.case_title, p.citation, p.court, p.sector, p.controlling_ratio
                FROM k7_pairwise_edges k
                JOIN method_j_precedents p ON p.precedent_uid = k.dst_key
                WHERE k.pair_table = 'B_J' AND (k.src_key LIKE ? OR k.src_key LIKE ?)
                LIMIT 6
                """,
                (f"{uid}->%", f"%->{uid}"),
            ):
                if pr["precedent_uid"] in precs_seen:
                    continue
                precs_seen.add(pr["precedent_uid"])
                edge_precedents.append(
                    {
                        "case_title": pr["case_title"] or "",
                        "citation": pr["citation"] or "",
                        "court": pr["court"] or "",
                        "sector": pr["sector"] or "",
                        "controlling_ratio": (pr["controlling_ratio"] or "")[:400],
                    }
                )

            # 6. Method J sector & orthogonal audit reports
            sector_reports: list[dict[str, str]] = []
            title_tokens = [t for t in tokenize(nice_title) if len(t) >= 4][:6]
            sector_tokens = [t for s in sectors for t in tokenize(s) if len(t) >= 3]
            search_kw = list(dict.fromkeys([*sector_tokens, *title_tokens]))
            if search_kw:
                for sr in con.execute(
                    "SELECT report_name, content FROM method_j_sector_reports "
                    "WHERE report_name LIKE 'sector_%' OR report_name LIKE 'audits_orthogonal/%' "
                    "ORDER BY report_name"
                ):
                    rname = sr["report_name"]
                    if rname.endswith("README.md"):
                        continue
                    content = sr["content"] or ""
                    low = f"{rname}\n{content[:3500]}".lower()
                    if any(k in low for k in search_kw) or uid.lower() in content.lower():
                        ex, _ = extract_verbatim_excerpts(
                            content,
                            [*search_kw, uid.lower()],
                            max_excerpts=1,
                            window_chars=520,
                        )
                        sector_reports.append(
                            {
                                "report": rname,
                                "excerpt": ex[0] if ex else content[:520],
                            }
                        )
                        if len(sector_reports) >= 4:
                            break

            # 7. Horizontal Mesh Passes (90°, 45°, 22.5°, 11.25°)
            horizontal_mesh: list[dict[str, str]] = []
            if include_horizontal_mesh:
                has_hmesh = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='horizontal_mesh_digests'"
                ).fetchone()
                if has_hmesh:
                    for hr in con.execute(
                        "SELECT digest_name, pass_level, content FROM horizontal_mesh_digests "
                        "WHERE content LIKE ? ORDER BY pass_level, digest_name LIMIT 8",
                        (f"%{uid}%",),
                    ):
                        content = hr["content"] or ""
                        ex, _ = extract_verbatim_excerpts(
                            content,
                            [uid.lower(), *title_tokens[:4]],
                            max_excerpts=1,
                            window_chars=480,
                        )
                        horizontal_mesh.append(
                            {
                                "pass_level": hr["pass_level"],
                                "digest": hr["digest_name"],
                                "excerpt": ex[0] if ex else content[:480],
                            }
                        )

            payload = {
                "doc_ref": doc_ref,
                "citation": nice_cit,
                "title": nice_title,
                "cross_references": b_outgoing + b_incoming,
                "antinomies": antinomies,
                "permissions": permissions,
                "entities": entities,
                "precedents": precedents,
                "edge_precedents": edge_precedents,
                "k7_link_summary": k7_counts,
                "sector_reports": sector_reports,
                "horizontal_mesh_passes": horizontal_mesh,
            }
            return sanitize_payload(payload, uid_map)
        finally:
            con.close()
