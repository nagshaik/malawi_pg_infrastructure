# AWS Infrastructure: End-to-End Guide

This guide describes the AWS infrastructure defined by this repository, how Terraform deploys it, and which follow-up Kubernetes manifests create additional AWS resources. It reflects the active configuration under `terraform/eks` and `module`; it is not a claim that every resource has already been deployed.

## Scope and ownership

Terraform is run from `terraform/eks`. Its root module calls `../../module`, which provisions the VPC, EKS, EC2 hosts, databases, messaging, logging support, IAM, and load-balancer resources. Kubernetes manifests are separate: they install in-cluster components and may ask AWS controllers/cloud providers to create load balancers.

The checked-in development values currently select:

| Setting | Value |
| --- | --- |
| AWS region | `eu-central-1` |
| Environment | `malawi-pg` |
| VPC CIDR | `10.16.0.0/16` |
| Availability zones | `eu-central-1a`, `eu-central-1b` |
| EKS cluster name | `malawi-pg-azampay-malawi-pg-eks` |

The primary configuration is in [`terraform/eks/dev.tfvars`](../terraform/eks/dev.tfvars), the module call is in [`terraform/eks/main.tf`](../terraform/eks/main.tf), and resource definitions are in [`module`](../module/).

## What gets created

### Network foundation

[`module/vpc.tf`](../module/vpc.tf) creates one VPC with DNS support, two public subnets, two private subnets, an Internet Gateway, route tables and associations, and one NAT Gateway with an Elastic IP. Public subnets route directly to the Internet Gateway; private subnets route outbound traffic through the single NAT Gateway. Kubernetes subnet tags support external and internal load balancers.

Several services use private subnets and security groups permitting traffic only from the VPC CIDR or the bastion security group. The VPC still has a single NAT Gateway, so private-subnet egress is not multi-AZ resilient.

### EKS and IAM

[`module/eks.tf`](../module/eks.tf) provisions an EKS 1.34 cluster with both private and public API endpoints enabled, plus two managed, On-Demand node groups, one in each private subnet. Each group is configured with `m5.large` instances and desired/minimum/maximum sizes of 2/2/3. These are per-group settings: the configured desired total is four nodes, with capacity to scale to six.

The configured EKS add-ons are VPC CNI, CoreDNS, kube-proxy, and the EBS CSI driver. Terraform also creates the control-plane and node IAM roles and policy attachments, the cluster OIDC provider, and the AWS Load Balancer Controller policy and IRSA role ([`module/iam.tf`](../module/iam.tf), [`module/iam_lb_controller.tf`](../module/iam_lb_controller.tf)).

The module additionally creates an `eks-oidc` role and policy with broad S3 permissions. Review and narrow this policy to the exact workload permissions required before production use.

### Bastion host

[`module/bastion.tf`](../module/bastion.tf) creates an Ubuntu EC2 bastion in the first public subnet, with an Elastic IP, a `gp3` root volume, and user data that installs AWS CLI, `kubectl`, and Argo CD CLI. The EC2 instance profile and IAM role are in [`module/bastion-iam.tf`](../module/bastion-iam.tf).

In the checked-in dev values, the bastion is an `m5.xlarge`, and its SSH, HTTPS, and RDP ingress CIDR is `0.0.0.0/0`. Restrict this to trusted source IPs; RDP is open even though the instance is Ubuntu.

### Databases and cache

| Service | Terraform configuration | Important behavior |
| --- | --- | --- |
| Amazon RDS for MySQL | [`module/rds.tf`](../module/rds.tf) | MySQL 8.0.42, `db.m5.large`, 300 GiB gp3 encrypted storage with autoscaling to 1,000 GiB, Multi-AZ, private, seven-day backups. MySQL port 3306 is allowed from the VPC CIDR and bastion security group. `skip_final_snapshot` is enabled, so Terraform destroy does not preserve a final DB snapshot. |
| MongoDB on EC2 | [`module/mongodb.tf`](../module/mongodb.tf) | Ubuntu EC2 in the second private subnet; dev values select `m6i.large` and a 500 GiB gp3 root volume. User data installs MongoDB 7.0 and binds it to all interfaces. Port 27017 is allowed from the VPC and bastion; SSH is allowed from the bastion. The Terraform bootstrap does not configure database authentication, replication, or backups. |
| Amazon ElastiCache for Redis | [`module/redis.tf`](../module/redis.tf) | Redis 7.1 replication group with two `cache.t3.medium` nodes, Multi-AZ and automatic failover, private subnets, port 6379 from the VPC, and five-day snapshot retention. At-rest and in-transit encryption are both disabled in the checked-in values. |

