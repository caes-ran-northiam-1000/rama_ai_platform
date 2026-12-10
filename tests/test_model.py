import importlib.util
import unittest

HAS_TORCH = importlib.util.find_spec("torch") is not None

@unittest.skipUnless(HAS_TORCH, "PyTorch is required for Transformer tests")
class TransformerTests(unittest.TestCase):
    def test_decoder_returns_next_token_logits(self):
        import torch
        from rama_slm.model.transformer import RamaTransformer
        model = RamaTransformer(vocab_size=280, d_model=16, n_heads=4, n_layers=1, block_size=8, dropout=0.0)
        output = model(torch.tensor([[257, 65, 66], [257, 67, 68]], dtype=torch.long))
        self.assertEqual(tuple(output.shape), (2, 3, 280))

if __name__ == "__main__":
    unittest.main()
