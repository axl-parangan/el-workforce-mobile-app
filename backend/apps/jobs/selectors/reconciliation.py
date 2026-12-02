"""Advisory classification of existing jobs (ADR 012, Phase 2 D9; Phase 2d).

Reads jobs and suggests which ones may need to be reclassified as **internal**.
It is **strictly advisory and read-only**: nothing here changes a job, a client
or an audit row, and nothing is classified automatically. People reclassify
jobs with ``PUT jobs/{id}/client/``.

This module imports no services, workflows or API code (a test enforces it).
Only the standard library is used for text handling.

The rules are **in code on purpose** (decision D8), so that every change to the
reviewed list is a reviewed change.

What is examined (decision D2): only ``job_number`` and ``name``, each on its
own and never joined. ``address`` and ``site`` are free text where words such as
"Office Park Blvd" would give false positives, so they are shown in the report
but never matched.

Normalisation: ``None`` becomes empty; Unicode is decomposed and accents are
removed ("Administración" matches "administracion"); text is case-folded; every
character that is not a letter or a digit (hyphen, slash, underscore, dot,
brackets) becomes a space; whitespace is collapsed. So ``U-HAUL``, ``u_haul``
and ``U Haul`` are all ``u haul``.

Matching is by **whole words**, never by substring: "admin" does not match
"Badminton" or "Administrator Road". An **exact** match means the whole
normalised field equals a listed phrase; a **contained** match means the
phrase's words appear contiguously inside a longer field.

Confidence:

- ``strong``: one internal category, an exact match, no counter-evidence, and a
  category that is not ambiguous by design.
- ``possible``: one internal category, a contained match (or an exact match on a
  phrase that is only ever "possible"), no counter-evidence.
- ``ambiguous``: two or more categories; any counter-evidence; or a category
  that is ambiguous **by design** (``admin-office``, ``training``, ``demo``).
- ``placeholder``: a placeholder value such as ``N/A``. Never an internal
  suggestion: in the workbook ``N/A`` was used for client work of four clients.
- ``none``: no rule matched.

Counter-evidence (decision D4) turns an internal match into ``ambiguous``: the
job already has a client, or its job number looks like a client project number
(patterns seen in the company's time-log workbook).

A client job without a client is **client-pending**, a valid state; having no
client is never a reason to suggest "internal".
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

from django.db.models import Exists, OuterRef

from apps.jobs.models import Job, JobAssignment, JobKind

# --- Outcomes ---------------------------------------------------------------------------

STRONG = "strong"
POSSIBLE = "possible"
AMBIGUOUS = "ambiguous"
PLACEHOLDER = "placeholder"
NONE = "none"
CONFIDENCE_RANK = {STRONG: 0, POSSIBLE: 1, AMBIGUOUS: 2, PLACEHOLDER: 3, NONE: 4}

SUGGEST_INTERNAL = "internal"
SUGGEST_REVIEW = "review"
SUGGEST_NONE = "none"
ALREADY_INTERNAL = "already_internal"

SCOPE_PENDING = "pending"
SCOPE_ALL = "all"

PLACEHOLDER_CATEGORY = "placeholder"


def normalize(value: str | None) -> str:
    """Case-fold, strip accents, turn punctuation into spaces, collapse whitespace."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(value))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    letters_and_digits = "".join(ch if ch.isalnum() else " " for ch in stripped.casefold())
    return " ".join(letters_and_digits.split())


# --- The reviewed rules (decision D8) -----------------------------------------------------


@dataclass(frozen=True)
class Phrase:
    text: str  # already normalised
    #: Never "strong", even on an exact match (the phrase is too common in client jobs).
    possible_only: bool = False


@dataclass(frozen=True)
class Category:
    id: str
    label: str
    phrases: tuple[Phrase, ...]
    #: Matches are always ``ambiguous`` and never an internal suggestion.
    always_ambiguous: bool = False
    reason: str = ""


def _phrases(*texts: str, possible_only: tuple[str, ...] = ()) -> tuple[Phrase, ...]:
    return tuple(Phrase(normalize(t)) for t in texts) + tuple(
        Phrase(normalize(t), possible_only=True) for t in possible_only
    )


