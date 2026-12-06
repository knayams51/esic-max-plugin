"""Zero-ID sanitization, filename cleaning, and deterministic stateless doc_ref codec."""

from __future__ import annotations

import hashlib
import hmac
import re
import sqlite3
from typing import Any, Mapping, Optional

INTERNAL_TOKEN_RE = re.compile(
    r"\b(?:"
    r"DOC-CLASS-\d+"
    r"|(?:DOC|RUL|PST|TDR|REF)-\d+(?::[A-Za-z0-9_-]+)*(?:-(?:SEC|ART|CL|ITEM)-\d+)?"
    r"|TEMP-(?:PENTAD|TETRAD|NOV\d+)-[A-Z0-9-]+"
    r"|PREC-[A-Z0-9-]+"
    r"|XDOM-Q-[A-Z0-9-]+"
    r"|DEONTIC-[A-Z0-9-]+"
    r"|TRIAD-[A-Z0-9-]+"
    r"|ref_\d+"
    r")\b_?",
    flags=re.IGNORECASE,
)

_BASE_DOC_UID_RE = re.compile(r"^((?:DOC|RUL|PST|TDR|REF)-\d+)", flags=re.IGNORECASE)
_INVALID_FNAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def sanitize_user_text(
    text: str,
    uid_to_citation: Optional[Mapping[str, str]] = None,
) -> str:
    """Scrub internal DOC/RUL/PST/TDR/REF/TEMP/PREC/XDOM/ref_N tokens from text."""
    if not text:
        return ""
    lookup = uid_to_citation or {}

    def _replace(match: re.Match[str]) -> str:
        raw_token = match.group(0).rstrip("_").upper()
        if raw_token in lookup and lookup[raw_token]:
            return lookup[raw_token]
        base_m = _BASE_DOC_UID_RE.match(raw_token)
        if base_m:
            base_uid = base_m.group(1).upper()
            if base_uid in lookup and lookup[base_uid]:
                return lookup[base_uid]
        return "the referenced official instrument"

    cleaned = INTERNAL_TOKEN_RE.sub(_replace, text)
    return re.sub(r"[ \t]{2,}", " ", cleaned)


def sanitize_payload(
    value: Any,
    uid_to_citation: Optional[Mapping[str, str]] = None,
) -> Any:
    """Recursively sanitize every string inside a JSON-serializable structure."""
    if isinstance(value, str):
        return sanitize_user_text(value, uid_to_citation)
    if isinstance(value, list):
        return [sanitize_payload(item, uid_to_citation) for item in value]
    if isinstance(value, tuple):
        return [sanitize_payload(item, uid_to_citation) for item in value]
    if isinstance(value, dict):
        return {
            str(k): sanitize_payload(v, uid_to_citation)
            for k, v in value.items()
        }
    return value


def safe_download_filename(
    safe_stem: str,
    ext: str,
    part_suffix: str = "",
    max_len: int = 120,
) -> str:
    """Return a clean human-readable filename strictly free of internal IDs."""
    norm_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    stem = sanitize_user_text(safe_stem)
    stem = _INVALID_FNAME_RE.sub("_", stem)
    stem = re.sub(r"[\s_]+", "_", stem).strip("._-") or "ESIC_Official_Document"

    suffix = f"_{part_suffix}" if part_suffix else ""
    budget = max(24, max_len - len(norm_ext) - len(suffix))
    stem = stem[:budget].rstrip("._-")
    return f"{stem}{suffix}{norm_ext}"


class RefCodec:
    """Deterministic, stateless HMAC-based doc_ref <-> internal uid mapper."""

    def __init__(self, secret: bytes) -> None:
        self._secret = secret
        self._uid_to_ref: dict[str, str] = {}
        self._ref_to_uid: dict[str, str] = {}
        self._loaded_all = False

    def encode(self, uid: str) -> str:
        """Deterministically map an internal uid (e.g. DOC-0253) to an opaque doc_ref."""
        norm = uid.strip()
        cached = self._uid_to_ref.get(norm)
        if cached:
            return cached
        digest = hmac.new(self._secret, norm.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
        token = f"item_{digest}"
        self._uid_to_ref[norm] = token
        self._ref_to_uid[token] = norm
        return token

    def decode(self, doc_ref: str, con: sqlite3.Connection) -> Optional[str]:
        """Resolve an opaque doc_ref back to its internal uid, rebuilding index if needed."""
        token = (doc_ref or "").strip()
        if not token.startswith("item_"):
            return None
        uid = self._ref_to_uid.get(token)
        if uid is not None:
            return uid
        if not self._loaded_all:
            self._warm_index(con)
            uid = self._ref_to_uid.get(token)
        return uid

    def _warm_index(self, con: sqlite3.Connection) -> None:
        for (uid,) in con.execute("SELECT uid FROM documents"):
            self.encode(uid)
        self._loaded_all = True
