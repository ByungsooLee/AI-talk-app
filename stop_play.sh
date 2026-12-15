#!/usr/bin/env bash
cd "$(dirname "$0")"
for f in run/tunnel.pid run/app.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; rm -f "$f"; done
echo 'stopped app + tunnel (AivisSpeech engine left running; stop it with: kill $(cat run/aivis.pid))'
