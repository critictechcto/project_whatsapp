"""Chatbot flow API (docs/contracts/flows.md, "API").

Lead stub: routes, roles and OpenAPI shapes are frozen. CRUD and the session reads work; the API
build (agent A) implements validate, publish, pause, activate, versions, restore, test and end.
"""

from django.db.models import Count, Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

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
from .models import Flow, FlowSession
from .schema_enums import FLOW_SESSION_STATUSES, FLOW_STATUSES
from .views import AutomationViewSet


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
        self.get_object().delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        operation_id="automations_flows_validate", request=None, responses=FlowValidationSerializer
    )
    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        raise NotImplementedError

    @extend_schema(operation_id="automations_flows_publish", request=None, responses=FlowSerializer)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        raise NotImplementedError

    @extend_schema(operation_id="automations_flows_pause", request=None, responses=FlowSerializer)
    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        raise NotImplementedError

    @extend_schema(
        operation_id="automations_flows_activate", request=None, responses=FlowSerializer
    )
    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        raise NotImplementedError

    @extend_schema(
        operation_id="automations_flows_versions_list",
        responses=FlowVersionSerializer(many=True),
    )
    @action(detail=True, methods=["get"])
    def versions(self, request, pk=None):
        raise NotImplementedError

    @extend_schema(
        operation_id="automations_flows_restore",
        request=FlowRestoreSerializer,
        responses=FlowSerializer,
    )
    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        raise NotImplementedError

    @extend_schema(
        operation_id="automations_flows_test",
        request=FlowTestSerializer,
        responses={202: FlowTestStartedSerializer},
    )
    @action(detail=True, methods=["post"])
    def test(self, request, pk=None):
        raise NotImplementedError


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
        session = self.get_object()
        return Response(
            FlowSessionDetailSerializer(session, context=self.get_serializer_context()).data
        )

    @extend_schema(
        operation_id="automations_flow_sessions_end",
        request=None,
        responses=FlowSessionDetailSerializer,
    )
    @action(detail=True, methods=["post"])
    def end(self, request, pk=None):
        raise NotImplementedError
