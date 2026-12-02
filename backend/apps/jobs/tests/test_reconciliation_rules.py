"""Classification rules of the advisory job reconciliation report (ADR 012, Phase 2d).

Pure functions: no database. The approved taxonomy is pinned phrase by phrase, so
any change to the reviewed rules is a deliberate, visible test change.
"""

import pytest

from apps.jobs.models import JobKind
from apps.jobs.selectors import reconciliation as rec

CLIENT, INTERNAL = JobKind.CLIENT, JobKind.INTERNAL


def classify(job_number="J-1", name="Roof repair", *, kind=CLIENT, has_client=False):
    return rec.classify(job_number, name, kind=kind, has_client=has_client)


# --- Normalisation ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        ("ADMIN", "admin"),
        ("  Office   Time ", "office time"),
        ("Administración", "administracion"),
        ("CAPACITACIÓN", "capacitacion"),
        ("U-HAUL", "u haul"),
        ("u_haul", "u haul"),
        ("U.Haul/Truck", "u haul truck"),
        ("N/A", "n a"),
        ("(Shop)", "shop"),
        ("-", ""),
        ("😀", ""),
    ],
)
def test_normalize(raw, expected):
    assert rec.normalize(raw) == expected


# --- The approved taxonomy, pinned ---

APPROVED = {
    "admin-office": {
        "admin",
        "administration",
        "administracion",
        "office",
        "office time",
        "oficina",
    },
    "training": {"training", "staff training", "orientation", "entrenamiento", "capacitacion"},
    "demo": {"demo", "demo site", "test", "sandbox"},
    "vehicle": {"u haul", "uhaul", "vehicle", "company vehicle", "truck", "van", "trailer"},
    "premises": {"shop", "yard", "warehouse operations", "warehouse"},
}
ALWAYS_AMBIGUOUS = {"admin-office", "training", "demo"}


def test_the_taxonomy_is_exactly_the_approved_one():
    assert {c.id: {p.text for p in c.phrases} for c in rec.CATEGORIES} == APPROVED
    assert {c.id for c in rec.CATEGORIES if c.always_ambiguous} == ALWAYS_AMBIGUOUS
    assert {p.text for c in rec.CATEGORIES for p in c.phrases if p.possible_only} == {"warehouse"}
    expected = {"n a", "na", "tbd", "unknown", "none"}
    assert expected == rec.PLACEHOLDER_PHRASES


def phrases(*, ambiguous: bool):
    return [(c.id, p) for c in rec.CATEGORIES if c.always_ambiguous is ambiguous for p in c.phrases]


@pytest.mark.parametrize(("category", "phrase"), phrases(ambiguous=False), ids=lambda v: str(v))
def test_every_ordinary_phrase_is_strong_when_exact_and_possible_when_contained(category, phrase):
    exact = classify("J-1", phrase.text)
    contained = classify("J-1", f"north {phrase.text} crew")

    assert exact.categories == (category,)
    assert exact.confidence == (rec.POSSIBLE if phrase.possible_only else rec.STRONG)
    assert exact.suggestion == rec.SUGGEST_INTERNAL
    assert (contained.confidence, contained.suggestion) == (rec.POSSIBLE, rec.SUGGEST_INTERNAL)


@pytest.mark.parametrize(("category", "phrase"), phrases(ambiguous=True), ids=lambda v: str(v))
@pytest.mark.parametrize("field", ["job_number", "name"])
def test_ambiguous_by_design_categories_are_never_an_internal_suggestion(category, phrase, field):
    """admin-office, training and demo: ambiguous even on an exact whole-field match."""
    for text in (phrase.text, f"north {phrase.text} crew", phrase.text.upper()):
        kwargs = {"job_number": text} if field == "job_number" else {"name": text}
        result = classify(**kwargs)

        assert result.categories == (category,)
        assert result.confidence == rec.AMBIGUOUS
        assert result.suggestion == rec.SUGGEST_REVIEW
        assert rec.CATEGORY_BY_ID[category].reason in result.reasons


@pytest.mark.parametrize(
    "text", ["ADMIN", "Office", "Office Time", "Administration", "Administración", "Oficina"]
)
def test_administration_and_office_are_always_ambiguous(text):
    assert classify(name=text).confidence == rec.AMBIGUOUS
    assert classify(job_number=text).confidence == rec.AMBIGUOUS


@pytest.mark.parametrize("text", ["Training", "Staff Training", "Entrenamiento", "Capacitación"])
def test_training_is_always_ambiguous(text):
    assert classify(name=text).confidence == rec.AMBIGUOUS


@pytest.mark.parametrize("text", ["DEMO", "Demo Site", "demo", "Test", "Sandbox"])
def test_demo_is_always_ambiguous(text):
    assert classify(job_number=text).confidence == rec.AMBIGUOUS


# --- Case, whitespace, accents and punctuation ---


@pytest.mark.parametrize(
    "text", ["U-HAUL", "u-haul", "U_Haul", "  U   HAUL  ", "u.haul", "(U-Haul)", "U/HAUL"]
)
def test_case_whitespace_and_punctuation_variants_match(text):
    result = classify(name=text)
    assert (result.categories, result.confidence) == (("vehicle",), rec.STRONG)