### Messaging: Amazon MSK

[`module/kafka.tf`](../module/kafka.tf) provisions a two-broker Amazon MSK cluster running Kafka 3.5.1, using `kafka.m5.large` brokers with 100 GiB EBS per broker in private subnets. Client/broker and in-cluster encryption are configured for TLS. SCRAM authentication uses a Secrets Manager secret encrypted with a Terraform-created KMS key. Broker logs are sent to CloudWatch Logs with seven-day retention.

The security group allows Kafka-related ports from the entire VPC. Review the plaintext port rule against the intended TLS-only client configuration. The SCRAM credential is currently specified in Terraform source; rotate it and move it to a managed secret input before production use. Terraform state can also contain secret values, so protect the state backend and access to plans.

### Search and dashboards: self-managed Elasticsearch and Kibana

The active implementation is EC2-based in [`module/elk-ec2.tf`](../module/elk-ec2.tf), not Amazon OpenSearch Service. The dev values create one Elasticsearch 8.11.3 EC2 node (`r6i.large`) in a private subnet with a fixed private IP of `10.16.128.10`, an encrypted 50 GiB root disk, and a separately encrypted 250 GiB gp3 data volume. A single data node is not highly available.

Kibana runs on a public `t3.large` EC2 instance with an Elastic IP. Nginx provides basic authentication in front of Kibana. [`module/kibana-alb.tf`](../module/kibana-alb.tf) also creates a public Application Load Balancer and HTTP listener on port 80; its HTTPS listener is commented out. The instance security group allows public HTTP and HTTPS, but the configured ALB forwards HTTP. Do not treat basic authentication over HTTP as a production-safe public endpoint; configure TLS and restrict access.

Terraform creates an S3 bucket for Elasticsearch snapshots with server-side encryption, versioning, and expiration settings, plus a CloudWatch log group/agent configuration and CPU/disk and ALB health/error alarms. The bucket is provisioned for snapshots, but this Terraform bootstrap does not configure an Elasticsearch snapshot repository or schedule snapshots. Log retention is controlled by the `elk_log_retention_days` input.

OpenSearch Service domain resources are not active: the legacy [`module/elk.tf.disabled`](../module/elk.tf.disabled) is disabled and the related outputs are commented out. The live outputs are for EC2-hosted Elasticsearch/Kibana.

### Load balancers, WAF, and access logs

[`module/alb-access-logs-malawi.tf`](../module/alb-access-logs-malawi.tf) creates the `malawi-pg-alb-access-logs` S3 bucket, blocks public access, enables versioning, and expires objects after 90 days. The app Ingress manifest requests ALB access logging to this bucket.

[`module/waf-geo-visibility.tf`](../module/waf-geo-visibility.tf) creates a regional WAF web ACL and associates it with an existing EKS application ALB found by cluster tag. Its Kenya/Malawi rule is in `COUNT` mode and the default action allows traffic; it measures traffic and does not block it. CloudWatch metrics and sampled requests are enabled.

The WAF data lookup requires the application ALB to exist when Terraform reads the data source. That ALB is normally created only after EKS is available, the AWS Load Balancer Controller is installed, and Ingress resources are applied. Therefore the WAF association may need a later Terraform run; do not assume a clean first `terraform apply` can discover an ALB that does not yet exist.

## Kubernetes components that affect AWS

These are not installed as Terraform-managed Kubernetes resources by the current root module. Apply and verify them separately after the cluster is available:

| Manifest or component | Result |
| --- | --- |
| [`k8s-manifests/aws-load-balancer-controller.yaml`](../k8s-manifests/aws-load-balancer-controller.yaml) | Installs the AWS Load Balancer Controller and its service account. Terraform creates the IAM role/policy; the manifest uses a role ARN, cluster name, region, and VPC ID that must match the current deployment. |
| [`k8s-manifests/pgvnext-ingress.yaml`](../k8s-manifests/pgvnext-ingress.yaml) | Defines multiple internet-facing Ingress rules sharing an ALB group. The controller creates/manages the application ALB and target groups. The first Ingress has explicit subnet IDs; update those to the current public subnet IDs before use. The referenced namespaces and Services must already exist. |
| [`k8s-manifests/argocd-server-clb-service.yaml`](../k8s-manifests/argocd-server-clb-service.yaml) | Requests a Classic Load Balancer for Argo CD through a Kubernetes `LoadBalancer` Service. Actual provisioning depends on compatible AWS cloud-provider support in the cluster. This is not the Terraform-managed Kibana ALB. |
| [`k8s-manifests/logging/`](../k8s-manifests/logging/) | Installs Fluent Bit in the cluster as a DaemonSet. It tails container logs and sends them to Elasticsearch at `10.16.128.10:9200`; the current ConfigMap includes inline credentials and disables TLS verification. Replace these with a Kubernetes Secret and validated certificates before deployment. |
| [`terraform/eks/argo-namespace-install.yaml`](../terraform/eks/argo-namespace-install.yaml), [`terraform/eks/argo-install.yaml`](../terraform/eks/argo-install.yaml) | Kubernetes manifests for Argo CD. These install workloads in EKS; they do not create a managed AWS Argo CD service. The separate LoadBalancer Service manifest can request the Classic Load Balancer. |

