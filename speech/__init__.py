"""音声アダプタ。v1 はブラウザの Web Speech API を使う。サーバ側ライブ STT/TTS は無効スタブ。"""
from .stt import LiveSTTAdapter, BrowserSTTHint
from .tts import LiveTTSAdapter, BrowserTTSHint
