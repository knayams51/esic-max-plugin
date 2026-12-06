"""Environment-driven configuration for the ESIC Max read-only MCP server."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def _opt_path(env_name: str) -> Optional[Path]:
    raw = os.environ.get(env_name, "").strip()
    return Path(raw) if raw else None


def _split_csv(env_name: str) -> tuple[str, ...]:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _parse_bool(env_name: str, default: bool) -> bool:
    raw = os.environ.get(env_name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class PluginConfig:
    """Immutable runtime paths and transport settings loaded from environment variables."""

    runtime_db_path: Path
    local_cas_sources_path: Optional[Path]
    assets_dir: Optional[Path]
    excerpt_out_dir: Path
    crawler_config_path: Optional[Path]
    ref_secret: bytes
    transport: str
    host: str
    port: int
    mount_path: str
    bearer_tokens: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ()
    public_base_url: Optional[str] = None
    excerpt_ttl_seconds: int = 3600
    stateless_http: bool = True

    @classmethod
    def from_env(cls) -> "PluginConfig":
        """Load configuration from environment variables with safe defaults."""
        db_raw = os.environ.get("MAX_RUNTIME_DB", "dist/max_runtime.sqlite").strip()
        excerpt_raw = os.environ.get(
            "MAX_EXCERPT_OUT_DIR",
            str(Path.home() / ".esic-max-excerpts"),
        ).strip()
        secret_raw = os.environ.get(
            "MAX_REF_SECRET",
            "esic-max-plugin-opaque-ref-v1",
        ).strip()
        transport = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower() or "stdio"
        host = os.environ.get("MCP_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port = int(os.environ.get("MCP_PORT", "8765") or 8765)
        mount_path = os.environ.get("MCP_MOUNT_PATH", "/mcp").strip() or "/mcp"

        tokens = list(_split_csv("MCP_BEARER_TOKENS"))
        single_tok = os.environ.get("MCP_BEARER_TOKEN", "").strip()
        if single_tok and single_tok not in tokens:
            tokens.append(single_tok)

        pub_url = os.environ.get("MAX_PUBLIC_BASE_URL", "").strip().rstrip("/") or None
        ttl_raw = int(os.environ.get("MAX_EXCERPT_TTL_SECONDS", "3600") or 3600)

        return cls(
            runtime_db_path=Path(db_raw),
            local_cas_sources_path=_opt_path("MAX_LOCAL_CAS_SOURCES"),
            assets_dir=_opt_path("MAX_ASSETS_DIR"),
            excerpt_out_dir=Path(excerpt_raw),
            crawler_config_path=_opt_path("MAX_CRAWLER_CONFIG"),
            ref_secret=secret_raw.encode("utf-8"),
            transport=transport,
            host=host,
            port=port,
            mount_path=mount_path,
            bearer_tokens=tuple(tokens),
            allowed_hosts=_split_csv("MAX_ALLOWED_HOSTS"),
            public_base_url=pub_url,
            excerpt_ttl_seconds=max(60, ttl_raw),
            stateless_http=_parse_bool("MCP_STATELESS_HTTP", True),
        )
