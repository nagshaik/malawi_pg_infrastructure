# -----------------------------------------------------------------------------
# Zabbix monitoring for the malawi-pg AWS environment
#
#   EC2 agents (active) --10051--> Zabbix proxy (EC2, private subnet)
#                                       |  active proxy, PSK-encrypted
#                                       v  TCP 10051 over the Site-to-Site VPN
#                               On-prem Zabbix server (6.4)
#
# - The proxy also polls the managed services locally (RDS MySQL, ElastiCache
#   Redis, MSK Prometheus endpoints, Elasticsearch HTTP) and calls the
#   CloudWatch API with its instance role (no static AWS keys).
# - Agents are installed on the existing EC2 instances with SSM associations,
#   NOT user_data: changing user_data would stop (MongoDB) or replace (bastion)
#   running instances, and user_data only runs on first boot anyway.
# - Agents run in active mode only, so no inbound 10050 is opened anywhere.
# - EKS is monitored by the Zabbix Helm chart (see k8s-manifests/zabbix/).
# -----------------------------------------------------------------------------

locals {
  zabbix_enabled        = var.zabbix_monitoring_enabled
  zabbix_proxy_hostname = "${var.env}-aws-proxy"
  zabbix_psk_identity   = "${var.env}-aws-proxy-psk"
  zabbix_host_metadata  = "${var.env}-aws linux"

  # EC2 Name tag (= hostname in Zabbix) => extra agent2 packages for that host.
  # Targeted by Name tag rather than instance ID on purpose: no Terraform
  # dependency on the instance resources, and a rebuilt instance with the same
  # Name is picked up automatically by the association.
  zabbix_agent_targets = local.zabbix_enabled ? merge(
    {
      "${var.env}-bastion-host" = ""
      "${var.env}-mongodb"      = "zabbix-agent2-plugin-mongodb"
      "${var.env}-kibana"       = ""
    },
    {
      for idx in range(var.elk_data_node_count) :
      "${var.env}-elasticsearch-${idx + 1}" => ""
    }
  ) : {}
}

# -----------------------------------------------------------------------------
# Proxy <-> server PSK (generated here, stored in Secrets Manager, read by the
# proxy at boot so it never appears in user_data)
# -----------------------------------------------------------------------------
resource "random_id" "zabbix_proxy_psk" {
  count       = local.zabbix_enabled ? 1 : 0
  byte_length = 32
}

resource "aws_secretsmanager_secret" "zabbix_proxy_psk" {
  count                   = local.zabbix_enabled ? 1 : 0
  name                    = "${var.env}/zabbix/proxy-psk"
  description             = "PSK for Zabbix proxy ${local.zabbix_proxy_hostname} <-> on-prem Zabbix server (identity: ${local.zabbix_psk_identity})"
  recovery_window_in_days = 7

  tags = {
    Name = "${var.env}-zabbix-proxy-psk"
    Env  = var.env
  }
}

resource "aws_secretsmanager_secret_version" "zabbix_proxy_psk" {
  count         = local.zabbix_enabled ? 1 : 0
  secret_id     = aws_secretsmanager_secret.zabbix_proxy_psk[0].id
  secret_string = random_id.zabbix_proxy_psk[0].hex
}

# -----------------------------------------------------------------------------
# Security group: proxy accepts active agent connections from the VPC only
# -----------------------------------------------------------------------------
resource "aws_security_group" "zabbix_proxy_sg" {
  count       = local.zabbix_enabled ? 1 : 0
  name        = "${var.env}-zabbix-proxy-sg"
  description = "Zabbix proxy: active agent traffic from the VPC"
  vpc_id      = aws_vpc.vpc.id

  ingress {
    from_port   = 10051
    to_port     = 10051
    protocol    = "tcp"
    cidr_blocks = [var.cidr-block]
    description = "Zabbix active agents in the VPC"
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
    description = "On-prem Zabbix server via VPN, monitored services, AWS APIs, package repos"
  }

  tags = {
    Name = "${var.env}-zabbix-proxy-sg"
    Env  = var.env
  }
}

