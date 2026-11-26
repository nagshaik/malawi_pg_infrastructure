#!/usr/bin/env python3
"""
Onboard the malawi-pg AWS environment into the on-prem Zabbix 6.4 server.

Creates (idempotent, existing objects are left untouched):
  * proxies           malawi-pg-aws-proxy (active, PSK) and malawi-pg-eks-proxy (active)
  * host groups       AWS/malawi-pg, AWS/malawi-pg/EKS, AWS/malawi-pg/Web
  * autoregistration  host metadata contains "malawi-pg-aws" -> Linux by Zabbix agent active
  * hosts             RDS MySQL, ElastiCache Redis, Elasticsearch cluster, EKS cluster,
                      public endpoints (web scenarios + triggers)

Run it ON the Zabbix server (or any host that can reach the Zabbix frontend).
Only the Python 3 standard library is needed.

Required environment variables
  ZBX_URL          e.g. http://127.0.0.1/zabbix/api_jsonrpc.php
  ZBX_TOKEN        API token (Users -> API tokens), Super admin
  AWS_PROXY_PSK    aws secretsmanager get-secret-value --region eu-central-1 \
                     --secret-id malawi-pg/zabbix/proxy-psk --query SecretString --output text
  MYSQL_PASSWORD   aws secretsmanager get-secret-value --region eu-central-1 \
                     --secret-id malawi-pg/zabbix/mysql-monitor --query SecretString --output text
                   (the "password" field; user is zbx_monitor)
Optional
  ES_USER / ES_PASSWORD   ES_USER=zbx_monitor, ES_PASSWORD = "password" field of
                          malawi-pg/zabbix/elasticsearch-monitor
                          (skip both -> Elasticsearch host is not created)
  KUBE_TOKEN              kubectl get secret zabbix-service-account -n monitoring \
                            -o jsonpath='{.data.token}' | base64 -d
                          (skip -> EKS host is not created)
  US2_PSK                 "psk" field of malawi-pg/zabbix/us-east-2-websites-psk
                          (skip -> us-east-2 website hosts are not created)
  ZBX_INSECURE=1         disable TLS verification of the Zabbix frontend URL
  DRY_RUN=1               only print what would be created
"""
import json
import os
import ssl
import sys
import urllib.request

ENV = "malawi-pg"
REGION = "eu-central-1"
RDS_ID = "malawi-pg-mysql"
RDS_ENDPOINT = "malawi-pg-mysql.clwlhjlln9fz.eu-central-1.rds.amazonaws.com"
REDIS_ENDPOINT = "malawi-pg-redis-cluster.kf4jy0.ng.0001.euc1.cache.amazonaws.com"
ES_IP = "10.16.128.10"
AWS_PROXY = f"{ENV}-aws-proxy"
EKS_PROXY = f"{ENV}-eks-proxy"
PSK_IDENTITY = f"{ENV}-aws-proxy-psk"
AUTOREG_METADATA = f"{ENV}-aws"

WEB_ENDPOINTS = [
    "payments-checkout-ef.azampay.com",
    "payments-callback-ef.azampay.com",
    "payments-consumer-ef.azampay.com",
    "payments-c2b-ef.azampay.com",
    "payments-admin-ef.azampay.com",
    "payments-adminservice-ef.azampay.com",
    "payments-authenticator-ef.azampay.com",
    "zm-ussd.azampay.com",
    "zm-callback.azampay.com",
]

# us-east-2 website EC2s: Zabbix hostname (= agent Hostname) -> Elastic IP
US2_WEBSITES = [
    ("AzamPay-Website", "3.129.158.254"),
    ("AzamPesa-Website", "3.137.121.179"),
    ("Sarafu-Website", "3.23.76.124"),
]

DRY = os.environ.get("DRY_RUN") == "1"


def need(name):
    v = os.environ.get(name, "")
    if not v:
        sys.exit(f"missing environment variable {name}")
    return v


URL = need("ZBX_URL")
TOKEN = need("ZBX_TOKEN")
CTX = ssl._create_unverified_context() if os.environ.get("ZBX_INSECURE") == "1" else None
_id = 0


def api(method, params):
    global _id
    _id += 1
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": _id}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Content-Type": "application/json-rpc",
        "Authorization": f"Bearer {TOKEN}",
    })
    with urllib.request.urlopen(req, context=CTX, timeout=60) as r:
        resp = json.load(r)
    if "error" in resp:
        raise RuntimeError(f"{method}: {resp['error'].get('data') or resp['error']}")
    return resp["result"]


def create(method, params, label):
    if DRY:
        print(f"  [dry-run] {method} {label}")
        return None
    res = api(method, params)
    print(f"  created {label}")
    return res


def section(t):
    print(f"\n== {t}")


def macro(name, value, secret=False):
    return {"macro": name, "value": value, "type": 1 if secret else 0}


