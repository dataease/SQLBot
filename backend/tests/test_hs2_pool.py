"""Exercise checkout recovery with real DBUtils and a controlled DB-API transport."""

from unittest.mock import MagicMock

import pytest
from dbutils.pooled_db import PooledDB
from pyhive import hive
from thrift.transport.TTransport import TTransportException

from apps.db.hs2_pool import HS2Connection


def test_checkout_replaces_dead_connection():
    connections = []

    def connect():
        raw = MagicMock(spec=hive.Connection)
        raw.cursor.return_value.__enter__.return_value = raw.cursor.return_value
        connections.append(raw)
        return HS2Connection(raw)

    connect.dbapi = hive
    pool = PooledDB(connect, mincached=1, maxcached=1, ping=1)
    connections[0].cursor.return_value.execute.side_effect = TTransportException()
    try:
        for _ in range(12):
            with pool.connection() as connection:
                connection.cursor().execute("SELECT business_column FROM example")
        assert len(connections) == 2
        connections[0].close.assert_called()
    finally:
        pool.close()


@pytest.mark.parametrize("error", [TTransportException(), BrokenPipeError(), EOFError()])
def test_probe_reports_connection_error(error):
    raw = MagicMock(spec=hive.Connection)
    raw.cursor.return_value.__enter__.return_value.execute.side_effect = error
    with pytest.raises(ConnectionError, match="HiveServer2 connection unavailable"):
        HS2Connection(raw).ping()


def test_probe_does_not_replay_business_sql():
    raw = MagicMock(spec=hive.Connection)
    HS2Connection(raw).ping()
    raw.cursor.return_value.__enter__.return_value.execute.assert_called_once_with("SELECT 1")


def test_unreachable_server_fails_without_business_execution():
    raw = MagicMock(spec=hive.Connection)
    raw.cursor.return_value.__enter__.return_value.execute.side_effect = TTransportException()
    calls = []

    def connect():
        calls.append(1)
        if len(calls) > 1:
            raise ConnectionError("offline")
        return HS2Connection(raw)

    connect.dbapi = hive
    pool = PooledDB(connect, mincached=1, ping=1)
    try:
        with pytest.raises(ConnectionError, match="HiveServer2 connection unavailable"):
            with pool.connection() as connection:
                connection.cursor().execute("SELECT business_column FROM example")
        assert len(calls) == 2
    finally:
        pool.close()
