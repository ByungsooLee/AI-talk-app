"""v1 reuse bridge loads without mutating production modules."""

from __future__ import annotations

import unittest

from teatender_v2.reuse.v1_bridge import (
    REUSE_CATALOG,
    load_reply_guard,
    novel_words_from_v1,
    passcode_cookie_sha_prefix,
)


class ReuseBridgeTests(unittest.TestCase):
    def test_catalog_documents_decisions(self) -> None:
        self.assertIn("usage.py", REUSE_CATALOG)
        self.assertTrue(REUSE_CATALOG["usage.py"]["reused"])
        self.assertFalse(REUSE_CATALOG["freetalk/session.py / llm_provider.py"]["reused"])

    def test_reply_guard_import(self) -> None:
        rg = load_reply_guard()
        self.assertIsNotNone(rg)
        words = novel_words_from_v1("きょうはすばらしい天気ですね", "天気")
        self.assertIsInstance(words, list)

    def test_passcode_prefix_stable(self) -> None:
        a = passcode_cookie_sha_prefix("secret")
        b = passcode_cookie_sha_prefix("secret")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 32)


if __name__ == "__main__":
    unittest.main()
