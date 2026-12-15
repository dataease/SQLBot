import time
import uuid

import orjson
from fastapi import Request
from sqlalchemy import and_, text
from sqlalchemy.exc import SQLAlchemyError

from apps.dashboard.crud.canvas_views import (
    InvalidChartSource,
    refresh_views,
    serialize_views,
)
from apps.dashboard.models.dashboard_model import (
    CoreDashboard,
    CreateDashboard,
    DashboardBaseResponse,
    QueryDashboard,
)
from common.audit.models.log_model import (
    OperationModules,
    OperationStatus,
    OperationType,
    SystemLog,
    SystemLogsResource,
)
from common.audit.schemas.logger_decorator import SystemLogger
from common.core.deps import CurrentUser, SessionDep, Trans
from common.utils.tree_utils import build_tree_generic
from common.utils.utils import SQLBotLogUtil


def list_resource(session: SessionDep, dashboard: QueryDashboard, current_user: CurrentUser):
    sql = "SELECT id, name, type, node_type, pid, create_time FROM core_dashboard"
    filters = []
    params = {}
    oid = str(current_user.oid if current_user.oid is not None else 1)
    filters.append("workspace_id = :workspace_id")
    filters.append("create_by = :create_by")
    params["workspace_id"] = oid
    params["create_by"] = str(current_user.id)
    if dashboard.node_type is not None and dashboard.node_type != "":
        filters.append("node_type = :node_type")
        params["node_type"] = dashboard.node_type

    if filters:
        sql += " WHERE " + " AND ".join(filters)
    sql += " ORDER BY create_time DESC"
    result = session.execute(text(sql), params)
    nodes = [DashboardBaseResponse(**row) for row in result.mappings()]
    tree = build_tree_generic(nodes, root_pid="root")
    return tree


def load_resource(session: SessionDep, dashboard: QueryDashboard, current_user: CurrentUser, trans: Trans,
                  request: Request | None = None):
    sql = text("""
        SELECT cd.*, creator.name AS create_name, updater.name AS update_name
        FROM core_dashboard cd
        LEFT JOIN sys_user creator ON cd.create_by = CAST(creator.id AS VARCHAR)
        LEFT JOIN sys_user updater ON cd.update_by = CAST(updater.id AS VARCHAR)
        WHERE cd.id = :dashboard_id AND cd.workspace_id = :workspace_id AND cd.create_by = :owner
    """)
    result = session.execute(sql, {
        "dashboard_id": dashboard.id,
        "workspace_id": str(current_user.oid),
        "owner": str(current_user.id),
    }).mappings().first()
    if not result:
        raise InvalidChartSource

    result_dict = dict(result)
    result_dict["canvas_view_info"], queries = refresh_views(session, current_user, result["canvas_view_info"], trans)
    if queries:
        _audit_queries(session, current_user, result_dict, queries, request)
    return result_dict


def _audit_queries(session: SessionDep, user: CurrentUser, dashboard: dict, queries: list[dict], request: Request | None):
    # One entry per load. Never record SQL, connection parameters or returned rows.
    success = all(query["status"] == "success" for query in queries)
    log = SystemLog(
        operation_type=OperationType.VIEW,
        operation_status=OperationStatus.SUCCESS if success else OperationStatus.FAILED,
        module=OperationModules.DASHBOARD,
        operation_detail=orjson.dumps({"queries": queries}).decode(),
        oid=user.oid,
        user_id=user.id,
        user_name=user.name,
        resource_id=dashboard["id"],
        resource_name=dashboard["name"],
        request_method=request.method if request else None,
        request_path=request.scope.get("path") if request else None,
        **SystemLogger.get_client_info(request),
    )
    try:
        session.add(log)
        session.flush()
        session.add(SystemLogsResource(
            log_id=log.id, resource_id=dashboard["id"], resource_name=dashboard["name"], module=OperationModules.DASHBOARD
        ))
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        SQLBotLogUtil.error("Dashboard audit write failed (error_type=%s)", type(exc).__name__, exc_info=False)


def get_create_base_info(user: CurrentUser, dashboard: CreateDashboard):
    new_id = uuid.uuid4().hex
    record = CoreDashboard(**dashboard.model_dump())
    record.workspace_id = str(user.oid)
    record.id = new_id
    record.create_by = str(user.id)
    record.create_time = int(time.time())
    return record


def create_resource(session: SessionDep, user: CurrentUser, dashboard: CreateDashboard):
    record = get_create_base_info(user, dashboard)
    record.canvas_view_info = serialize_views(session, user, dashboard.canvas_view_info)
    session.add(record)
    session.flush()
    session.refresh(record)
    session.commit()
    return record


def update_resource(session: SessionDep, user: CurrentUser, dashboard: QueryDashboard):
    record = session.query(CoreDashboard).filter(CoreDashboard.id == dashboard.id).first()
    if not record:
        raise ValueError(f"Resource with id {dashboard.id} does not exist")
    if str(record.create_by) != str(user.id):
        raise ValueError(f"Resource with id {dashboard.id} not owned by the current user")
    record.name = dashboard.name
    record.update_by = user.id
    record.update_time = int(time.time())
    session.add(record)
    session.commit()
    return record


def update_canvas(session: SessionDep, user: CurrentUser, dashboard: CreateDashboard):
    record = session.query(CoreDashboard).filter(
        CoreDashboard.id == dashboard.id,
        CoreDashboard.workspace_id == str(user.oid),
        CoreDashboard.create_by == str(user.id),
    ).first()
    if record is None:
        raise InvalidChartSource
    record.canvas_view_info = serialize_views(session, user, dashboard.canvas_view_info)
    record.name = dashboard.name
    record.update_by = str(user.id)
    record.update_time = int(time.time())
    record.component_data = dashboard.component_data
    record.canvas_style_data = dashboard.canvas_style_data
    session.add(record)
    session.commit()
    return record


def validate_name(session: SessionDep,user: CurrentUser,  dashboard: QueryDashboard) -> bool:
    if not dashboard.opt:
        raise ValueError("opt is required")
    oid = str(user.oid if user.oid is not None else 1)
    uid = str(user.id)


    if dashboard.opt in ('newLeaf', 'newFolder'):
        query = session.query(CoreDashboard).filter(
            and_(
                CoreDashboard.workspace_id == oid,
                CoreDashboard.create_by == uid,
                CoreDashboard.name == dashboard.name
            )
        )
    elif dashboard.opt in ('updateLeaf', 'updateFolder', 'rename'):
        if not dashboard.id:
            raise ValueError("id is required for update operation")
        query = session.query(CoreDashboard).filter(
            and_(
                CoreDashboard.workspace_id == oid,
                CoreDashboard.create_by == uid,
                CoreDashboard.name == dashboard.name,
                CoreDashboard.id != dashboard.id
            )
        )
    else:
        raise ValueError(f"Invalid opt value: {dashboard.opt}")
    return not session.query(query.exists()).scalar()


def delete_resource(session: SessionDep, current_user: CurrentUser, resource_id: str):
    coreDashboard = session.get(CoreDashboard, resource_id)
    if not coreDashboard:
        raise ValueError(f"Resource with id {resource_id} does not exist")
    if str(coreDashboard.create_by) != str(current_user.id):
        raise ValueError(f"Resource with id {resource_id} not owned by the current user")
    sql = text("DELETE FROM core_dashboard WHERE id = :resource_id")
    result = session.execute(sql, {"resource_id": resource_id})
    session.commit()
    return result.rowcount > 0
