import datetime
import json
import re
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import MetaData, Table, and_, text
from sqlalchemy.schema import DropTable
from sqlbot_xpack.permissions.models.ds_rules import DsRules
from sqlmodel import select

from apps.datasource.crud.permission import get_column_permission_fields, get_row_permission_filters, is_normal_user
from apps.datasource.embedding.table_embedding import calc_table_embedding
from apps.datasource.utils.utils import (
    DatasourceConfigurationError, aes_decrypt, aes_encrypt, decode_legacy_configuration, parse_configuration,
)
from apps.db.constant import DB
from apps.db.db import get_tables, get_fields, exec_sql, check_connection
from apps.db.engine import get_engine_config, get_engine_conn
from apps.system.schemas.auth import CacheName, CacheNamespace
from common.core.embedding_config import EmbeddingConfig, load_embedding_config
from common.core.deps import SessionDep, CurrentUser, Trans
from common.utils.embedding_threads import run_save_table_embeddings, run_save_ds_embeddings
from common.utils.utils import SQLBotLogUtil, deepcopy_ignore_extra, equals_ignore_case
from common.core.sqlbot_cache import cache, clear_cache
from .embedding_state import invalidate_metadata
from .table import get_tables_by_ds_id
from ..crud.field import delete_field_by_ds_id, update_field
from ..crud.table import delete_table_by_ds_id, update_table
from ..models.datasource import CoreDatasource, CreateDatasource, CoreTable, CoreField, ColumnSchema, TableObj, \
    DatasourceConf, TableAndFields
from apps.db.db import pool_manager, driver_pool_manager


def get_datasource_list(session: SessionDep, user: CurrentUser, oid: Optional[int] = None) -> List[CoreDatasource]:
    current_oid = user.oid if user.oid is not None else 1
    if user.isAdmin and oid:
        current_oid = oid
    return session.exec(
        select(CoreDatasource).where(CoreDatasource.oid == int(current_oid)).order_by(CoreDatasource.name)).all()


def get_ds(session: SessionDep, id: int):
    statement = select(CoreDatasource).where(CoreDatasource.id == id)
    datasource = session.exec(statement).first()
    return datasource


def validate_excel_sheet_names(configuration: dict) -> list[str]:
    """Reject SQL syntax and non-import table names, including stored legacy input."""
    sheets = configuration.get("sheets", [])
    if not isinstance(sheets, list):
        raise DatasourceConfigurationError("Invalid Excel sheets")
    names = []
    for sheet in sheets:
        name = sheet.get("tableName") if isinstance(sheet, dict) else None
        if not isinstance(name, str) or re.fullmatch(
            r"excel_[\u4e00-\u9fa5a-zA-Z0-9]*_[0-9a-f]{10}", name
        ) is None:
            raise DatasourceConfigurationError("Invalid Excel table name")
        names.append(name)
    return names


def seal_browser_configuration(configuration: str, previous: str | None = None) -> str:
    incoming = parse_configuration(decode_legacy_configuration(configuration))
    if previous:
        saved = parse_configuration(aes_decrypt(previous))
        secret_fields = ["password", "extraJdbc"]
        if incoming.get("kerberosMode", saved.get("kerberosMode")):
            secret_fields += ["kerberosConf", "kerberosKeytab"]
        retained = {field: saved[field] for field in secret_fields
                    if field not in incoming and saved.get(field)}
        # Never send a stored secret to a destination selected by the request.
        destination = ("host", "port", "username", "database", "dbSchema", "mode", "engine", "ssl", "extraJdbc", "kerberosMode")
        if saved.get("kerberosMode") or incoming.get("kerberosMode"):
            destination += ("kerberosPrincipal", "kerberosService", "kerberosHost", "kerberosConf")
        defaults = DatasourceConf().model_dump()
        existing = {**defaults, **saved}
        candidate = {**existing, **incoming}
        if any(candidate[field] != existing[field] for field in destination):
            if "kerberosKeytab" in retained and candidate.get("kerberosMode"):
                raise DatasourceConfigurationError("Connection settings changed while retaining Kerberos credentials")
            # A changed destination must never receive credentials from the old one.
            incoming.setdefault("password", "")
            if "extraJdbc" in retained:
                incoming["extraJdbc"] = ""
        incoming = {**saved, **incoming}
    if incoming.get("kerberosMode"):
        from apps.db.kerberos_connection import validate_credentials
        try:
            validate_credentials(incoming)
        except ValueError:
            raise DatasourceConfigurationError("Invalid Kerberos configuration") from None
    elif "kerberosMode" in incoming:
        incoming["kerberosConf"] = ""
        incoming["kerberosKeytab"] = ""
    if "sheets" in incoming:
        validate_excel_sheet_names(incoming)
    return aes_encrypt(json.dumps(incoming)).decode("ascii")


