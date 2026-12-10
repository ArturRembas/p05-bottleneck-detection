"""Experimental M2 dataset registration adapter tests."""

import hashlib

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.dependencies import (
    get_analysis_service,
    get_trusted_context,
)

from application.application_service_protocol import (
    ActorContext,
    ApplicationError,
    ApplicationErrorCode,
    DatasetIdentity,
    DatasetProfileView,
    ProfileAttribute,
)

from core.models.common import SourceFormat


URL = "/api/v1/datasets/upload"

CSV_BYTES = (
    b"case_id,activity,timestamp\n"
    b"P001,Cutting,2026-10-01T08:00:00Z\n"
)

ACTOR = ActorContext(
    actor_ref="test-reviewer",
    actor_kind="human",
    authentication_ref="test-authentication",
    request_id="test-request-001",
)


class DatasetServiceStub:

    def __init__(self):
        self.calls = []
        self.error = None

    def register_dataset(self, command, *, context):
        self.calls.append((command, context))

        if self.error is not None:
            raise self.error

        return DatasetProfileView(
            identity=DatasetIdentity(
                dataset_id="test-dataset-001",
                input_sha256=hashlib.sha256(
                    command.source_bytes
                ).hexdigest(),
            ),
            source_format=command.source_format,
            profile_ref="test-profile-001",
            profiling_config_ref="test-config-001",
            attributes=(
                ProfileAttribute(
                    scope="csv_column",
                    name="case_id",
                ),
                ProfileAttribute(
                    scope="csv_column",
                    name="activity",
                ),
                ProfileAttribute(
                    scope="csv_column",
                    name="timestamp",
                ),
            ),
        )


@pytest.fixture
def configured_service():
    service = DatasetServiceStub()

    app.dependency_overrides[get_analysis_service] = (
        lambda: service
    )
    app.dependency_overrides[get_trusted_context] = (
        lambda: ACTOR
    )

    try:
        with TestClient(app) as client:
            yield client, service
    finally:
        app.dependency_overrides.pop(
            get_analysis_service, None
        )
        app.dependency_overrides.pop(
            get_trusted_context, None
        )


def test_valid_upload(configured_service):
    client, service = configured_service

    response = client.post(
        URL,
        files={"file": ("sample.csv", CSV_BYTES)},
    )

    assert response.status_code == 200
    payload = response.json()

    assert payload["dataset_id"] == "test-dataset-001"
    assert payload["format"] == "csv"
    assert payload["profile_ref"] == "test-profile-001"
    assert payload["input_sha256"] == hashlib.sha256(
        CSV_BYTES
    ).hexdigest()

    assert payload["attributes"] == [
        "csv_column:case_id",
        "csv_column:activity",
        "csv_column:timestamp",
    ]

    assert len(service.calls) == 1

    command, context = service.calls[0]

    assert command.source_bytes == CSV_BYTES
    assert command.source_format == SourceFormat("csv")
    assert context is ACTOR


def test_empty_upload(configured_service):
    client, service = configured_service

    response = client.post(
        URL,
        files={"file": ("empty.csv", b"")},
    )

    assert response.status_code == 422
    assert service.calls == []


def test_unsupported_format(configured_service):
    client, service = configured_service

    response = client.post(
        URL,
        files={"file": ("sample.txt", CSV_BYTES)},
    )

    assert response.status_code == 415
    assert service.calls == []


def test_upload_limit(configured_service, monkeypatch):
    client, service = configured_service

    monkeypatch.setattr("api.main.MAX_UPLOAD_BYTES", 8)

    response = client.post(
        URL,
        files={"file": ("sample.csv", CSV_BYTES)},
    )

    assert response.status_code == 413
    assert service.calls == []


def test_missing_trusted_context(configured_service):
    client, service = configured_service

    app.dependency_overrides[get_trusted_context] = (
        lambda: None
    )

    response = client.post(
        URL,
        files={"file": ("sample.csv", CSV_BYTES)},
    )

    assert response.status_code == 401
    assert service.calls == []


def test_profile_error(configured_service):
    client, service = configured_service

    service.error = ApplicationError(
        ApplicationErrorCode.SOURCE_PROFILE_INVALID,
        "Invalid source profile.",
    )

    response = client.post(
        URL,
        files={"file": ("sample.csv", CSV_BYTES)},
    )

    assert response.status_code == 422
    assert response.json()["code"] == (
        "SOURCE_PROFILE_INVALID"
    )


def test_authorization_denied(configured_service):
    client, service = configured_service

    service.error = ApplicationError(
        ApplicationErrorCode.AUTHORIZATION_DENIED,
        "Operation not permitted.",
    )

    response = client.post(
        URL,
        files={"file": ("sample.csv", CSV_BYTES)},
    )

    assert response.status_code == 403


def test_unconfigured_service():
    with TestClient(app) as client:
        response = client.post(
            URL,
            files={"file": ("sample.csv", CSV_BYTES)},
        )

    assert response.status_code == 501
    assert response.json()["code"] == (
        "DATASET_SERVICE_NOT_IMPLEMENTED"
    )
