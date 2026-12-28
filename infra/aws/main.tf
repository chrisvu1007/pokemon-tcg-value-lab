resource "aws_budgets_budget" "account" {
  lifecycle {
    prevent_destroy = true
    # Subscriptions are managed in Billing after initial creation.
    ignore_changes = [notification]
  }
  name         = "tcg-account-before-credits"
  budget_type  = "COST"
  limit_amount = "20"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_types {
    include_credit = false
    include_refund = false
    include_tax    = true
  }

  dynamic "notification" {
    for_each = var.adopt_existing || nonsensitive(var.budget_email == null) ? {} : { "75" = "ACTUAL", "90" = "ACTUAL", "100" = "FORECASTED" }
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = tonumber(notification.key)
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value
      subscriber_email_addresses = [var.budget_email]
    }
  }
}

resource "aws_lightsail_key_pair" "operator" {
  count      = var.adopt_existing || var.ssh_public_key == null ? 0 : 1
  name       = "tcg-ohio"
  public_key = trimspace(var.ssh_public_key)
}

resource "aws_lightsail_instance" "app" {
  name              = "tcg-value-lab"
  availability_zone = "us-east-2a"
  blueprint_id      = "ubuntu_24_04"
  bundle_id         = "small_3_0"
  ip_address_type   = "ipv4"
  key_pair_name     = var.adopt_existing || var.ssh_public_key == null ? "tcg-ohio" : aws_lightsail_key_pair.operator[0].name
  user_data         = file("${path.module}/bootstrap.sh")
  tags              = { Project = "tcg-value-lab" }

  # Protect the database volume against unintended replacement.
  lifecycle {
    prevent_destroy = true
    # Lightsail does not return the original launch script when importing an existing host.
    ignore_changes = [user_data]
  }

  depends_on = [aws_budgets_budget.account, aws_lightsail_bucket.backups]
}

resource "aws_lightsail_instance_public_ports" "web" {
  count         = var.adopt_existing ? 0 : 1
  instance_name = aws_lightsail_instance.app.name
  port_info {
    protocol  = "tcp"
    from_port = 22
    to_port   = 22
    cidrs     = [var.operator_cidr]
  }
  dynamic "port_info" {
    for_each = [80, 443]
    content {
      protocol  = "tcp"
      from_port = port_info.value
      to_port   = port_info.value
      cidrs     = ["0.0.0.0/0"]
    }
  }
}

resource "aws_lightsail_static_ip" "web" {
  name       = "tcg-web"
  depends_on = [aws_lightsail_instance_public_ports.web]
}

resource "aws_lightsail_static_ip_attachment" "web" {
  static_ip_name = aws_lightsail_static_ip.web.name
  instance_name  = aws_lightsail_instance.app.name
}

output "public_ip" {
  value      = aws_lightsail_static_ip.web.ip_address
  depends_on = [aws_lightsail_static_ip_attachment.web]
}
