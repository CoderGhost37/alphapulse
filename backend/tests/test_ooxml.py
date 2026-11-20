"""The shared workbook reader: what it reports for each kind of cell, and the parts it never
opens.
"""

import zipfile
from decimal import Decimal
from io import BytesIO

import pytest

from alphapulse.ooxml import (
    Cell,
    Formula,
    Limits,
    Number,
    Text,
    Unsupported,
    Workbook,
    WorkbookError,
    shown,
)

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
LIMITS = Limits(unzipped_bytes=2**20, part_bytes=2**20, ratio=100)


def package(cells: str, *, extra: dict[str, bytes] | None = None) -> bytes:
    """A workbook with sheets `Data` and `Notes`. `Data` row 1 holds `cells`, and the shared
    strings are 'alpha' and 'beta'.
    """
    parts = {
        "_rels/.rels": (
            f'<Relationships xmlns="{PACKAGE}">'
            f'<Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/>'
            f'<Relationship Id="rId2" Type="{OFFICE}/custom-properties" '
            'Target="docProps/custom.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><sheets>'
            '<sheet name="Data" sheetId="1" r:id="rId1"/>'
            '<sheet name="Notes" sheetId="2" r:id="rId2"/>'
            "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{PACKAGE}">'
            f'<Relationship Id="rId1" Type="{OFFICE}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{OFFICE}/worksheet" Target="worksheets/sheet2.xml"/>'
            f'<Relationship Id="rId3" Type="{OFFICE}/sharedStrings" Target="sharedStrings.xml"/>'
            f'<Relationship Id="rId4" Type="{OFFICE}/customXml" Target="../customXml/item1.xml"/>'
            "</Relationships>"
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{MAIN}"><sheetData><row r="1">{cells}</row></sheetData></worksheet>'
        ),
        "xl/worksheets/sheet2.xml": f'<worksheet xmlns="{MAIN}"><sheetData/></worksheet>',
        "xl/sharedStrings.xml": (
            f'<sst xmlns="{MAIN}"><si><t>alpha</t></si><si><t>beta</t></si></sst>'
        ),
    }
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
        for name, raw in (extra or {}).items():
            archive.writestr(name, raw)
    return buffer.getvalue()


def cell(xml: str) -> Cell | None:
    (row,) = Workbook(package(xml), LIMITS).rows("Data")
    return row[1].get("A")