CATEGORIES: tuple[Category, ...] = (
    Category(
        id="admin-office",
        label="Administration and office",
        phrases=_phrases(
            "admin", "administration", "administración", "office", "office time", "oficina"
        ),
        always_ambiguous=True,
        reason=(
            "Administrative work may be internal or billable to a client; "
            "the business rule is not established."
        ),
    ),
    Category(
        id="training",
        label="Training",
        phrases=_phrases(
            "training",
            "staff training",
            "orientation",
            "entrenamiento",
            "capacitación",
        ),
        always_ambiguous=True,
        reason=(
            "Training appears in time-log notes, not reliably in job names or numbers; "
            "the naming convention is not established."
        ),
    ),
    Category(
        id="demo",
        label="Demo or test",
        phrases=_phrases("demo", "demo site", "test", "sandbox"),
        always_ambiguous=True,
        reason="'Demo' may mean demolition work for a client, or a demo or test site.",
    ),
    Category(
        id="vehicle",
        label="Vehicles",
        phrases=_phrases(
            "u-haul", "uhaul", "vehicle", "company vehicle", "truck", "van", "trailer"
        ),
    ),
    Category(
        id="premises",
        label="Company premises",
        phrases=_phrases("shop", "yard", "warehouse operations", possible_only=("warehouse",)),
    ),
)
CATEGORY_BY_ID = {category.id: category for category in CATEGORIES}

#: Values that mean "no job number / unknown", never an internal job.
PLACEHOLDER_PHRASES = frozenset(normalize(t) for t in ("n/a", "na", "tbd", "unknown", "none"))

#: Job-number shapes of client projects seen in the company's time-log workbook
#: (matched on the upper-cased, whitespace-collapsed job number).
CLIENT_NUMBER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\d{2}-\d{3,4}(-[A-Z]{2,4})?$"),  # 26-2640-WTR, 26-0408
    re.compile(r"^\d{4}-[A-Z]{2,4}$"),  # 2678-STC, 0012-CST
    re.compile(r"^R\d{3,4}-[A-Z]$"),  # R0713-E
    re.compile(r"^CAT \d{2}-\d{2}$"),  # CAT 09-26
)


def looks_like_client_number(job_number: str | None) -> bool:
    value = " ".join((job_number or "").upper().split())
    return any(pattern.match(value) for pattern in CLIENT_NUMBER_PATTERNS)


# --- Matching -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    category: str
    field: str  # "job_number" or "name"
    mode: str  # "exact" or "contained"
    phrase: str
    text: str  # the field's original text
    possible_only: bool = False

    @property
    def strength(self) -> str:
        return STRONG if self.mode == "exact" and not self.possible_only else POSSIBLE


def _contains_words(tokens: list[str], phrase_tokens: list[str]) -> bool:
    size = len(phrase_tokens)
    return any(tokens[i : i + size] == phrase_tokens for i in range(len(tokens) - size + 1))


def find_hits(job_number: str | None, name: str | None) -> list[Hit]:
    """Every rule match in ``job_number`` and ``name`` (best match per category and field)."""
    hits: list[Hit] = []
    for field_name, raw in (("job_number", job_number), ("name", name)):
        original = (raw or "").strip()
        if not original:
            continue
        normalized = normalize(original)
        # Only punctuation or symbols ("-", "?") counts as a placeholder.
        if not normalized or normalized in PLACEHOLDER_PHRASES:
            hits.append(Hit(PLACEHOLDER_CATEGORY, field_name, "exact", normalized, original))
            continue
        tokens = normalized.split()
        for category in CATEGORIES:
            best: Hit | None = None
            for phrase in category.phrases:
                if normalized == phrase.text:
                    mode = "exact"
                elif _contains_words(tokens, phrase.text.split()):
                    mode = "contained"
                else:
                    continue
                hit = Hit(
                    category.id, field_name, mode, phrase.text, original, phrase.possible_only
                )
                if best is None or (hit.mode == "exact" and best.mode != "exact"):
                    best = hit
            if best is not None:
                hits.append(best)
    return hits


