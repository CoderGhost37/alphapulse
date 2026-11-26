import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import pytest
from conftest import host_limit
from pdf_files import Page, Run, dense_page, lines, pdf

from alphapulse.documents.pdf_text import (
    DEFAULT_LIMITS,
    MIB,
    PdfLimits,
    PdfReadError,
    PdfText,
    Refusal,
    read_pdf,
)

PYTHON = (sys.executable, "-I", "-c")
PARSER = "pdf-text/1; injected"
ONE_PAGE = pdf([Page(lines("One page."))])
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="needs Linux /proc and prctl")


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    return tmp_path / "scratch"


def refusal(read: Callable[[], PdfText]) -> Refusal:
    with pytest.raises(PdfReadError) as refused:
        read()
    return refused.value.reason


def writes(payload: bytes, exit_code: int = 0) -> tuple[str, ...]:
    """A child that ignores the PDF, writes this and exits."""
    return (*PYTHON, f"import sys; sys.stdout.buffer.write({payload!r}); sys.exit({exit_code})")


def contained(code: str) -> tuple[str, ...]:
    """A child that bounds itself as the real one does, then runs this."""
    return (
        *PYTHON,
        "import os, sys, time\nfrom alphapulse.documents._pdfium_child import contain\n"
        f"contain(sys.argv[1:])\n{code}",
    )


def test_reads_every_physical_page_in_order_clipped_to_its_visible_box(scratch: Path) -> None:
    content = pdf(
        [
            Page(lines("First page, first line.", "First page, second line.")),
            Page(
                (Run(72, 720, "Inside the crop box."), Run(72, 100, "Below the crop box.")),
                crop_box=(0, 300, 612, 792),
            ),
            Page(),
            Page((Run(700, 720, "Right of the media box."),)),
            Page(lines("Last page.")),
        ]
    )

    text = read_pdf(content, scratch=scratch)

    assert text.pages == (
        "First page, first line.\r\nFirst page, second line.",
        "Inside the crop box.",
        "",
        "",
        "Last page.",
    )


def test_keeps_line_ends_hyphen_marks_and_replacement_characters_exactly(scratch: Path) -> None:
    content = pdf(
        [
            Page(lines("The mani-", "festation went on.", "Range 1-", "2 crore.")),
            Page(lines("xAy")),
        ],
        to_unicode={"A": "D800", "x": "0078", "y": "0079"},
    )

    text = read_pdf(content, scratch=scratch)

    assert text.pages == (
        "The mani\x02festation went on.\r\nRange 1-\r\n2 crore.",
        "x�y",
    )


def test_names_the_policy_the_pinned_pypdfium2_and_the_pdfium_build(scratch: Path) -> None:
    text = read_pdf(ONE_PAGE, scratch=scratch)

    assert re.fullmatch(
        r"pdf-text/1; pypdfium2 5\.15\.2; PDFium 159\.0\.8149\.0\S*; "
        r"get_text_bounded \(page box\); errors=replace",
        text.parser,
    )
    assert "pypdfium2" not in sys.modules


def test_a_300_page_dense_file_at_the_16_mib_limit_reads_within_the_default_bounds(
    scratch: Path,
) -> None:
    content = pdf([dense_page(number) for number in range(1, 301)], size=16 * MIB)
    assert len(content) == DEFAULT_LIMITS.max_bytes

    text = read_pdf(content, scratch=scratch)

    assert len(text.pages) == DEFAULT_LIMITS.max_pages
    assert [page[:16] for page in (text.pages[0], text.pages[-1])] == [
        "Page 001 line 00",
        "Page 300 line 00",
    ]
    # 98 lines of 99 characters and 97 line breaks on each page.
    assert sum(len(page) for page in text.pages) == 300 * (98 * 99 + 97 * 2)


