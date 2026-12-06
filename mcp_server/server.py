"""Read-only ESIC Max MCP Server powered by MCPServer (stdio & Streamable HTTP)."""

from __future__ import annotations

import argparse
import hmac
import logging
from pathlib import Path
import sys
from typing import Any, Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server.config import PluginConfig
from mcp_server.pdf_excerpts import AssetResolver, verify_excerpt_token
from mcp_server.retriever import MaxRetriever
from mcp_server.sanitizer import RefCodec

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("esic_max_mcp")

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


class EsicMaxService:
    """Stateless read-only service container bound to PluginConfig."""

    def __init__(self, config: PluginConfig) -> None:
        self.config = config
        self.codec = RefCodec(config.ref_secret)
        self.retriever = MaxRetriever(config.runtime_db_path, self.codec)
        self.assets = AssetResolver(config)


class BearerAuthMiddleware:
    """Constant-time Bearer token guard for remote HTTP deployments (/health and signed /excerpts exempt)."""

    def __init__(self, app: ASGIApp, valid_tokens: tuple[str, ...]) -> None:
        self.app = app
        self.valid_tokens = valid_tokens

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or not self.valid_tokens:
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/health" or path.startswith("/excerpts/"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth_val = headers.get(b"authorization", b"").decode("latin-1").strip()
        scheme, _, token = auth_val.partition(" ")
        if scheme.lower() == "bearer" and token:
            if any(hmac.compare_digest(token, valid) for valid in self.valid_tokens):
                await self.app(scope, receive, send)
                return

        resp = JSONResponse(
            {"error": "Unauthorized: valid Bearer token required."},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
        await resp(scope, receive, send)


def create_mcp_server(config: Optional[PluginConfig] = None) -> tuple[MCPServer, EsicMaxService]:
    """Create and configure the MCPServer instance with all 5 read-only ESIC Max tools."""
    cfg = config or PluginConfig.from_env()
    svc = EsicMaxService(cfg)

    mcp = MCPServer(
        name="esic-max-knowledge",
        instructions=(
            "Read-only ESIC QABERT-J statutory, circular, delegation, temporal, and Supreme Court "
            "jurisprudence MCP server. Always cite official titles, file numbers, dates, and temporal "
            "status; never expose internal identifiers or opaque doc_ref tokens to end users."
        ),
    )

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS, structured_output=True)
    def search_esic_rules(
        query: str,
        category: Optional[Literal["rules", "postings", "tenders", "references"]] = None,
        operative_only: bool = False,
        limit: int = 6,
        brief: bool = False,
    ) -> dict[str, Any]:
        """Search ESIC statutes, circulars, manuals, tenders, and orders with bilingual (English+Hindi) FTS5 and lexically gated Method Q/B routing.

        Use brief=True with limit=12..20 for Step 1 case triage/shortlisting, then deep-dive into
        sorted doc_ref tokens with read_document_clauses and explore_legal_graph.
        """
        return svc.retriever.search_esic_rules(
            query=query,
            category=category,
            operative_only=operative_only,
            limit=limit,
            brief=brief,
        )

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS, structured_output=True)
    def read_document_clauses(
        doc_ref: str,
        keyword: str = "",
        pages: Optional[list[int]] = None,
        start_page: Optional[int] = None,
        end_page: Optional[int] = None,
        include_tables: bool = True,
        include_delegations: bool = True,
        clause_offset: int = 0,
        table_offset: int = 0,
    ) -> dict[str, Any]:
        """Read sequential verbatim page ranges (pages / start_page..end_page), keyword excerpts, and paginated doc_processed_blobs.

        Decompresses doc_processed_blobs (narrative_clauses_z, table_register_z,
        authority_matrix_z, forms_checklists_z) with clause_offset/table_offset pagination.
        """
        return svc.retriever.read_document_clauses(
            doc_ref=doc_ref,
            keyword=keyword,
            pages=pages,
            start_page=start_page,
            end_page=end_page,
            include_tables=include_tables,
            include_delegations=include_delegations,
            clause_offset=clause_offset,
            table_offset=table_offset,
        )

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS, structured_output=True)
    def check_temporal_chain(doc_ref: str) -> dict[str, Any]:
        """Verify temporal currency (OPERATIVE vs SUPERSEDED) and resolve superseding instruments via Method T chains."""
        return svc.retriever.check_temporal_chain(doc_ref=doc_ref)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS, structured_output=True)
    def explore_legal_graph(
        doc_ref: str,
        include_horizontal_mesh: bool = True,
    ) -> dict[str, Any]:
        """Explore Method B cross-references, Method R antinomies/permissions, Method E entities, Method J ratios & orthogonal/sector reports, 2-hop K7, and horizontal mesh passes."""
        return svc.retriever.explore_legal_graph(
            doc_ref=doc_ref,
            include_horizontal_mesh=include_horizontal_mesh,
        )

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS, structured_output=True)
    def extract_pdf_excerpt(
        doc_ref: str,
        pages: Optional[list[int]] = None,
        radius: int = 2,
    ) -> dict[str, Any]:
        """Extract a focused PyMuPDF PDF excerpt around target 1-based page numbers to MAX_EXCERPT_OUT_DIR.

        Resolves local binaries via MAX_LOCAL_CAS_SOURCES or MAX_ASSETS_DIR and returns the local
        excerpt file path (plus signed HTTPS excerpt_url when MAX_PUBLIC_BASE_URL is configured), never raw base64.
        """
        con = svc.retriever._connect()
        try:
            return svc.assets.extract_excerpt_for_ref(
                con=con,
                codec=svc.codec,
                doc_ref=doc_ref,
                pages=pages,
                radius=radius,
            )
        finally:
            con.close()

    @mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health_check(_request: Request) -> Response:
        try:
            con = svc.retriever._connect()
            try:
                doc_count = int(con.execute("SELECT COUNT(*) FROM documents").fetchone()[0])
            finally:
                con.close()
            return JSONResponse(
                {"status": "ok", "server": "esic-max-knowledge", "documents": doc_count}
            )
        except Exception as exc:
            return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)

    @mcp.custom_route("/excerpts/{expires_at:int}/{sig}/{filename}", methods=["GET"], include_in_schema=False)
    async def download_signed_excerpt(request: Request) -> Response:
        expires_at = int(request.path_params["expires_at"])
        sig = str(request.path_params["sig"])
        filename = str(request.path_params["filename"])

        if not verify_excerpt_token(filename, expires_at, sig, cfg.ref_secret):
            return JSONResponse({"error": "Invalid or expired excerpt signature."}, status_code=403)

        out_root = cfg.excerpt_out_dir.resolve()
        candidate = (out_root / Path(filename).name).resolve()
        if candidate.parent != out_root or not candidate.is_file():
            return JSONResponse({"error": "Excerpt file not found."}, status_code=404)

        return FileResponse(
            path=str(candidate),
            media_type="application/pdf",
            filename=candidate.name,
            headers={"Cache-Control": "private, max-age=300"},
        )

    return mcp, svc


