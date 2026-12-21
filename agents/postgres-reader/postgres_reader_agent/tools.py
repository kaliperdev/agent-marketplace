"""The agent's four tools. Each one opens its own read-only session, first asks the database whether the user can
write, and refuses when it can: a login that can write is never read with, even if it was saved before it could.

They exist for the PII scanner. The entry's `router.agent.chat` is false, so no chat question is offered them."""

from __future__ import annotations

import json

from langchain_core.tools import BaseTool, tool

from postgres_reader_agent import pg


def _name(table: str) -> tuple[str, str]:
    schema, _, name = table.strip().partition(".")
    if not schema or not name:
        raise ValueError("Name the table as schema.table, as pg_list_tables gives it.")
    return schema, name


def make_tools(cfg: dict) -> list[BaseTool]:
    def reading():
        """A read-only session for a user that cannot write; PermissionError (with the reasons) when it can."""
        conn = pg.connect(cfg)
        reasons = pg.write_reasons(conn)
        if reasons:
            conn.close()
            raise PermissionError("This login can write, so nothing is read with it: " + " ".join(reasons))
        return conn

    @tool
    def pg_check_access() -> str:
        """Whether this database login can only read. Answers JSON: {"ok": true} for a login that can only read,
        or {"ok": false, "reasons": [...], "fix_sql": "..."} for one that can write, which nothing here will read with."""
        with pg.connect(cfg) as conn:
            reasons = pg.write_reasons(conn)
        if reasons:
            return json.dumps({"ok": False, "database": cfg["database"], "reasons": reasons,
                               "fix_sql": pg.fix_sql(cfg["database"])})
        return json.dumps({"ok": True, "database": cfg["database"]})

    @tool
    def pg_list_tables() -> str:
        """The tables this login can read, one per line: TABLE, schema, table and the estimated rows, tab separated.
        Never more than 300; a last line says when it was cut."""
        with reading() as conn:
            found = pg.list_tables(conn)
        lines = [f"TABLE\t{s}\t{t}\t{n}" for s, t, n in found[:pg.MAX_TABLES]]
        if len(found) > pg.MAX_TABLES:
            lines.append(f"(listing capped at {pg.MAX_TABLES} tables; there are more)")
        return "\n".join(lines) or "empty: this login can read no table"

    @tool
    def pg_list_columns(table: str) -> str:
        """The columns of one table (schema.table) this login can read, one per line: COLUMN, name and type, tab separated."""
        schema, name = _name(table)
        with reading() as conn:
            return "\n".join(f"COLUMN\t{c}\t{t}" for c, t in pg.list_columns(conn, schema, name))

    @tool
    def pg_read_column(table: str, column: str) -> str:
        """Up to 100 non-empty values of one column (the newest and the oldest rows when the table has a one-column
        primary key; else the first rows), each cut to 300 characters, and who can read the column. Answers JSON:
        {"values": [...], "readers": [...], "sample": "newest and oldest" | "oldest rows only"}. Never a whole table."""
        schema, name = _name(table)
        with reading() as conn:
            values, sample = pg.read_sample(conn, schema, name, column)
            return json.dumps({"values": values, "readers": pg.readers(conn, schema, name, column), "sample": sample})

    return [pg_check_access, pg_list_tables, pg_list_columns, pg_read_column]
