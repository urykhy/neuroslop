"""ClickHouse HTTP sessions and streaming, positional JSON results."""

import asyncio
import json
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from math import ceil
from time import monotonic
from uuid import uuid4

import httpx

from .errors import ClientError

FORMAT = "JSONCompactEachRowWithNamesAndTypes"
LOCAL_PROFILE = """SELECT query_id AS id, query_duration_ms AS duration_ms,
                          ProfileEvents['DistributedConnectionTries'] AS distributed,
                          if(mapContains(ProfileEvents, 'OSCPUVirtualTimeMicroseconds'),
                             ProfileEvents['OSCPUVirtualTimeMicroseconds'], NULL) AS cpu_us,
                          ProfileEvents['SelectedMarks'] AS selected_marks,
                          ProfileEvents['SelectedMarksTotal'] AS total_marks,
                          ProfileEvents['SelectedParts'] AS selected_parts,
                          ProfileEvents['SelectedPartsTotal'] AS total_parts
                   FROM system.query_log
                   WHERE event_date >= yesterday() AND type = 'QueryFinish'
                     AND query_id IN {ids:Array(String)} AND is_initial_query = 1
                   FORMAT JSONEachRow"""

# Only direct children: a nested Distributed query can log multiple levels of work.
REMOTE_PROFILE = """SELECT initial_query_id AS id, uniqExact(hostName()) AS hosts,
                           sumOrNullIf(ProfileEvents['OSCPUVirtualTimeMicroseconds'],
                                       mapContains(ProfileEvents, 'OSCPUVirtualTimeMicroseconds')) AS remote_cpu_us,
                           sum(ProfileEvents['SelectedMarks']) AS selected_marks,
                           sum(ProfileEvents['SelectedMarksTotal']) AS total_marks,
                           sum(ProfileEvents['SelectedParts']) AS selected_parts,
                           sum(ProfileEvents['SelectedPartsTotal']) AS total_parts
                    FROM clusterAllReplicas({cluster:String}, system.query_log)
                    WHERE event_date >= yesterday() AND type = 'QueryFinish'
                      AND initial_query_id IN {ids:Array(String)} AND is_initial_query = 0
                      AND distributed_depth = 1
                    GROUP BY initial_query_id FORMAT JSONEachRow"""


def counters(values):
    # UInt64 counters can arrive as strings depending on the server settings.
    return {k: int(v) for k, v in values.items()
            if str(v).isascii() and str(v).isdigit() and len(str(v)) <= 20}


def size(value):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:,.1f} {unit}" if unit != "B" else f"{value:,} B"
        value /= 1024


@dataclass
class ClickHouseSummary:
    values: dict[str, int]

    @classmethod
    def profile(cls, local, workers):
        # Do not sum coordinator and worker counters for the same reads.
        metrics = local.copy()
        for kind in ("parts", "marks"):
            if not metrics.get("total_" + kind) and workers.get("total_" + kind):
                for prefix in ("selected_", "total_"):
                    metrics[prefix + kind] = workers[prefix + kind]
        for name in ("hosts", "remote_cpu_us"):
            if name in workers:
                metrics[name] = workers[name]
        return cls(metrics)

    def summary(self, *, table=False):
        metrics = self.values
        parts = []
        seconds = metrics.get("elapsed_ns", 0) / 1e9
        server = f"Server: {seconds:.3f}s" if "elapsed_ns" in metrics else ""
        if server and not table:
            parts.append(server)
        for key, label in (("read", "Read"), ("written", "Written")):
            rows, count = metrics.get(key + "_rows"), metrics.get(key + "_bytes")
            if key == "written" and not (rows or count):
                continue
            fields = []
            if rows is not None:
                fields.append(f"{rows:,} {'row' if rows == 1 else 'rows'}")
            if count is not None:
                fields.append(size(count))
            if fields:
                parts.append(label + ": " + ", ".join(fields))
        rate = f"{metrics['read_rows'] / seconds:,.0f} rows/s" if seconds and metrics.get("read_rows") else ""
        if table and server:
            parts.append(f"{server}  {rate}" if rate else server)
        elif rate:
            parts.append(rate)
        if "peak_memory_usage" in metrics:
            parts.append("Peak: " + size(metrics["peak_memory_usage"]))
        elif "memory_usage" in metrics:
            parts.append("Memory: " + size(metrics["memory_usage"]))
        if metrics.get("hosts"):
            parts.append(f"Hosts: {metrics['hosts']:,}")
        selected, total = metrics.get("selected_parts"), metrics.get("total_parts", 0)
        if total > 0 and selected is not None and 0 <= selected <= total:
            parts.append(f"Parts: {selected:,}/{total:,}")
        selected, total = metrics.get("selected_marks"), metrics.get("total_marks", 0)
        if total > 0 and selected is not None and 0 <= selected <= total:
            skipped = (total - selected) / total
            parts.append(f"Granules: {selected:,}/{total:,} ({skipped:.1%} skipped)")
        if "cpu_us" in metrics:
            cpu_ms = metrics["cpu_us"] / 1000
            label = "Local CPU" if metrics.get("hosts") else "CPU"
            cpu = f"{label}: {cpu_ms:,.2f} ms"
            if duration := metrics.get("duration_ms"):
                cpu += f" ({cpu_ms / duration:.2f} avg cores)"
            parts.append(cpu)
        if "remote_cpu_us" in metrics:
            parts.append(f"Remote CPU: {metrics['remote_cpu_us'] / 1000:,.2f} ms")
        return " │ ".join(parts)


