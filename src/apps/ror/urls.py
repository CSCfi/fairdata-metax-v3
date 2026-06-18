from django.urls import path

from .views import RorOrganizationViewSet

urlpatterns = [
    path("ror/", RorOrganizationViewSet.as_view({"get": "list"}), name="ror-list"),
    path("ror/<path:ror_id>/", RorOrganizationViewSet.as_view({"get": "retrieve"}), name="ror-detail"),
]
