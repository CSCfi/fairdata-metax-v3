import copy
import csv
from functools import cache
import io
import logging
import pickle
import re
import sys
import traceback
import uuid
import warnings
from collections.abc import Hashable
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone as tz
from textwrap import dedent
from typing import ContextManager, Dict, Generator, Iterable, List, Optional, TypeVar
from urllib.parse import SplitResult, parse_qsl, quote, urlencode, urlsplit, urlunsplit
from django.contrib.gis.geos import GEOSGeometry
from django.contrib.gis.geos.error import GEOSException
from django.contrib.gis.geos.prototypes.io import wkb_w

import fastuuid
import shapely
from cachalot.api import cachalot_disabled
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import GEOSGeometry
from django.db import connection, models
from django.utils.dateparse import parse_date, parse_datetime
from django_filters import NumberFilter
from drf_yasg import openapi
from rest_framework import serializers
from rest_framework.fields import empty

logger = logging.getLogger(__name__)

user_details = {
    "username": settings.METAX_SUPERUSER["username"],
    "email": settings.METAX_SUPERUSER["email"],
    "is_superuser": True,
}


def get_technical_metax_user():
    """Get (or create) technical metax user."""
    obj, created = get_user_model().objects.get_or_create(
        username=user_details["username"], defaults=user_details
    )
    if created is True:
        obj.set_password(settings.METAX_SUPERUSER["password"])
        obj.save()
    return obj.id


def parse_date_or_datetime(value):
    try:
        # Depending on error, parse_datetime may return None or raise TypeError
        if dt := parse_datetime(value):
            return dt.astimezone(tz.utc)
    except TypeError:
        pass

    try:
        return parse_date(value)
    except TypeError:
        pass
    return None


def parse_iso_dates_in_nested_dict(d: Dict) -> Dict:
    """Recursive function to parse ISO dates to datetime objects in nested dictionaries.

    Args:
        d (Dict): Dictionary to parse

    Returns:
        Dict: Parsed dictionary.

    Note: The dictionary values are updated in-place."""
    for key, value in d.items():
        # If there is nested dictionary, recurse
        if isinstance(value, dict):
            parse_iso_dates_in_nested_dict(value)

        # If there is array in the dictionary, check if it contains dictionary. If not then try to parse the value.
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, dict):
                    parse_iso_dates_in_nested_dict(item)
                else:
                    if date := parse_date_or_datetime(item):
                        value[i] = date
        # If the value is not a dictionary, try to parse it to date
        else:
            if date := parse_date_or_datetime(value):
                d[key] = date
    return d


def process_nested(value, pre_handler=None, post_handler=None, path=""):
    """Generic nested dict and list processing.

    For each nested value:
    - Pass value through pre_handler callback
    - In case of dict or list, copy it and process contained values
    - Pass value through post_handler callback
    """
    if pre_handler:
        value = pre_handler(value, path)
    if isinstance(value, dict):
        value = {
            k: process_nested(v, pre_handler, post_handler, path=path + f".{k}")
            for k, v in value.items()
        }
    elif isinstance(value, list):
        value = [
            process_nested(v, pre_handler, post_handler, path=path + f"[{i}]")
            for i, v in enumerate(value)
        ]
    if post_handler:
        value = post_handler(value, path)
    return value


def get_attr_or_item(obj, key, default=empty):
    """Return value for attribute. If not found, get item with key.

    Raises an error if no value is not found and no default is set.
    """
    if hasattr(obj, key):
        return getattr(obj, key)
    try:
        return obj[key]
    except (KeyError, IndexError, TypeError):
        if default is empty:
            raise
    return default


@contextmanager
def cachalot_toggle(enabled=True, all_queries: bool = False):
    """Context manager that allows disabling cachalot.

    Useful for heavy one-off queries that may be too large for memcached.

    Usage:
        with cachalot_toggle(enabled=False):
            do_stuff() # run code without caching
    """
    if enabled:
        yield
    else:
        with cachalot_disabled(all_queries=all_queries):
            yield


