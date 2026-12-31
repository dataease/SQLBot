import json

import pandas as pd
import pytest

from apps.datasource.utils.excel import parse_excel_preview, read_import_dataframe


@pytest.fixture(params=["csv", "CSV", "CsV"])
def stored_csv(tmp_path, request):
    path = tmp_path / f"sales_0123456789.{request.param}"
    path.write_text("region,units\nEast,3\nWest,7\n", encoding="utf-8")
    return str(path)


def test_preview_csv_with_any_extension_case(stored_csv):
    [sheet] = parse_excel_preview(stored_csv)
    assert sheet["sheetName"] == "Sheet1"
    assert sheet["rows"] == 2
    assert sheet["data"] == [
        {"region": "East", "units": 3},
        {"region": "West", "units": 7},
    ]


def test_csv_preview_is_json_serializable_with_infinite_values(tmp_path):
    path = tmp_path / "measurements.csv"
    path.write_text(
        "row,reading,label\n1,inf,upper\n2,-Inf,lower\n3,,missing\n4,1.5,finite\n5,2.0,extra\n",
        encoding="utf-8",
    )

    [sheet] = parse_excel_preview(str(path), max_rows=4)
    assert sheet["rows"] == 5
    assert sheet["fields"][1] == {"fieldName": "reading", "fieldType": "float"}
    preview = json.loads(json.dumps(sheet["data"], allow_nan=False))
    assert [row["reading"] for row in preview] == ["Infinity", "-Infinity", None, 1.5]


def test_import_stored_csv_with_any_extension_case(stored_csv):
    frame = read_import_dataframe(
        stored_csv, "Sheet1", {"region": "string", "units": "int"}
    )
    assert frame["region"].tolist() == ["East", "West"]
    assert frame["units"].tolist() == [3, 7]


def test_csv_import_keeps_literal_values_in_explicit_text_columns(tmp_path):
    path = tmp_path / "regions.csv"
    path.write_text(
        "region,code,units,price,created\n"
        "NA,NULL,NA,NA,NA\n"
        "N/A,001,2.5,1.25,2026-11-16\n"
        ",NaN,7,2.5,\n"
        '" NA ",,9,3.5,2026-11-17\n',
        encoding="utf-8",
    )

    frame = read_import_dataframe(
        str(path),
        "Sheet1",
        {
            "region": "string",
            "code": "string",
            "units": "int",
            "price": "float",
            "created": "datetime",
        },
    )

    pd.testing.assert_series_equal(
        frame["region"],
        pd.Series(["NA", "N/A", pd.NA, " NA "], dtype="string", name="region"),
    )
    pd.testing.assert_series_equal(
        frame["code"],
        pd.Series(["NULL", "001", "NaN", pd.NA], dtype="string", name="code"),
    )
    assert frame["units"].tolist() == [pd.NA, 3, 7, 9]
    assert pd.isna(frame.loc[0, "price"])
    assert frame.loc[1, "price"] == 1.25
    assert pd.isna(frame.loc[0, "created"])
    assert frame.loc[1, "created"] == pd.Timestamp("2026-11-16")


def test_excel_reader_preserves_named_sheet(tmp_path):
    path = tmp_path / "sales.CSV.xlsx"
    pd.DataFrame({"units": [3]}).to_excel(path, sheet_name="Sales", index=False)

    [sheet] = parse_excel_preview(str(path))
    assert sheet["sheetName"] == "Sales"
    frame = read_import_dataframe(str(path), "Sales", {"units": "int"})
    assert frame["units"].tolist() == [3]


