import logging
from uuid import UUID

import requests
from django.conf import settings
from drf_yasg.utils import swagger_auto_schema
from rest_framework import exceptions, serializers
from rest_framework.generics import get_object_or_404
from rest_framework.views import APIView, PermissionDenied, Response

from apps.common.exceptions import ServiceUnavailableError
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.permissions import DatasetAccessPolicy
from apps.download.models import Share
from apps.download.serializers import AuthorizationBodySerializer, AuthorizationResponseSerializer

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


class DownloadAuthorizeView(APIView):
    """Download authorization."""

    @property
    def access_policy(self) -> DatasetAccessPolicy:
        return DatasetAccessPolicy()

    def check_dataset_permissions(self, dataset_id: UUID) -> Dataset:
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

    def check_scope(self, dataset: Dataset, scope: str) -> None:
        """Validate that scope matches a file in the dataset."""
        fileset = getattr(dataset, "file_set", None)
        if not fileset:
            raise serializers.ValidationError("Dataset has no files")

        # Metax file paths start "/". Directory paths also end with "/".
        path = f"/{scope}"
        if fileset.files.filter(directory_path=f"{path}/").exists():
            return  # Scope is a directory

        directory_path, filename = path.rsplit("/", 1)
        directory_path += "/"
        if fileset.files.filter(directory_path=directory_path, filename=filename).exists():
            return  # Scope is a file

        raise serializers.ValidationError("No files matching scope found")

    @swagger_auto_schema(
        request_body=AuthorizationBodySerializer,
        responses={200: AuthorizationResponseSerializer()},
    )
    def post(self, request):
        """Authorize a download share and return share details."""
        check_download_enabled(request)
        # TODO: Support calling with existing token
        serializer = AuthorizationBodySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict = serializer.data

        dataset = self.check_dataset_permissions(data["dataset_id"])

        host = settings.DOWNLOAD_HOST
        url = f"{host}/api/authorize"
        payload = {
            "dataset_id": data["dataset_id"],
        }
        if scope := data.get("scope"):
            self.check_scope(dataset, scope)
            payload["scope"] = scope

        try:
            resp = requests.post(
                url, json=payload, headers={"Authorization": f"Bearer {settings.DOWNLOAD_SECRET}"}
            )
            resp.raise_for_status()
            resp_serializer = AuthorizationResponseSerializer(data=resp.json())
            resp_serializer.is_valid(raise_exception=True)
        except (requests.HTTPError, serializers.ValidationError) as err:
            logger.exception(f"Exception requesting download authorization: {err}")
            raise ServiceUnavailableError()

        # Save minimal share details so we can revoke shares when needed
        if request.user.is_authenticated:
            user = request.user
        else:
            user = None
        Share.objects.create(
            access_id=resp_serializer.validated_data["access_id"],
            expires=resp_serializer.validated_data["expires"],
            dataset=dataset,
            user=user,
            revoked=None,
        )

        return Response(resp_serializer.validated_data)
