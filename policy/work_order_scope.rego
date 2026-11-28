package agntid.tools.demo.append_followup

import future.keywords.contains
import future.keywords.if

default allow = false

allow if {
    input.tool.inputs.work_order_id == "WO-1042"
}

failed_rules contains "work_order_scope" if not allow

rule_meta := {
    "work_order_scope": {
        "constraint": "exact",
        "expected": "WO-1042",
        "input": "work_order_id",
        "label": "Only work order WO-1042 is in scope",
    },
}

decision := {
    "allow": allow,
    "failed_rules": failed_rules,
    "rule_meta": rule_meta,
}