def build_http_app(config: Optional[PluginConfig] = None) -> ASGIApp:
    """Build the ASGI Streamable HTTP app with reverse-proxy host rules and optional Bearer auth."""
    cfg = config or PluginConfig.from_env()
    server, _ = create_mcp_server(cfg)

    if "*" in cfg.allowed_hosts or cfg.host == "0.0.0.0":
        ts = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    elif cfg.allowed_hosts:
        ts = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(cfg.allowed_hosts),
        )
    else:
        ts = None

    app: ASGIApp = server.streamable_http_app(
        streamable_http_path=cfg.mount_path,
        stateless_http=cfg.stateless_http,
        transport_security=ts,
        host=cfg.host,
    )
    if cfg.bearer_tokens:
        app = BearerAuthMiddleware(app, cfg.bearer_tokens)
    return app


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint supporting local stdio and remote Streamable HTTP (/mcp)."""
    cfg = PluginConfig.from_env()
    parser = argparse.ArgumentParser(description="Run ESIC Max read-only MCP server.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default=cfg.transport if cfg.transport in {"stdio", "streamable-http"} else "stdio",
        help="MCP transport protocol (default: stdio or $MCP_TRANSPORT).",
    )
    parser.add_argument("--host", default=cfg.host, help="Bind host for streamable-http.")
    parser.add_argument("--port", type=int, default=cfg.port, help="Bind port for streamable-http.")
    parser.add_argument(
        "--mount-path",
        default=cfg.mount_path,
        help="Streamable HTTP endpoint path (default: /mcp).",
    )
    args = parser.parse_args(argv)

    effective_cfg = PluginConfig(
        runtime_db_path=cfg.runtime_db_path,
        local_cas_sources_path=cfg.local_cas_sources_path,
        assets_dir=cfg.assets_dir,
        excerpt_out_dir=cfg.excerpt_out_dir,
        crawler_config_path=cfg.crawler_config_path,
        ref_secret=cfg.ref_secret,
        transport=args.transport,
        host=args.host,
        port=args.port,
        mount_path=args.mount_path,
        bearer_tokens=cfg.bearer_tokens,
        allowed_hosts=cfg.allowed_hosts,
        public_base_url=cfg.public_base_url,
        excerpt_ttl_seconds=cfg.excerpt_ttl_seconds,
        stateless_http=cfg.stateless_http,
    )

    logger.info(
        "Starting esic-max-knowledge MCP server (transport=%s, db=%s)",
        args.transport,
        effective_cfg.runtime_db_path,
    )
    if args.transport == "streamable-http":
        import uvicorn

        app = build_http_app(effective_cfg)
        uvicorn.run(
            app,
            host=effective_cfg.host,
            port=effective_cfg.port,
            log_level="info",
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
        )
    else:
        server, _ = create_mcp_server(effective_cfg)
        server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
