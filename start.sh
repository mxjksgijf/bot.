#!/bin/sh
set -e

WARP_DIR="/app/warp"
mkdir -p "$WARP_DIR"
cd "$WARP_DIR"

# ثبت‌نام خودکار در Cloudflare WARP (اگر فایل کانفیگ وجود نداشته باشد)
if [ ! -f "$WARP_DIR/wgcf-profile.conf" ]; then
    echo "[WARP] Registering new Cloudflare WARP account..."
    wgcf register --accept-tos || true
    wgcf generate || true
fi

# ساخت فایل تنظیمات wireproxy با دو پورت SOCKS5 و HTTP
if [ -f "$WARP_DIR/wgcf-profile.conf" ]; then
    cp "$WARP_DIR/wgcf-profile.conf" "$WARP_DIR/wireproxy.conf"
    cat >> "$WARP_DIR/wireproxy.conf" << 'EOF'

[Socks5]
BindAddress = 127.0.0.1:40000

[http]
BindAddress = 127.0.0.1:40001
EOF
    echo "[WARP] Starting wireproxy on 127.0.0.1:40000 (SOCKS5) & 127.0.0.1:40001 (HTTP)..."
    wireproxy -c "$WARP_DIR/wireproxy.conf" &
    sleep 3
    export WARP_PROXY="socks5h://127.0.0.1:40000"
    export WARP_HTTP_PROXY="http://127.0.0.1:40001"
    echo "[WARP TRACE]"
    curl -s --socks5-hostname 127.0.0.1:40000 https://www.cloudflare.com/cdn-cgi/trace | grep -E "warp=|ip=" || echo "[WARP] Connection FAILED"
else
    echo "[WARP] WARNING: Could not generate wgcf-profile.conf, continuing without proxy."
fi

cd /app

# نام فایل اصلی اجرای رباتت را اینجا یا در متغیر BOT_ENTRY تنظیم کن (مثلاً bot.py یا main.py)
exec python "${BOT_ENTRY:-main.py}"
