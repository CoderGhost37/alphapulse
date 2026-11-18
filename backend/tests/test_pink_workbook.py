import zipfile
from io import BytesIO

from pink_workbook import workbook


def test_same_workbook_bytes_use_fixed_zip_timestamps() -> None:
    first = workbook()

    with zipfile.ZipFile(BytesIO(first)) as archive:
        assert {member.date_time for member in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}

    assert workbook() == first
