@echo off
rem teatender 試す版（手元のWindowsで動かす）。ダブルクリックで起動
chcp 65001 > nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
set TEATENDER_THEME=
set TEATENDER_SCENE_PROFILE=
set TEATENDER_PASSCODE=
start "" http://127.0.0.1:8768/play
where py > nul 2> nul && (py -3 app.py --port 8768 --llm gemini) || (python app.py --port 8768 --llm gemini)
pause
