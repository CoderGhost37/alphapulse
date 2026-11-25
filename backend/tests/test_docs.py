import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AGENTS = REPO / "AGENTS.md"
GUIDES = sorted((REPO / "docs").glob("[A-Z]*.md"))

REPO_PATH = re.compile(
    r"`((?:backend|frontend|docs|deploy|scripts|spikes|\.github)/[\w./-]*"
    r"|(?:compose(?:\.vps)?\.yaml|[A-Z]+\.md))`"
)


def test_every_repo_path_a_guide_names_exists() -> None:
    missing = {
        f"{doc.relative_to(REPO)}: {path}"
        for doc in [AGENTS, *GUIDES]
        for path in REPO_PATH.findall(doc.read_text())
        if not (REPO / path).exists()
    }
    assert missing == set()


def test_agents_file_names_every_guide() -> None:
    agents = AGENTS.read_text()
    assert GUIDES
    assert [g.name for g in GUIDES if f"`docs/{g.name}`" not in agents] == []


def test_claude_code_reads_the_agents_file() -> None:
    assert "@AGENTS.md" in (REPO / "CLAUDE.md").read_text().splitlines()
