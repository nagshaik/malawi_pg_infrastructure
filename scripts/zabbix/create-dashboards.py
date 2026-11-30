#!/usr/bin/env python3
"""
Create (or update in place) one Zabbix dashboard per resource type for the
malawi-pg environment. Written for Zabbix 7.4 (72-column dashboard grid).

Dashboards (all named "malawi-pg · <name>"):
  Overview, EC2 hosts, RDS MySQL, Redis, Elasticsearch, EKS, MSK (Kafka), MongoDB,
  Public endpoints, us-east-2 websites

Graphs select data by host and item-name patterns; single-value tiles are
resolved to item IDs at build time. Every pattern is checked against the live
items first and reported, so empty widgets show up in the output.

Environment: ZBX_URL, ZBX_TOKEN (or ZBX_TOKEN_FILE), ZBX_INSECURE=1 for a
self-signed frontend certificate, DRY_RUN=1 to only check patterns.
Re-running is safe: an existing dashboard with the same name is replaced.
"""
import re
import json
import os
import random
import ssl
import string
import sys
import urllib.request

URL = os.environ["ZBX_URL"]
TOKEN = os.environ.get("ZBX_TOKEN") or open(os.path.expanduser(
    os.environ.get("ZBX_TOKEN_FILE", "~/.zbx_token"))).read().strip()
CTX = ssl._create_unverified_context() if os.environ.get("ZBX_INSECURE") == "1" else None
DRY = os.environ.get("DRY_RUN") == "1"
PREFIX = "malawi-pg · "

INT, STR, GROUP, HOST, ITEM = 0, 1, 2, 3, 4
COLORS = ["42A5F5", "FF7043", "66BB6A", "AB47BC", "FFCA28", "26C6DA", "EC407A", "8D6E63"]

EC2_HOSTS = ["malawi-pg-bastion-host", "malawi-pg-mongodb", "malawi-pg-elasticsearch-1",
             "malawi-pg-kibana", "malawi-pg-aws-proxy"]
WEBSITES = ["AzamPay-Website", "AzamPesa-Website"]
GROUPS = ["AWS/malawi-pg", "AWS/malawi-pg/EKS", "AWS/malawi-pg/Web", "AWS/us-east-2/Websites"]


