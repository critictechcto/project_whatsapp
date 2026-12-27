from rest_framework.routers import SimpleRouter

from .views import MediaSampleViewSet, MessageTemplateViewSet

app_name = "message_templates"

router = SimpleRouter()
router.register("media-samples", MediaSampleViewSet, basename="template-media-sample")
router.register("", MessageTemplateViewSet, basename="template")

urlpatterns = router.urls