@pytest.mark.parametrize(
    ("xml", "expected"),
    [
        pytest.param(
            '<c r="A1"><f>1+1</f><v>3</v></c>',
            Formula("Data A1", Number("Data A1", "3")),
            id="number-cache-not-recomputed",
        ),
        pytest.param(
            '<c r="A1"><f t="shared" si="0"/><v>4.9799999999999996E-4</v></c>',
            Formula("Data A1", Number("Data A1", "4.9799999999999996E-4")),
            id="shared-formula-child",
        ),
        pytest.param(
            '<c r="A1" t="str"><f>"al"&amp;"pha"</f><v>alpha</v></c>',
            Formula("Data A1", Text("Data A1", "alpha")),
            id="string-cache",
        ),
        pytest.param(
            '<c r="A1" t="e"><f>1/0</f><v>#DIV/0!</v></c>',
            Formula("Data A1", Unsupported("Data A1", "the error '#DIV/0!'")),
            id="error-cache",
        ),
        pytest.param(
            '<c r="A1" t="b"><f>TRUE()</f><v>1</v></c>',
            Formula("Data A1", Unsupported("Data A1", "the boolean '1'")),
            id="boolean-cache",
        ),
        pytest.param(
            '<c r="A1"><f>1+1</f></c>',
            Formula("Data A1", Unsupported("Data A1", "no cached result")),
            id="no-cache",
        ),
        pytest.param(
            '<c r="A1" t="s"><f>B1</f><v>99</v></c>',
            Formula("Data A1", Unsupported("Data A1", "a 's' cell '99'")),
            id="formula-first-over-a-missing-shared-string",
        ),
        pytest.param('<c r="A1"><v>12.5</v></c>', Number("Data A1", "12.5"), id="number"),
        pytest.param('<c r="A1"><v>NaN</v></c>', Number("Data A1", "NaN"), id="number-not-decimal"),
        pytest.param('<c r="A1" t="s"><v>1</v></c>', Text("Data A1", "beta"), id="shared-string"),
        pytest.param(
            '<c r="A1" t="inlineStr"><is><t>x</t></is></c>',
            Unsupported("Data A1", "an inline string"),
            id="inline-string",
        ),
        pytest.param(
            '<c r="A1" t="e"><v>#N/A</v></c>',
            Unsupported("Data A1", "the error '#N/A'"),
            id="error",
        ),
        pytest.param(
            '<c r="A1" t="str"><v>x</v></c>',
            Text("Data A1", "x"),
            id="string-without-formula",
        ),
        pytest.param('<c r="A1" s="3"/>', None, id="styled-blank"),
    ],
)
def test_each_cell_is_reported_as_stored(xml: str, expected: Cell | None) -> None:
    assert cell(xml) == expected


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1873294.7184957801", Decimal("1873294.7184957801")),
        ("4.9799999999999996E-4", Decimal("0.00049799999999999996")),
        ("-3", Decimal(-3)),
        ("NaN", None),
        ("Infinity", None),
        ("1E+999999999", None),
        ("", None),
    ],
)
def test_a_number_gives_its_exact_decimal_or_none(text: str, value: Decimal | None) -> None:
    number = Number("Data A1", text)

    assert number.value == value
    assert shown(number) == f"the number {text}"


def test_shown_names_what_a_cell_holds() -> None:
    assert shown(Text("Data A1", "beta")) == "the text 'beta'"
    assert shown(Formula("Data A1", Number("Data A1", "3"))) == "a formula"
    assert shown(Unsupported("Data A1", "an inline string")) == "an inline string"


def test_a_workbook_without_shared_strings_reads_its_text_cells() -> None:
    content = package('<c r="A1" t="str"><v>x</v></c><c r="B1"><v>2</v></c>')
    buffer = BytesIO()
    with zipfile.ZipFile(BytesIO(content)) as source, zipfile.ZipFile(buffer, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "xl/sharedStrings.xml":
                continue
            if info.filename == "xl/_rels/workbook.xml.rels":
                data = data.replace(
                    f'<Relationship Id="rId3" Type="{OFFICE}/sharedStrings" '
                    'Target="sharedStrings.xml"/>'.encode(),
                    b"",
                )
            target.writestr(info, data)

    (row,) = Workbook(buffer.getvalue(), LIMITS).rows("Data")

    assert row[1] == {"A": Text("Data A1", "x"), "B": Number("Data B1", "2")}


def test_sheets_are_named_in_workbook_order() -> None:
    assert Workbook(package(""), LIMITS).sheet_names == ("Data", "Notes")


def test_document_properties_and_custom_xml_are_never_opened() -> None:
    unreadable = {
        "docProps/custom.xml": b'<!DOCTYPE x [<!ENTITY a "canary">]><x>&a;</x>',
        "customXml/item1.xml": "<?xml version='1.0' encoding='UTF-16'?><canary/>".encode("utf-16"),
        "docProps/core.xml": b"\0" * 600_000,
    }

    (row,) = Workbook(package('<c r="A1"><v>1</v></c>', extra=unreadable), LIMITS).rows("Data")

    assert row[1] == {"A": Number("Data A1", "1")}


def test_the_callers_limits_bound_each_part() -> None:
    content = package('<c r="A1"><v>1</v></c>' + " " * 2000)
    rows = Workbook(content, Limits(2**20, part_bytes=1000, ratio=100)).rows("Data")

    with pytest.raises(WorkbookError, match=r"xl/worksheets/sheet1\.xml unzips to 2"):
        next(rows)
