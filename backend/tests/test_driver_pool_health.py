"""Real DBUtils checkout lifecycle with controlled DB-API connections."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from dbutils.pooled_db import PooledDB

from apps.db.driver_pool import CheckedDriver


class DriverError(Exception):
    pass


@pytest.mark.parametrize("probe", ["SELECT 1", "SELECT 1 FROM DUAL"])
def test_dead_checkout_recovers_without_replaying_business_sql(probe):
    connections = []

    def connect():
        raw = MagicMock()
        connections.append(raw)
        return raw

    driver = SimpleNamespace(
        connect=connect,
        threadsafety=1,
        OperationalError=DriverError,
        InterfaceError=DriverError,
        InternalError=DriverError,
    )
    pool = PooledDB(CheckedDriver(driver, probe), mincached=1, ping=1)
    connections[0].cursor.return_value.execute.side_effect = OSError("closed")
    try:
        for _ in range(12):
            with pool.connection() as conn:
                conn.cursor().execute("SELECT business FROM example")
        assert len(connections) == 2
        connections[0].close.assert_called()
        connections[1].rollback.assert_called()
        assert connections[1].cursor.return_value.execute.call_args_list[0].args == (
            "SELECT business FROM example",
        )
    finally:
        pool.close()


def test_unavailable_replacement_is_bounded():
    raw = MagicMock()
    raw.cursor.return_value.execute.side_effect = OSError("closed")
    connect = MagicMock(side_effect=[raw, ConnectionError("offline")])
    driver = SimpleNamespace(
        connect=connect,
        threadsafety=1,
        OperationalError=DriverError,
        InterfaceError=DriverError,
        InternalError=DriverError,
    )
    pool = PooledDB(CheckedDriver(driver), mincached=1, ping=1)
    try:
        with pytest.raises(ConnectionError, match="Database connection unavailable"):
            with pool.connection() as conn:
                conn.cursor()
        assert connect.call_count == 2
    finally:
        pool.close()


def test_business_error_is_not_replayed():
    raw = MagicMock()
    connect = MagicMock(return_value=raw)
    driver = SimpleNamespace(
        connect=connect,
        threadsafety=1,
        OperationalError=DriverError,
        InterfaceError=DriverError,
        InternalError=DriverError,
    )
    pool = PooledDB(CheckedDriver(driver), mincached=1, ping=1)
    try:
        with pool.connection() as conn:
            cursor = conn.cursor()
            raw.cursor.return_value.execute.side_effect = ValueError("invalid SQL")
            with pytest.raises(ValueError, match="invalid SQL"):
                cursor.execute("invalid SQL")
        assert connect.call_count == 1
    finally:
        pool.close()