def get_filter_openapi_parameters(filterset_class):
    """
    Extract OpenAPI (swagger) parameters for filter query parameters.

    Useful in special cases where automatic swagger generation
    is unable to produce query parameters for a view. Most of
    the time (i.e. for 'list' method of a ViewSet that has 'filterset_class')
    the parameters are produced automatically by DjangoFilterBackend.

    Usage example:
    ```
    @swagger_auto_schema(
        manual_parameters=get_filter_openapi_parameters(SomeFilterSet),
    )
    def view_function_to_decorate():
        ...
    ```
    """

    params = []
    for name, field in filterset_class.base_filters.items():
        extra = field.extra or {}
        choices = [c[0] for c in extra.get("choices", [])] or None
        typ = openapi.TYPE_STRING
        if isinstance(field, NumberFilter):
            typ = openapi.TYPE_NUMBER

        description = str(extra.get("help_text", "")) or field.label
        param = openapi.Parameter(
            name=name,
            required=field.extra["required"],
            in_="query",
            description=description,
            type=typ,
            enum=choices,
        )
        params.append(param)
    return params


def prepare_for_copy(obj: models.Model, create_new_id=True) -> models.Model:
    obj = copy.deepcopy(obj)
    new_id = None
    if create_new_id:
        new_id = obj._meta.get_field("id").get_default()
    obj.id = new_id
    obj.pk = new_id

    obj._state.adding = True
    # Clear prefetch cache to avoid false reverse and m2m relations
    if cache := getattr(obj, "_prefetched_objects_cache", None):
        cache.clear()
    return obj


def ensure_instance_id(instance):
    if not instance.id:
        instance.save()


def date_to_datetime(date):
    """Convert UTC date to datetime."""
    return datetime(year=date.year, month=date.month, day=date.day, tzinfo=tz.utc)


def datetime_to_date(dt):
    """Convert datetime to UTC date."""
    if dt is None:
        return None
    return dt.astimezone(tz.utc).date()


def changed_fields(a: dict, b: dict) -> list:
    all_keys = set(a) | set(b)
    return sorted(key for key in all_keys if a.get(key, empty) != b.get(key, empty))


def uuid7() -> uuid.UUID:
    """Create UUIDv7 identifier using fastuuid.

    The resulting UUID is converted to uuid.UUID to keep it
    compatible with standard Python UUID objects.

    This function will no longer be needed with Python 14.
    """
    if sys.version_info >= (3, 14):
        warnings.warn(
            "Python 3.14 has uuid7 in the standard uuid library. Use it instead of fastuuid.",
            DeprecationWarning,
        )

    return uuid.UUID(bytes=fastuuid.uuid7().bytes)


def is_valid_uuid(val):
    if isinstance(val, uuid.UUID):
        return True
    try:
        uuid.UUID(str(val))
        return True
    except ValueError:
        return False


def is_valid_float_str(val):
    try:
        float(val)
        return True
    except ValueError:
        return False


def is_valid_url(val):
    try:
        serializers.URLField().run_validation(val)
    except serializers.ValidationError:
        return False
    return True


def is_valid_email(val):
    try:
        serializers.EmailField().run_validation(val)
    except serializers.ValidationError:
        return False
    return True


# Special characters that don't require percent encoding
# See https://datatracker.ietf.org/doc/html/rfc3986#section-3.3
safe_pchar = r"!$&'()*+,;=:@"
safe_fragment = safe_pchar + r"/?"


def quote_url(url: str) -> str:
    """Percent-encode url. Assumes any '%' characters in the url are already correct.

    Note: Empty URL components (e.g. '#' in 'https://example.com#')
    are removed from the resulting URL due to how urllib works.
    See https://github.com/python/cpython/issues/67041
    """
    parts = urlsplit(url)
    quoted_parts = SplitResult(
        scheme=parts.scheme,
        netloc=parts.netloc,
        path=quote(parts.path, safe=safe_pchar + "/%"),
        query=urlencode(parse_qsl(parts.query), safe=safe_fragment + "%"),
        fragment=quote(parts.fragment, safe=safe_fragment + "%"),
    )
    return urlunsplit(quoted_parts)


def deduplicate_list(lst: list):
    """Deduplicate list of hashable items."""
    added = {}
    return [added.setdefault(item, item) for item in lst if item not in added]


