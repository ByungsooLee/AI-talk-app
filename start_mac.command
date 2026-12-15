#!/bin/bash
# teatender 試す版（手元のMacで動かす）。ダブルクリック、またはターミナルで ./start_mac.command
cd "$(dirname "$0")"
# 同じフォルダに .env があれば読み込む（GEMINI_API_KEY など。.env は Git 管理外）
if [ -f .env ]; then set -a; . ./.env; set +a; fi
unset TEATENDER_THEME TEATENDER_SCENE_PROFILE TEATENDER_PASSCODE
(sleep 2; open "http://127.0.0.1:8768/play") &
python3 app.py --port 8768 --llm gemini
