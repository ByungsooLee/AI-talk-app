"""teatender 語りモード：台本（効果音・BGM・間つき）を読み、割り込みを受けても台本に戻る。標準ライブラリのみ・モック専用。"""
from .script import Script, Segment, Line, Item, parse, load_script  # noqa: F401
from .cues import CueEngine, MockBackend, LocalFileBackend, CPM  # noqa: F401
from .music import MusicProvider, MockMusicProvider, SpotifyLinkProvider, Track  # noqa: F401
from .session import NarratorSession  # noqa: F401
from .sfx_catalog import SfxCatalog, CatalogBackend, CatalogError, validate_catalog  # noqa: F401
from .sound_library import SoundLibrary, KeywordTagMatcher, SoundMatcher, SfxEntry  # noqa: F401
from .taste import TasteBuilder, TasteProfile  # noqa: F401
from .export import export_shortform  # noqa: F401 — ショート書き出し（曲区間カット）
