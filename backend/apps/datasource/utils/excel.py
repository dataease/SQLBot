from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import partial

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


def _preview_records(df: pd.DataFrame) -> list[dict]:
    # JSON cannot represent infinities as numbers. Keep their sign visible in
    # the preview while continuing to represent empty cells as null.
    records = df.to_dict(orient="records")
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


def _preview_sheet(read_sheet, sheet_name: str, max_rows: int, *, csv: bool = False):
    # Keep integer columns with blanks out of float64 before serialization.
    df = read_sheet(dtype_backend="numpy_nullable")
    preview = df.head(max_rows).copy()
    # Pandas treats literal text such as "NA" as missing. A column containing
    # only these tokens and blanks can even be inferred as an empty integer.
    missing = {
        col
        for col, values in preview.items()
        if values.isna().all() and df[col].isna().all()
    }
    # CSV chunks can combine into object after earlier chunks have already
    # converted text like "001" to 1, even when the preview has no blanks.
    mixed = {col for col, values in preview.items() if csv and values.dtype == object}
    text = {
        col
        for col, values in preview.items()
        if (
            isinstance(values.dtype, (pd.StringDtype, pd.BooleanDtype))
            or values.dtype == object
        )
        and values.isna().any()
    }
    candidates = missing | text | mixed
    if candidates and len(df):
        # Only fully missing columns need values beyond the preview to infer their type.
        literals = read_sheet(
            usecols=lambda col: col in candidates,
            nrows=None if missing else len(preview),
            # Keep native Excel booleans distinct from text such as "TRUE".
            dtype={
                col: object
                if isinstance(df[col].dtype, pd.BooleanDtype) or df[col].dtype == object
                else "string"
                for col in candidates
            },
            keep_default_na=False,
            na_values=[""],
        )
        for col in literals:
            values = literals[col].head(len(preview))
            # Preserve inferred booleans when the missing cells really are blank.
            if (
                col in mixed
                or (col in missing and literals[col].notna().any())
                or (preview[col].isna() & values.notna()).any()
            ):
                preview[col] = values
    return {
        "sheetName": sheet_name,
        "fields": [
            {"fieldName": col, "fieldType": infer_field_type(preview[col].dtype)}
            for col in preview.columns
        ],
        "data": _preview_records(preview),
        "rows": len(df),
    }


def parse_excel_preview(save_path: str, max_rows: int = 10):
    if is_csv_file(save_path):
        read_csv = partial(pd.read_csv, save_path, engine="c")
        return [_preview_sheet(read_csv, "Sheet1", max_rows, csv=True)]
    with pd.ExcelFile(save_path, engine="calamine") as workbook:
        return [
            _preview_sheet(partial(workbook.parse, sheet_name), sheet_name, max_rows)
            for sheet_name in workbook.sheet_names
        ]
