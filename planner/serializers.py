from rest_framework import serializers


class RouteQuerySerializer(serializers.Serializer):
    """Validates the GET query parameters for the route endpoint."""

    start = serializers.CharField(required=False, allow_blank=True, trim_whitespace=True)
    finish = serializers.CharField(required=False, allow_blank=True, trim_whitespace=True)
    start_lat = serializers.FloatField(required=False)
    start_lon = serializers.FloatField(required=False)
    finish_lat = serializers.FloatField(required=False)
    finish_lon = serializers.FloatField(required=False)

    def validate(self, attrs):
        if not (attrs.get("start") or (attrs.get("start_lat") is not None and attrs.get("start_lon") is not None)):
            raise serializers.ValidationError({"start": "Provide 'start' text or start_lat/start_lon."})
        if not (attrs.get("finish") or (attrs.get("finish_lat") is not None and attrs.get("finish_lon") is not None)):
            raise serializers.ValidationError({"finish": "Provide 'finish' text or finish_lat/finish_lon."})
        for name in ("start", "finish"):
            lat = attrs.get(f"{name}_lat")
            lon = attrs.get(f"{name}_lon")
            if (lat is None) != (lon is None):
                raise serializers.ValidationError({name: "Both latitude and longitude are required together."})
            if lat is not None and not (-90 <= lat <= 90):
                raise serializers.ValidationError({f"{name}_lat": "Latitude must be in [-90, 90]."})
            if lon is not None and not (-180 <= lon <= 180):
                raise serializers.ValidationError({f"{name}_lon": "Longitude must be in [-180, 180]."})
        return attrs


class FuelStopSerializer(serializers.Serializer):
    name = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    address = serializers.CharField()
    price_per_gallon = serializers.FloatField()
    gallons = serializers.FloatField()
    cost = serializers.FloatField()
    milepost = serializers.FloatField()
    lat = serializers.FloatField(allow_null=True)
    lon = serializers.FloatField(allow_null=True)
    geocode_source = serializers.CharField(allow_blank=True)
    geocode_accuracy_miles = serializers.FloatField(allow_null=True)


class FuelPlanSerializer(serializers.Serializer):
    stops = FuelStopSerializer(many=True)
    total_cost = serializers.FloatField()
    total_gallons = serializers.FloatField()
    total_miles = serializers.FloatField()
    feasible = serializers.BooleanField()
    remaining_tank_gallons = serializers.FloatField()
