"""English R5 parrot check: true echo vs ordinary / greeting openers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "chat_e2e"))

from chat_e2e import _is_en_parrot_line, _is_parrot_line  # noqa: E402


class EnR5ParrotTests(unittest.TestCase):
    def test_true_echo_fragment_from_guest(self):
        guest = "I used to play Late Bus on loop."
        host = "Late Bus. What stuck with you back then?"
        self.assertTrue(_is_en_parrot_line(host, guest))
        self.assertTrue(_is_parrot_line(host, guest))

    def test_true_echo_comma_i_see(self):
        guest = "I walk the long way past the river."
        host = "Long way, I see. What did you notice most?"
        self.assertTrue(_is_en_parrot_line(host, guest))

    def test_non_echo_ordinary_sentence(self):
        guest = "I used to play Late Bus on loop."
        host = "What part of that track stuck with you the most?"
        self.assertFalse(_is_en_parrot_line(host, guest))
        self.assertFalse(_is_parrot_line(host, guest))

    def test_non_echo_greeting(self):
        guest = "I leave my phone in another room."
        host = "Hi there. What's one small habit you keep?"
        self.assertFalse(_is_en_parrot_line(host, guest))
        self.assertFalse(_is_parrot_line(host, guest))


if __name__ == "__main__":
    unittest.main()
