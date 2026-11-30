#!/usr/bin/env python3
"""
Onboard the malawi-pg AWS environment into the on-prem Zabbix server (6.4 or 7.x;
the on-prem server is 7.4, API field names are picked from apiinfo.version).

Creates (idempotent, existing objects are left untouched):
  * proxies           malawi-pg-aws-proxy (active, PSK) and malawi-pg-eks-proxy (active)
  * host groups       AWS/malawi-pg, AWS/malawi-pg/EKS, AWS/malawi-pg/Web
  * autoregistration  host metadata contains "malawi-pg-aws" -> Linux by Zabbix agent active
  * hosts             RDS MySQL, ElastiCache Redis, Elasticsearch cluster, EKS cluster,
                      public endpoints (web scenarios + triggers),
                      us-east-2 website EC2s (Linux, TLS certificate, homepage check)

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
  KUBE_TOKEN              kubectl get secret zabbix -n monitoring \
                            -o jsonpath='{.data.token}' | base64 -d
                          (skip -> EKS host is not created)
  US2_PSK                 "psk" field of malawi-pg/zabbix/us-east-2-websites-psk
                          (skip -> missing us-east-2 website hosts are not created;
                          checks are still added to the ones that already exist)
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

# us-east-2 website EC2s: Zabbix hostname (= agent Hostname), Elastic IP,
# public domain (DNS A record -> that EIP), and whether its checks start enabled.
# Sarafu's instance is stopped: its web check is created disabled; enable it in
# the UI (Data collection -> Hosts -> Sarafu-Website -> Web) once it is started.
US2_WEBSITES = [
    ("AzamPay-Website", "3.129.158.254", "azampay.com", True),
    ("AzamPesa-Website", "3.137.121.179", "azampesa.co.tz", True),
    ("Sarafu-Website", "3.23.76.124", "sarafu.com", False),
]
CERT_TEMPLATE = "Website certificate by Zabbix agent 2"
CERT_EXPIRY_WARN_DAYS = "14"  # template default is 7
WEBSITE_SLOW_SECONDS = 5      # homepages normally answer in 2-3 s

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
    headers = {"Content-Type": "application/json-rpc"}
    # 7.x rejects apiinfo.version when an Authorization header is present
    if method != "apiinfo.version":
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(URL, data=body, headers=headers)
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
MAJOR = int(version.split(".")[0])
if MAJOR not in (6, 7):
    sys.exit(f"unsupported Zabbix version {version} (script handles 6.4 and 7.x)")
# 7.0 renamed the proxy fields (host -> name, status 5/6 -> operating_mode 0/1)
# and replaced host.proxy_hostid with monitored_by + proxyid.
PROXY_NAME_FIELD = "name" if MAJOR >= 7 else "host"
PROXY_ACTIVE = {"operating_mode": 0} if MAJOR >= 7 else {"status": 5}


def via_proxy(proxyid):
    return {"monitored_by": 1, "proxyid": proxyid} if MAJOR >= 7 else {"proxy_hostid": proxyid}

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
    CERT_TEMPLATE,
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
    found = api("proxy.get", {"filter": {PROXY_NAME_FIELD: [name]}, "output": ["proxyid"]})
    if found:
        proxies[name] = found[0]["proxyid"]
        print(f"  exists  {name}")
    else:
        r = create("proxy.create", {PROXY_NAME_FIELD: name, **PROXY_ACTIVE,
                                    "description": f"{ENV} AWS ({REGION})", **extra}, name)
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


def host_id(name):
    found = api("host.get", {"filter": {"host": [name]}, "output": ["hostid"]})
    return found[0]["hostid"] if found else None


def ensure_web_check(hid, host, name, url, step_name, slow_seconds, enabled=True):
    """One-step web scenario on `host` plus 'failing' and 'slow' triggers. Skips if it exists."""
    if hid and name in {h["name"] for h in api("httptest.get", {"hostids": hid, "output": ["name"]})}:
        print(f"  exists  web {name}")
        return
    create("httptest.create", {
        "name": name,
        "hostid": hid or "0",
        "delay": "1m",
        "retries": 2,
        "status": 0 if enabled else 1,
        "steps": [{
            "name": step_name,
            "no": 1,
            "url": url,
            "status_codes": "200",
            "timeout": "15s",
            "follow_redirects": 0,
        }],
    }, f"web {name}{'' if enabled else ' (disabled)'}")
    create("trigger.create", {
        "description": f"{name}: {url} failing",
        "expression": f"min(/{host}/web.test.fail[{name}],3m)>0",
        "priority": 4,
    }, f"trigger {name}")
    create("trigger.create", {
        "description": f"{name}: slow response (>{slow_seconds}s for 5m)",
        "expression": f"min(/{host}/web.test.time[{name},{step_name},resp],5m)>{slow_seconds}",
        "priority": 2,
    }, f"trigger slow {name}")


section("Hosts")
aws_group = [{"groupid": groups[f"AWS/{ENV}"]}]

ensure_host(f"{ENV}-rds-mysql", {
    "groups": aws_group,
    **via_proxy(proxies[AWS_PROXY]),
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
    **via_proxy(proxies[AWS_PROXY]),
    "interfaces": agent_if("127.0.0.1"),
    "templates": tpls("Redis by Zabbix agent 2"),
    "macros": [macro("{$REDIS.CONN.URI}", f"tcp://{REDIS_ENDPOINT}:6379")],
})

if os.environ.get("ES_USER") and os.environ.get("ES_PASSWORD"):
    ensure_host(f"{ENV}-elasticsearch-cluster", {
        "groups": aws_group,
        **via_proxy(proxies[AWS_PROXY]),
        "interfaces": agent_if(ES_IP),  # {HOST.CONN} for the HTTP items
        "templates": tpls("Elasticsearch Cluster by HTTP"),
        "macros": [
            macro("{$ELASTICSEARCH.HOST}", ES_IP),  # 7.x template builds its URLs from this macro
            macro("{$ELASTICSEARCH.SCHEME}", "https"),
            macro("{$ELASTICSEARCH.PORT}", "9200"),
            macro("{$ELASTICSEARCH.USERNAME}", os.environ["ES_USER"]),
            macro("{$ELASTICSEARCH.PASSWORD}", os.environ["ES_PASSWORD"], secret=True),
        ],
    })
else:
    print("  SKIPPED elasticsearch-cluster (ES_USER/ES_PASSWORD not set)")

if os.environ.get("KUBE_TOKEN"):
    # Two hosts: in 7.x both templates define the LLD key kube.node.discovery, so
    # they cannot be linked to the same host (Zabbix's own setup uses two hosts).
    kube_common = [
        macro("{$KUBE.API.URL}", "https://kubernetes.default.svc.cluster.local:443"),
        macro("{$KUBE.API.ENDPOINT.URL}", "https://kubernetes.default.svc.cluster.local:443/api"),
        macro("{$KUBE.API.TOKEN}", os.environ["KUBE_TOKEN"], secret=True),
    ]
    for suffix, template, extra in (
        ("eks-cluster-state", "Kubernetes cluster state by HTTP",
         macro("{$KUBE.STATE.ENDPOINT.NAME}", "zabbix-kube-state-metrics")),
        ("eks-nodes", "Kubernetes nodes by HTTP",
         macro("{$KUBE.NODES.ENDPOINT.NAME}", "zabbix-agent")),
    ):
        ensure_host(f"{ENV}-{suffix}", {
            "groups": [{"groupid": groups[f"AWS/{ENV}/EKS"]}],
            **via_proxy(proxies[EKS_PROXY]),
            "templates": tpls(template),
            "macros": kube_common + [extra],
        })
else:
    print("  SKIPPED eks-cluster (KUBE_TOKEN not set)")

# --------------------------------------------------------------------------
section("us-east-2 website EC2s (passive agent over the internet, PSK, no proxy)")
# Each host gets:
#   * Linux by Zabbix agent                 OS metrics (passive agent, PSK)
#   * Website certificate by Zabbix agent 2  the host's own agent checks the TLS
#                                            certificate of its domain (expiry, validity)
#   * web scenario "<domain>"               run by the server: https://<domain>/ must
#                                            return 200; triggers for failing (3m) and slow
# Hosts that already exist only get what is missing (template, macros, web check).
US2_GROUP = "AWS/us-east-2/Websites"
found = api("hostgroup.get", {"filter": {"name": [US2_GROUP]}, "output": ["groupid"]})
if found:
    us2_gid = found[0]["groupid"]
elif os.environ.get("US2_PSK"):
    r = create("hostgroup.create", {"name": US2_GROUP}, US2_GROUP)
    us2_gid = r["groupids"][0] if r else "0"
else:
    us2_gid = None

if CERT_TEMPLATE not in tpl:
    print(f"  NOTE: '{CERT_TEMPLATE}' not found: certificate checks are skipped "
          "(import it from the Zabbix templates matching the server version, then re-run)")


def cert_macros(domain):
    return [
        macro("{$CERT.WEBSITE.HOSTNAME}", domain),
        macro("{$CERT.WEBSITE.PORT}", "443"),
        macro("{$CERT.EXPIRY.WARN}", CERT_EXPIRY_WARN_DAYS),
    ]


for name, eip, domain, enabled in US2_WEBSITES:
    hid = host_id(name)
    if hid is None:
        if not os.environ.get("US2_PSK"):
            print(f"  SKIPPED {name} (host does not exist and US2_PSK not set)")
            continue
        hid = ensure_host(name, {
            "groups": [{"groupid": us2_gid}],
            "interfaces": agent_if(eip),
            "templates": tpls("Linux by Zabbix agent", CERT_TEMPLATE),
            "macros": cert_macros(domain) if CERT_TEMPLATE in tpl else [],
            "tls_connect": 2,
            "tls_accept": 2,
            "tls_psk_identity": "us-east-2-websites-psk",
            "tls_psk": os.environ["US2_PSK"],
        })
    else:
        print(f"  exists  {name}")
        if CERT_TEMPLATE in tpl:
            linked = api("host.get", {"hostids": hid, "output": ["hostid"],
                                      "selectParentTemplates": ["name"]})[0]["parentTemplates"]
            if CERT_TEMPLATE not in {t["name"] for t in linked}:
                create("host.massadd", {"hosts": [{"hostid": hid}], "templates": tpls(CERT_TEMPLATE)},
                       f"template {CERT_TEMPLATE} on {name}")
            have = {m["macro"] for m in api("usermacro.get", {"hostids": hid, "output": ["macro"]})}
            for m in cert_macros(domain):
                if m["macro"] not in have:
                    create("usermacro.create", {"hostid": hid, **m}, f"macro {m['macro']} on {name}")

    if hid or DRY:
        ensure_web_check(hid, name, domain, f"https://{domain}/", "home",
                         WEBSITE_SLOW_SECONDS, enabled=enabled)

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