@pytest.mark.parametrize(
    ("content", "limits", "reason"),
    [
        (ONE_PAGE, PdfLimits(max_bytes=len(ONE_PAGE) - 1), Refusal.TOO_LARGE),
        (b"PK\x03\x04 not a PDF", DEFAULT_LIMITS, Refusal.NOT_PDF),
        (b" %PDF-1.7", DEFAULT_LIMITS, Refusal.NOT_PDF),
        (pdf([Page(lines("Locked."))], encrypted=True), DEFAULT_LIMITS, Refusal.ENCRYPTED),
        (b"%PDF-1.7\nnothing a reader can use\n", DEFAULT_LIMITS, Refusal.UNREADABLE),
        (pdf([Page(lines("a"))] * 3), PdfLimits(max_pages=2), Refusal.TOO_MANY_PAGES),
        (pdf([Page(lines("abcdef"))] * 2), PdfLimits(max_text_chars=11), Refusal.TOO_MUCH_TEXT),
        (ONE_PAGE, PdfLimits(address_space_bytes=32 * MIB), Refusal.PARSER_FAILED),
    ],
    ids=[
        "too-large",
        "zip",
        "leading-space",
        "encrypted",
        "unreadable",
        "pages",
        "text",
        "memory",
    ],
)
def test_the_real_reader_refuses_with_a_reason(
    scratch: Path, content: bytes, limits: PdfLimits, reason: Refusal
) -> None:
    assert refusal(lambda: read_pdf(content, scratch=scratch, limits=limits)) is reason


def test_exactly_the_text_limit_is_accepted(scratch: Path) -> None:
    content = pdf([Page(lines("abcdef"))] * 2)

    text = read_pdf(content, scratch=scratch, limits=PdfLimits(max_text_chars=12))

    assert text.pages == ("abcdef", "abcdef")


def test_a_file_refused_from_its_first_bytes_starts_no_reader(scratch: Path) -> None:
    started = scratch.parent / "started"
    child = (*PYTHON, f"import pathlib; pathlib.Path({str(started)!r}).touch()")

    assert refusal(lambda: read_pdf(b"<html>", scratch=scratch, child=child)) is Refusal.NOT_PDF
    assert not started.exists()


GOOD = json.dumps({"parser": PARSER, "pages": ["a"]}).encode()


@pytest.mark.parametrize(
    ("child", "limits", "reason"),
    [
        (writes(GOOD, exit_code=3), DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ((*PYTHON, "import os; os.abort()"), DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ((*PYTHON, "import time; time.sleep(30)"), PdfLimits(seconds=0.5), Refusal.TIMED_OUT),
        (
            writes(b'{"parser": "pdf-text/1; injected", "pages": ['),
            DEFAULT_LIMITS,
            Refusal.PARSER_FAILED,
        ),
        (writes(b'{"pages": ["\xff"], "parser": "x"}'), DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        (writes(b""), DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        # Trailing spaces keep it valid JSON, so only the size check can refuse it.
        (
            writes(GOOD + b" " * (6 * 10 + 64 * 1024)),
            PdfLimits(max_text_chars=10),
            Refusal.PARSER_FAILED,
        ),
    ],
    ids=["exit-code", "crash", "timeout", "truncated-json", "not-utf8", "silent", "overflow"],
)
def test_a_reader_that_fails_is_refused(
    scratch: Path, child: tuple[str, ...], limits: PdfLimits, reason: Refusal
) -> None:
    started = time.monotonic()

    assert (
        refusal(lambda: read_pdf(ONE_PAGE, scratch=scratch, limits=limits, child=child)) is reason
    )
    assert time.monotonic() - started < limits.seconds + 5


@pytest.mark.parametrize(
    ("message", "limits", "reason"),
    [
        ({"parser": PARSER, "pages": []}, DEFAULT_LIMITS, Refusal.NO_PAGES),
        (
            {"parser": PARSER, "pages": ["a", "b", "c"]},
            PdfLimits(max_pages=2),
            Refusal.TOO_MANY_PAGES,
        ),
        ({"parser": PARSER, "pages": ["abc"]}, PdfLimits(max_text_chars=2), Refusal.TOO_MUCH_TEXT),
        ({"parser": PARSER, "pages": ["a\x00b"]}, DEFAULT_LIMITS, Refusal.NUL_IN_TEXT),
        ({"parser": PARSER, "pages": ["\ud800"]}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"parser": PARSER, "pages": [1]}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"parser": "other/1; x", "pages": ["a"]}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"parser": PARSER + "x" * 200, "pages": ["a"]}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"parser": PARSER + "\n", "pages": ["a"]}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"parser": PARSER, "pages": ["a"], "more": 1}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"refused": "busy"}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"refused": "encrypted", "pages": []}, DEFAULT_LIMITS, Refusal.PARSER_FAILED),
        ({"refused": "encrypted"}, DEFAULT_LIMITS, Refusal.ENCRYPTED),
        (["a"], DEFAULT_LIMITS, Refusal.PARSER_FAILED),
    ],
    ids=[
        "no-pages",
        "pages",
        "text",
        "nul",
        "lone-surrogate",
        "page-not-text",
        "parser-policy",
        "parser-length",
        "parser-control",
        "extra-key",
        "claims-busy",
        "refusal-extra-key",
        "refusal",
        "not-an-object",
    ],
)
def test_the_parent_checks_every_limit_and_the_protocol_itself(
    scratch: Path, message: object, limits: PdfLimits, reason: Refusal
) -> None:
    child = writes(json.dumps(message).encode())

    assert (
        refusal(lambda: read_pdf(ONE_PAGE, scratch=scratch, limits=limits, child=child)) is reason
    )


