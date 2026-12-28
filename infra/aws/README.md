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

## Adopt existing resources before planning

The Ohio deployment was created outside Terraform. **Import it before any apply.** Use temporary credentials for the intended account. Copy `terraform.tfvars.example` to `terraform.tfvars` and set the account number, operator's public IPv4 /32 and existing backup bucket name. Omit `ssh_public_key` when the Lightsail key `tcg-ohio` already exists. Omit `budget_email` when the role lacks AWS Budgets permissions. Without it, this module creates no billing alerts.

Inspect the resources in AWS Core or the console first. Confirm the exact zone, bundle, image, IP type, key and tag values against `main.tf`. Adjust the code to match the actual host if necessary. Run the following once from an empty local state, replacing BUCKET with the existing private bucket name. Import the attachment and resource grant only if they already exist. Terraform import records live objects in local state.

~~~sh
terraform import aws_lightsail_instance.app tcg-value-lab
terraform import aws_lightsail_static_ip.web tcg-web
terraform import aws_lightsail_static_ip_attachment.web tcg-web
terraform import aws_lightsail_bucket.backups BUCKET
terraform import aws_lightsail_bucket_resource_access.host BUCKET,tcg-value-lab
terraform state list
terraform plan -out=review.tfplan
~~~

Local Terraform state is plaintext. Encrypt its backup and keep it outside the checkout. Use a single operator for state changes. The provider cannot import a [Lightsail key pair](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/lightsail_key_pair) or the public ports resource. The first apply will reconcile **all** public ports. Verify that the operator's current IP can still reach SSH before proceeding. Only ports 80 and 443 are open to everyone. Stop if the plan proposes a replacement, an unexpected new server, a missing bucket or any deletion. The host and bucket have destruction guards. Launch script edits do not run on an existing machine.

To add account-wide monthly spending alerts, set `budget_email` only with billing access. If the budget already exists, import it before planning with `terraform import 'aws_budgets_budget.account[0]' ACCOUNT_ID:tcg-account-before-credits`. Actual costs over $15 and $18 and a forecast above $20 trigger notifications. Credits and refunds are excluded. [AWS Budgets notifications](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) can be delayed and do not stop charges.

## New deployment only

For a separate fresh account, use a unique private bucket name and a dedicated OpenSSH RSA public key in `ssh_public_key`. Review the plan as above. After approving the intended costs and resources, apply the saved plan with `terraform apply review.tfplan`. Read `terraform output -raw public_ip` and `terraform output -raw backup_bucket`. Check the instance firewall, verify the SSH host fingerprint independently and connect as ubuntu. Verify `sudo cloud-init status --wait` and `sudo test -f /etc/tcg/bootstrap-ready`. The launch script prepares dependencies only. Deploy the application and migrate the database separately.

## Private backups

Lightsail grants the attached host full programmatic access to this bucket. The host requires no stored AWS keys. Treat host compromise as potential backup compromise and retain an independent offline backup. The provider cannot configure [Lightsail bucket access rules and versioning](https://docs.aws.amazon.com/cli/latest/reference/lightsail/update-bucket.html). Verify these independently before any upload.

~~~sh
aws lightsail get-buckets --region us-east-2 --bucket-name BUCKET
~~~

Require `getObject=private`, `allowPublicOverrides=false`, `versioning=Enabled`, no cross-account grants and only the expected host. For a new empty bucket configure it before use and check again.

~~~sh
aws lightsail update-bucket --region us-east-2 --bucket-name BUCKET --access-rules getObject=private,allowPublicOverrides=false --versioning Enabled
~~~

Review backup dates, size and historical versions regularly. No automatic expiration is configured. Restore into an isolated database and verify counts before retiring an older backup.