The `k8s-manifests/kenya` directory and `k8s-manifests/redis` directory are not part of the Terraform AWS resource graph. Review their contents and deployment instructions separately before treating them as active services.

## Deployment sequence

### 1. Prepare access and inputs

- Use Terraform 1.13.x, AWS CLI, and `kubectl`.
- Configure AWS credentials through an AWS CLI profile, environment/role credentials, or an attached IAM role. Confirm the account with `aws sts get-caller-identity` and select `eu-central-1`.
- Create the EC2 key pair named by `bastion_key_name` in the target region.
- Confirm the S3 state bucket `malawi-pg-tf-bucket` already exists and the caller can access it. The backend stores state at `eks/terraform.tfstate` in `eu-central-1` with encryption enabled.
- Do not use committed secrets as production inputs. The current `dev.tfvars` contains plaintext database and ELK credentials, while other credentials are embedded in Terraform/Kubernetes source. Rotate exposed credentials, provide replacements through a protected input mechanism, and restrict state/plan access.
- Before applying, narrow public ingress, enable Redis encryption, configure MongoDB authentication/backups, and decide on TLS/access restrictions for Kibana.

### 2. Initialize, review, and apply Terraform

Run from the repository root in PowerShell:

```powershell
Set-Location .\terraform\eks
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -var-file=dev.tfvars -out=dev.tfplan
terraform show dev.tfplan
```

Review the plan for account, region, replacement, public exposure, and cost before applying:

```powershell
terraform apply dev.tfplan
```

The backend bucket is external to this configuration and must exist before initialization. Do not commit generated plans; plans can contain sensitive values.

### 3. Connect to the EKS cluster

The current computed cluster name includes the environment and organization prefix:

```powershell
aws eks update-kubeconfig --name malawi-pg-azampay-malawi-pg-eks --region eu-central-1
kubectl get nodes -o wide
kubectl get pods -A
```

Use `terraform output` to review the root module's exposed outputs. The root currently exports the cluster endpoint, CA certificate, cluster name, and private subnet IDs. Some useful module outputs, including Redis/MSK endpoints and the bastion EIP, are not re-exported from the root module; use `terraform state` or add root outputs if operators need them routinely.

### 4. Install Kubernetes add-ons and workloads

Before applying manifests, update the controller's role ARN, cluster name, and VPC ID, and replace any hard-coded subnet IDs in the Ingress manifest. Then install the controller, deploy application namespaces/Services, and apply their Ingresses. Install Fluent Bit only after replacing its inline Elasticsearch credentials and TLS settings. Install Argo CD manifests as required, then apply the optional Argo CD LoadBalancer Service only if its AWS provider behavior is supported and public exposure is intended.

After the application ALB exists, run Terraform plan/apply again so the WAF data source can find and associate the ACL. Confirm the WAF is counting rather than blocking, and confirm ALB access logs are arriving in the configured S3 prefix.

### 5. Verify services

```powershell
kubectl get nodes -o wide
kubectl get ingress -A
kubectl get service -A
kubectl -n logging get pods -l app.kubernetes.io/name=fluent-bit
terraform output
```

For AWS-side verification, inspect the EKS cluster/node groups, VPC routes/NAT, RDS availability and backups, ElastiCache replication group, MSK brokers/log group, EC2 instance checks, load balancer target health, WAF metrics, and S3 access-log/snapshot buckets in the AWS console or with the AWS CLI. Validate actual connectivity from an allowed workload or bastion; a successful Terraform apply alone does not prove application-level health.

## Cost review and optimization

### Observed AWS charges

