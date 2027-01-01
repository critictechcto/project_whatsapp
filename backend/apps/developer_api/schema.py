"""OpenAPI description of the API key (imported by ``receivers`` at startup)."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class ApiKeyAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.developer_api.authentication.ApiKeyAuthentication"
    name = "upchatzApiKey"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "description": (
                "An UpChatz API key (`upc_live_…`), created on the API page of the dashboard. "
                "Server to server only."
            ),
        }