def test_a_well_formed_answer_is_returned_as_written(scratch: Path) -> None:
    message = {"parser": PARSER, "pages": ["a\r\nb\x02c", "", "�"]}

    text = read_pdf(ONE_PAGE, scratch=scratch, child=writes(json.dumps(message).encode()))

    assert text == PdfText(PARSER, ("a\r\nb\x02c", "", "�"))


def open_files() -> int:
    return len(os.listdir("/proc/self/fd"))


@linux_only
def test_every_outcome_releases_the_slot_files_and_scratch_space(scratch: Path) -> None:
    before = open_files()
    outcomes = [
        refusal(
            lambda: read_pdf(ONE_PAGE, scratch=scratch, child=(*PYTHON, "import os; os.abort()"))
        ),
        refusal(
            lambda: read_pdf(
                ONE_PAGE,
                scratch=scratch,
                limits=PdfLimits(seconds=0.5),
                child=(*PYTHON, "import time; time.sleep(30)"),
            )
        ),
        refusal(lambda: read_pdf(pdf([Page()], encrypted=True), scratch=scratch)),
        refusal(lambda: read_pdf(ONE_PAGE, scratch=scratch, child=writes(b"{"))),
    ]

    assert outcomes == [
        Refusal.PARSER_FAILED,
        Refusal.TIMED_OUT,
        Refusal.ENCRYPTED,
        Refusal.PARSER_FAILED,
    ]
    assert read_pdf(ONE_PAGE, scratch=scratch).pages == ("One page.",)
    assert open_files() == before
    assert list(scratch.iterdir()) == []


def test_a_second_parse_is_refused_at_once_while_one_runs(scratch: Path) -> None:
    started = scratch.parent / "started"
    slow = (*PYTHON, f"import pathlib, time; pathlib.Path({str(started)!r}).touch(); time.sleep(3)")
    first: list[Refusal] = []
    thread = threading.Thread(
        target=lambda: first.append(
            refusal(lambda: read_pdf(ONE_PAGE, scratch=scratch, child=slow))
        )
    )
    # Taken first: the first call times a start-up, which the slow parse would outlast.
    limit = host_limit(10)
    thread.start()
    try:
        deadline = time.monotonic() + limit
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        asked = time.monotonic()

        assert refusal(lambda: read_pdf(ONE_PAGE, scratch=scratch)) is Refusal.BUSY
        assert time.monotonic() - asked < 1
    finally:
        thread.join()
    assert first == [Refusal.PARSER_FAILED]
    assert read_pdf(ONE_PAGE, scratch=scratch).pages == ("One page.",)


