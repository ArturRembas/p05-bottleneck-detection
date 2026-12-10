"""Regression tests for invalid CSV encoding declarations."""

import pytest

from core.ingestion.csv_reader import CsvReader
from core.models.mapping import CsvParsingSettings


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8\x00invalid",
        "\x00",
    ],
)
def test_invalid_encoding_is_classified(encoding):

    settings = CsvParsingSettings(
        encoding=encoding,
        delimiter=",",
        quotechar='"',
        header=True,
    )

    result = CsvReader().read(
        b"case_id,activity\\nP001,Cutting\\n",
        csv_settings=settings,
    )

    assert not result.is_readable

    assert result.raw_log is None

    assert result.diagnostics.errors[0].code == (
        "UNSUPPORTED_CSV_ENCODING"
    )