def test_excel_import_keeps_literal_values_in_explicit_text_columns(tmp_path):
    path = tmp_path / "regions.xlsx"
    pd.DataFrame(
        {
            "region": ["NA", "EU", None, "APAC"],
            "code": ["NULL", "001", "NaN", None],
            "units": ["NA", 2.5, None, 9],
            "price": ["NA", 1.25, None, 3.5],
            "created": ["NA", "2026-11-16", None, "2026-11-17"],
            "inferred": ["NA", 1, None, 2],
        }
    ).to_excel(path, sheet_name="Sales", engine="openpyxl", index=False)

    frame = read_import_dataframe(
        str(path),
        "Sales",
        {
            "region": "string",
            "code": "string",
            "units": "int",
            "price": "float",
            "created": "datetime",
        },
    )

    pd.testing.assert_series_equal(
        frame["region"],
        pd.Series(["NA", "EU", pd.NA, "APAC"], dtype="string", name="region"),
    )
    pd.testing.assert_series_equal(
        frame["code"],
        pd.Series(["NULL", "001", "NaN", pd.NA], dtype="string", name="code"),
    )
    assert frame["units"].tolist() == [pd.NA, 3, pd.NA, 9]
    assert frame["price"].isna().tolist() == [True, False, True, False]
    assert frame.loc[1, "price"] == 1.25
    assert frame["created"].isna().tolist() == [True, False, True, False]
    assert frame.loc[1, "created"] == pd.Timestamp("2026-11-16")
    assert frame["inferred"].isna().tolist() == [True, False, True, False]


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
def test_preview_empty_cells_are_json_null(tmp_path, extension):
    path = tmp_path / f"empty_cells.{extension}"
    frame = pd.DataFrame({
        "row": [1, 2, 3],
        "price": [1.5, None, 0.0],
        "label": [None, "present", "last"],
        "empty": [None, None, None],
    })
    if extension == "csv":
        frame.to_csv(path, index=False)
    else:
        frame.to_excel(path, index=False, engine="openpyxl")

    [sheet] = parse_excel_preview(str(path))
    result = json.loads(json.dumps(sheet, allow_nan=False))
    assert result["rows"] == 3
    assert result["fields"][1] == {"fieldName": "price", "fieldType": "float"}
    assert result["data"] == [
        {"row": 1, "price": 1.5, "label": None, "empty": None},
        {"row": 2, "price": None, "label": "present", "empty": None},
        {"row": 3, "price": 0.0, "label": "last", "empty": None},
    ]


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
def test_preview_preserves_literal_text_and_infers_types_beyond_preview(
    tmp_path, extension
):
    path = tmp_path / f"regions.{extension}"
    frame = pd.DataFrame(
        {
            "region": ["NA", "NULL", None, "EU"],
            "code": [None, None, None, "N/A"],
            "units": ["NA", 2, 3, 4],
        }
    )
    if extension == "csv":
        frame.to_csv(path, index=False)
    else:
        frame.to_excel(path, index=False, engine="openpyxl")

    [sheet] = parse_excel_preview(str(path), max_rows=3)
    mapping = {field["fieldName"]: field["fieldType"] for field in sheet["fields"]}
    assert sheet["rows"] == 4
    assert sheet["data"] == [
        {"region": "NA", "code": None, "units": None},
        {"region": "NULL", "code": None, "units": 2},
        {"region": None, "code": None, "units": 3},
    ]
    assert mapping == {"region": "string", "code": "string", "units": "int"}
    imported = read_import_dataframe(str(path), sheet["sheetName"], mapping)
    assert imported["region"].tolist() == ["NA", "NULL", pd.NA, "EU"]
    assert imported["code"].tolist() == [pd.NA, pd.NA, pd.NA, "N/A"]


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
def test_preview_restores_literal_text_in_boolean_like_columns(tmp_path, extension):
    path = tmp_path / f"flags.{extension}"
    frame = pd.DataFrame(
        {
            "region": ["EU", "NA", None, "East", "West"],
            "status": ["TRUE", "NA", "FALSE", None, "TRUE"],
            "flag": [True, None, False, True, False],
        }
    )
    if extension == "csv":
        frame.to_csv(path, index=False)
    else:
        frame.to_excel(path, index=False, engine="openpyxl")

    [sheet] = parse_excel_preview(str(path), max_rows=4)
    assert sheet["rows"] == 5
    assert sheet["data"] == [
        {"region": "EU", "status": "TRUE", "flag": True},
        {"region": "NA", "status": "NA", "flag": None},
        {"region": None, "status": "FALSE", "flag": False},
        {"region": "East", "status": None, "flag": True},
    ]
    mapping = {field["fieldName"]: field["fieldType"] for field in sheet["fields"]}
    assert mapping["status"] == "string"
    imported = read_import_dataframe(str(path), sheet["sheetName"], mapping)
    assert imported["status"].tolist() == ["TRUE", "NA", "FALSE", pd.NA, "TRUE"]


