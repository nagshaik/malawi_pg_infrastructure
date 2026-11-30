variable "cluster-name" {}
variable "cidr-block" {}
variable "vpc-name" {}
variable "env" {}
variable "igw-name" {}
variable "pub-subnet-count" {}
variable "pub-cidr-block" {
  type = list(string)
}
variable "pub-availability-zone" {
  type = list(string)
}
variable "pub-sub-name" {}
variable "pri-subnet-count" {}
variable "pri-cidr-block" {
  type = list(string)
}
variable "pri-availability-zone" {
  type = list(string)
}
variable "pri-sub-name" {}
variable "public-rt-name" {}
variable "private-rt-name" {}
variable "eip-name" {}
variable "ngw-name" {}
variable "eks-sg" {}


#IAM
variable "is_eks_role_enabled" {
  type = bool
}
variable "is_eks_nodegroup_role_enabled" {
  type = bool
}

# EKS
variable "is-eks-cluster-enabled" {}
variable "cluster-version" {}
variable "endpoint-private-access" {}
variable "endpoint-public-access" {}
variable "addons" {
  type = list(object({
    name    = string
    version = string
  }))
}
variable "ondemand_instance_types" {}
variable "desired_capacity_on_demand" {}
variable "min_capacity_on_demand" {}
variable "max_capacity_on_demand" {}

# AWS Region
variable "aws-region" {
  type        = string
  description = "AWS region for the resources"
}

variable "aws_account_id" {
  type        = string
  description = "AWS account ID used for ALB log delivery policy conditions"
}

# Optional: static AWS credentials to bootstrap the bastion's AWS CLI.
# Leave empty to rely on instance profile (recommended).
variable "aws_access_key_id" {
  type    = string
  default = ""
}

variable "aws_secret_access_key" {
  type    = string
  default = ""
}

# Bastion Host Variables
variable "bastion_allowed_cidr" {
  type        = list(string)
  description = "List of CIDR blocks allowed to connect to bastion host"
}

variable "bastion_ami_id" {
  type        = string
  description = "AMI ID for bastion host"
}

variable "bastion_instance_type" {
  type        = string
  description = "Instance type for bastion host"
  default     = "t3.micro"
}

variable "bastion_key_name" {
  type        = string
  description = "Name of the key pair to use for bastion host"
}

variable "bastion_volume_size" {
  type        = number
  description = "Size of the root volume for bastion host in GB"
  default     = 20
}

# MongoDB Variables
variable "mongodb_ami_id" {
  type        = string
  description = "AMI ID for MongoDB instance"
}

variable "mongodb_instance_type" {
  type        = string
  description = "Instance type for MongoDB instance"
  default     = "t3.medium"
}

variable "mongodb_volume_size" {
  type        = number
  description = "Size of the root volume for MongoDB instance in GB"
  default     = 30
}

# RDS Variables
variable "rds_engine_version" {
  type        = string
  description = "MySQL engine version"
  default     = "8.0.42"
}

variable "rds_instance_type" {
  type        = string
  description = "RDS instance type"
  default     = "db.m5.large"
}

variable "rds_storage_size" {
  type        = number
  description = "Size of RDS storage in GB"
  default     = 300
}

variable "rds_database_name" {
  type        = string
  description = "Name of the initial database"
}

variable "rds_username" {
  type        = string
  description = "Master username for RDS instance"
}

variable "rds_password" {
  type        = string
  description = "Master password for RDS instance"
  sensitive   = true
}

# Redis Variables
variable "redis_engine_version" {
  type        = string
  description = "Redis engine version"
  default     = "7.1"
}

variable "redis_node_type" {
  type        = string
  description = "Redis node instance type"
  default     = "cache.t3.medium"
}

variable "redis_num_cache_nodes" {
  type        = number
  description = "Number of cache nodes in the Redis cluster (minimum 2 for Multi-AZ)"
  default     = 2
}

