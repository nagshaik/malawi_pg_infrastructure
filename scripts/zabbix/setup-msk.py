#!/usr/bin/env python3
"""
MSK (Kafka) monitoring for malawi-pg in Zabbix 7.x, via the brokers' open
monitoring (Prometheus) endpoints, polled by the in-VPC proxy.

Creates (idempotent; existing objects are left as they are):
  * template  "malawi-pg MSK broker by Prometheus"
      - HTTP agent raw items for :11001 (JMX exporter) and :11002 (node exporter),
        not stored; the JMX payload (~1.1 MB) is cut down by JavaScript first
        (MSK's exporter ignores name[] filters)
      - dependent items: partition health, controller, throughput, data-disk space
      - triggers: offline / under-replicated / under-min-ISR partitions, data disk,
        exporter not answering
  * hosts     malawi-pg-msk-b1, malawi-pg-msk-b2 (monitored by malawi-pg-aws-proxy)
  * trigger   exactly one active controller across the brokers

Environment: ZBX_URL, ZBX_TOKEN (or ZBX_TOKEN_FILE, default ~/.zbx_token),
ZBX_INSECURE=1, DRY_RUN=1. Broker endpoints: `aws kafka list-nodes`; update
BROKERS if the cluster is rebuilt or scaled.
"""
import json
import os
import ssl
import sys
import urllib.request

URL = os.environ["ZBX_URL"]
TOKEN = os.environ.get("ZBX_TOKEN") or open(os.path.expanduser(
    os.environ.get("ZBX_TOKEN_FILE", "~/.zbx_token"))).read().strip()
CTX = ssl._create_unverified_context() if os.environ.get("ZBX_INSECURE") == "1" else None
DRY = os.environ.get("DRY_RUN") == "1"

TEMPLATE = "malawi-pg MSK broker by Prometheus"
TEMPLATE_GROUP = "Templates/Applications"
HOST_GROUP = "AWS/malawi-pg"
PROXY = "malawi-pg-aws-proxy"
BROKERS = {
    "malawi-pg-msk-b1": "b-1.malawipgkafkacluste.jfmn3k.c1.kafka.eu-central-1.amazonaws.com",
    "malawi-pg-msk-b2": "b-2.malawipgkafkacluste.jfmn3k.c1.kafka.eu-central-1.amazonaws.com",
}

# item types / value types / preprocessing types (Zabbix API constants)
HTTP_AGENT, DEPENDENT, CALCULATED = 19, 18, 15
FLOAT, UNSIGNED, TEXT = 0, 3, 4
PP_CHANGE_PER_SEC, PP_JAVASCRIPT, PP_PROMETHEUS = 10, 21, 22

JMX_FILTER_JS = r"""
var keep = /^kafka_(server_ReplicaManager_Value|controller_KafkaController_Value|server_BrokerTopicMetrics_Count\{name="(BytesInPerSec|BytesOutPerSec|MessagesInPerSec)",?\})/;
return value.split('\n').filter(function (l) { return keep.test(l); }).join('\n').replace(/,\}/g, '}');
""".strip()

NODE_FILTER_JS = r"""
return value.split('\n').filter(function (l) {
  return /^node_filesystem_(avail|size)_bytes\{.*mountpoint="\/kafka\/datalogs"/.test(l);
}).join('\n');
""".strip()


