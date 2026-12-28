"""Read terraform show -json output on stdin. Never print the state or inputs."""

import json
import sys


def verify(plan):
    variables = plan["variables"]
    account = variables["account_id"]["value"]
    bucket = variables["backup_bucket_name"]["value"]
    expected = {
        "aws_lightsail_instance.app": "tcg-value-lab",
        "aws_lightsail_static_ip.web": "tcg-web",
        "aws_lightsail_static_ip_attachment.web": "tcg-web",
        "aws_lightsail_bucket.backups": bucket,
        "aws_lightsail_bucket_resource_access.host": f"{bucket},tcg-value-lab",
        "aws_budgets_budget.account": f"{account}:tcg-account-before-credits",
    }
    if variables["adopt_existing"]["value"] is not True or not plan["complete"] or plan["errored"]:
        raise ValueError("Expected a complete adoption plan.")
    for item in plan["resource_changes"]:
        address = item["address"]
        change = item["change"]
        if change["actions"] != ["no-op"] or address not in expected:
            raise ValueError("Unexpected resource or remote change. Inspect the plan.")
        expected_id = expected.pop(address)
        source = change.get("importing") or change["before"]
        if source.get("id") != expected_id:
            raise ValueError(f"Unexpected ID for {address}.")
    if expected:
        raise ValueError("Expected six existing resources.")


if __name__ == "__main__":
    try:
        verify(json.load(sys.stdin))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise SystemExit(f"Adoption check failed. {error}") from None
    print("Verified six existing Ohio resources and zero remote changes.")
