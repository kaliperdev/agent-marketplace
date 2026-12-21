"""PostgreSQL, read only: what this agent asks the database.

A login that can write is never read with: `write_reasons` says why a user is not read-only (a superuser, one that
can insert, update, delete or truncate, create tables, schemas, users or databases, or that is in a write-everything
group), and every tool refuses such a user. The session is read-only as well, with a time limit per statement, so
nothing here can change a row.

Never a whole table: a column's first `SAMPLE_ROWS` non-empty values (each cut to `CELL_CHARS`), whatever the
table's size, and a column that is mostly empty is still read where it has a value.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

SSL_MODES = ("disable", "prefer", "require")
SYSTEM_SCHEMAS = ("pg_catalog", "information_schema")
SAMPLE_ROWS = 100
CELL_CHARS = 300
MAX_TABLES = 300
STATEMENT_TIMEOUT_MS = 5000
KEYS = ("PG_HOST", "PG_PORT", "PG_DATABASE", "PG_USER", "PG_PASSWORD", "PG_SSLMODE")

_HOST = re.compile(r"[A-Za-z0-9.:-]{1,253}")


def problem(env: Mapping[str, str]) -> str | None:
    """What /health says when the agent cannot work: names, never values."""
    absent = [key for key in ("PG_HOST", "PG_DATABASE", "PG_USER", "PG_PASSWORD") if not (env.get(key) or "").strip()]
    return f"{', '.join(absent)} {'is' if len(absent) == 1 else 'are'} not set" if absent else None


def settings(env: Mapping[str, str]) -> dict:
    """The connection details, cleaned; a ValueError says in words what is wrong with which one."""
    def text(key: str, label: str, longest: int, required: bool = True) -> str:
        value = env.get(key)
        value = "" if value is None else (str(value) if key == "PG_PASSWORD" else str(value).strip())
        if (required and not value) or len(value) > longest or "\x00" in value:
            raise ValueError(f"{key}: the {label} is missing or too long (at most {longest} characters).")
        return value

    host = text("PG_HOST", "host", 253)
    if not _HOST.fullmatch(host):
        raise ValueError("PG_HOST: the host has characters a host name cannot have: use letters, digits, dots and dashes.")
    port = (env.get("PG_PORT") or "").strip() or "5432"
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError("PG_PORT: the port must be a whole number from 1 to 65535.")
    sslmode = (env.get("PG_SSLMODE") or "").strip() or "prefer"
    if sslmode not in SSL_MODES:
        raise ValueError(f"PG_SSLMODE: SSL must be one of {', '.join(SSL_MODES)}.")
    return {"host": host, "port": int(port), "database": text("PG_DATABASE", "database name", 63),
            "user": text("PG_USER", "user name", 63), "password": text("PG_PASSWORD", "password", 200, required=False),
            "sslmode": sslmode}


def connect(cfg: dict) -> psycopg.Connection:
    """A read-only session with a short time limit per statement. The caller closes it (`with`)."""
    conn = psycopg.connect(make_conninfo(host=cfg["host"], port=cfg["port"], dbname=cfg["database"], user=cfg["user"],
                                         password=cfg["password"], sslmode=cfg["sslmode"], connect_timeout=8,
                                         application_name="rytangle-postgres-reader"))
    conn.read_only = True
    conn.execute(f"set statement_timeout = {STATEMENT_TIMEOUT_MS}")
    conn.commit()
    return conn


def _all(conn: psycopg.Connection, query: str, *args) -> list[tuple]:
    return conn.execute(query, args).fetchall()


# ── is the user read-only ──
def write_reasons(conn: psycopg.Connection) -> list[str]:
    """Why this user is not read-only, one sentence each; none when it is."""
    admin = _all(conn, "select rolsuper, rolcreaterole, rolcreatedb from pg_roles where rolname = current_user")[0]
    if admin[0]:
        return ["It is a superuser, which can do anything, including change or delete all the data."]
    reasons: list[str] = []
    if admin[1] or admin[2]:
        reasons.append("It can create " + " and ".join(
            w for w, on in (("other users", admin[1]), ("databases", admin[2])) if on) + ".")
    for role, words in (("pg_write_all_data", "It is in pg_write_all_data, so it can write to every table."),
                        ("rds_superuser", "It is in rds_superuser (Amazon's administrator group).")):
        member = _all(conn, "select case when exists (select 1 from pg_roles where rolname = %s) "
                            "then pg_has_role(current_user, %s, 'USAGE') else false end", role, role)[0][0]
        if member:
            reasons.append(words)
    writable = _all(conn, "select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                          "where c.relkind in ('r', 'p') and n.nspname <> all(%s) and n.nspname !~ '^pg_(toast|temp)' "
                          "and (has_table_privilege(c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE') "
                          "or has_any_column_privilege(c.oid, 'INSERT,UPDATE')) order by 1", list(SYSTEM_SCHEMAS))
    if writable:
        names = [row[0] for row in writable]
        more = f" and {len(names) - 3} more" if len(names) > 3 else ""
        reasons.append(f"It can insert, update or delete in {len(names)} table{'s' if len(names) != 1 else ''}, "
                       f"for example {', '.join(names[:3])}{more}.")
    schemas = _all(conn, "select nspname from pg_namespace where nspname <> all(%s) and nspname !~ '^pg_(toast|temp)' "
                         "and has_schema_privilege(oid, 'CREATE') order by 1", list(SYSTEM_SCHEMAS))
    if schemas:
        reasons.append("It can create tables in schema " + ", ".join(row[0] for row in schemas[:3]) + ".")
    if _all(conn, "select has_database_privilege(current_database(), 'CREATE')")[0][0]:
        reasons.append("It can create new schemas in this database.")
    return reasons


def fix_sql(database: str) -> str:
    quoted = '"' + database.replace('"', '""') + '"'
    return ("-- Run this as an administrator, then connect with this user instead.\n"
            "CREATE ROLE rytangle_reader LOGIN PASSWORD 'CHANGE-ME';\n"
            f"GRANT CONNECT ON DATABASE {quoted} TO rytangle_reader;\n"
            "GRANT USAGE ON SCHEMA public TO rytangle_reader;\n"
            "GRANT SELECT ON ALL TABLES IN SCHEMA public TO rytangle_reader;\n"
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO rytangle_reader;\n"
            "-- For another schema, repeat the USAGE and SELECT lines with its name.")


# ── what it can read ──
def list_tables(conn: psycopg.Connection) -> list[tuple[str, str, int]]:
    """The readable stored tables (tables, partitioned tables, materialised views): schema, table, estimated rows.
    One more than MAX_TABLES is asked for, so a caller can tell the list was cut."""
    return [(s, t, int(n)) for s, t, n in _all(
        conn, "select n.nspname, c.relname, greatest(c.reltuples, 0)::bigint from pg_class c "
              "join pg_namespace n on n.oid = c.relnamespace where c.relkind in ('r', 'p', 'm') "
              "and n.nspname <> all(%s) and n.nspname !~ '^pg_(toast|temp)' "
              "and (has_table_privilege(c.oid, 'SELECT') or has_any_column_privilege(c.oid, 'SELECT')) "
              "order by 1, 2 limit %s", list(SYSTEM_SCHEMAS), MAX_TABLES + 1)]


def list_columns(conn: psycopg.Connection, schema: str, table: str) -> list[tuple[str, str]]:
    """The columns of one table this user may read, with their types; a ValueError when none can be."""
    columns = [(c, t) for c, t in _all(
        conn, "select a.attname, format_type(a.atttypid, null) from pg_attribute a join pg_class c on c.oid = a.attrelid "
              "join pg_namespace n on n.oid = c.relnamespace where n.nspname = %s and c.relname = %s "
              "and c.relkind in ('r', 'p', 'm') and a.attnum > 0 and not a.attisdropped "
              "and has_column_privilege(c.oid, a.attnum, 'SELECT') order by a.attnum", schema, table)]
    if not columns:
        raise ValueError(f"There is no readable table {schema}.{table} here.")
    return columns


def primary_key(conn: psycopg.Connection, schema: str, table: str) -> str | None:
    """The table's primary key when it is one column this login can read; None otherwise."""
    rows = _all(conn, "select a.attname from pg_index i join pg_attribute a on a.attrelid = i.indrelid "
                      "and a.attnum = any(i.indkey) where i.indisprimary "
                      "and i.indrelid = format('%%I.%%I', %s::text, %s::text)::regclass", schema, table)
    if len(rows) != 1:
        return None
    key = rows[0][0]
    readable = _all(conn, "select has_column_privilege(format('%%I.%%I', %s::text, %s::text)::regclass, %s::text, "
                          "'SELECT')", schema, table, key)[0][0]
    return key if readable else None


