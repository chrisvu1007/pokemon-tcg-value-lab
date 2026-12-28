from copy import deepcopy

import pytest
from verify_adoption import verify


def test_verified_import_only():
    ids = {
        "aws_lightsail_instance.app": "tcg-value-lab",
        "aws_lightsail_static_ip.web": "tcg-web",
        "aws_lightsail_static_ip_attachment.web": "tcg-web",
        "aws_lightsail_bucket.backups": "example",
        "aws_lightsail_bucket_resource_access.host": "example,tcg-value-lab",
        "aws_budgets_budget.account": "123456789012:tcg-account-before-credits",
    }
    plan = {
        "complete": True,
        "errored": False,
        "variables": {
            "account_id": {"value": "123456789012"},
            "backup_bucket_name": {"value": "example"},
            "adopt_existing": {"value": True},
        },
        "resource_changes": [
            {"address": address, "change": {"actions": ["no-op"], "importing": {"id": value}}}
            for address, value in ids.items()
        ],
    }
    verify(plan)
    for change in plan["resource_changes"]:
        body = change["change"]
        body["before"] = body.pop("importing")
    verify(plan)
    for actions in [["create"], ["delete"], ["update"], ["delete", "create"]]:
        altered = deepcopy(plan)
        altered["resource_changes"][0]["change"]["actions"] = actions
        with pytest.raises(ValueError):
            verify(altered)
    with pytest.raises(ValueError):
        verify({**plan, "resource_changes": plan["resource_changes"][:-1]})
    with pytest.raises(ValueError):
        verify({**plan, "complete": False})
    plan["resource_changes"][0]["change"]["before"]["id"] = "other-host"
    with pytest.raises(ValueError):
        verify(plan)