def has_values(obj: dict, exclude=None):
    if exclude is None:
        exclude = set()
    return any({1 for key, value in obj.items() if key not in exclude})


def format_multiline(string: str, *args, **kwargs) -> str:
    """Multiline string cleanup and formatting helper.

    Does the following:
    - Remove leading and trailing newlines
    - Remove all whitespace after "\\" (so it can be used for line continuation)
    - Remove common indentation
    - If arguments are provided, format the string with `.format` using the provided  arguments.
    """
    string = string.strip("\n")
    string = re.sub(r"\\\s+", "", string)
    string = dedent(string)
    if args or kwargs:
        return string.format(*args, **kwargs)
    return string


def single_translation(value: dict, preferred_lang=None) -> Optional[str]:
    """Return single translation value for multilanguage dict."""
    if not value:
        return value

    order = ["en", "fi", "sv", "und"]
    if preferred_lang:
        order = [preferred_lang, *order]
    for lang in order:
        if translation := value.get(lang):
            return translation

    # Return first value
    return next(iter(value.values()), None)


def omit_none(value: dict, recurse=False) -> dict:
    """Return copy of dict with None values removed."""
    if not recurse:
        return {key: val for key, val in value.items() if val is not None}

    def _recurse(_value):
        if isinstance(_value, dict):
            return {
                key: _val for key, val in _value.items() if (_val := _recurse(val)) is not None
            }
        elif isinstance(_value, list):
            return [_val for val in _value if (_val := _recurse(val)) is not None]
        return _value

    return _recurse(value)


def is_empty_string(value: str) -> str:
    return type(value) is str and value.strip() == ""


def omit_empty(value: dict, recurse=False) -> dict:
    """Return copy of dict with None values and empty lists, empty strings and empty dicts removed."""
    if not recurse:
        return {
            key: val
            for key, val in value.items()
            if val not in [None, "", {}, []] and not is_empty_string(val)
        }

    def _recurse(_value):
        if isinstance(_value, list):
            return [
                _val
                for val in _value
                if (_val := _recurse(val)) not in [None, "", {}, []] and not is_empty_string(_val)
            ]

        if isinstance(_value, dict):
            return {
                key: _val
                for key, val in _value.items()
                if (_val := _recurse(val)) not in [None, "", {}, []] and not is_empty_string(_val)
            }
        return _value

    return _recurse(value)


def ensure_list(lst) -> list:
    """Convert None into empty list, raise validation error on other non-list values."""
    if lst is None:
        return []
    if not isinstance(lst, list):
        raise serializers.ValidationError(f"Value is not a list: {lst}")
    return lst


def ensure_dict(dct) -> dict:
    """Raise validation error on non-dict values values."""
    if not isinstance(dct, dict):
        raise serializers.ValidationError(f"Value is not a dict: {dct}")
    return dct


class InvalidCoordinates(ValueError):
    """Invalid latitude or longitude."""


def validate_coordinates(coords: list[list]):
    for coord in coords:
        long = coord[0]
        lat = coord[1]
        if not (-180 <= long <= 180 and -90 <= lat <= 90):
            raise InvalidCoordinates(
                "Longitudes should be in range [-180, 180], latitudes in range [-90, 90]."
            )


def get_geometry_bounds(geometry: GEOSGeometry | shapely.lib.Geometry) -> list[list]:
    """Return coordinates of bounds for a geometry."""
    # GEOSGeometry and shapely Geometry use different name for bounds
    if isinstance(geometry, GEOSGeometry):
        bounds = geometry.extent
    else:
        bounds = geometry.bounds
    return [[bounds[0], bounds[1]], [bounds[2], bounds[3]]]


def geometry_has_m(geometry: GEOSGeometry | shapely.lib.Geometry) -> bool:
    """Does geometry have M coordinates?"""
    has_m = False
    if isinstance(geometry, GEOSGeometry):
        try:
            has_m = geometry.hasm
        except GEOSException:
            pass  # GEOSGeometry.hasm requires GEOS >= 3.12
    elif isinstance(geometry, shapely.lib.Geometry):
        has_m = geometry.has_m  # The GEOS version bundled with shapely supports M
    return has_m


