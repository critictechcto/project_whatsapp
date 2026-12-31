from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import (
    EmbeddedSignupView,
    MessagingLimitsView,
    PhoneNumberViewSet,
    SignupConfigView,
    WhatsAppBusinessAccountViewSet,
)

app_name = "whatsapp"

router = SimpleRouter()
router.register("accounts", WhatsAppBusinessAccountViewSet, basename="account")
router.register("phone-numbers", PhoneNumberViewSet, basename="phone-number")

urlpatterns = [
    path("signup-config/", SignupConfigView.as_view(), name="signup-config"),
    path("embedded-signup/", EmbeddedSignupView.as_view(), name="embedded-signup"),
    path("messaging-limits/", MessagingLimitsView.as_view(), name="messaging-limits"),
    *router.urls,
]