@dataclass(frozen=True)
class Classification:
    suggestion: str
    confidence: str
    hits: tuple[Hit, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(sorted({h.category for h in self.hits}))


def classify(
    job_number: str | None, name: str | None, *, kind: str, has_client: bool
) -> Classification:
    """Advisory classification of one job. Pure: reads nothing, changes nothing."""
    hits = find_hits(job_number, name)
    if not hits:
        suggestion = ALREADY_INTERNAL if kind == JobKind.INTERNAL else SUGGEST_NONE
        return Classification(suggestion, NONE)

    internal_hits = [h for h in hits if h.category != PLACEHOLDER_CATEGORY]
    placeholder_hits = [h for h in hits if h.category == PLACEHOLDER_CATEGORY]
    categories = sorted({h.category for h in internal_hits})

    reasons: list[str] = []
    if not categories:
        confidence, suggestion = PLACEHOLDER, SUGGEST_REVIEW
        reasons.append(
            "A placeholder value is not evidence of an internal job "
            "(it was used for client work in the time log)."
        )
    else:
        if placeholder_hits:
            reasons.append("The job number or name also holds a placeholder value.")
        if len(categories) > 1:
            labels = ", ".join(CATEGORY_BY_ID[c].label for c in categories)
            reasons.append(f"Several categories match ({labels}).")
        reasons.extend(
            CATEGORY_BY_ID[c].reason for c in categories if CATEGORY_BY_ID[c].always_ambiguous
        )
        if has_client:
            reasons.append("The job already has a client.")
        if looks_like_client_number(job_number):
            reasons.append("The job number looks like a client project number.")
        if reasons:
            confidence, suggestion = AMBIGUOUS, SUGGEST_REVIEW
        else:
            strong = any(h.strength == STRONG for h in internal_hits)
            confidence = STRONG if strong else POSSIBLE
            suggestion = SUGGEST_INTERNAL
    if kind == JobKind.INTERNAL:
        suggestion = ALREADY_INTERNAL
    return Classification(suggestion, confidence, tuple(hits), tuple(reasons))


# --- Reading jobs -----------------------------------------------------------------------------


def iter_job_facts(chunk_size: int = 2000) -> Iterator[dict]:
    """Every job as a plain dict, in id order. One query; no model objects.

    ``has_sessions`` is true when **any** work session exists on **any** assignment
    of the job, in any state (the condition that makes a reason mandatory when the
    job is reclassified). It goes through the assignments' reverse relation, so
    jobs never import timekeeping.
    """
    queryset = (
        Job.objects.annotate(
            has_sessions=Exists(
                JobAssignment.objects.filter(job=OuterRef("pk"), work_sessions__isnull=False)
            )
        )
        .order_by("pk")
        .values(
            "id",
            "job_number",
            "name",
            "address",
            "site",
            "status",
            "kind",
            "client_id",
            "client__name",
            "has_sessions",
        )
    )
    yield from queryset.iterator(chunk_size=chunk_size)


# --- Report -----------------------------------------------------------------------------------

CSV_COLUMNS = (
    "job_id",
    "job_number",
    "name",
    "address",
    "site",
    "status",
    "current_kind",
    "client_id",
    "client_name",
    "has_sessions",
    "suggestion",
    "confidence",
    "category",
    "matched_field",
    "matched_text",
    "rule",
    "explanation",
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: object) -> object:
    """Protect spreadsheets from formula injection (job names are user-entered text).

    A text cell that starts with ``=``, ``+``, ``-``, ``@``, a tab or a carriage return is
    prefixed with an apostrophe. Numbers and booleans are left as they are.
    """
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


@dataclass(frozen=True)
class ReportRow:
    job_id: int
    job_number: str
    name: str
    address: str
    site: str
    status: str
    current_kind: str
    client_id: int | None
    client_name: str
    has_sessions: bool
    classification: Classification

    def sort_key(self) -> tuple:
        c = self.classification
        return (
            CONFIDENCE_RANK[c.confidence],
            ",".join(c.categories),
            self.job_number.casefold(),
            self.job_id,
        )

    def explanation(self) -> str:
        c = self.classification
        parts: list[str] = []
        if c.hits:
            shown = "; ".join(
                f"{h.field} equals '{h.phrase}'"
                if h.mode == "exact"
                else f"{h.field} contains the word(s) '{h.phrase}'"
                for h in c.hits
            )
            parts.append(f"Matched: {shown}.")
        else:
            parts.append("No rule matched.")
        parts.extend(c.reasons)
        if c.suggestion == ALREADY_INTERNAL:
            parts.append("The job is already internal.")
        if self.has_sessions and c.suggestion in (SUGGEST_INTERNAL, SUGGEST_REVIEW):
            parts.append("Reclassifying needs a reason because the job has attendance.")
        return " ".join(parts)

    def as_csv(self) -> list[object]:
        c = self.classification
        values = [
            self.job_id,
            self.job_number,
            self.name,
            self.address,
            self.site,
            self.status,
            self.current_kind,
            "" if self.client_id is None else self.client_id,
            self.client_name,
            "true" if self.has_sessions else "false",
            c.suggestion,
            c.confidence,
            ",".join(c.categories),
            "; ".join(sorted({h.field for h in c.hits})),
            "; ".join(sorted({h.text for h in c.hits})),
            "; ".join(sorted({f"{h.category}/{h.mode}" for h in c.hits})),
            self.explanation(),
        ]
        return [csv_safe(v) for v in values]


@dataclass
class Summary:
    #: Counts over **all** jobs, whatever the scope.
    total_jobs: int = 0
    internal_jobs: int = 0
    client_jobs_with_client: int = 0
    client_pending_jobs: int = 0
    #: Counts over the jobs in the chosen scope.
    examined: int = 0
    by_confidence: Counter = field(default_factory=Counter)
    by_category: Counter = field(default_factory=Counter)
    strong_with_sessions: int = 0
    rows_reported: int = 0


@dataclass
class Report:
    rows: list[ReportRow]
    summary: Summary


def build_report(
    *, scope: str = SCOPE_PENDING, include_unmatched: bool = False, facts=None
) -> Report:
    """Classify jobs and collect the report rows. Read-only.

    ``scope`` ``pending`` examines client-pending jobs (client jobs without a client);
    ``all`` examines every job, so jobs that already have a client, and internal
    jobs, are examined too. Rows are sorted deterministically: confidence rank,
    category, job number, id.
    """
    summary = Summary()
    rows: list[ReportRow] = []
    for fact in facts if facts is not None else iter_job_facts():
        kind, client_id = fact["kind"], fact["client_id"]
        pending = kind == JobKind.CLIENT and client_id is None
        summary.total_jobs += 1
        if kind == JobKind.INTERNAL:
            summary.internal_jobs += 1
        elif client_id is None:
            summary.client_pending_jobs += 1
        else:
            summary.client_jobs_with_client += 1
        if scope == SCOPE_PENDING and not pending:
            continue
        summary.examined += 1
        classification = classify(
            fact["job_number"], fact["name"], kind=kind, has_client=client_id is not None
        )
        summary.by_confidence[classification.confidence] += 1
        if classification.confidence == NONE and not include_unmatched:
            continue
        for category in classification.categories:
            summary.by_category[category] += 1
        if classification.confidence == STRONG and fact["has_sessions"]:
            summary.strong_with_sessions += 1
        rows.append(
            ReportRow(
                job_id=fact["id"],
                job_number=fact["job_number"] or "",
                name=fact["name"] or "",
                address=fact["address"] or "",
                site=fact["site"] or "",
                status=fact["status"] or "",
                current_kind=kind,
                client_id=client_id,
                client_name=fact["client__name"] or "",
                has_sessions=bool(fact["has_sessions"]),
                classification=classification,
            )
        )
    rows.sort(key=ReportRow.sort_key)
    summary.rows_reported = len(rows)
    return Report(rows=rows, summary=summary)
