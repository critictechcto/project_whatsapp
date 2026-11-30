"""Chatbot flow API (docs/contracts/flows.md, "API").

Routes, roles and OpenAPI shapes are frozen: viewers read, admins write. Publishing runs the
publish checks (``flows/graph.py``) and snapshots the draft into an immutable ``FlowVersion``;
sessions are run by ``flows/engine.py`` (the test action starts one).
"""

import copy

from django.db import transaction
from django.db.models import Count, F, Max, Prefetch, Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.billing import entitlements
from apps.contacts.models import Contact
from apps.inbox.models import Conversation
from common.exceptions import Conflict, FeatureNotAvailable

from .flow_serializers import (
    FlowRestoreSerializer,
    FlowSerializer,
    FlowSessionDetailSerializer,
    FlowSessionSerializer,
    FlowTestSerializer,
    FlowTestStartedSerializer,
    FlowValidationSerializer,
    FlowVersionSerializer,
)
from .flows import engine as flow_engine
from .flows import graph as flow_graph
from .models import Flow, FlowSession, FlowStepLog, FlowVersion
from .schema_enums import FLOW_SESSION_STATUSES, FLOW_STATUSES
from .views import AutomationViewSet

FEATURE_MESSAGE = (
    "Chatbot flows are not included in your plan. Upgrade your plan to publish and run flows."
)


class FlowInvalid(exceptions.APIException):
    """400 ``flow_invalid``: the draft fails the publish checks. The error envelope's ``details``
    is ``{"issues": FlowIssue[]}`` (errors and warnings)."""

    status_code = 400
    default_code = "flow_invalid"
    default_detail = "Fix the errors in the flow before publishing it."

    def __init__(self, issues: list[flow_graph.Issue]) -> None:
        super().__init__()
        # common.exceptions renders a dict ``detail`` as ``details``. Set it directly: passing it
        # to APIException would turn None (node_id, field) into the string "None".
        self.detail = {"issues": [issue.as_dict() for issue in issues]}


class FlowNotPublished(Conflict):
    default_code = "flow_not_published"
    default_detail = "Publish the flow before activating it."


class FlowNotActive(Conflict):
    default_code = "flow_not_active"
    default_detail = "Publish or activate the flow before testing it."


class NoConversation(Conflict):
    default_code = "no_conversation"
    default_detail = "This contact has no conversation yet. They need to message you first."


def end_live_sessions(sessions, status: str) -> int:
    """End the live sessions in ``sessions`` with an ended ``status`` in one update."""
    now = timezone.now()
    return sessions.filter(status__in=FlowSession.LIVE_STATUSES).update(
        status=status, ended_at=now, wait_until=None, updated_at=now
    )