@dataclass
class PendingProfile:
    number: int
    due: float
    deadline: float
    local: dict | None = None
    remote: dict | None = None


class ClickHouseStats:
    label = "ClickHouse"

    def __init__(self):
        self.pending = {}
        self.number = 0

    def prepare(self, _sql):
        self.result = self.warning = None

    def finish(self, header, query_id):
        self.query_id = query_id
        try:
            values = json.loads(header)
        except ValueError:
            values = None
        if not isinstance(values, dict):
            values = {}
        result = ClickHouseSummary(counters(values))
        if result.summary():
            self.result = result
        else:
            self.warning = "missing or invalid X-ClickHouse-Summary"

    def track(self):
        self.number += 1
        now = monotonic()
        # Allow a normal 7.5s log flush, grouping nearby queries on the same tick.
        self.pending[self.query_id] = PendingProfile(self.number, ceil((now + 8) / 2) * 2, now + 30)
        return self.number

    async def follow(self, conn, display):
        # PromptSession owns the task. When a prompt ends, unfinished IDs survive
        # for the next prompt, but no connection crosses event loops.
        while self.pending:
            due = min(item.due for item in self.pending.values())
            await asyncio.sleep(max(0, due - monotonic()))
            now = monotonic()
            ids = [key for key, item in self.pending.items() if item.due <= now][:64]
            active = [key for key in ids if self.pending[key].deadline > now]
            if active:
                async with httpx.AsyncClient(auth=conn.client.auth, timeout=3) as client:
                    local_ids = [key for key in active if self.pending[key].local is None]
                    for key, row in (await profiles(client, conn.url, local_ids)).items():
                        self.pending[key].local = row
                    if conn.cluster:
                        remote_ids = [key for key in active if self.pending[key].remote is None]
                        for key, row in (await profiles(client, conn.url, remote_ids, conn.cluster)).items():
                            self.pending[key].remote = row
            for key in ids:
                item = self.pending[key]
                waiting = item.local is None or (conn.cluster and item.local.get("distributed")
                                                 and item.remote is None)
                if waiting and monotonic() < item.deadline:
                    item.due = min(monotonic() + 3, item.deadline)
                    continue
                details = ClickHouseSummary.profile(item.local or {}, item.remote or {}).summary()
                if details:
                    await display(item.number, details, remote=bool(item.remote))
                del self.pending[key]

    def close(self):
        self.pending.clear()


async def profiles(client, url, ids, cluster=None):
    # These are generated UUIDs, never SQL or user input. Do not use the
    # interactive session or force a server-wide log flush.
    if not ids:
        return {}
    params = {"param_ids": repr(ids)}
    if cluster:
        params["param_cluster"] = cluster
    try:
        sql = REMOTE_PROFILE if cluster else LOCAL_PROFILE
        response = await client.post(url, params=params, content=sql.encode())
        if response.status_code in (400, 401, 403, 404) or "X-ClickHouse-Exception-Code" in response.headers:
            # A denied lookup or a missing log table will not improve on retry.
            return {key: {} for key in ids}
        if response.is_success:
            rows = (json.loads(line) for line in response.content.splitlines())
            return {row["id"]: counters(row) for row in rows
                    if isinstance(row, dict) and row.get("id") in ids}
    except (httpx.HTTPError, ValueError):
        pass
    return {}


