# -----------------------------------------------------------------------------
# Site-to-Site VPN: malawi-pg VPC <-> on-prem data centre
#
# Primary purpose: carry Zabbix proxy -> on-prem Zabbix server traffic
# (TCP 10051) privately. Routes to on-prem are propagated into the PRIVATE route
# table only, so only private-subnet workloads (Zabbix proxy, EKS nodes/pods)
# can reach on-prem. Nothing on-prem is exposed into the VPC by this file:
# no security group allows inbound traffic from the on-prem CIDRs.
# -----------------------------------------------------------------------------

locals {
  vpn_enabled = var.vpn_enabled
}

resource "aws_vpn_gateway" "onprem" {
  count           = local.vpn_enabled ? 1 : 0
  vpc_id          = aws_vpc.vpc.id
  amazon_side_asn = var.vpn_amazon_side_asn

  tags = {
    Name = "${var.env}-vgw"
    Env  = var.env
  }
}

resource "aws_customer_gateway" "onprem" {
  count      = local.vpn_enabled ? 1 : 0
  bgp_asn    = var.onprem_bgp_asn
  ip_address = var.onprem_vpn_public_ip
  type       = "ipsec.1"

  tags = {
    Name = "${var.env}-onprem-cgw"
    Env  = var.env
  }

  lifecycle {
    precondition {
      condition     = can(regex("^(\\d{1,3}\\.){3}\\d{1,3}$", var.onprem_vpn_public_ip))
      error_message = "vpn_enabled = true requires onprem_vpn_public_ip to be the public IPv4 address of the on-prem VPN device."
    }
    precondition {
      condition     = length(var.onprem_cidrs) > 0 && alltrue([for c in var.onprem_cidrs : can(cidrhost(c, 0))])
      error_message = "vpn_enabled = true requires onprem_cidrs to list the on-prem network CIDR(s), e.g. [\"192.168.10.0/24\"]."
    }
  }
}

resource "aws_cloudwatch_log_group" "vpn" {
  count             = local.vpn_enabled ? 1 : 0
  name              = "/aws/vpn/${var.env}-onprem"
  retention_in_days = 30

  tags = {
    Name = "${var.env}-vpn-logs"
    Env  = var.env
  }
}

resource "aws_vpn_connection" "onprem" {
  count               = local.vpn_enabled ? 1 : 0
  vpn_gateway_id      = aws_vpn_gateway.onprem[0].id
  customer_gateway_id = aws_customer_gateway.onprem[0].id
  type                = "ipsec.1"
  static_routes_only  = var.vpn_static_routes_only

  # Phase 2 traffic selectors AWS proposes when it initiates/rekeys. They must
  # equal the on-prem device's policy exactly: a policy-based device answers a
  # 0.0.0.0/0 <=> 0.0.0.0/0 rekey with TS_UNACCEPTABLE and the tunnel drops
  # every hour (seen 2026-11-30). local = on-prem side, remote = AWS side.
  local_ipv4_network_cidr  = var.vpn_onprem_selector_cidr
  remote_ipv4_network_cidr = var.vpn_aws_selector_cidr

  # Strong crypto only (AWS defaults also allow SHA1 / DH group 2).
  # The on-prem device must be configured with matching proposals.
  tunnel1_ike_versions                 = ["ikev2"]
  tunnel1_phase1_encryption_algorithms = ["AES256"]
  tunnel1_phase1_integrity_algorithms  = ["SHA2-256"]
  tunnel1_phase1_dh_group_numbers      = [14, 19, 20]
  tunnel1_phase2_encryption_algorithms = ["AES256"]
  tunnel1_phase2_integrity_algorithms  = ["SHA2-256"]
  tunnel1_phase2_dh_group_numbers      = [14, 19, 20]

  tunnel2_ike_versions                 = ["ikev2"]
  tunnel2_phase1_encryption_algorithms = ["AES256"]
  tunnel2_phase1_integrity_algorithms  = ["SHA2-256"]
  tunnel2_phase1_dh_group_numbers      = [14, 19, 20]
  tunnel2_phase2_encryption_algorithms = ["AES256"]
  tunnel2_phase2_integrity_algorithms  = ["SHA2-256"]
  tunnel2_phase2_dh_group_numbers      = [14, 19, 20]

  tunnel1_log_options {
    cloudwatch_log_options {
      log_enabled       = true
      log_group_arn     = aws_cloudwatch_log_group.vpn[0].arn
      log_output_format = "json"
    }
  }

  tunnel2_log_options {
    cloudwatch_log_options {
      log_enabled       = true
      log_group_arn     = aws_cloudwatch_log_group.vpn[0].arn
      log_output_format = "json"
    }
  }

  tags = {
    Name = "${var.env}-onprem-vpn"
    Env  = var.env
  }
}

# Static routes (only when BGP is not used)
resource "aws_vpn_connection_route" "onprem" {
  for_each               = local.vpn_enabled && var.vpn_static_routes_only ? toset(var.onprem_cidrs) : toset([])
  vpn_connection_id      = aws_vpn_connection.onprem[0].id
  destination_cidr_block = each.value
}

# Propagate on-prem routes into the private route table only
resource "aws_vpn_gateway_route_propagation" "private" {
  count          = local.vpn_enabled ? 1 : 0
  vpn_gateway_id = aws_vpn_gateway.onprem[0].id
  route_table_id = aws_route_table.private-rt.id
}
