from typing import Optional

from sqlalchemy import update
from starlette.concurrency import run_in_threadpool
from sqlmodel import Session, func, select, delete as sqlmodel_delete

from apps.system.models.system_model import UserWsModel, WorkspaceModel
from apps.system.schemas.auth import CacheName, CacheNamespace
from apps.system.schemas.system_schema import EMAIL_REGEX, PWD_REGEX, BaseUserDTO, UserInfoDTO, UserWs
from common.core.passwords import hash_password, needs_password_upgrade
from common.core.config import settings
from common.core.deps import SessionDep
from common.core.security import password_fingerprint, verify_password
from common.core.sqlbot_cache import cache, clear_cache, is_cache_initialized
from common.utils.locale import I18n, I18nHelper
from common.utils.utils import SQLBotLogUtil
from ..models.user import UserModel, UserPlatformModel


def get_db_user(*, session: Session, user_id: int) -> UserModel:
    db_user = session.get(UserModel, user_id)
    return db_user


def get_user_by_account(*, session: Session, account: str) -> BaseUserDTO | None:
    statement = select(UserModel).where(UserModel.account == account)
    db_user = session.exec(statement).first()
    if not db_user:
        return None
    return BaseUserDTO.model_validate(db_user.model_dump())


def _cache_user_info(info, *, bearer=False, **_):
    # A profile alone cannot validate a JWT. MCP may upgrade a legacy hash
    # outside the Web process, so never cache its fingerprint.
    return bool(info and not info.get("legacy") and (not bearer or info.get("pv")))


@cache(namespace=CacheNamespace.AUTH_INFO, cacheName=CacheName.USER_INFO,
       keyExpression="user_id", condition=_cache_user_info)
async def get_user_info(*, session: Session, user_id: int, bearer: bool = False) -> dict | None:
    return await run_in_threadpool(_load_user_info, session, user_id, bearer)


def _load_user_info(session: Session, user_id: int, bearer: bool) -> dict | None:
    cached = settings.CACHE_TYPE in ("memory", "redis") and is_cache_initialized()
    lock = {"read": True} if bearer and cached else None
    db_user = session.get(UserModel, user_id, with_for_update=lock)
    if not db_user:
        return None
    userInfo = UserInfoDTO.model_validate(db_user.model_dump())
    userInfo.isAdmin = userInfo.id == 1 and userInfo.account == 'admin'
    if not userInfo.isAdmin:
        ws_model = session.exec(
            select(UserWsModel).where(UserWsModel.uid == userInfo.id, UserWsModel.oid == userInfo.oid)).first()
        userInfo.weight = ws_model.weight if ws_model else -1
    info = {"user": userInfo.model_dump()}
    if bearer:
        info["pv"] = password_fingerprint(user_id, db_user.password)
        info["legacy"] = needs_password_upgrade(db_user.password)
    return info


def authenticate(*, session: Session, account: str, password: str) -> BaseUserDTO | None:
    db_user = get_user_by_account(session=session, account=account)
    if not db_user:
        return None
    if not verify_password(password, db_user.password):
        return None
    return db_user


def user_ws_list(session: Session, uid: int, trans: Optional[I18n | I18nHelper] = None) -> list[UserWs]:
    if uid == 1:
        stmt = select(WorkspaceModel.id, WorkspaceModel.name).order_by(WorkspaceModel.name, WorkspaceModel.create_time)
    else:
        stmt = select(WorkspaceModel.id, WorkspaceModel.name).join(
            UserWsModel, UserWsModel.oid == WorkspaceModel.id
        ).where(
            UserWsModel.uid == uid,
        ).order_by(WorkspaceModel.name, WorkspaceModel.create_time)
    result = session.exec(stmt)
    if not trans:
        return result.all()
    list_result = [
        UserWs(id=id, name=trans(name) if name.startswith('i18n') else name)
        for id, name in result.all()
    ]
    if list_result:
        list_result.sort(key=lambda x: x.name)
    return list_result

async def user_ws_options(session: Session, uid: int, trans: Optional[I18n | I18nHelper] = None) -> list[UserWs]:
    return user_ws_list(session, uid, trans)


@clear_cache(namespace=CacheNamespace.AUTH_INFO, cacheName=CacheName.USER_INFO, keyExpression="id")
async def single_delete(session: SessionDep, id: int):
    user_model: UserModel = get_db_user(session=session, user_id=id)
    del_stmt = sqlmodel_delete(UserWsModel).where(UserWsModel.uid == id)
    session.exec(del_stmt)
    if user_model and user_model.origin and user_model.origin != 0:
        platform_del_stmt = sqlmodel_delete(UserPlatformModel).where(UserPlatformModel.uid == id)
        session.exec(platform_del_stmt)
    session.delete(user_model)
    session.commit()


@clear_cache(namespace=CacheNamespace.AUTH_INFO, cacheName=CacheName.USER_INFO, keyExpression="id")
async def clean_user_cache(id: int):
    SQLBotLogUtil.info(f"User cache for [{id}] has been cleaned")


def check_account_exists(*, session: Session, account: str) -> bool:
    return session.exec(select(func.count()).select_from(UserModel).where(UserModel.account == account)).one() > 0


def check_email_exists(*, session: Session, email: str) -> bool:
    return session.exec(select(func.count()).select_from(UserModel).where(UserModel.email == email)).one() > 0


def check_email_format(email: str) -> bool:
    return bool(EMAIL_REGEX.fullmatch(email))


def check_pwd_format(pwd: str) -> bool:
    return bool(PWD_REGEX.fullmatch(pwd))


async def save_password(session: Session, user: UserModel, replacement: str) -> None:
    user.password = replacement
    session.add(user)
    # Invalidate under the UPDATE lock. Cache failure must abort the transaction.
    await run_in_threadpool(session.flush)
    await clean_user_cache(user.id)


async def upgrade_password(*, session: Session, user: BaseUserDTO, password: str) -> bool:
    """CAS protects a concurrent reset; the caller owns the transaction.

    Invoke only after all login eligibility checks have passed.
    """
    if user.status != 1 or user.origin not in (None, 0) or not user.oid:
        return False
    if not needs_password_upgrade(user.password):
        return True
    replacement = await run_in_threadpool(hash_password, password)
    result = await run_in_threadpool(
        session.execute,
        update(UserModel).where(UserModel.id == user.id, UserModel.password == user.password)
        .values(password=replacement).execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return False
    user.password = replacement
    await clean_user_cache(user.id)
    return True
