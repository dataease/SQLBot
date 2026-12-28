"""Checkout probes for DB-API drivers without a native ping method."""


class CheckedConnection:
    def __init__(self, connection, driver, probe_sql):
        self._connection = connection
        self._driver = driver
        self._probe_sql = probe_sql
        self._unavailable = False

    def __getattr__(self, name):
        if name in {
            "OperationalError",
            "InterfaceError",
            "InternalError",
            "threadsafety",
        }:
            return getattr(self._driver, name)
        return getattr(self._connection, name)

    def cursor(self, *args, **kwargs):
        if self._unavailable:
            raise ConnectionError("Database connection unavailable")
        return self._connection.cursor(*args, **kwargs)

    def ping(self, reconnect=False):
        cursor = None
        try:
            cursor = self._connection.cursor()
            cursor.execute(self._probe_sql)
            cursor.fetchone()
            # These drivers may implicitly start a transaction for SELECT.
            self._connection.rollback()
        except Exception as exc:
            self._unavailable = True
            raise ConnectionError("Database connection unavailable") from exc
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass


class CheckedDriver:
    def __init__(self, driver, probe_sql="SELECT 1", *, connect=None):
        self._connect = connect or driver.connect
        self._driver = driver
        self._probe_sql = probe_sql

    def __getattr__(self, name):
        return getattr(self._driver, name)

    def connect(self, *args, **kwargs):
        return CheckedConnection(
            self._connect(*args, **kwargs), self._driver, self._probe_sql
        )
