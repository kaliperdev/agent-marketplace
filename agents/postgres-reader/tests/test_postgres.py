"""The PostgreSQL reader against a throwaway Postgres (PG_TEST_ADMIN, port 55450 in the platform's whole check).

It makes one database `pgreader_agent_test` and a few roles named pgr_*, and drops both afterwards. It never touches
port 55432, the laptop's live database."""

from __future__ import annotations

import json
import os
import urllib.parse

import psycopg
import pytest

from postgres_reader_agent import pg, server, tools

ADMIN = os.environ.get("PG_TEST_ADMIN", "postgresql://proto:proto@localhost:55450")
DB = "pgreader_agent_test"
ROLES = {"pgr_reader": "rd-pass-1", "pgr_analyst": "an-pass-1", "pgr_writer": "wr-pass-1",
         "pgr_creator": "cr-pass-1", "pgr_allwrite": "aw-pass-1"}


def admin_url(database: str) -> str:
    url = f"{ADMIN.rstrip('/')}/{database}"
    if urllib.parse.urlsplit(url).port == 55432:
        raise RuntimeError("refusing to run against the live database (port 55432)")
    return url


def env(role: str = "pgr_reader", **over) -> dict:
    split = urllib.parse.urlsplit(ADMIN)
    values = {"PG_HOST": split.hostname or "localhost", "PG_PORT": str(split.port or 5432), "PG_DATABASE": DB,
              "PG_USER": role, "PG_PASSWORD": ROLES.get(role, ""), "PG_SSLMODE": "prefer"}
    return {**values, **over}


@pytest.fixture(scope="module")
def demo_db():
    try:
        root = psycopg.connect(admin_url("postgres"), autocommit=True, connect_timeout=3)
    except Exception as err:  # the throwaway Postgres is not running
        pytest.skip(f"the throwaway Postgres is not reachable ({err})")
    root.execute(f"drop database if exists {DB} with (force)")
    for role in ROLES:
        root.execute(f"drop role if exists {role}")
    for role, password in ROLES.items():
        root.execute(f"create role {role} login password '{password}'")
    root.execute(f"create database {DB}")
    with psycopg.connect(admin_url(DB), autocommit=True) as conn:
        conn.execute("""
            create table customers (id serial primary key, full_name text, phone text, email text, notes text);
            insert into customers (full_name, phone, email) values
              ('Asha Rao', '9876543210', 'asha@example.com'), ('Vikram Shah', '9876543211', 'vik@example.com'),
              ('Meera Iyer', '9876543212', 'meera@example.com');
            create table orders (id bigint, order_no bigint, mobile bigint);
            insert into orders values (1, 9876500001, 9876543210);
            create table sparse (id int, note text);
            insert into sparse select g, case when g = 250 then 'call 9876543299 now' end from generate_series(1, 300) g;
            create table staff (id int, mobile_hash text);
            insert into staff values (1, 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
            create table secret_table (id int, ssn text);
            grant select on staff to public;
        """)
        for role in ("pgr_reader", "pgr_writer", "pgr_creator", "pgr_allwrite"):
            conn.execute(f"grant select on customers, orders, sparse, staff to {role}")
        conn.execute("grant select on customers to pgr_analyst")
        conn.execute("grant insert on customers to pgr_writer")
        conn.execute("grant create on schema public to pgr_creator")
        conn.execute("grant pg_write_all_data to pgr_allwrite")
    yield
    root.execute(f"drop database if exists {DB} with (force)")
    for role in ROLES:
        root.execute(f"drop role if exists {role}")
    root.close()


# ── the settings ──
def test_good_settings_are_cleaned():
    got = pg.settings({"PG_HOST": " db.example.com ", "PG_PORT": "5432", "PG_DATABASE": "app", "PG_USER": "ro",
                       "PG_PASSWORD": "p", "PG_SSLMODE": ""})
    assert got == {"host": "db.example.com", "port": 5432, "database": "app", "user": "ro", "password": "p",
                   "sslmode": "prefer"}


@pytest.mark.parametrize("over", [
    {"PG_HOST": "db.example.com; drop"}, {"PG_HOST": ""}, {"PG_PORT": "0"}, {"PG_PORT": "70000"}, {"PG_PORT": "abc"},
    {"PG_DATABASE": ""}, {"PG_USER": ""}, {"PG_SSLMODE": "verify-full"}, {"PG_PASSWORD": "x" * 300},
    {"PG_DATABASE": "a" * 64},
])
def test_bad_settings_are_refused_in_words(over):
    with pytest.raises(ValueError):
        pg.settings(env(**over))


def test_the_fix_names_the_database_and_never_a_real_password():
    sql = pg.fix_sql("app")
    assert '"app"' in sql and "CHANGE-ME" in sql and "GRANT SELECT ON ALL TABLES" in sql


