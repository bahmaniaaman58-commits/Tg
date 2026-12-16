#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
umask 077
for tool in python3 ffmpeg ffprobe; do
    command -v "$tool" >/dev/null || { echo "Missing $tool. Install python3 python3-venv ffmpeg."; exit 1; }
done
python3 -c 'import sys; assert sys.version_info >= (3,11), "Python 3.11+ required"'
if [[ ! -f .env ]]; then
    cp .env.example .env
    chmod 600 .env
    echo 'Configure credentials and domain allowlist in .env, then rerun.'
    exit 1
fi
chmod 600 .env
if [[ ! -x .venv/bin/python ]]; then python3 -m venv .venv; fi
if [[ ! -f .venv/.installed ]] || [[ requirements.txt -nt .venv/.installed ]]; then
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -r requirements.txt
    touch .venv/.installed
fi
mkdir -p logs data/temp
chmod 700 logs data data/temp
exec .venv/bin/python -u bot.py
