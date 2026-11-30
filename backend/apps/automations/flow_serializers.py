"""API shapes for chatbot flows (docs/contracts/flows.md, "API"). ``FooSerializer`` makes the
OpenAPI component ``Foo``.

The field shapes are frozen (the dashboard types are generated from them). Saving a draft only
checks the graph's shape (``flows.graph.check_shape``); node configs and the graph as a whole are
checked at validate/publish (``flows.graph.validate_graph``).
"""

import uuid

from rest_framework import serializers

from apps.inbox.serializers import UserSummarySerializer
from apps.whatsapp.models import PhoneNumber

from .flows.graph import check_shape
from .models import Flow, FlowSession
from .schema_enums import (
    FLOW_ISSUE_SEVERITIES,
    FLOW_NODE_TYPES,
    FLOW_SESSION_SOURCES,
    FLOW_SESSION_STATUSES,
    FLOW_STATUSES,
    FLOW_STEP_STATUSES,
    FLOW_TRIGGERS,
    KEYWORD_MATCHES,
)


def _workspace(serializer: serializers.Serializer):
    workspace = serializer.context.get("workspace")
    if workspace is None:  # pragma: no cover - views always pass it
        raise RuntimeError("Flow serializers need the workspace in their context.")
    return workspace


# --- Graph --------------------------------------------------------------------------------------


class FlowPositionSerializer(serializers.Serializer):
    x = serializers.FloatField()
    y = serializers.FloatField()


class FlowNodeSerializer(serializers.Serializer):
    id = serializers.RegexField(r"^[A-Za-z0-9_-]{1,40}$")
    type = serializers.ChoiceField(choices=FLOW_NODE_TYPES)
    position = FlowPositionSerializer()
    config = serializers.DictField(
        default=dict, help_text="Per node type; see docs/contracts/flows.md (Node types)."
    )


class FlowEdgeSerializer(serializers.Serializer):
    id = serializers.RegexField(r"^[A-Za-z0-9_-]{1,40}$")
    source = serializers.RegexField(r"^[A-Za-z0-9_-]{1,40}$")
    source_handle = serializers.CharField(
        max_length=50, help_text="next, button:<id>, row:<id>, other, no_reply, answered, …"
    )
    target = serializers.RegexField(r"^[A-Za-z0-9_-]{1,40}$")


class FlowGraphSerializer(serializers.Serializer):
    nodes = FlowNodeSerializer(many=True, max_length=200)
    edges = FlowEdgeSerializer(many=True, max_length=400)


# --- Flows --------------------------------------------------------------------------------------


class FlowVersionRefSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    number = serializers.IntegerField(read_only=True)
    published_at = serializers.DateTimeField(read_only=True)


class FlowSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(max_length=120)
    status = serializers.ChoiceField(choices=FLOW_STATUSES, read_only=True)
    phone_number_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Null applies to every number."
    )
    draft_graph = FlowGraphSerializer(required=False)
    priority = serializers.IntegerField(default=0, help_text="Lower is checked first.")
    session_timeout_minutes = serializers.IntegerField(min_value=5, max_value=10080, default=1440)
    published_version = FlowVersionRefSerializer(read_only=True, allow_null=True)
    has_unpublished_changes = serializers.SerializerMethodField()
    trigger = serializers.ChoiceField(choices=FLOW_TRIGGERS, read_only=True, allow_null=True)
    keywords = serializers.ListField(child=serializers.CharField(), read_only=True)
    keyword_match = serializers.ChoiceField(choices=KEYWORD_MATCHES, read_only=True)
    run_count = serializers.IntegerField(read_only=True)
    live_sessions = serializers.SerializerMethodField()
    last_triggered_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    def get_has_unpublished_changes(self, flow: Flow) -> bool:
        version = flow.published_version
        return version is None or version.graph != flow.draft_graph

    def get_live_sessions(self, flow: Flow) -> int:
        annotated = getattr(flow, "live_session_count", None)
        if annotated is not None:
            return annotated
        return flow.sessions.filter(status__in=FlowSession.LIVE_STATUSES).count()

    def validate_phone_number_id(self, value: uuid.UUID | None) -> uuid.UUID | None:
        if (
            value is not None
            and not PhoneNumber.objects.filter(workspace=_workspace(self), pk=value).exists()
        ):
            raise serializers.ValidationError("Choose a WhatsApp number from this workspace.")
        return value

    def validate_draft_graph(self, value: dict) -> dict:
        """Shape only: unique ids, sizes, one start at most, edges between existing nodes."""
        if self.partial:
            # PATCH makes nested fields optional too; a graph is always sent whole.
            full = FlowGraphSerializer(data=self.initial_data.get("draft_graph"))
            full.is_valid(raise_exception=True)
            value = full.validated_data
        graph = {
            "nodes": [dict(node) for node in value.get("nodes", [])],
            "edges": [dict(edge) for edge in value.get("edges", [])],
        }
        for node in graph["nodes"]:
            node["position"] = dict(node["position"])
            node["config"] = dict(node.get("config") or {})
        check_shape(graph)
        return graph

    def create(self, validated_data: dict) -> Flow:
        return Flow.objects.create(**validated_data)

    def update(self, instance: Flow, validated_data: dict) -> Flow:
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance


class FlowIssueSerializer(serializers.Serializer):
    severity = serializers.ChoiceField(choices=FLOW_ISSUE_SEVERITIES)
    code = serializers.CharField()
    message = serializers.CharField()
    node_id = serializers.CharField(allow_null=True)
    field = serializers.CharField(allow_null=True)


class FlowValidationSerializer(serializers.Serializer):
    valid = serializers.BooleanField()
    issues = FlowIssueSerializer(many=True)


class FlowVersionSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    number = serializers.IntegerField(read_only=True)
    published_at = serializers.DateTimeField(read_only=True)
    published_by = UserSummarySerializer(read_only=True, allow_null=True)


class FlowRestoreSerializer(serializers.Serializer):
    version_id = serializers.UUIDField()


class FlowTestSerializer(serializers.Serializer):
    contact_id = serializers.UUIDField()


class FlowTestStartedSerializer(serializers.Serializer):
    session_id = serializers.UUIDField()


# --- Sessions -----------------------------------------------------------------------------------


class FlowRefSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)


class FlowSessionContactSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    phone_e164 = serializers.CharField(read_only=True)


class FlowStepSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    node_id = serializers.CharField(read_only=True)
    node_type = serializers.ChoiceField(choices=FLOW_NODE_TYPES, read_only=True)
    status = serializers.ChoiceField(choices=FLOW_STEP_STATUSES, read_only=True)
    detail = serializers.CharField(read_only=True)
    message_id = serializers.UUIDField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)


class FlowSessionSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    flow = FlowRefSerializer(read_only=True)
    version_number = serializers.IntegerField(source="version.number", read_only=True)
    contact = FlowSessionContactSerializer(read_only=True)
    conversation_id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(choices=FLOW_SESSION_STATUSES, read_only=True)
    source = serializers.ChoiceField(choices=FLOW_SESSION_SOURCES, read_only=True)
    current_node_id = serializers.CharField(source="current_node", read_only=True)
    variables = serializers.DictField(read_only=True)
    wait_until = serializers.DateTimeField(read_only=True, allow_null=True)
    expires_at = serializers.DateTimeField(read_only=True, allow_null=True)
    ended_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class FlowSessionDetailSerializer(FlowSessionSerializer):
    steps = FlowStepSerializer(many=True, read_only=True)
