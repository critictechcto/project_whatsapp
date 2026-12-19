from django.contrib.admin.apps import AdminConfig as DjangoAdminConfig


class AdminConfig(DjangoAdminConfig):
    """The Django admin with a login that locks after repeated failures."""

    default_site = "common.admin_site.LockingAdminSite"
