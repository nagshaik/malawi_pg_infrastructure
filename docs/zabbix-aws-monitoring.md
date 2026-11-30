# Zabbix monitoring of the malawi-pg AWS environment

On-prem Zabbix **7.4** server (7.4.16, `172.16.10.29`, reached over the VPN as `102.221.117.125`) monitors the `malawi-pg` stack in `eu-central-1` via a
Site-to-Site VPN and two in-VPC proxies.

```
 On-prem DC                                  AWS VPC 10.16.0.0/16 (private subnets)
 ┌──────────────────────┐   IPsec (2 tunnels)  ┌──────────────────────────────────────────┐
 │ Zabbix server 7.4    │◄═════════════════════│ malawi-pg-aws-proxy (EC2, active, PSK)    │
 │  :10051              │   TCP 10051          │   ├─ agent2 on EC2s (active)  bastion,    │
 │                      │                      │   │    mongodb, elasticsearch-1, kibana   │
 │                      │                      │   ├─ agent2 plugins → RDS MySQL, Redis    │
 │                      │                      │   ├─ HTTP → Elasticsearch, MSK :11001/2   │
 │                      │                      │   └─ CloudWatch API (instance role)       │
 │                      │◄═════════════════════│ malawi-pg-eks-proxy (pod, Helm chart)     │
 │  web scenarios ──────┼──► public endpoints  │   ├─ agent DaemonSet, kube-state-metrics  │
 └──────────────────────┘   (from on-prem)     │   └─ Kubernetes API                       │
                                               └──────────────────────────────────────────┘
```

Code: `module/vpn.tf`, `module/zabbix-monitoring.tf`, `k8s-manifests/zabbix/values.yaml`.
Everything is gated by `vpn_enabled` and `zabbix_monitoring_enabled` (default `false`).

> **Version note:** the on-prem server is **7.4.16** (it was originally assumed to be 6.4).
> A 7.4 server does not accept 6.4 proxies, so both proxies must run 7.4
> (`zabbix_version = "7.4"`, Helm chart 7.4 / image `alpine-7.4.16`). Agents may stay on
> 6.4: a 7.4 proxy accepts older agents.
>
> **Addressing note:** the on-prem VPN device NATs the Zabbix server `172.16.10.29` to
> **`102.221.117.125`** inside the tunnel (phase 2 selector `10.16.0.0/16 ⇄ 102.221.117.125/32`, set on AWS via `vpn_onprem_selector_cidr` / `vpn_aws_selector_cidr`,
> DNAT `102.221.117.125:10051 → 172.16.10.29:10051`). Proxies therefore use
> `Server=102.221.117.125`, and the VPN static route is `102.221.117.125/32`.

---

## 0. Rollout status (2026-11-30)