def validate_geometry_coordinates(geometry: GEOSGeometry | shapely.lib.Geometry):
    bounds = get_geometry_bounds(geometry)
    validate_coordinates(bounds)

    # For now we don't support M coordinates
    if geometry_has_m(geometry):
        raise InvalidCoordinates("M coordinate values are not supported")


def split_geometry_long_edges(geometry: GEOSGeometry | shapely.lib.Geometry):
    """Ensure there are no >= 180 degree edges by splitting them.
    Does not take spherical coordinates into account.
    Fixes PostGIS error caused by edges going from 90°S to 90°N.
    """
    # Check bounds first to see if segmentize may be needed
    threshold = 179.9
    bounds = get_geometry_bounds(geometry)
    if shapely.LineString(bounds).length <= threshold:
        return geometry

    if isinstance(geometry, GEOSGeometry):
        shapely_geom = shapely.from_wkt(geometry.wkt)
        shapely_geom = shapely.segmentize(shapely_geom, max_segment_length=threshold)
        return GEOSGeometry(shapely_geom.wkt)
    return shapely.segmentize(geometry, max_segment_length=threshold)


def normalize_wkt(wkt: str, validate_coords=False, split_long_edges=False) -> str:
    geometry = shapely.wkt.loads(wkt)
    if validate_coords:
        validate_geometry_coordinates(geometry)
    if split_long_edges:
        geometry = split_geometry_long_edges(geometry)
    return geometry.wkt


def remove_wkt_point_duplicates(point: str, wkt_list: list) -> list:
    """Remove points from `wkt_list` that are equal or very similar to `point`.

    Keeps invalid wkt data intact.
    """
    output = []
    p1 = shapely.wkt.loads(point)
    for p2_wkt in wkt_list:
        try:
            p2 = shapely.wkt.loads(p2_wkt)
            if p2.geom_type == "Point" and p1.distance(p2) < 0.0001:
                continue
        except shapely.errors.GEOSException:
            pass
        output.append(p2_wkt)
    return output


def make_2d(geometry: GEOSGeometry):
    """Recreate geometry as 2d, dropping any additional dimensions."""
    return GEOSGeometry(wkb_w(dim=2).write(geometry))


def is_field_value_provided(model, field_name: str, args: list, kwargs: dict):
    """Determine if Model.__init__ arguments have a value for field_name.

    Useful when we require a default value that is different from the field default.
    """
    # Is value provided in kwargs?
    if field_name in kwargs:
        return True

    # Is value provided in args?
    index = None
    for index, field in enumerate(f for f in model._meta.get_fields() if f.concrete):
        if field.attname == field_name:
            return len(args) > index

    # Field does not exist in model
    raise ValueError(f"Concrete model field not found: {model.__name__}.{field_name}")


def datetime_to_header(dt: datetime):
    """Convert datetime into format used by e.g. If-Modified-Since HTTP header."""
    return dt.astimezone(tz.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")


def merge_sets(sets: List[Iterable[Hashable]]) -> List[set]:
    """Merge all sets that contain at least one common element."""
    supersets = []
    superset_by_value = {}
    for current_set in sets:
        # Find if a value in set is already in a superset
        superset = None
        for value in current_set:
            if existing_superset := superset_by_value.get(value):
                if superset is None:
                    superset = existing_superset
                elif existing_superset is not superset:
                    # Set has values from multiple supersets,
                    # move all values from other supersets to current
                    superset.update(existing_superset)
                    for other_value in existing_superset:
                        superset_by_value[other_value] = superset
                    existing_superset.clear()

        # No superset found, create new
        if not superset:
            superset = set()
            supersets.append(superset)

        superset.update(current_set)
        for value in current_set:
            superset_by_value[value] = superset

    # Return non-empty sets
    return [s for s in supersets if len(s) > 0]


def pickle_deepcopy(value):
    """Deep copy value using pickle. Faster than copy.deepcopy()."""
    return pickle.loads(pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL))


doi_re = re.compile(r"(https://doi.org/|http://doi.org/|doi:)?(?P<identifier>10\..*)")
urn_re = re.compile(r"(https://urn.fi/urn:|http://urn.fi/urn:|urn:)(?P<identifier>.*)")


