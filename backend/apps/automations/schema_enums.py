"""Contract enum names for automations (docs/contracts/wave-2.md). Values only; no model imports."""

AUTOMATION_TRIGGERS = ("keyword", "first_inbound", "new_contact", "outside_business_hours")
KEYWORD_MATCHES = ("exact", "contains")
AUTOMATION_ACTION_TYPES = (
    "send_text",
    "send_template",
    "add_tags",
    "assign",
    "close_conversation",
    "send_shop_menu",
    "send_catalog",
    "send_collection",
    "send_opt_in_request",
    "start_flow",
)
AUTOMATION_RUN_STATUSES = ("succeeded", "skipped", "failed")

# Chatbot flows (docs/contracts/flows.md).
FLOW_STATUSES = ("draft", "active", "paused")
FLOW_TRIGGERS = ("keyword", "first_inbound", "new_contact", "manual")
FLOW_NODE_TYPES = (
    "start",
    "send_message",
    "send_buttons",
    "send_list",
    "ask_question",
    "condition",
    "add_tags",
    "remove_tags",
    "set_contact_field",
    "assign",
    "handover",
    "opt_in_request",
    "send_template",
    "send_store",
    "wait",
    "go_to_flow",
    "end",
)
FLOW_SESSION_STATUSES = (
    "active",
    "waiting_reply",
    "waiting_timer",
    "completed",
    "handed_over",
    "expired",
    "replaced",
    "failed",
)
FLOW_LIVE_SESSION_STATUSES = ("active", "waiting_reply", "waiting_timer")
FLOW_SESSION_SOURCES = ("trigger", "rule", "test", "flow")
FLOW_STEP_STATUSES = ("succeeded", "waiting", "skipped", "failed")
FLOW_ISSUE_SEVERITIES = ("error", "warning")

ENUM_NAME_OVERRIDES = {
    "AutomationTriggerEnum": AUTOMATION_TRIGGERS,
    "KeywordMatchEnum": KEYWORD_MATCHES,
    "AutomationActionTypeEnum": AUTOMATION_ACTION_TYPES,
    "AutomationRunStatusEnum": AUTOMATION_RUN_STATUSES,
    "FlowStatusEnum": FLOW_STATUSES,
    "FlowTriggerEnum": FLOW_TRIGGERS,
    "FlowNodeTypeEnum": FLOW_NODE_TYPES,
    "FlowSessionStatusEnum": FLOW_SESSION_STATUSES,
    "FlowSessionSourceEnum": FLOW_SESSION_SOURCES,
    "FlowStepStatusEnum": FLOW_STEP_STATUSES,
    "FlowIssueSeverityEnum": FLOW_ISSUE_SEVERITIES,
}
