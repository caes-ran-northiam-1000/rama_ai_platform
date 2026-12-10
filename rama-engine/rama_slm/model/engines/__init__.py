"""Engine adapters — exactly four inference engines."""
from .llama_cpp import LlamaCppEngine
from .transformers import TransformersEngine
from .ollama import OllamaEngine
from .mlx import MLXEngine


def build_default_registry(ollama_url: str = "http://127.0.0.1:11434"):
    """Instantiate all four engines; unhealthy ones stay registered but report ok=False."""
    from ..manager import EngineRegistry
    reg = EngineRegistry()
    for eng in (LlamaCppEngine(), TransformersEngine(), OllamaEngine(ollama_url), MLXEngine()):
        reg.register(eng)
    return reg