| Step | State |
|---|---|
| VPN `vpn-0a31f0e7ab3316a5b` | tunnel 1 (`3.122.57.236`) **UP**; tunnel 2 (`3.125.84.154`) DOWN (network team). Selector `10.16.0.0/16 ⇄ 102.221.117.125/32` on both sides since 2026-11-30 09:39 UTC (AWS side was `0.0.0.0/0`, which on-prem rejected on every AWS-initiated rekey with `TS_UNACCEPTABLE`). Route `102.221.117.125/32` was created by hand; `dev.tfvars` now matches (import it before the next apply). Ask the network team to keep their phase 2 lifetime below 3600 s |
| Proxy → server | TCP `102.221.117.125:10051` reachable from the EC2 proxy and the EKS proxy (2026-11-30) |
| Targeted apply (proxy, IAM, SGs, SSM) | applied: proxy `i-0f00ef9f8ca8b4455` / `10.16.137.26` running. `Server=102.221.117.125`; upgraded in place to 7.4.16 on 2026-11-30 (`scripts/zabbix/upgrade-proxy-7.4.sh`) |
| Agent 2 rollout | bastion, elasticsearch-1, kibana, mongodb (+ MongoDB plugin): running, pointed at the proxy |
| MySQL `zbx_monitor` | created on `malawi-pg-mysql`; password in Secrets Manager `malawi-pg/zabbix/mysql-monitor` |
| Elasticsearch `zbx_monitor` | created (role `remote_monitoring_collector`, read-only, verified); password in Secrets Manager `malawi-pg/zabbix/elasticsearch-monitor` |
| EKS Helm chart | upgraded 2026-11-30 to chart `zabbix-helm-chart` 1.6.8, images 7.4.16 (release `zabbix` rev 4, namespace `monitoring`). No zone pin needed: both private subnets verified through the VPN (2026-11-30). API token secret is now `zabbix` |
| Zabbix server objects (proxies, autoreg, hosts, web checks) | **done 2026-11-30** with `scripts/zabbix/onboard-malawi-pg.py` (7.4 API) from a laptop via `https://172.16.10.29/api_jsonrpc.php`. Both proxies online (7.4.16, compatibility current); 5 EC2 hosts autoregistered; RDS, Redis, Elasticsearch, EKS (`malawi-pg-eks-cluster-state` + `malawi-pg-eks-nodes`: 7.4 cannot link both Kubernetes templates to one host), us-east-2 websites and 9 public endpoint checks collecting. `Sarafu-Website` created disabled (instance stopped). Still manual: MongoDB template on `malawi-pg-mongodb`, MSK items |
| MSK open monitoring | applied 2026-11-26. **Zabbix items done 2026-11-30** with `scripts/zabbix/setup-msk.py`: template `malawi-pg MSK broker by Prometheus` (JMX :11001 filtered by JavaScript from ~1.1 MB, node :11002), hosts `malawi-pg-msk-b1`/`-b2` via the AWS proxy, triggers for offline / under-replicated / under-min-ISR partitions, data disk, exporter down, and a cluster trigger (active controllers <> 1) |
| us-east-2 websites (AWS CLI, not Terraform) | SG `sg-0bec845bae562cf25` (10050 from 102.221.117.130 only) + instance profile `websites-ssm-profile` on all 3. Agent 2 passive+PSK (`scripts/zabbix/install-agent2-passive.sh`, PSK in `malawi-pg/zabbix/us-east-2-websites-psk`): AzamPesa and AzamPay done; Sarafu stopped (install when started). AzamPay had an orphaned Zabbix 7.0.3 `zabbix_agentd` (Server=172.31.24.187, no longer exists): now stopped + disabled, package/config kept; its zabbix-release went 7.0 -> 6.4. Rollback: `systemctl disable --now zabbix-agent2 && systemctl enable --now zabbix-agent` |
| Retire CloudWatch alarms | not done: only after Zabbix shows data for those hosts |
| MongoDB template | **waiting on a MongoDB admin**: create user `zbx_monitor` (clusterMonitor@admin, read@local), store it as `malawi-pg/zabbix/mongodb-monitor`, then re-run `onboard-malawi-pg.py` (links *MongoDB node by Zabbix agent 2* + macros) and `create-dashboards.py` |
| Dashboards | `scripts/zabbix/create-dashboards.py` (re-runnable, `DRY_RUN=1` checks every widget against live items): Overview, EC2 hosts, MSK (Kafka), RDS MySQL, Redis, Elasticsearch, EKS, Public endpoints, us-east-2 websites; MongoDB is added automatically once its template is linked |
| Redis on ElastiCache | `Get config` / `Max clients` items disabled on `malawi-pg-redis` (ElastiCache blocks `CONFIG GET`) |
| AzamPay-Website alerts (2026-11-30) | web check alerts after **3 failed checks in a row** (`min(...,#3)`), ports **80/443** `net.tcp.listen` (High after 2 misses), certificate alert at **30 days**. **Docker:** read-only socket proxy `zabbix-docker-socket-proxy` (`wollomatic/socket-proxy:1.14.0`, uid 61000, `--network none`, read-only, GET/HEAD to `_ping|version|info|containers/*|images/*` only, writes return 405) serving `/var/lib/zabbix-docker-proxy/docker.sock` (dir `61000:zabbix 0750`); agent 2 uses it via `Plugins.Docker.Endpoint` in `plugins.d/docker.conf` (6.4 agent accepts only `unix://`). `azam-site` and `azam-forms-api`: High if not running for 2 checks or no data for 5m; *Docker by Zabbix agent 2* linked (discovery limited to those two; High if unhealthy). Docker disk-usage items disabled (`/system/df` too slow). All in `onboard-malawi-pg.py` except the proxy container itself |

```bash
# from any machine that reaches the Zabbix frontend (self-signed certificate -> ZBX_INSECURE=1)
export ZBX_URL=https://172.16.10.29/api_jsonrpc.php ZBX_INSECURE=1 ZBX_TOKEN=<api token>
export AWS_PROXY_PSK=<malawi-pg/zabbix/proxy-psk> MYSQL_PASSWORD=<password field of malawi-pg/zabbix/mysql-monitor>
export ES_USER=... ES_PASSWORD=... KUBE_TOKEN=...   # optional
DRY_RUN=1 python3 onboard-malawi-pg.py   # review
python3 onboard-malawi-pg.py
```