The following is an account-level Cost Explorer view of unblended costs for September 1-30, 2026. It is not scoped to this Terraform state, and includes resources in regions other than the `eu-central-1` development configuration. Amounts are USD and exclude any interpretation of future savings; verify ownership and tags before changing resources.

| AWS service | September 2026 | Share of total |
| --- | ---: | ---: |
| Amazon RDS | $1,118.12 | 25.4% |
| EC2 compute | $1,030.75 | 23.4% |
| EC2-Other (EBS, snapshots, NAT, transfer) | $755.56 | 17.1% |
| AWS Business Support | $400.57 | 9.1% |
| Amazon MSK | $388.49 | 8.8% |
| Amazon S3 | $227.80 | 5.2% |
| Amazon VPC | $151.23 | 3.4% |
| Amazon ElastiCache | $109.52 | 2.5% |
| EKS control plane | $72.00 | 1.6% |
| Elastic Load Balancing | $60.73 | 1.4% |
| CloudWatch | $45.30 | 1.0% |
| Other services | $46.19 | 1.0% |
| **Total** | **$4,406.26** | **100%** |

The five largest categories account for about 84% of the total. Cost Explorer showed $739.52 for October 1-5, 2026; this is incomplete month-to-date data, not a monthly forecast.

Notable usage details:

- RDS includes **$527.04 for MySQL 8.0 Extended Support**. The development input selects MySQL 8.0.42. Confirm the running DB and application compatibility, then plan an upgrade to a currently supported MySQL version to avoid this recurring charge.
- RDS also includes $292.32 of Multi-AZ usage, $146.16 of instance usage, $82.20 of Multi-AZ gp3 storage, $34.25 of gp2 storage, and $36.14 of charged backups. Keep Multi-AZ for production if the recovery objective requires it; investigate the gp2 charge because the current RDS Terraform selects gp3.
- EC2-Other includes $288.93 of gp2 volumes, $179.93 of gp3 volumes, $195.04 of EBS snapshots, $29.58 of archived snapshots, and $37.44 of NAT Gateway hours in `eu-central-1`. It also contains EBS charges in other regions.
- The VPC service includes $97.20 of idle public IPv4 address charges in `eu-central-1`, plus in-use public IPv4 charges. Inventory Elastic IPs and public addresses before release.
- MSK costs $362.88 for `kafka.m5.large` broker hours and $23.80 for storage. ElastiCache costs $109.44 for `cache.t3.medium` nodes.
- EC2 compute includes $331.10 for `m5.large`, $191.23 for `t3.xlarge`, $165.60 for `m5.xlarge`, $109.30 for `r6i.large`, $82.80 for `m6i.large`, and $69.12 for `t3.large`. The `t3.xlarge` and additional instances billed in `us-east-2` do not match the main sizes/region in `dev.tfvars`; identify their owners before taking action.
- S3 includes $158.59 of storage and $63.24 of data transfer out. CloudWatch metric monitoring is $42.30. Review bucket and log usage by workload before shortening retention.
- Business Support is a significant account-level charge, not a Terraform resource. Confirm the plan and response-time requirements with the account owner before changing it.

### Recommended actions

