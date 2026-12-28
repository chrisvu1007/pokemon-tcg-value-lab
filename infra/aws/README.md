# Ohio infrastructure

One Ubuntu 24.04 Lightsail host runs the application and PostgreSQL. The 2 GB IPv4 bundle and the smallest object storage bundle cost about $13 per month combined before tax, credits and usage overages. Review [Lightsail prices](https://aws.amazon.com/lightsail/pricing/) and monitor transfer, backup storage and object versions. Release an unused static IP promptly. A single host has downtime during maintenance and failures.

## Local checks

Run Terraform 1.14.6 from this directory. Use the committed provider lockfile and keep state, plans, keys and variable values private. The tests use a mock AWS provider.

~~~sh
terraform init -backend=false
terraform fmt -check
terraform validate
terraform test
~~~

## Adopt the existing Ohio deployment

Use Terraform 1.14.6 with temporary AWS credentials for the intended account. AWS Core authentication alone does not give the local Terraform provider credentials. Copy `terraform.tfvars.example` to `terraform.tfvars`. Keep `adopt_existing = true` and supply the account number, private bucket name and operator's public IPv4 /32. Keep this file and the plaintext Terraform state private. Store an encrypted backup outside the checkout and allow only one operator to maintain the state.

Confirm the actual Ohio zone, bundle, image, key, firewall, IP type and tags before importing. The provider cannot import the existing [key pair](https://registry.terraform.io/providers/hashicorp/aws/6.75.0/docs/resources/lightsail_key_pair) or [public ports](https://github.com/hashicorp/terraform-provider-aws/blob/v6.75.0/internal/service/lightsail/instance_public_ports.go). Adoption leaves both outside Terraform. Verify SSH is restricted to the operator /32 and only HTTP and HTTPS are open to everyone. Changes to the launch script do not run on an existing host.

The six import blocks in `adopt.tf` read the instance, IP, attachment, bucket, access grant and budget during planning. The Python verifier checks the complete plan offline. It rejects unexpected addresses, IDs, missing resources and any proposed remote change. A saved plan can contain sensitive values. Keep it local.

~~~sh
terraform plan -out=review.tfplan
terraform show -json review.tfplan | python verify_adoption.py
~~~

Stop if either command fails or the plan includes changes. Resolve any discrepancy before proceeding. With a verified imports-only plan and authorization to record local state, run `terraform apply review.tfplan` and check `terraform state list`. Confirm a subsequent plan shows no changes. Keep adoption enabled afterward.

Alternatively, to record state without applying a plan, use these CLI imports instead of the plan-based import step. Substitute the real BUCKET and ACCOUNT_ID. Skip addresses already in state. The ID formats follow the provider documentation for the [attachment](https://registry.terraform.io/providers/hashicorp/aws/6.75.0/docs/resources/lightsail_static_ip_attachment), [grant](https://registry.terraform.io/providers/hashicorp/aws/6.75.0/docs/resources/lightsail_bucket_resource_access) and [budget](https://registry.terraform.io/providers/hashicorp/aws/6.75.0/docs/resources/budgets_budget).

~~~sh
terraform import aws_budgets_budget.account ACCOUNT_ID:tcg-account-before-credits
terraform import aws_lightsail_bucket.backups BUCKET
terraform import aws_lightsail_instance.app tcg-value-lab
terraform import aws_lightsail_static_ip.web tcg-web
terraform import aws_lightsail_static_ip_attachment.web tcg-web
terraform import aws_lightsail_bucket_resource_access.host BUCKET,tcg-value-lab
terraform state list
terraform plan -out=review.tfplan
terraform show -json review.tfplan | python verify_adoption.py
~~~

The monthly account budget tracks $20 before credits and refunds even without an email address. Existing subscriptions stay under AWS Billing control. Configure any alerts there after adoption. [AWS Budgets notifications](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) can be delayed and do not stop charges.

## New deployment only

For a separate fresh account only, set `adopt_existing = false`. Supply `budget_email` at initial creation if you want actual alerts over $15 and $18 and a forecast alert over $20. Use a unique private bucket name and a dedicated OpenSSH RSA public key in `ssh_public_key`. Review `terraform plan -out=review.tfplan` manually. The adoption verifier intentionally rejects new infrastructure. After approving the intended costs and resources, apply the saved plan with `terraform apply review.tfplan`. Read `terraform output -raw public_ip` and `terraform output -raw backup_bucket`. Check the instance firewall, verify the SSH host fingerprint independently and connect as ubuntu. Verify `sudo cloud-init status --wait` and `sudo test -f /etc/tcg/bootstrap-ready`. The launch script prepares dependencies only. Deploy the application and migrate the database separately.

## Private backups

Lightsail grants the attached host full programmatic access to this bucket. The host requires no stored AWS keys. Treat host compromise as potential backup compromise and retain an independent offline backup. The provider cannot configure [Lightsail bucket access rules and versioning](https://docs.aws.amazon.com/cli/latest/reference/lightsail/update-bucket.html). Verify these independently before any upload.

~~~sh
aws lightsail get-buckets --region us-east-2 --bucket-name BUCKET
~~~

Require `getObject=private`, `allowPublicOverrides=false`, `versioning=Enabled`, no cross-account grants and only the expected host. For a new empty bucket configure it before use and check again.

~~~sh
aws lightsail update-bucket --region us-east-2 --bucket-name BUCKET --access-rules getObject=private,allowPublicOverrides=false --versioning Enabled
~~~

Review backup dates, size and historical versions regularly. The [host backup job](../../docs/lightsail.md#protect-the-database) rotates verified archives. Older versions without receipts require manual review. Restore into an isolated database and verify counts before retiring an older backup.
