variable "adopt_existing" {
  type        = bool
  description = "Import the six Ohio resources. Leave the existing key, firewall and notification subscriptions untouched."
  default     = true
}
variable "account_id" {
  description = "Expected 12-digit AWS account number. The provider refuses other accounts."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Enter a 12-digit AWS account number."
  }
}

variable "operator_cidr" {
  description = "Public IPv4 address of the deployment workstation, with a /32 mask."
  type        = string
  validation {
    condition     = can(cidrnetmask(var.operator_cidr)) && endswith(var.operator_cidr, "/32")
    error_message = "Use exactly one IPv4 address in /32 notation for SSH."
  }
}

variable "ssh_public_key" {
  default     = null
  description = "Omit for an existing tcg-ohio key. Otherwise supply a dedicated OpenSSH RSA .pub file."
  type        = string
  validation {
    condition     = var.ssh_public_key == null || can(regex("^ssh-rsa [A-Za-z0-9+/]+=*([ ][^\\r\\n]*)?$", trimspace(var.ssh_public_key)))
    error_message = "Supply a single ssh-rsa public key line."
  }
}

variable "budget_email" {
  default     = null
  type        = string
  description = "Optional initial subscriber for a fresh budget. Adoption leaves existing subscriptions unchanged."
  sensitive   = true
  validation {
    condition     = var.budget_email == null || can(regex("^[^@ ]+@[^@ ]+[.][^@ ]+$", var.budget_email))
    error_message = "An email address is required."
  }
}

variable "backup_bucket_name" {
  type        = string
  description = "Dedicated private Lightsail bucket in Ohio. Use the current name when adopting a deployment."
  validation {
    condition     = can(regex("^tcg-private-dumps-[a-z0-9]{8,32}$", var.backup_bucket_name))
    error_message = "Use tcg-private-dumps- followed by 8 to 32 lower-case letters and digits."
  }
}