## 1. Inputs to collect

| Value | tfvars key | Example |
|---|---|---|
| Public IP of the on-prem VPN device | `onprem_vpn_public_ip` | `203.0.113.10` |
| On-prem CIDR(s) incl. Zabbix server | `onprem_cidrs` | `["192.168.10.0/24"]` |
| BGP or static routing | `vpn_static_routes_only`, `onprem_bgp_asn` | `true`, `65000` |
| Zabbix server IP (reachable over VPN) | `zabbix_server_address` | `192.168.10.20` |

The on-prem CIDRs must not overlap `10.16.0.0/16`.

## 2. Existing drift: read before running `terraform apply`

A full `terraform plan` shows live resources that were changed outside Terraform. A
**full** apply would try to revert them and either fail or break things:

| Resource | Live → code would set | Effect of a full apply |
|---|---|---|
| RDS `mysql` | engine 8.0.46 → 8.0.42, deletion protection on → off, log exports & enhanced monitoring removed | downgrade fails; protections removed |
| MSK `kafka` | version 3.9.x → 3.5.1 | downgrade fails |
| WAF `geo-visibility-acl` | `rate-limit-per-ip` rule removed | rate limiting lost |
| `kibana_sg` | "Allow HTTP from Kibana ALB" rule removed | Kibana behind ALB breaks |
| `kibana_tg` | health-check matcher `200-401` → `200` | Kibana target may go unhealthy |
| `elasticsearch[0]` | root volume 100 GB → 50 GB | fails (EBS cannot shrink) |

Reconcile these in code (copy live values into Terraform) as a separate change. Until then, roll
out monitoring with the **targeted** apply below. It was verified to touch only
monitoring resources: 24 to add, 3 in-place, 0 destroyed.

MSK open monitoring (`kafka_open_monitoring_enabled`) is in code but is **not** in the targeted
apply, because applying the MSK cluster would also attempt the 3.9.x → 3.5.1 downgrade. Apply it
after the MSK drift is fixed (set `kafka_version` and the `aws_msk_configuration` to match live).

## 3. Apply (from `terraform/eks`)

1. Fill in section 1 values in `dev.tfvars`, set `vpn_enabled = true` and
   `zabbix_monitoring_enabled = true`.
2. Plan and apply:

```bash
TARGETS="-target=module.eks.aws_vpn_connection_route.onprem \
 -target=module.eks.aws_vpn_gateway_route_propagation.private \
 -target=module.eks.aws_ssm_association.zabbix_agent2 \
 -target=module.eks.aws_instance.mongodb \
 -target=module.eks.aws_security_group.kafka_sg \
 -target=module.eks.aws_iam_role_policy_attachment.bastion_ssm \
 -target=module.eks.aws_iam_role_policy_attachment.mongodb_ssm \
 -target=module.eks.aws_iam_role_policy_attachment.zabbix_proxy_ssm \
 -target=module.eks.aws_iam_role_policy.zabbix_proxy_monitoring"
terraform plan  -var-file=dev.tfvars $TARGETS -out=zabbix.tfplan   # review: 0 to destroy
terraform apply zabbix.tfplan
```

`aws_instance.mongodb` only gains an IAM instance profile (in-place, no restart). The
`mongodb_sg` diff lists the existing 22/27017 rules as removed and re-added only because the
new rule's source SG ID is unknown until apply. They are unchanged, and only 10050 is added.

## 4. On-prem VPN device

1. AWS console → VPC → Site-to-Site VPN → `malawi-pg-onprem-vpn` → **Download configuration**
   (pick your vendor/model). Tunnel IPs and PSKs are also available from
   `terraform output vpn_tunnel_addresses` / `terraform output -json vpn_tunnel_preshared_keys`.
2. Configure **both** tunnels. Proposals are restricted to IKEv2, AES256, SHA2-256 and DH 14/19/20.
3. Static routing: route `10.16.0.0/16` into the tunnels. BGP: peer per the downloaded config.
4. On-prem firewall:
   - allow UDP 500/4500 + ESP from both AWS tunnel IPs to the VPN device
   - allow **TCP 10051** from `10.16.128.0/20` and `10.16.144.0/20` (AWS proxy + EKS nodes)
     to the Zabbix server
5. Check: both tunnels `UP` in the console; VPN logs in CloudWatch `/aws/vpn/malawi-pg-onprem`.

## 5. Zabbix server configuration (7.4 UI)

### 5.1 Proxies (*Administration → Proxies → Create proxy*)