def check_status_by_id(session: SessionDep, trans: Trans, ds_id: int, is_raise: bool = False):
    ds = session.get(CoreDatasource, ds_id)
    if ds is None:
        if is_raise:
            raise HTTPException(status_code=500, detail=trans('i18n_ds_invalid'))
        return False
    return check_status(session, trans, ds, is_raise)


def check_status(session: SessionDep, trans: Trans, ds: CoreDatasource, is_raise: bool = False):
    return check_connection(trans, ds, is_raise)


def check_name(session: SessionDep, trans: Trans, user: CurrentUser, ds: CoreDatasource):
    if ds.id is not None:
        ds_list = session.query(CoreDatasource).filter(
            and_(CoreDatasource.name == ds.name, CoreDatasource.id != ds.id, CoreDatasource.oid == user.oid)).all()
        if ds_list is not None and len(ds_list) > 0:
            raise HTTPException(status_code=500, detail=trans('i18n_ds_name_exist'))
    else:
        ds_list = session.query(CoreDatasource).filter(
            and_(CoreDatasource.name == ds.name, CoreDatasource.oid == user.oid)).all()
        if ds_list is not None and len(ds_list) > 0:
            raise HTTPException(status_code=500, detail=trans('i18n_ds_name_exist'))


@clear_cache(namespace=CacheNamespace.AUTH_INFO, cacheName=CacheName.DS_ID_LIST, keyExpression="user.oid")
async def create_ds(session: SessionDep, trans: Trans, user: CurrentUser, create_ds: CreateDatasource):
    ds = CoreDatasource()
    deepcopy_ignore_extra(create_ds, ds)
    check_name(session, trans, user, ds)
    ds.create_time = datetime.datetime.now()
    # status = check_status(session, ds)
    ds.create_by = user.id
    ds.oid = user.oid if user.oid is not None else 1
    ds.status = "Success"
    ds.type_name = DB.get_db(ds.type).db_name
    ds.configuration = seal_browser_configuration(ds.configuration)
    record = CoreDatasource(**ds.model_dump())
    session.add(record)
    session.flush()
    session.refresh(record)
    ds.id = record.id
    session.commit()

    # save tables and fields
    sync_table(session, ds, create_ds.tables)
    updateNum(session, ds)
    return ds


def chooseTables(session: SessionDep, trans: Trans, id: int, tables: List[CoreTable]):
    ds = session.query(CoreDatasource).filter(CoreDatasource.id == id).first()
    check_status(session, trans, ds, True)
    sync_table(session, ds, tables)
    updateNum(session, ds)


