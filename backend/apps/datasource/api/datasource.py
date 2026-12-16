from apps.datasource.crud.embedding_state import invalidate_metadata
from common.utils.embedding_threads import run_save_table_embeddings, run_save_ds_embeddings
import asyncio
import hashlib
import io
import json
import os
import traceback
import uuid
import re
from io import StringIO
from typing import List
from urllib.parse import quote

import pandas as pd
from fastapi import APIRouter, File, UploadFile, HTTPException, Path
from fastapi.responses import StreamingResponse
from psycopg2 import sql
from sqlalchemy import and_

from apps.db.db import get_schema
from apps.db.engine import get_engine_conn
from apps.swagger.i18n import PLACEHOLDER_PREFIX
from apps.system.schemas.permission import SqlbotPermission, require_permissions
from common.audit.models.log_model import OperationType, OperationModules
from common.audit.schemas.logger_decorator import LogConfig, system_log
from common.core.config import settings
from common.core.deps import SessionDep, CurrentUser, Trans
from common.utils.utils import SQLBotLogUtil, safe_upload_name
from ..crud.datasource import get_datasource_list, check_status, create_ds, update_ds, delete_ds, getTables, getFields, \
    update_table_and_fields, getTablesByDs, chooseTables, preview, updateTable, updateField, get_ds, fieldEnum, \
    check_status_by_id, sync_single_fields, seal_browser_configuration
from ..crud.field import get_fields_by_table_id
from ..crud.table import get_tables_by_ds_id
from ..models.datasource import CoreDatasource, CreateDatasource, TableObj, CoreTable, CoreField, FieldObj, \
    TableSchemaResponse, ColumnSchemaResponse, PreviewResponse, ImportRequest
from ..utils.excel import is_csv_file, parse_excel_preview, read_import_dataframe
from ..utils.utils import (
    DatasourceConfigurationError, DatasourceKeyError, aes_decrypt, parse_configuration,
)

router = APIRouter(tags=["Datasource"], prefix="/datasource")
path = settings.EXCEL_PATH


def _excel_upload_path(filename: str, trans) -> str:
    """Resolve a stored Excel file inside EXCEL_PATH (CWE-22, issue #1448).

    `filename` must already be a single path component; this is the second
    barrier that keeps the resolved path inside the upload directory even when
    the host treats another character as a separator.
    """
    base_dir = os.path.realpath(path)
    try:
        save_path = os.path.realpath(os.path.join(base_dir, filename))
        inside = os.path.commonpath([save_path, base_dir]) == base_dir
    except ValueError:  # embedded NUL, different drives or malformed path
        inside = False
        save_path = ""
    if not inside or save_path == base_dir:
        raise HTTPException(400, trans('i18n_ds_invalid_file_path'))
    return save_path


def _safe_datasource(ds: CoreDatasource) -> dict:
    return ds.model_dump(exclude={"configuration"})


def _browser_configuration(session: SessionDep, user: CurrentUser, trans: Trans, ds: CoreDatasource):
    previous = None
    if ds.id:
        saved = get_ds(session, ds.id)
        if saved is None or saved.oid != user.oid:
            raise HTTPException(404, trans('i18n_ds_invalid'))
        if saved.type == ds.type:
            previous = saved.configuration
    try:
        ds.configuration = seal_browser_configuration(ds.configuration, previous)
    except DatasourceConfigurationError:
        raise HTTPException(400, trans('i18n_ds_invalid')) from None
    except DatasourceKeyError:
        raise HTTPException(503, trans('i18n_ds_storage_unavailable')) from None


@router.get("/ws/{oid}", include_in_schema=False)
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def query_by_oid(session: SessionDep, user: CurrentUser, oid: int):
    return [_safe_datasource(ds) for ds in get_datasource_list(session=session, user=user, oid=oid)]


