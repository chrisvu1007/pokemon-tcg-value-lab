mock_provider "aws" {}

variables {
  adopt_existing     = false
  backup_bucket_name = "tcg-private-dumps-example01"
  account_id         = "123456789012"
  budget_email       = "ops@example.com"
  operator_cidr      = "192.0.2.1/32"
}

run "existing_key" {
  # The mock provider supplies computed port fields during an in-memory apply.
  command   = apply
  state_key = "mock-existing"

  assert {
    condition     = aws_lightsail_instance.app.availability_zone == "us-east-2a" && aws_lightsail_instance.app.bundle_id == "small_3_0" && aws_lightsail_instance.app.ip_address_type == "ipv4"
    error_message = "Expected the Ohio Lightsail bundle."
  }

  assert {
    condition     = length(aws_lightsail_key_pair.operator) == 0 && aws_lightsail_instance.app.key_pair_name == "tcg-ohio"
    error_message = "An existing key must stay external."
  }

  assert {
    condition = length(aws_lightsail_instance_public_ports.web[0].port_info) == 3 && alltrue([
      for p in aws_lightsail_instance_public_ports.web[0].port_info :
      p.protocol == "tcp" && p.from_port == p.to_port && contains([22, 80, 443], p.from_port) &&
      (p.from_port == 22 ? one(p.cidrs) == var.operator_cidr : one(p.cidrs) == "0.0.0.0/0")
    ])
    error_message = "Only SSH from the operator, HTTP and HTTPS are allowed."
  }

  assert {
    condition     = tonumber(aws_budgets_budget.account.limit_amount) == 20 && !one(aws_budgets_budget.account.cost_types).include_credit && length(aws_budgets_budget.account.notification) == 3
    error_message = "A $20 pre-credit budget and all three notices are required."
  }

  assert {
    condition     = aws_lightsail_bucket.backups.bundle_id == "small_1_0" && !aws_lightsail_bucket.backups.force_delete && aws_lightsail_bucket_resource_access.host.resource_name == "tcg-value-lab" && aws_lightsail_bucket_resource_access.host.bucket_name == var.backup_bucket_name
    error_message = "The smallest backup bundle must be bound to the app and protected against forced deletion."
  }
}

run "new_key" {
  command = plan
  variables {
    ssh_public_key = "ssh-rsa AAAA fake-key"

  }
  assert {
    condition     = length(aws_lightsail_key_pair.operator) == 1
    error_message = "Public-key import should be enabled."
  }
}

run "reject_broad_ssh" {
  command = plan
  variables { operator_cidr = "0.0.0.0/0" }
  expect_failures = [var.operator_cidr]
}

run "reject_private_key" {
  command = plan
  variables { ssh_public_key = "-----BEGIN PRIVATE KEY-----" }
  expect_failures = [var.ssh_public_key]
}

run "budget_without_email" {
  command = plan
  variables { budget_email = null }
  assert {
    condition     = tonumber(aws_budgets_budget.account.limit_amount) == 20 && length(aws_budgets_budget.account.notification) == 0
    error_message = "Omitting email must preserve the budget without any notifications."
  }
}
run "adoption_excludes_external_settings" {
  override_resource { target = aws_lightsail_instance.app }
  override_resource { target = aws_lightsail_static_ip.web }
  override_resource { target = aws_lightsail_static_ip_attachment.web }
  override_resource { target = aws_lightsail_bucket.backups }
  override_resource { target = aws_lightsail_bucket_resource_access.host }
  override_resource { target = aws_budgets_budget.account }
  command = plan
  variables {
    adopt_existing = true
    budget_email   = "ops@example.com"
  }
  assert {
    condition     = length(aws_lightsail_instance_public_ports.web) == 0 && length(aws_lightsail_key_pair.operator) == 0 && length(aws_budgets_budget.account.notification) == 0
    error_message = "Adoption must leave the firewall, key and subscriptions external."
  }
}