def test_accents_are_ignored_both_ways():
    assert classify(name="ADMINISTRACIÓN").categories == ("admin-office",)
    assert classify(name="administracion").categories == ("admin-office",)
    assert classify(name="Capacitación").categories == ("training",)


def test_job_number_and_name_are_each_examined_on_their_own():
    result = classify(job_number="SHOP", name="Roof repair")
    assert [(h.field, h.mode) for h in result.hits] == [("job_number", "exact")]
    both = classify(job_number="SHOP", name="Shop")
    assert {h.field for h in both.hits} == {"job_number", "name"}
    assert both.categories == ("premises",)  # one category, not a conflict
    assert both.confidence == rec.STRONG


def test_fields_are_not_joined_so_a_phrase_cannot_span_them():
    assert classify(job_number="company", name="vehicle").confidence == rec.STRONG  # name alone
    assert classify(job_number="u", name="haul").confidence == rec.NONE


# --- False positives: whole words only ---


@pytest.mark.parametrize(
    "name",
    [
        "Badminton Court",
        "Administrator Road Renovation",
        "Officer Park Reno",
        "Vanguard Plaza",
        "Shopping Centre",
        "Yardley Homes",
        "Trucking Depot",
        "Testament Church",
        "Demolition Phase 2",
        "Contested Wall Repair",
        "Orientations Plaza",
        "Vehicles",  # the plural is not listed, so it is not guessed
        "Roof repair",
        "",
    ],
)
def test_partial_words_do_not_match(name):
    assert classify(name=name).confidence == rec.NONE


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("Warehouse fit-out", "premises"),
        ("Truck stop renovation", "vehicle"),
        ("Shopping Mall Shop Unit 4", "premises"),
        ("Training Centre renovation", "training"),
    ],
)
def test_words_inside_real_client_job_names_are_at_most_possible_or_ambiguous(name, category):
    result = classify(name=name)
    assert result.categories == (category,)
    assert result.confidence in (rec.POSSIBLE, rec.AMBIGUOUS)
    assert result.confidence != rec.STRONG


def test_warehouse_alone_is_never_strong_but_warehouse_operations_is():
    assert classify(name="Warehouse").confidence == rec.POSSIBLE
    assert classify(name="Warehouse Operations").confidence == rec.STRONG


# --- Conflicts and counter-evidence ---


def test_several_categories_are_ambiguous_and_listed():
    result = classify(name="Company Vehicle Shop")
    assert result.categories == ("premises", "vehicle")
    assert result.confidence == rec.AMBIGUOUS
    assert any("Several categories" in r for r in result.reasons)


def test_a_category_in_each_field_is_a_conflict():
    result = classify(job_number="SHOP", name="Truck")
    assert (result.categories, result.confidence) == (("premises", "vehicle"), rec.AMBIGUOUS)


def test_an_existing_client_downgrades_a_strong_match_to_ambiguous():
    result = classify(name="Shop", has_client=True)
    assert (result.confidence, result.suggestion) == (rec.AMBIGUOUS, rec.SUGGEST_REVIEW)
    assert "The job already has a client." in result.reasons


@pytest.mark.parametrize(
    "job_number",
    [
        "26-2640-WTR",
        "26-0408",
        "2678-STC",
        "0012-CST",
        "R0713-E",
        "R713-E",
        "CAT 09-26",
        "26-0012-cst",
    ],
)
def test_client_style_job_numbers_downgrade_to_ambiguous(job_number):
    result = classify(job_number, "Shop")
    assert result.confidence == rec.AMBIGUOUS
    assert "The job number looks like a client project number." in result.reasons


@pytest.mark.parametrize("job_number", ["J-100", "SHOP-1", "INT-7", "ADMIN", "2026", "26-2"])
def test_other_job_numbers_are_not_client_style(job_number):
    assert not rec.looks_like_client_number(job_number)


def test_having_no_client_is_never_evidence_of_an_internal_job():
    """Client-pending is a valid state."""
    result = classify("J-100", "Roof repair", kind=CLIENT, has_client=False)
    assert (result.suggestion, result.confidence) == (rec.SUGGEST_NONE, rec.NONE)


# --- Placeholders ---


@pytest.mark.parametrize(
    "text", ["N/A", "n/a", "NA", "N A", "TBD", "Unknown", "none", "-", "?", "???", "😀"]
)
@pytest.mark.parametrize("field", ["job_number", "name"])
def test_placeholders_are_never_internal(text, field):
    kwargs = {"job_number": text} if field == "job_number" else {"name": text}
    result = classify(**kwargs)

    assert result.confidence == rec.PLACEHOLDER
    assert result.suggestion == rec.SUGGEST_REVIEW
    assert result.categories == (rec.PLACEHOLDER_CATEGORY,)


def test_a_placeholder_next_to_a_category_is_ambiguous():
    result = classify("N/A", "Shop")
    assert result.confidence == rec.AMBIGUOUS
    assert "The job number or name also holds a placeholder value." in result.reasons


