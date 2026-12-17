"""PostgreSQL, read only, as its own MCP server (catalog kind "mcp", agent id postgres-reader).

PG_HOST, PG_PORT, PG_DATABASE, PG_USER, PG_PASSWORD and PG_SSLMODE are the connection's form fields. The login must
be one that can only read: POST /check refuses one that can write (with the reasons), and every tool refuses it too.

  python -m postgres_reader_agent.server
"""

from __future__ import annotations

import os
from collections.abc import Mapping

import psycopg

from agent_kit import login
from agent_kit.mcp_server import serve
from postgres_reader_agent import pg
from postgres_reader_agent.tools import make_tools


def build_tools(env: Mapping[str, str]) -> tuple[list, str | None]:
    """The tools, or none and why."""
    absent = pg.problem(env)
    if absent:
        return [], absent
    try:
        cfg = pg.settings(env)
    except ValueError as error:
        return [], str(error)
    return make_tools(cfg), None


def _refusal(error: Exception) -> str | None:
    """Why the database turned this login down, when it did (so the login is wrong), else None (no answer)."""
    said = str(error).lower()
    if "password authentication failed" in said or "authentication failed" in said:
        return "The server refused this user name or password."
    if "does not exist" in said and ("database" in said or "role" in said):
        return "That database or user does not exist on this server."
    if "no pg_hba.conf entry" in said:
        return "The server does not accept this user from here (its access rules, pg_hba, say no)."
    if "ssl" in said and ("required" in said or "encryption" in said):
        return "The server wants an encrypted connection: set SSL to Always."
    return None


def check_login(values: Mapping[str, str]) -> dict:
    """ONE connection: does the database take this login, and can the login only read."""
    try:
        cfg = pg.settings(values)
    except ValueError as error:
        return login.result(login.REFUSED, str(error))
    try:
        conn = pg.connect(cfg)
    except psycopg.OperationalError as error:
        said = _refusal(error)
        if said:
            return login.result(login.REFUSED, said)
        return login.result(login.UNREACHABLE, f"Could not reach {cfg['host']}:{cfg['port']}: check the address, and that "
                            "this server is allowed to connect (a firewall, a security group or a private network).")
    with conn:
        reasons = pg.write_reasons(conn)
    if reasons:
        return login.result(login.REFUSED, "This login can write, so it is refused: " + " ".join(reasons)
                            + " Make a read-only user: the setup guide has the SQL.")
    return login.result(login.OK, "The database took this login, and it can only read.")


def main() -> None:
    tools, problem = build_tools(os.environ)
    serve(tools, int(os.environ.get("PORT") or 8080), problem, name="postgres-reader", check=check_login)


if __name__ == "__main__":
    main()
