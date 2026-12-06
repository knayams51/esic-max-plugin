# Publishing `esic-max-plugin` Globally on Antigravity

Your plugin bundle is already compliant with Antigravity's plugin specification (`plugin.json`, `assets/logo.svg`, `rules/AGENTS.md`, `skills/*/SKILL.md`, and Streamable HTTP `/mcp` server).

Complete the steps below when moving from **local Windows testing** to **global public distribution**:

---

## 1. Host the Read-Only MCP Server on Your Oracle Linux ARM64 VPS

1. Copy/clone this repo to `/opt/esic-max-plugin` on the VPS (which already holds `/opt/max-data/max_runtime.sqlite` and `/opt/max-data/assets/`).
2. Bootstrap systemd & env:
   ```bash
   sudo DOMAIN=esic-mcp.yourdomain.com bash /opt/esic-max-plugin/deploy/setup_vps_mcp.sh
   ```
3. Configure Caddy TLS reverse proxy using [deploy/Caddyfile.example](deploy/Caddyfile.example) (`flush_interval -1` for Streamable HTTP).
4. **Choose Authentication Mode for Global Users:**
   - **Public Read-Only (Recommended for open ESIC circulars):** Remove `MCP_BEARER_TOKEN` from `/etc/esic-max-mcp/mcp.env`, restart `esic-max-mcp.service`, and enforce per-IP rate limiting in Caddy. Users need zero credentials.
   - **Authenticated (OAuth 2.0):** If restricting access per user for the official Marketplace, front `/mcp` with an OAuth 2.0 proxy/provider supporting Dynamic Client Registration (RFC 7591) and allowlist Antigravity's callback URIs:
     - `https://antigravity.google/oauth-callback`
     - `https://antigravity.google.com/oauth/callback`
   > **Important:** Never commit a static `Bearer` token into a public `mcp_config.json`.

Verify your live HTTPS endpoint:
```bash
curl -fsS https://esic-mcp.yourdomain.com/health
```

---

## 2. Prepare the Public GitHub Branch / Release

Before pushing the public repo for global installation:

1. **Replace `mcp_config.json`** with [deploy/mcp_config.marketplace.json](deploy/mcp_config.marketplace.json) and substitute your real domain:
   ```json
   {
     "mcpServers": {
       "esic-max-knowledge": {
         "url": "https://esic-mcp.yourdomain.com/mcp"
       }
     }
   }
   ```
2. **Add `repository` and `homepage` to `plugin.json`:**
   ```json
   "homepage": "https://github.com/<your-org>/esic-max-plugin",
   "repository": "https://github.com/<your-org>/esic-max-plugin"
   ```
   Optionally add a `LICENSE` file (e.g., `Apache-2.0`) and `"license": "Apache-2.0"` in `plugin.json`.
3. **Run the strict Marketplace validator:**
   ```powershell
   .venv\Scripts\python.exe scripts\validate_plugin.py --marketplace
   ```
   And if using the Antigravity CLI (`agy`):
   ```bash
   agy plugin validate --strict .
   ```

---

## 3. Share & Submit

- **Direct Global Install (works immediately once pushed to GitHub):**
  ```bash
  agy plugin install https://github.com/<your-org>/esic-max-plugin
  ```
- **Official Antigravity Agent Marketplace Submission:**
  Push the validated repository to GitHub and submit your repository URL through the official Antigravity plugin submission form at **https://antigravity.google** (`https://antigravity.google/docs/plugins`) for review and listing in the Marketplace catalog.
