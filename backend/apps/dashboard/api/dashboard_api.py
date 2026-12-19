import asyncio

from fastapi import APIRouter, HTTPException, Request
from sqlmodel import Session

from apps.dashboard.crud.canvas_views import InvalidChartSource
from apps.dashboard.crud.dashboard_service import (
    create_resource,
    delete_resource,
    list_resource,
    load_resource,
    update_canvas,
    update_resource,
    validate_name,
)
from apps.dashboard.models.dashboard_model import (
    BaseDashboard,
    CreateDashboard,
    QueryDashboard,
)
from apps.swagger.i18n import PLACEHOLDER_PREFIX
from apps.system.schemas.permission import SqlbotPermission, require_permissions
from common.audit.models.log_model import OperationModules, OperationType
from common.audit.schemas.logger_decorator import LogConfig, system_log
from common.core.db import engine
from common.core.deps import CurrentUser, SessionDep, Trans

router = APIRouter(tags=["Dashboard"], prefix="/dashboard")


@router.post("/list_resource", summary=f"{PLACEHOLDER_PREFIX}list_resource_api")
async def list_resource_api(session: SessionDep, dashboard: QueryDashboard, current_user: CurrentUser):
    return list_resource(session=session, dashboard=dashboard, current_user=current_user)


@router.post("/load_resource", summary=f"{PLACEHOLDER_PREFIX}load_resource_api")
@require_permissions(permission=SqlbotPermission(type='dashboard', keyExpression="dashboard.id"))
async def load_resource_api(current_user: CurrentUser, dashboard: QueryDashboard, trans: Trans, request: Request):
    def load_dashboard():
        with Session(engine) as session:
            return load_resource(session, dashboard, current_user, trans, request)

    try:
        return await asyncio.to_thread(load_dashboard)
    except InvalidChartSource:
        raise HTTPException(status_code=403, detail=trans("i18n_permission.permission_resource_limit")) from None


def _save_canvas(session: SessionDep, user: CurrentUser, dashboard: CreateDashboard, trans: Trans, *, update=False):
    if not user:
        raise HTTPException(status_code=401, detail=trans("i18n_permission.permission_resource_limit"))
    try:
        return update_canvas(session, user, dashboard) if update else create_resource(session, user, dashboard)
    except InvalidChartSource:
        raise HTTPException(status_code=403, detail=trans("i18n_permission.permission_resource_limit")) from None


@router.post("/create_resource", response_model=BaseDashboard, summary=f"{PLACEHOLDER_PREFIX}create_resource_api")
async def create_resource_api(session: SessionDep, user: CurrentUser, dashboard: CreateDashboard, trans: Trans):
    return _save_canvas(session, user, dashboard, trans)


@router.post("/update_resource", response_model=BaseDashboard, summary=f"{PLACEHOLDER_PREFIX}update_resource")
@require_permissions(permission=SqlbotPermission(type='dashboard', keyExpression="dashboard.id"))
@system_log(LogConfig(
    operation_type=OperationType.UPDATE,
    module=OperationModules.DASHBOARD,
    resource_id_expr="dashboard.id"
))
async def update_resource_api(session: SessionDep, user: CurrentUser, dashboard: QueryDashboard):
    return update_resource(session=session, user=user, dashboard=dashboard)


@router.delete("/delete_resource/{resource_id}/{name}", summary=f"{PLACEHOLDER_PREFIX}delete_resource_api")
@require_permissions(permission=SqlbotPermission(type='dashboard', keyExpression="resource_id"))
@system_log(LogConfig(
    operation_type=OperationType.DELETE,
    module=OperationModules.DASHBOARD,
    resource_id_expr="resource_id",
    remark_expr="name"
))
async def delete_resource_api(session: SessionDep, current_user: CurrentUser, resource_id: str, name: str):
    return delete_resource(session, current_user, resource_id)


@router.post("/create_canvas", response_model=BaseDashboard, summary=f"{PLACEHOLDER_PREFIX}create_canvas_api")
@system_log(LogConfig(
    operation_type=OperationType.CREATE,
    module=OperationModules.DASHBOARD,
    result_id_expr="id"
))
async def create_canvas_api(session: SessionDep, user: CurrentUser, dashboard: CreateDashboard, trans: Trans):
    return _save_canvas(session, user, dashboard, trans)


@router.post("/update_canvas", response_model=BaseDashboard, summary=f"{PLACEHOLDER_PREFIX}update_canvas_api")
@require_permissions(permission=SqlbotPermission(type='dashboard', keyExpression="dashboard.id"))
@system_log(LogConfig(
    operation_type=OperationType.UPDATE,
    module=OperationModules.DASHBOARD,
    resource_id_expr="dashboard.id"
))
async def update_canvas_api(session: SessionDep, user: CurrentUser, dashboard: CreateDashboard, trans: Trans):
    return _save_canvas(session, user, dashboard, trans, update=True)


@router.post("/check_name", summary=f"{PLACEHOLDER_PREFIX}check_name_api")
async def check_name_api(session: SessionDep, user: CurrentUser, dashboard: QueryDashboard):
    return validate_name(session, user, dashboard)