1. **Upgrade RDS MySQL after compatibility testing.** This is the clearest high-impact opportunity: the observed Extended Support line is $527.04 for September. Back up first, rehearse the upgrade, and retain Multi-AZ for production where required. Do not disable HA just to remove the Extended Support charge.
2. **Inventory EBS volumes and snapshots across all billed regions.** Identify unattached volumes, duplicate or obsolete snapshots, old gp2 volumes, and archived snapshots. Delete only after owners confirm retention requirements. Migrate suitable gp2 volumes to gp3 after checking performance; preserve database and Elasticsearch recovery points.
3. **Audit idle public IPv4 addresses and Elastic IPs.** Release addresses only after confirming they are not attached to a production endpoint, NAT Gateway, or failover workflow.
4. **Right-size EC2 and EKS from utilization data.** The dev configuration requests two `m5.large` workers in each of two node groups (four desired, six maximum). If requests, peak utilization, and disruption budgets allow, test one minimum worker per AZ with autoscaling. The observed `m5.large` compute line is $331.10/month; actual savings depend on node count and runtime. Review the $191.23 `t3.xlarge` line and other-region instances separately because they are not explained by the checked-in dev sizing.
5. **Right-size or schedule non-production hosts.** The configured `m5.xlarge` bastion corresponds to $165.60 of observed `m5.xlarge` compute. Consider Systems Manager Session Manager instead of an always-on bastion, or downsize/schedule it when unused. First validate that operators no longer depend on direct SSH access.
6. **Review MSK and Redis against actual workload needs.** For development, compare smaller MSK broker classes or a supported stop/start schedule, and consider a single Redis node only if cache loss and failover are acceptable. Preserve production replication/failover where required; compare MSK Serverless using measured throughput rather than assuming it is cheaper.
7. **Rationalize load balancers and public endpoints.** Elastic Load Balancing costs $60.73. Inventory ALBs/CLBs, listeners, and target health; consolidate compatible Ingresses and remove unused load balancers only after verifying DNS and clients. The Kibana EC2 public IP and Kibana ALB may be redundant depending on actual traffic.
8. **Review S3 transfer and retention.** Identify which buckets drive the $158.59 storage and $63.24 transfer-out charges. Apply lifecycle transitions/expiration to eligible logs and snapshots, and reduce unnecessary downloads or cross-region copies without weakening required backup retention.
9. **Optimize network spend with a measured tradeoff.** The current NAT Gateway costs $37.44 for September hours, with $0.79 of NAT data processing. VPC endpoints may lower NAT processing for high-volume AWS-service traffic, but have their own hourly and data charges; compare expected traffic before adding them. A second NAT improves AZ resilience but adds fixed cost, so base that decision on the accepted availability requirement.
10. **Review CloudWatch metrics and log retention.** Inspect the $42.30 metric-monitoring charge and remove unused custom/high-resolution metrics or dashboards. Keep operational and security logs at the retention needed for incident response and compliance.
11. **Apply commitments only after cleanup.** Once steady-state usage is known, compare Savings Plans or Reserved Instances for always-on EC2/RDS capacity. Avoid commitments for resources that are candidates for removal or substantial resizing.
12. **Improve cost attribution and guardrails.** Standardize tags such as `Environment`, `Service`, `Owner`, and `CostCenter`; activate them for Cost Explorer; and add budgets/alerts by service and region. Use Cost Optimization Hub or Compute Optimizer recommendations, then verify each against application metrics and DR requirements.

The billing data contains charges in `eu-central-1`, `us-east-2`, `eu-west-2`, and other usage locations, while the main checked-in configuration targets `eu-central-1`. Treat the table as an account baseline, not as a precise cost attribution to this repository. Use Cost Explorer grouped by linked account, Region, usage type, and activated cost-allocation tags to map the unexplained lines before cleanup.

## Security and operations checklist

- Rotate credentials found in checked-in Terraform or Kubernetes files and remove them from future commits. Treat old Git history and Terraform state as exposed until reviewed.
- Restrict bastion SSH to trusted IP ranges; remove unused inbound ports, including RDP.
- Keep RDS, MongoDB, Redis, MSK, and Elasticsearch private. Prefer security-group references over broad VPC CIDR rules where practical.
- Enable Redis encryption at rest and in transit; enable and test MongoDB authentication, backups, patching, and recovery.
- Use HTTPS for public ALBs and Kibana, and restrict dashboard access. An open security-group port 443 does not create an HTTPS listener.
- Review IAM policies for least privilege, particularly the broad `eks-oidc` policy and the bastion's attached EKS cluster policy.
- Establish tested backups for RDS, MongoDB, Redis, and Elasticsearch. The current single Elasticsearch node and single NAT Gateway are availability limitations.
- Confirm Terraform backend access controls, encryption, state locking strategy, state backups, and lifecycle policies before production use.
- Estimate ongoing costs before applying: EKS control plane and EC2 nodes, NAT Gateway/data processing, RDS Multi-AZ, Redis, MSK, Elasticsearch/Kibana, load balancers, and storage all incur charges.

## Useful source files

- Terraform entry point and variables: [`terraform/eks/main.tf`](../terraform/eks/main.tf), [`terraform/eks/variables.tf`](../terraform/eks/variables.tf), [`terraform/eks/outputs.tf`](../terraform/eks/outputs.tf)
- Terraform usage and backend notes: [`terraform/eks/README.md`](../terraform/eks/README.md), [`terraform/eks/backend.tf`](../terraform/eks/backend.tf)
- EKS logging deployment: [`k8s-manifests/logging/README.md`](../k8s-manifests/logging/README.md)
- Kibana/OpenSearch historical access notes: [`docs/opensearch-dashboards.md`](opensearch-dashboards.md). This document references a managed OpenSearch deployment and should be reconciled with the active EC2-based Elasticsearch configuration before use.