# -----------------------------------------------------------------------------
# IAM: read-only monitoring access for the Zabbix AWS templates
# (set {$AWS.AUTH_TYPE} = role_base on the AWS hosts in Zabbix)
# -----------------------------------------------------------------------------
resource "aws_iam_role" "zabbix_proxy_role" {
  count = local.zabbix_enabled ? 1 : 0
  name  = "${var.env}-zabbix-proxy-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })

  tags = {
    Name = "${var.env}-zabbix-proxy-role"
    Env  = var.env
  }
}

resource "aws_iam_role_policy" "zabbix_proxy_monitoring" {
  count = local.zabbix_enabled ? 1 : 0
  name  = "${var.env}-zabbix-proxy-monitoring"
  role  = aws_iam_role.zabbix_proxy_role[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadOnlyMonitoring"
        Effect = "Allow"
        Action = [
          "cloudwatch:DescribeAlarms",
          "cloudwatch:GetMetricData",
          "cloudwatch:GetMetricStatistics",
          "cloudwatch:ListMetrics",
          "ec2:DescribeInstances",
          "ec2:DescribeInstanceStatus",
          "ec2:DescribeRegions",
          "ec2:DescribeVolumes",
          "ec2:DescribeVpnConnections",
          "elasticloadbalancing:DescribeLoadBalancers",
          "elasticloadbalancing:DescribeTargetGroups",
          "elasticloadbalancing:DescribeTargetHealth",
          "rds:DescribeDBInstances",
          "rds:DescribeEvents",
          "s3:GetBucketLocation",
          "s3:GetMetricsConfiguration",
          "s3:ListAllMyBuckets",
          "kafka:ListClustersV2",
          "kafka:ListNodes",
          "kafka:GetBootstrapBrokers",
          "elasticache:DescribeReplicationGroups",
          "elasticache:DescribeCacheClusters"
        ]
        Resource = "*"
      },
      {
        Sid      = "ReadProxyPsk"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = aws_secretsmanager_secret.zabbix_proxy_psk[0].arn
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "zabbix_proxy_ssm" {
  count      = local.zabbix_enabled ? 1 : 0
  role       = aws_iam_role.zabbix_proxy_role[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "zabbix_proxy_profile" {
  count = local.zabbix_enabled ? 1 : 0
  name  = "${var.env}-zabbix-proxy-profile"
  role  = aws_iam_role.zabbix_proxy_role[0].name
}

# -----------------------------------------------------------------------------
# Zabbix proxy instance (Ubuntu 22.04, proxy + agent2, SQLite buffer)
# Stateless apart from its offline buffer, so replacing it on user_data change
# is safe. Access is via SSM Session Manager (no SSH key, no inbound 22).
# -----------------------------------------------------------------------------
resource "aws_instance" "zabbix_proxy" {
  count                       = local.zabbix_enabled ? 1 : 0
  ami                         = var.zabbix_proxy_ami_id
  instance_type               = var.zabbix_proxy_instance_type
  subnet_id                   = aws_subnet.private-subnet[0].id
  vpc_security_group_ids      = [aws_security_group.zabbix_proxy_sg[0].id]
  iam_instance_profile        = aws_iam_instance_profile.zabbix_proxy_profile[0].name
  user_data_replace_on_change = true

  metadata_options {
    # Left "optional" until the imported Zabbix 6.4 AWS templates are confirmed
    # to use IMDSv2 for role_base auth; switch to "required" afterwards.
    http_tokens                 = "optional"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
    encrypted   = true
  }

  user_data = <<-EOF
    #!/bin/bash
    set -euxo pipefail
    exec > >(tee -a /var/log/zabbix-proxy-bootstrap.log) 2>&1
    export DEBIAN_FRONTEND=noninteractive
    . /etc/os-release

    ZV="${var.zabbix_version}"
    # 7.x moved the release package under /release/ and renamed it "latest"
    if [ "$${ZV%%.*}" -ge 7 ]; then
      REL_URL="https://repo.zabbix.com/zabbix/$${ZV}/release/ubuntu/pool/main/z/zabbix-release/zabbix-release_latest_$${ZV}+ubuntu$${VERSION_ID}_all.deb"
    else
      REL_URL="https://repo.zabbix.com/zabbix/$${ZV}/ubuntu/pool/main/z/zabbix-release/zabbix-release_$${ZV}-1+ubuntu$${VERSION_ID}_all.deb"
    fi
    wget -q -O /tmp/zabbix-release.deb "$REL_URL"
    dpkg -i /tmp/zabbix-release.deb
    apt-get update -q
    apt-get install -y -q zabbix-proxy-sqlite3 zabbix-agent2 fping
    snap install aws-cli --classic || true

    # PSK from Secrets Manager (via instance role)
    /snap/bin/aws secretsmanager get-secret-value \
      --region "${var.aws-region}" \
      --secret-id "${aws_secretsmanager_secret.zabbix_proxy_psk[0].arn}" \
      --query SecretString --output text > /etc/zabbix/zabbix_proxy.psk
    chown zabbix:zabbix /etc/zabbix/zabbix_proxy.psk
    chmod 0600 /etc/zabbix/zabbix_proxy.psk

    install -d -o zabbix -g zabbix -m 0750 /var/lib/zabbix

    cat > /etc/zabbix/zabbix_proxy.conf <<CONF
    ProxyMode=0
    Server=${var.zabbix_server_address}
    Hostname=${local.zabbix_proxy_hostname}
    LogFile=/var/log/zabbix/zabbix_proxy.log
    LogFileSize=50
    PidFile=/run/zabbix/zabbix_proxy.pid
    SocketDir=/run/zabbix
    DBName=/var/lib/zabbix/zabbix_proxy.db
    ProxyOfflineBuffer=24
    StartPollers=10
    StartHTTPPollers=5
    StartPingers=2
    CacheSize=128M
    Timeout=30
    FpingLocation=/usr/bin/fping
    LogSlowQueries=3000
    StatsAllowedIP=127.0.0.1
    TLSConnect=psk
    TLSPSKIdentity=${local.zabbix_psk_identity}
    TLSPSKFile=/etc/zabbix/zabbix_proxy.psk
    CONF

    # Local agent2: monitors the proxy host itself and runs the agent2 plugin
    # checks (MySQL on RDS, Redis on ElastiCache) on behalf of those hosts.
    CONF=/etc/zabbix/zabbix_agent2.conf
    sed -i -E "s|^Server=.*|Server=127.0.0.1|; s|^ServerActive=.*|ServerActive=127.0.0.1|; s|^Hostname=.*|Hostname=${local.zabbix_proxy_hostname}|" "$CONF"
    sed -i -E '/^HostMetadata=/d' "$CONF"
    echo "HostMetadata=${local.zabbix_host_metadata} proxy" >> "$CONF"

    systemctl enable zabbix-proxy zabbix-agent2
    systemctl restart zabbix-proxy zabbix-agent2
  EOF

  tags = {
    Name        = "${var.env}-zabbix-proxy"
    Env         = var.env
    Role        = "zabbix-proxy"
    ZabbixAgent = "true"
  }

  lifecycle {
    ignore_changes = [ami]

    precondition {
      condition     = var.zabbix_server_address != ""
      error_message = "zabbix_monitoring_enabled = true requires zabbix_server_address (the on-prem Zabbix server IP/DNS reachable over the VPN)."
    }
  }

  depends_on = [aws_secretsmanager_secret_version.zabbix_proxy_psk]
}

# -----------------------------------------------------------------------------
# Zabbix agent 2 rollout to existing EC2 instances via SSM
# -----------------------------------------------------------------------------
resource "aws_ssm_document" "install_zabbix_agent2" {
  count           = local.zabbix_enabled ? 1 : 0
  name            = "${var.env}-InstallZabbixAgent2"
  document_type   = "Command"
  document_format = "JSON"

  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Install Zabbix agent 2 (active mode) on Ubuntu and point it at the in-VPC Zabbix proxy."
    parameters = {
      ZabbixVersion = { type = "String", default = var.zabbix_version, allowedPattern = "^[0-9]+\\.[0-9]+$" }
      Hostname      = { type = "String", allowedPattern = "^[A-Za-z0-9._-]+$" }
      ProxyAddress  = { type = "String", allowedPattern = "^[0-9.]+$" }
      HostMetadata  = { type = "String", allowedPattern = "^[A-Za-z0-9 ._-]+$" }
      ExtraPackages = { type = "String", default = "", allowedPattern = "^[a-z0-9 .+-]*$" }
    }
    mainSteps = [{
      action = "aws:runShellScript"
      name   = "installZabbixAgent2"
      inputs = {
        timeoutSeconds = "900"
        runCommand = [
          # SSM runs this with /bin/sh (dash on Ubuntu): no "pipefail"
          "set -eu",
          "export DEBIAN_FRONTEND=noninteractive",
          ". /etc/os-release",
          "if [ \"$ID\" != \"ubuntu\" ]; then echo \"Unsupported OS: $ID\" >&2; exit 1; fi",
          "ZV='{{ ZabbixVersion }}'",
          "if ! dpkg -s zabbix-release >/dev/null 2>&1; then",
          # 7.x moved the release package under /release/ and renamed it "latest"
          "  if [ \"$${ZV%%.*}\" -ge 7 ]; then",
          "    REL_URL=\"https://repo.zabbix.com/zabbix/$${ZV}/release/ubuntu/pool/main/z/zabbix-release/zabbix-release_latest_$${ZV}+ubuntu$${VERSION_ID}_all.deb\"",
          "  else",
          "    REL_URL=\"https://repo.zabbix.com/zabbix/$${ZV}/ubuntu/pool/main/z/zabbix-release/zabbix-release_$${ZV}-1+ubuntu$${VERSION_ID}_all.deb\"",
          "  fi",
          "  wget -q -O /tmp/zabbix-release.deb \"$REL_URL\"",
          "  dpkg -i /tmp/zabbix-release.deb",
          "fi",
          "apt-get update -q",
          "apt-get install -y -q zabbix-agent2 {{ ExtraPackages }}",
          "CONF=/etc/zabbix/zabbix_agent2.conf",
          "sed -i -E 's|^Server=.*|Server={{ ProxyAddress }}|; s|^ServerActive=.*|ServerActive={{ ProxyAddress }}|; s|^Hostname=.*|Hostname={{ Hostname }}|' \"$CONF\"",
          "sed -i -E '/^HostMetadata=/d' \"$CONF\"",
          "echo 'HostMetadata={{ HostMetadata }}' >> \"$CONF\"",
          "systemctl enable zabbix-agent2",
          "systemctl restart zabbix-agent2",
          "systemctl --no-pager status zabbix-agent2 | head -5"
        ]
      }
    }]
  })

  tags = {
    Name = "${var.env}-install-zabbix-agent2"
    Env  = var.env
  }
}

resource "aws_ssm_association" "zabbix_agent2" {
  for_each         = local.zabbix_agent_targets
  name             = aws_ssm_document.install_zabbix_agent2[0].name
  association_name = "${each.key}-zabbix-agent2"

  targets {
    key    = "tag:Name"
    values = [each.key]
  }

  parameters = merge(
    {
      Hostname     = each.key
      ProxyAddress = aws_instance.zabbix_proxy[0].private_ip
      HostMetadata = local.zabbix_host_metadata
    },
    each.value != "" ? { ExtraPackages = each.value } : {}
  )

  # Agents need the proxy up before they can register
  depends_on = [aws_instance.zabbix_proxy]
}

# -----------------------------------------------------------------------------
# SSM access for instances that did not have it (needed for the rollout above).
# Attaching an instance profile / policy is an in-place change: no restart.
# -----------------------------------------------------------------------------
resource "aws_iam_role_policy_attachment" "bastion_ssm" {
  role       = aws_iam_role.bastion_role.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role" "mongodb_role" {
  name = "${var.env}-mongodb-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })

  tags = {
    Name = "${var.env}-mongodb-role"
    Env  = var.env
  }
}

resource "aws_iam_role_policy_attachment" "mongodb_ssm" {
  role       = aws_iam_role.mongodb_role.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "mongodb_profile" {
  name = "${var.env}-mongodb-profile"
  role = aws_iam_role.mongodb_role.name
}