| Proxy name | Mode | Encryption (Connections from proxy) |
|---|---|---|
| `malawi-pg-aws-proxy` | Active | PSK, identity `malawi-pg-aws-proxy-psk`, PSK value from below |
| `malawi-pg-eks-proxy` | Active | No encryption (traffic is inside the IPsec tunnel) |

```bash
aws secretsmanager get-secret-value --region eu-central-1 \
  --secret-id "$(terraform output -raw zabbix_proxy_psk_secret_arn)" --query SecretString --output text
```

Names must match exactly (`Hostname` / `ZBX_HOSTNAME`).

### 5.2 Autoregistration (*Alerts → Actions → Autoregistration actions*)

- Condition: *Host metadata* **contains** `malawi-pg-aws`
- Operations: add host, add to host group `AWS/malawi-pg`, link template **Linux by Zabbix agent active**

This brings in, via `malawi-pg-aws-proxy`: `malawi-pg-aws-proxy`, `malawi-pg-bastion-host`,
`malawi-pg-mongodb`, `malawi-pg-elasticsearch-1`, `malawi-pg-kibana`. Agent rollout status:
Systems Manager → State Manager (associations `<host>-zabbix-agent2`). MongoDB only got an
instance profile now; if its association stays *Pending* for >30 min, run
`sudo snap restart amazon-ssm-agent` on it from the bastion.

### 5.3 Per-host templates and macros

| Zabbix host | Monitored by | Interface | Template(s) | Key macros |
|---|---|---|---|---|
| `malawi-pg-mongodb` (autoreg.) | aws-proxy | agent (instance IP) | + MongoDB node by Zabbix agent 2 | `{$MONGODB.CONNSTRING}=tcp://localhost:27017` (+ user/password once auth is enabled) |
| `malawi-pg-elasticsearch-1` (autoreg.) | aws-proxy | agent (10.16.128.10) | + Elasticsearch Cluster by HTTP | `{$ELASTICSEARCH.PORT}=9200`, `{$ELASTICSEARCH.SCHEME}`, `{$ELASTICSEARCH.USERNAME}/{$ELASTICSEARCH.PASSWORD}` (user with `remote_monitoring_collector` role) |
| `malawi-pg-rds-mysql` (create) | aws-proxy | agent `127.0.0.1:10050` | MySQL by Zabbix agent 2; AWS RDS instance by HTTP | `{$MYSQL.DSN}=tcp://<rds-endpoint>:3306`, `{$MYSQL.USER}`, `{$MYSQL.PASSWORD}`; `{$AWS.REGION}=eu-central-1`, `{$AWS.RDS.INSTANCE.ID}` |
| `malawi-pg-redis` (create) | aws-proxy | agent `127.0.0.1:10050` | Redis by Zabbix agent 2 | `{$REDIS.CONN.URI}=tcp://<primary-endpoint>:6379` |
| `malawi-pg-msk` (create) | aws-proxy | none | custom, see 5.4 | broker DNS names |
| `malawi-pg-eks-*` (create) | eks-proxy | none | Kubernetes nodes / cluster state / API server / Kubelet by HTTP | `{$KUBE.API.URL}=https://kubernetes.default.svc:443`, `{$KUBE.API.TOKEN}` (see 6) |
| `malawi-pg-public-endpoints` (create) | **server** (no proxy) | none | web scenarios | see 5.5 |
| `AzamPay-Website`, `AzamPesa-Website`, `Sarafu-Website` (us-east-2) | **server** (no proxy, over the internet) | agent `<EIP>:10050`, PSK | Linux by Zabbix agent; Website certificate by Zabbix agent 2; homepage web scenario | `{$CERT.WEBSITE.HOSTNAME}=<domain>`, `{$CERT.WEBSITE.PORT}=443`, `{$CERT.EXPIRY.WARN}=14` (see 5.6) |

RDS / Redis hosts point at the proxy's own agent (`127.0.0.1`); agent2's built-in MySQL/Redis
plugins run the checks against the managed endpoints. MySQL monitoring user:

```sql
CREATE USER 'zbx_monitor'@'10.16.%' IDENTIFIED BY '<strong password>';
GRANT REPLICATION CLIENT, PROCESS, SHOW DATABASES, SHOW VIEW ON *.* TO 'zbx_monitor'@'10.16.%';
```

