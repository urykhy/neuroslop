import asyncio
import io
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from sqlc_client import clickhouse
from sqlc_client.cli import ProfileRows, editor_prompt, main, stats_row
from sqlc_client.clickhouse import ClickHouseStats, ClickHouseSummary
from sqlc_client.errors import ClientError
from sqlc_client.targets import resolve

from .test_cli import run


def test_service_discovery_and_collision(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLICKHOUSE_SERVICE_FILE", raising=False)
    pg = tmp_path / "pg.conf"
    monkeypatch.setenv("PGSERVICEFILE", str(pg))
    (tmp_path / ".clickhouse_service.conf").write_text(
        "[warehouse]\nhost=db.example\nsecure=true\npassword=p%ss\ndatabase=events\ncluster=analytics\n"
    )
    assert main(["--engine", "clickhouse", "--list-services"]) == 0
    assert capsys.readouterr().out == "warehouse\n"
    cnf = tmp_path / "my.cnf"
    target = resolve("warehouse", None, cnf, overrides={"database": "test"})
    assert target.engine == "clickhouse"
    assert target.options == {"host": "db.example", "secure": True, "port": 8443, "user": "default",
                              "database": "test", "password": "p%ss", "cluster": "analytics"}
    pg.write_text("[warehouse]\n")
    with pytest.raises(ClientError, match="ambiguous"):
        resolve("warehouse", None, cnf)
    assert resolve("warehouse", "clickhouse", cnf).options["database"] == "events"
    assert "password" not in resolve("clickhouse://warehouse", None, cnf).options


@pytest.fixture
def requests(monkeypatch):
    requests = []
    responses = [httpx.Response(200, text='["currentDatabase()"]\n["String"]\n["events"]\n')]

    def handle(request):
        requests.append(request)
        return responses.pop(0)

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(sys, "stdin", io.StringIO("SELECT n FROM events;"))
    return requests, responses


def test_local_transfer_in_session(requests, tmp_path, monkeypatch):
    sent, responses = requests
    responses.extend([httpx.Response(200), httpx.Response(200, text='["n"]\n["UInt64"]\n[3]\n')])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "input.csv").write_text('n,description\n3,"a,b"\n')
    monkeypatch.setattr(sys, "stdin", io.StringIO("\\import t FROM input.csv\n\\export t TO output.jsonl"))
    assert main(["clickhouse://localhost"]) == 0
    first, upload, download = sent
    assert first.url.params["session_id"] == upload.url.params["session_id"] == download.url.params["session_id"]
    assert upload.url.params["query"] == "INSERT INTO `t` (`n`, `description`) FORMAT JSONCompactEachRow"
    assert json.loads(upload.content) == ["3", "a,b"]
    assert download.content == b"SELECT * FROM `t`"
    assert json.loads((tmp_path / "output.jsonl").read_text()) == {"n": 3}


@pytest.mark.parametrize(("suffix", "header", "body", "wire_format"), [
    ("csv", "raw,n\r\n", '"a,b",1\r\n"a\nb",2\r\n', "CSV"),
    ("tsv", "raw\tn\n", '"a\tb"\t1\n', "CSV"),
    ("jsonl", "", '{"raw": "abc", "n":1}\n{"n": 2, "raw":null}', "JSONEachRow"),
])
def test_transform_streams_original_records(requests, tmp_path, monkeypatch, suffix, header, body, wire_format):
    sent, responses = requests
    responses.extend([httpx.Response(200, text='["label"]\n["Nullable(String)"]\n'), httpx.Response(200)])
    path = tmp_path / f"data.{suffix}"
    path.write_bytes((header + body).encode())
    transform = "SELECT upper(raw) AS label FROM input WHERE n = '1'"
    monkeypatch.setattr(sys, "stdin", io.StringIO(rf"\import t FROM '{path}' {transform}"))
    assert main(["clickhouse://localhost"]) == 0
    _, probe, upload = sent
    assert b"FROM null(" in probe.content
    sql = upload.url.params["query"]
    assert sql.startswith("INSERT INTO `t` (`label`)")
    assert "FROM input('`raw` Nullable(String), `n` Nullable(String)')" in sql
    assert transform in sql and sql.endswith("FORMAT " + wire_format)
    assert upload.content == body.encode()


