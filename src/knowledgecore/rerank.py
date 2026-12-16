"""Optional local mMARCO cross-encoder. Model files stay outside the repository."""

from importlib import import_module
from math import isfinite
from pathlib import Path


class RerankError(RuntimeError):
    """The local cross-encoder is unavailable or produced invalid scores."""


def order(ids: list[str], scores: list[float]) -> list[str]:
    if len(scores) != len(ids) or not all(isfinite(value) for value in scores):
        raise RerankError("invalid cross-encoder scores")
    return [ids[i] for i in sorted(range(len(ids)), key=scores.__getitem__, reverse=True)]


class CrossEncoder:
    def __init__(self) -> None:
        root = Path.home() / ".cache/knowledgecore/mmarco"
        try:
            ort = import_module("onnxruntime")
            tokenizer = import_module("tokenizers").Tokenizer
        except ImportError as exc:
            raise RerankError("install the rerank extra: pip install '.[rerank]'") from exc
        try:
            self.tokenizer = tokenizer.from_file(str(root / "tokenizer.json"))
            self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
            self.tokenizer.enable_truncation(max_length=512)
            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            self.session = ort.InferenceSession(str(root / "model.onnx"), options, providers=["CPUExecutionProvider"])
        except Exception as exc:
            raise RerankError("cannot load local mMARCO files; see docs/golden-set.md") from exc

    def rank(self, question: str, passages: dict[str, str]) -> list[str]:
        return list(self.ranked_scores(question, passages))

    def ranked_scores(self, question: str, passages: dict[str, str]) -> dict[str, float]:
        if not passages:
            return {}
        if len(passages) > 10 or not question.strip() or len(question) > 2000:
            raise RerankError("expected a question and at most ten candidates")
        try:
            pairs = self.tokenizer.encode_batch([(question, text) for text in passages.values()])
            inputs = {"input_ids": [p.ids for p in pairs], "attention_mask": [p.attention_mask for p in pairs]}
            logits = self.session.run(["logits"], inputs)[0]
            scores = [float(row[0]) for row in logits]
        except Exception as exc:
            raise RerankError("local cross-encoder inference failed") from exc
        ranked = order(list(passages), scores)
        values = dict(zip(passages, scores, strict=True))
        return {key: values[key] for key in ranked}
