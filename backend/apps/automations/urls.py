from django.urls import path
from rest_framework.routers import SimpleRouter

from .flow_views import FlowSessionViewSet, FlowViewSet
from .views import AutomationRuleViewSet, AutomationRunViewSet, BusinessHoursViewSet

app_name = "automations"

router = SimpleRouter(use_regex_path=False)
router.register("rules", AutomationRuleViewSet, basename="rule")
router.register("runs", AutomationRunViewSet, basename="run")
router.register("flows", FlowViewSet, basename="flow")
router.register("flow-sessions", FlowSessionViewSet, basename="flow-session")

urlpatterns = [
    path(
        "business-hours/",
        BusinessHoursViewSet.as_view({"get": "retrieve", "patch": "partial_update"}),
        name="business-hours",
    ),
    *router.urls,
]