def test_stats_on_truncated_preview(requests, capsys):
    sent, responses = requests
    responses[0] = httpx.Response(200)
    responses.append(httpx.Response(200, text='["n"]\n["UInt64"]\n[1]\n[2]\n[3]\n', headers={
        "X-ClickHouse-Summary": '{"read_rows":"3","read_bytes":"2048","elapsed_ns":"500000000",'
                                '"peak_memory_usage":"4096"}',
    }))
    assert main(["clickhouses://reader:p%40ss@db.example/events", "--stats", "--max-rows", "1"]) == 0
    first, query = sent  # Batch mode never flushes or waits for query_log.
    assert query.url.scheme == "https" and query.url.port == 8443
    assert query.headers["Authorization"] == "Basic cmVhZGVyOnBAc3M="
    assert query.url.params["session_id"] == first.url.params["session_id"]
    assert query.url.params["wait_end_of_query"] == "1"
    assert first.content == b"USE {db:Identifier}"
    assert first.url.params["param_db"] == "events"
    assert "database" not in query.url.params
    assert query.content == b"SELECT n FROM events;"
    line, = capsys.readouterr().err.splitlines()
    assert "Read: 3 rows, 2.0 KiB" in line and "Peak: 4.0 KiB" in line and "6 rows/s" in line
    assert "[#" not in line