def agent_if(ip, port="10050"):
    return [{"type": 1, "main": 1, "useip": 1, "ip": ip, "dns": "", "port": port}]


# --------------------------------------------------------------------------
version = api("apiinfo.version", [])
print(f"Zabbix API {version}")
if not version.startswith("6.4"):
    print("WARNING: written for 6.4 (proxy/host field names differ in 7.0)")

# --------------------------------------------------------------------------
section("Host groups")
groups = {}
for g in (f"AWS/{ENV}", f"AWS/{ENV}/EKS", f"AWS/{ENV}/Web"):
    found = api("hostgroup.get", {"filter": {"name": [g]}, "output": ["groupid"]})
    if found:
        groups[g] = found[0]["groupid"]
        print(f"  exists  {g}")
    else:
        r = create("hostgroup.create", {"name": g}, g)
        groups[g] = r["groupids"][0] if r else "0"

# --------------------------------------------------------------------------
section("Templates")
WANTED = [
    "Linux by Zabbix agent active",
    "Linux by Zabbix agent",
    "MongoDB node by Zabbix agent 2",
    "MySQL by Zabbix agent 2",
    "AWS RDS instance by HTTP",
    "Redis by Zabbix agent 2",
    "Elasticsearch Cluster by HTTP",
    "Kubernetes cluster state by HTTP",
    "Kubernetes nodes by HTTP",
]
tpl = {t["name"]: t["templateid"] for t in api("template.get", {"filter": {"name": WANTED}, "output": ["name"]})}
for t in WANTED:
    print(f"  {'ok     ' if t in tpl else 'MISSING'} {t}")


def tpls(*names):
    return [{"templateid": tpl[n]} for n in names if n in tpl]


# --------------------------------------------------------------------------
section("Proxies")
proxies = {}
for name, extra in (
    (AWS_PROXY, {"tls_accept": 2, "tls_psk_identity": PSK_IDENTITY, "tls_psk": need("AWS_PROXY_PSK")}),
    (EKS_PROXY, {"tls_accept": 1}),
):
    found = api("proxy.get", {"filter": {"host": [name]}, "output": ["proxyid"]})
    if found:
        proxies[name] = found[0]["proxyid"]
        print(f"  exists  {name}")
    else:
        r = create("proxy.create", {"host": name, "status": 5, "description": f"{ENV} AWS ({REGION})", **extra}, name)
        proxies[name] = r["proxyids"][0] if r else "0"

# --------------------------------------------------------------------------
section("Autoregistration action")
act_name = f"{ENV} AWS autoregistration"
if api("action.get", {"filter": {"name": [act_name]}, "output": ["actionid"]}):
    print(f"  exists  {act_name}")
elif "Linux by Zabbix agent active" not in tpl:
    print("  SKIPPED: template 'Linux by Zabbix agent active' not found")
else:
    create("action.create", {
        "name": act_name,
        "eventsource": 2,
        "status": 0,
        "filter": {"evaltype": 0, "conditions": [
            {"conditiontype": 24, "operator": 2, "value": AUTOREG_METADATA},
        ]},
        "operations": [
            {"operationtype": 2},
            {"operationtype": 4, "opgroup": [{"groupid": groups[f"AWS/{ENV}"]}]},
            {"operationtype": 6, "optemplate": [{"templateid": tpl["Linux by Zabbix agent active"]}]},
        ],
    }, act_name)


# --------------------------------------------------------------------------
def ensure_host(name, params):
    if api("host.get", {"filter": {"host": [name]}, "output": ["hostid"]}):
        print(f"  exists  {name}")
        return None
    r = create("host.create", {"host": name, **params}, name)
    return r["hostids"][0] if r else None


section("Hosts")
aws_group = [{"groupid": groups[f"AWS/{ENV}"]}]

ensure_host(f"{ENV}-rds-mysql", {
    "groups": aws_group,
    "proxy_hostid": proxies[AWS_PROXY],
    "interfaces": agent_if("127.0.0.1"),  # agent2 on the proxy runs the MySQL plugin
    "templates": tpls("MySQL by Zabbix agent 2", "AWS RDS instance by HTTP"),
    "macros": [
        macro("{$MYSQL.DSN}", f"tcp://{RDS_ENDPOINT}:3306"),
        macro("{$MYSQL.USER}", "zbx_monitor"),
        macro("{$MYSQL.PASSWORD}", need("MYSQL_PASSWORD"), secret=True),
        macro("{$AWS.REGION}", REGION),
        macro("{$AWS.RDS.INSTANCE.ID}", RDS_ID),
        macro("{$AWS.AUTH_TYPE}", "role_base"),
    ],
})

