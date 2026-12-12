import pytest

from sqlc_client.errors import ClientError
from sqlc_client.targets import resolve, service_names

from .test_cli import run


def test_home_service_names_resolve_and_explicit_flags_are_forwarded(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PGSERVICEFILE", raising=False)
    monkeypatch.delenv("PGSYSCONFDIR", raising=False)
    (tmp_path / ".pg_service.conf").write_text("# defaults\n[reporting]\nhost=db.example\npassword=no-echo\n")
    assert service_names() == ["reporting"]
    result = resolve("reporting", None, tmp_path / "unused", overrides={"database": "another"})
    assert result.engine == "postgres" and result.options == {"service": "reporting", "dbname": "another"}
    result = run("--list-services")
    assert result.returncode == 0 and result.stdout == "reporting\n"


def test_service_and_mysql_name_collision_requires_explicit_target(tmp_path, monkeypatch):
    service_file = tmp_path / "services.conf"
    service_file.write_text("[reporting]\nhost=localhost\n")
    monkeypatch.setenv("PGSERVICEFILE", str(service_file))
    cnf = tmp_path / "my.cnf"
    cnf.write_text("[client_reporting]\nuser=mysql_user\n")
    with pytest.raises(ClientError, match="ambiguous target"):
        resolve("reporting", None, cnf)
    assert resolve("reporting", "mysql", cnf).engine == "mysql"
    assert resolve("reporting", "postgres", cnf).options == {"service": "reporting"}
    assert resolve(None, None, cnf, service="reporting").options == {"service": "reporting"}
    # Explicit names still go to libpq, which can resolve system-wide definitions.
    assert resolve(None, None, cnf, service="system-only").options == {"service": "system-only"}


def test_no_arguments_lists_both_engines_without_connecting(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PGSERVICEFILE", raising=False)
    monkeypatch.delenv("PGSYSCONFDIR", raising=False)
    cnf = tmp_path / ".my.cnf"
    cnf.write_text("[client]\npassword=mysql-secret\n[client_nextcloud]\nhost=unreachable.invalid\n"
                   "[client_local]\nsocket=/tmp/mysql.sock\n")
    (tmp_path / ".pg_service.conf").write_text("[reporting]\nhost=unreachable.invalid\npassword=pg-secret\n")
    result = run()
    assert result.returncode == 0 and not result.stderr
    assert "MySQL profiles:\n  nextcloud\n" in result.stdout
    assert "PostgreSQL services:\n  reporting" in result.stdout
    assert "secret" not in result.stdout and "unreachable.invalid" not in result.stdout
    assert run("--list-profiles").stdout == "nextcloud\n"
    assert resolve("local", "mysql", cnf).options["unix_socket"] == "/tmp/mysql.sock"


def test_mysql_discovery_counts_inherited_hosts_and_skips_empty_overrides(tmp_path):
    cnf = tmp_path / "my.cnf"
    cnf.write_text("[client]\nhost=localhost\n[client_inherited]\nuser=reader\n[client_empty]\nhost=''\n")
    result = run("--list-profiles", "--my-cnf", cnf)
    assert result.returncode == 0 and result.stdout == "inherited\n"


def test_no_arguments_works_without_configured_connections(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PGSERVICEFILE", raising=False)
    monkeypatch.delenv("PGSYSCONFDIR", raising=False)
    result = run()
    assert result.returncode == 0 and result.stdout.count("(none configured)") == 2
    assert run("--source", "report.sql").returncode == 1  # Execution still needs a target.
