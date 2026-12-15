"""Authorize chart references before storing or refreshing dashboard views."""

import re

import orjson
import sqlparse
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import load_only
from sqlmodel import Session

from apps.chat.curd.chat import query_chart_data
from apps.chat.models.chat_model import Chat, ChatRecord
from apps.chat.task.llm import extract_tables_from_sql
from apps.datasource.models.datasource import CoreDatasource, CoreTable
from apps.system.schemas.system_schema import UserInfoDTO
from common.core.config import settings
from common.core.deps import Trans


class InvalidChartSource(Exception):
    pass


def _parse_views(raw: str | None) -> dict:
    try:
        views = orjson.loads(raw or "{}")
    except orjson.JSONDecodeError:
        raise InvalidChartSource from None
    if not isinstance(views, dict) or any(
        not isinstance(v, dict) for v in views.values()
    ):
        raise InvalidChartSource
    return views


def _record_id(source: str) -> int:
    if not isinstance(source, str) or not re.fullmatch(
        r"[1-9][0-9]{0,18}_[1-9][0-9]{0,18}", source
    ):
        raise InvalidChartSource
    record_id = int(source.split("_")[1])
    if record_id > 2**63 - 1:
        raise InvalidChartSource
    return record_id


def _sources(user: UserInfoDTO):
    # The authenticated workspace is authoritative even for administrators.
    # Never resolve a host-provided assistant datasource ID as a local connection.
    return (
        select(
            ChatRecord.id,
            ChatRecord.chat_id,
            ChatRecord.sql,
            ChatRecord.predict_record_id,
            CoreDatasource,
        )
        .select_from(ChatRecord)
        .join(Chat, Chat.id == ChatRecord.chat_id)
        .outerjoin(
            CoreDatasource,
            and_(
                CoreDatasource.id == ChatRecord.datasource,
                CoreDatasource.oid == user.oid,
            ),
        )
        .where(
            Chat.oid.is_not(None),
            Chat.oid == user.oid,
            Chat.create_by == user.id,
            Chat.origin.in_((0, 1)),
            Chat.datasource == ChatRecord.datasource,
            ChatRecord.create_by == user.id,
            ChatRecord.finish.is_(True),
            or_(ChatRecord.error.is_(None), ChatRecord.error == ""),
            ChatRecord.first_chat.is_not(True),
        )
    )


def _source_key(row) -> str:
    return f"{row.chat_id}_{row.id}"


def _has_query(row) -> bool:
    return bool(row.sql and row.sql.strip())


def _strip_query_metadata(view: dict) -> None:
    # Older chart snapshots also carried a copy in their display data.
    data = view.get("data")
    if isinstance(data, dict):
        data.pop("sql", None)
        data.pop("datasource", None)


def serialize_views(session: Session, user: UserInfoDTO, raw: str) -> str:
    """Validate the entire write before changing the dashboard, including bulk additions."""
    views = _parse_views(raw)
    ids = set()
    for view in views.values():
        if "sql" in view or "datasource" in view:
            raise InvalidChartSource
        if "sourceId" in view:
            ids.add(_record_id(view["sourceId"]))
        _strip_query_metadata(view)
    if ids:
        # Saving needs proof of datasource ownership, not the connection configuration.
        stmt = (
            _sources(user)
            .options(load_only(CoreDatasource.id))
            .where(ChatRecord.id.in_(ids))
        )
        rows = session.execute(stmt)
        sources = {
            _source_key(row): row for row in rows if row.CoreDatasource is not None
        }
        for view in views.values():
            if "sourceId" not in view:
                continue
            source = sources.get(view["sourceId"])
            if not source or not (_has_query(source) or source.predict_record_id):
                raise InvalidChartSource
            if _has_query(source):
                # Live results belong to the current request, never the saved snapshot.
                view["data"] = {"data": []}
    return orjson.dumps(views).decode()


def _matches_sql(sql: str, stored: str) -> bool:
    # Chat history exposed the reindented text. Compare only; never execute that copy.
    if sql == stored:
        return True
    if not isinstance(stored, str) or "".join(sql.split()) != "".join(stored.split()):
        return False
    try:
        return sqlparse.format(sql, reindent=True) == stored
    except sqlparse.exceptions.SQLParseError:
        return False