# ── is the user read-only ──
def test_a_read_only_user_is_let_in_and_the_session_cannot_write(demo_db):
    with pg.connect(pg.settings(env())) as conn:
        assert pg.write_reasons(conn) == []
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("create temp table t (i int)")


@pytest.mark.parametrize("role, words", [
    ("pgr_writer", "insert, update or delete"), ("pgr_creator", "create tables"), ("pgr_allwrite", "write to every table"),
])
def test_each_way_to_write_is_named(demo_db, role, words):
    with pg.connect(pg.settings(env(role))) as conn:
        assert any(words in r for r in pg.write_reasons(conn))


def test_a_superuser_is_named_as_one(demo_db):
    split = urllib.parse.urlsplit(ADMIN)
    with pg.connect(pg.settings(env(split.username, PG_PASSWORD=split.password or ""))) as conn:
        assert any("superuser" in r for r in pg.write_reasons(conn))


# ── what it can read ──
def test_the_listing_has_the_readable_tables_only(demo_db):
    with pg.connect(pg.settings(env("pgr_analyst"))) as conn:
        # customers by its own grant, staff because everyone may read it (PUBLIC)
        assert [(s, t) for s, t, _ in pg.list_tables(conn)] == [("public", "customers"), ("public", "staff")]
    with pg.connect(pg.settings(env())) as conn:
        names = {t for _, t, _ in pg.list_tables(conn)}
        assert names == {"customers", "orders", "sparse", "staff"}   # secret_table is not granted


def test_the_columns_of_a_table_come_with_their_types(demo_db):
    with pg.connect(pg.settings(env())) as conn:
        assert ("phone", "text") in pg.list_columns(conn, "public", "customers")
        assert ("mobile", "bigint") in pg.list_columns(conn, "public", "orders")
        with pytest.raises(ValueError):
            pg.list_columns(conn, "public", "secret_table")


def test_a_column_gives_its_first_non_empty_values_even_when_it_is_mostly_empty(demo_db):
    with pg.connect(pg.settings(env())) as conn:
        assert pg.read_column(conn, "public", "customers", "phone") == ["9876543210", "9876543211", "9876543212"]
        assert pg.read_column(conn, "public", "sparse", "note") == ["call 9876543299 now"]
        with pytest.raises(ValueError):
            pg.read_column(conn, "public", "customers", "no_such_column")
        with pytest.raises(ValueError):
            pg.read_column(conn, "public", "secret_table", "ssn")


def test_a_long_value_is_cut(demo_db):
    with pg.connect(pg.settings(env())) as conn:
        conn.rollback()
    with psycopg.connect(admin_url(DB), autocommit=True) as root:
        root.execute("create table if not exists longtext (v text); insert into longtext values (repeat('x', 1000)); "
                     "grant select on longtext to pgr_reader")
    with pg.connect(pg.settings(env())) as conn:
        assert len(pg.read_column(conn, "public", "longtext", "v")[0]) == pg.CELL_CHARS


def test_who_can_read_a_column_lists_roles_and_public_but_not_superusers(demo_db):
    with pg.connect(pg.settings(env())) as conn:
        phone = pg.readers(conn, "public", "customers", "phone")
        assert {"pgr_reader", "pgr_analyst", "pgr_writer", "pgr_creator"} <= set(phone) and "PUBLIC" not in phone
        assert urllib.parse.urlsplit(ADMIN).username not in phone
        assert "PUBLIC" in pg.readers(conn, "public", "staff", "mobile_hash")
        assert "pgr_analyst" not in pg.readers(conn, "public", "orders", "mobile")


# ── the tools ──
def make(role="pgr_reader", **over):
    built, problem = server.build_tools(env(role, **over))
    assert problem is None
    return {t.name: t for t in built}


def test_the_tools_are_named_and_all_of_them_only_read(demo_db):
    assert set(make()) == {"pg_check_access", "pg_list_tables", "pg_list_columns", "pg_read_column"}


def test_check_access_says_ok_for_a_read_only_user(demo_db):
    assert json.loads(make()["pg_check_access"].invoke({})) == {"ok": True, "database": DB}


def test_check_access_refuses_a_user_that_can_write_with_the_reasons_and_the_fix(demo_db):
    said = json.loads(make("pgr_writer")["pg_check_access"].invoke({}))
    assert said["ok"] is False and said["reasons"] and "GRANT SELECT" in said["fix_sql"]


def test_the_listing_tools_give_tab_separated_lines(demo_db):
    tables = make()["pg_list_tables"].invoke({}).splitlines()
    assert any(l.startswith("TABLE\tpublic\tcustomers\t") for l in tables)
    columns = make()["pg_list_columns"].invoke({"table": "public.customers"}).splitlines()
    assert "COLUMN\tphone\ttext" in columns


