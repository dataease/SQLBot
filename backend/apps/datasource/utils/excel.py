from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import pandas as pd

FIELD_TYPE_MAP = {
    'Int64': 'int',
    'Float64': 'float',
    'int64': 'int',
    'int32': 'int',
    'float64': 'float',
    'float32': 'float',
    'datetime64': 'datetime',
    'datetime64[ns]': 'datetime',
    'object': 'string',
    'string': 'string',
    'bool': 'string',
}

USER_TYPE_TO_PANDAS = {
    'int': 'int64',
    'float': 'float64',
    'datetime': 'datetime64[ns]',
    'string': 'string',
}


def is_csv_file(file_path: str) -> bool:
    return file_path.lower().endswith(".csv")


def infer_field_type(dtype) -> str:
    dtype_str = str(dtype)
    return FIELD_TYPE_MAP.get(dtype_str, 'string')


def _round_import_integer(value):
    """Round explicitly selected integer values without a float intermediate."""
    if pd.isna(value) or (isinstance(value, str) and not value.strip()):
        return pd.NA
    if isinstance(value, bool):
        return int(value)
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('Invalid numeric value for integer field') from exc
    if not number.is_finite():
        raise ValueError('Integer fields require finite numeric values')
    rounded = number.to_integral_value(rounding=ROUND_HALF_UP)
    if rounded < -(2 ** 63) or rounded > 2 ** 63 - 1:
        raise ValueError('Rounded value is outside the signed 64-bit integer range')
    return int(rounded)


def read_import_dataframe(save_path: str, sheet_name: str, field_mapping: dict):
    """Read stored cell values; round only columns explicitly selected as integers."""
    dtype_dict = {
        column: 'object' if field_type == 'int' else USER_TYPE_TO_PANDAS.get(field_type, 'string')
        for column, field_type in field_mapping.items()
    }
    text_columns = [column for column, field_type in field_mapping.items() if field_type == 'string']
    if is_csv_file(save_path):
        # The CSV parser cannot read datetime64 dtypes directly.
        datetime_columns = [column for column, field_type in field_mapping.items() if field_type == 'datetime']
        for column in datetime_columns:
            dtype_dict[column] = 'string'
        for column in text_columns:
            del dtype_dict[column]
        # CSV converters bypass pandas' default NA tokens for those columns.
        df = pd.read_csv(
            save_path,
            engine='c',
            dtype=dtype_dict,
            converters=dict.fromkeys(text_columns, lambda value: value if value != '' else pd.NA),
        )
        df = df.astype({column: 'string' for column in text_columns if column in df.columns})
        for column in datetime_columns:
            if column in df.columns:
                df[column] = df[column].astype(USER_TYPE_TO_PANDAS['datetime'])
    else:
        with pd.ExcelFile(save_path, engine='calamine') as workbook:
            df = workbook.parse(sheet_name, dtype=dtype_dict)
            selected_text = [column for column in text_columns if column in df.columns]
            if selected_text:
                # Excel's parser applies the default NA tokens even with a
                # converter. Reparse only text columns with blanks as NA.
                df[selected_text] = workbook.parse(
                    sheet_name,
                    usecols=lambda column: column in selected_text,
                    dtype='string',
                    keep_default_na=False,
                    na_values=[''],
                )[selected_text]
    for column, field_type in field_mapping.items():
        if field_type == 'int' and column in df.columns:
            try:
                # Build a nullable integer array directly: Series.map can coerce
                # large integers plus missing values to lossy float64 values.
                df[column] = pd.array([_round_import_integer(value) for value in df[column]], dtype='Int64')
            except ValueError as exc:
                raise ValueError(f"Column '{column}': {exc}") from exc
    return df


def _preview_records(df: pd.DataFrame, max_rows: int) -> list[dict]:
    # JSON cannot represent infinities as numbers. Keep their sign visible in
    # the preview while continuing to represent empty cells as null.
    records = df.head(max_rows).to_dict(orient='records')
    for record in records:
        for column, value in record.items():
            if pd.isna(value):
                record[column] = None
            elif isinstance(value, int) and abs(value) >= 2**53:
                # JSON numbers outside JavaScript's safe integer range lose digits.
                record[column] = str(value)
            elif isinstance(value, float) and value == float('inf'):
                record[column] = 'Infinity'
            elif isinstance(value, float) and value == float('-inf'):
                record[column] = '-Infinity'
    return records


def parse_excel_preview(save_path: str, max_rows: int = 10):
    sheets_data = []
    if is_csv_file(save_path):
        # Keep integer columns with blanks out of float64 before serialization.
        df = pd.read_csv(save_path, engine='c', dtype_backend='numpy_nullable')
        fields = []
        for col in df.columns:
            fields.append({
                "fieldName": col,
                "fieldType": infer_field_type(df[col].dtype)
            })
        sheets_data.append({
            "sheetName": "Sheet1",
            "fields": fields,
            "data": _preview_records(df, max_rows),
            "rows": len(df)
        })
    else:
        sheet_names = pd.ExcelFile(save_path).sheet_names
        for sheet_name in sheet_names:
            df = pd.read_excel(
                save_path, sheet_name=sheet_name, engine='calamine', dtype_backend='numpy_nullable'
            )
            fields = []
            for col in df.columns:
                fields.append({
                    "fieldName": col,
                    "fieldType": infer_field_type(df[col].dtype)
                })
            sheets_data.append({
                "sheetName": sheet_name,
                "fields": fields,
                "data": _preview_records(df, max_rows),
                "rows": len(df)
            })
    return sheets_data
