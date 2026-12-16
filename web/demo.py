"""Loopback demo for the synthetic Docker corpus. No persistent tokens or write connection."""

import json
import os
import secrets
import subprocess
import time

import jwt
import uvicorn
from psycopg.conninfo import conninfo_to_dict

from knowledgecore.corpus import Role

url = os.environ.pop("KC_DATABASE_URL")
db = conninfo_to_dict(url)
if (db.get("host"), db.get("port"), db.get("dbname")) != ("127.0.0.1", "5433", "knowledgecore"):
    raise SystemExit("Local demo requires the default Docker database")
secret = secrets.token_hex(32)
now = int(time.time())
tokens = {
    f"{tenant}/{role}": jwt.encode(
        dict(
            sub="local-demo",
            iss="knowledgecore",
            aud="knowledgecore-api",
            iat=now,
            exp=now + 28800,
            tenant=tenant,
            role=role,
        ),
        secret,
        algorithm="HS256",
    )
    for tenant in ("oakline", "bergwerk", "lale")
    for role in Role
}
env = {k: v for k, v in os.environ.items() if not k.startswith("KC_")}
env["KC_DEMO_TOKENS"] = json.dumps(tokens)
os.environ.update(KC_LOCAL_DEMO="1", KC_READER_DATABASE_URL=url, KC_JWT_SECRET=secret)
with subprocess.Popen(
    ["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", "3000"], cwd="web", env=env
) as frontend:
    try:
        uvicorn.run("knowledgecore.api:app", host="127.0.0.1", port=8000)
    finally:
        frontend.terminate()