def json_lines(response):
    # httpx.iter_lines also splits on Unicode separators valid inside JSON strings.
    pending = bytearray()
    for chunk in response.iter_bytes():
        pieces = chunk.split(b"\n")
        for piece in pieces[:-1]:
            pending.extend(piece)
            yield pending.decode("utf-8", "replace")
            pending.clear()
        pending.extend(pieces[-1])
    if pending:
        yield pending.decode("utf-8", "replace")


def decode(line, width=None):
    try:
        row = json.loads(line)
    except ValueError:
        # A server exception can follow already streamed rows with HTTP 200.
        raise ClientError(f"ClickHouse: {line[:1024]}") from None
    if not isinstance(row, list) or (width is not None and len(row) != width):
        raise ClientError("invalid ClickHouse result row")
    return tuple(row)


class ClickHouse:
    def __init__(self, *, host, port, secure, user, password="", database=None, cluster=None):
        try:
            self.url = httpx.URL(scheme="https" if secure else "http", host=host, port=port, path="/")
            if not self.url.host:
                raise ClientError("missing ClickHouse host")
        except httpx.InvalidURL:
            raise ClientError("invalid ClickHouse host") from None
        self.user = user
        self.cluster = cluster
        self.session = {"session_id": uuid4().hex, "session_timeout": 3600}
        self.client = httpx.Client(auth=(user, password), timeout=httpx.Timeout(10, read=None))
        try:
            if database:
                # The HTTP database parameter only applies to one request. USE
                # instead changes the named session, including for later queries.
                with self.query("USE {db:Identifier}", param_db=database):
                    self.database = database
            else:
                self.database = self.current_database()
            self.session["session_check"] = 1  # Never silently replace an expired session.
        except BaseException:
            self.close()
            raise

    def close(self):
        self.client.close()

    def current_database(self):
        with self.query("SELECT currentDatabase()") as (_, rows):
            result = list(rows)
            if len(result) != 1 or len(result[0]) != 1 or not isinstance(result[0][0], str):
                raise ClientError("invalid ClickHouse database response")
            return result[0][0]

    def relation_names(self, schema, prefix):
        sql = """SELECT name FROM system.tables
                 WHERE database = {db:String} AND startsWith(lowerUTF8(name), lowerUTF8({prefix:String}))
                 ORDER BY name LIMIT 100"""
        with self.query(sql, param_db=schema or self.database, param_prefix=prefix) as (_, rows):
            return [name for (name,) in rows]

    @contextmanager
    def query(self, sql, stats=None, *, data=None, **params):
        query_id = uuid4().hex
        params.update(self.session, query_id=query_id, default_format=FORMAT,
                      output_format_json_quote_64bit_integers=0, output_format_json_quote_denormals=1,
                      output_format_json_quote_decimals=1)
        if stats:
            # Otherwise headers can be sent before the last block is processed.
            params["wait_end_of_query"] = 1
        try:
            if data is not None:
                params.update(query=sql, wait_end_of_query=1)
            with self.client.stream("POST", self.url, params=params,
                                    content=sql.encode() if data is None else data) as response:
                lines = json_lines(response)
                first = next(lines, None)
                if not response.is_success or "X-ClickHouse-Exception-Code" in response.headers:
                    raise ClientError(f"ClickHouse HTTP {response.status_code}: {(first or '')[:2048]}")
                if first is None:
                    yield (), iter(())
                else:
                    if response.headers.get("X-ClickHouse-Format", FORMAT) != FORMAT:
                        raise ClientError("unexpected ClickHouse format; omit the SQL FORMAT clause")
                    columns = decode(first)
                    if not columns or not all(isinstance(name, str) for name in columns):
                        raise ClientError("invalid ClickHouse column names")
                    decode(next(lines, ""), len(columns))  # Type header, including for zero rows.
                    rows = (decode(line, len(columns)) for line in lines)
                    yield columns, rows
                    for _ in rows:
                        pass
            if stats:
                stats.finish(response.headers.get("X-ClickHouse-Summary", ""), query_id)
        except KeyboardInterrupt:
            # The active session may still be locked. Cancel outside that session.
            with suppress(httpx.HTTPError):
                self.client.post(self.url, content=f"KILL QUERY WHERE query_id = '{query_id}' ASYNC",
                                 timeout=3)
            raise
        except httpx.HTTPError as exc:
            raise ClientError(f"ClickHouse HTTP request failed: {exc}") from None
