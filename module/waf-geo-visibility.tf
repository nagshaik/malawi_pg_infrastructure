# AWS WAF v2 Web ACL with Geo-Visibility Rule (COUNT mode)
# Tracks traffic from Kenya (KE), Malawi (MW), and all other countries
# Does NOT block traffic - only counts/logs for visibility

# Data source to find the shared EKS ALB created by the AWS Load Balancer Controller
data "aws_lb" "pgvnext_shared_alb" {
  tags = {
    "elbv2.k8s.aws/cluster" = var.cluster-name
  }
}

resource "aws_wafv2_web_acl" "geo_visibility" {
  name  = "geo-visibility-acl"
  scope = "REGIONAL"

  default_action {
    allow {}
  }

  rule {
    name     = "Geo-Visibility"
    priority = 1
    action {
      count {} # COUNT mode - tracks but does not block
    }

    statement {
      geo_match_statement {
        country_codes = ["KE", "MW"] # Kenya, Malawi
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "GeoVisibilityKEMW"
      sampled_requests_enabled   = true
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "GeoVisibilityACL"
    sampled_requests_enabled   = true
  }

  tags = {
    Name        = "geo-visibility-acl"
    Environment = "production"
    Purpose     = "geo-tracking"
  }
}

# Associate WAF ACL with ALB
resource "aws_wafv2_web_acl_association" "geo_visibility_alb" {
  resource_arn = data.aws_lb.pgvnext_shared_alb.arn
  web_acl_arn  = aws_wafv2_web_acl.geo_visibility.arn
}