def normalize_doi(identifier: str) -> str | None:
    """If identifier looks like it could be a DOI, return it in "doi:..." format."""
    if match := doi_re.match(identifier):
        return f"doi:{match.group('identifier')}"
    return None


def normalize_urn(identifier: str) -> str | None:
    """If identifier looks like it could be an URN, return it in "urn:..." format."""
    if match := urn_re.match(identifier):
        return f"urn:{match.group('identifier')}"
    return None


def get_identifier_variations(identifier: str) -> list[str] | None:
    """List alternative ways to express the same identifier."""
    if urn := normalize_urn(identifier):
        return [
            urn,
            f"http://urn.fi/{urn}",
            f"https://urn.fi/{urn}",
        ]
    if doi := normalize_doi(identifier):
        suffix = doi[4:]
        return [
            f"doi:{suffix}",
            f"http://doi.org/{suffix}",
            f"https://doi.org/{suffix}",
        ]
    return [identifier]


def format_exception(exception: BaseException) -> str:
    """Format exception as a string."""
    return "".join(traceback.format_exception(exception))


@contextmanager
def context_managers(managers: Iterable[Optional[ContextManager]]) -> Generator[list, None, None]:
    """
    A context manager that enters multiple context managers provided in an iterable.

    Args:
        managers: An iterable of context manager instances to be entered.
                  Use None to omit a manager without altering the yielded list order.

    Yields:
        List of values returned from entering each manager. None values in the input list
        result in None values in the yielded list.

    Example:
        Nested managers like this:
        ```
        with open('file1.txt') as file1:
            with open('file2.txt') as file2:
                with open('file3.txt') as file3:
                    # do stuff
        ```
        can be replaced with
        ```
        managers = [open(file) for file in ['file1.txt', 'file2.txt', 'file3.txt']]
        with context_managers(managers) as (file1, file2, file3):
            # do stuff
        ```
    """
    with ExitStack() as stack:
        yield [stack.enter_context(manager) if manager else None for manager in managers]


def flatten_dict(data, parent_key="", exclude=set()):
    """Flatten nested dict into dot notation."""
    items = {}
    if isinstance(data, dict):
        for key, value in data.items():
            if key in exclude:
                continue
            new_key = f"{parent_key}.{key}" if parent_key else key
            items.update(flatten_dict(value, new_key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            new_key = f"{parent_key}.{index}"
            items.update(flatten_dict(value, new_key))
    else:
        items[parent_key] = data
    return items


def get_sql(queryset: models.QuerySet) -> str:
    """Get SQL for queryset with parameters filled in.

    Like str(queryset.query) but has parameters quoted
    correctly etc. so the output is valid SQL.
    """
    sql, params = queryset.query.sql_with_params()
    cursor = connection.cursor()
    return cursor.mogrify(sql, params)


def parse_csv_string(string: str) -> list:
    """Convert comma-separated string to list."""
    reader = csv.reader([string], delimiter=",", quotechar='"', escapechar="\\")
    return next(reader)


def to_csv_string(lst: list) -> str:
    """Convert list to comma-separated string."""
    output = io.StringIO()
    writer = csv.writer(output, delimiter=",", quotechar='"', escapechar="\\")
    writer.writerow(lst)
    return output.getvalue().strip("\r\n")  # remove trailing newline


def is_forward_relation(field: models.Field) -> bool:
    """Return True if field is a relation defined explicitly in the model."""
    return field.is_relation and (
        field.concrete or (field.many_to_many and not field.auto_created)
    )


def is_reverse_relation(field: models.Field) -> bool:
    """Return True if field is a relation defined in another model."""
    return field.is_relation and not (
        field.concrete or (field.many_to_many and not field.auto_created)
    )


@cache
def concrete_subclasses[M: models.Model](model: type[M]) -> set[type[M]]:
    """Return all non-abstract subclasses of `model`, recursively."""
    result = set()

    for subclass in model.__subclasses__():
        if not subclass._meta.abstract:
            result.add(subclass)

        result.update(concrete_subclasses(subclass))

    return result