@router.get("/list", response_model=List[CoreDatasource], response_model_exclude={"__all__": {"configuration"}}, summary=f"{PLACEHOLDER_PREFIX}ds_list",
            description=f"{PLACEHOLDER_PREFIX}ds_list_description")
async def datasource_list(session: SessionDep, user: CurrentUser):
    return [_safe_datasource(ds) for ds in get_datasource_list(session=session, user=user)]


@router.post("/get/{id}", response_model=CoreDatasource, summary=f"{PLACEHOLDER_PREFIX}ds_get")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], keyExpression="id", type='ds'))
async def get_datasource(session: SessionDep, user: CurrentUser, trans: Trans, id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    ds = get_ds(session, id)
    if ds is None or ds.oid != user.oid:
        raise HTTPException(404, trans('i18n_ds_invalid'))
    result = _safe_datasource(ds)
    if ds.configuration:
        try:
            configuration = parse_configuration(aes_decrypt(ds.configuration))
        except (DatasourceKeyError, DatasourceConfigurationError):
            raise HTTPException(503, trans('i18n_ds_storage_unavailable')) from None
        editable_fields = {
            "host", "port", "username", "database", "dbSchema", "filename", "sheets",
            "mode", "timeout", "lowVersion", "ssl", "poolSize", "engine", "extraJdbc",
            "kerberosMode", "kerberosPrincipal", "kerberosService", "kerberosHost",
        }
        editable = {field: configuration[field] for field in editable_fields if field in configuration}
        editable["kerberosConfigured"] = bool(configuration.get("kerberosConf") and configuration.get("kerberosKeytab"))
        result["configuration"] = json.dumps(editable)
    return result


@router.post("/check", response_model=bool, summary=f"{PLACEHOLDER_PREFIX}ds_check")
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def check(session: SessionDep, trans: Trans, user: CurrentUser, ds: CoreDatasource):
    _browser_configuration(session, user, trans, ds)
    def inner():
        return check_status(session, trans, ds, True)

    return await asyncio.to_thread(inner)


@router.get("/check/{ds_id}", response_model=bool, summary=f"{PLACEHOLDER_PREFIX}ds_check")
@require_permissions(permission=SqlbotPermission(type='ds', keyExpression="ds_id"))
async def check_by_id(session: SessionDep, trans: Trans,
                      ds_id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    def inner():
        return check_status_by_id(session, trans, ds_id, True)

    return await asyncio.to_thread(inner)


@router.post("/add", response_model=CoreDatasource, response_model_exclude={"configuration"}, summary=f"{PLACEHOLDER_PREFIX}ds_add")
@system_log(LogConfig(operation_type=OperationType.CREATE, module=OperationModules.DATASOURCE, result_id_expr="id"))
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def add(session: SessionDep, trans: Trans, user: CurrentUser, ds: CreateDatasource):
    try:
        return _safe_datasource(await create_ds(session, trans, user, ds))
    except DatasourceConfigurationError:
        raise HTTPException(400, trans('i18n_ds_invalid')) from None
    except DatasourceKeyError:
        raise HTTPException(503, trans('i18n_ds_storage_unavailable')) from None


@router.post("/chooseTables/{id}", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_choose_tables")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="id"))
async def choose_tables(session: SessionDep, trans: Trans, tables: List[CoreTable],
                        id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    def inner():
        chooseTables(session, trans, id, tables)

    await asyncio.to_thread(inner)


@router.post("/update", response_model=CoreDatasource, response_model_exclude={"configuration"}, summary=f"{PLACEHOLDER_PREFIX}ds_update")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="ds.id"))
@system_log(
    LogConfig(operation_type=OperationType.UPDATE, module=OperationModules.DATASOURCE, resource_id_expr="ds.id"))
async def update(session: SessionDep, trans: Trans, user: CurrentUser, ds: CoreDatasource):
    def inner():
        try:
            return _safe_datasource(update_ds(session, trans, user, ds))
        except DatasourceConfigurationError:
            raise HTTPException(400, trans('i18n_ds_invalid')) from None
        except DatasourceKeyError:
            raise HTTPException(503, trans('i18n_ds_storage_unavailable')) from None

    return await asyncio.to_thread(inner)


@router.post("/delete/{id}/{name}", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_delete")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="id"))
@system_log(LogConfig(operation_type=OperationType.DELETE, module=OperationModules.DATASOURCE, resource_id_expr="id",
                      ))
async def delete(session: SessionDep, id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id"), name: str = None):
    return await delete_ds(session, id)


@router.post("/getTables/{id}", response_model=List[TableSchemaResponse], summary=f"{PLACEHOLDER_PREFIX}ds_get_tables")
@require_permissions(permission=SqlbotPermission(type='ds', keyExpression="id"))
async def get_tables(session: SessionDep, id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    return await asyncio.to_thread(getTables, session, id)


@router.post("/getTablesByConf", response_model=List[TableSchemaResponse], summary=f"{PLACEHOLDER_PREFIX}ds_get_tables")
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def get_tables_by_conf(session: SessionDep, trans: Trans, user: CurrentUser, ds: CoreDatasource):
    _browser_configuration(session, user, trans, ds)
    try:
        def inner():
            return getTablesByDs(session, ds)

        return await asyncio.to_thread(inner)
    except Exception as e:
        # check ds status
        def inner():
            return check_status(session, trans, ds, True)

        status = await asyncio.to_thread(inner)
        if status:
            SQLBotLogUtil.error(f"get table failed: {e}")
            raise HTTPException(status_code=500, detail=f'Get table Failed: {e.args}')


@router.post("/getSchemaByConf", response_model=List[str], summary=f"{PLACEHOLDER_PREFIX}ds_get_schema")
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def get_schema_by_conf(session: SessionDep, trans: Trans, user: CurrentUser, ds: CoreDatasource):
    _browser_configuration(session, user, trans, ds)
    try:
        def inner():
            return get_schema(ds)

        return await asyncio.to_thread(inner)
    except Exception as e:
        # check ds status
        def inner():
            return check_status(session, trans, ds, True)

        status = await asyncio.to_thread(inner)
        if status:
            SQLBotLogUtil.error(f"get table failed: {e}")
            raise HTTPException(status_code=500, detail=f'Get table Failed: {e.args}')


@router.post("/getFields/{id}/{table_name}", response_model=List[ColumnSchemaResponse],
             summary=f"{PLACEHOLDER_PREFIX}ds_get_fields")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="id"))
async def get_fields(session: SessionDep,
                     id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id"),
                     table_name: str = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_table_name")):
    return await asyncio.to_thread(getFields, session, id, table_name)


@router.post("/syncFields/{ds_id}/{id}", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_sync_fields")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="ds_id"))
async def sync_fields(session: SessionDep, trans: Trans,
                      ds_id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id"),
                      id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_table_id")):
    return await asyncio.to_thread(sync_single_fields, session, trans, ds_id, id)


from pydantic import BaseModel


class TestObj(BaseModel):
    sql: str = None


# not used, just do test
""" @router.post("/execSql/{id}", include_in_schema=False)
async def exec_sql(session: SessionDep, id: int, obj: TestObj):
    def inner():
        data = execSql(session, id, obj.sql)
        try:
            data_obj = data.get('data')
            # print(orjson.dumps(data, option=orjson.OPT_NON_STR_KEYS).decode())
            print(orjson.dumps(data_obj).decode())
        except Exception:
            traceback.print_exc()

        return data

    return await asyncio.to_thread(inner) """


@router.post("/tableList/{id}", response_model=List[CoreTable], summary=f"{PLACEHOLDER_PREFIX}ds_table_list")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="id"))
async def table_list(session: SessionDep, id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    return get_tables_by_ds_id(session, id)


@router.post("/fieldList/{ds_id}/{id}", response_model=List[CoreField], summary=f"{PLACEHOLDER_PREFIX}ds_field_list")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="ds_id"))
async def field_list(session: SessionDep, field: FieldObj,
                     ds_id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id"),
                     id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_table_id")):
    return get_fields_by_table_id(session, ds_id, id, field)


# @router.post("/editLocalComment", include_in_schema=False)
# @require_permissions(permission=SqlbotPermission(role=['ws_admin']))
# async def edit_local(session: SessionDep, data: TableObj):
#     update_table_and_fields(session, data)


@router.post("/editTable", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_edit_table")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="table.ds_id"))
async def edit_table(session: SessionDep, table: CoreTable):
    updateTable(session, table)


@router.post("/editField", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_edit_field")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="field.ds_id"))
async def edit_field(session: SessionDep, field: CoreField):
    updateField(session, field)


@router.post("/previewData/{id}", response_model=PreviewResponse, summary=f"{PLACEHOLDER_PREFIX}ds_preview_data")
@require_permissions(permission=SqlbotPermission(type='ds', keyExpression="id"))
async def preview_data(session: SessionDep, trans: Trans, current_user: CurrentUser, data: TableObj,
                       id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    def inner():
        try:
            return preview(session, current_user, id, data)
        except Exception as e:
            ds = session.query(CoreDatasource).filter(CoreDatasource.id == id).first()
            # check ds status
            status = check_status(session, trans, ds, True)
            if status:
                SQLBotLogUtil.error(f"Preview failed: {e}")
                raise HTTPException(status_code=500, detail=f'Preview Failed: {e.args}')

    return await asyncio.to_thread(inner)


# not used
@router.post("/fieldEnum/{ds_id}/{id}", include_in_schema=False)
@require_permissions(permission=SqlbotPermission(type='ds', keyExpression="ds_id"))
async def field_enum(session: SessionDep, ds_id: int, id: int):
    def inner():
        return fieldEnum(session, ds_id, id)

    return await asyncio.to_thread(inner)


# @router.post("/uploadExcel")
# async def upload_excel(session: SessionDep, file: UploadFile = File(...)):
#     ALLOWED_EXTENSIONS = {"xlsx", "xls", "csv"}
#     if not file.filename.lower().endswith(tuple(ALLOWED_EXTENSIONS)):
#         raise HTTPException(400, "Only support .xlsx/.xls/.csv")
#
#     os.makedirs(path, exist_ok=True)
#     filename = f"{file.filename.split('.')[0]}_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}.{file.filename.split('.')[1]}"
#     save_path = os.path.join(path, filename)
#     with open(save_path, "wb") as f:
#         f.write(await file.read())
#
#     def inner():
#         sheets = []
#         with get_data_engine() as conn:
#             if filename.endswith(".csv"):
#                 df = pd.read_csv(save_path, engine='c')
#                 tableName = f"sheet1_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}"
#                 sheets.append({"tableName": tableName, "tableComment": ""})
#                 column_len = len(df.dtypes)
#                 fields = []
#                 for i in range(column_len):
#                     # build fields
#                     fields.append({"name": df.columns[i], "type": str(df.dtypes[i]), "relType": ""})
#                 # create table
#                 create_table(conn, tableName, fields)
#
#                 data = [
#                     {df.columns[i]: None if pd.isna(row[i]) else (int(row[i]) if "int" in str(df.dtypes[i]) else row[i])
#                      for i in range(len(row))}
#                     for row in df.values
#                 ]
#                 # insert data
#                 insert_data(conn, tableName, fields, data)
#             else:
#                 excel_engine = 'xlrd' if filename.endswith(".xls") else 'openpyxl'
#                 df_sheets = pd.read_excel(save_path, sheet_name=None, engine=excel_engine)
#                 # build columns and data to insert db
#                 for sheet_name, df in df_sheets.items():
#                     tableName = f"{sheet_name}_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}"
#                     sheets.append({"tableName": tableName, "tableComment": ""})
#                     column_len = len(df.dtypes)
#                     fields = []
#                     for i in range(column_len):
#                         # build fields
#                         fields.append({"name": df.columns[i], "type": str(df.dtypes[i]), "relType": ""})
#                     # create table
#                     create_table(conn, tableName, fields)
#
#                     data = [
#                         {df.columns[i]: None if pd.isna(row[i]) else (
#                             int(row[i]) if "int" in str(df.dtypes[i]) else row[i])
#                          for i in range(len(row))}
#                         for row in df.values
#                     ]
#                     # insert data
#                     insert_data(conn, tableName, fields, data)
#
#         os.remove(save_path)
#         return {"filename": filename, "sheets": sheets}
#
#     return await asyncio.to_thread(inner)


# deprecated
@router.post("/uploadExcel", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_upload_excel")
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def upload_excel(trans: Trans, session: SessionDep,
                       file: UploadFile = File(..., description=f"{PLACEHOLDER_PREFIX}ds_excel")):
    ALLOWED_EXTENSIONS = {".xlsx", ".xls", ".csv"}
    if not file.filename.lower().endswith(tuple(ALLOWED_EXTENSIONS)):
        raise HTTPException(400, trans('i18n_ds_unsupported_file_format'))

    file_name = safe_upload_name(file.filename)
    if not file_name:
        raise HTTPException(400, trans('i18n_ds_invalid_file_path'))

    os.makedirs(path, exist_ok=True)
    name_root, name_ext = os.path.splitext(file_name)
    filename = f"{name_root}_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}{name_ext}"
    save_path = _excel_upload_path(filename, trans)
    with open(save_path, "wb") as f:
        f.write(await file.read())

    def inner():
        sheets = []
        engine = get_engine_conn()
        if is_csv_file(filename):
            df = pd.read_csv(save_path, engine='c')
            tableName = f"sheet1_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}"
            sheets.append({"tableName": tableName, "tableComment": ""})
            insert_pg(df, tableName, engine)
        else:
            sheet_names = pd.ExcelFile(save_path).sheet_names
            for sheet_name in sheet_names:
                tableName = f"{sheet_name}_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}"
                sheets.append({"tableName": tableName, "tableComment": ""})
                # df_temp = pd.read_excel(save_path, nrows=5)
                # non_empty_cols = df_temp.columns[df_temp.notna().any()].tolist()
                df = pd.read_excel(save_path, sheet_name=sheet_name, engine='calamine')
                insert_pg(df, tableName, engine)

        # os.remove(save_path)
        return {"filename": filename, "sheets": sheets}

    return await asyncio.to_thread(inner)


def insert_pg(df, tableName, engine):
    # fix field type
    for i in range(len(df.dtypes)):
        if str(df.dtypes[i]) == 'uint64':
            df[str(df.columns[i])] = df[str(df.columns[i])].astype('string')

    conn = engine.raw_connection()
    cursor = conn.cursor()
    try:
        df.to_sql(
            tableName,
            engine,
            if_exists='replace',
            index=False
        )
        # trans csv
        output = StringIO()
        df.to_csv(output, sep='\t', header=False, index=False)
        # output.seek(0)

        # pg copy
        query = sql.SQL("COPY {} FROM STDIN WITH CSV DELIMITER E'\t'").format(
            sql.Identifier(tableName)
        )
        cursor.copy_expert(sql=query.as_string(cursor.connection), file=output)
        conn.commit()
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(400, str(e))
    finally:
        cursor.close()
        conn.close()


t_sheet = "数据表列表"
t_s_col = "Sheet名称"
t_n_col = "表名"
t_c_col = "表备注"
t_comment_snapshot = "__sqlbot_impala_comment_v1"
f_n_col = "字段名"
f_c_col = "字段备注"


def _comment_snapshot(ds_id, name, comment):
    # Bind the exported text to the original table, even if rows are reordered.
    value = json.dumps([ds_id, name, comment or ''], ensure_ascii=False)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


@router.get("/exportDsSchema/{id}", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_export_ds_schema")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="id"))
async def export_ds_schema(session: SessionDep, id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id")):
    # {
    #     'sheet':'', sheet name
    #     'c1_h':'', column1 column name
    #     'c2_h':'', column2 column name
    #     'c1':[], column1 data
    #     'c2':[], column2 data
    # }
    def inner():
        if id == 0:  # download template
            file_name = '批量上传备注'
            df_list = [
                {'sheet': t_sheet, 'c0_h': t_s_col, 'c1_h': t_n_col, 'c2_h': t_c_col, 'c0': ["数据表1", "数据表2"],
                 'c1': ["user", "score"],
                 'c2': ["用来存放用户信息的数据表", "用来存放用户课程信息的数据表"]},
                {'sheet': '数据表1', 'c1_h': f_n_col, 'c2_h': f_c_col, 'c1': ["id", "name"],
                 'c2': ["用户id", "用户姓名"]},
                {'sheet': '数据表2', 'c1_h': f_n_col, 'c2_h': f_c_col, 'c1': ["course", "user_id", "score"],
                 'c2': ["课程名称", "用户ID", "课程得分"]},
            ]
        else:
            ds = session.query(CoreDatasource).filter(CoreDatasource.id == id).first()
            file_name = ds.name
            tables = session.query(CoreTable).filter(CoreTable.ds_id == id).order_by(
                CoreTable.table_name.asc()).all()
            if len(tables) == 0:
                raise HTTPException(400, "No tables")

            df_list = []
            df1 = {'sheet': t_sheet, 'c0_h': t_s_col, 'c1_h': t_n_col, 'c2_h': t_c_col, 'c0': [], 'c1': [], 'c2': []}
            df_list.append(df1)
            for index, table in enumerate(tables):
                df1['c0'].append(f"Sheet{index}")
                df1['c1'].append(table.table_name)
                comment = table.custom_comment
                if ds.type == 'impala' and not (comment or '').strip():
                    comment = table.table_comment
                df1['c2'].append(comment)

                fields = session.query(CoreField).filter(CoreField.table_id == table.id).order_by(
                    CoreField.field_index.asc()).all()
                df_fields = {'sheet': f"Sheet{index}", 'c1_h': f_n_col, 'c2_h': f_c_col, 'c1': [], 'c2': []}
                for field in fields:
                    df_fields['c1'].append(field.field_name)
                    df_fields['c2'].append(field.custom_comment)
                df_list.append(df_fields)

        # build dataframe and export
        output = io.BytesIO()

        # Metadata is text, including comments that begin with '='.
        with pd.ExcelWriter(output, engine='xlsxwriter',
                            engine_kwargs={'options': {'strings_to_formulas': False}}) as writer:
            for index, df in enumerate(df_list):
                if index == 0:
                    columns = {df['c0_h']: df['c0'], df['c1_h']: df['c1'], df['c2_h']: df['c2']}
                    if id and ds.type == 'impala':
                        columns[t_comment_snapshot] = [
                            _comment_snapshot(id, name, text)
                            for name, text in zip(df['c1'], df['c2'], strict=True)
                        ]
                    pd.DataFrame(columns).to_excel(writer, sheet_name=df['sheet'], index=False)
                    if t_comment_snapshot in columns:
                        writer.sheets[df['sheet']].set_column(3, 3, None, None, {'hidden': True})
                else:
                    pd.DataFrame({df['c1_h']: df['c1'], df['c2_h']: df['c2']}).to_excel(writer, sheet_name=df['sheet'],
                                                                                        index=False)

        output.seek(0)

        filename = f'{file_name}.xlsx'
        encoded_filename = quote(filename)
        return io.BytesIO(output.getvalue())

    # headers = {
    #     'Content-Disposition': f"attachment; filename*=UTF-8''{encoded_filename}"
    # }

    result = await asyncio.to_thread(inner)
    return StreamingResponse(
        result,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


@router.post("/uploadDsSchema/{id}", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_upload_ds_schema")
@require_permissions(permission=SqlbotPermission(role=['ws_admin'], type='ds', keyExpression="id"))
async def upload_ds_schema(trans: Trans, session: SessionDep,
                           id: int = Path(..., description=f"{PLACEHOLDER_PREFIX}ds_id"),
                           file: UploadFile = File(...)):
    ALLOWED_EXTENSIONS = {"xlsx", "xls"}
    if not file.filename.lower().endswith(tuple(ALLOWED_EXTENSIONS)):
        raise HTTPException(400, trans('i18n_ds_unsupported_file_format'))

    try:
        contents = await file.read()
        excel_file = io.BytesIO(contents)

        sheet_names = pd.ExcelFile(excel_file, engine="openpyxl").sheet_names

        excel_file.seek(0)

        field_sheets = []
        table_sheet = None  # []
        for sheet in sheet_names:
            # Schema identifiers are text, even when Excel stores numeric cells.
            df = pd.read_excel(
                excel_file, sheet_name=sheet, engine="openpyxl", dtype=str, keep_default_na=False
            )
            if sheet == t_sheet:
                table_sheet = df.where(pd.notnull(df), None).to_dict(orient="records")
            else:
                field_sheets.append(
                    {'sheet_name': sheet, 'data': df.where(pd.notnull(df), None).to_dict(orient="records")})

        # print(field_sheets)

        # sheet table mapping
        sheet_table_map = {}

        changed_ids = []
        if table_sheet:
            names = [table[t_n_col] for table in table_sheet]
            records = session.query(CoreTable).filter(
                CoreTable.ds_id == id, CoreTable.table_name.in_(names)).all()
            changed_ids = [row.id for row in records]
            invalidate_metadata(session, id, changed_ids)

            by_name = {row.table_name: row for row in records}
            ds_type = session.query(CoreDatasource.type).filter(CoreDatasource.id == id).scalar()
            for table in table_sheet:
                sheet_table_map[table[t_s_col]] = table[t_n_col]
                record = by_name.get(table[t_n_col])
                if record is None:
                    continue
                if ds_type == 'impala':
                    # The source or a manual override may have changed since export.
                    if table.get(t_comment_snapshot) == _comment_snapshot(id, record.table_name, table[t_c_col]):
                        continue
                    # Also accept older three-column exports and hand-written templates.
                    if not (record.custom_comment or '').strip() and table[t_c_col] == record.table_comment:
                        continue
                record.custom_comment = table[t_c_col]

        # update field comment
        if field_sheets and len(field_sheets) > 0:
            for fields in field_sheets:
                if len(fields['data']) > 0:
                    # get table id
                    table_name = sheet_table_map.get(fields['sheet_name'])
                    table = session.query(CoreTable).filter(
                        and_(CoreTable.ds_id == id, CoreTable.table_name == table_name)).first()
                    if table:
                        for field in fields['data']:
                            session.query(CoreField).filter(
                                and_(CoreField.ds_id == id,
                                     CoreField.table_id == table.id,
                                     CoreField.field_name == field[f_n_col])).update(
                                {'custom_comment': field[f_c_col]})
        session.commit()
        run_save_table_embeddings(changed_ids)
        run_save_ds_embeddings([id])

        return True
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=500, detail=f"Parse Excel Failed: {str(e)}")


@router.post("/parseExcel", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_parse_excel")
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def parse_excel(trans: Trans, file: UploadFile = File(..., description=f"{PLACEHOLDER_PREFIX}ds_excel")):
    ALLOWED_EXTENSIONS = {".xlsx", ".xls", ".csv"}
    if not file.filename.lower().endswith(tuple(ALLOWED_EXTENSIONS)):
        raise HTTPException(400, trans('i18n_ds_unsupported_file_format'))

    file_name = safe_upload_name(file.filename)
    if not file_name:
        raise HTTPException(400, trans('i18n_ds_invalid_file_path'))

    os.makedirs(path, exist_ok=True)
    name_root, name_ext = os.path.splitext(file_name)
    filename = f"{name_root}_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}{name_ext}"
    save_path = _excel_upload_path(filename, trans)
    with open(save_path, "wb") as f:
        f.write(await file.read())

    def inner():
        sheets_data = parse_excel_preview(save_path)
        return {
            "filePath": filename,
            "data": sheets_data
        }

    return await asyncio.to_thread(inner)


@router.post("/importToDb", response_model=None, summary=f"{PLACEHOLDER_PREFIX}ds_import_to_db")
@require_permissions(permission=SqlbotPermission(role=['ws_admin']))
async def import_to_db(session: SessionDep, trans: Trans, import_req: ImportRequest):
    # filePath comes from the client; it must resolve to a file inside the
    # upload directory to prevent path traversal (CWE-22).
    base_dir = os.path.realpath(path)
    try:
        save_path = os.path.realpath(os.path.join(base_dir, import_req.filePath))
    except ValueError:  # e.g. an embedded null byte
        raise HTTPException(400, trans('i18n_ds_invalid_file_path'))
    if save_path == base_dir or os.path.commonpath([save_path, base_dir]) != base_dir:
        raise HTTPException(400, trans('i18n_ds_invalid_file_path'))
    if not os.path.exists(save_path):
        raise HTTPException(400, "File not found")

    def inner():
        engine = get_engine_conn()
        results = []

        for sheet_info in import_req.sheets:
            sheet_name = sheet_info.sheetName
            table_name = f"excel_{filter_string(sheet_name).encode('utf-8')[:46].decode('utf-8', errors='ignore')}_{hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:10]}"
            fields = sheet_info.fields

            field_mapping = {f.fieldName: f.fieldType for f in fields}
            try:
                df = read_import_dataframe(save_path, sheet_name, field_mapping)
                if is_csv_file(save_path):
                    sheet_name = "Sheet1"
            except Exception as e:
                raise HTTPException(500, f"{trans('i18n_ds_upload_error')}: {str(e)}")

            max_identifier_len = 63
            for col in df.columns:
                col_bytes = str(col).encode('utf-8')
                if len(col_bytes) > max_identifier_len:
                    raise HTTPException(
                        400,
                        f"{trans('i18n_ds_upload_error')}: "
                        f"Sheet [{sheet_name}] column name '{col}' exceeds "
                        f"{max_identifier_len} bytes (actual: {len(col_bytes)} bytes)"
                    )

            conn = engine.raw_connection()
            cursor = conn.cursor()
            try:
                df.to_sql(
                    table_name,
                    engine,
                    if_exists='replace',
                    index=False
                )
                output = StringIO()
                df.to_csv(output, sep='\t', header=False, index=False, na_rep='\\N')

                query = sql.SQL("COPY {} FROM STDIN WITH CSV DELIMITER E'\t' NULL '\\N'").format(
                    sql.Identifier(table_name)
                )
                cursor.copy_expert(sql=query.as_string(cursor.connection), file=output)
                conn.commit()
                results.append({
                    "sheetName": sheet_name,
                    "tableName": table_name,
                    "tableComment": "",
                    "rows": len(df)
                })
            except Exception as e:
                raise HTTPException(500, f"Insert data failed for {table_name}: {str(e)}")
            finally:
                cursor.close()
                conn.close()

        return {"filename": import_req.filePath, "sheets": results}

    return await asyncio.to_thread(inner)


# only allow chinese, a-z, A-Z, 0-9
def filter_string(text):
    pattern = r'[^\u4e00-\u9fa5a-zA-Z0-9]'
    return re.sub(pattern, '', text)