variable "redis_parameter_group_name" {
  type        = string
  description = "Redis parameter group name"
  default     = "default.redis7"
}

variable "redis_snapshot_retention_limit" {
  type        = number
  description = "Number of days to retain Redis snapshots"
  default     = 5
}

variable "redis_snapshot_window" {
  type        = string
  description = "Daily time range for Redis snapshots (UTC)"
  default     = "03:00-05:00"
}

variable "redis_maintenance_window" {
  type        = string
  description = "Weekly time range for Redis maintenance (UTC)"
  default     = "sun:05:00-sun:07:00"
}

variable "redis_at_rest_encryption_enabled" {
  type        = bool
  description = "Enable encryption at rest for Redis"
  default     = false
}

variable "redis_transit_encryption_enabled" {
  type        = bool
  description = "Enable encryption in transit for Redis"
  default     = false
}

# Kafka MSK Variables
variable "kafka_version" {
  type        = string
  description = "Kafka version for MSK cluster"
  default     = "3.5.1"
}

variable "kafka_instance_type" {
  type        = string
  description = "Instance type for Kafka brokers"
  default     = "kafka.m5.large"
}

variable "kafka_number_of_broker_nodes" {
  type        = number
  description = "Number of broker nodes in Kafka cluster (must be multiple of AZs)"
  default     = 2
}

variable "kafka_ebs_volume_size" {
  type        = number
  description = "EBS volume size for each Kafka broker (GB)"
  default     = 100
}

variable "kafka_log_retention_days" {
  type        = number
  description = "CloudWatch log retention for Kafka logs (days)"
  default     = 7
}

variable "kafka_auto_create_topics" {
  type        = bool
  description = "Enable auto creation of topics"
  default     = true
}

variable "kafka_default_replication_factor" {
  type        = number
  description = "Default replication factor for topics"
  default     = 2
}

variable "kafka_min_insync_replicas" {
  type        = number
  description = "Minimum in-sync replicas for topics"
  default     = 1
}

variable "kafka_num_partitions" {
  type        = number
  description = "Default number of partitions for topics"
  default     = 3
}

variable "kafka_encryption_in_transit_client_broker" {
  type        = string
  description = "Encryption in transit between clients and brokers: TLS, TLS_PLAINTEXT, PLAINTEXT"
  default     = "TLS"
}

variable "kafka_encryption_in_transit_in_cluster" {
  type        = bool
  description = "Enable encryption in transit within cluster"
  default     = true
}

variable "kafka_encryption_at_rest_kms_key_arn" {
  type        = string
  description = "KMS key ARN for encryption at rest (leave empty for AWS managed key)"
  default     = ""
}

variable "kafka_enhanced_monitoring" {
  type        = string
  description = "Enhanced monitoring level: DEFAULT, PER_BROKER, PER_TOPIC_PER_BROKER, PER_TOPIC_PER_PARTITION"
  default     = "DEFAULT"
}

# ELK / OpenSearch Variables
variable "elk_engine_version" {
  type        = string
  description = "OpenSearch engine version"
  default     = "OpenSearch_2.11"
}

variable "elk_instance_type" {
  type        = string
  description = "Instance type for OpenSearch data nodes"
  default     = "r7g.medium.search"
}

variable "elk_instance_count" {
  type        = number
  description = "Number of data nodes in the cluster"
  default     = 2
}

variable "elk_zone_awareness_enabled" {
  type        = bool
  description = "Enable zone awareness for Multi-AZ deployment"
  default     = true
}

variable "elk_availability_zone_count" {
  type        = number
  description = "Number of availability zones (2 or 3)"
  default     = 2
}

variable "elk_dedicated_master_enabled" {
  type        = bool
  description = "Enable dedicated master nodes (recommended for production)"
  default     = true
}

variable "elk_dedicated_master_type" {
  type        = string
  description = "Instance type for dedicated master nodes"
  default     = "r7g.medium.search"
}