@pytest.fixture
def observer(monkeypatch):
    now = 0
    sent = []
    responses = []

    async def sleep(seconds):
        nonlocal now
        now += seconds

    def handle(request):
        sent.append((now, request))
        assert b"QueryFinish" in request.content and "session_id" not in request.url.params
        return responses.pop(0) if responses else httpx.Response(403)

    client = httpx.AsyncClient
    monkeypatch.setattr(clickhouse, "monotonic", lambda: now)
    monkeypatch.setattr(clickhouse, "asyncio", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    conn = SimpleNamespace(client=SimpleNamespace(auth=None), url="http://localhost", cluster=None)
    return conn, sent, responses


def test_profiles_are_batched_and_only_missing_ids_are_retried(observer):
    conn, sent, responses = observer
    stats = ClickHouseStats()
    for key in ("aaa", "bbb"):
        stats.prepare("SELECT 1")
        stats.finish('{"read_rows": 1}', key)
        stats.track()
    responses.extend([
        httpx.Response(200, json={"id": "bbb", "selected_marks": 0, "total_marks": "12"}),
        httpx.Response(200, json={"id": "aaa", "cpu_us": "250000", "duration_ms": 100}),
    ])
    display = AsyncMock()
    asyncio.run(stats.follow(conn, display))
    assert [(time, req.url.params["param_ids"]) for time, req in sent] == [
        (8, "['aaa', 'bbb']"), (11, "['aaa']")]
    assert [call.args for call in display.await_args_list] == [
        (2, "Granules: 0/12 (100.0% skipped)"), (1, "CPU: 250.00 ms (2.50 avg cores)")]
    assert all(not call.kwargs["remote"] for call in display.await_args_list)


def test_distributed_metrics_arrive_after_local_profile(observer):
    conn, sent, responses = observer
    conn.cluster = "analytics"
    stats = ClickHouseStats()
    stats.finish("{}", "abc")
    stats.track()
    responses.extend([
        httpx.Response(200, json={"id": "abc", "distributed": 2, "cpu_us": 650, "duration_ms": 0,
                                  "selected_parts": 3, "total_parts": 8}),
        httpx.Response(200),
        httpx.Response(200, json={"id": "abc", "hosts": 2, "remote_cpu_us": "4430", "selected_parts": 6,
                                  "total_parts": 120, "selected_marks": 2, "total_marks": 1024}),
    ])
    display = AsyncMock()
    asyncio.run(stats.follow(conn, display))
    assert len(sent) == 3
    assert sent[-1][1].url.params["param_cluster"] == "analytics"
    assert b"clusterAllReplicas" in sent[-1][1].content
    display.assert_awaited_once_with(1, "Hosts: 2 │ Parts: 3/8 │ Granules: 2/1,024 (99.8% skipped)"
                                     " │ Local CPU: 0.65 ms │ Remote CPU: 4.43 ms", remote=True)


@pytest.mark.parametrize("status,attempts", [(403, 1), (200, 8)])
def test_unavailable_log_expires_without_output(observer, status, attempts):
    conn, sent, responses = observer
    responses.extend(httpx.Response(status) for _ in range(attempts))
    stats = ClickHouseStats()
    stats.finish("{}", "abc")
    stats.track()
    display = AsyncMock()
    asyncio.run(stats.follow(conn, display))
    assert len(sent) == attempts and sent[-1][0] < 30 and not stats.pending
    display.assert_not_awaited()


def test_query_and_remote_statistics_share_column_stops():
    summary = ClickHouseSummary({"read_rows": 400, "read_bytes": 84070, "elapsed_ns": 6000000,
                                 "memory_usage": 9500000})
    query = stats_row("query", 12, "100 row(s). │ Elapsed: 0.008s. │ " + summary.summary(table=True), 180)
    details = "Hosts: 2 │ Parts: 12/12 │ Granules: 4/102 (96.1% skipped) │ Local CPU: 4.21 ms (0.42 avg cores) │ Remote CPU: 11.47 ms"
    remote = stats_row("remote", 12, details, 180)
    assert query.index("#12") == remote.index("#12") == stats_row("stats", 12, details, 180).index("#12")
    assert query.count("│") == 5
    assert [i for i, c in enumerate(query) if c == "│"] == [i for i, c in enumerate(remote) if c == "│"]
    assert stats_row("remote", 12, details, 80).endswith(details)


def test_delayed_stats_fill_reserved_row_above_prompt_separator():
    prompt = "clickhouse:events> "
    slots = {}

    def render():
        return "".join(text for _, text in editor_prompt(prompt, slots, 120))

    assert render() == prompt
    slots[2] = ""
    assert render() == "\n\n" + prompt
    slots[2] = "  [remote #2] │ Hosts: 2"
    assert render() == "  [remote #2] │ Hosts: 2\n\n" + prompt
    assert editor_prompt(prompt, slots, 120)[:2] == [
        ("class:fg.primary", "  [remote #2]"), ("class:ui.muted", " │ Hosts: 2\n"),
    ]


def test_earlier_query_keeps_its_original_stats_row():
    rows = ProfileRows(SimpleNamespace(columns=120, rows=24))
    rows.current = 2
    slots = rows.begin_prompt({2})
    assert slots == {2: ""}
    rows.submitted(slots, height=2)  # Two-line SQL below the slot and separator.
    for line in ("┌───┐", "│ n │", "├───┤", "│ 1 │", "└───┘", "\x1b[32m" + "x" * 121 + "\x1b[0m"):
        rows.advance(line)
    rows.current = 3
    assert rows.begin_prompt({2, 3}) == {3: ""}
    assert rows.offset(2, width=120, available=20) == 11
    assert rows.offset(2, width=120, available=20) is None


def test_do_not_repaint_scrolled_or_resized_rows():
    rows = ProfileRows(SimpleNamespace(columns=120, rows=24))
    rows.submitted({1: ""}, height=1)
    rows.submitted({2: ""}, height=1)
    assert rows.offset(1, width=120, available=5) is None
    assert rows.offset(2, width=80, available=20) is None


def test_invalid_counters_are_omitted():
    assert not ClickHouseSummary({"selected_marks": 5, "total_marks": 2, "total_parts": 0}).summary()


def test_late_error_during_drain_is_not_success(requests, capsys):
    sent, responses = requests
    responses.append(httpx.Response(200, text='["n"]\n["UInt8"]\n[1]\n[2]\nCode: 99. DB::Exception\n'))
    assert main(["clickhouse://localhost", "--max-rows", "1"]) == 1
    assert "wait_end_of_query" not in sent[-1].url.params
    assert "Code: 99" in capsys.readouterr().err


def test_command_and_missing_stats(requests, monkeypatch, capsys):
    _, responses = requests
    monkeypatch.setattr(sys, "stdin", io.StringIO("INSERT INTO t VALUES ('a\\';b');"))
    responses.append(httpx.Response(200, headers={"X-ClickHouse-Summary": "bad"}))
    assert main(["--engine", "clickhouse", "--stats"]) == 0
    err = capsys.readouterr().err
    assert "OK." in err and "ClickHouse stats unavailable" in err


@pytest.mark.integration
def test_live_session_stats_and_export(tmp_path):
    uri = os.environ.get("SQLC_TEST_CLICKHOUSE_URI")
    if not uri:
        pytest.skip("set SQLC_TEST_CLICKHOUSE_URI to run ClickHouse tests")
    output = tmp_path / "rows.jsonl"
    result = run(uri, "--stats", "--output", output, sql="""
        CREATE TEMPORARY TABLE sqlc_test (n UInt64);
        INSERT INTO sqlc_test VALUES (1), (2);
        USE system;
        SELECT currentDatabase() AS db, n, concat('a',char(194,133),'b') AS s
        FROM sqlc_test ORDER BY n;
    """)
    assert result.returncode == 0, result.stderr
    assert "Written: 2 rows" in result.stderr and "Read: 2 rows" in result.stderr
    with output.open() as file:
        assert [json.loads(line) for line in file] == [
            {"db": "system", "n": n, "s": "a\x85b"} for n in (1, 2)
        ]
