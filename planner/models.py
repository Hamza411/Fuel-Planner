from django.db import models


class Station(models.Model):
    """A fuel station / truckstop from the supplied price list."""

    opis_id = models.IntegerField(null=True, blank=True, db_index=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=100, db_index=True)
    state = models.CharField(max_length=8, db_index=True)  # e.g. "OK"
    rack_id = models.CharField(max_length=32, blank=True)
    retail_price = models.FloatField()  # USD per gallon
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    geocode_source = models.CharField(max_length=32, blank=True, default="")
    geocode_accuracy_miles = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["state", "city", "retail_price"]
        indexes = [
            models.Index(fields=["lat", "lon"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state}) ${self.retail_price:.2f}/gal"
