#!/usr/bin/env bash
# teatender 試す版：ローカル音声エンジン（AivisSpeech）＋アプリ（:8768, 返事のAI=Gemini無料枠）＋公開HTTPS（cloudflared）を起動する。
# 止めるとき: ./stop_play.sh
set -uo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
PORT="${PORT:-8768}"
mkdir -p run
unset TEATENDER_THEME TEATENDER_SCENE_PROFILE
if ! curl -fs http://127.0.0.1:10101/version >/dev/null; then
  AIVIS_ENGINE_DIR="${AIVIS_ENGINE_DIR:-}"   # AivisSpeech Engine を展開したフォルダ（任意。未設定なら起動しない）
  [ -n "$AIVIS_ENGINE_DIR" ] && [ -x "$AIVIS_ENGINE_DIR/run" ] && ( cd "$AIVIS_ENGINE_DIR" && nohup ./run --host 127.0.0.1 --port 10101 --disable_sentry --cpu_num_threads 4 > "$HERE/run/aivis.log" 2>&1 & echo $! > "$HERE/run/aivis.pid" )
  [ -n "$AIVIS_ENGINE_DIR" ] && for i in $(seq 1 90); do curl -fs http://127.0.0.1:10101/version >/dev/null && break; sleep 1; done
fi
[ -f run/passcode ] || python3 -c "import secrets;print(secrets.token_hex(3))" > run/passcode
code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/" || true)
if [ "$code" != "401" ] && [ "$code" != "200" ]; then
  TEATENDER_PASSCODE="$(cat run/passcode)" nohup python3 -u app.py --port "$PORT" --llm gemini > run/app.log 2>&1 &
  echo $! > run/app.pid
  sleep 2
fi
CF="$(command -v cloudflared || echo "$HOME/bin/cloudflared")"
if [ "${NO_TUNNEL:-0}" != "1" ] && [ -x "$CF" ]; then
  if ! { [ -f run/tunnel.pid ] && kill -0 "$(cat run/tunnel.pid)" 2>/dev/null; }; then
    nohup "$CF" tunnel --no-autoupdate --protocol http2 --url "http://127.0.0.1:$PORT" > run/tunnel.log 2>&1 &
    echo $! > run/tunnel.pid
  fi
  for i in $(seq 1 40); do grep -q 'Registered tunnel connection' run/tunnel.log && break; sleep 0.5; done
  URL=$(grep -o 'https://[a-z0-9-]*[.]trycloudflare[.]com' run/tunnel.log | head -1)
  if grep -q 'Registered tunnel connection' run/tunnel.log; then echo "公開URL: $URL/play?pass=$(cat run/passcode)"; else echo "公開URLは作れませんでした（cloudflared の 7844 番ポートが通らない環境です）。 start_mac.command / start_windows.bat を使ってください。"; kill "$(cat run/tunnel.pid)" 2>/dev/null; rm -f run/tunnel.pid; fi
fi
echo "ローカル: http://127.0.0.1:$PORT/play?pass=$(cat run/passcode)"
