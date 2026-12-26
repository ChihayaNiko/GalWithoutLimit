"""Detect optional RAG dependencies in managed and standalone environments."""

from importlib.util import find_spec
from src.story_index import RUN, activate_runtime

activate_runtime()
HAS_VEC = find_spec("sqlite_vec") is not None
HAS_E5 = (
    HAS_VEC
    and (RUN / "e5/model_int8.onnx").is_file()
    and (RUN / "e5/tokenizer.json").is_file()
    and find_spec("tokenizers") is not None
    and find_spec("onnxruntime") is not None
)
