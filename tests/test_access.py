"""JWT boundary and unfiltered PostgreSQL reads across all principals."""

import secrets
import time

import jwt
import psycopg
import pytest
from conftest import REPO

from knowledgecore.access import AccessError, Principal, authenticate, reader, require_reader_login
from knowledgecore.cli import main
from knowledgecore.corpus import AccessLevel, Role, can_read, readable_levels
from knowledgecore.ingest import ingest_corpus
from knowledgecore.ingest.postgres import PostgresStore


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


def claims() -> dict[str, object]:
    now = int(time.time())
    return dict(
        sub="test-user",
        iss="knowledgecore",
        aud="knowledgecore-api",
        tenant="oakline",
        role="customer",
        iat=now,
        exp=now + 120,
    )


def test_token_binds_role_and_tenant() -> None:
    secret = secrets.token_hex(32)
    token = jwt.encode(claims(), secret, algorithm="HS256")
    assert authenticate(token, secret) == Principal("oakline", Role.CUSTOMER)
    with pytest.raises(AccessError):
        authenticate(token, secrets.token_hex(32))
    with pytest.raises(AccessError):
        authenticate(jwt.encode(claims(), secret, algorithm="HS512"), secret)


@pytest.mark.parametrize(
    "change",
    [
        {"exp": 1},
        {"iat": "bad"},
        {"tenant": "bad tenant"},
        {"tenant": None},
        {"role": "admin"},
        {"iss": "wrong"},
        {"aud": "wrong"},
        {"sub": ""},
        {"nbf": 4102444800},
    ],
)
def test_bad_claims_are_refused(change: dict[str, object]) -> None:
    secret = secrets.token_hex(32)
    with pytest.raises(AccessError):
        authenticate(jwt.encode(claims() | change, secret, algorithm="HS256"), secret)


def test_authentication_precedes_database_access(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KC_JWT_SECRET", secrets.token_hex(32))
    monkeypatch.delenv("KC_ACCESS_TOKEN", raising=False)
    assert main(["ask-jwt", "--language", "tr", "İade?"]) == 1
    assert "invalid or expired" in capsys.readouterr().err


@pytest.mark.db
def test_unfiltered_reads_on_reused_connection(pg_conninfo: str) -> None:
    with PostgresStore(pg_conninfo) as store:
        ingest_corpus(REPO / "corpus", store, sources=REPO / "corpus_src/pdf")
        conn = store.conn
        with pytest.raises(AccessError):
            require_reader_login(conn)
        all_rows = conn.execute("SELECT id, tenant_id, access_rank, status FROM chunks").fetchall()
        for tenant in ("oakline", "bergwerk", "lale"):
            for role, ceiling in [(Role.STAFF, 2), (Role.SUPPORT_AGENT, 1), (Role.CUSTOMER, 0)]:
                expected = {
                    key
                    for key, owner, level, status in all_rows
                    if owner == tenant and level <= ceiling and status == "active"
                }
                with reader(conn, tenant, role):
                    visible = {row[0] for row in conn.execute("SELECT id FROM chunks")}
                    assert visible == expected and visible
                with conn.transaction():
                    conn.execute("SET LOCAL ROLE kc_reader")
                    assert not conn.execute("SELECT id FROM chunks").fetchall()
        with pytest.raises(psycopg.errors.InsufficientPrivilege), reader(conn, "oakline", Role.STAFF):
            conn.execute("SELECT canary FROM documents")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), reader(conn, "oakline", Role.STAFF):
            conn.execute("UPDATE chunks SET text = text WHERE false")
        with conn.transaction():
            conn.execute("SET LOCAL ROLE kc_reader")
            assert not conn.execute("SELECT id FROM chunks").fetchall()


def test_jwt_command_rejects_role_override() -> None:
    from knowledgecore.cli import build_parser

    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["ask-jwt", "--language", "en", "--role", "staff", "Question?"])
    assert exc.value.code == 2


def test_authenticated_query_uses_verified_principal(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    import knowledgecore.cli as cli
    from knowledgecore.answers import UNKNOWN, Answer

    secret = secrets.token_hex(32)
    monkeypatch.setenv("KC_JWT_SECRET", secret)
    monkeypatch.setenv("KC_ACCESS_TOKEN", jwt.encode(claims(), secret, algorithm="HS256"))
    monkeypatch.setenv("KC_READER_DATABASE_URL", "local-test")
    from contextlib import nullcontext

    monkeypatch.setattr(cli.psycopg, "connect", Mock(return_value=nullcontext(Mock())))
    monkeypatch.setattr(cli, "require_reader_login", Mock())
    monkeypatch.setattr(cli, "CrossEncoder", Mock())
    monkeypatch.setattr("knowledgecore.retrieval.verified_embedder", Mock())
    ask = Mock(return_value=Answer(UNKNOWN, "en"))
    monkeypatch.setattr("knowledgecore.answers.ask", ask)
    assert main(["ask-jwt", "--language", "en", "Question?"]) == 0
    assert ask.call_args.args[4:6] == ("oakline", Role.CUSTOMER)