**AWS templates & credentials:** the proxy's instance role grants read-only CloudWatch / EC2 /
RDS / ELB / S3 access. Set `{$AWS.AUTH_TYPE}=role_base` (the 7.4 AWS templates support it).
If you prefer access keys instead, create a dedicated IAM user with the same
policy (`malawi-pg-zabbix-proxy-monitoring`) and use `{$AWS.ACCESS.KEY.ID}` /
`{$AWS.SECRET.ACCESS.KEY}`. Check *Data collection → Templates* for which AWS templates
(EC2, RDS, S3, ELB) are installed.

### 5.4 MSK (after drift fix + open monitoring applied)

Broker hosts: `aws kafka list-nodes --cluster-arn <arn> --query 'NodeInfoList[].BrokerNodeInfo.Endpoints[0]'`.
Per broker, an HTTP agent master item on `http://<broker>:11001/metrics` (JMX) and
`:11002/metrics` (node), with dependent items using *Prometheus pattern* preprocessing, e.g.:

- `kafka_server_ReplicaManager_Value{name="UnderReplicatedPartitions"}` → trigger `> 0`
- `kafka_controller_KafkaController_Value{name="OfflinePartitionsCount"}` → trigger `> 0`
- `kafka_controller_KafkaController_Value{name="ActiveControllerCount"}` (sum across brokers ≠ 1)
- `node_filesystem_avail_bytes{mountpoint="/kafka/datalogs"}` → low disk

### 5.5 Web scenarios (run from on-prem, i.e. the customer's view)

| URL | Expect |
|---|---|
| `http://payments-checkout-ef.azampay.com/health/ready` | 200 |
| `http://payments-callback-ef.azampay.com/health/ready` | 200 |
| consumer API host `/health/ready` | 200 |
| Kibana URL / ArgoCD URL | 200 / 302 |

### 5.6 us-east-2 websites

Created by `scripts/zabbix/onboard-malawi-pg.py`. Hosts that already exist only get the
missing template, macros and web check, so re-running it is safe.

| Host | Elastic IP | Domain (DNS A → EIP) | Homepage check | Certificate (2026-11-29) |
|---|---|---|---|---|
| `AzamPay-Website` | `3.129.158.254` | `azampay.com` | enabled | `CN=azampay.com`, expires 2027-02-06 |
| `AzamPesa-Website` | `3.137.121.179` | `azampesa.co.tz` | enabled | `CN=*.azampesa.co.tz`, expires 2027-03-17 |
| `Sarafu-Website` | `3.23.76.124` | `sarafu.com` | **disabled** (instance stopped) | n/a |

- **Homepage web scenario** (run by the server every 1m, 2 retries, 15s timeout):
  `https://<domain>/` must return **200** with no redirects followed.
  Triggers: *High* if failing for 3m; *Warning* if response time is above 5s for 5m. The
  homepages normally answer in 2–3s, so the 3s limit used for the API endpoints would be noisy.
- **Website certificate by Zabbix agent 2**: the site's own passive agent fetches its
  certificate (`web.certificate.get`). Alerts when the certificate is invalid, has expired, or
  expires within `{$CERT.EXPIRY.WARN}` = 14 days. Import the template first if
  *Data collection → Templates* doesn't have it; the script prints a note and skips it otherwise.
- **Sarafu:** once the instance is started, install the agent, then enable the web
  scenario under *Data collection → Hosts → Sarafu-Website → Web*.

## 6. EKS

```bash
helm repo add zabbix-chart-7.4 https://cdn.zabbix.com/zabbix/integrations/kubernetes-helm/7.4
helm repo update
# ZBX_SERVER_HOST in k8s-manifests/zabbix/values.yaml = 102.221.117.125
helm upgrade --install zabbix zabbix-chart-7.4/zabbix-helm-chart --version 1.6.8 \
  -n monitoring --create-namespace -f k8s-manifests/zabbix/values.yaml
# token for {$KUBE.API.TOKEN} (chart 1.6.x names the secret "zabbix"; 1.3.x used "zabbix-service-account")
kubectl get secret zabbix -n monitoring -o jsonpath='{.data.token}' | base64 -d
```

Diff `values.yaml` against `helm show values` first. The `env` list replaces the chart's default.

## 7. Verify

- *Administration → Proxies*: both proxies show a recent "Last seen".
- *Monitoring → Hosts*: all hosts have green ZBX/availability icons and latest data.
- On the proxy (SSM Session Manager): `tail -f /var/log/zabbix/zabbix_proxy.log`,
  bootstrap log `/var/log/zabbix-proxy-bootstrap.log`.
- Once Zabbix covers them, retire the duplicate CloudWatch alarms
  (`elasticsearch_cpu/disk`, `kibana_alb_*`).
