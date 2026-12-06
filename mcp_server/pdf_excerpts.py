"""Read-only CAS binary resolution and PyMuPDF excerpt extraction (never raw base64)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional, Sequence

import pymupdf

from mcp_server.config import PluginConfig
from mcp_server.retriever import HEX_FILENAME_RE, humanize_title_and_citation
from mcp_server.sanitizer import RefCodec, safe_download_filename, sanitize_payload

EXCERPT_MAX_BYTES = 15 * 1024 * 1024
EXCERPT_CACHE_LIMIT_BYTES = 512 * 1024 * 1024
EXCERPT_CACHE_WATERMARK_BYTES = 400 * 1024 * 1024
MAX_EXCERPT_PAGES = 24


def resolve_cas_path(assets_dir: Path, cas_rel_path: str) -> Path:
    """Resolve CAS relative path ('assets/<xx>/<hash>.ext') against assets_dir."""
    rel = cas_rel_path.replace("\\", "/").lstrip("/")
    if rel.startswith("assets/"):
        rel = rel[len("assets/") :]
    return assets_dir / rel


def prune_excerpt_cache(
    cache_dir: Path,
    limit_bytes: int = EXCERPT_CACHE_LIMIT_BYTES,
    watermark_bytes: int = EXCERPT_CACHE_WATERMARK_BYTES,
) -> int:
    """Enforce FIFO-mtime byte budget on generated PDF excerpts."""
    if not cache_dir.exists():
        return 0
    files: list[tuple[float, int, Path]] = []
    total = 0
    for p in cache_dir.rglob("*"):
        if p.is_file():
            st = p.stat()
            total += st.st_size
            files.append((st.st_mtime, st.st_size, p))
    if total <= limit_bytes:
        return 0

    files.sort(key=lambda item: item[0])
    removed = 0
    for _, sz, path in files:
        if total <= watermark_bytes:
            break
        try:
            path.unlink(missing_ok=True)
            total -= sz
            removed += 1
        except OSError:
            continue
    return removed


def _expand_page_indices(
    matched_pages: Sequence[int],
    total_pages: int,
    radius: int = 2,
    max_pages: int = MAX_EXCERPT_PAGES,
) -> list[int]:
    """Convert 1-based page numbers into sorted 0-based page indices within bounds."""
    if total_pages <= 0:
        return []
    safe_radius = max(0, min(int(radius), 10))
    seeds = [int(p) for p in matched_pages if isinstance(p, int) and 1 <= p <= total_pages] or [1]
    chosen: list[int] = []
    for seed in seeds:
        lo = max(1, seed - safe_radius)
        hi = min(total_pages, seed + safe_radius)
        for pg in range(lo, hi + 1):
            idx = pg - 1
            if idx not in chosen:
                chosen.append(idx)
            if len(chosen) >= max_pages:
                return sorted(chosen)
    return sorted(chosen)


def create_smart_excerpt_pdf(
    src_pdf: Path,
    out_pdf: Path,
    matched_pages: Sequence[int],
    radius: int = 2,
    max_bytes: int = EXCERPT_MAX_BYTES,
) -> tuple[Path, list[int], int]:
    """Extract focused page neighborhood into out_pdf, returning (path, 1-based pages, total_pages)."""
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(src_pdf))
    try:
        total_pages = len(doc)
        if total_pages == 0:
            raise ValueError("Source PDF has 0 pages.")
        indices = _expand_page_indices(matched_pages, total_pages, radius=radius)
        while indices:
            subset = pymupdf.open()
            for idx in indices:
                subset.insert_pdf(doc, from_page=idx, to_page=idx)
            subset.save(str(out_pdf), garbage=3, deflate=True)
            subset.close()
            if out_pdf.stat().st_size <= max_bytes or len(indices) == 1:
                return out_pdf, [i + 1 for i in indices], total_pages
            cut = max(1, len(indices) // 2)
            indices = indices[:cut]
        return out_pdf, [1], total_pages
    finally:
        doc.close()


def sign_excerpt_token(filename: str, expires_at: int, secret: bytes) -> str:
    """Compute a 32-hex-char HMAC signature for a generated PDF excerpt download URL."""
    msg = f"{filename}:{expires_at}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]


def verify_excerpt_token(
    filename: str,
    expires_at: int,
    signature: str,
    secret: bytes,
    now_ts: Optional[int] = None,
) -> bool:
    """Validate a signed excerpt download token and check expiration."""
    if not filename or Path(filename).name != filename or not filename.lower().endswith(".pdf"):
        return False
    cur = int(time.time()) if now_ts is None else int(now_ts)
    if expires_at < cur:
        return False
    expected = sign_excerpt_token(filename, expires_at, secret)
    return hmac.compare_digest(expected, (signature or "").strip().lower())


class AssetResolver:
    """Resolve CAS blobs via local_cas_sources.json first, falling back to MAX_ASSETS_DIR."""

    def __init__(self, config: PluginConfig) -> None:
        self.config = config
        self._cas_sources: Optional[dict[str, str]] = None

    def _load_local_sources(self) -> dict[str, str]:
        if self._cas_sources is not None:
            return self._cas_sources
        path = self.config.local_cas_sources_path
        if path and path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._cas_sources = {str(k).lower(): str(v) for k, v in raw.items()}
                    return self._cas_sources
            except Exception:
                pass
        self._cas_sources = {}
        return self._cas_sources

    def resolve_source_file(self, sha256: str, cas_rel_path: str) -> Optional[Path]:
        """Locate the physical source file if present locally."""
        norm_sha = (sha256 or "").strip().lower()
        if norm_sha:
            sources = self._load_local_sources()
            mapped = sources.get(norm_sha)
            if mapped:
                p = Path(mapped)
                if p.is_file():
                    return p
        if self.config.assets_dir and cas_rel_path:
            p = resolve_cas_path(self.config.assets_dir, cas_rel_path)
            if p.is_file():
                return p
        return None

    def extract_excerpt_for_ref(
        self,
        con: sqlite3.Connection,
        codec: RefCodec,
        doc_ref: str,
        pages: Optional[Sequence[int]] = None,
        radius: int = 2,
    ) -> dict[str, Any]:
        """Extract a focused PDF excerpt on disk or return clean asset metadata."""
        uid = codec.decode(doc_ref, con)
        if not uid:
            return {"error": "Invalid or unknown doc_ref."}

        row = con.execute(
            """
            SELECT d.uid, d.clean_title, d.display_citation, d.safe_filename_stem,
                   d.page_count, d.asset_sha256, d.transcription_text,
                   b.ext, b.byte_size, b.page_count AS blob_page_count,
                   b.cas_rel_path, b.oversized_gt_50mb
            FROM documents d
            LEFT JOIN asset_blobs b ON b.sha256 = d.asset_sha256
            WHERE d.uid = ?
            """,
            (uid,),
        ).fetchone()
        if not row:
            return {"error": "Document not found."}

        nice_title, nice_cit = humanize_title_and_citation(
            row["clean_title"],
            row["display_citation"],
            row["transcription_text"],
        )
        urls = [
            r["source_url"]
            for r in con.execute(
                "SELECT source_url FROM citations WHERE uid = ? "
                "AND source_url LIKE 'http%' LIMIT 5",
                (uid,),
            )
        ]

        sha = (row["asset_sha256"] or "").strip().lower()
        ext = (row["ext"] or ".pdf").lower()
        cas_rel = row["cas_rel_path"] or ""
        src_path = self.resolve_source_file(sha, cas_rel)

        if not src_path:
            return sanitize_payload(
                {
                    "status": "metadata_only",
                    "doc_ref": doc_ref,
                    "citation": nice_cit,
                    "title": nice_title,
                    "asset_ext": row["ext"] or "",
                    "asset_bytes": int(row["byte_size"] or 0),
                    "page_count": int(row["blob_page_count"] or row["page_count"] or 1),
                    "oversized_gt_50mb": bool(row["oversized_gt_50mb"]),
                    "portal_urls": urls,
                    "note": "Local source binary not mounted; use portal_urls or mount MAX_LOCAL_CAS_SOURCES / MAX_ASSETS_DIR.",
                },
                {uid: nice_cit},
            )

        if src_path.suffix.lower() != ".pdf" and ext != ".pdf":
            return sanitize_payload(
                {
                    "status": "non_pdf_asset",
                    "doc_ref": doc_ref,
                    "citation": nice_cit,
                    "title": nice_title,
                    "source_path": str(src_path.resolve()),
                    "asset_ext": src_path.suffix.lower(),
                    "asset_bytes": src_path.stat().st_size,
                    "portal_urls": urls,
                },
                {uid: nice_cit},
            )

        target_pages = [int(p) for p in (pages or [1]) if int(p) >= 1][:8] or [1]
        safe_radius = max(0, min(int(radius), 10))
        out_dir = self.config.excerpt_out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        prune_excerpt_cache(out_dir)

        raw_stem = (row["safe_filename_stem"] or "").strip()
        if not raw_stem or HEX_FILENAME_RE.match(raw_stem) or raw_stem[:20].isalnum() and len(raw_stem) >= 24 and all(c in "0123456789abcdefABCDEF" for c in raw_stem[:20]):
            stem = nice_title[:72] or "ESIC_Official_Document"
        else:
            stem = raw_stem
        pg_tag = "_".join(str(p) for p in target_pages[:3])
        fname = safe_download_filename(
            stem,
            ".pdf",
            part_suffix=f"Excerpt_p{pg_tag}_r{safe_radius}_{sha[:8] or 'doc'}",
        )
        out_pdf = out_dir / fname

        if out_pdf.is_file():
            os.utime(out_pdf, None)
            with pymupdf.open(str(src_path)) as src_doc:
                total_pages = len(src_doc)
            included = [i + 1 for i in _expand_page_indices(target_pages, total_pages, radius=safe_radius)]
        else:
            _, included, total_pages = create_smart_excerpt_pdf(
                src_pdf=src_path,
                out_pdf=out_pdf,
                matched_pages=target_pages,
                radius=safe_radius,
            )
        prune_excerpt_cache(out_dir)

        result: dict[str, Any] = {
            "status": "extracted",
            "doc_ref": doc_ref,
            "citation": nice_cit,
            "title": nice_title,
            "excerpt_path": str(out_pdf.resolve()),
            "included_pages": included,
            "total_source_pages": total_pages,
            "excerpt_bytes": out_pdf.stat().st_size,
            "source_bytes": src_path.stat().st_size,
            "portal_urls": urls,
        }
        if self.config.public_base_url:
            exp_ts = int(time.time()) + self.config.excerpt_ttl_seconds
            sig = sign_excerpt_token(out_pdf.name, exp_ts, self.config.ref_secret)
            result["excerpt_url"] = (
                f"{self.config.public_base_url}/excerpts/{exp_ts}/{sig}/{out_pdf.name}"
            )
            result["excerpt_url_expires_at"] = exp_ts

        return sanitize_payload(result, {uid: nice_cit})