def run_contained(code: str, limits: PdfLimits, out: Path) -> subprocess.CompletedProcess[bytes]:
    with out.open("wb") as stdout:
        return subprocess.run(
            [*contained(code), json.dumps(asdict(limits)), str(os.getpid())],
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            env={},
            timeout=host_limit(30),
            check=False,
        )


@linux_only
def test_the_child_bounds_memory_cpu_output_and_core_files_before_it_reads(tmp_path: Path) -> None:
    limits = PdfLimits(seconds=7.5, address_space_bytes=300 * MIB, max_text_chars=1000)
    code = (
        "import json, resource\n"
        "names = ('RLIMIT_AS', 'RLIMIT_CPU', 'RLIMIT_FSIZE', 'RLIMIT_CORE')\n"
        "print(json.dumps({n: resource.getrlimit(getattr(resource, n)) for n in names}))"
    )

    finished = run_contained(code, limits, tmp_path / "out")

    assert finished.returncode == 0
    assert json.loads((tmp_path / "out").read_text()) == {
        "RLIMIT_AS": [300 * MIB, 300 * MIB],
        "RLIMIT_CPU": [8, 9],
        "RLIMIT_FSIZE": [limits.max_output_bytes] * 2,
        "RLIMIT_CORE": [0, 0],
    }


@linux_only
def test_the_child_cannot_write_past_the_output_bound(tmp_path: Path) -> None:
    limits = PdfLimits(max_text_chars=10)

    finished = run_contained(
        f"sys.stdout.buffer.write(b'x' * {limits.max_output_bytes + 4096}); sys.stdout.flush()",
        limits,
        tmp_path / "out",
    )

    assert finished.returncode != 0
    assert (tmp_path / "out").stat().st_size <= limits.max_output_bytes


@linux_only
@pytest.mark.parametrize(
    ("code", "ended_by"),
    # A spinning child usually spends its CPU time first, but on a busy machine the alarm can
    # come first. The limits test pins RLIMIT_CPU itself.
    [
        ("while True: pass", {-signal.SIGXCPU, -signal.SIGALRM}),
        ("time.sleep(30)", {-signal.SIGALRM}),
    ],
    ids=["spinning", "sleeping"],
)
def test_a_child_left_to_itself_ends_within_its_time_bound(
    tmp_path: Path, code: str, ended_by: set[int]
) -> None:
    # Calibrate outside the timed assertion so the first call never counts against the 10 s bound.
    host_limit(30)
    started = time.monotonic()

    finished = run_contained(code, PdfLimits(seconds=1), tmp_path / "out")

    assert finished.returncode in ended_by
    assert time.monotonic() - started < 10


def process_ended(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    # A process reaped between the open and the read gives ESRCH, not ENOENT. The killed
    # reader's reaper races this read, so that also means the process has ended.
    except (FileNotFoundError, ProcessLookupError):
        return True
    return stat.rsplit(")", 1)[1].split()[0] in {"Z", "X"}


def files_in(pid: int, folder: Path) -> list[str]:
    targets = []
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if target.startswith(str(folder)):
            targets.append(target)
    return targets


PARENT = """
import sys
from pathlib import Path
from alphapulse.documents.pdf_text import PdfLimits, read_pdf
child = (sys.executable, "-I", "-c", sys.argv[2])
read_pdf(b"%PDF-1.7 parent", scratch=Path(sys.argv[1]), limits=PdfLimits(seconds=60), child=child)
"""


@linux_only
def test_a_killed_parent_takes_its_reader_and_the_reader_files_with_it(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    pid_file = tmp_path / "child.pid"
    sleeper = contained(f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)")[-1]
    parent = subprocess.Popen([*PYTHON, PARENT, str(scratch), sleeper], env={})
    try:
        deadline = time.monotonic() + host_limit(20)
        while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
            time.sleep(0.05)
        child = int(pid_file.read_text())
        held = files_in(child, scratch)
        assert len(held) == 2
        assert all(target.endswith("(deleted)") for target in held)
    finally:
        parent.kill()
        parent.wait()

    deadline = time.monotonic() + 5
    while not process_ended(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert process_ended(child)
    assert files_in(os.getpid(), scratch) == []
    assert list(scratch.iterdir()) == []