def update_ds(session: SessionDep, trans: Trans, user: CurrentUser, ds: CoreDatasource):
    ds.id = int(ds.id)
    check_name(session, trans, user, ds)
    # status = check_status(session, trans, ds)
    ds.status = "Success"
    record = session.exec(
        select(CoreDatasource)
        .where(CoreDatasource.id == ds.id, CoreDatasource.oid == user.oid)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if record is None:
        raise HTTPException(404, trans('i18n_ds_invalid'))
    if "configuration" in ds.model_fields_set:
        previous = record.configuration if ds.type in (None, record.type) else None
        ds.configuration = seal_browser_configuration(ds.configuration, previous)
    elif "type" in ds.model_fields_set and ds.type != record.type:
        raise DatasourceConfigurationError("Changing datasource type requires a new configuration")
    invalidate_metadata(session, record.id)
    update_data = ds.model_dump(exclude_unset=True, exclude={"embedding", "id", "oid"})
    for field, value in update_data.items():
        setattr(record, field, value)
    session.add(record)
    session.commit()

    # update pool
    pool_manager.remove_pool(ds.id)
    driver_pool_manager.remove_pool(ds.id)

    run_save_ds_embeddings([ds.id])
    return ds


def update_ds_recommended_config(session: SessionDep, datasource_id: int, recommended_config: int):
    # 使用 update 语句直接更新，避免 ORM 追踪问题
    from sqlalchemy import update
    stmt = update(CoreDatasource).where(CoreDatasource.id == datasource_id).values(
        recommended_config=recommended_config)
    session.execute(stmt)
    session.commit()


async def delete_ds(session: SessionDep, id: int):
    term = session.exec(select(CoreDatasource).where(CoreDatasource.id == id)).first()
    if term.type == "excel":
        # drop all tables for current datasource
        names = validate_excel_sheet_names(json.loads(aes_decrypt(term.configuration)))
        engine = get_engine_conn()
        with engine.connect() as conn:
            for name in names:
                table = Table(name, MetaData(), quote=True)
                conn.execute(DropTable(table, if_exists=True))
            conn.commit()

    session.delete(term)
    session.commit()
    delete_table_by_ds_id(session, id)
    delete_field_by_ds_id(session, id)

    # update pool
    pool_manager.remove_pool(id)
    driver_pool_manager.remove_pool(id)

    if term:
        await clear_ws_ds_cache(term.oid)
    return {
        "message": f"Datasource with ID {id} deleted successfully."
    }


def getTables(session: SessionDep, id: int):
    ds = session.exec(select(CoreDatasource).where(CoreDatasource.id == id)).first()
    return get_tables(ds, use_pool=True)


def getTablesByDs(session: SessionDep, ds: CoreDatasource):
    # check_status(session, ds, True)
    tables = get_tables(ds)
    return tables


def getFields(session: SessionDep, id: int, table_name: str):
    ds = session.exec(select(CoreDatasource).where(CoreDatasource.id == id)).first()
    fields = get_fields(ds, table_name)
    return fields


def getFieldsByDs(session: SessionDep, ds: CoreDatasource, table_name: str):
    fields = get_fields(ds, table_name)
    return fields


def execSql(session: SessionDep, id: int, sql: str):
    ds = session.exec(select(CoreDatasource).where(CoreDatasource.id == id)).first()
    return exec_sql(ds, sql, True)


def sync_single_fields(session: SessionDep, trans: Trans, ds_id: int, id: int):
    table = session.query(CoreTable).filter(and_(CoreTable.id == id, CoreTable.ds_id == ds_id)).first()
    if not table:
        raise HTTPException(status_code=500, detail='The data source ID does not match the table ID')
    ds = session.query(CoreDatasource).filter(CoreDatasource.id == table.ds_id).first()

    tables = (get_tables(ds, comment_table=table.table_name, use_pool=True) if ds.type == 'impala'
              else getTablesByDs(session, ds))
    source = next((item for item in tables if item.tableName == table.table_name), None)
    if source is None:
        raise HTTPException(status_code=500, detail=trans('i18n_table_not_exist'))

    fields = getFieldsByDs(session, ds, table.table_name)
    comment = source.tableComment if ds.type == 'impala' else None
    sync_fields(session, ds, table, fields, table_comment=comment)

    # do table embedding
    run_save_table_embeddings([table.id])
    run_save_ds_embeddings([ds.id])
    if ds.type == 'impala':
        return {'table_comment': table.table_comment}


def sync_table(session: SessionDep, ds: CoreDatasource, tables: List[CoreTable]):
    invalidate_metadata(session, ds.id, [t.id for t in get_tables_by_ds_id(session, ds.id)])
    is_impala = getattr(ds, 'type', None) == 'impala'
    id_list = []
    for item in tables:
        statement = select(CoreTable).where(and_(CoreTable.ds_id == ds.id, CoreTable.table_name == item.table_name))
        record = session.exec(statement).first()
        # update exist table, only update table_comment
        if record is not None:
            item.id = record.id
            id_list.append(record.id)

            # Missing metadata is distinct from an explicitly cleared REMARKS.
            if not is_impala or item.table_comment is not None:
                record.table_comment = item.table_comment
            session.add(record)
            session.flush()
        else:
            # save new table
            # Keep Impala's source comment separate so later syncs can refresh it.
            table = CoreTable(ds_id=ds.id, checked=True, table_name=item.table_name, table_comment=item.table_comment,
                              custom_comment='' if is_impala else item.table_comment)
            session.add(table)
            session.flush()
            session.refresh(table)
            item.id = table.id
            id_list.append(table.id)
            session.flush()

        # sync field
        fields = getFieldsByDs(session, ds, item.table_name)
        sync_fields(session, ds, item, fields, commit=False)

    if len(id_list) > 0:
        session.query(CoreTable).filter(and_(CoreTable.ds_id == ds.id, CoreTable.id.not_in(id_list))).delete(
            synchronize_session=False)
        session.query(CoreField).filter(and_(CoreField.ds_id == ds.id, CoreField.table_id.not_in(id_list))).delete(
            synchronize_session=False)
        session.commit()
    else:  # delete all tables and fields in this ds
        session.query(CoreTable).filter(CoreTable.ds_id == ds.id).delete(synchronize_session=False)
        session.query(CoreField).filter(CoreField.ds_id == ds.id).delete(synchronize_session=False)
        session.commit()

    # do table embedding
    run_save_table_embeddings(id_list)
    run_save_ds_embeddings([ds.id])


def sync_fields(session: SessionDep, ds: CoreDatasource, table: CoreTable, fields: List[ColumnSchema], *,
                commit=True, table_comment: str | None = None):
    invalidate_metadata(session, ds.id, [table.id])
    if table_comment is not None:
        table.table_comment = table_comment
    id_list = []
    for index, item in enumerate(fields):
        statement = select(CoreField).where(
            and_(CoreField.table_id == table.id, CoreField.field_name == item.fieldName))
        record = session.exec(statement).first()
        if record is not None:
            item.id = record.id
            id_list.append(record.id)

            record.field_comment = item.fieldComment
            record.field_index = index
            record.field_type = item.fieldType
            session.add(record)
            session.flush()
        else:
            field = CoreField(ds_id=ds.id, table_id=table.id, checked=True, field_name=item.fieldName,
                              field_type=item.fieldType, field_comment=item.fieldComment,
                              custom_comment=item.fieldComment, field_index=index)
            session.add(field)
            session.flush()
            session.refresh(field)
            item.id = field.id
            id_list.append(field.id)
            session.flush()

    stale_fields = session.query(CoreField).filter(CoreField.table_id == table.id)
    if id_list:
        stale_fields = stale_fields.filter(CoreField.id.not_in(id_list))
    stale_fields.delete(synchronize_session=False)
    if commit:
        session.commit()


def update_table_and_fields(session: SessionDep, data: TableObj):
    update_table(session, data.table)
    for field in data.fields:
        update_field(session, field)

    # do table embedding
    run_save_table_embeddings([data.table.id])
    run_save_ds_embeddings([data.table.ds_id])


def updateTable(session: SessionDep, table: CoreTable):
    obj = session.query(CoreTable).filter(and_(CoreTable.id == table.id, CoreTable.ds_id == table.ds_id)).first()
    if not obj:
        raise HTTPException(status_code=500, detail='The data source ID does not match the table ID')

    update_table(session, table)

    # do table embedding
    run_save_table_embeddings([table.id])
    run_save_ds_embeddings([table.ds_id])


def updateField(session: SessionDep, field: CoreField):
    obj = session.query(CoreField).filter(
        and_(CoreField.id == field.id, CoreField.table_id == field.table_id, CoreField.ds_id == field.ds_id)).first()
    if not obj:
        raise HTTPException(status_code=500, detail='Resource ID does not matched')

    update_field(session, field)

    # do table embedding
    run_save_table_embeddings([field.table_id])
    run_save_ds_embeddings([field.ds_id])


def preview(session: SessionDep, current_user: CurrentUser, id: int, data: TableObj):
    ds = session.query(CoreDatasource).filter(CoreDatasource.id == id).first()
    # check_status(session, ds, True)

    # ignore data's fields param, query fields from database
    if ds is None or not data.table.id:
        return {"fields": [], "data": [], "sql": ''}

    table = session.query(CoreTable).filter(
        CoreTable.id == data.table.id, CoreTable.ds_id == id).first()
    if table is None:
        return {"fields": [], "data": [], "sql": ''}

    fields = session.query(CoreField).filter(
        CoreField.table_id == table.id, CoreField.ds_id == id).order_by(
        CoreField.field_index.asc()).all()

    if fields is None or len(fields) == 0:
        return {"fields": [], "data": [], "sql": ''}

    where = ''
    f_list = [f for f in fields if f.checked]
    if is_normal_user(current_user):
        # column is checked, and, column permission for data.fields
        contain_rules = session.query(DsRules).all()
        f_list = get_column_permission_fields(session=session, current_user=current_user, table=table,
                                              fields=f_list, contain_rules=contain_rules)

        # row permission tree
        where_str = ''
        filter_mapping = get_row_permission_filters(session=session, current_user=current_user, ds=ds, tables=None,
                                                    single_table=table)
        if filter_mapping:
            mapping_dict = filter_mapping[0]
            where_str = mapping_dict.get('filter')
        where = (' where ' + where_str) if where_str is not None and where_str != '' else ''

    fields = [f.field_name for f in f_list]
    if fields is None or len(fields) == 0:
        return {"fields": [], "data": [], "sql": ''}

    conf = DatasourceConf(**json.loads(aes_decrypt(ds.configuration))) if ds.type != "excel" else get_engine_config()
    sql: str = ""
    if ds.type == "mysql" or ds.type == "doris" or ds.type == "starrocks" or ds.type == "hive" or ds.type == "impala":
        sql = f"""SELECT `{"`, `".join(fields)}` FROM `{table.table_name}` 
            {where} 
            LIMIT 100"""
    elif ds.type == "sqlServer":
        sql = f"""SELECT TOP 100 [{"], [".join(fields)}] FROM [{conf.dbSchema}].[{table.table_name}]
            {where} 
            """
    elif ds.type == "pg" or ds.type == "excel" or ds.type == "redshift" or ds.type == "kingbase":
        sql = f"""SELECT "{'", "'.join(fields)}" FROM "{conf.dbSchema}"."{table.table_name}" 
            {where} 
            LIMIT 100"""
    elif ds.type == "oracle":
        # sql = f"""SELECT "{'", "'.join(fields)}" FROM "{conf.dbSchema}"."{data.table.table_name}"
        #     {where}
        #     ORDER BY "{fields[0]}"
        #     OFFSET 0 ROWS FETCH NEXT 100 ROWS ONLY"""
        sql = f"""SELECT * FROM
                    (SELECT "{'", "'.join(fields)}" FROM "{conf.dbSchema}"."{table.table_name}"
                    {where} 
                    ORDER BY "{fields[0]}")
                    WHERE ROWNUM <= 100
                    """
    elif ds.type == "ck":
        sql = f"""SELECT "{'", "'.join(fields)}" FROM "{table.table_name}" 
            {where} 
            LIMIT 100"""
    elif ds.type == "dm":
        sql = f"""SELECT "{'", "'.join(fields)}" FROM "{conf.dbSchema}"."{table.table_name}"
            {where}
            LIMIT 100"""
    elif ds.type == "es":
        sql = f"""SELECT "{'", "'.join(fields)}" FROM "{table.table_name}"
            {where}
            LIMIT 100"""
    return exec_sql(ds, sql, True, is_preview=True)


def fieldEnum(session: SessionDep, ds_id: int, id: int):
    # Bind every link to the datasource authorized by the route decorator.
    field = session.query(CoreField).filter(CoreField.id == id, CoreField.ds_id == ds_id).first()
    if field is None:
        return []
    table = session.query(CoreTable).filter(CoreTable.id == field.table_id, CoreTable.ds_id == ds_id).first()
    if table is None:
        return []
    ds = session.query(CoreDatasource).filter(CoreDatasource.id == table.ds_id).first()
    if ds is None:
        return []

    db = DB.get_db(ds.type)
    sql = f"""SELECT DISTINCT {db.prefix}{field.field_name}{db.suffix} FROM {db.prefix}{table.table_name}{db.suffix}"""
    res = exec_sql(ds, sql, True)
    return [item.get(res.get('fields')[0]) for item in res.get('data')]


def updateNum(session: SessionDep, ds: CoreDatasource):
    if ds.type == 'excel':
        all_tables = json.loads(aes_decrypt(ds.configuration)).get('sheets')
    elif ds.type == 'impala':
        all_tables = get_tables(ds, include_comments=False, use_pool=True)
    else:
        all_tables = get_tables(ds)
    selected_tables = get_tables_by_ds_id(session, ds.id)
    num = f'{len(selected_tables)}/{len(all_tables)}'

    record = session.exec(select(CoreDatasource).where(CoreDatasource.id == ds.id)).first()
    record.num = num
    session.add(record)
    session.commit()


def get_table_obj_by_ds(session: SessionDep, current_user: CurrentUser, ds: CoreDatasource) -> List[TableAndFields]:
    _list: List = []
    tables = session.query(CoreTable).filter(
        and_(CoreTable.ds_id == ds.id, CoreTable.checked == True)
    ).all()
    conf = DatasourceConf(**json.loads(aes_decrypt(ds.configuration))) if ds.type != "excel" else get_engine_config()
    schema = conf.dbSchema if conf.dbSchema is not None and conf.dbSchema != "" else conf.database

    # get all field
    table_ids = [table.id for table in tables]
    all_fields = session.query(CoreField).filter(
        and_(CoreField.table_id.in_(table_ids), CoreField.checked == True)).all()
    # build dict
    fields_dict = {}
    for field in all_fields:
        if fields_dict.get(field.table_id):
            fields_dict.get(field.table_id).append(field)
        else:
            fields_dict[field.table_id] = [field]

    contain_rules = session.query(DsRules).all()
    for table in tables:
        # fields = session.query(CoreField).filter(and_(CoreField.table_id == table.id, CoreField.checked == True)).all()
        fields = fields_dict.get(table.id)

        # do column permissions, filter fields
        fields = get_column_permission_fields(session=session, current_user=current_user, table=table, fields=fields,
                                              contain_rules=contain_rules)
        _list.append(TableAndFields(schema=schema, table=table, fields=fields))
    return _list


def get_table_sample_data(ds: CoreDatasource, table_name: str, fields: list) -> str:
    """Get 3 sample rows from a table in JSON format to help AI understand the data"""
    if not fields:
        return ""

    db = DB.get_db(ds.type)
    # Get prefix/suffix for identifier quoting
    prefix = db.prefix if hasattr(db, 'prefix') else '"'
    suffix = db.suffix if hasattr(db, 'suffix') else '"'

    # Build field list with proper quoting
    field_names = []
    for field in fields[:10]:  # Limit to first 10 fields to avoid too wide results
        field_name = f"{prefix}{field.field_name}{suffix}"
        field_names.append(field_name)

    # Build LIMIT query based on database type
    if equals_ignore_case(ds.type, "sqlServer"):
        query = f"SELECT TOP 3 {','.join(field_names)} FROM {prefix}{table_name}{suffix}"
    elif equals_ignore_case(ds.type, "ck"):
        query = f"SELECT {','.join(field_names)} FROM {table_name} LIMIT 3"
    elif equals_ignore_case(ds.type, "hive", "impala"):
        query = f"SELECT {','.join(field_names)} FROM {table_name} LIMIT 3"
    elif equals_ignore_case(ds.type, "oracle"):
        query = f"SELECT {','.join(field_names)} FROM \"{table_name}\" WHERE ROWNUM <= 3"
    elif equals_ignore_case(ds.type, "dm"):
        query = f"SELECT {','.join(field_names)} FROM \"{table_name}\" WHERE ROWNUM <= 3"
    else:
        query = f"SELECT {','.join(field_names)} FROM {prefix}{table_name}{suffix} LIMIT 3"

    try:
        result = exec_sql(ds=ds, sql=query, origin_column=True)
        if result and result.get('data') and len(result['data']) > 0:
            import json
            # Truncate long string values for readability
            json_rows = []
            for row in result['data'][:3]:
                truncated_row = {}
                for key, value in row.items():
                    if value is None:
                        truncated_row[key] = None
                    elif isinstance(value, str):
                        # Truncate long strings
                        if len(value) > 100:
                            value = value[:100] + '...'
                        truncated_row[key] = value.replace('\n', ' ').replace('\r', ' ')
                    else:
                        truncated_row[key] = value
                json_rows.append(truncated_row)
            return json.dumps(json_rows, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return ""


def get_tables_sample_data(session: SessionDep, current_user: CurrentUser, ds: CoreDatasource,
                           table_list: list[str] = None) -> str:
    """Get sample data (3 rows) for all tables to help AI understand the data"""
    table_objs = get_table_obj_by_ds(session=session, current_user=current_user, ds=ds)
    if len(table_objs) == 0:
        return ""

    sample_data_parts = []
    for obj in table_objs:
        if table_list is not None and obj.table.table_name not in table_list:
            continue
        if obj.fields:
            sample = get_table_sample_data(ds, obj.table.table_name, obj.fields)
            if sample:
                sample_data_parts.append(f"# Table: {obj.table.table_name}\n{sample}")
    return "\n".join(sample_data_parts)


def get_table_schema(session: SessionDep, current_user: CurrentUser, ds: CoreDatasource, question: str,
                     embedding: bool = True, table_list: list[str] = None,
                     keywords: str = None, *, config: EmbeddingConfig = None,
                     retrieval_question: str = None) -> tuple[str, list]:
    schema_str = ""
    table_objs = get_table_obj_by_ds(session=session, current_user=current_user, ds=ds)
    if len(table_objs) == 0:
        return schema_str, []
    db_name = table_objs[0].schema
    schema_str += f"【DB_ID】 {db_name}\n【Schema】\n"
    tables = []
    all_tables = []  # temp save all tables
    table_name_list = []
    for obj in table_objs:
        # 如果传入了table_list，则只处理在列表中的表
        if table_list is not None and obj.table.table_name not in table_list:
            continue

        schema_table = ''
        no_schema_types = ["mysql", "es", "sqlite", "hive", "impala", "doris", "starrocks"]
        schema_table += f"# Table: {db_name}.{obj.table.table_name}" if ds.type not in no_schema_types and db_name else f"# Table: {obj.table.table_name}"
        table_comment = ''
        if obj.table.custom_comment:
            table_comment = obj.table.custom_comment.strip()
        if not table_comment and obj.table.table_comment:
            table_comment = obj.table.table_comment.strip()
        if table_comment == '':
            schema_table += '\n[\n'
        else:
            schema_table += f", {table_comment}\n[\n"

        fields_info = []
        if obj.fields:
            field_list = []
            for field in obj.fields:
                field_comment = ''
                if field.custom_comment:
                    field_comment = field.custom_comment.strip()
                fields_info.append({
                    "field_name": field.field_name,
                    "field_comment": (field.field_comment or '').strip(),
                    "custom_comment": (field.custom_comment or '').strip()
                })
                if field_comment == '':
                    field_list.append(f"({field.field_name}:{field.field_type})")
                else:
                    field_list.append(f"({field.field_name}:{field.field_type}, {field_comment})")
            schema_table += ",\n".join(field_list)
        schema_table += '\n]\n'

        t_obj = {"id": obj.table.id, "table_name": obj.table.table_name, "schema_table": schema_table,
                 "embedding": obj.table.embedding, "table_comment": table_comment, "fields": fields_info}
        tables.append(t_obj)
        all_tables.append(t_obj)

    # 如果没有符合过滤条件的表，直接返回
    if not tables:
        return schema_str, []

    # 执行表 embedding 匹配
    if embedding and config is None:
        config = load_embedding_config(session)
    if embedding and tables and config.table_enabled:
        candidate_count = len(tables)
        try:
            tables = calc_table_embedding(tables, question, session=session, oid=current_user.oid,
                                          keywords=keywords, config=config, retrieval_question=retrieval_question)
            SQLBotLogUtil.info(
                f"[embedding] stage=table ds_id={ds.id} action=selection_result vector_enabled=True "
                f"candidate_count={candidate_count} result_count={len(tables)} "
                f"limit={config.table_count} keyword_enabled={config.keyword_enabled} "
                f"alpha={config.table_alpha}"
            )
        except ValueError as e:
            # LLM 判断意图不是查数据或关键词提取失败
            return str(e), []
    elif embedding:
        SQLBotLogUtil.info(
            f"[embedding] stage=table ds_id={ds.id} action=skip reason=disabled "
            f"candidate_count={len(tables)} result_count={len(tables)}"
        )
    # splice schema
    if tables:
        for s in tables:
            schema_str += s.get('schema_table')
            table_name_list.append(s.get('table_name'))

    # Complete one-hop relations only inside the original selected/authorized
    # candidate and column set. Graph identifiers may be strings or integers.
    if tables and ds.table_relation:
        eligible = {str(table['id']): table for table in all_tables}
        selected = {str(table['id']) for table in tables}
        visible_fields = {
            (str(obj.table.id), str(field.id)): field.field_name
            for obj in table_objs if str(obj.table.id) in eligible
            for field in (obj.fields or [])
        }
        relations = []
        for relation in ds.table_relation:
            if relation.get('shape') != 'edge':
                continue
            source, target = relation.get('source', {}), relation.get('target', {})
            source_id, target_id = str(source.get('cell')), str(target.get('cell'))
            source_key = (source_id, str(source.get('port')))
            target_key = (target_id, str(target.get('port')))
            if (source_id in eligible and target_id in eligible
                    and (source_id in selected or target_id in selected)
                    and source_key in visible_fields and target_key in visible_fields):
                relations.append((source_key, target_key))
        related = {key[0] for relation in relations for key in relation}
        for table_id, table in eligible.items():
            if table_id in related - selected:
                schema_str += table['schema_table']
                table_name_list.append(table['table_name'])
        if relations:
            schema_str += '【Foreign keys】\n'
            for source, target in relations:
                schema_str += (f"{eligible[source[0]]['table_name']}.{visible_fields[source]}="
                               f"{eligible[target[0]]['table_name']}.{visible_fields[target]}\n")

    return schema_str, table_name_list


@cache(namespace=CacheNamespace.AUTH_INFO, cacheName=CacheName.DS_ID_LIST, keyExpression="oid")
async def get_ws_ds(session, oid) -> list:
    stmt = select(CoreDatasource.id).distinct().where(CoreDatasource.oid == oid)
    db_list = session.exec(stmt).all()
    return db_list


@clear_cache(namespace=CacheNamespace.AUTH_INFO, cacheName=CacheName.DS_ID_LIST, keyExpression="oid")
async def clear_ws_ds_cache(oid):
    SQLBotLogUtil.info(f"ds cache for ws [{oid}] has been cleaned")
