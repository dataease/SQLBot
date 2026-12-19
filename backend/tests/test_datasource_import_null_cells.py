"""Offline regression for empty cells in /datasource/importToDb.

The engine and cursor are test doubles; the COPY statement and the data stream
passed to ``copy_expert`` are the ones the endpoint builds.
"""

import asyncio
from unittest.mock import Mock

import sqlbot_xpack  # noqa: F401  # Initialize the published wheel before API imports.

from apps.datasource.api import datasource
from apps.datasource.models.datasource import ImportRequest


class FakeIdentifier:
    def __init__(self, name):
        self.name = name


class FakeSQL:
    def __init__(self, template):
        self.template = template

    def format(self, identifier):
        text = self.template.format(f'"{identifier.name}"')
        return Mock(as_string=Mock(return_value=text))


def test_empty_cells_are_copied_with_the_declared_null_marker(monkeypatch, tmp_path):
    (tmp_path / "orders.csv").write_text("name,amount\nfirst,1.5\n,\n")
    engine = Mock()
    cursor = engine.raw_connection.return_value.cursor.return_value
    copied = {}
    cursor.copy_expert.side_effect = lambda sql, file: copied.update(
        sql=sql, data=file.getvalue()
    )
    monkeypatch.setattr(datasource, "path", str(tmp_path))
    monkeypatch.setattr(datasource, "get_engine_conn", lambda: engine)
    monkeypatch.setattr(datasource.pd.DataFrame, "to_sql", Mock())
    # psycopg2 can only quote identifiers against a live connection.
    monkeypatch.setattr(datasource, "sql", Mock(SQL=FakeSQL, Identifier=FakeIdentifier))
    request = ImportRequest(
        filePath="orders.csv",
        sheets=[
            {
                "sheetName": "Sheet1",
                "fields": [
                    {"fieldName": "name", "fieldType": "string"},
                    {"fieldName": "amount", "fieldType": "float"},
                ],
            }
        ],
    )

    asyncio.run(
        datasource.import_to_db.__wrapped__(
            session=Mock(), trans=lambda key: key, import_req=request
        )
    )

    assert copied["data"] == "first\t1.5\n\\N\t\\N\n"
    # In CSV format COPY reads only an unquoted empty field as NULL by default.
    assert "NULL '\\N'" in copied["sql"]