ensure_host(f"{ENV}-redis", {
    "groups": aws_group,
    "proxy_hostid": proxies[AWS_PROXY],
    "interfaces": agent_if("127.0.0.1"),
    "templates": tpls("Redis by Zabbix agent 2"),
    "macros": [macro("{$REDIS.CONN.URI}", f"tcp://{REDIS_ENDPOINT}:6379")],
})

if os.environ.get("ES_USER") and os.environ.get("ES_PASSWORD"):
    ensure_host(f"{ENV}-elasticsearch-cluster", {
        "groups": aws_group,
        "proxy_hostid": proxies[AWS_PROXY],
        "interfaces": agent_if(ES_IP),  # {HOST.CONN} for the HTTP items
        "templates": tpls("Elasticsearch Cluster by HTTP"),
        "macros": [
            macro("{$ELASTICSEARCH.SCHEME}", "https"),
            macro("{$ELASTICSEARCH.PORT}", "9200"),
            macro("{$ELASTICSEARCH.USERNAME}", os.environ["ES_USER"]),
            macro("{$ELASTICSEARCH.PASSWORD}", os.environ["ES_PASSWORD"], secret=True),
        ],
    })
else:
    print("  SKIPPED elasticsearch-cluster (ES_USER/ES_PASSWORD not set)")

if os.environ.get("KUBE_TOKEN"):
    ensure_host(f"{ENV}-eks-cluster", {
        "groups": [{"groupid": groups[f"AWS/{ENV}/EKS"]}],
        "proxy_hostid": proxies[EKS_PROXY],
        "templates": tpls("Kubernetes cluster state by HTTP", "Kubernetes nodes by HTTP"),
        "macros": [
            macro("{$KUBE.API.URL}", "https://kubernetes.default.svc.cluster.local:443"),
            macro("{$KUBE.API.ENDPOINT.URL}", "https://kubernetes.default.svc.cluster.local:443/api"),
            macro("{$KUBE.API.TOKEN}", os.environ["KUBE_TOKEN"], secret=True),
            macro("{$KUBE.STATE.ENDPOINT.NAME}", "zabbix-kube-state-metrics"),
            macro("{$KUBE.NODES.ENDPOINT.NAME}", "zabbix-agent"),
        ],
    })
else:
    print("  SKIPPED eks-cluster (KUBE_TOKEN not set)")

# --------------------------------------------------------------------------
section("us-east-2 website EC2s (passive agent over the internet, PSK, no proxy)")
if os.environ.get("US2_PSK"):
    g = f"AWS/us-east-2/Websites"
    found = api("hostgroup.get", {"filter": {"name": [g]}, "output": ["groupid"]})
    if found:
        gid = found[0]["groupid"]
    else:
        r = create("hostgroup.create", {"name": g}, g)
        gid = r["groupids"][0] if r else "0"
    for name, eip in US2_WEBSITES:
        ensure_host(name, {
            "groups": [{"groupid": gid}],
            "interfaces": agent_if(eip),
            "templates": tpls("Linux by Zabbix agent"),
            "tls_connect": 2,
            "tls_accept": 2,
            "tls_psk_identity": "us-east-2-websites-psk",
            "tls_psk": os.environ["US2_PSK"],
        })
else:
    print("  SKIPPED (US2_PSK not set)")

# --------------------------------------------------------------------------
section("Public endpoints (web scenarios, run by the server itself)")
web_host = f"{ENV}-public-endpoints"
hid = ensure_host(web_host, {"groups": [{"groupid": groups[f"AWS/{ENV}/Web"]}]})
if hid is None and not DRY:
    found = api("host.get", {"filter": {"host": [web_host]}, "output": ["hostid"]})
    hid = found[0]["hostid"] if found else None

if hid or DRY:
    existing = set()
    if hid:
        existing = {h["name"] for h in api("httptest.get", {"hostids": hid, "output": ["name"]})}
    for fqdn in WEB_ENDPOINTS:
        name = fqdn
        if name in existing:
            print(f"  exists  web {name}")
            continue
        create("httptest.create", {
            "name": name,
            "hostid": hid or "0",
            "delay": "1m",
            "retries": 2,
            "steps": [{
                "name": "health/ready",
                "no": 1,
                "url": f"https://{fqdn}/health/ready",
                "status_codes": "200",
                "timeout": "15s",
                "follow_redirects": 0,
            }],
        }, f"web {name}")
        create("trigger.create", {
            "description": f"{fqdn}: /health/ready failing",
            "expression": f"min(/{web_host}/web.test.fail[{name}],3m)>0",
            "priority": 4,
        }, f"trigger {name}")
        create("trigger.create", {
            "description": f"{fqdn}: slow response (>3s for 5m)",
            "expression": f"min(/{web_host}/web.test.time[{name},health/ready,resp],5m)>3",
            "priority": 2,
        }, f"trigger slow {name}")

print("\nDone.")
