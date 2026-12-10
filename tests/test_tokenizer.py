import tempfile
import unittest
from pathlib import Path

from rama_slm.model.tokenizer import BOS_ID, EOS_ID, ByteBPETokenizer

class TokenizerTests(unittest.TestCase):
    def test_round_trip_unicode_and_special_ids(self):
        tokenizer = ByteBPETokenizer.train(["philosophy and wisdom", "philosophy, meaning, wisdom", "संवाद: जीवनको अर्थ"], vocab_size=340, min_frequency=2)
        text = "Rāma: meaning, meaning; जीवनको अर्थ."
        encoded = tokenizer.encode(text, add_bos=True, add_eos=True)
        self.assertEqual(encoded[0], BOS_ID)
        self.assertEqual(encoded[-1], EOS_ID)
        self.assertEqual(tokenizer.decode(encoded), text)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tokenizer.json"
            tokenizer.save(path)
            loaded = ByteBPETokenizer.load(path)
            self.assertEqual(loaded.decode(loaded.encode(text)), text)

if __name__ == "__main__":
    unittest.main()