def test_a_placeholder_word_inside_a_longer_name_is_not_a_placeholder():
    assert classify(name="Unknown soldier memorial").confidence == rec.NONE


# --- Existing internal jobs ---


def test_existing_internal_jobs_are_reported_as_already_internal():
    assert classify(name="Yard", kind=INTERNAL).suggestion == rec.ALREADY_INTERNAL
    assert classify(name="Yard", kind=INTERNAL).confidence == rec.STRONG
    unmatched = classify(name="Anything", kind=INTERNAL)
    assert (unmatched.suggestion, unmatched.confidence) == (rec.ALREADY_INTERNAL, rec.NONE)


# --- Empty and unusual text ---


@pytest.mark.parametrize(
    "value", [None, "", "   ", "\t\n", "\x00\x01", "x" * 10_000, "İstanbul Ofisi", "ÀÉÎÕÜ" * 50]
)
def test_empty_and_unusual_text_is_safe(value):
    result = classify(job_number=value, name=value)
    assert result.confidence in (rec.NONE, rec.PLACEHOLDER)


def test_a_very_long_name_with_a_phrase_still_matches_by_words():
    result = classify(name=("lorem " * 500) + "shop")
    assert result.confidence == rec.POSSIBLE


# --- Report assembly (no database: facts are supplied) ---


def fact(i, number, name, *, kind="client", client_id=None, sessions=False, address="", site=""):
    return {
        "id": i,
        "job_number": number,
        "name": name,
        "address": address,
        "site": site,
        "status": "active",
        "kind": kind,
        "client_id": client_id,
        "client__name": "Acme" if client_id else None,
        "has_sessions": sessions,
    }


def test_address_and_site_are_shown_but_never_matched():
    report = rec.build_report(
        facts=[
            fact(1, "J-1", "Roof repair", address="Office Park Blvd", site="Shop 3"),
            fact(2, "J-2", "Shop", address="1 Main St", site="Main Yard"),
        ],
        include_unmatched=True,
    )
    by_id = {r.job_id: r for r in report.rows}
    assert by_id[1].classification.confidence == rec.NONE
    assert (by_id[1].address, by_id[1].site) == ("Office Park Blvd", "Shop 3")
    assert {h.field for h in by_id[2].classification.hits} == {"name"}


def test_rows_are_sorted_by_confidence_category_number_and_id_whatever_the_input_order():
    facts = [
        fact(5, "N/A", "x"),
        fact(4, "B-2", "Training"),
        fact(3, "a-1", "Truck"),
        fact(2, "J-3", "Shop"),
        fact(1, "J-3", "Shop"),
        fact(6, "A-1", "Truck"),
    ]
    forward = [r.job_id for r in rec.build_report(facts=facts).rows]
    backward = [r.job_id for r in rec.build_report(facts=list(reversed(facts))).rows]

    assert forward == backward == [1, 2, 3, 6, 4, 5]


def test_default_scope_is_client_pending_and_all_includes_the_rest():
    facts = [
        fact(1, "J-1", "Shop"),
        fact(2, "J-2", "Shop", client_id=9),
        fact(3, "J-3", "Yard", kind="internal"),
    ]
    pending = rec.build_report(facts=facts)
    everything = rec.build_report(scope=rec.SCOPE_ALL, facts=facts)

    assert [r.job_id for r in pending.rows] == [1]
    assert pending.summary.examined == 1
    assert (pending.summary.total_jobs, pending.summary.internal_jobs) == (3, 1)
    assert pending.summary.client_jobs_with_client == 1
    assert pending.summary.client_pending_jobs == 1
    assert sorted(r.job_id for r in everything.rows) == [1, 2, 3]
    assert everything.summary.examined == 3


def test_unmatched_jobs_are_listed_only_on_request():
    facts = [fact(1, "J-1", "Roof"), fact(2, "J-2", "Shop")]
    assert [r.job_id for r in rec.build_report(facts=facts).rows] == [2]
    listed = rec.build_report(facts=facts, include_unmatched=True)
    assert [r.job_id for r in listed.rows] == [2, 1]
    assert listed.summary.by_confidence[rec.NONE] == 1


def test_the_explanation_mentions_attendance_when_there_is_some():
    row = rec.build_report(facts=[fact(1, "J-1", "Shop", sessions=True)]).rows[0]
    assert "Reclassifying needs a reason because the job has attendance." in row.explanation()
    quiet = rec.build_report(facts=[fact(1, "J-1", "Shop")]).rows[0]
    assert "attendance" not in quiet.explanation()


# --- CSV cell safety ---


@pytest.mark.parametrize("value", ["=SUM(A1)", "+1", "-1", "@cmd", "\tx", "\rx", "-"])
def test_formula_like_cells_are_neutralised(value):
    assert rec.csv_safe(value) == "'" + value


@pytest.mark.parametrize("value", ["ADMIN", "a=b", "x-y", "", 42, True, None, "'quoted"])
def test_other_cells_are_unchanged(value):
    assert rec.csv_safe(value) == value
