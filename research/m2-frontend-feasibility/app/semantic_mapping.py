"""Experimental manual semantic mapping interface."""

import csv
import hashlib
import io
import json
from uuid import uuid4

import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="P05 | Semantic Mapping",
    layout="wide",
)

st.title("P05 — Semantic Mapping")
st.caption("M2 experimental workspace | Manual mapping")

st.info(
    "This interface creates an unconfirmed mapping proposal. "
    "Trusted backend approval is not implemented here."
)

uploaded = st.file_uploader(
    "Upload source event log",
    type=["csv"],
)

if uploaded is None:
    st.stop()

raw = uploaded.getvalue()

if not raw or len(raw) > 50 * 1024 * 1024:
    st.error("Empty file or upload limit exceeded.")
    st.stop()

digest = hashlib.sha256(raw).hexdigest()

if st.session_state.get("source_digest") != digest:
    st.session_state.clear()
    st.session_state["source_digest"] = digest
    st.session_state["mapping_id"] = f"mapping-{uuid4()}"

st.subheader("1. Source dataset")

col1, col2 = st.columns(2)

with col1:
    encoding = st.selectbox(
        "Encoding",
        ["utf-8", "utf-8-sig", "latin-1"],
    )

with col2:
    delimiter = st.selectbox(
        "Delimiter",
        [",", ";", "\t", "|"],
        format_func=lambda x: "Tab" if x == "\t" else x,
    )

try:
    header = next(csv.reader(
        io.StringIO(raw.decode(encoding)),
        delimiter=delimiter,
    ))

    if not header or any(not x.strip() for x in header):
        raise ValueError("Empty column names")

    if len(header) != len(set(header)):
        raise ValueError("Duplicate column names")

    df = pd.read_csv(
        io.BytesIO(raw),
        encoding=encoding,
        sep=delimiter,
        dtype=str,
        keep_default_na=False,
        nrows=10,
    )

except Exception as exc:
    st.error(f"CSV preview failed: {exc}")
    st.stop()

st.caption("Local structural preview — first 10 rows")
st.dataframe(df, hide_index=True)

with st.expander("Dataset identity"):
    st.write("Filename:", uploaded.name)
    st.write("Size in bytes:", len(raw))
    st.code(digest)

st.subheader("2. Canonical field mapping")

columns = list(df.columns)

required = {
    "case_id": "Case identifier",
    "activity": "Activity name",
    "timestamp": "Event timestamp",
}

optional = {
    "event_id": "Event identifier",
    "activity_instance_id": "Activity instance",
    "resource_id": "Resource identifier",
    "start_timestamp": "Start timestamp",
    "queue_entry": "Queue entry timestamp",
}

mapping = {}
errors = []

def select_field(field, label, mandatory=False):
    selected = st.selectbox(
        label,
        [None] + columns,
        format_func=lambda x: "Not mapped" if x is None else x,
        key=f"field_{field}",
    )

    if selected is not None:
        mapping[field] = {
            "scope": "csv_column",
            "name": selected,
        }
    elif mandatory:
        errors.append(f"{field} must be mapped.")

left, right = st.columns(2)

with left:
    st.markdown("**Required attributes**")

    for field, label in required.items():
        select_field(field, label, mandatory=True)

with right:
    st.markdown("**Optional attributes**")

    for field, label in optional.items():
        select_field(field, label)

st.subheader("3. Semantic configuration")

case_notion = st.text_input(
    "Case notion",
    value="production order",
)

semantics = st.selectbox(
    "Source timestamp semantics",
    ["unknown", "completion", "start", "other_observed"],
)

detail = ""

if semantics == "other_observed":
    detail = st.text_input("Timestamp meaning")

timezone = st.text_input(
    "Source timezone",
    placeholder="Europe/Rome",
    help="Leave empty for timestamps with explicit offsets.",
)

timestamp_format = st.text_input(
    "Timestamp format",
    value="iso8601",
)

if not case_notion.strip():
    errors.append("Case notion is required.")

if not timestamp_format.strip():
    errors.append("Timestamp format is required.")

if semantics == "other_observed" and not detail.strip():
    errors.append("Timestamp meaning must be specified.")

selected_columns = [
    item["name"] for item in mapping.values()
]

if len(selected_columns) != len(set(selected_columns)):
    errors.append("Review duplicated source column selections.")

transformations = {
    "csv": {
        "encoding": encoding,
        "delimiter": delimiter,
        "quotechar": '"',
        "header": True,
    },
    "timestamp_format": timestamp_format,
    "identifier_policy": "preserve_string",
    "null_policy": "empty_or_blank",
    "ordering": "timestamp_then_source_event_index",
}

if detail:
    transformations["timestamp_semantics_detail"] = detail

content = {
    "schema_version": "0.1.0",
    "mapping_id": st.session_state["mapping_id"],
    "input_sha256": digest,
    "source_format": "csv",
    "case_notion": case_notion,
    "field_mapping": mapping,
    "timestamp_semantics": semantics,
    "source_timezone": timezone.strip() or None,
    "transformations": transformations,
    "approval": {"status": "proposed"},
}

fingerprint = hashlib.sha256(
    json.dumps(content, sort_keys=True).encode("utf-8")
).hexdigest()

if st.session_state.get("proposal_fingerprint") != fingerprint:
    st.session_state["mapping_version"] = (
        st.session_state.get("mapping_version", 0) + 1
    )
    st.session_state["proposal_fingerprint"] = fingerprint

content["mapping_version"] = st.session_state["mapping_version"]

st.subheader("4. Mapping proposal")

st.write("Status: PROPOSED — NOT CONFIRMED")

if errors:
    for error in errors:
        st.warning(error)
else:
    st.success(
        "Local selection checks passed. "
        "Backend validation is still required."
    )

with st.expander("Mapping document", expanded=True):
    st.json(content)

st.download_button(
    "Export mapping proposal",
    data=json.dumps(content, indent=2, ensure_ascii=False),
    file_name="mapping-proposal.json",
    mime="application/json",
    disabled=bool(errors),
)

st.button(
    "Confirm semantic mapping",
    disabled=True,
    help="Requires trusted backend approval.",
)

st.button(
    "Execute analysis",
    disabled=True,
    help="Requires confirmed mapping and ingestion authorization.",
)
