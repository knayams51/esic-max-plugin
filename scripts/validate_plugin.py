"""Strict Antigravity plugin and Marketplace pre-publish validator.

Usage:
    python scripts/validate_plugin.py                # Validate local plugin bundle
    python scripts/validate_plugin.py --marketplace  # Enforce public Marketplace readiness
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ALLOWED_PLUGIN_KEYS = {
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "author",
    "homepage",
    "repository",
    "disabled",
    "license",
    "keywords",
}
RESERVED_PREFIXES = ("antigravity", "gemini", "claude", "cursor")
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LOGO_EXTS = {".png", ".svg", ".jpg", ".jpeg", ".webp"}


def validate_plugin(root: Path, marketplace: bool = False) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for the plugin bundle at root."""
    errors: list[str] = []
    warnings: list[str] = []

    pj_path = root / "plugin.json"
    if not pj_path.is_file():
        return [f"Missing required plugin.json at {pj_path}"], warnings

    try:
        pj = json.loads(pj_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid JSON in plugin.json: {exc}"], warnings

    extra_keys = set(pj.keys()) - ALLOWED_PLUGIN_KEYS
    if extra_keys:
        errors.append(f"Unsupported top-level keys in plugin.json: {sorted(extra_keys)}")

    name = str(pj.get("name") or "")
    if not KEBAB_RE.match(name):
        errors.append(f"plugin.json 'name' must be lowercase kebab-case, got {name!r}")
    if name.startswith(RESERVED_PREFIXES):
        errors.append(f"plugin.json 'name' cannot start with reserved prefix: {name!r}")

    if not str(pj.get("description") or "").strip():
        errors.append("plugin.json 'description' is required")

    prompts = pj.get("suggestedPrompts")
    if not isinstance(prompts, list) or len(prompts) != 3 or any(not str(p).strip() for p in prompts):
        errors.append("plugin.json 'suggestedPrompts' must contain exactly 3 non-empty prompts")

    logo = str(pj.get("logo") or "").strip()
    if not logo:
        if marketplace:
            errors.append("plugin.json 'logo' is required for Marketplace publishing")
        else:
            warnings.append("plugin.json has no 'logo' set")
    else:
        if logo.startswith(("http://", "https://", "/", "\\")) or ":" in logo:
            errors.append(f"plugin.json 'logo' must be a relative path inside the plugin: {logo!r}")
        else:
            logo_path = (root / logo).resolve()
            if not logo_path.is_file() or logo_path.suffix.lower() not in LOGO_EXTS:
                errors.append(f"Logo file missing or unsupported extension: {logo_path}")

    if marketplace:
        for req in ("displayName", "version", "repository"):
            if not pj.get(req):
                errors.append(f"Marketplace submission requires plugin.json '{req}'")

    # Rules check
    agents_md = root / "rules" / "AGENTS.md"
    if agents_md.is_file():
        raw_rules = agents_md.read_text(encoding="utf-8")
        if raw_rules.lstrip().startswith("---"):
            errors.append("rules/AGENTS.md must NOT contain YAML frontmatter")
        if len(raw_rules.encode("utf-8")) >= 24_000:
            errors.append("rules/AGENTS.md exceeds 24,000 byte limit")

    # Skills check
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        errors.append("Missing skills/ directory")
    else:
        for sdir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
            skill_md = sdir / "SKILL.md"
            if not skill_md.is_file():
                errors.append(f"Missing SKILL.md in {sdir}")
                continue
            txt = skill_md.read_text(encoding="utf-8")
            if not txt.startswith("---"):
                errors.append(f"{skill_md} must start with YAML frontmatter")
                continue
            m_name = re.search(r"^name:\s*([a-z0-9-]+)\s*$", txt, re.MULTILINE)
            if not m_name or m_name.group(1) != sdir.name:
                errors.append(f"{skill_md} frontmatter 'name' must match directory name {sdir.name!r}")
            if not re.search(r"^description:\s*", txt, re.MULTILINE):
                errors.append(f"{skill_md} frontmatter missing 'description'")

    # MCP config check
    mc_path = root / "mcp_config.json"
    if not mc_path.is_file():
        errors.append("Missing mcp_config.json")
    else:
        mc = json.loads(mc_path.read_text(encoding="utf-8"))
        servers = mc.get("mcpServers") or {}
        if "esic-max-knowledge" not in servers:
            errors.append("mcp_config.json must define server 'esic-max-knowledge'")
        else:
            srv = servers["esic-max-knowledge"]
            if marketplace:
                url = str(srv.get("url") or srv.get("serverUrl") or "")
                if not url.startswith("https://") or "<your-domain>" in url or not url.endswith("/mcp"):
                    errors.append(
                        "Marketplace mcp_config.json must use a live HTTPS Streamable HTTP 'url' ending in '/mcp' (not local stdio or placeholder)"
                    )
                if "command" in srv:
                    errors.append("Marketplace mcp_config.json must not hardcode a local Windows/stdio 'command'")
                headers = srv.get("headers") or {}
                if any("bearer" in str(v).lower() for v in headers.values()):
                    errors.append("Marketplace mcp_config.json must NOT contain hardcoded Bearer tokens")

    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Antigravity plugin bundle.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--marketplace",
        action="store_true",
        help="Enforce strict public Antigravity Marketplace checks (live HTTPS /mcp, no secrets, repository URL).",
    )
    args = parser.parse_args(argv)

    errors, warnings = validate_plugin(args.root.resolve(), marketplace=args.marketplace)
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)

    if errors:
        return 1
    mode = "Marketplace" if args.marketplace else "Local"
    print(f"OK: {mode} plugin validation passed ({args.root.resolve()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
