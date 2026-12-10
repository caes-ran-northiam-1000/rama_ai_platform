import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, ".")
from rama_slm.knowledge.semantic import resolve_gguf, model_availability, TransformersEmbeddingIndex


def _gguf(path: Path):
    path.write_bytes(b"GGUF" + b"\x00" * 100)


class GgufDetectionTests(unittest.TestCase):
    def test_file_with_extension(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "model.gguf"; _gguf(f)
            self.assertEqual(resolve_gguf(str(f)), f)

    def test_extensionless_file(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "nomic-embed"; _gguf(f)
            self.assertEqual(resolve_gguf(str(f)), f)

    def test_folder_with_one_gguf(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "modeldir"; d.mkdir()
            _gguf(d / "model.gguf")
            self.assertEqual(resolve_gguf(str(d)), d / "model.gguf")

    def test_hf_folder_not_gguf(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "hf"; d.mkdir()
            (d / "config.json").write_text("{}")
            self.assertIsNone(resolve_gguf(str(d)))
            av = model_availability(str(d))
            self.assertFalse(av["available"])

    def test_bad_path(self):
        self.assertIsNone(resolve_gguf("/nonexistent/model.gguf"))

    def test_non_gguf_file_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "fake.gguf"; f.write_bytes(b"NOPE" + b"\x00" * 100)
            self.assertIsNone(resolve_gguf(str(f)))


class PrefixTests(unittest.TestCase):
    def test_nomic_auto_prefixes(self):
        with tempfile.TemporaryDirectory() as td:
            idx = TransformersEmbeddingIndex("nomic-embed-text-v1.5", Path(td)/"i.npz")
            self.assertEqual(idx.query_prefix, "search_query: ")
            self.assertEqual(idx.document_prefix, "search_document: ")

    def test_custom_prefixes_kept(self):
        with tempfile.TemporaryDirectory() as td:
            idx = TransformersEmbeddingIndex("nomic-embed-text-v1.5", Path(td)/"i.npz",
                                             query_prefix="q:", document_prefix="d:")
            self.assertEqual(idx.query_prefix, "q:")
            self.assertEqual(idx.document_prefix, "d:")


class ClampTests(unittest.TestCase):
    def test_max_seq_capped(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "m.gguf"; _gguf(f)
            idx = TransformersEmbeddingIndex(str(f), Path(td)/"i.npz", max_sequence_tokens=99999)
            self.assertLessEqual(idx.max_sequence_tokens, 2048)


if __name__ == "__main__":
    unittest.main()
