"""PyHive connection adapter for DBUtils checkout health checks."""

from pyhive import hive
from thrift.transport.TTransport import TTransportException


class HS2Connection:
    dbapi = hive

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
        # Check before handing the connection to business SQL. Never replay SQL
        # whose execution status may be unknown after a transport failure.
        try:
            with self._connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchall()
        except (TTransportException, OSError, EOFError) as exc:
            self._unavailable = True
            raise ConnectionError("HiveServer2 connection unavailable") from exc


def connect(**kwargs):
    return HS2Connection(hive.connect(**kwargs))


# DBUtils needs the original DB-API error classes and thread-safety contract.
connect.dbapi = hive
OperationalError = hive.OperationalError
InterfaceError = hive.InterfaceError
InternalError = hive.InternalError
threadsafety = hive.threadsafety
