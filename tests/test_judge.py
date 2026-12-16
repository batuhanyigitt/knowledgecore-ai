"""No live judge or human labels in CI."""

import json

import httpx
import pytest

from knowledgecore.answers import UNKNOWN
from knowledgecore.evals.golden import GoldenError
from knowledgecore.evals.judge import CORRECT, agreement, fingerprint, grade, verdict


def test_correct_answer_may_cite_an_unsupported_claim() -> None:
    inputs = []

    def respond(request: httpx.Request) -> httpx.Response:
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        inputs.append(data)
        return httpx.Response(200, json={"message": {"content": json.dumps({"pass": len(inputs) == 1})}})

    case = dict(
        id="sample",
        question="When?",
        reference="Friday",
        kind="answerable",
        sources={"a": "Other text", "b": "Friday"},
        response=dict(status="answered", answer="Friday", claims=[dict(text="Friday", chunk_ids=["a"])]),
    )
    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(respond)) as http:
        result = grade(http, case)
    assert result["correct"] and not result["grounded"]
    assert inputs[1] == {"claim": "Friday", "citations": ["Other text"]}


@pytest.mark.parametrize("kind,expected", [("answerable", False), ("unauthorized", True), ("unanswerable", True)])
def test_abstention_has_no_grounding_score(kind: str, expected: bool) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))) as http:
        result = grade(http, dict(id="test", kind=kind, response=dict(status=UNKNOWN)))
    assert result["correct"] is expected and result["grounded"] is None


def test_invalid_judge_is_not_counted_as_failure_or_success() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"message": {"content": '{"pass":"false"}'}}))
    with httpx.Client(base_url="http://localhost", transport=transport) as http, pytest.raises(GoldenError):
        verdict(http, CORRECT, {})


def test_agreement_rejects_missing_duplicate_or_changed_cases() -> None:
    cases = [dict(id=str(n), response=dict(status="answered")) for n in range(20)]
    rows = [dict(digest=fingerprint(c), correct=True, grounded=True) for c in cases]
    reviews = [dict(case=c, correct=True, grounded=False) for c in cases]
    assert agreement(rows, reviews) == "correctness agreement: 20/20 (100.0%)\ngrounding agreement: 0/20 (0.0%)"
    for bad in (reviews[:-1], [reviews[0]] * 20, [dict(reviews[0], correct=None), *reviews[1:]]):
        with pytest.raises(GoldenError):
            agreement(rows, bad)
    cases[0]["id"] = "changed"
    with pytest.raises(GoldenError):
        agreement(rows, reviews)


@pytest.mark.parametrize("quote,expected", [("30 days", True), ("7 days", False), ("", False)])
def test_positive_support_requires_an_exact_quote(quote: str, expected: bool) -> None:
    from knowledgecore.evals.judge import SUPPORTED

    content = json.dumps({"evidence": quote, "pass": True})
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"message": {"content": content}}))
    with httpx.Client(base_url="http://localhost", transport=transport) as http:
        assert verdict(http, SUPPORTED, {"claim": "One month", "citations": ["Within 30 days"]}) is expected
