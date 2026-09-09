from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from apps.common.serializers.fields import IntegerChoiceField
from apps.common.serializers.serializers import CommonModelSerializer, StrictSerializer
from apps.common.serializers.validators import AnyOf
from apps.core.models import Dataset, Preservation
from apps.core.models.preservation import ReadyForPAS
from apps.core.serializers.metadata_provider_serializer import UsernameField


class PreservationDatasetSerializer(CommonModelSerializer):
    preservation_state = IntegerChoiceField(
        source="preservation.state", choices=Preservation.PreservationState.choices, read_only=True
    )

    class Meta:
        model = Dataset
        fields = ("id", "persistent_identifier", "preservation_state", "removed")


class PreservationModelSerializer(CommonModelSerializer):
    """Model serializer for Preservation"""

    dataset_version = PreservationDatasetSerializer(
        source="dataset_version.dataset", read_only=True
    )
    dataset_origin_version = PreservationDatasetSerializer(
        source="dataset_origin_version.dataset", read_only=True
    )

    class Meta:
        model = Preservation
        fields = (
            "id",
            "contract",
            "preservation_identifier",
            "state",
            "state_modified",
            "status_label",
            "description",
            "reason_description",
            "dataset_version",
            "dataset_origin_version",
            "pas_package_created",
            "pas_process_running",
        )
        extra_kwargs = {
            "state_modified": {"read_only": True},
            "dataset_version": {"read_only": True},
            "dataset_origin_version": {"read_only": True},
        }

    def validate(self, attrs):
        preservation = None
        if self.instance:
            preservation = self.instance

        # If preservation state is other than NONE, dataset must have a
        # contract.
        if "state" in attrs or "contract" in attrs:
            state = Preservation.PreservationState.NONE  # Default
            if preservation:
                state = preservation.state  # Existing database value
            if "state" in attrs:
                state = attrs["state"]  # User-provided new value

            contract = None
            if preservation:
                contract = preservation.contract
            if "contract" in attrs:
                contract = attrs["contract"]

            if contract is None and state > -1:
                raise serializers.ValidationError(
                    {"contract": _(f"Dataset in preservation process must have a contract.")}
                )

        return super().validate(attrs)

    def create(self, validated_data):
        if (
            "state" in validated_data
            and validated_data["state"] != Preservation.PreservationState.NONE
        ):
            validated_data["state_modified"] = timezone.now()
        return super().create(validated_data)

    def update(self, instance, validated_data):
        # State or status label changed
        state_modified = (
            ("state" in validated_data and validated_data["state"] != instance.state)
            or
            (
                "status_label" in validated_data
                and validated_data["status_label"] != instance.status_label
            )
        )

        if state_modified:
            validated_data["state_modified"] = timezone.now()
        return super().update(instance, validated_data)


class ReadyForPASModelSerializer(CommonModelSerializer):
    """Model serializer for Preservation"""

    approver = UsernameField(read_only=True)

    class Meta:
        model = ReadyForPAS
        fields = ("draft_for_pas", "approved", "approver")
        extra_kwargs = {
            "approved": {"read_only": True},
            "draft_for_pas": {"read_only": True},
        }


class SetReadyForPASBodySerializer(StrictSerializer):
    draft_for_pas = serializers.BooleanField(required=False)
    approve = serializers.BooleanField(required=False)

    class Meta:
        validators = [AnyOf(["draft_for_pas", "approve"])]
