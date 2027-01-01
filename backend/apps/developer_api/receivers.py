"""Connects the developer API to the sending path (auto-imported by ``BaseAppConfig``)."""

from apps.inbox import sending
from apps.inbox.models import Message

from . import schema, services  # noqa: F401  (schema registers the OpenAPI extension)

# A template accepted by the API is checked again at dispatch with its category then.
sending.register_dispatch_check(Message.Source.API, services.check_at_dispatch)
