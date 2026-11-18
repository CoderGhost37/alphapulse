from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base


class SourceDocument(Base):
    """One file in the Sources library, identified by its exact bytes. The same bytes under
    another name are this document. Only the three details Kushagra supplied can change, and
    each change is in `audit_log`.
    """

    __tablename__ = "source_document"
    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_is_lowercase_hex"),
        CheckConstraint(
            "publisher <> '' AND publisher = btrim(publisher)", name="publisher_trimmed"
        ),
        CheckConstraint("title <> '' AND title = btrim(title)", name="title_trimmed"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Of the file's bytes, the same as its raw artifact's.
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    # The file as first uploaded, under the name it had then.
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
    publisher: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    # The day Kushagra says the document was published. Null makes no claim about the source.
    published_on: Mapped[date | None]
    uploaded_at: Mapped[datetime]
    # Kushagra marks a public document as safe to send to OpenAI. Nothing else is ever sent.
    may_send: Mapped[bool] = mapped_column(server_default=false())


class DocumentParse(Base):
    """One reading of a document's pages by one parser. Never changed: a different parser
    would add another parse beside it, so text already cited stays as it was read.
    """

    __tablename__ = "document_parse"
    __table_args__ = (
        UniqueConstraint("document_id", "parser", name="uq_document_parse_document_id_parser"),
        CheckConstraint("parser <> ''", name="parser_named"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("source_document.id"))
    parser: Mapped[str] = mapped_column(String(200))
    parsed_at: Mapped[datetime]


class DocumentPage(Base):
    """The text of one physical page, 1-based in the file's page order, exactly as the parse
    read it. Every page has a row, an empty one included.
    """

    __tablename__ = "document_page"
    __table_args__ = (CheckConstraint("page_number >= 1", name="page_number_from_one"),)

    parse_id: Mapped[int] = mapped_column(ForeignKey("document_parse.id"), primary_key=True)
    page_number: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]
