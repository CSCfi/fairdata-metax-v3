import logging
import math
from uuid import UUID

import requests
from altcha import Payload, create_challenge, verify_solution
from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from drf_yasg.utils import swagger_auto_schema
from rest_framework import exceptions, serializers
from rest_framework.decorators import action, throttle_scope
from rest_framework.generics import get_object_or_404
from rest_framework.views import APIView, Response
from rest_framework.viewsets import ViewSet

from apps.common.exceptions import ServiceUnavailableError
from apps.common.helpers import is_valid_uuid
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.permissions import DatasetAccessPolicy
from apps.download.models import Share
from apps.download.serializers import (
    AuthorizationBodySerializer,
    AuthorizationResponseSerializer,
)
from apps.download.sessions import DownloadSession, PowSession
from apps.download.throttling import PowSessionRateThrottle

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
            raise exceptions.PermissionDenied(
                "You do not have permission to download this dataset"
            )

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

        # Check challenge if it is provided or required
        challenge_data = data["challenge"]
        if settings.DOWNLOAD_POW_REQUIRE_CHALLENGE or challenge_data:
            try:
                pow_session = request.pow_session
            except Exception as exc:
                logger.error(f"Error getting pow session, is the middleware installed? {exc!s})")
                raise
            DownloadChallengeViewSet.verify_solution(challenge_data, pow_session=pow_session)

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
        download_session.add_to_response(response)
        return response


CHALLENGE_TIMEOUT = 5 * 60  # Challenge expiration time in seconds


class DownloadChallengeViewSet(ViewSet):
    throttle_classes = [PowSessionRateThrottle]

    @action(methods=["post"], detail=False, url_path="create")
    @throttle_scope("download_create_challenge")
    def create_challenge(self, request):
        if not settings.DOWNLOAD_ALTCHA_HMAC_SECRET:
            return Response("Challenges are not enabled", status=503)

        try:
            pow_session = request.pow_session
        except Exception as exc:
            logger.error(f"Error getting pow session, is the middleware installed? {exc!s})")
            raise

        session_age = (timezone.now() - pow_session.timestamp).total_seconds()
        min_age: int = settings.DOWNLOAD_POW_MIN_SESSION_AGE
        if session_age < min_age:
            return Response(
                "Session too new, try again later",
                status=403,
                headers={"Retry-After": math.ceil(min_age - session_age)},
            )

        challenge = create_challenge(
            algorithm="PBKDF2/SHA-256",
            cost=settings.DOWNLOAD_ALTCHA_CHALLENGE_COST,
            hmac_secret=settings.DOWNLOAD_ALTCHA_HMAC_SECRET,
            expires_at=timezone.now() + timezone.timedelta(seconds=CHALLENGE_TIMEOUT),
            data={"session": pow_session.id},
        )
        return Response(challenge.to_dict())

    @classmethod
    def verify_solution(cls, data: dict | None, pow_session: PowSession):
        if not settings.DOWNLOAD_ALTCHA_HMAC_SECRET:
            raise ServiceUnavailableError("Challenges are not enabled")

        if not data:
            raise exceptions.ParseError("Missing challenge payload")
        try:
            payload = Payload.from_dict(data)
        except Exception as err:
            logger.warning(f"Parsing challenge payload failed: {err}")
            raise exceptions.ParseError("Invalid challenge payload")

        try:
            result = verify_solution(
                payload=payload,
                hmac_secret=settings.DOWNLOAD_ALTCHA_HMAC_SECRET,
            )
        except Exception as err:
            logger.warning(f"Challenge verification failed: {err}")
            raise exceptions.PermissionDenied("Verifying challenge failed")

        nonce = payload.challenge.parameters.nonce
        if cache.get(f"challenge:{nonce}"):
            logger.warning("Challenge already used")
            raise exceptions.PermissionDenied("Challenge already used")

        session = payload.challenge.parameters.data.get("session")
        if session != pow_session.id:
            logger.warning("Challenge session mismatch")
            raise exceptions.PermissionDenied("Challenge session mismatch")

        if not result.verified:
            if result.expired:
                error = "Challenge has expired"
            elif result.invalid_signature:
                error = "Invalid signature"
            elif result.invalid_solution:
                error = "Invalid solution"
            else:
                error = "Verifying challenge failed"
            logger.warning(f"Challenge verification failed: {error}")
            raise exceptions.PermissionDenied(error)

        # Mark challenge as used. Timeout should be at least until the challenge expires.
        cache.set(f"challenge:{nonce}", 1, timeout=CHALLENGE_TIMEOUT)

    @action(methods=["post"], detail=False)
    def verify(self, request):
        try:
            pow_session = request.pow_session
        except Exception as exc:
            logger.error(f"Error getting pow session, is the middleware installed? {exc!s})")
            raise

        self.verify_solution(request.data, pow_session=pow_session)

        return Response("ok")
