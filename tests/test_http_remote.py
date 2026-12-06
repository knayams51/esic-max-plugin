"""End-to-end tests for Streamable HTTP (/mcp), Bearer auth, /health, and signed /excerpts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import threading
import time

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
import uvicorn

from mcp_server.config import PluginConfig
from mcp_server.sanitizer import INTERNAL_TOKEN_RE
from mcp_server.server import build_http_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_streamable_http_auth_and_signed_excerpts(synthetic_env: dict[str, Path]) -> None:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    token = "team-secret-bearer-token-123"

    cfg = PluginConfig(
        runtime_db_path=synthetic_env["db_path"],
        local_cas_sources_path=synthetic_env["cas_sources"],
        assets_dir=synthetic_env["assets_dir"],
        excerpt_out_dir=synthetic_env["excerpt_dir"],
        crawler_config_path=None,
        ref_secret=b"http-test-secret",
        transport="streamable-http",
        host="127.0.0.1",
        port=port,
        mount_path="/mcp",
        bearer_tokens=(token,),
        allowed_hosts=("127.0.0.1:*", "localhost:*"),
        public_base_url=base_url,
        excerpt_ttl_seconds=600,
        stateless_http=True,
    )
    app = build_http_app(cfg)
    uv_cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(uv_cfg)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        # Wait for uvicorn readiness via /health
        async with httpx2.AsyncClient(timeout=5.0) as raw_client:
            for _ in range(50):
                try:
                    h_resp = await raw_client.get(f"{base_url}/health")
                    if h_resp.status_code == 200:
                        break
                except Exception:
                    await asyncio.sleep(0.05)
            else:
                pytest.fail("Streamable HTTP server failed to become healthy")

            h_data = h_resp.json()
            assert h_data["status"] == "ok"
            assert h_data["documents"] == 6

            # Unauthenticated /mcp must fail with 401
            unauth = await raw_client.post(f"{base_url}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            assert unauth.status_code == 401

            wrong_auth = await raw_client.post(
                f"{base_url}/mcp",
                headers={"Authorization": "Bearer wrong-token"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            assert wrong_auth.status_code == 401

        # Authenticated Streamable HTTP MCP client handshake
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        ) as mcp_http:
            async with streamable_http_client(f"{base_url}/mcp", http_client=mcp_http) as (r, w):
                async with ClientSession(r, w) as session:
                    init_res = await session.initialize()
                    assert init_res.server_info.name == "esic-max-knowledge"

                    tools_res = await session.list_tools()
                    assert len(tools_res.tools) == 5

                    s_res = await session.call_tool(
                        "search_esic_rules",
                        {"query": "emergency heart stent", "limit": 3},
                    )
                    assert not s_res.is_error
                    s_text = "\n".join(getattr(c, "text", "") for c in s_res.content)
                    assert not INTERNAL_TOKEN_RE.findall(s_text)
                    doc_ref = json.loads(s_text)["results"][0]["doc_ref"]

                    p_res = await session.call_tool(
                        "extract_pdf_excerpt",
                        {"doc_ref": doc_ref, "pages": [9], "radius": 1},
                    )
                    assert not p_res.is_error
                    p_data = json.loads("\n".join(getattr(c, "text", "") for c in p_res.content))
                    assert p_data["status"] == "extracted"
                    excerpt_url = p_data["excerpt_url"]
                    assert excerpt_url.startswith(f"{base_url}/excerpts/")

        # Download signed PDF excerpt over HTTPS/HTTP without Bearer header
        async with httpx2.AsyncClient(timeout=5.0) as dl_client:
            pdf_resp = await dl_client.get(excerpt_url)
            assert pdf_resp.status_code == 200
            assert pdf_resp.headers["content-type"].startswith("application/pdf")
            assert pdf_resp.content.startswith(b"%PDF-")

            # Tampered signature must return 403
            prefix, tail = excerpt_url.split("/excerpts/", 1)
            exp_seg, _sig_seg, fname_seg = tail.split("/", 2)
            bad_url = f"{prefix}/excerpts/{exp_seg}/0000deadbeef/{fname_seg}"
            bad_resp = await dl_client.get(bad_url)
            assert bad_resp.status_code == 403
    finally:
        server.should_exit = True
        thread.join(timeout=3.0)
