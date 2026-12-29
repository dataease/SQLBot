"""Regression coverage for ClickHouse TLS/HTTPS connection handling."""

import ast
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.datasource.models.datasource import DatasourceConf

SOURCE = Path(__file__).parents[1] / "apps" / "db" / "db.py"


@pytest.fixture
def functions():
    """Load production functions without importing unrelated database drivers."""
    nodes = ast.parse(SOURCE.read_text(encoding="utf-8")).body
    selected = [
        node
        for node in nodes
        if isinstance(node, ast.FunctionDef)
        and node.name in {"get_extra_config", "get_uri_from_config", "get_ck_connect_args"}
    ]
    warnings = []
    namespace = {
        "DatasourceConf": DatasourceConf,
        "HTTPException": Exception,
        "equals_ignore_case": lambda value, *options: (
            value.lower() in [option.lower() for option in options]
        ),
        "urllib": urllib,
        "SQLBotLogUtil": SimpleNamespace(warning=warnings.append, info=lambda *a, **k: None),
        "_warnings": warnings,
    }
    exec(
        compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), "exec"),
        namespace,
    )
    return namespace


def _conf(**overrides):
    base = {
        "host": "clickhouse.example.com",
        "port": 8443,
        "username": "default",
        "password": "secret",
        "database": "analytics",
    }
    return DatasourceConf(**(base | overrides))


def _query(uri):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlparse(uri).query))


def test_plain_connection_uses_http(functions):
    uri = functions["get_uri_from_config"]("ck", _conf())

    assert uri.startswith("clickhouse+http://")
    assert _query(uri)["protocol"] == "http"


def test_ssl_connection_uses_https(functions):
    uri = functions["get_uri_from_config"]("ck", _conf(ssl=True))

    assert _query(uri)["protocol"] == "https"
    # The SQLAlchemy driver prefix stays clickhouse+http; the transport reads
    # the real scheme from the protocol parameter.
    assert uri.startswith("clickhouse+http://")


def test_explicit_protocol_in_extra_jdbc_is_overridden_by_ssl(functions):
    uri = functions["get_uri_from_config"](
        "ck", _conf(ssl=True, extraJdbc="protocol=http&compress=0")
    )

    query = _query(uri)
    assert query["protocol"] == "https"
    assert query["compress"] == "0"


def test_uri_keeps_extra_parameters_with_equals_sign(functions):
    uri = functions["get_uri_from_config"](
        "ck", _conf(extraJdbc="header__X-Trace=a=b&compress=0")
    )

    query = _query(uri)
    assert query["header__X-Trace"] == "a=b"
    assert query["compress"] == "0"


def test_connect_args_map_root_cert_to_verify(functions):
    args = functions["get_ck_connect_args"](
        _conf(ssl=True, sslrootcert="/etc/ssl/certs/clickhouse-ca.pem", timeout=15)
    )

    assert args["verify"] == "/etc/ssl/certs/clickhouse-ca.pem"
    assert args["timeout"] == 15


def test_connect_args_default_verify_when_no_ca_given(functions):
    args = functions["get_ck_connect_args"](_conf(ssl=True))

    assert args["verify"] is True


def test_connect_args_ignore_jdbc_only_tls_options(functions):
    # The JDBC URL form from clickhouse-jdbc must not leak into the driver or
    # the ClickHouse query string.
    args = functions["get_ck_connect_args"](
        _conf(ssl=True, extraJdbc="sslmode=strict&sslrootcert=/tmp/x.crt&compress=0")
    )

    assert "sslmode" not in args
    assert "sslrootcert" not in args
    assert "ssl" not in args
    assert args["compress"] == "0"


def test_connect_args_include_client_certificate(functions):
    args = functions["get_ck_connect_args"](
        _conf(ssl=True, sslcert="/etc/ssl/certs/client.pem", sslkey="/etc/ssl/private/client.key")
    )

    assert args["cert"] == ("/etc/ssl/certs/client.pem", "/etc/ssl/private/client.key")


def test_connect_args_without_ssl_do_not_set_verify(functions):
    args = functions["get_ck_connect_args"](_conf(timeout=20))

    assert "verify" not in args
    assert args["timeout"] == 20


def test_skip_verify_disables_certificate_validation(functions):
    args = functions["get_ck_connect_args"](_conf(ssl=True, sslInsecureSkipVerify=True))

    assert args["verify"] is False


def test_skip_verify_overrides_configured_ca(functions):
    args = functions["get_ck_connect_args"](
        _conf(ssl=True, sslInsecureSkipVerify=True, sslrootcert="/etc/ssl/certs/ca.pem")
    )

    assert args["verify"] is False


def test_skip_verify_emits_audit_warning(functions):
    functions["_warnings"].clear()

    functions["get_ck_connect_args"](_conf(ssl=True, sslInsecureSkipVerify=True))

    assert len(functions["_warnings"]) == 1
    assert "sslInsecureSkipVerify" in functions["_warnings"][0]


def test_verified_connection_emits_no_warning(functions):
    functions["_warnings"].clear()

    functions["get_ck_connect_args"](_conf(ssl=True, sslrootcert="/etc/ssl/certs/ca.pem"))

    assert functions["_warnings"] == []


def test_skip_verify_requires_ssl(functions):
    # Without ssl the flag has no effect: no verify key, no audit warning.
    functions["_warnings"].clear()
    args = functions["get_ck_connect_args"](_conf(sslInsecureSkipVerify=True))

    assert "verify" not in args
    assert functions["_warnings"] == []


def test_check_connection_runs_select_for_clickhouse():
    """ClickHouse's HTTP transport connects lazily, so TLS errors surface only on query."""
    nodes = ast.parse(SOURCE.read_text(encoding="utf-8")).body
    check = next(
        node
        for node in nodes
        if isinstance(node, ast.FunctionDef) and node.name == "check_connection"
    )
    assert "SELECT 1" in ast.unparse(check)
