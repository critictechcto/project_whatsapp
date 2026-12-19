"""The default filter backend: related-object filters see only the request's workspace."""

from django_filters.filters import QuerySetRequestMixin
from django_filters.rest_framework import DjangoFilterBackend, FilterSet

from common.models import TenantScopedModel


class WorkspaceFilterSet(FilterSet):
    """Limits ``?waba=<id>``-style filters to the workspace of the request.

    django-filter checks the id against every row of the related model, so another workspace's id
    would return 200 and an unknown one 400, which tells ids that exist from ids that don't. Here
    both are unknown.
    """

    def __init__(self, data=None, queryset=None, *, request=None, prefix=None):
        super().__init__(data, queryset, request=request, prefix=prefix)
        workspace = getattr(request, "workspace", None)
        for item in self.filters.values():
            if not isinstance(item, QuerySetRequestMixin):
                continue
            choices = item.get_queryset(request)
            if choices is not None and issubclass(choices.model, TenantScopedModel):
                item.queryset = choices.filter(workspace=workspace) if workspace else choices.none()


class WorkspaceFilterBackend(DjangoFilterBackend):
    """``filterset_fields`` on a view uses ``WorkspaceFilterSet``. Subclass it for custom ones."""

    filterset_base = WorkspaceFilterSet
