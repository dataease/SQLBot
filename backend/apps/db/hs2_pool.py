"""Keep broken HiveServer2 sessions out of the DBUtils pool."""

from contextlib import suppress
from functools import partial

from dbutils.pooled_db import PooledDB
from pyhive import hive
from TCLIService.ttypes import TExecuteStatementResp, TGetTablesReq, TStatusCode
from thrift.protocol.TProtocol import TProtocolException
from thrift.transport.TTransport import TTransportException

HS2_CONNECTION_ERRORS = (
    TTransportException,
    TProtocolException,
    UnicodeDecodeError,
    ConnectionError,
    TimeoutError,
    EOFError,
)


class PoolRecycle(Exception):
    """DBUtils uses this class for maxusage, never for an Impala SQL error."""


def read_pooled(get_pool, read, *, retry):
    """Allow one Impala read retry, including failures during checkout."""
    try:
        pool = get_pool()
        checkout = pool.connection()
    except HS2_CONNECTION_ERRORS:
        if not retry:
            raise
        with get_pool().connection() as conn:
            return read(conn)

    with checkout as conn:
        try:
            return read(conn)
        except HS2_CONNECTION_ERRORS:
            if not retry:
                raise
            if isinstance(pool, PooledDB):
                # Recover in place so concurrent callers still respect poolSize.
                conn.ping(reconnect=True)
                return read(conn)

    # A Kerberos session owns a disposable worker. Release it before retrying.
    with pool.connection() as conn:
        return read(conn)


class _HiveConnection:
    """Keep the native PyHive cursors and DBUtils failover for Hive and Spark."""

    def __init__(self, connection):
        self._connection = connection
        self._unavailable = False

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def cursor(self, *args, **kwargs):
        if self._unavailable:
            raise ConnectionError("HiveServer2 connection unavailable")
        return self._connection.cursor(*args, **kwargs)

    def ping(self, reconnect=False):
        try:
            with self._connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchall()
        except (TTransportException, OSError, EOFError) as exc:
            self._unavailable = True
            raise ConnectionError("HiveServer2 connection unavailable") from exc


def connect_hive(**kwargs):
    return _HiveConnection(hive.connect(**kwargs))


connect_hive.dbapi = hive


class _HS2Cursor:
    def __init__(self, connection, cursor):
        self._connection = connection
        self._cursor = cursor

    def __getattr__(self, name):
        # PyHive can read a Thrift response even on property access (description).
        attr = self._connection._call(getattr, self._cursor, name)
        return partial(self._connection._call, attr) if callable(attr) else attr

    def __iter__(self):
        return self

    def __next__(self):
        return self._connection._call(next, self._cursor)

    def __enter__(self):
        return _HS2Cursor(
            self._connection, self._connection._call(self._cursor.__enter__)
        )

    def __exit__(self, *exc):
        if not self._connection._unavailable:
            # Cleanup cannot change the result or mask a server-side SQL error.
            with suppress(*HS2_CONNECTION_ERRORS):
                return self._connection._call(self._cursor.__exit__, *exc)

    def close(self):
        if not self._connection._unavailable:
            self._connection._call(self._cursor.close)

    def table_comments(self, table_name):
        return self._connection.table_comments(table_name)


class HS2Connection:
    dbapi = hive

    def __init__(self, connection, database=None, *, open_session=None):
        self._connection = connection
        self._database = database or "default"
        self._unavailable = False
        self._open_session = open_session

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        with suppress(*HS2_CONNECTION_ERRORS):
            self.close()

    def _invalidate(self):
        if self._unavailable:
            return
        self._unavailable = True
        # PyHive.close() sends CloseSession. Avoid further RPCs on a broken
        # stream and preserve the original error, even if cleanup fails.
        with suppress(Exception):
            getattr(self._connection, "_transport", self._connection).close()

    def _call(self, operation, /, *args, **kwargs):
        if self._unavailable:
            raise ConnectionError("HiveServer2 connection unavailable")
        try:
            return operation(*args, **kwargs)
        except hive.OperationalError as exc:
            # ExecuteStatement takes a session handle. Other RPCs may instead
            # refer to a query handle, so do not infer a lost session from them.
            response = exc.args[0] if exc.args else None
            if (
                isinstance(response, TExecuteStatementResp)
                and response.status is not None
                and response.status.statusCode == TStatusCode.INVALID_HANDLE_STATUS
            ):
                self._invalidate()
                raise ConnectionError("HiveServer2 connection unavailable") from exc
            raise
        except (*HS2_CONNECTION_ERRORS, OSError):
            self._invalidate()
            raise

    def cursor(self, *args, **kwargs):
        return _HS2Cursor(self, self._call(self._connection.cursor, *args, **kwargs))

    def table_comments(self, table_name=None) -> dict[str, str]:
        """Read Impala REMARKS in one metadata operation on the current session."""
        request = TGetTablesReq(
            sessionHandle=self._connection.sessionHandle,
            schemaName=self._database,
            tableName=table_name or "%",
        )
        with self.cursor() as cursor:
            response = self._call(self._connection.client.GetTables, request)
            hive._check_status(response)
            # PyHive has no public GetTables API. Let its cursor fetch all pages,
            # decode nulls and close the operation just as for ExecuteStatement.
            cursor._cursor._operationHandle = response.operationHandle
            cursor._cursor._state = cursor._cursor._STATE_RUNNING
            columns = {
                col[0].upper(): i for i, col in enumerate(cursor.description or [])
            }
            required = ("TABLE_SCHEM", "TABLE_NAME", "REMARKS")
            if not all(key in columns for key in required):
                return {}
            schema, name, remarks = (columns[key] for key in required)
            # schemaName is a pattern, e.g. '_' can match a different schema.
            return {
                row[name].casefold(): row[remarks] or ""
                for row in cursor.fetchall()
                if row[name]
                and (row[schema] or "").casefold() == self._database.casefold()
                and (not table_name or row[name].casefold() == table_name.casefold())
            }

    def close(self):
        if not self._unavailable:
            self._call(self._connection.close)

    def ping(self, reconnect=False):
        # DBUtils checks out with reconnect=False. Only an explicit read retry
        # may replace the failed session while retaining the same pool slot.
        if reconnect and self._unavailable and self._open_session:
            self._connection = self._open_session()
            self._unavailable = False
            return
        try:
            with self.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchall()
            # CloseOperation is also an RPC. A failure there invalidates the probe.
            if self._unavailable:
                raise ConnectionError("HiveServer2 connection unavailable")
        except Exception as exc:
            # DBUtils treats ValueError (including UnicodeDecodeError) as an
            # unsupported ping. Never hand out the failed session if reconnect fails.
            self._invalidate()
            raise ConnectionError("HiveServer2 connection unavailable") from exc


def connect(**kwargs):
    def open_session():
        return hive.connect(**kwargs)

    return HS2Connection(
        open_session(), kwargs.get("database"), open_session=open_session
    )


# DBUtils needs the original DB-API error classes and thread-safety contract.
connect.dbapi = hive
OperationalError = hive.OperationalError
InterfaceError = hive.InterfaceError
InternalError = hive.InternalError
threadsafety = hive.threadsafety
