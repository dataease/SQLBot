"""Server-authenticated ownership of materialized Excel tables."""

import json
import re

from apps.datasource.utils.utils import (
    DatasourceConfigurationError,
    aes_decrypt,
    aes_encrypt,
)


def issue_excel_receipt(table_name, user_id, workspace_id):
    return aes_encrypt(
        json.dumps(
            {
                "purpose": "excel-import",
                "table": table_name,
                "user": user_id,
                "workspace": workspace_id,
            }
        )
    ).decode("ascii")


def excel_table_names(ds):
    configuration = json.loads(aes_decrypt(ds.configuration))
    sheets = configuration.get("sheets")
    if not isinstance(sheets, list) or not sheets:
        raise DatasourceConfigurationError("Excel data must be imported again")
    names = set()
    for sheet in sheets:
        if not isinstance(sheet, dict):
            raise DatasourceConfigurationError("Invalid Excel import")
        name = sheet.get("tableName")
        if not isinstance(name, str) or not re.fullmatch(
            r"excel_[\u4e00-\u9fa5a-zA-Z0-9]*_[0-9a-f]{10}", name
        ):
            raise DatasourceConfigurationError("Invalid Excel table name")
        receipt = json.loads(aes_decrypt(sheet.get("importReceipt", "")))
        if receipt != {
            "purpose": "excel-import",
            "table": name,
            "user": ds.create_by,
            "workspace": ds.oid,
        }:
            raise DatasourceConfigurationError("Invalid Excel import ownership")
        if name in names:
            raise DatasourceConfigurationError("Duplicate Excel table")
        names.add(name)
    return names


def validate_excel_sql(ds, sql):
    """Enforce table scope even when the optional chat table check is disabled."""
    import sqlglot
    from sqlglot import expressions as exp
    from sqlglot.optimizer.scope import traverse_scope

    allowed = excel_table_names(ds)
    statements = sqlglot.parse(sql, dialect="postgres")
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise DatasourceConfigurationError("Invalid Excel query")
    found = False
    for scope in traverse_scope(statements[0]):
        for _, source in scope.selected_sources.values():
            if isinstance(source, exp.Table):
                found = True
                if (
                    source.name not in allowed
                    or source.catalog
                    or source.db not in ("", "public")
                ):
                    raise DatasourceConfigurationError("Invalid Excel query table")
                if not isinstance(source.this, exp.Identifier):
                    raise DatasourceConfigurationError("Invalid Excel query source")
    if not found:
        raise DatasourceConfigurationError("Excel query requires an imported table")
    # Anonymous PostgreSQL functions may access tables outside the query tree.
    if any(statements[0].find_all(exp.Anonymous)):
        raise DatasourceConfigurationError("Unsupported Excel query function")
