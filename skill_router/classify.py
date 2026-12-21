"""Category taxonomy and Effect prototypes for local embedding suggestions. Data, not rules."""

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    category: str
    tags: tuple[str, ...]
    description: str


# Each description is the embedding prototype for its category.
TOPICS = (
    Topic(
        "Development/Testing/QA",
        ("browser", "test"),
        "Exercise a web application's user flows in a real browser to find and confirm "
        "functional defects.",
    ),
    Topic(
        "Development/Testing/Performance",
        ("performance", "measurement"),
        "Measure software speed, latency, throughput and resource use under a controlled load "
        "and compare runs.",
    ),
    Topic(
        "Development/Review",
        ("code", "review"),
        "Examine proposed source code changes and report correctness problems, risks and "
        "missing tests.",
    ),
    Topic(
        "Development/Debugging",
        ("code", "debug"),
        "Investigate failing software from logs and reproductions to locate the root cause of "
        "a defect.",
    ),
    Topic(
        "Development/Design/API",
        ("api", "design"),
        "Specify programming interfaces: endpoints, request and response schemas, errors and "
        "versioning.",
    ),
    Topic(
        "Design/Web",
        ("web", "design"),
        "Design the visual layout and styling of web pages and site interfaces.",
    ),
    Topic(
        "Documents/PDF",
        ("document", "pdf"),
        "Create, merge, split, fill or extract content from PDF documents.",
    ),
    Topic(
        "Documents/Spreadsheet",
        ("spreadsheet", "data"),
        "Build and edit spreadsheet workbooks with formulas, tables and charts.",
    ),
    Topic(
        "Documents/Presentation",
        ("slides", "presentation"),
        "Prepare slide decks and presentations for an audience.",
    ),
    Topic(
        "Documents/Text",
        ("document", "writing"),
        "Write and format word-processor documents such as reports, letters and proposals.",
    ),
    Topic(
        "Media/Images",
        ("image", "design"),
        "Generate or edit pictures, illustrations and other still images.",
    ),
    Topic(
        "Media/Video",
        ("video",),
        "Cut, assemble and edit video footage into finished clips.",
    ),
    Topic(
        "Planning",
        ("planning",),
        "Break a project into phases, milestones and ordered implementation steps.",
    ),
    Topic(
        "Media/Subtitles",
        ("video", "translation"),
        "Create, translate or retime subtitle and caption files for video.",
    ),
    Topic(
        "Data/Cleaning",
        ("data", "csv"),
        "Clean tabular data files by fixing formats, removing duplicates and normalizing values.",
    ),
    Topic(
        "Media/Transcription",
        ("audio", "transcription"),
        "Convert recorded speech or audio into a written transcript.",
    ),
    Topic(
        "Development/Release",
        ("release", "writing"),
        "Summarize the changes in a new software version as release notes or a changelog.",
    ),
    Topic(
        "Data/Migration",
        ("database", "sql"),
        "Change a database schema with versioned migration scripts, backfills and rollbacks.",
    ),
    Topic(
        "Development/Testing/Unit",
        ("code", "test"),
        "Write automated unit tests for individual functions and classes.",
    ),
    Topic(
        "Development/Testing/Accessibility",
        ("web", "accessibility"),
        "Audit digital interfaces for accessibility barriers against standards such as WCAG.",
    ),
    Topic(
        "Documents/Minutes",
        ("meeting", "writing"),
        "Turn meeting notes or transcripts into minutes with decisions and action items.",
    ),
    Topic(
        "Development/Diagrams",
        ("diagrams", "mermaid"),
        "Draw technical diagrams as text, such as flowcharts and sequence diagrams.",
    ),
)
# Embeddings largely ignore negation, so neither prototype describes what the work avoids.
EFFECTS = {
    "read-only": "Inspect, analyze, measure or review existing work and report findings and "
    "recommendations.",
    "modifying": "Create, write, edit, fix, convert or generate files, code and documents.",
}
# Host tool names from Claude-style allowed-tools frontmatter.
READ_TOOLS = frozenset({"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch", "NotebookRead"})
WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def tool_effect(tools) -> str | None:
    """Return an Effect only when the listed host tools settle it, e.g. not for Bash alone."""
    names = {tool.partition("(")[0].strip() for tool in tools}
    if names & WRITE_TOOLS:
        return "modifying"
    if names and names <= READ_TOOLS:
        return "read-only"
    return None
