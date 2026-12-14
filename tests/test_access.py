import pytest

from knowledgecore.corpus import AccessLevel, Role, can_read, readable_levels


def test_a_customer_reads_only_public_documents() -> None:
    assert readable_levels(Role.CUSTOMER) == {AccessLevel.PUBLIC}


def test_a_support_agent_reads_public_and_support_documents() -> None:
    assert readable_levels("support_agent") == {AccessLevel.PUBLIC, AccessLevel.SUPPORT_AGENT}


def test_staff_read_everything() -> None:
    assert readable_levels(Role.STAFF) == set(AccessLevel)


@pytest.mark.parametrize(
    ("role", "level", "allowed"),
    [
        ("customer", "support_agent", False),
        ("customer", "internal", False),
        ("support_agent", "internal", False),
        ("support_agent", "public", True),
        ("staff", "internal", True),
    ],
)
def test_can_read(role: str, level: str, allowed: bool) -> None:
    assert can_read(role, level) is allowed


@pytest.mark.parametrize("role", ["admin", "", "Customer", "internal"])
def test_an_unknown_role_reads_nothing_and_fails_loudly(role: str) -> None:
    with pytest.raises(ValueError):
        readable_levels(role)


def test_an_unknown_access_level_is_an_error_not_a_denial() -> None:
    with pytest.raises(ValueError):
        can_read("staff", "secret")
