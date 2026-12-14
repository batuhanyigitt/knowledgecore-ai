from datetime import date

from conftest import TENANT, CorpusFactory, doc_entry, md_text

from knowledgecore.corpus import canary_for
from knowledgecore.validate import validate_corpus


def messages(root, **kwargs) -> list[str]:  # type: ignore[no-untyped-def]
    return [str(problem) for problem in validate_corpus(root, check_shape=False, **kwargs)]


def three_levels() -> list[dict]:  # type: ignore[type-arg]
    return [doc_entry("acme-returns"), doc_entry("acme-playbook", "support_agent"), doc_entry("acme-costs", "internal")]


def test_a_sound_corpus_has_no_problems(make_corpus: CorpusFactory) -> None:
    assert messages(make_corpus(three_levels())) == []


def test_a_missing_file_is_reported(make_corpus: CorpusFactory) -> None:
    root = make_corpus(three_levels())
    (root / "acme/internal/acme-costs.md").unlink()
    assert messages(root) == ["acme-costs: file acme/internal/acme-costs.md does not exist"]


def test_a_file_outside_the_manifest_is_reported(make_corpus: CorpusFactory) -> None:
    root = make_corpus(three_levels(), files={"acme/public/stray.md": "# Stray\n"})
    assert messages(root) == ["corpus/acme/public/stray.md: file is not in the manifest"]


def test_a_document_filed_under_the_wrong_access_level_is_reported(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-costs", "internal")
    root = make_corpus([entry], files={"acme/public/acme-costs.md": md_text(entry)})
    (root / "acme/internal/acme-costs.md").unlink()
    found = messages(root)
    assert "acme-costs: file acme/internal/acme-costs.md does not exist" in found
    assert "corpus/acme/public/acme-costs.md: file is not in the manifest" in found


def test_duplicate_ids_and_unknown_tenants_are_reported(make_corpus: CorpusFactory) -> None:
    docs = [doc_entry("acme-returns"), doc_entry("acme-returns"), doc_entry("other-faq", tenant="other")]
    found = messages(make_corpus(docs))
    assert found.count("acme-returns: id is used by more than one document") == 2
    assert "other-faq: unknown tenant 'other'" in found


def test_the_id_must_start_with_the_tenant(make_corpus: CorpusFactory) -> None:
    found = messages(make_corpus([doc_entry("returns")]))
    assert "returns: id must be 'acme-' followed by lowercase letters, digits and dashes" in found


def test_the_markdown_title_must_match_the_manifest(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-returns")
    root = make_corpus([entry], files={"acme/public/acme-returns.md": "# Something else\n"})
    assert messages(root) == ["acme-returns: first line must be '# Title of acme-returns'"]


def test_a_language_the_tenant_does_not_use_is_reported(make_corpus: CorpusFactory) -> None:
    assert messages(make_corpus([doc_entry("acme-faq", language="de")])) == [
        "acme-faq: language 'de' is not one of acme's languages"
    ]


def test_a_non_public_document_needs_its_canary_in_the_manifest_and_the_text(make_corpus: CorpusFactory) -> None:
    wrong = doc_entry("acme-costs", "internal", canary="KC-0000000000")
    missing_text = doc_entry("acme-playbook", "support_agent")
    root = make_corpus(
        [wrong, missing_text],
        files={
            "acme/internal/acme-costs.md": md_text(wrong),
            "acme/support_agent/acme-playbook.md": f"# {missing_text['title']}\n\nNo marker here.\n",
        },
    )
    found = messages(root)
    assert f"acme-costs: canary must be {canary_for('acme-costs')}" in found
    assert f"acme-playbook: canary {canary_for('acme-playbook')} is missing on page 1" in found


def test_a_public_document_with_a_canary_is_reported(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-returns", canary=canary_for("acme-returns"))
    found = messages(make_corpus([entry]))
    assert "acme-returns: a public document must not have a canary" in found


def test_another_documents_canary_in_the_text_is_a_leak(make_corpus: CorpusFactory) -> None:
    secret = doc_entry("acme-costs", "internal")
    public = doc_entry("acme-faq")
    leaked = md_text(public, body=f"Copied from the cost sheet: {secret['canary']}")
    root = make_corpus([secret, public], files={"acme/public/acme-faq.md": leaked})
    assert messages(root) == [f"acme-faq: contains the canary of acme-costs ({secret['canary']})"]


def test_real_looking_contact_data_is_reported(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-faq")
    body = "Write to jan@gmail.com or see https://www.acme.pl/help. Card 4111 1111 1111 1111. Or help@acme.example."
    found = messages(make_corpus([entry], files={"acme/public/acme-faq.md": md_text(entry, body=body)}))
    assert "acme-faq: mentions gmail.com; synthetic data uses .example domains only" in found
    assert "acme-faq: mentions www.acme.pl; synthetic data uses .example domains only" in found
    assert "acme-faq: contains a 12+ digit number (card, account or phone number?)" in found
    assert not any("acme.example" in message for message in found)


def test_a_superseded_version_must_point_at_the_active_one(make_corpus: CorpusFactory) -> None:
    new = doc_entry("acme-shipping", effective_date=date(2026, 10, 1))
    old = doc_entry(
        "acme-shipping-2025",
        status="superseded",
        superseded_by="acme-shipping",
        effective_date=date(2025, 3, 1),
        valid_until=date(2026, 9, 30),
    )
    assert messages(make_corpus([new, old])) == []

    dangling = {**old, "superseded_by": "acme-nothing"}
    assert messages(make_corpus([new, dangling])) == [
        "acme-shipping-2025: superseded_by 'acme-nothing' is not in the manifest"
    ]

    overlapping = {**old, "valid_until": date(2026, 12, 31)}
    assert messages(make_corpus([new, overlapping])) == [
        "acme-shipping-2025: valid_until must fall between its own effective_date and the newer version's"
    ]


def test_an_active_document_cannot_carry_superseded_fields(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-faq", valid_until=date(2026, 12, 31))
    assert messages(make_corpus([entry])) == [
        "acme-faq: only a superseded document has superseded_by and valid_until"
    ]


def test_a_broken_manifest_is_one_problem_not_a_crash(make_corpus: CorpusFactory) -> None:
    entry = doc_entry("acme-faq")
    del entry["title"]
    assert messages(make_corpus([entry], files={"acme/public/acme-faq.md": "# x\n"})) == [
        "manifest: documents[0] (acme-faq): missing title"
    ]
    bad_level = doc_entry("acme-faq", access_level="secret")
    found = messages(make_corpus([bad_level], files={}))
    assert found == ["manifest: documents[0] (acme-faq): 'secret' is not a valid AccessLevel"]


def test_tenant_contact_data_must_be_synthetic(make_corpus: CorpusFactory) -> None:
    tenant = {**TENANT, "support_email": "help@acme.pl", "currencies": ["zł"]}
    found = messages(make_corpus([doc_entry("acme-faq")], tenants=[tenant]))
    assert "tenant acme: support_email must use a reserved .example domain" in found
    assert "tenant acme: currency 'zł' is not a three-letter code" in found


def test_the_shape_check_asks_for_every_access_level_and_both_formats(make_corpus: CorpusFactory) -> None:
    root = make_corpus([doc_entry("acme-faq")])
    found = [str(problem) for problem in validate_corpus(root)]
    assert "corpus: 1 documents; at least 40 needed" in found
    assert "tenant acme: has no support_agent document" in found
    assert "tenant acme: has no internal document" in found
    assert "tenant acme: has no pdf document" in found
