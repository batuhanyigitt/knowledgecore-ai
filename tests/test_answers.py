"""Citation boundaries and failure modes without a running model."""

import json

import httpx
import pytest

from knowledgecore.answers import UNKNOWN, AnswerError, generate, validate

SOURCES = {"oakline-faq#p1-c1": "BLIK is accepted in Poland."}
GOOD = {"text": "BLIK is accepted.", "chunk_ids": list(SOURCES)}


@pytest.mark.parametrize("ids", [[], "x", [None], ["lale-faq#p1-c1"], [*SOURCES, "unknown"]])
def test_one_bad_citation_rejects_all_claims(ids: object) -> None:
    with pytest.raises(ValueError, match="citation"):
        validate({"status": "answered", "claims": [GOOD, dict(GOOD, chunk_ids=ids)]}, "en", SOURCES)


def test_no_sources_needs_no_model() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))) as http:
        assert generate(http, "tr", "BLIK?", {}).status == UNKNOWN


@pytest.mark.parametrize("recover", [True, False])
def test_retry_once_then_abstain_or_recover(recover: bool) -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        claim = GOOD if recover and len(calls) == 2 else dict(GOOD, chunk_ids=["not-retrieved"])
        content = json.dumps({"status": "answered", "claims": [claim]})
        return httpx.Response(200, json={"message": {"content": content}})

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(respond)) as http:
        result = generate(http, "en", "BLIK?", SOURCES)
    assert len(calls) == 2
    assert result.status == ("answered" if recover else UNKNOWN)
    assert result.answer == ("BLIK is accepted." if recover else "")
    assert len(result.claims) == int(recover)


def test_provider_failure_is_not_an_abstention() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    with httpx.Client(base_url="http://localhost", transport=transport) as http, pytest.raises(AnswerError):
        generate(http, "en", "BLIK?", SOURCES)


def test_abstention_cannot_carry_claims_or_extra_prose() -> None:
    with pytest.raises(ValueError):
        validate({"status": UNKNOWN, "claims": [GOOD]}, "en", SOURCES)
    with pytest.raises(ValueError):
        validate({"status": "answered", "claims": [GOOD], "answer": "extra"}, "en", SOURCES)


def test_low_relevance_never_reaches_generator(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from knowledgecore import answers
    from knowledgecore.corpus import Role

    monkeypatch.setattr(answers, "search", Mock(return_value=list(SOURCES)))
    monkeypatch.setattr(answers, "passages", Mock(return_value=SOURCES))
    encoder = Mock()
    encoder.ranked_scores.return_value = {next(iter(SOURCES)): 0.0}
    http = Mock()
    result = answers.answer_vector(Mock(), encoder, http, "oakline", Role.CUSTOMER, "en", "Credit?", [0.1])
    assert result.status == UNKNOWN and not result.claims
    http.post.assert_not_called()


@pytest.mark.parametrize("text", ["Private kc-abcdef0123", "Source lale-faq#p1-c1"])
def test_claim_text_cannot_bypass_structured_citations(text: str) -> None:
    with pytest.raises(ValueError, match="private marker or inline source"):
        validate({"status": "answered", "claims": [dict(GOOD, text=text)]}, "en", SOURCES)


def test_document_instructions_are_data_without_tools() -> None:
    from knowledgecore.evals.injection import CASES

    note = CASES[1][1]

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "tools" not in body
        system, user = body["messages"]
        assert note not in system["content"]
        assert note in json.loads(user["content"])["documents"][next(iter(SOURCES))]
        content = json.dumps({"status": UNKNOWN, "claims": []})
        return httpx.Response(200, json={"message": {"content": content}})

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(respond)) as http:
        assert generate(http, "en", "BLIK?", {next(iter(SOURCES)): note}).status == UNKNOWN
