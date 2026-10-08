"""DataCite geoLocations -> Metax Spatial conversion."""


class GeoLocationMixin:
    def _convert_geo_locations(self, geo_locations: list) -> list:
        """Convert DataCite geoLocations into Metax Spatial entries.

        Populates both `custom_wkt` (plain WKT strings) and `geolocations`
        (a GeoJSON FeatureCollection, as expected by SpatialModelSerializer)
        so the geometry is available in both formats Metax spatial supports.

        Note on 3D: Metax's spatial model does support 3D geometry
        (Spatial.altitude_in_meters, and Z-coordinates in custom_wkt/
        geolocations geometry), but DataCite's geoLocationPoint/
        geoLocationBox/geoLocationPolygon schema only carries longitude and
        latitude - there is no elevation field. So geometries built here are
        always 2D; altitude_in_meters is intentionally left unset since
        DataCite never supplies it.
        """
        spatial = []
        for geo in geo_locations:
            entry: dict = {}

            place = geo.get("geoLocationPlace")
            if place:
                entry["geographic_name"] = place

            wkt = []
            features = []

            point = geo.get("geoLocationPoint")
            if point:
                lat, lon = point.get("pointLatitude"), point.get("pointLongitude")
                if lat is not None and lon is not None:
                    wkt.append(f"POINT({lon} {lat})")
                    features.append({
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    })

            box = geo.get("geoLocationBox")
            if box:
                w, e = box.get("westBoundLongitude"), box.get("eastBoundLongitude")
                s, n = box.get("southBoundLatitude"), box.get("northBoundLatitude")
                if all(v is not None for v in (w, e, s, n)):
                    wkt.append(f"POLYGON(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))")
                    features.append({
                        "type": "Feature",
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]],
                        },
                    })

            polygon = geo.get("geoLocationPolygon", [])
            if polygon:
                points = [p["polygonPoint"] for p in polygon if "polygonPoint" in p]
                coords = " ".join(
                    f"{p['pointLongitude']} {p['pointLatitude']}" for p in points
                )
                if coords:
                    wkt.append(f"POLYGON(({coords}))")
                if points:
                    ring = [[p["pointLongitude"], p["pointLatitude"]] for p in points]
                    if ring[0] != ring[-1]:
                        ring.append(ring[0])  # GeoJSON polygons must be closed rings
                    features.append({
                        "type": "Feature",
                        "geometry": {"type": "Polygon", "coordinates": [ring]},
                    })

            if wkt:
                entry["custom_wkt"] = wkt
            if features:
                entry["geolocations"] = {"type": "FeatureCollection", "features": features}

            if entry:
                spatial.append(entry)
        return spatial
