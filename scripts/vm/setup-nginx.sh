#!/usr/bin/env bash
# Setup nginx as reverse proxy for Leadsman on a Linux VM.
# Run once after Kind cluster is up.
# Usage: DOMAIN=<your host name> bash scripts/vm/setup-nginx.sh
set -euo pipefail

: "${DOMAIN:?Set DOMAIN to your own host name, e.g. DOMAIN=leadsman.example.com}"
if [[ ! "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    echo "DOMAIN is not a host name: $DOMAIN" >&2
    exit 1
fi

sed "s/__DOMAIN__/$DOMAIN/g" << 'EOF' | sudo tee /etc/nginx/sites-available/leadsman
server {
    listen 80;
    server_name __DOMAIN__;

    # CRITICAL: SSE streaming requires buffering disabled.
    proxy_buffering          off;
    proxy_cache              off;
    proxy_read_timeout       600s;
    keepalive_timeout        620s;

    location / {
        proxy_pass           http://127.0.0.1:18080;
        proxy_set_header     Host api.leadsman.local;
        proxy_set_header     X-Real-IP $remote_addr;
        proxy_set_header     X-Forwarded-Proto $scheme;
        proxy_http_version   1.1;
        proxy_set_header     Connection "";
    }
}
EOF

sudo ln -sf /etc/nginx/sites-available/leadsman /etc/nginx/sites-enabled/leadsman
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl start nginx

echo "✅ nginx configured — test with: curl http://$DOMAIN/healthz"
