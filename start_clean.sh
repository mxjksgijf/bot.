#!/bin/sh
set -e
cd /app
exec python "${BOT_ENTRY:-main.py}"
