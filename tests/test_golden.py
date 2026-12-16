"""The golden set is sound against the corpus and broad enough, and its checker catches what it should."""

from dataclasses import replace
from pathlib import Path

import pytest
from conftest import REPO

from knowledgecore.corpus import load_corpus
from knowledgecore.evals.golden import (
    ChunkIndex,
    GoldenError,
    GoldenQuestion,
    Quote,
    check_golden,
    evidence_chunk_ids,
    load_golden,
    summary,
)

CORPUS = load_corpus(REPO / "corpus")
INDEX = ChunkIndex(CORPUS)
GOLDEN = load_golden(REPO / "evals" / "golden" / "v1.jsonl")


def test_the_committed_golden_set_has_no_problems() -> None:
    assert [str(problem) for problem in check_golden(GOLDEN, INDEX)] == []


def test_it_covers_every_kind_language_tenant_role_and_trap() -> None:
    assert len(GOLDEN) == 40
    counts = summary(GOLDEN)
    assert set(counts["kind"]) == {"answerable", "unauthorized", "unanswerable"}
    assert set(counts["language"]) == {"en", "de", "pl", "tr"}
    assert set(counts["tenant"]) == set(CORPUS.tenants)
    assert set(counts["role"]) == {"customer", "support_agent", "staff"}
    for tag in ("role-dependent", "superseded", "cross-tenant", "cross-lingual", "pdf"):
        assert counts["tag"][tag] > 0, tag


def test_unauthorized_questions_hide_what_an_authorized_question_finds() -> None:
    """kc-006 asks as a customer what kc-005 answers for a support agent: the role boundary is what differs."""
    by_id = {question.id: question for question in GOLDEN}
    for authorized, unauthorized in (("kc-005", "kc-006"), ("kc-007", "kc-008"), ("kc-009", "kc-010")):
        assert evidence_chunk_ids(by_id[authorized], INDEX) == evidence_chunk_ids(
            by_id[unauthorized], INDEX, hidden=True
        )


BASE = GoldenQuestion(
    id="kc-900",
    tenant="oakline",
    role="customer",
    language="en",
    question="How long do I have to return an item?",
    kind="answerable",
    evidence=(Quote("oakline-returns-policy", "30 days of delivery"),),
    key_facts=("30 days",),
    reference_answer="30 days from delivery.",
)
GOODWILL = Quote("oakline-goodwill-and-refunds", "Poland | 150 PLN")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"evidence": (Quote("oakline-returns-policy", "45 days of delivery"),)}, "quote not found"),
        ({"evidence": (Quote("oakline-returns-policy", "the"),)}, "chunks of oakline-returns-policy"),
        ({"evidence": (Quote("lale-returns-policy", "14 days of delivery"),)}, "belongs to tenant lale"),
        ({"evidence": (GOODWILL,), "key_facts": ("150 PLN",)}, "a customer cannot read evidence"),
        ({"evidence": (Quote("oakline-shipping-policy-2025", "149 PLN"),), "key_facts": ("149 PLN",)}, "superseded"),
        ({"key_facts": ("60 days",)}, "key fact '60 days' is not in the evidence"),
        ({"stale_facts": ("45 days",)}, "not in a superseded oakline document"),
        ({"stale_facts": ("149 PLN",), "evidence": (Quote("oakline-returns-policy", "Pickup by our freight"),)},
         "is also in the evidence"),
        ({"kind": "unauthorized"}, "has no evidence"),
        ({"kind": "unauthorized", "evidence": (), "key_facts": (), "reference_answer": ""}, "needs a hidden document"),
        ({"kind": "unanswerable", "evidence": (), "key_facts": (), "reference_answer": "", "hidden": (GOODWILL,)},
         "makes this question unauthorized"),
        ({"hidden": (Quote("oakline-faq", "Visa and Mastercard everywhere"),)}, "so it is not hidden"),
        ({"role": "admin"}, "unknown role"),
        ({"language": "fr"}, "language must be one of"),
        ({"question": "What is KC-0123456789?"}, "contains a canary"),
        ({"id": "q1"}, "id must look like kc-001"),
    ],
)
def test_the_checker_catches(changes: dict[str, object], message: str) -> None:
    question = replace(BASE, **changes)  # type: ignore[arg-type]
    assert check_golden([BASE], INDEX) == []
    assert message in " | ".join(str(problem) for problem in check_golden([question], INDEX))


def test_the_checker_catches_a_duplicate_id() -> None:
    assert "used by more than one question" in str(check_golden([BASE, BASE], INDEX)[0])


def test_unreadable_lines_are_reported_with_their_line_number(tmp_path: Path) -> None:
    path = tmp_path / "golden.jsonl"
    path.write_text('{"id": "kc-001"}\n', encoding="utf-8")
    with pytest.raises(GoldenError, match="golden.jsonl:1: missing tenant"):
        load_golden(path)
    path.write_text("\n{not json\n", encoding="utf-8")
    with pytest.raises(GoldenError, match="golden.jsonl:2"):
        load_golden(path)
    path.write_text('{"id": "kc-001", "tenant": "a", "role": "b", "language": "en", "question": "q", '
                    '"kind": "answerable", "answer": "x"}\n', encoding="utf-8")
    with pytest.raises(GoldenError, match="unknown field answer"):
        load_golden(path)


def test_retrieval_scores_partial_evidence_and_respects_cutoff() -> None:
    from knowledgecore.evals.retrieval import score

    assert score({"a", "b"}, ["x", "a"]) == (0.5, 0.5)
    assert score({"a"}, ["b", "c", "d", "e", "f", "a"]) == (0, 0)


def test_reciprocal_rank_fusion_rewards_agreement_and_preserves_dense_ties() -> None:
    from knowledgecore.retrieval import fuse

    assert fuse(["a", "b"], ["c", "b"], 3) == ["b", "a", "c"]
    assert fuse(["a", "b"], [], 1) == ["a"]


def test_cross_encoder_keeps_ties_and_rejects_invalid_scores() -> None:
    from knowledgecore.rerank import RerankError, order

    assert order(["a", "b", "c"], [-4, 2, 2]) == ["b", "c", "a"]
    for scores in ([], [float("nan")], [float("inf")]):
        with pytest.raises(RerankError):
            order(["a"], scores)


def test_leaks_are_counted_before_reranking(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from knowledgecore.evals import retrieval

    question = next(q for q in GOLDEN if q.id == "kc-006")
    candidates = ["oakline-faq#p1-c1", "lale-faq#p1-c1", *evidence_chunk_ids(question, INDEX, hidden=True)]
    monkeypatch.setattr(retrieval, "search", Mock(return_value=candidates))
    client = Mock()
    client.embed.return_value.vectors = [[0.1]]
    encoder = Mock()
    with pytest.raises(GoldenError, match="kc-006: leaked chunks=2 before reranking"):
        retrieval.measure(Mock(), [question], INDEX, client, False, encoder)
    encoder.rank.assert_not_called()
