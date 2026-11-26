output "eks_cluster_endpoint" {
  value = module.eks.cluster_endpoint
}

output "eks_cluster_ca_certificate" {
  value = module.eks.cluster_ca_certificate
}

output "eks_cluster_name" {
  value = module.eks.cluster_name
}

# VPC and Subnet Outputs
output "private_subnet_ids" {
  description = "List of private subnet IDs"
  value       = module.eks.private_subnet_ids
}

# VPN / Zabbix
output "vpn_connection_id" {
  value = module.eks.vpn_connection_id
}

output "vpn_tunnel_addresses" {
  value = module.eks.vpn_tunnel_addresses
}

output "vpn_tunnel_preshared_keys" {
  value     = module.eks.vpn_tunnel_preshared_keys
  sensitive = true
}

output "zabbix_proxy_hostname" {
  value = module.eks.zabbix_proxy_hostname
}

output "zabbix_proxy_private_ip" {
  value = module.eks.zabbix_proxy_private_ip
}

output "zabbix_proxy_psk_identity" {
  value = module.eks.zabbix_proxy_psk_identity
}

output "zabbix_proxy_psk_secret_arn" {
  value = module.eks.zabbix_proxy_psk_secret_arn
}
