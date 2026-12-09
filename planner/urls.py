from django.urls import path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("", views.map_page, name="map"),
    path("api/v1/route/", views.route_api, name="route-api-v1"),
    # Backward-compatible alias for the original unversioned path.
    path("api/route/", RedirectView.as_view(pattern_name="route-api-v1", query_string=True, permanent=False), name="route-api"),
]
