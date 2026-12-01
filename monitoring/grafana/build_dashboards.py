"""Generate the FoodChainIQ Grafana dashboards (JSON) from one place.

    python monitoring/grafana/build_dashboards.py

Writes monitoring/grafana/dashboards/*.json, which Grafana loads at start
(provisioning). Edit this script rather than the JSON, then re-run it.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}

BACKEND_REQ = '{service="backend", event="request"} | json'
BACKEND_LOGIN = '{service="backend", event="login"} | json'


class Dash:
    def __init__(self, uid: str, title: str, description: str, tags: list[str], refresh: str = "30s",
                 time_from: str = "now-6h"):
        self.d = {
            "uid": uid, "title": title, "description": description, "tags": ["foodchainiq", *tags],
            "timezone": "browser", "editable": False, "graphTooltip": 1, "refresh": refresh,
            "schemaVersion": 39, "version": 1, "time": {"from": time_from, "to": "now"},
            "templating": {"list": []}, "annotations": {"list": []}, "panels": [],
            "links": [{"title": "FoodChainIQ dashboards", "type": "dashboards", "tags": ["foodchainiq"],
                       "asDropdown": True, "includeVars": False, "keepTime": True}],
        }
        self.y = 0
        self.x = 0
        self.row_h = 0
        self.next_id = 1

    # layout: panels flow left to right in a 24-column grid
    def _pos(self, w: int, h: int) -> dict:
        if self.x + w > 24:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        return pos

    def row(self, title: str) -> None:
        if self.x:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0
        self.d["panels"].append({"type": "row", "title": title, "id": self.next_id, "collapsed": False,
                                 "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1}, "panels": []})
        self.next_id += 1
        self.y += 1

    def var(self, v: dict) -> None:
        self.d["templating"]["list"].append(v)

    def panel(self, kind: str, title: str, targets: list[dict], w: int, h: int, ds=PROM, description: str = "",
              unit: str | None = None, options: dict | None = None, field: dict | None = None,
              overrides: list | None = None, transformations: list | None = None) -> None:
        defaults = {"unit": unit} if unit else {}
        defaults.update(field or {})
        p = {
            "type": kind, "title": title, "description": description, "id": self.next_id,
            "gridPos": self._pos(w, h), "datasource": ds,
            "targets": [{**t, "refId": chr(65 + i), "datasource": ds} for i, t in enumerate(targets)],
            "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
            "options": options or {},
        }
        if transformations:
            p["transformations"] = transformations
        self.d["panels"].append(p)
        self.next_id += 1

    def save(self) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{self.d['uid']}.json").write_text(json.dumps(self.d, indent=2) + "\n", encoding="utf-8")


def q(expr: str, legend: str = "", instant: bool = False, **extra) -> dict:
    t = {"expr": expr, "legendFormat": legend or "__auto", "range": not instant, "instant": instant}
    t.update(extra)
    return t


def lq(expr: str, instant: bool = False, legend: str = "") -> dict:  # noqa: D103
    t = {"expr": expr, "queryType": "instant" if instant else "range"}
    if legend:
        t["legendFormat"] = legend
    return t


def thresholds(*steps) -> dict:
    """thresholds((None, 'green'), (80, 'orange'), (90, 'red'))"""
    return {"thresholds": {"mode": "absolute",
                           "steps": [{"value": v, "color": c} for v, c in steps]}}


STAT = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        "colorMode": "background", "graphMode": "area", "textMode": "value", "justifyMode": "center"}
STAT_PLAIN = {**STAT, "colorMode": "value"}
TS = {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
      "tooltip": {"mode": "multi", "sort": "desc"}}
TS_FIELD = {"custom": {"lineWidth": 2, "fillOpacity": 12, "showPoints": "never", "spanNulls": True}}
# counts of log lines per interval: bars from zero
BARS = {"min": 0, "decimals": 0, "custom": {"drawStyle": "bars", "fillOpacity": 70, "lineWidth": 1,
                                            "stacking": {"mode": "normal"}, "showPoints": "never"}}
UP_MAP = {"mappings": [{"type": "value", "options": {"0": {"text": "DOWN", "color": "red"},
                                                      "1": {"text": "UP", "color": "green"}}}],
          **thresholds((None, "red"), (1, "green"))}
LOGS = {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
        "dedupStrategy": "none", "prettifyLogMessage": False}
TABLE = {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}

CPU = '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])))'
MEM = "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)"
DISK = ('100 * (1 - node_filesystem_avail_bytes{mountpoint="/", fstype!~"tmpfs|overlay|squashfs"} '
        '/ node_filesystem_size_bytes{mountpoint="/", fstype!~"tmpfs|overlay|squashfs"})')
FS = 'fstype!~"tmpfs|overlay|squashfs|nsfs|ramfs", mountpoint!~"/(run|boot/efi|var/lib/docker/.+)"'
P95 = 'histogram_quantile(0.95, sum by (le) (rate(fciq_http_request_duration_seconds_bucket[5m])))'
ERR = ('100 * (sum(rate(fciq_http_requests_total{status=~"5.."}[5m])) or vector(0)) '
       '/ clamp_min(sum(rate(fciq_http_requests_total[5m])), 1e-9)')


# ---------------------------------------------------------------- 1 overview

def overview() -> Dash:
    d = Dash("fciq-overview", "FoodChainIQ · Overview",
             "Health of the whole platform at a glance: application, users, server and database.",
             ["overview"])
    d.row("Application")
    d.panel("stat", "API", [q('up{job="backend"}', instant=True)], 3, 4, field=UP_MAP, options=STAT,
            description="Prometheus can reach the backend's /metrics.")
    d.panel("stat", "Database", [q("pg_up", instant=True)], 3, 4, field=UP_MAP, options=STAT)
    d.panel("stat", "Requests / s", [q("sum(rate(fciq_http_requests_total[5m]))")], 3, 4, unit="reqps",
            options=STAT_PLAIN, field={"decimals": 2, **thresholds((None, "blue"))})
    d.panel("stat", "Server errors (5xx)", [q(ERR)], 3, 4, unit="percent", options=STAT,
            field={"decimals": 2, **thresholds((None, "green"), (1, "orange"), (5, "red"))})
    d.panel("stat", "Latency p95", [q(P95)], 3, 4, unit="s", options=STAT,
            field={"decimals": 2, "noValue": "no traffic", **thresholds((None, "green"), (1, "orange"), (3, "red"))})
    d.panel("stat", "Active users (1 h)",
            [lq(f'count(sum by (user) (count_over_time({BACKEND_REQ} | user != "" [1h])))', instant=True)],
            3, 4, ds=LOKI, options=STAT_PLAIN, field=thresholds((None, "blue")),
            description="Distinct signed-in users who made a request in the last hour.")
    d.panel("stat", "Sign-ins (24 h)",
            [lq(f'sum(count_over_time({BACKEND_LOGIN} | result="success" [24h])) or vector(0)', instant=True)],
            3, 4, ds=LOKI, options=STAT_PLAIN, field={"decimals": 0, **thresholds((None, "green"))})
    d.panel("stat", "Failed sign-ins (24 h)",
            [lq(f'sum(count_over_time({BACKEND_LOGIN} | result!="success" [24h])) or vector(0)', instant=True)],
            3, 4, ds=LOKI, options=STAT,
            field={"decimals": 0, **thresholds((None, "green"), (10, "orange"), (50, "red"))})

    d.row("Server")
    d.panel("gauge", "CPU", [q(CPU)], 4, 5, unit="percent",
            field={"min": 0, "max": 100, **thresholds((None, "green"), (70, "orange"), (90, "red"))})
    d.panel("gauge", "Memory", [q(MEM)], 4, 5, unit="percent",
            field={"min": 0, "max": 100, **thresholds((None, "green"), (80, "orange"), (92, "red"))})
    d.panel("gauge", "Disk /", [q(DISK)], 4, 5, unit="percent",
            field={"min": 0, "max": 100, **thresholds((None, "green"), (75, "orange"), (90, "red"))})
    d.panel("stat", "Load (1 min) per CPU",
            [q('node_load1 / scalar(count(count by (cpu) (node_cpu_seconds_total)))')], 4, 5, options=STAT,
            field={"decimals": 2, **thresholds((None, "green"), (0.8, "orange"), (1.5, "red"))})
    d.panel("stat", "Uptime", [q("time() - node_boot_time_seconds")], 4, 5, unit="s", options=STAT_PLAIN,
            field={"decimals": 0, **thresholds((None, "blue"))})
    d.panel("stat", "Database size", [q('sum(pg_database_size_bytes{datname!~"template.*|postgres"})')], 4, 5,
            unit="bytes", options=STAT_PLAIN, field=thresholds((None, "blue")))

    d.row("Traffic")
    d.panel("timeseries", "Requests by status", [
        q('sum by (status) (label_replace(rate(fciq_http_requests_total[5m]), "status", "${1}xx", "status", "(.).."))',
          "{{status}}")], 12, 8, unit="reqps", options=TS, field=TS_FIELD,
            overrides=[{"matcher": {"id": "byName", "options": n},
                        "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]}
                       for n, c in (("2xx", "green"), ("3xx", "blue"), ("4xx", "orange"), ("5xx", "red"))])
    d.panel("timeseries", "API latency", [
        q('histogram_quantile(0.5, sum by (le) (rate(fciq_http_request_duration_seconds_bucket[5m])))', "p50"),
        q(P95, "p95"),
        q('histogram_quantile(0.99, sum by (le) (rate(fciq_http_request_duration_seconds_bucket[5m])))', "p99"),
    ], 12, 8, unit="s", options=TS, field=TS_FIELD)
    d.panel("timeseries", "CPU and memory", [q(CPU, "CPU %"), q(MEM, "Memory %")], 12, 8, unit="percent",
            options=TS, field={**TS_FIELD, "min": 0, "max": 100})
    d.panel("timeseries", "Simulations and reports", [
        q("sum(increase(fciq_simulation_runs_total[$__rate_interval]))", "Simulation runs"),
        q("sum(increase(fciq_reports_total[$__rate_interval]))", "PDF reports"),
        q('sum(increase(fciq_logins_total{result="success"}[$__rate_interval]))', "Sign-ins"),
    ], 12, 8, options=TS, field={**TS_FIELD, "custom": {**TS_FIELD["custom"], "drawStyle": "bars",
                                                        "fillOpacity": 70}})

    d.row("Platform")
    d.panel("stat", "Active accounts", [q('sum(fciq_users{status="active"})')], 4, 4, options=STAT_PLAIN,
            field=thresholds((None, "blue")))
    d.panel("stat", "Waiting for approval", [q('sum(fciq_users{status="pending"}) or vector(0)')], 4, 4,
            options=STAT, field=thresholds((None, "green"), (1, "orange")),
            description="Self-registered accounts an admin has not approved yet.")
    d.panel("stat", "Datasets", [q("sum(fciq_datasets)")], 4, 4, options=STAT_PLAIN, field=thresholds((None, "blue")))
    d.panel("stat", "Dataset storage", [q("fciq_dataset_storage_bytes")], 4, 4, unit="bytes", options=STAT_PLAIN,
            field=thresholds((None, "blue")))
    d.panel("stat", "Stored simulation runs", [q("fciq_simulation_runs_stored")], 4, 4, options=STAT_PLAIN,
            field=thresholds((None, "blue")))
    d.panel("stat", "Saved scenarios", [q("fciq_saved_scenarios")], 4, 4, options=STAT_PLAIN,
            field=thresholds((None, "blue")))

    d.row("Recent errors")
    d.panel("logs", "Errors and warnings (all services)",
            [lq('{service=~".+", level=~"error|fatal|panic|warn|warning"}')], 24, 9, ds=LOKI, options=LOGS)
    return d


# ---------------------------------------------------------------- 2 server

def server() -> Dash:
    d = Dash("fciq-server", "FoodChainIQ · Server", "CPU, memory, disk and network of the server, and of "
             "each container.", ["server"])
    d.row("Host")
    d.panel("timeseries", "CPU usage by mode",
            [q('100 * sum by (mode) (rate(node_cpu_seconds_total{mode!="idle"}[5m])) '
               '/ scalar(count(count by (cpu) (node_cpu_seconds_total)))', "{{mode}}")], 12, 8, unit="percent",
            options=TS, field={**TS_FIELD, "min": 0,
                               "custom": {**TS_FIELD["custom"], "stacking": {"mode": "normal"}, "fillOpacity": 40}})
    d.panel("timeseries", "Load average",
            [q("node_load1", "1 min"), q("node_load5", "5 min"), q("node_load15", "15 min"),
             q("count(count by (cpu) (node_cpu_seconds_total))", "CPUs")], 12, 8, options=TS, field=TS_FIELD)
    d.panel("timeseries", "Memory", [
        q("node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes", "Used"),
        q("node_memory_MemAvailable_bytes", "Available"),
        q("node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes", "Swap used"),
    ], 12, 8, unit="bytes", options=TS, field=TS_FIELD)
    d.panel("timeseries", "Disk usage", [
        q(f'100 * (1 - node_filesystem_avail_bytes{{{FS}}} / node_filesystem_size_bytes{{{FS}}})', "{{mountpoint}}")],
        12, 8, unit="percent", options=TS, field={**TS_FIELD, "min": 0, "max": 100})
    d.panel("timeseries", "Disk I/O", [
        q('sum by (device) (rate(node_disk_read_bytes_total[5m]))', "read {{device}}"),
        q('-sum by (device) (rate(node_disk_written_bytes_total[5m]))', "write {{device}}"),
    ], 12, 8, unit="Bps", options=TS, field=TS_FIELD, description="Writes are drawn below the axis.")
    d.panel("timeseries", "Network (containers)", [
        q('sum by (name) (rate(container_network_receive_bytes_total{name=~".+"}[5m]))', "in {{name}}"),
        q('-sum by (name) (rate(container_network_transmit_bytes_total{name=~".+"}[5m]))', "out {{name}}"),
    ], 12, 8, unit="Bps", options=TS, field=TS_FIELD,
        description="Traffic of each container; out is drawn below the axis. The web container carries the "
                    "visitors' traffic.")

    d.row("Containers")
    d.panel("timeseries", "CPU per container",
            [q('100 * sum by (name) (rate(container_cpu_usage_seconds_total{name=~".+"}[5m]))', "{{name}}")],
            12, 9, unit="percent", options=TS, field=TS_FIELD, description="100% = one full CPU core.")
    d.panel("timeseries", "Memory per container",
            [q('sum by (name) (container_memory_working_set_bytes{name=~".+"})', "{{name}}")],
            12, 9, unit="bytes", options=TS, field=TS_FIELD)
    d.panel("table", "Containers now", [
        q('sum by (name) (container_memory_working_set_bytes{name=~".+"})', instant=True, format="table"),
        q('100 * sum by (name) (rate(container_cpu_usage_seconds_total{name=~".+"}[5m]))', instant=True,
          format="table"),
        q('time() - max by (name) (container_start_time_seconds{name=~".+"})', instant=True, format="table"),
    ], 24, 9, options=TABLE, transformations=[
        {"id": "merge", "options": {}},
        {"id": "organize", "options": {"excludeByName": {"Time": True},
                                       "renameByName": {"name": "Container", "Value #A": "Memory",
                                                        "Value #B": "CPU %", "Value #C": "Running for"}}},
    ], overrides=[
        {"matcher": {"id": "byName", "options": "Memory"}, "properties": [{"id": "unit", "value": "bytes"}]},
        {"matcher": {"id": "byName", "options": "CPU %"}, "properties": [{"id": "unit", "value": "percent"},
                                                                          {"id": "decimals", "value": 1}]},
        {"matcher": {"id": "byName", "options": "Running for"}, "properties": [{"id": "unit", "value": "s"}]},
    ])
    return d


# ---------------------------------------------------------------- 3 database

def database() -> Dash:
    d = Dash("fciq-database", "FoodChainIQ · Database", "PostgreSQL health: connections, throughput, cache, "
             "size, locks.", ["database"])
    db = 'datname="$db"'
    d.var({"name": "db", "label": "Database", "type": "query", "datasource": PROM,
           "query": {"query": 'label_values(pg_database_size_bytes{datname!~"template.*|postgres"}, datname)',
                     "refId": "db"},
           "definition": 'label_values(pg_database_size_bytes{datname!~"template.*|postgres"}, datname)',
           "refresh": 2, "current": {}, "includeAll": False})
    d.row("Status")
    d.panel("stat", "PostgreSQL", [q("pg_up", instant=True)], 4, 4, field=UP_MAP, options=STAT)
    d.panel("stat", "Uptime", [q("time() - pg_postmaster_start_time_seconds")], 4, 4, unit="s",
            options=STAT_PLAIN, field={"decimals": 0, **thresholds((None, "blue"))})
    d.panel("stat", "Size", [q(f"pg_database_size_bytes{{{db}}}")], 4, 4, unit="bytes", options=STAT_PLAIN,
            field=thresholds((None, "blue")))
    d.panel("stat", "Connections in use",
            [q(f"100 * sum(pg_stat_database_numbackends) / max(pg_settings_max_connections)")], 4, 4,
            unit="percent", options=STAT, field=thresholds((None, "green"), (70, "orange"), (90, "red")))
    d.panel("stat", "Cache hit ratio",
            [q(f"100 * sum(rate(pg_stat_database_blks_hit{{{db}}}[5m])) / clamp_min(sum(rate(pg_stat_database_blks_hit{{{db}}}[5m])) + sum(rate(pg_stat_database_blks_read{{{db}}}[5m])), 1e-9)")],
            4, 4, unit="percent", options=STAT, field={"decimals": 1, **thresholds((None, "red"), (90, "orange"), (98, "green"))},
            description="Share of reads served from memory. Below ~95% the database is short of memory.")
    d.panel("stat", "Deadlocks (24 h)", [q(f"increase(pg_stat_database_deadlocks{{{db}}}[24h])")], 4, 4,
            options=STAT, field={"decimals": 0, **thresholds((None, "green"), (1, "red"))})
    d.row("Activity")
    d.panel("timeseries", "Connections by state",
            [q('sum by (state) (pg_stat_activity_count{datname="$db"})', "{{state}}"),
             q("max(pg_settings_max_connections)", "max")], 12, 8, options=TS, field=TS_FIELD)
    d.panel("timeseries", "Transactions / s",
            [q(f"rate(pg_stat_database_xact_commit{{{db}}}[5m])", "commits"),
             q(f"rate(pg_stat_database_xact_rollback{{{db}}}[5m])", "rollbacks")], 12, 8, unit="ops",
            options=TS, field=TS_FIELD)
    d.panel("timeseries", "Rows / s", [
        q(f"rate(pg_stat_database_tup_fetched{{{db}}}[5m])", "fetched"),
        q(f"rate(pg_stat_database_tup_inserted{{{db}}}[5m])", "inserted"),
        q(f"rate(pg_stat_database_tup_updated{{{db}}}[5m])", "updated"),
        q(f"rate(pg_stat_database_tup_deleted{{{db}}}[5m])", "deleted"),
    ], 12, 8, unit="ops", options=TS, field=TS_FIELD)
    d.panel("timeseries", "Database size", [q(f"pg_database_size_bytes{{{db}}}", "{{datname}}")], 12, 8,
            unit="bytes", options=TS, field=TS_FIELD)
    d.panel("timeseries", "Locks by mode", [q('sum by (mode) (pg_locks_count{datname="$db"})', "{{mode}}")],
            12, 8, options=TS, field=TS_FIELD)
    d.panel("timeseries", "Temporary files written", [q(f"rate(pg_stat_database_temp_bytes{{{db}}}[5m])", "temp")],
            12, 8, unit="Bps", options=TS, field=TS_FIELD,
            description="Queries that spill to disk; steady growth means work_mem is too small.")
    d.row("Database logs")
    d.panel("logs", "PostgreSQL log", [lq('{service="db"}')], 24, 8, ds=LOKI, options=LOGS)
    return d


# ---------------------------------------------------------------- 4 logs

def logs() -> Dash:
    d = Dash("fciq-logs", "FoodChainIQ · Application logs", "Logs of every service, searchable.", ["logs"],
             time_from="now-1h")
    d.var({"name": "service", "label": "Service", "type": "query", "datasource": LOKI,
           "query": {"label": "service", "refId": "svc", "stream": "", "type": 1},
           "definition": "label_values(service)", "refresh": 2, "includeAll": True, "multi": True,
           "allValue": ".+", "current": {"text": "All", "value": "$__all"}})
    d.var({"name": "search", "label": "Search", "type": "textbox", "query": "",
           "current": {"text": "", "value": ""}})
    d.panel("timeseries", "Log lines by service",
            [lq('sum by (service) (count_over_time({service=~"$service"} |~ "(?i)$search" [$__auto]))',
                legend="{{service}}")], 12, 7, ds=LOKI, options=TS,
            field=BARS)
    d.panel("timeseries", "Errors and warnings by service",
            [lq('sum by (service, level) (count_over_time({service=~"$service", level=~"error|fatal|panic|warn|warning"} [$__auto]))',
                legend="{{service}} {{level}}")], 12, 7, ds=LOKI, options=TS,
            field=BARS)
    d.panel("logs", "Logs", [lq('{service=~"$service"} |~ "(?i)$search"')], 24, 16, ds=LOKI, options=LOGS)
    d.panel("logs", "Backend errors (with tracebacks)",
            [lq('{service="backend"} |~ "(?i)(error|exception|traceback)" != "\\"event\\": \\"request\\""')],
            24, 9, ds=LOKI, options=LOGS)
    return d


# ---------------------------------------------------------------- 5 user access

def access() -> Dash:
    d = Dash("fciq-access", "FoodChainIQ · User access", "Who uses the platform: sign-ins, failed sign-ins, "
             "requests per user and the full access log.", ["access", "security"], time_from="now-24h")
    d.var({"name": "user", "label": "User (email, regex)", "type": "textbox", "query": ".*",
           "current": {"text": ".*", "value": ".*"}})
    req = f'{BACKEND_REQ} | user=~"$user"'
    d.row("Summary")
    d.panel("stat", "Active users",
            [lq(f'count(sum by (user) (count_over_time({BACKEND_REQ} | user != "" [$__range])))', instant=True)],
            4, 4, ds=LOKI, options=STAT_PLAIN, field=thresholds((None, "blue")),
            description="Distinct signed-in users in the selected time range.")
    d.panel("stat", "Sign-ins",
            [lq(f'sum(count_over_time({BACKEND_LOGIN} | result="success" [$__range]))', instant=True)],
            4, 4, ds=LOKI, options=STAT_PLAIN, field=thresholds((None, "green")))
    d.panel("stat", "Failed sign-ins",
            [lq(f'sum(count_over_time({BACKEND_LOGIN} | result!="success" [$__range]))', instant=True)],
            4, 4, ds=LOKI, options=STAT, field=thresholds((None, "green"), (10, "orange"), (50, "red")))
    d.panel("stat", "Visitor IPs",
            [lq(f'count(sum by (ip) (count_over_time({BACKEND_REQ} [$__range])))', instant=True)],
            4, 4, ds=LOKI, options=STAT_PLAIN, field=thresholds((None, "blue")))
    d.panel("stat", "API requests",
            [lq(f'sum(count_over_time({BACKEND_REQ} [$__range]))', instant=True)],
            4, 4, ds=LOKI, options=STAT_PLAIN, field=thresholds((None, "blue")))
    d.panel("stat", "Denied requests (401/403)",
            [lq(f'sum(count_over_time({BACKEND_REQ} | status=~"401|403" [$__range]))', instant=True)],
            4, 4, ds=LOKI, options=STAT, field=thresholds((None, "green"), (50, "orange"), (500, "red")))

    d.row("Sign-ins")
    d.panel("timeseries", "Sign-ins by result",
            [lq(f'sum by (result) (count_over_time({BACKEND_LOGIN} [$__auto]))', legend="{{result}}")],
            12, 8, ds=LOKI, options=TS,
            field=BARS,
            overrides=[{"matcher": {"id": "byName", "options": n},
                        "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]}
                       for n, c in (("success", "green"), ("failed", "red"), ("rate_limited", "dark-red"),
                                    ("pending", "orange"), ("rejected", "purple"))])
    d.panel("table", "Failed sign-ins by IP and account",
            [lq(f'topk(20, sum by (ip, email, result) (count_over_time({BACKEND_LOGIN} | result!="success" [$__range])))',
                instant=True)], 12, 8, ds=LOKI, options={**TABLE, "sortBy": [{"displayName": "Attempts", "desc": True}]},
            transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                             "renameByName": {"Value #A": "Attempts", "ip": "IP",
                                                                              "email": "Account", "result": "Result"}}}],
            description="Many failures from one IP suggest password guessing.")
    d.panel("logs", "Sign-in events", [lq(
        f'{BACKEND_LOGIN} | email=~"$user" | line_format "{{{{.result | upper}}}}  {{{{.email}}}}  from {{{{.ip}}}}  ({{{{.user_agent}}}})"')],
        24, 8, ds=LOKI, options={**LOGS, "wrapLogMessage": False})

    d.row("Usage")
    d.panel("table", "Requests per user",
            [lq(f'topk(25, sum by (user, role) (count_over_time({BACKEND_REQ} | user != "" | user=~"$user" [$__range])))',
                instant=True)], 12, 9, ds=LOKI, options={**TABLE, "sortBy": [{"displayName": "Requests", "desc": True}]},
            transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                             "renameByName": {"Value #A": "Requests", "user": "User",
                                                                              "role": "Role"}}}])
    d.panel("timeseries", "Requests by user",
            [lq(f'topk(8, sum by (user) (count_over_time({req} | user != "" [$__auto])))', legend="{{user}}")],
            12, 9, ds=LOKI, options=TS, field=BARS)
    d.panel("table", "Most used endpoints",
            [lq(f'topk(15, sum by (method, route) (count_over_time({req} [$__range])))', instant=True)],
            12, 9, ds=LOKI, options={**TABLE, "sortBy": [{"displayName": "Requests", "desc": True}]},
            transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                             "renameByName": {"Value #A": "Requests", "route": "Endpoint",
                                                                              "method": "Method"}}}])
    d.panel("table", "Slowest endpoints (average)",
            [lq(f'topk(15, avg by (method, route) (avg_over_time({req} | unwrap duration_ms [$__range])))',
                instant=True)], 12, 9, ds=LOKI, options={**TABLE, "sortBy": [{"displayName": "Average", "desc": True}]},
            transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                             "renameByName": {"Value #A": "Average", "route": "Endpoint",
                                                                              "method": "Method"}}}],
            overrides=[{"matcher": {"id": "byName", "options": "Average"},
                        "properties": [{"id": "unit", "value": "ms"}, {"id": "decimals", "value": 0}]}])

    d.row("Access log")
    d.panel("logs", "API access log", [lq(
        f'{req} | line_format "{{{{.status}}}} {{{{.method}}}} {{{{.path}}}}  {{{{.duration_ms}}}} ms  '
        f'user={{{{or .user \\"-\\"}}}}  ip={{{{.ip}}}}"')], 24, 14, ds=LOKI,
        options={**LOGS, "wrapLogMessage": False})
    d.panel("logs", "Edge access log (Caddy)", [lq(
        '{job="caddy"} | json | line_format "{{.status}} {{.request_method}} {{.request_host}}{{.request_uri}}  '
        'ip={{.request_client_ip}}"')], 24, 10, ds=LOKI, options={**LOGS, "wrapLogMessage": False},
        description="Every request that reached the server, including the website and admin.foodchainiq.se. "
                    "Empty until Caddy writes an access log (see documentation/monitoring.md).")
    return d


if __name__ == "__main__":
    for build in (overview, server, database, logs, access):
        dash = build()
        dash.save()
        print(f"{dash.d['uid']}: {len([p for p in dash.d['panels'] if p['type'] != 'row'])} panels")
