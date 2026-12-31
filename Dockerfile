FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    ca-certificates \
    tar \
    && rm -rf /var/lib/apt/lists/*

# نصب wgcf برای ثبت‌نام رایگان و ساخت کانفیگ Cloudflare WARP
ARG WGCF_VERSION=2.2.25
RUN curl -fsSL "https://github.com/ViRb3/wgcf/releases/download/v${WGCF_VERSION}/wgcf_${WGCF_VERSION}_linux_amd64" -o /usr/local/bin/wgcf \
    && chmod +x /usr/local/bin/wgcf

# نصب wireproxy برای اجرای WireGuard در فضای کاربری (بدون نیاز به NET_ADMIN)
ARG WIREPROXY_VERSION=1.0.9
RUN curl -fsSL "https://github.com/whyvl/wireproxy/releases/download/v${WIREPROXY_VERSION}/wireproxy_linux_amd64.tar.gz" \
    | tar -xz -C /usr/local/bin wireproxy \
    && chmod +x /usr/local/bin/wireproxy

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x /app/start.sh

CMD ["/app/start.sh"]
