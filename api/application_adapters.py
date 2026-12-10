"""Projections from application views to public REST models."""

from application.application_service_protocol import (
    DatasetProfileView,
)

from .schemas import DatasetProfile, EventLogFormat


def to_public_dataset_profile(
    profile: DatasetProfileView,
) -> DatasetProfile:
    return DatasetProfile(
        dataset_id=profile.identity.dataset_id,
        input_sha256=profile.identity.input_sha256,
        format=EventLogFormat(profile.source_format.value),
        profile_ref=profile.profile_ref,
        attributes=[
            f"{attribute.scope}:{attribute.name}"
            for attribute in profile.attributes
        ],
    )