class FlowViewSet(AutomationViewSet):
    """Multi-step chatbots built on the canvas."""

    queryset = Flow.objects.select_related("published_version").annotate(
        live_session_count=Count(
            "sessions", filter=Q(sessions__status__in=FlowSession.LIVE_STATUSES)
        )
    )
    serializer_class = FlowSerializer
    lookup_value_converter = "uuid"

    @extend_schema(
        operation_id="automations_flows_list",
        parameters=[OpenApiParameter("status", OpenApiTypes.STR, enum=FLOW_STATUSES)],
        responses=FlowSerializer(many=True),
    )
    def list(self, request):
        queryset = self.get_queryset()
        flow_status = self.query_choice("status", FLOW_STATUSES)
        if flow_status is not None:
            queryset = queryset.filter(status=flow_status)
        return self.paginated(queryset, FlowSerializer)

    @extend_schema(
        operation_id="automations_flows_create",
        request=FlowSerializer,
        responses={201: FlowSerializer},
    )
    def create(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        flow = serializer.save(workspace=self.workspace)
        return Response(
            self.get_serializer(self.get_queryset().get(pk=flow.pk)).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(operation_id="automations_flows_retrieve", responses=FlowSerializer)
    def retrieve(self, request, pk=None):
        return Response(self.get_serializer(self.get_object()).data)

    @extend_schema(
        operation_id="automations_flows_partial_update",
        request=FlowSerializer,
        responses=FlowSerializer,
    )
    def partial_update(self, request, pk=None):
        flow = self.get_object()
        serializer = self.get_serializer(flow, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(self.get_serializer(self.get_queryset().get(pk=flow.pk)).data)

    @extend_schema(operation_id="automations_flows_destroy", responses={204: None})
    def destroy(self, request, pk=None):
        flow = self.get_object()
        with transaction.atomic():
            end_live_sessions(FlowSession.objects.filter(flow=flow), FlowSession.Status.EXPIRED)
            flow.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        operation_id="automations_flows_validate", request=None, responses=FlowValidationSerializer
    )
    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        flow = self.get_object()
        issues = flow_graph.validate_graph(flow.draft_graph, workspace=self.workspace, flow=flow)
        body = {
            "valid": not flow_graph.has_errors(issues),
            "issues": [issue.as_dict() for issue in issues],
        }
        return Response(FlowValidationSerializer(body).data)

    @extend_schema(operation_id="automations_flows_publish", request=None, responses=FlowSerializer)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        with transaction.atomic():
            flow = self.locked_flow()
            self.require_feature()
            issues = flow_graph.validate_graph(
                flow.draft_graph, workspace=self.workspace, flow=flow
            )
            if flow_graph.has_errors(issues):
                raise FlowInvalid(issues)
            number = (flow.versions.aggregate(last=Max("number"))["last"] or 0) + 1
            version = FlowVersion.objects.create(
                workspace=self.workspace,
                flow=flow,
                number=number,
                graph=copy.deepcopy(flow.draft_graph),
                published_by=request.user,
            )
            flow.trigger, flow.keywords, flow.keyword_match = flow_graph.normalise_start(
                flow.draft_graph
            )
            flow.published_version = version
            flow.status = Flow.Status.ACTIVE
            flow.save(
                update_fields=[
                    "published_version",
                    "trigger",
                    "keywords",
                    "keyword_match",
                    "status",
                    "updated_at",
                ]
            )
        return self.flow_response(flow)

    @extend_schema(operation_id="automations_flows_pause", request=None, responses=FlowSerializer)
    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        with transaction.atomic():
            flow = self.locked_flow()
            if flow.status == Flow.Status.ACTIVE:
                flow.status = Flow.Status.PAUSED
                flow.save(update_fields=["status", "updated_at"])
            end_live_sessions(FlowSession.objects.filter(flow=flow), FlowSession.Status.EXPIRED)
        return self.flow_response(flow)

    @extend_schema(
        operation_id="automations_flows_activate", request=None, responses=FlowSerializer
    )
    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        with transaction.atomic():
            flow = self.locked_flow()
            if flow.published_version_id is None:
                raise FlowNotPublished()
            self.require_feature()
            if flow.status != Flow.Status.ACTIVE:
                flow.status = Flow.Status.ACTIVE
                flow.save(update_fields=["status", "updated_at"])
        return self.flow_response(flow)

    @extend_schema(
        operation_id="automations_flows_versions_list",
        responses=FlowVersionSerializer(many=True),
    )
    @action(detail=True, methods=["get"])
    def versions(self, request, pk=None):
        flow = self.get_object()
        versions = FlowVersion.objects.filter(flow=flow, workspace=self.workspace).select_related(
            "published_by"
        )
        return self.paginated(versions, FlowVersionSerializer)

    @extend_schema(
        operation_id="automations_flows_restore",
        request=FlowRestoreSerializer,
        responses=FlowSerializer,
    )
    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        flow = self.get_object()
        serializer = FlowRestoreSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        version = FlowVersion.objects.filter(
            flow=flow, workspace=self.workspace, pk=serializer.validated_data["version_id"]
        ).first()
        if version is None:
            raise serializers.ValidationError({"version_id": ["Choose a version of this flow."]})
        flow.draft_graph = copy.deepcopy(version.graph)
        flow.save(update_fields=["draft_graph", "updated_at"])
        return self.flow_response(flow)

    @extend_schema(
        operation_id="automations_flows_test",
        request=FlowTestSerializer,
        responses={202: FlowTestStartedSerializer},
    )
    @action(detail=True, methods=["post"])
    def test(self, request, pk=None):
        flow = self.get_object()
        serializer = FlowTestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        contact = Contact.objects.filter(
            workspace=self.workspace, pk=serializer.validated_data["contact_id"]
        ).first()
        if contact is None:
            raise serializers.ValidationError(
                {"contact_id": ["Choose a contact of this workspace."]}
            )
        conversation = self.latest_conversation(flow, contact)
        if conversation is None:
            raise NoConversation()
        if flow.status != Flow.Status.ACTIVE or flow.published_version_id is None:
            raise FlowNotActive()
        self.require_feature()
        try:
            session = flow_engine.start_session(
                flow=flow, conversation=conversation, source=FlowSession.Source.TEST
            )
        except flow_engine.FlowNotActive as exc:
            raise FlowNotActive() from exc
        return Response(
            FlowTestStartedSerializer({"session_id": session.pk}).data,
            status=status.HTTP_202_ACCEPTED,
        )

    # Helpers

    def locked_flow(self) -> Flow:
        """The URL's flow, row-locked for the current transaction (404 outside the workspace).

        The viewset queryset is annotated (GROUP BY), which Postgres can't lock, so this locks a
        plain row after the usual lookup and permission checks.
        """
        flow = self.get_object()
        return (
            Flow.objects.select_for_update(of=("self",))
            .select_related("phone_number")
            .get(pk=flow.pk, workspace=self.workspace)
        )

    def flow_response(self, flow: Flow) -> Response:
        return Response(self.get_serializer(self.get_queryset().get(pk=flow.pk)).data)

    def require_feature(self) -> None:
        if not entitlements.has_feature(self.workspace, entitlements.CHATBOT_FLOWS):
            raise FeatureNotAvailable(FEATURE_MESSAGE)

    def latest_conversation(self, flow: Flow, contact: Contact) -> Conversation | None:
        """The contact's most recent conversation, on the flow's number when it has one."""
        conversations = Conversation.objects.filter(workspace=self.workspace, contact=contact)
        if flow.phone_number_id is not None:
            conversations = conversations.filter(phone_number_id=flow.phone_number_id)
        return conversations.order_by(
            F("last_message_at").desc(nulls_last=True), "-created_at"
        ).first()


class FlowSessionViewSet(AutomationViewSet):
    """Customers' ways through flows: the per-customer run log."""

    queryset = FlowSession.objects.select_related("flow", "version", "contact")
    serializer_class = FlowSessionSerializer
    lookup_value_converter = "uuid"

    @extend_schema(
        operation_id="automations_flow_sessions_list",
        parameters=[
            OpenApiParameter("flow", OpenApiTypes.UUID, description="Flow id."),
            OpenApiParameter("status", OpenApiTypes.STR, enum=FLOW_SESSION_STATUSES),
            OpenApiParameter("contact", OpenApiTypes.UUID, description="Contact id."),
        ],
        responses=FlowSessionSerializer(many=True),
    )
    def list(self, request):
        queryset = self.get_queryset()
        flow_id = self.query_uuid("flow")
        if flow_id is not None:
            queryset = queryset.filter(flow_id=flow_id)
        session_status = self.query_choice("status", FLOW_SESSION_STATUSES)
        if session_status is not None:
            queryset = queryset.filter(status=session_status)
        contact_id = self.query_uuid("contact")
        if contact_id is not None:
            queryset = queryset.filter(contact_id=contact_id)
        return self.paginated(queryset, FlowSessionSerializer)

    @extend_schema(
        operation_id="automations_flow_sessions_retrieve", responses=FlowSessionDetailSerializer
    )
    def retrieve(self, request, pk=None):
        return self.detail_response(self.get_object())

    @extend_schema(
        operation_id="automations_flow_sessions_end",
        request=None,
        responses=FlowSessionDetailSerializer,
    )
    @action(detail=True, methods=["post"])
    def end(self, request, pk=None):
        session = self.get_object()
        end_live_sessions(FlowSession.objects.filter(pk=session.pk), FlowSession.Status.COMPLETED)
        return self.detail_response(session)

    def detail_response(self, session: FlowSession) -> Response:
        """The session with its steps, oldest first."""
        session = (
            self.get_queryset()
            .prefetch_related(
                Prefetch("steps", queryset=FlowStepLog.objects.order_by("created_at"))
            )
            .get(pk=session.pk)
        )
        return Response(
            FlowSessionDetailSerializer(session, context=self.get_serializer_context()).data
        )
