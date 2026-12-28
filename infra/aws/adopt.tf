# Import is opt-in. Each set contains exactly one verified provider import ID.
# These blocks remain inert once the objects have a Terraform state address.
import {
  for_each = var.adopt_existing ? toset(["tcg-value-lab"]) : toset([])
  to       = aws_lightsail_instance.app
  id       = each.value
}

import {
  for_each = var.adopt_existing ? toset(["tcg-web"]) : toset([])
  to       = aws_lightsail_static_ip.web
  id       = each.value
}

import {
  for_each = var.adopt_existing ? toset(["tcg-web"]) : toset([])
  to       = aws_lightsail_static_ip_attachment.web
  id       = each.value
}

import {
  for_each = var.adopt_existing ? toset([var.backup_bucket_name]) : toset([])
  to       = aws_lightsail_bucket.backups
  id       = each.value
}

import {
  for_each = var.adopt_existing ? toset(["${var.backup_bucket_name},tcg-value-lab"]) : toset([])
  to       = aws_lightsail_bucket_resource_access.host
  id       = each.value
}

import {
  for_each = var.adopt_existing ? toset(["${var.account_id}:tcg-account-before-credits"]) : toset([])
  to       = aws_budgets_budget.account
  id       = each.value
}
