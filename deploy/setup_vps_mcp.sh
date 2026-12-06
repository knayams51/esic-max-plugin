#!/usr/bin/env bash
set -euo pipefail

# Bootstrap esic-max-knowledge MCP server on Oracle Linux ARM64 VPS alongside /opt/max-data.
# Usage: sudo DOMAIN=esic-mcp.example.com bash deploy/setup_vps_mcp.sh

DOMAIN="${DOMAIN:-esic-mcp.example.com}"
APP_DIR="/opt/esic-max-plugin"

sudo mkdir -p "${APP_DIR}" /opt/max-state/mcp_excerpts /etc/esic-max-mcp
sudo chown -R ubuntu:ubuntu "${APP_DIR}" /opt/max-state/mcp_excerpts

if [ ! -d "${APP_DIR}/.venv" ]; then
  python3.11 -m venv "${APP_DIR}/.venv" || python3 -m venv "${APP_DIR}/.venv"
fi
"${APP_DIR}/.venv/bin/pip" install --quiet --upgrade pip
"${APP_DIR}/.venv/bin/pip" install --quiet -e "${APP_DIR}"

if [ ! -f /etc/esic-max-mcp/mcp.env ]; then
  BEARER_TOK=$("${APP_DIR}/.venv/bin/python" -c "import secrets; print(secrets.token_urlsafe(32))")
  REF_SEC=$("${APP_DIR}/.venv/bin/python" -c "import secrets; print(secrets.token_hex(32))")
  sudo bash -c "cat > /etc/esic-max-mcp/mcp.env <<EOF
MAX_RUNTIME_DB=/opt/max-data/max_runtime.sqlite
MAX_ASSETS_DIR=/opt/max-data/assets
MAX_EXCERPT_OUT_DIR=/opt/max-state/mcp_excerpts
MAX_REF_SECRET=${REF_SEC}
MCP_BEARER_TOKEN=${BEARER_TOK}
MAX_ALLOWED_HOSTS=${DOMAIN},127.0.0.1:*,localhost:*
MAX_PUBLIC_BASE_URL=https://${DOMAIN}
MAX_EXCERPT_TTL_SECONDS=3600
MCP_STATELESS_HTTP=true
EOF"
  sudo chown ubuntu:ubuntu /etc/esic-max-mcp/mcp.env
  sudo chmod 600 /etc/esic-max-mcp/mcp.env
  echo "Generated new Bearer token in /etc/esic-max-mcp/mcp.env"
fi

tr -d '\r' < "${APP_DIR}/deploy/esic-max-mcp.service" | sudo tee /etc/systemd/system/esic-max-mcp.service > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now esic-max-mcp.service
sudo systemctl status esic-max-mcp.service --no-pager || true