def _resolve_source(session: Session, user: UserInfoDTO, view: dict):
    supplied_sql = view.pop("sql", None)
    ds_id = view.pop("datasource", None)
    if ds_id is not None and (type(ds_id) is not int or not 0 < ds_id < 2**63):
        raise InvalidChartSource
    stmt = _sources(user)
    if "sourceId" in view:
        record_id = _record_id(view["sourceId"])
        row = session.execute(stmt.where(ChatRecord.id == record_id)).first()
        if row is None or _source_key(row) != view["sourceId"]:
            raise InvalidChartSource
        if ds_id is not None and (
            row.CoreDatasource is None or ds_id != row.CoreDatasource.id
        ):
            raise InvalidChartSource
        if supplied_sql is not None and (
            not _has_query(row) or not _matches_sql(row.sql, supplied_sql)
        ):
            raise InvalidChartSource
        return row

    # Older cards added directly from chat have no sourceId. Only recover a query
    # from an authorized, completed record with the same datasource and SQL.
    if (
        ds_id is None
        or not isinstance(supplied_sql, str)
        or not supplied_sql.strip()
        or "\x00" in supplied_sql
    ):
        raise InvalidChartSource
    candidates = stmt.where(CoreDatasource.id == ds_id).order_by(ChatRecord.id.desc())
    exact = session.execute(
        candidates.where(ChatRecord.sql == supplied_sql).limit(1)
    ).first()
    if exact is not None:
        view["sourceId"] = _source_key(exact)
        return exact
    # Stream only IDs and SQL for legacy cards saved with display formatting.
    history = candidates.with_only_columns(ChatRecord.id, ChatRecord.sql).where(
        ChatRecord.sql.is_not(None)
    )
    for candidate in session.execute(history.execution_options(yield_per=100)):
        if _matches_sql(candidate.sql, supplied_sql):
            row = session.execute(
                candidates.where(ChatRecord.id == candidate.id)
            ).first()
            if row is not None and row.sql == candidate.sql:
                view["sourceId"] = _source_key(row)
                return row
    raise InvalidChartSource


def _tables_allowed(session: Session, datasource: CoreDatasource, sql: str) -> bool:
    tables = extract_tables_from_sql(sql, datasource.type)
    if not tables:
        return False
    if settings.SQLBOT_SKIP_TABLE_CHECK:
        return True
    checked = session.execute(
        select(CoreTable.table_name).where(
            CoreTable.ds_id == datasource.id,
            CoreTable.checked.is_(True),
            CoreTable.table_name.in_(tables),
        )
    ).scalars()
    return tables.issubset(checked)


def refresh_views(
    session: Session, user: UserInfoDTO, raw: str, trans: Trans
) -> tuple[str, list[dict]]:
    views = _parse_views(raw)
    queries = []
    for view in views.values():
        if not any(key in view for key in ("sourceId", "datasource", "sql")):
            _strip_query_metadata(view)
            continue
        try:
            row = _resolve_source(session, user, view)
            ds = row.CoreDatasource
            if ds is None:
                result = {
                    "status": "failed",
                    "data": [],
                    "message": trans("i18n_chat.datasource_not_found"),
                }
            elif not _has_query(row) and row.predict_record_id:
                # Predictions are static, with the original and predicted points combined.
                _strip_query_metadata(view)
                continue
            elif not _has_query(row) or not _tables_allowed(session, ds, row.sql):
                raise InvalidChartSource
            else:
                result = query_chart_data(ds, row.sql, trans)
                queries.append({"datasource_id": ds.id, "status": result["status"]})
        except InvalidChartSource:
            result = {
                "status": "failed",
                "data": [],
                "message": trans("i18n_permission.permission_resource_limit"),
            }
        view.update(
            data={"data": result["data"]},
            status=result["status"],
            message=result["message"],
        )
    return orjson.dumps(views).decode(), queries
