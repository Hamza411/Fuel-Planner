from django.contrib import admin

from .models import Station


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "state", "retail_price", "lat", "lon")
    list_filter = ("state",)
    search_fields = ("name", "city", "state")
