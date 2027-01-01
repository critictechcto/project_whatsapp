"""Contract enum names for the developer API (docs/contracts/developer-api.md). Values only."""

DEVELOPER_API_KEY_STATUSES = ("active", "cancelled")
DEVELOPER_API_REQUEST_OUTCOMES = ("accepted", "replayed", "refused")
DEVELOPER_MESSAGE_STATUSES = ("queued", "sending", "sent", "delivered", "read", "failed")
DEVELOPER_API_REQUEST_STATUSES = ("refused", *DEVELOPER_MESSAGE_STATUSES)

ENUM_NAME_OVERRIDES = {
    "DeveloperApiKeyStatusEnum": DEVELOPER_API_KEY_STATUSES,
    "DeveloperApiRequestOutcomeEnum": DEVELOPER_API_REQUEST_OUTCOMES,
    "DeveloperMessageStatusEnum": DEVELOPER_MESSAGE_STATUSES,
    "DeveloperApiRequestStatusEnum": DEVELOPER_API_REQUEST_STATUSES,
    "DeveloperMessageAcceptedStatusEnum": ("accepted",),
}