def api(method, params):
    req = urllib.request.Request(URL, data=json.dumps(
        {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode(),
        headers={"Content-Type": "application/json-rpc", "Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, context=CTX, timeout=120) as r:
        resp = json.load(r)
    if "error" in resp:
        raise RuntimeError(f"{method}: {resp['error'].get('data') or resp['error']}")
    return resp["result"]


def create(method, params, label):
    if DRY:
        print(f"  [dry-run] {method} {label}")
        return None
    r = api(method, params)
    print(f"  created {label}")
    return r


def prom(pattern):
    return [{"type": PP_PROMETHEUS, "params": f"{pattern}\nvalue\n", "error_handler": 0,
             "error_handler_params": ""}]


def section(t):
    print(f"\n== {t}")


# ------------------------------------------------------------------ template
section("Template")
tg = api("templategroup.get", {"filter": {"name": [TEMPLATE_GROUP]}, "output": ["groupid"]})
if not tg:
    sys.exit(f"template group {TEMPLATE_GROUP} not found")
found = api("template.get", {"filter": {"host": [TEMPLATE]}, "output": ["templateid"]})
if found:
    tid = found[0]["templateid"]
    print(f"  exists  {TEMPLATE}")
else:
    r = create("template.create", {
        "host": TEMPLATE,
        "groups": [{"groupid": tg[0]["groupid"]}],
        "description": "MSK broker health via open monitoring (Prometheus JMX :11001, node :11002). "
                       "Set {$MSK.BROKER} to the broker DNS name. Created by scripts/zabbix/setup-msk.py.",
        "macros": [{"macro": "{$MSK.BROKER}", "value": "", "description": "Broker DNS name"},
                   {"macro": "{$MSK.DATADISK.FREE.MIN}", "value": "20",
                    "description": "Warn below this % free on /kafka/datalogs"}],
        "tags": [{"tag": "class", "value": "application"}, {"tag": "target", "value": "kafka"}],
    }, TEMPLATE)
    tid = r["templateids"][0] if r else "0"

existing_keys = {i["key_"]: i["itemid"] for i in api("item.get", {"templateids": tid, "output": ["key_"]})} \
    if tid != "0" else {}


def item(key, params):
    if key in existing_keys:
        print(f"  exists  item {key}")
        return existing_keys[key]
    r = create("item.create", {"hostid": tid, "key_": key, **params}, f"item {key}")
    iid = r["itemids"][0] if r else f"dry-{key}"
    existing_keys[key] = iid
    return iid


section("Items")
jmx = item("msk.jmx.raw", {
    "name": "MSK: JMX metrics (filtered)", "type": HTTP_AGENT, "value_type": TEXT,
    "url": "http://{$MSK.BROKER}:11001/metrics", "delay": "2m", "timeout": "30s",
    "history": "0", "trends": "0",
    "preprocessing": [{"type": PP_JAVASCRIPT, "params": JMX_FILTER_JS, "error_handler": 0,
                       "error_handler_params": ""}],
    "tags": [{"tag": "component", "value": "raw"}],
})
node = item("msk.node.raw", {
    "name": "MSK: node metrics (filtered)", "type": HTTP_AGENT, "value_type": TEXT,
    "url": "http://{$MSK.BROKER}:11002/metrics", "delay": "2m", "timeout": "30s",
    "history": "0", "trends": "0",
    "preprocessing": [{"type": PP_JAVASCRIPT, "params": NODE_FILTER_JS, "error_handler": 0,
                       "error_handler_params": ""}],
    "tags": [{"tag": "component", "value": "raw"}],
})

DEPENDENTS = [
    # key, name, master, pattern, units, extra preprocessing, component
    ("msk.partitions.under_replicated", "Partitions: under-replicated", jmx,
     'kafka_server_ReplicaManager_Value{name="UnderReplicatedPartitions"}', "", [], "partitions"),
    ("msk.partitions.under_min_isr", "Partitions: under min ISR", jmx,
     'kafka_server_ReplicaManager_Value{name="UnderMinIsrPartitionCount"}', "", [], "partitions"),
    ("msk.partitions.offline", "Partitions: offline", jmx,
     'kafka_controller_KafkaController_Value{name="OfflinePartitionsCount"}', "", [], "partitions"),
    ("msk.partitions.count", "Partitions: total", jmx,
     'kafka_server_ReplicaManager_Value{name="PartitionCount"}', "", [], "partitions"),
    ("msk.leaders.count", "Partitions: leaders", jmx,
     'kafka_server_ReplicaManager_Value{name="LeaderCount"}', "", [], "partitions"),
    ("msk.controller.active", "Controller: active", jmx,
     'kafka_controller_KafkaController_Value{name="ActiveControllerCount"}', "", [], "controller"),
    ("msk.bytes_in.rate", "Throughput: bytes in", jmx,
     'kafka_server_BrokerTopicMetrics_Count{name="BytesInPerSec"}', "Bps",
     [{"type": PP_CHANGE_PER_SEC, "params": "", "error_handler": 0, "error_handler_params": ""}], "throughput"),
    ("msk.bytes_out.rate", "Throughput: bytes out", jmx,
     'kafka_server_BrokerTopicMetrics_Count{name="BytesOutPerSec"}', "Bps",
     [{"type": PP_CHANGE_PER_SEC, "params": "", "error_handler": 0, "error_handler_params": ""}], "throughput"),
    ("msk.messages_in.rate", "Throughput: messages in", jmx,
     'kafka_server_BrokerTopicMetrics_Count{name="MessagesInPerSec"}', "msg/s",
     [{"type": PP_CHANGE_PER_SEC, "params": "", "error_handler": 0, "error_handler_params": ""}], "throughput"),
    ("msk.datadisk.free", "Data disk: free", node,
     'node_filesystem_avail_bytes{mountpoint="/kafka/datalogs"}', "B", [], "disk"),
    ("msk.datadisk.total", "Data disk: total", node,
     'node_filesystem_size_bytes{mountpoint="/kafka/datalogs"}', "B", [], "disk"),
]
for key, name, master, pattern, units, extra, comp in DEPENDENTS:
    item(key, {"name": name, "type": DEPENDENT, "master_itemid": master, "value_type": FLOAT,
               "delay": "0", "units": units, "preprocessing": prom(pattern) + extra,
               "tags": [{"tag": "component", "value": comp}]})
item("msk.datadisk.pfree", {
    "name": "Data disk: free, in %", "type": CALCULATED, "value_type": FLOAT, "delay": "2m",
    "units": "%", "params": "100*last(//msk.datadisk.free)/last(//msk.datadisk.total)",
    "tags": [{"tag": "component", "value": "disk"}]})

section("Template triggers")
T = TEMPLATE
TRIGGERS = [
    ("MSK {HOST.NAME}: offline partitions", f"last(/{T}/msk.partitions.offline)>0", 5),
    ("MSK {HOST.NAME}: under-replicated partitions for 5m", f"min(/{T}/msk.partitions.under_replicated,5m)>0", 4),
    ("MSK {HOST.NAME}: partitions under min ISR", f"last(/{T}/msk.partitions.under_min_isr)>0", 4),
    ("MSK {HOST.NAME}: data disk free below {$MSK.DATADISK.FREE.MIN}%",
     f"last(/{T}/msk.datadisk.pfree)<{{$MSK.DATADISK.FREE.MIN}}", 4),
    ("MSK {HOST.NAME}: no metrics for 10m (exporter unreachable)", f"nodata(/{T}/msk.partitions.count,10m)=1", 3),
]
have = {t["description"] for t in api("trigger.get", {"templateids": tid, "output": ["description"]})} \
    if tid != "0" else set()
for desc, expr, sev in TRIGGERS:
    if desc in have:
        print(f"  exists  trigger {desc}")
    else:
        create("trigger.create", {"description": desc, "expression": expr, "priority": sev}, f"trigger {desc}")

# ------------------------------------------------------------------ hosts
section("Hosts")
group = api("hostgroup.get", {"filter": {"name": [HOST_GROUP]}, "output": ["groupid"]})
proxy = api("proxy.get", {"filter": {"name": [PROXY]}, "output": ["proxyid"]})
if not group or not proxy:
    sys.exit("host group or proxy missing: run onboard-malawi-pg.py first")
for host, broker in BROKERS.items():
    if api("host.get", {"filter": {"host": [host]}, "output": ["hostid"]}):
        print(f"  exists  {host}")
        continue
    create("host.create", {
        "host": host, "groups": [{"groupid": group[0]["groupid"]}],
        "monitored_by": 1, "proxyid": proxy[0]["proxyid"],
        "templates": [{"templateid": tid}],
        "macros": [{"macro": "{$MSK.BROKER}", "value": broker}],
        "tags": [{"tag": "service", "value": "msk"}],
    }, f"{host} ({broker.split('.')[0]})")

section("Cluster trigger")
desc = "MSK malawi-pg: active controller count is not 1"
expr = "+".join(f"last(/{h}/msk.controller.active)" for h in BROKERS) + "<>1"
if api("trigger.get", {"filter": {"description": [desc]}, "output": ["triggerid"]}):
    print(f"  exists  trigger {desc}")
else:
    create("trigger.create", {"description": desc, "expression": expr, "priority": 4}, f"trigger {desc}")

print("\nDone.")