def test_read_column_returns_values_and_readers_as_json(demo_db):
    said = json.loads(make()["pg_read_column"].invoke({"table": "public.customers", "column": "phone"}))
    assert said["values"] == ["9876543210", "9876543211", "9876543212"] and "pgr_analyst" in said["readers"]


def test_a_tool_refuses_a_user_that_can_write_even_if_asked_to_read(demo_db):
    with pytest.raises(Exception, match="can write"):
        make("pgr_writer")["pg_read_column"].invoke({"table": "public.customers", "column": "phone"})
    with pytest.raises(Exception, match="can write"):
        make("pgr_writer")["pg_list_tables"].invoke({})


def test_a_table_name_must_be_schema_dot_table(demo_db):
    with pytest.raises(Exception, match="schema.table"):
        make()["pg_list_columns"].invoke({"table": "customers"})


# ── the login check ──
def test_the_check_takes_a_read_only_login(demo_db):
    got = server.check_login(env())
    assert got["state"] == "ok" and "only read" in got["detail"]


def test_the_check_refuses_a_login_that_can_write_and_says_why(demo_db):
    got = server.check_login(env("pgr_writer"))
    assert got["state"] == "refused" and "can write" in got["detail"] and "insert, update or delete" in got["detail"]


def test_the_check_refuses_a_wrong_password_without_quoting_it(demo_db):
    got = server.check_login(env(PG_PASSWORD="not-the-password"))
    assert got["state"] == "refused" and "not-the-password" not in json.dumps(got)


def test_the_check_calls_an_unreachable_server_unreachable_not_refused(demo_db):
    got = server.check_login(env(PG_HOST="127.0.0.1", PG_PORT="1", PG_PASSWORD="secret-xyz"))
    assert got["state"] == "unreachable" and "secret-xyz" not in json.dumps(got)


def test_the_check_refuses_values_that_cannot_work():
    assert server.check_login(env(PG_PORT="abc"))["state"] == "refused"


def test_missing_settings_say_which_are_missing_and_no_tools_are_built():
    built, problem = server.build_tools({"PG_HOST": "db"})
    assert built == [] and "PG_DATABASE" in problem and "PG_USER" in problem


# ── the sample takes the newest rows too, so a scan that repeats sees a new leak (scheduled scans) ──
def test_read_column_takes_newest_and_oldest(demo_db):
    with psycopg.connect(admin_url(DB), autocommit=True) as root:
        root.execute("drop table if exists recent; create table recent (id serial primary key, contact text); "
                     "insert into recent (contact) select case when g > 290 then '98765432' || lpad(g::text, 2, '0') "
                     "else 'no number here' end from generate_series(1, 300) g; grant select on recent to pgr_reader")
    with pg.connect(pg.settings(env())) as conn:
        values, sample = pg.read_sample(conn, "public", "recent", "contact")
    assert sample == "newest and oldest" and len(values) == pg.SAMPLE_ROWS
    assert sum(1 for v in values if v.startswith("98765432")) == 10      # the newest ten rows hold the numbers
    assert values[0] == "no number here"                                  # oldest first, newest last


def test_read_column_without_pk_says_oldest_only(demo_db):
    with pg.connect(pg.settings(env())) as conn:
        values, sample = pg.read_sample(conn, "public", "orders", "mobile")
    assert sample == "oldest rows only" and values == ["9876543210"]


def test_a_key_the_reader_cannot_see_falls_back_to_oldest(demo_db):
    with psycopg.connect(admin_url(DB), autocommit=True) as root:
        root.execute("drop table if exists keyhidden; create table keyhidden (id int primary key, phone text); "
                     "insert into keyhidden values (1, '9876543210'); grant select (phone) on keyhidden to pgr_reader")
    with pg.connect(pg.settings(env())) as conn:
        assert pg.read_sample(conn, "public", "keyhidden", "phone") == (["9876543210"], "oldest rows only")


def test_identifiers_are_quoted(demo_db):
    with psycopg.connect(admin_url(DB), autocommit=True) as root:
        root.execute('drop table if exists "Odd Name"; create table "Odd Name" ("Key Col" int primary key, "Phone No" text); '
                     "insert into \"Odd Name\" values (1, '9876543210'), (2, '9876543211'); "
                     'grant select on "Odd Name" to pgr_reader')
    with pg.connect(pg.settings(env())) as conn:
        assert pg.read_sample(conn, "public", "Odd Name", "Phone No") == (["9876543210", "9876543211"], "newest and oldest")


def test_read_column_tool_says_which_sample(demo_db):
    said = json.loads(make()["pg_read_column"].invoke({"table": "public.customers", "column": "phone"}))
    assert said["sample"] == "newest and oldest"
