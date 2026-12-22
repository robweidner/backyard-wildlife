import tempfile
import unittest
from pathlib import Path

from tools.display import display_audio


class DisplayTests(unittest.TestCase):
    def test_choose_a_single_audio_display_by_card_name(self):
        with tempfile.TemporaryDirectory() as root:
            cards = Path(root)
            self.assertEqual(display_audio(cards), [])
            for i in (0, 1):
                card = cards / f"card{i + 2}"
                card.mkdir()
                (card / "id").write_text(f"vc4hdmi{i}\n")
                (card / "eld#0").write_text("sad_count 0")
            (cards / "card3/eld#0").write_text("sad0_coding_type [0x1] LPCM")
            self.assertEqual(
                display_audio(cards), ["--alsa-output-device=hdmi:CARD=vc4hdmi1,DEV=0"]
            )
            (cards / "card2/eld#0").write_text("sad0_coding_type [0x1] LPCM")
            self.assertEqual(display_audio(cards), [])
