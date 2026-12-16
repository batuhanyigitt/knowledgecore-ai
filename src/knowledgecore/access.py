"""Verify caller identity before retrieval and limit DB settings to one transaction."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import jwt
import psycopg

from .corpus import ACCESS_ORDER, CLEARANCE, Role


class AccessError(ValueError):
    """Authentication or database scope could not be established."""


@dataclass(frozen=True)
class Principal:
    tenant: str
    role: Role


def authenticate(token: str, secret: str) -> Principal:
    if len(secret.encode()) < 32:
        raise AccessError("KC_JWT_SECRET must contain at least 32 bytes")
    if not token or len(token) > 8192:
        raise AccessError("invalid or expired access token")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer="knowledgecore",
            audience="knowledgecore-api",
            options={"require": ["iss", "aud", "sub", "exp", "iat", "tenant", "role"], "strict_aud": True},
        )
        tenant = claims["tenant"]
        if not isinstance(tenant, str) or not re.fullmatch("[a-z][a-z0-9-]{0,63}", tenant):
            raise ValueError
        if not isinstance(claims["sub"], str) or not claims["sub"].strip():
            raise ValueError
        if any(type(claims[key]) is not int for key in ("exp", "iat")) or claims["exp"] <= claims["iat"]:
            raise ValueError
        return Principal(tenant, Role(claims["role"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
        raise AccessError("invalid or expired access token") from None


@contextmanager
def reader(conn: psycopg.Connection, tenant: str, role: Role) -> Iterator[None]:
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise AccessError("reader requires an idle connection")
    rank = ACCESS_ORDER.index(CLEARANCE[Role(role)])
    with conn.transaction():
        conn.execute("SET LOCAL ROLE kc_reader")
        conn.execute("SET LOCAL statement_timeout = '5s'")
        conn.execute(
            "SELECT set_config('app.tenant_id', %s, true), set_config('app.clearance_rank', %s, true)",
            (tenant, str(rank)),
        )
        yield


def require_reader_login(conn: psycopg.Connection) -> None:
    """Refuse the migration account or an installation missing the access policy."""
    row = conn.execute(
        """SELECT NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreaterole
                  AND NOT pg_has_role(r.oid, c.relowner, 'MEMBER')
                  AND pg_has_role(r.oid, 'kc_reader', 'MEMBER')
                  AND c.relrowsecurity AND c.relforcerowsecurity
           FROM pg_roles r JOIN pg_class c ON c.oid = 'chunks'::regclass
           WHERE r.rolname = session_user"""
    ).fetchone()
    if not row or not row[0]:
        raise AccessError("a restricted application login and migration 0003 are required")
