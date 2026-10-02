import logging
from uuid import UUID

from django.http import Http404
import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from drf_yasg.utils import swagger_auto_schema
from rest_framework import exceptions, serializers
from rest_framework.generics import get_object_or_404
from rest_framework.views import APIView, PermissionDenied, Response

from apps.common.exceptions import ServiceUnavailableError
from apps.common.helpers import is_valid_uuid
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.permissions import DatasetAccessPolicy
from apps.download.models import Share
from apps.download.serializers import (
    AuthorizationBodySerializer,
    AuthorizationResponseSerializer,
)
from apps.download.session import DownloadSession

logger = logging.getLogger(__name__)


def check_download_enabled(request):
    if not settings.DOWNLOAD_ENABLED:
        raise exceptions.MethodNotAllowed(method=request.method, detail="Download is not enabled")


class DownloadStatusView(APIView):
    """Download status."""

    def get(self, request):
        """Return status of the download service."""
        check_download_enabled(request)
        host = settings.DOWNLOAD_HOST
        url = f"{host}/api/status"
        resp = requests.get(url)
        if resp.status_code != 200:
            raise ServiceUnavailableError()

        return Response(resp.json())


class DatasetDownloadAPIView(APIView):
    """API view base class with download permission check for dataset."""

    @property
    def access_policy(self) -> DatasetAccessPolicy:
        return DatasetAccessPolicy()

    def check_dataset_permissions(self, dataset_id: UUID | str) -> Dataset:
        if not is_valid_uuid(dataset_id):
            raise Http404
        queryset = self.access_policy.scope_queryset(
            self.request, Dataset.objects.filter(id=dataset_id)
        )
        dataset = get_object_or_404(queryset)

        if dataset.state != "published":
            raise serializers.ValidationError("Download is not supported for draft datasets")

        if not self.access_policy.query_object_permission(
            user=self.request.user, object=dataset, action="<op:download>"
        ):
            raise PermissionDenied("You do not have permission to download this dataset")

        return dataset


class DownloadAvailableView(DatasetDownloadAPIView):
    """Download status."""

    def get_message(self, resp: requests.Response) -> str:
        try:
            return resp.json()
        except (requests.JSONDecodeError, TypeError, KeyError):
            return resp.text

    def get(self, request, *args, **kwargs):
        """Return status of the download service."""
        check_download_enabled(request)
        dataset_pk = kwargs["dataset_pk"]
        self.check_dataset_permissions(dataset_pk)
        host = settings.DOWNLOAD_HOST
        url = f"{host}/api/available/{dataset_pk}"
        resp = requests.get(url)

        if resp.status_code not in [200, 404]:
            raise ServiceUnavailableError()

        return Response(self.get_message(resp), status=resp.status_code)


class DownloadAuthorizeView(DatasetDownloadAPIView):
    """Download authorization."""

    def check_scope(self, dataset: Dataset, scope: str) -> None:
        """Validate that scope matches a file in the dataset."""
        fileset = getattr(dataset, "file_set", None)
        if not fileset:
            raise serializers.ValidationError("Dataset has no files")

        # Metax file paths start "/". Directory paths also end with "/".
        if scope:
            path = f"/{scope}"
            if fileset.files.filter(directory_path__startswith=f"{path}/").exists():
                return  # Scope is a directory

            directory_path, filename = path.rsplit("/", 1)
            directory_path += "/"
            if fileset.files.filter(directory_path=directory_path, filename=filename).exists():
                return  # Scope is a file
        elif fileset.files.exists():
            return  # No scope, return all

        raise serializers.ValidationError("No files matching scope found")

    @swagger_auto_schema(
        request_body=AuthorizationBodySerializer,
        responses={200: AuthorizationResponseSerializer()},
    )
    def post(self, request):
        """Authorize a download share and return share details."""
        check_download_enabled(request)
        serializer = AuthorizationBodySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict = serializer.data

        dataset = self.check_dataset_permissions(data["dataset_id"])
        self.check_scope(dataset, data["scope"])
        if request.user.is_authenticated:
            user = request.user
        else:
            user = None

        # Prune expired shares
        now = timezone.now()
        Share.objects.filter(expires__lte=now).delete()

        # Create authorization payload
        payload = {
            "dataset_id": data["dataset_id"],
            "scope": data["scope"] or None,
        }

        # Get freshest existing share that either
        # - is anonymous and matches current download session
        # - matches authenticated user
        share: Share | None = None
        download_session, session_created = DownloadSession.get_or_create_for_request(request)

        share_filter = Q()
        if not session_created:
            share_filter |= Q(anonymous_download_session=download_session.id)
        if user:
            share_filter |= Q(user=user)
        if share_filter:
            share = (
                Share.objects.order_by("-expires")
                .filter(share_filter, dataset=dataset, revoked=None)
                .first()
            )
            if share:
                # Reuse existing temporary share. If share details are wrong,
                # the Download Service generates a new share.
                payload["access_id"] = share.access_id
                payload["access_token"] = share.access_token

        try:
            # Request authorization
            url = f"{settings.DOWNLOAD_HOST}/api/authorize"
            resp = requests.post(
                url, json=payload, headers={"Authorization": f"Bearer {settings.DOWNLOAD_SECRET}"}
            )
            resp.raise_for_status()
            resp_serializer = AuthorizationResponseSerializer(data=resp.json())
            resp_serializer.is_valid(raise_exception=True)
        except (requests.HTTPError, serializers.ValidationError) as err:
            logger.exception(f"Exception requesting download authorization: {err}")
            raise ServiceUnavailableError()

        # Save share details so we can reuse the token and revoke shares when needed
        resp_data = resp_serializer.validated_data
        if not share or resp_data["access_id"] != share.access_id:
            share = Share.objects.create(
                access_id=resp_data["access_id"],
                dataset=dataset,
                access_token=resp_data["access_token"],
                user=user,
                anonymous_download_session="" if user else download_session.id,
                expires=resp_data["expires"],
                revoked=None,
            )

        response = Response(resp_serializer.validated_data)
        if session_created:
            download_session.add_to_response(response)
        return response