def test_csv_preview_preserves_literal_text_across_parser_chunks(tmp_path):
    path = tmp_path / "regions.csv"
    # With eight columns the C parser reads 65,536 rows per chunk. Only the
    # last row reveals text in boolean-like, empty and numeric-looking columns.
    path.write_text(
        "status,region,code,flag,sku,branch,a,b\n"
        "NA,NA,NA,TRUE,001,,1,2\n"
        + "TRUE,,001,TRUE,001,002,1,2\n" * 65_534
        + "TRUE,,001,NA,001,002,1,2\n"
        + "active,EU,EU,active,EU,EU,1,2\n",
        encoding="utf-8",
    )

    [sheet] = parse_excel_preview(str(path), max_rows=2)
    assert sheet["rows"] == 65_537
    assert [(r["status"], r["region"], r["code"]) for r in sheet["data"]] == [
        ("NA", "NA", "NA"),
        ("TRUE", None, "001"),
    ]
    # A missing token outside the preview, no missing token, and a true blank.
    assert [(r["flag"], r["sku"], r["branch"]) for r in sheet["data"]] == [
        ("TRUE", "001", None),
        ("TRUE", "001", "002"),
    ]
    mapping = {field["fieldName"]: field["fieldType"] for field in sheet["fields"]}
    assert mapping["status"] == mapping["region"] == mapping["code"] == "string"
    assert mapping["a"] == "int"
    imported = read_import_dataframe(str(path), sheet["sheetName"], mapping)
    sample = imported.iloc[[0, 1, -1]]
    assert sample["status"].tolist() == ["NA", "TRUE", "active"]
    assert sample["region"].tolist() == ["NA", pd.NA, "EU"]
    assert sample["code"].tolist() == ["NA", "001", "EU"]
    assert sample["flag"].tolist() == ["TRUE", "TRUE", "active"]
    assert sample["sku"].tolist() == ["001", "001", "EU"]
    assert sample["branch"].tolist() == [pd.NA, "002", "EU"]


@pytest.mark.parametrize("with_blank", [False, True])
def test_csv_preview_preserves_bigint_digits_and_integer_type(tmp_path, with_blank):
    ids = [
        9223372036854775807,
        1234567890123456789,
        9007199254740993,
        8000000000000000001,
        123456789012345678,
        -(2**53),
        2**53 - 1,
        -(2**53 - 1),
    ]
    path = tmp_path / "bigint_orders.csv"
    rows = [f"{i},{value}" for i, value in enumerate(ids, 1)]
    if with_blank:
        rows.append("9,")
    path.write_text("record_no,order_id\n" + "\n".join(rows), encoding="utf-8")

    [sheet] = parse_excel_preview(str(path))
    assert sheet["fields"][1] == {"fieldName": "order_id", "fieldType": "int"}
    preview = json.loads(json.dumps(sheet["data"], allow_nan=False))
    expected = [str(value) for value in ids[:6]] + ids[6:]
    assert [row["order_id"] for row in preview] == expected + ([None] if with_blank else [])
    assert preview[0]["record_no"] == 1
    imported = read_import_dataframe(str(path), "Sheet1", {"order_id": "int"})
    assert imported["order_id"].dropna().tolist() == ids


@pytest.mark.parametrize("with_blank", [False, True])
def test_excel_preview_preserves_text_order_ids(tmp_path, with_blank):
    path = tmp_path / "orders.xlsx"
    ids = ["9007199254740992", "9007199254740993"]
    values = ids + ([None] if with_blank else [])
    pd.DataFrame({"row": range(1, len(values) + 1), "order_id": values}).to_excel(
        path, index=False, engine="openpyxl"
    )

    [sheet] = parse_excel_preview(str(path))
    assert [row["order_id"] for row in sheet["data"]] == values
    assert sheet["fields"][1] == {"fieldName": "order_id", "fieldType": "int"}
    imported = read_import_dataframe(str(path), "Sheet1", {"order_id": "int"})
    assert imported["order_id"].dropna().tolist() == list(map(int, ids))
