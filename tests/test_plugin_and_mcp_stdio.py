"""Tests for Antigravity plugin manifest specs and end-to-end MCP stdio handshake."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from mcp_server.sanitizer import INTERNAL_TOKEN_RE

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_plugin_manifest_and_configs(tmp_path: Path) -> None:
    plugin_json = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
    allowed_keys = {
        "name", "displayName", "version", "description", "logo",
        "suggestedPrompts", "author", "homepage", "repository", "license", "keywords",
    }
    assert set(plugin_json.keys()).issubset(allowed_keys)
    assert plugin_json["name"] == "esic-max"
    assert plugin_json["logo"] == "assets/logo.svg"
    assert (REPO_ROOT / "assets" / "logo.svg").is_file()
    assert len(plugin_json["suggestedPrompts"]) == 3

    mcp_cfg = json.loads((REPO_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
    assert "esic-max-knowledge" in mcp_cfg["mcpServers"]
    srv_cfg = mcp_cfg["mcpServers"]["esic-max-knowledge"]
    assert srv_cfg["url"] == "https://152.67.1.230.sslip.io/mcp"

    local_cfg = json.loads((REPO_ROOT / "deploy" / "mcp_config.local.json").read_text(encoding="utf-8"))
    local_srv = local_cfg["mcpServers"]["esic-max-knowledge"]
    for env_key in ("MAX_RUNTIME_DB", "MAX_LOCAL_CAS_SOURCES", "MAX_ASSETS_DIR", "MAX_EXCERPT_OUT_DIR"):
        assert env_key in local_srv["env"]

    agents_md = (REPO_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert not agents_md.lstrip().startswith("---")
    assert len(agents_md.encode("utf-8")) < 24_000

    for skill_name in ("esic-quick-lookup", "esic-csmop-audit"):
        skill_text = (REPO_ROOT / "skills" / skill_name / "SKILL.md").read_text(encoding="utf-8")
        assert skill_text.startswith("---")
        assert re.search(rf"^name:\s*{re.escape(skill_name)}\s*$", skill_text, re.MULTILINE)
        assert re.search(r"^description:\s*", skill_text, re.MULTILINE)

    validator = REPO_ROOT / "scripts" / "validate_plugin.py"
    proc_mkt = subprocess.run([sys.executable, str(validator), "--marketplace"], capture_output=True, text=True)
    assert proc_mkt.returncode == 0, proc_mkt.stderr


@pytest.mark.asyncio
async def test_mcp_stdio_protocol_handshake(synthetic_env: dict[str, Path]) -> None:
    env = {
        **os.environ,
        "MAX_RUNTIME_DB": str(synthetic_env["db_path"]),
        "MAX_LOCAL_CAS_SOURCES": str(synthetic_env["cas_sources"]),
        "MAX_EXCERPT_OUT_DIR": str(synthetic_env["excerpt_dir"]),
        "MAX_REF_SECRET": "stdio-test-secret",
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server", "--transport", "stdio"],
        env=env,
        cwd=str(REPO_ROOT),
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init_res = await session.initialize()
            assert init_res.server_info.name == "esic-max-knowledge"

            tools_res = await session.list_tools()
            tool_names = {t.name for t in tools_res.tools}
            assert tool_names == {
                "search_esic_rules",
                "read_document_clauses",
                "check_temporal_chain",
                "explore_legal_graph",
                "extract_pdf_excerpt",
            }

            s_res = await session.call_tool(
                "search_esic_rules",
                {"query": "emergency heart stent non-empanelled private hospital", "limit": 5},
            )
            assert not s_res.is_error
            s_text = "\n".join(getattr(c, "text", "") for c in s_res.content)
            assert not INTERNAL_TOKEN_RE.findall(s_text)
            parsed = json.loads(s_text)
            assert parsed["total_hits"] >= 1
            doc_ref = parsed["results"][0]["doc_ref"]

            c_res = await session.call_tool("read_document_clauses", {"doc_ref": doc_ref, "keyword": "stent"})
            assert not c_res.is_error
            c_text = "\n".join(getattr(c, "text", "") for c in c_res.content)
            assert not INTERNAL_TOKEN_RE.findall(c_text)

            t_res = await session.call_tool("check_temporal_chain", {"doc_ref": doc_ref})
            assert not t_res.is_error

            g_res = await session.call_tool("explore_legal_graph", {"doc_ref": doc_ref})
            assert not g_res.is_error
            g_text = "\n".join(getattr(c, "text", "") for c in g_res.content)
            assert "Shiva Kant Jha" in g_text
            assert not INTERNAL_TOKEN_RE.findall(g_text)

            p_res = await session.call_tool("extract_pdf_excerpt", {"doc_ref": doc_ref, "pages": [9], "radius": 1})
            assert not p_res.is_error
            p_parsed = json.loads("\n".join(getattr(c, "text", "") for c in p_res.content))
            assert p_parsed["status"] == "extracted"
            assert Path(p_parsed["excerpt_path"]).is_file()
