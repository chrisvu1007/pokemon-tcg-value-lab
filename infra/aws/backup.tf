# Lightsail defaults to private object access. Confirm the bucket settings
# and enable versioning before the first upload (see README.md).
resource "aws_lightsail_bucket" "backups" {
  name         = var.backup_bucket_name
  bundle_id    = "small_1_0"
  force_delete = false
  tags         = { Project = "tcg-value-lab" }
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_lightsail_bucket_resource_access" "host" {
  bucket_name   = aws_lightsail_bucket.backups.name
  resource_name = aws_lightsail_instance.app.name
}

output "backup_bucket" {
  value = aws_lightsail_bucket.backups.name
}
