"""PostgreSQL sources: a whole table, or one SELECT query.

Two layers keep a source read-only, so a gap in one is covered by the other:

1. **Static check** (sqlglot): one statement, a query, with nothing that writes (``SELECT INTO``,
   a ``DELETE`` inside a CTE, ``FOR UPDATE``) and no functions that read server files, sleep,
   change settings or run SQL passed as text.
2. **The database itself**: the session defaults to read-only transactions, the query runs in a
   ``READ ONLY`` transaction, and a statement timeout stops long queries.

Use a database user that can only read, too: the connection form says so.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import re
import ssl
from typing import Any

import asyncpg
import pandas as pd
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from .base import ConnectorError, Limits, PostgresConfig, PostgresQuery
from .net import BlockedAddressError, is_public, parse_address, resolve

MAX_TABLES = 500
CONNECT_TIMEOUT = 15.0
_WRITES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
    exp.Into, exp.Copy, exp.Lock, exp.Set, exp.Grant, exp.TruncateTable, exp.Transaction, exp.Commit,
)  # fmt: skip
_DENIED_FUNCTION = re.compile(
    r"^(pg_read|pg_ls_|pg_stat_file|pg_file|lo_|dblink|pg_sleep|set_config|pg_terminate|pg_cancel|"
    r"pg_reload|pg_rotate|pg_switch|pg_promote|pg_create|pg_drop|pg_replication|pg_logical|"
    r"pg_advisory|pg_try_advisory|query_to_xml|cursor_to_xml|table_to_xml|schema_to_xml|database_to_xml)",
    re.IGNORECASE,
)
_PLAIN = (str, int, float, bool, dt.datetime, dt.date, dt.time, decimal.Decimal)


def check_query(sql: str) -> str:
    """The query, if it is a single read-only SELECT; otherwise :class:`ConnectorError` says why."""
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise ConnectorError("Write a SELECT query")
    try:
        statements = [s for s in sqlglot.parse(text, read="postgres") if s is not None]
    except ParseError as error:
        raise ConnectorError(f"Couldn't read the query: {str(error).splitlines()[0]}") from error
    if len(statements) != 1:
        raise ConnectorError("Write exactly one query (no semicolons between statements)")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise ConnectorError(f"Only SELECT queries can import data (this is {tree.key.upper()})")
    for node in tree.walk():
        if isinstance(node, _WRITES):
            raise ConnectorError(f"The query can't contain {node.key.upper()}: CortexBI only reads data")
    for function in tree.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if _DENIED_FUNCTION.search(name or ""):
            raise ConnectorError(f"The function {name} isn't allowed in imports")
    return text


def table_query(table: str) -> str:
    """``SELECT * FROM`` a table named ``schema.table`` or ``table``, with each part quoted."""
    parts = [p.strip().strip('"') for p in table.split(".")]
    if not 1 <= len(parts) <= 2 or any(not p or len(p) > 63 or "\x00" in p for p in parts):
        raise ConnectorError("Name the table as schema.table or just table")
    quoted = ".".join('"' + p.replace('"', '""') + '"' for p in parts)  # identifiers, quoted and escaped
    return "SELECT * FROM " + quoted  # noqa: S608


def _explain(error: BaseException, config: PostgresConfig, limits: Limits) -> ConnectorError:  # noqa: PLR0911
    where = f"{config.host}:{config.port}"
    if isinstance(error, ConnectorError):
        return error
    if isinstance(error, (asyncpg.InvalidPasswordError, asyncpg.InvalidAuthorizationSpecificationError)):
        return ConnectorError(f"The database rejected the user name or password for {config.user}.")
    if isinstance(error, asyncpg.InvalidCatalogNameError):
        return ConnectorError(f"There's no database called {config.database} on {where}.")
    if isinstance(error, asyncpg.UndefinedTableError):
        return ConnectorError(f"That table doesn't exist ({error.message}).")
    if isinstance(error, asyncpg.QueryCanceledError):
        return ConnectorError(
            f"The query took longer than {limits.timeout_seconds:g} seconds and was stopped."
        )
    if isinstance(error, asyncpg.ReadOnlySQLTransactionError):
        return ConnectorError("The query tried to change data. CortexBI only reads.")
    if isinstance(error, asyncpg.InsufficientPrivilegeError):
        return ConnectorError(f"The user {config.user} isn't allowed to read that ({error.message}).")
    if isinstance(error, asyncpg.PostgresError):
        return ConnectorError(f"The database returned an error: {error.message}")
    if isinstance(error, ssl.SSLError):
        return ConnectorError("Couldn't set up an encrypted connection. Try another SSL setting.")
    if isinstance(error, (OSError, asyncio.TimeoutError, asyncpg.InterfaceError)):
        return ConnectorError(
            f"Couldn't reach {where}. Check the host and port, and that the database accepts "
            "outside connections."
        )
    return ConnectorError(f"Couldn't read from PostgreSQL: {error}")


def _check_peer(connection: asyncpg.Connection, host: str) -> None:
    """The driver resolved ``host`` itself: make sure it really connected to a public address."""
    transport = getattr(connection, "_transport", None)
    peer = transport.get_extra_info("peername") if transport is not None else None
    address = parse_address(str(peer[0])) if peer else None
    if address is not None and not is_public(address):
        raise BlockedAddressError(
            f"{host} points to a private or local network address. CortexBI only connects to public hosts."
        )


async def _connect(
    config: PostgresConfig, password: str | None, limits: Limits, *, allow_private: bool
) -> asyncpg.Connection:
    await resolve(config.host, config.port, allow_private=allow_private)
    try:
        connection = await asyncpg.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=password or None,
            database=config.database,
            ssl=config.ssl,
            timeout=min(limits.timeout_seconds, CONNECT_TIMEOUT),
            # The server's statement_timeout should fire first: it explains itself; a client timeout doesn't.
            command_timeout=limits.timeout_seconds + 5,
            server_settings={
                "application_name": "cortexbi",
                "default_transaction_read_only": "on",
                "statement_timeout": str(int(limits.timeout_seconds * 1000)),
            },
        )
    except Exception as error:
        raise _explain(error, config, limits) from error
    if not allow_private:
        try:
            _check_peer(connection, config.host)
        except BlockedAddressError:
            await connection.close()
            raise
    return connection


def _unique(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        out.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    return out


def _frame(columns: list[str], rows: list[tuple[Any, ...]]) -> pd.DataFrame:
    frame = pd.DataFrame.from_records(rows, columns=columns)
    for name in frame.columns:
        values = frame[name].dropna()
        if values.empty:
            continue
        if values.map(lambda v: isinstance(v, decimal.Decimal)).all():
            frame[name] = pd.to_numeric(frame[name], errors="coerce")
        elif not values.map(lambda v: isinstance(v, _PLAIN)).all():  # UUIDs, arrays, JSON, intervals...
            frame[name] = frame[name].map(lambda v: None if v is None else str(v))
    return frame


async def fetch(
    config: PostgresConfig, password: str | None, query: PostgresQuery, limits: Limits, *, allow_private: bool
) -> pd.DataFrame:
    sql = check_query(query.sql) if query.sql else table_query(query.table or "")
    connection = await _connect(config, password, limits, allow_private=allow_private)
    try:
        async with connection.transaction(readonly=True):
            statement = await connection.prepare(sql)
            columns = _unique([attribute.name for attribute in statement.get_attributes()])
            rows: list[tuple[Any, ...]] = []
            async for record in statement.cursor(prefetch=2000):
                rows.append(tuple(record))
                if len(rows) >= limits.max_rows:
                    break
    except TimeoutError as error:  # connected already, so this is the query running too long
        raise _explain(asyncpg.QueryCanceledError(), config, limits) from error
    except Exception as error:
        raise _explain(error, config, limits) from error
    finally:
        await connection.close()
    return _frame(columns, rows)


async def check_connection(
    config: PostgresConfig, password: str | None, limits: Limits, *, allow_private: bool
) -> str:
    connection = await _connect(config, password, limits, allow_private=allow_private)
    try:
        version = await connection.fetchval("SHOW server_version")
        tables = await connection.fetchval(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
        )
    except Exception as error:
        raise _explain(error, config, limits) from error
    finally:
        await connection.close()
    version_number = str(version).split()[0]
    visible = "1 table or view" if tables == 1 else f"{tables} tables or views"
    return f"Connected to PostgreSQL {version_number}. {config.user} can see {visible}."


async def list_tables(
    config: PostgresConfig, password: str | None, limits: Limits, *, allow_private: bool
) -> list[str]:
    connection = await _connect(config, password, limits, allow_private=allow_private)
    try:
        rows = await connection.fetch(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') "
            "ORDER BY table_schema = 'public' DESC, table_schema, table_name LIMIT $1",
            MAX_TABLES,
        )
    except Exception as error:
        raise _explain(error, config, limits) from error
    finally:
        await connection.close()
    return [
        r["table_name"] if r["table_schema"] == "public" else f"{r['table_schema']}.{r['table_name']}"
        for r in rows
    ]
