"""Application boundary checks; no authentication or actual service invocation."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

from application.application_service_protocol import (
    ActorContext, AnalysisRef, ApplicationError, ApplicationErrorCode as Code,
    AuthorizeIngestionCommand, CreateAnalysisCommand, DatasetIdentity,
    MappingRevisionIdentity, RegisterDatasetCommand, SubmitMappingCommand,
)
from application.domain_validation import (
    prepare_mapping_snapshot, profile_config_fingerprint, profile_config_snapshot,
    require_human_context, require_same_dataset, require_same_revision,
    require_utc, validate_actor_context, validate_analysis_command,
    validate_analysis_ref, validate_authorization_command, validate_dataset_identity,
    validate_mapping_revision, validate_registration, verify_stored_source,
)
from core.models.common import Lifecycle, SourceFormat
from core.models.mapping import CsvParsingSettings, EventLogMapping
from core.models.mapping_revision import revision_fingerprint, snapshot_mapping


SOURCE = b"case,activity,timestamp\n001,A,2026-01-01T10:00:00Z\n"
DIGEST = hashlib.sha256(SOURCE).hexdigest()
DATASET = DatasetIdentity(dataset_id="dataset-1", input_sha256=DIGEST)
REVISION = MappingRevisionIdentity(dataset=DATASET, mapping_id="mapping-1",
                                  mapping_version=1, mapping_contract_version="0.1.0")
ACTOR = ActorContext(actor_ref="actor-1", actor_kind="human",
                     authentication_ref="auth-1", request_id="request-1")


def fails(code, fn, *args, **kwargs):
    with pytest.raises(ApplicationError) as caught:
        fn(*args, **kwargs)
    assert caught.value.code == code
    assert caught.value.details
    return caught.value


@pytest.fixture
def mapping():
    return EventLogMapping.model_validate({
        "schema_version": "0.1.0", "input_sha256": DIGEST,
        "source_format": "csv", "case_notion": "order",
        "mapping_id": "mapping-1", "mapping_version": 1,
        "timestamp_semantics": "completion",
        "field_mapping": {
            name: {"scope": "csv_column", "name": column}
            for name, column in (("case_id", "case"), ("activity", "activity"),
                                 ("timestamp", "timestamp"))
        },
        "transformations": {
            "timestamp_format": "ISO8601",
            "identifier_policy": "preserve_string",
            "null_policy": "empty_or_blank",
            "ordering": "timestamp_then_source_event_index",
            "csv": {"encoding": "utf-8", "delimiter": ",",
                    "quotechar": '"', "header": True},
            "lifecycle_mapping": {"BEGIN": "start"},
        },
        "approval": {"status": "proposed"},
    })


def prepare(mapping, dataset=DATASET, stored=DATASET, fmt=SourceFormat.CSV):
    return prepare_mapping_snapshot(SubmitMappingCommand(dataset=dataset, mapping=mapping),
                                    stored_dataset=stored, stored_format=fmt)


@pytest.mark.parametrize("kind", ["human", "agent", "service"])
def test_valid_context_shape(kind):
    validate_actor_context(replace(ACTOR, actor_kind=kind))


@pytest.mark.parametrize("field,value", [
    ("actor_ref", ""), ("actor_ref", " "), ("authentication_ref", None),
    ("request_id", 5), ("actor_kind", "admin"), ("actor_kind", None),
])
def test_invalid_context(field, value):
    fails(Code.AUTHENTICATION_REQUIRED, validate_actor_context,
          replace(ACTOR, **{field: value}))


def test_context_not_a_dict():
    fails(Code.AUTHENTICATION_REQUIRED, validate_actor_context, {"actor_ref": "x"})


@pytest.mark.parametrize("kind", ["agent", "service"])
def test_confirmation_requires_human_shape(kind):
    fails(Code.AUTHORIZATION_DENIED, require_human_context, replace(ACTOR, actor_kind=kind))


def test_human_shape_is_accepted():
    require_human_context(ACTOR)


@pytest.mark.parametrize("format", [SourceFormat.CSV, SourceFormat.XES])
def test_registration_hash(format):
    assert validate_registration(RegisterDatasetCommand(source_bytes=SOURCE, source_format=format)) == DIGEST


@pytest.mark.parametrize("value,code", [
    (b"", Code.EMPTY_FILE), (bytearray(b"x"), Code.INVALID_SOURCE),
    ("x", Code.INVALID_SOURCE), (None, Code.INVALID_SOURCE),
])
def test_invalid_source(value, code):
    fails(code, validate_registration, RegisterDatasetCommand(source_bytes=value, source_format=SourceFormat.CSV))


@pytest.mark.parametrize("format", ["csv", "ocel", None])
def test_source_format_enum_required(format):
    fails(Code.UNSUPPORTED_LOG_FORMAT, validate_registration,
          RegisterDatasetCommand(source_bytes=SOURCE, source_format=format))


def test_size_boundary():
    command = RegisterDatasetCommand(source_bytes=SOURCE, source_format=SourceFormat.CSV)
    assert validate_registration(command, max_source_bytes=len(SOURCE)) == DIGEST
    fails(Code.FILE_TOO_LARGE, validate_registration, command, max_source_bytes=len(SOURCE)-1)


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_bad_server_limit(limit):
    with pytest.raises(ValueError):
        validate_registration(RegisterDatasetCommand(source_bytes=SOURCE, source_format=SourceFormat.CSV),
                              max_source_bytes=limit)


@pytest.mark.parametrize("field,value", [
    ("dataset_id", ""), ("dataset_id", None), ("input_sha256", "z"*64),
    ("input_sha256", "a"*63), ("input_sha256", "a"*65), ("input_sha256", 1),
])
def test_invalid_dataset_identity(field, value):
    fails(Code.DATASET_ID_MISMATCH, validate_dataset_identity, replace(DATASET, **{field: value}))


def test_hash_case_equivalence_and_exact_id():
    require_same_dataset(replace(DATASET, input_sha256=DIGEST.upper()), DATASET)
    fails(Code.DATASET_ID_MISMATCH, require_same_dataset,
          replace(DATASET, dataset_id="dataset-1 "), DATASET)


def test_integrity_of_actual_bytes():
    verify_stored_source(DATASET, SOURCE)
    for altered in (SOURCE+b"x", b"", bytearray(SOURCE)):
        fails(Code.ARTIFACT_INTEGRITY_ERROR, verify_stored_source, DATASET, altered)


@pytest.mark.parametrize("field,value", [
    ("mapping_id", " "), ("mapping_version", 0), ("mapping_version", -1),
    ("mapping_version", True), ("mapping_version", "1"),
    ("mapping_contract_version", "0.2.0"), ("mapping_contract_version", None),
])
def test_invalid_mapping_revision(field, value):
    fails(Code.MAPPING_REVISION_MISMATCH, validate_mapping_revision,
          replace(REVISION, **{field: value}))


def test_same_revision():
    require_same_revision(REVISION, REVISION)
    fails(Code.MAPPING_REVISION_MISMATCH, require_same_revision,
          replace(REVISION, mapping_version=2), REVISION)


def test_mapping_snapshot_reuses_core(mapping):
    result = prepare(mapping)
    assert result.revision == REVISION
    assert result.content == snapshot_mapping(mapping)
    assert result.fingerprint == revision_fingerprint(result.content)
    assert result.fingerprint_version == "p05:mapping-revision:v1"


def test_mapping_snapshot_immutable_after_nested_mutation(mapping):
    result = prepare(mapping)
    mapping.transformations.lifecycle_mapping["BEGIN"] = Lifecycle.COMPLETE
    assert result.fingerprint == revision_fingerprint(result.content)
    assert prepare(mapping).fingerprint != result.fingerprint


def test_mapping_hash_mismatch(mapping):
    fails(Code.DATASET_ID_MISMATCH, prepare, mapping.model_copy(update={"input_sha256": "a"*64}))


def test_mapping_dataset_mismatch(mapping):
    fails(Code.DATASET_ID_MISMATCH, prepare, mapping, dataset=replace(DATASET, dataset_id="other"))


def test_mapping_format_mismatch(mapping):
    fails(Code.INVALID_MAPPING, prepare, mapping, fmt=SourceFormat.XES)


def test_invalid_model_copy(mapping):
    fails(Code.INVALID_MAPPING, prepare, mapping.model_copy(update={"mapping_version": 0}))


@pytest.mark.parametrize("approval", [
    {"status": "rejected"},
    {"status": "proposed", "actor_ref": "untrusted"},
    {"status": "proposed", "approval_ref": "untrusted"},
    {"status": "confirmed", "mapping_id": "mapping-1", "mapping_version": 1,
     "input_sha256": DIGEST, "actor_ref": "untrusted",
     "confirmed_at": "2026-01-01T00:00:00Z", "approval_ref": "untrusted"},
])
def test_client_approval_metadata_rejected(mapping, approval):
    payload = mapping.to_contract_dict()
    payload["approval"] = approval
    fails(Code.INVALID_MAPPING, prepare, EventLogMapping.model_validate(payload))


def test_safe_error_does_not_echo_input(mapping):
    secret = "PRIVATE_LOG_VALUE"
    bad = mapping.model_copy(update={"mapping_version": secret})
    err = fails(Code.INVALID_MAPPING, prepare, bad)
    assert secret not in str(err)
    assert secret not in repr(err.details)
    assert err.__suppress_context__


def test_authorization_and_analysis_commands():
    validate_authorization_command(AuthorizeIngestionCommand(revision=REVISION, approval_ref="approval-1"))
    command = CreateAnalysisCommand(revision=REVISION, approval_ref="approval-1",
                                    ingestion_authorization_ref="grant-1")
    validate_analysis_command(command)
    fails(Code.APPROVAL_INVALID, validate_analysis_command, replace(command, approval_ref=" "))
    fails(Code.INGESTION_NOT_AUTHORIZED, validate_analysis_command,
          replace(command, ingestion_authorization_ref=""))
    fails(Code.INGESTION_NOT_AUTHORIZED, validate_analysis_command,
          replace(command, ingestion_authorization_ref="approval-1"))
    # Passing this structural check does not imply authorization.


def test_analysis_reference():
    validate_analysis_ref(AnalysisRef(analysis_id="a"))
    validate_analysis_ref(AnalysisRef(analysis_id="a", result_revision="r"))
    fails(Code.ANALYSIS_NOT_FOUND, validate_analysis_ref, AnalysisRef(analysis_id=""))
    fails(Code.RESULT_REVISION_MISMATCH, validate_analysis_ref,
          AnalysisRef(analysis_id="a", result_revision=" "))


def test_utc_timestamp():
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert require_utc(stamp) == stamp


@pytest.mark.parametrize("value", [
    datetime(2026, 1, 1), datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1))),
    "2026-01-01T00:00:00Z", None,
])
def test_invalid_utc_timestamp(value):
    fails(Code.ARTIFACT_INTEGRITY_ERROR, require_utc, value)


def csv_settings(**changes):
    return CsvParsingSettings(**({"encoding": "utf-8", "delimiter": ",",
                                 "quotechar": '"', "header": True} | changes))


def test_default_profile_explicit_and_versioned():
    payload = json.loads(profile_config_snapshot(SourceFormat.CSV))
    assert payload["csv"] == {"encoding": "utf-8", "delimiter": ",",
                              "quotechar": '"', "header": True}
    assert payload["version"] == "p05:profile-config:v1"
    assert profile_config_fingerprint(SourceFormat.CSV) == profile_config_fingerprint(SourceFormat.CSV, csv_settings())


@pytest.mark.parametrize("settings", [
    csv_settings(encoding="cp1252"), csv_settings(encoding="utf-8-sig"),
    csv_settings(delimiter=";"), csv_settings(delimiter="\t"), csv_settings(quotechar="'"),
    csv_settings(delimiter="r"), csv_settings(delimiter="x"),
])
def test_profile_config_change_changes_identity(settings):
    assert profile_config_fingerprint(SourceFormat.CSV, settings) != profile_config_fingerprint(SourceFormat.CSV)


def test_codec_alias_equivalence():
    assert profile_config_fingerprint(SourceFormat.CSV, csv_settings(encoding="UTF8")) == profile_config_fingerprint(SourceFormat.CSV)


@pytest.mark.parametrize("settings", [
    csv_settings(encoding="invalid"), csv_settings(encoding="utf-32"),
    csv_settings(delimiter='"'), csv_settings(delimiter="\n"), csv_settings(delimiter="\r"),
    csv_settings(delimiter="\x00"), csv_settings(quotechar="\n"),
    csv_settings().model_copy(update={"header": False}),
    csv_settings().model_copy(update={"delimiter": "::"}),
])
def test_invalid_profile_config(settings):
    fails(Code.SOURCE_PROFILE_INVALID, profile_config_snapshot, SourceFormat.CSV, settings)


def test_xes_profile_no_csv_config():
    assert "csv" not in json.loads(profile_config_snapshot(SourceFormat.XES))
    fails(Code.SOURCE_PROFILE_INVALID, profile_config_snapshot, SourceFormat.XES, csv_settings())
    assert profile_config_fingerprint(SourceFormat.XES) != profile_config_fingerprint(SourceFormat.CSV)