variable "elk_dedicated_master_count" {
  type        = number
  description = "Number of dedicated master nodes (minimum 3 required)"
  default     = 3
}

variable "elk_warm_enabled" {
  type        = bool
  description = "Enable warm nodes for UltraWarm storage tier"
  default     = false
}

variable "elk_warm_count" {
  type        = number
  description = "Number of warm nodes"
  default     = 2
}

variable "elk_warm_type" {
  type        = string
  description = "Instance type for warm nodes"
  default     = "ultrawarm1.medium.search"
}

variable "elk_ebs_volume_size" {
  type        = number
  description = "EBS volume size per node (GB)"
  default     = 100
}

variable "elk_ebs_volume_type" {
  type        = string
  description = "EBS volume type: gp3, gp2, io1"
  default     = "gp3"
}

variable "elk_ebs_iops" {
  type        = number
  description = "IOPS for io1 or gp3 volumes"
  default     = 3000
}

variable "elk_ebs_throughput" {
  type        = number
  description = "Throughput for gp3 volumes (MB/s)"
  default     = 125
}

variable "elk_encrypt_at_rest" {
  type        = bool
  description = "Enable encryption at rest"
  default     = true
}

variable "elk_kms_key_id" {
  type        = string
  description = "KMS key ID for encryption (empty for AWS managed key)"
  default     = ""
}

variable "elk_node_to_node_encryption" {
  type        = bool
  description = "Enable node-to-node encryption"
  default     = true
}

variable "elk_advanced_security_enabled" {
  type        = bool
  description = "Enable fine-grained access control"
  default     = true
}

variable "elk_internal_user_database_enabled" {
  type        = bool
  description = "Enable internal user database for authentication"
  default     = true
}

variable "elk_master_username" {
  type        = string
  description = "Master username for OpenSearch"
  default     = "admin"
}

variable "elk_master_password" {
  type        = string
  description = "Master password for OpenSearch (min 8 chars, must include uppercase, lowercase, number, special char)"
  sensitive   = true
}

variable "elk_log_retention_days" {
  type        = number
  description = "CloudWatch log retention days"
  default     = 30
}

variable "elk_automated_snapshot_start_hour" {
  type        = number
  description = "Hour to start automated snapshots (UTC, 0-23)"
  default     = 3
}

variable "elk_auto_tune_desired_state" {
  type        = string
  description = "Auto-Tune desired state: ENABLED or DISABLED"
  default     = "ENABLED"
}

variable "elk_auto_tune_maintenance_start" {
  type        = string
  description = "Auto-Tune maintenance start time (RFC3339 format)"
  default     = "2025-11-06T00:00:00Z"
}

variable "elk_auto_tune_maintenance_duration" {
  type        = number
  description = "Auto-Tune maintenance window duration (hours)"
  default     = 2
}

variable "elk_auto_tune_cron_expression" {
  type        = string
  description = "Cron expression for Auto-Tune maintenance schedule"
  default     = "cron(0 3 ? * SUN *)"
}

variable "elk_create_service_linked_role" {
  type        = bool
  description = "Create IAM service-linked role for OpenSearch (set false if already exists)"
  default     = false
}

variable "elk_free_storage_alarm_threshold" {
  type        = number
  description = "Free storage space alarm threshold (MB)"
  default     = 10000
}

variable "elk_cpu_alarm_threshold" {
  type        = number
  description = "CPU utilization alarm threshold (percentage)"
  default     = 80
}

# Security settings for Elasticsearch/Kibana
variable "elk_security_enabled" {
  type        = bool
  default     = true
  description = "Enable Elasticsearch security (TLS + auth) and configure Kibana to use HTTPS"
}

variable "elk_es_username" {
  type        = string
  default     = "elastic"
  description = "Username Kibana uses to authenticate to Elasticsearch when security is enabled"
}