def api(method, params):
    req = urllib.request.Request(URL, data=json.dumps(
        {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode(),
        headers={"Content-Type": "application/json-rpc", "Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, context=CTX, timeout=120) as r:
        resp = json.load(r)
    if "error" in resp:
        raise RuntimeError(f"{method}: {resp['error'].get('data') or resp['error']}")
    return resp["result"]


# ---------------------------------------------------------------- lookups
groupid = {g["name"]: g["groupid"] for g in api("hostgroup.get", {"filter": {"name": GROUPS},
                                                                 "output": ["groupid", "name"]})}
missing = [g for g in GROUPS if g not in groupid]
if missing:
    sys.exit(f"host groups missing (run onboard-malawi-pg.py first): {missing}")

hosts = {h["host"]: h["hostid"] for h in api("host.get", {"groupids": list(groupid.values()),
                                                          "output": ["hostid", "host"]})}
_items = {}


def items_of(host):
    if host not in _items:
        _items[host] = api("item.get", {"hostids": hosts[host], "output": ["itemid", "name"],
                                        "webitems": True}) if host in hosts else []
    return _items[host]


warnings = []


def zmatch(text, pattern):
    """Zabbix widget pattern: only '*' is a wildcard ('[' and ']' are literal)."""
    return re.fullmatch(".*".join(re.escape(p) for p in pattern.split("*")), text) is not None


def has_items(host, pattern):
    return any(zmatch(i["name"], pattern) for i in items_of(host))


def check(label, host_patterns, item_patterns):
    n = 0
    for h in hosts:
        if any(zmatch(h, p) for p in host_patterns):
            n += sum(1 for i in items_of(h)
                     if any(zmatch(i["name"], p) for p in item_patterns))
    if n == 0:
        warnings.append(f"{label}: no items match {host_patterns} / {item_patterns}")
    return n


def itemid(host, name):
    for i in items_of(host):
        if i["name"] == name:
            return i["itemid"]
    warnings.append(f"tile: item '{name}' not found on {host}")
    return None


# ---------------------------------------------------------------- widgets
def ref():
    return "".join(random.choices(string.ascii_uppercase, k=5))


def widget(wtype, name, x, y, w, h, fields):
    return {"type": wtype, "name": name, "x": x, "y": y, "width": w, "height": h,
            "view_mode": 0, "fields": [{"type": t, "name": n, "value": str(v)} for t, n, v in fields]}


def group_fields(names):
    return [(GROUP, f"groupids.{i}", groupid[g]) for i, g in enumerate(names)]


def host_fields(names):
    return [(HOST, f"hostids.{i}", hosts[h]) for i, h in enumerate(n for n in names if n in hosts)]


def graph(name, x, y, w, h, datasets, label=None):
    """datasets: list of (host_patterns, item_patterns). One colour per dataset."""
    f = []
    for d, (hp, ip) in enumerate(datasets):
        check(label or name, hp, ip)
        f += [(STR, f"ds.{d}.hosts.{i}", p) for i, p in enumerate(hp)]
        f += [(STR, f"ds.{d}.items.{i}", p) for i, p in enumerate(ip)]
        f += [(STR, f"ds.{d}.color", COLORS[d % len(COLORS)]), (INT, f"ds.{d}.type", 0),
              (INT, f"ds.{d}.width", 2), (INT, f"ds.{d}.fill", 1)]
    f += [(INT, "legend", 1), (INT, "legend_lines", 4)]
    return widget("svggraph", name, x, y, w, h, f)


def tile(name, x, y, w, h, host, item_name, decimals=None):
    iid = itemid(host, item_name)
    f = [(ITEM, "itemid.0", iid or 0), (STR, "description", name), (INT, "desc_size", 15),
         (INT, "value_size", 35)]
    if decimals is not None:
        f.append((INT, "decimal_places", decimals))
    return widget("item", name, x, y, w, h, f) if iid else None


def problems(name, x, y, w, h, groups=None, host_names=None):
    f = [(INT, "show", 3), (INT, "show_tags", 0), (STR, "reference", ref())]
    f += group_fields(groups or []) + host_fields(host_names or [])
    return widget("problems", name, x, y, w, h, f)


def problems_by_severity(name, x, y, w, h, groups):
    return widget("problemsbysv", name, x, y, w, h,
                  [(INT, "show_type", 1), (STR, "reference", ref())] + group_fields(groups))


def host_availability(name, x, y, w, h, groups):
    return widget("hostavail", name, x, y, w, h, group_fields(groups))


def web_monitoring(name, x, y, w, h, groups):
    return widget("web", name, x, y, w, h, group_fields(groups))


def top_hosts(name, x, y, w, h, columns, groups=None, host_names=None):
    """columns: list of (title, item_name or None for host name, min, max)."""
    f = group_fields(groups or []) + host_fields(host_names or [])
    for c, (title, item, lo, hi) in enumerate(columns):
        f.append((STR, f"columns.{c}.name", title))
        if item is None:
            f.append((INT, f"columns.{c}.data", 2))
            continue
        check(f"{name} / {title}", host_names or ["*"], [item])
        f += [(INT, f"columns.{c}.data", 1), (STR, f"columns.{c}.item", item),
              (INT, f"columns.{c}.display", 2 if hi else 1), (INT, f"columns.{c}.decimal_places", 1)]
        if hi:
            f += [(STR, f"columns.{c}.min", lo), (STR, f"columns.{c}.max", hi),
                  (STR, f"columnsthresholds.{c}.color.0", "FFCA28"),
                  (STR, f"columnsthresholds.{c}.threshold.0", "70"),
                  (STR, f"columnsthresholds.{c}.color.1", "FF465C"),
                  (STR, f"columnsthresholds.{c}.threshold.1", "90")]
    f += [(INT, "column", 1), (INT, "count", 20)]
    return widget("tophosts", name, x, y, w, h, f)


def row_of_tiles(y, h, host, specs):
    w = 72 // len(specs)
    return [tile(title, i * w, y, w, h, host, item) for i, (title, item) in enumerate(specs)]


LINUX_COLUMNS = [("Host", None, None, None),
                 ("CPU %", "CPU utilization", "0", "100"),
                 ("Memory %", "Memory utilization", "0", "100"),
                 ("Disk / %", "FS [/]: Space: Used, in %", "0", "100"),
                 ("Load 1m", "Load average (1m avg)", None, None),
                 ("Uptime", "System uptime", None, None)]

# ---------------------------------------------------------------- dashboards
DASHBOARDS = {}

# Hosts whose network-interface discovery has produced items (a newly registered
# host gets them only after its first hourly net.if.discovery run).
NET_HOSTS = [h for h in EC2_HOSTS if has_items(h, "Interface *: Bits received")]
for h in sorted(set(EC2_HOSTS) - set(NET_HOSTS)):
    print(f"NOTE: {h} has no interface items yet, left out of the network graphs (re-run later)")

DASHBOARDS["Overview"] = [
    problems_by_severity("Problems by severity", 0, 0, 72, 3, GROUPS),
    host_availability("Host availability", 0, 3, 36, 3, GROUPS),
    web_monitoring("Web checks", 36, 3, 36, 3, ["AWS/malawi-pg/Web", "AWS/us-east-2/Websites"]),
    problems("Current problems", 0, 6, 72, 7, groups=GROUPS),
    top_hosts("Servers (EC2 + us-east-2 websites)", 0, 13, 72, 6, LINUX_COLUMNS,
              host_names=EC2_HOSTS + WEBSITES),
]

DASHBOARDS["EC2 hosts"] = [
    top_hosts("EC2 hosts", 0, 0, 72, 5, LINUX_COLUMNS, host_names=EC2_HOSTS),
    graph("CPU utilization", 0, 5, 36, 5, [([h], ["CPU utilization"]) for h in EC2_HOSTS]),
    graph("Memory utilization", 36, 5, 36, 5, [([h], ["Memory utilization"]) for h in EC2_HOSTS]),
    graph("Disk / used %", 0, 10, 36, 5, [([h], ["FS [/]: Space: Used, in %"]) for h in EC2_HOSTS]),
    graph("Load average (1m)", 36, 10, 36, 5, [([h], ["Load average (1m avg)"]) for h in EC2_HOSTS]),
    graph("Network in", 0, 15, 36, 5, [([h], ["Interface *: Bits received"]) for h in NET_HOSTS]),
    graph("Network out", 36, 15, 36, 5, [([h], ["Interface *: Bits sent"]) for h in NET_HOSTS]),
    problems("Problems", 0, 20, 72, 5, host_names=EC2_HOSTS),
]

MSK = ["malawi-pg-msk-b1", "malawi-pg-msk-b2"]
if all(h in hosts for h in MSK):
    DASHBOARDS["MSK (Kafka)"] = [
        tile("b-1 active controller", 0, 0, 18, 3, MSK[0], "Controller: active"),
        tile("b-2 active controller", 18, 0, 18, 3, MSK[1], "Controller: active"),
        tile("b-1 partitions", 36, 0, 18, 3, MSK[0], "Partitions: total"),
        tile("b-2 partitions", 54, 0, 18, 3, MSK[1], "Partitions: total"),
        graph("Under-replicated / under min ISR / offline partitions", 0, 3, 72, 5,
              [([h], ["Partitions: under-replicated"]) for h in MSK]
              + [([h], ["Partitions: under min ISR"]) for h in MSK]
              + [([h], ["Partitions: offline"]) for h in MSK]),
        graph("Bytes in", 0, 8, 36, 5, [([h], ["Throughput: bytes in"]) for h in MSK]),
        graph("Bytes out", 36, 8, 36, 5, [([h], ["Throughput: bytes out"]) for h in MSK]),
        graph("Messages in", 0, 13, 36, 5, [([h], ["Throughput: messages in"]) for h in MSK]),
        graph("Data disk free %", 36, 13, 36, 5, [([h], ["Data disk: free, in %"]) for h in MSK]),
        graph("Leaders per broker", 0, 18, 36, 5, [([h], ["Partitions: leaders"]) for h in MSK]),
        problems("Problems", 36, 18, 36, 5, host_names=MSK),
    ]
else:
    print("NOTE: MSK hosts not found, skipping the MSK dashboard (run setup-msk.py first)")

MONGO = "malawi-pg-mongodb"
if has_items(MONGO, "Operations: query, rate"):
    DASHBOARDS["MongoDB"] = row_of_tiles(0, 3, MONGO, [
        ("Ping", "Ping"), ("Version", "MongoDB version"), ("Uptime", "Uptime"),
        ("Connections", "Connections, current"), ("Available connections", "Connections, available")]) + [
        graph("Operations per second", 0, 3, 72, 5,
              [([MONGO], [f"Operations: {op}, rate"]) for op in
               ("query", "insert", "update", "delete", "getmore", "command")]),
        graph("Connections", 0, 8, 36, 5, [([MONGO], ["Connections, current"]),
                                           ([MONGO], ["Connections, active"]),
                                           ([MONGO], ["New connections, rate"])]),
        graph("Queues (readers / writers waiting)", 36, 8, 36, 5,
              [([MONGO], ["Current queue: readers"]), ([MONGO], ["Current queue: writers"])]),
        graph("Memory", 0, 13, 36, 5, [([MONGO], ["Memory: resident"]), ([MONGO], ["Memory: virtual"])]),
        graph("Network", 36, 13, 36, 5, [([MONGO], ["Bytes in, rate"]), ([MONGO], ["Bytes out, rate"])]),
        graph("Documents per second", 0, 18, 36, 5,
              [([MONGO], [f"Document: {d}, rate"]) for d in ("inserted", "updated", "deleted", "returned")]),
        graph("Host CPU / memory / disk", 36, 18, 36, 5,
              [([MONGO], ["CPU utilization"]), ([MONGO], ["Memory utilization"]),
               ([MONGO], ["FS [/]: Space: Used, in %"])]),
        problems("Problems", 0, 23, 72, 5, host_names=[MONGO]),
    ]
else:
    print("NOTE: MongoDB template not linked yet, skipping the MongoDB dashboard "
          "(link it with onboard-malawi-pg.py + MONGODB_PASSWORD, then re-run)")

RDS = "malawi-pg-rds-mysql"
DASHBOARDS["RDS MySQL"] = row_of_tiles(0, 3, RDS, [
    ("Status", "Status"), ("Uptime", "Uptime"), ("Threads connected", "Threads connected"),
    ("Buffer pool utilization", "Buffer pool utilization"), ("CPU", "CPU: Utilization"),
    ("Storage free", "Storage: Space free")]) + [
    graph("Queries per second", 0, 3, 36, 5, [([RDS], ["Queries per second"]),
                                              ([RDS], ["Slow queries per second"])]),
    graph("Connections", 36, 3, 36, 5, [([RDS], ["Threads connected"]),
                                        ([RDS], ["Connections per second"])]),
    graph("CPU utilization (CloudWatch)", 0, 8, 36, 5, [([RDS], ["CPU: Utilization"])]),
    graph("Freeable memory (CloudWatch)", 36, 8, 36, 5, [([RDS], ["Memory, freeable"])]),
    graph("Disk IOPS", 0, 13, 36, 5, [([RDS], ["Disk: Read IOPS"]), ([RDS], ["Disk: Write IOPS"])]),
    graph("Disk latency", 36, 13, 36, 5, [([RDS], ["Disk: Read latency"]),
                                          ([RDS], ["Disk: Write latency"])]),
    graph("Free storage", 0, 18, 36, 5, [([RDS], ["Storage: Space free"])]),
    problems("Problems", 36, 18, 36, 5, host_names=[RDS]),
]

REDIS = "malawi-pg-redis"
DASHBOARDS["Redis"] = row_of_tiles(0, 3, REDIS, [
    ("Uptime", "Uptime"), ("Connected clients", "Connected clients"), ("Memory used", "Memory used"),
    ("Fragmentation ratio", "Memory fragmentation ratio")]) + [
    graph("Operations per second", 0, 3, 36, 5, [([REDIS], ["Instantaneous operations per sec"])]),
    graph("Connected clients", 36, 3, 36, 5, [([REDIS], ["Connected clients"])]),
    graph("Memory", 0, 8, 36, 5, [([REDIS], ["Memory used"]), ([REDIS], ["Memory used peak"]),
                                  ([REDIS], ["Memory used RSS"])]),
    graph("Keyspace hits / misses", 36, 8, 36, 5, [([REDIS], ["Keyspace hits"]),
                                                   ([REDIS], ["Keyspace misses"])]),
    graph("Evicted keys / rejected connections", 0, 13, 36, 5, [([REDIS], ["Evicted keys"]),
                                                                ([REDIS], ["Rejected connections"])]),
    problems("Problems", 36, 13, 36, 5, host_names=[REDIS]),
]

ES, ESN = "malawi-pg-elasticsearch-cluster", "malawi-pg-elasticsearch-1"
DASHBOARDS["Elasticsearch"] = row_of_tiles(0, 3, ES, [
    ("Cluster health", "Cluster health status"), ("Nodes", "Number of nodes"),
    ("Unassigned shards", "Number of unassigned shards"), ("Cluster uptime", "Cluster uptime")]) + [
    graph("JVM heap used %", 0, 3, 36, 5, [([ES], ["ES *: Percent of JVM heap currently in use"])]),
    graph("Latency", 36, 3, 36, 5, [([ES], ["ES *: Query latency"]), ([ES], ["ES *: Indexing latency"]),
                                    ([ES], ["ES *: Fetch latency"])]),
    graph("Query / fetch rate", 0, 8, 36, 5, [([ES], ["ES *: Rate of queries"]),
                                              ([ES], ["ES *: Rate of fetch"])]),
    graph("Thread pool rejections", 36, 8, 36, 5,
          [([ES], ["ES *: Search thread pool executor tasks rejected"]),
           ([ES], ["ES *: Write thread pool executor tasks rejected"])]),
    graph("Node host CPU / memory", 0, 13, 36, 5, [([ESN], ["CPU utilization"]),
                                                   ([ESN], ["Memory utilization"])]),
    graph("Node host disk / used %", 36, 13, 36, 5, [([ESN], ["FS [/*]: Space: Used, in %"])]),
    problems("Problems", 0, 18, 72, 5, host_names=[ES, ESN, "malawi-pg-kibana"]),
]

KS, KN = "malawi-pg-eks-cluster-state", "malawi-pg-eks-nodes"
DASHBOARDS["EKS"] = row_of_tiles(0, 3, KS, [
    ("Nodes", "Node count"), ("Deployments", "Deployment count"), ("Services", "Service count"),
    ("StatefulSets", "StatefulSet count"), ("Jobs", "Job count"), ("CronJobs", "CronJob count")]) + [
    graph("CPU requests per node (cores)", 0, 3, 36, 5, [([KN], ["Node [*] Requests: CPU"])]),
    graph("CPU limits per node (cores)", 36, 3, 36, 5, [([KN], ["Node [*] Limits: CPU"])]),
    graph("Memory requests per node", 0, 8, 36, 5, [([KN], ["Node [*] Requests: Memory"])]),
    graph("Memory limits per node", 36, 8, 36, 5, [([KN], ["Node [*] Limits: Memory"])]),
    graph("Pods per node", 0, 13, 36, 5, [([KN], ["Node [*] Used: Pods"])]),
    graph("Allocatable CPU / memory", 36, 13, 36, 5, [([KS], ["Node [*]: CPU allocatable"])]),
    problems("Problems", 0, 18, 72, 6, groups=["AWS/malawi-pg/EKS"]),
]

PE = "malawi-pg-public-endpoints"
DASHBOARDS["Public endpoints"] = [
    web_monitoring("Web checks", 0, 0, 36, 4, ["AWS/malawi-pg/Web"]),
    problems("Problems", 36, 0, 36, 4, host_names=[PE]),
    graph("Response time /health/ready", 0, 4, 72, 6,
          [([PE], ['Response time for step "health/ready" of scenario "payments-*']),
           ([PE], ['Response time for step "health/ready" of scenario "zm-*'])]),
    graph("Response code /health/ready", 0, 10, 36, 5,
          [([PE], ['Response code for step "health/ready" of scenario *'])]),
    graph("Failed step (0 = OK)", 36, 10, 36, 5, [([PE], ['Failed step of scenario *'])]),
]

DASHBOARDS["us-east-2 websites"] = [
    top_hosts("Website servers", 0, 0, 72, 4, LINUX_COLUMNS, host_names=WEBSITES),
    tile("azampay.com certificate expires", 0, 4, 36, 3, "AzamPay-Website", "[azampay.com]: Expires on"),
    tile("azampesa.co.tz certificate expires", 36, 4, 36, 3, "AzamPesa-Website",
         "[azampesa.co.tz]: Expires on"),
    graph("Homepage response time", 0, 7, 36, 5,
          [([h], ['Response time for step "home" of scenario *']) for h in WEBSITES]),
    graph("CPU utilization", 36, 7, 36, 5, [([h], ["CPU utilization"]) for h in WEBSITES]),
    graph("Memory utilization", 0, 12, 36, 5, [([h], ["Memory utilization"]) for h in WEBSITES]),
    graph("Disk / used %", 36, 12, 36, 5, [([h], ["FS [/]: Space: Used, in %"]) for h in WEBSITES]),
    problems("Problems", 0, 17, 72, 5, groups=["AWS/us-east-2/Websites"]),
]

# ---------------------------------------------------------------- apply
print("Pattern / item checks:")
for w in warnings:
    print(f"  WARN {w}")
if not warnings:
    print("  all widgets have matching items")

existing = {d["name"]: d["dashboardid"] for d in api("dashboard.get", {"output": ["dashboardid", "name"]})}
for title, widgets in DASHBOARDS.items():
    name = PREFIX + title
    widgets = [w for w in widgets if w]
    body = {"name": name, "display_period": 30, "auto_start": 1, "private": 0,
            "pages": [{"widgets": widgets}]}
    if DRY:
        print(f"[dry-run] {'update' if name in existing else 'create'} {name} ({len(widgets)} widgets)")
        continue
    if name in existing:
        api("dashboard.update", {"dashboardid": existing[name], **body})
        print(f"updated {name} ({len(widgets)} widgets)")
    else:
        api("dashboard.create", body)
        print(f"created {name} ({len(widgets)} widgets)")