def read_sample(conn: psycopg.Connection, schema: str, table: str, column: str) -> tuple[list[str], str]:
    """Up to SAMPLE_ROWS non-empty values of one column, each cut to CELL_CHARS, and which rows they are.

    With a one-column primary key the reader can see: half the newest rows by that key (read backwards on its index,
    so cheap) and the rest from the oldest, in key order, "newest and oldest". A scan that repeats exists to catch a
    new leak, and the oldest rows alone would never show one in a big table. Without such a key: the first rows the
    table gives, "oldest rows only", as before."""
    if column not in [name for name, _ in list_columns(conn, schema, table)]:
        raise ValueError(f"There is no readable column {column} in {schema}.{table}.")
    key = primary_key(conn, schema, table)
    if key is None:
        rows = conn.execute(sql.SQL("select left({c}::text, {n}) from {t} where {c} is not null limit {m}").format(
            c=sql.Identifier(column), n=sql.Literal(CELL_CHARS), t=sql.Identifier(schema, table),
            m=sql.Literal(SAMPLE_ROWS))).fetchall()
        return [row[0] for row in rows if row[0] != ""], "oldest rows only"
    pick = sql.SQL("select {k}, left({c}::text, {n}) from {t} where {c} is not null and {c}::text <> '' "
                   "order by {k} {way} limit {m}")
    parts = dict(k=sql.Identifier(key), c=sql.Identifier(column), n=sql.Literal(CELL_CHARS),
                 t=sql.Identifier(schema, table))
    newest = conn.execute(pick.format(**parts, way=sql.SQL("desc"), m=sql.Literal(SAMPLE_ROWS // 2))).fetchall()
    oldest = conn.execute(pick.format(**parts, way=sql.SQL("asc"), m=sql.Literal(SAMPLE_ROWS))).fetchall()
    rows = dict(newest)
    for k, value in oldest:
        if len(rows) >= SAMPLE_ROWS:
            break
        rows.setdefault(k, value)
    return [rows[k] for k in sorted(rows)], "newest and oldest"


def read_column(conn: psycopg.Connection, schema: str, table: str, column: str) -> list[str]:
    """The sampled non-empty values of one column (read_sample), each cut to CELL_CHARS."""
    return read_sample(conn, schema, table, column)[0]


def readers(conn: psycopg.Connection, schema: str, table: str, column: str) -> list[str]:
    """Who can read a column: PUBLIC when everyone can, then the roles that can (not superusers, which can read
    everything, nor the system's own)."""
    args = (schema, table, column)
    names = [r[0] for r in _all(
        conn, "select rolname from pg_roles where rolname !~ '^(pg_|rds)' and not rolsuper and has_column_privilege("
              "rolname, format('%%I.%%I', %s::text, %s::text)::regclass, %s::text, 'SELECT') order by rolname", *args)]
    everyone = _all(conn, "select has_column_privilege('public', format('%%I.%%I', %s::text, %s::text)::regclass, "
                          "%s::text, 'SELECT')", *args)[0][0]
    return (["PUBLIC"] if everyone else []) + names