variable "elk_es_password" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Password Kibana uses to authenticate to Elasticsearch when security is enabled"
}

variable "elk_es_service_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Elasticsearch service account token for Kibana (preferred over username/password)"
}

variable "elk_jvm_memory_alarm_threshold" {
  type        = number
  description = "JVM memory pressure alarm threshold (percentage)"
  default     = 85
}

# ELK EC2 Variables (for self-managed stack)
variable "elk_ami_id" {
  type        = string
  description = "AMI ID for ELK instances (Ubuntu)"
  default     = ""
}

variable "elk_version" {
  type        = string
  description = "Elasticsearch/Kibana version"
  default     = "8.11.3"
}

variable "elk_data_node_count" {
  type        = number
  description = "Number of Elasticsearch data nodes"
  default     = 2
}

variable "elk_kibana_instance_type" {
  type        = string
  description = "Instance type for Kibana"
  default     = "t3.large"
}

variable "elk_heap_size_gb" {
  type        = number
  description = "Elasticsearch JVM heap size in GB"
  default     = 8
}

variable "elk_snapshot_retention_days" {
  type        = number
  description = "Number of days to retain snapshots in S3"
  default     = 30
}





# -----------------------------------------------------------------------------
# Site-to-Site VPN (on-prem connectivity)
# -----------------------------------------------------------------------------
variable "vpn_enabled" {
  type        = bool
  description = "Create the Site-to-Site VPN to the on-prem data centre"
  default     = false
}

variable "onprem_vpn_public_ip" {
  type        = string
  description = "Public IPv4 address of the on-prem VPN device (customer gateway)"
  default     = ""
}

variable "onprem_cidrs" {
  type        = list(string)
  description = "On-prem network CIDRs reachable over the VPN (must include the Zabbix server)"
  default     = []
}

variable "onprem_bgp_asn" {
  type        = number
  description = "BGP ASN of the on-prem VPN device (still required by AWS when using static routes)"
  default     = 65000
}

variable "vpn_amazon_side_asn" {
  type        = number
  description = "BGP ASN for the AWS side (virtual private gateway)"
  default     = 64512
}

variable "vpn_static_routes_only" {
  type        = bool
  description = "Use static routing (true) instead of BGP (false) on the VPN connection"
  default     = true
}

# -----------------------------------------------------------------------------
# Zabbix monitoring
# -----------------------------------------------------------------------------
variable "zabbix_monitoring_enabled" {
  type        = bool
  description = "Deploy the Zabbix proxy and roll out Zabbix agent 2 to EC2 instances"
  default     = false
}

variable "zabbix_server_address" {
  type        = string
  description = "IP/DNS of the on-prem Zabbix server, reachable from the VPC over the VPN"
  default     = ""
}

variable "zabbix_version" {
  type        = string
  description = "Zabbix major.minor version for proxy and agents; the proxy must match the server (on-prem server is 7.4)"
  default     = "7.4"
}

variable "zabbix_proxy_ami_id" {
  type        = string
  description = "Ubuntu 22.04 AMI for the Zabbix proxy"
  default     = "ami-0a116fa7c861dd5f9"
}

variable "zabbix_proxy_instance_type" {
  type        = string
  description = "Instance type for the Zabbix proxy"
  default     = "t3.small"
}

variable "kafka_open_monitoring_enabled" {
  type        = bool
  description = "Enable MSK open monitoring (Prometheus JMX + node exporters) for Zabbix"
  default     = false
}

variable "vpn_onprem_selector_cidr" {
  type        = string
  description = "On-prem side of the VPN phase 2 traffic selector (AWS 'local' CIDR); must match the on-prem device policy"
  default     = "0.0.0.0/0"
}

variable "vpn_aws_selector_cidr" {
  type        = string
  description = "AWS side of the VPN phase 2 traffic selector (AWS 'remote' CIDR); must match the on-prem device policy"
  default     = "0.0.0.0/0"
}
