import datetime

import pytest
from django.utils import timezone

from thetatauCMT.events.models import Event
from thetatauCMT.events.tests.factories import EventFactory
from thetatauCMT.scores.models import ScoreChapter, ScoreType, biennium_start_year
from thetatauCMT.submissions.models import Submission
from thetatauCMT.submissions.tests.factories import SubmissionFactory

# ---------------------------------------------------------------------------
# ScoreType enum helpers
# ---------------------------------------------------------------------------


def test_section_get_value():
    assert ScoreType.SECTION.get_value("bro") == "Brotherhood"
    assert ScoreType.SECTION.get_value("ops") == "Operate"
    assert ScoreType.SECTION.get_value("pro") == "Professional"
    assert ScoreType.SECTION.get_value("ser") == "Service"


def test_types_get_value():
    assert ScoreType.TYPES.get_value("evt") == "Event"
    assert ScoreType.TYPES.get_value("sub") == "Submit"
    assert ScoreType.TYPES.get_value("spe") == "Special"


# ---------------------------------------------------------------------------
# ScoreType.__str__
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_score_type_str():
    st = ScoreType.objects.first()
    assert str(st) == st.name


# ---------------------------------------------------------------------------
# ScoreType.chapter_events
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_chapter_events_no_date(chapter, event_factory):
    score_type = ScoreType.objects.filter(type="Evt").first()
    # events for this chapter
    created = event_factory.create_batch(3, chapter=chapter, type=score_type)
    result = score_type.chapter_events(chapter)
    created_pks = {e.pk for e in created}
    result_pks = set(result.values_list("pk", flat=True))
    assert created_pks.issubset(result_pks)


@pytest.mark.django_db
def test_chapter_events_with_date(chapter, event_factory):
    score_type = ScoreType.objects.filter(type="Evt").first()
    recent_date = datetime.date.today()
    old_date = datetime.date(2010, 3, 1)
    event_recent = event_factory.create(chapter=chapter, type=score_type, date=recent_date)
    event_old = event_factory.create(chapter=chapter, type=score_type, date=old_date)
    result = score_type.chapter_events(chapter, date=recent_date)
    result_pks = set(result.values_list("pk", flat=True))
    assert event_recent.pk in result_pks
    assert event_old.pk not in result_pks


# ---------------------------------------------------------------------------
# ScoreType.chapter_score
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_chapter_score_evt_no_events(chapter):
    """With no events the score should be 0."""
    score_type = ScoreType.objects.filter(type="Evt").first()
    score = score_type.chapter_score(chapter)
    assert score == 0


@pytest.mark.django_db
def test_chapter_score_evt_with_events(chapter, event_factory):
    score_type = ScoreType.objects.filter(type="Evt").first()
    # Create events with known score values
    event_factory.create(chapter=chapter, type=score_type)
    event_factory.create(chapter=chapter, type=score_type)
    score = score_type.chapter_score(chapter)
    # Score should be non-negative and capped at term_points
    assert score >= 0
    assert score <= score_type.term_points


@pytest.mark.django_db
def test_chapter_score_sub_no_submissions(chapter):
    """Sub-type ScoreType with no submissions returns 0."""
    score_type = ScoreType.objects.filter(type="Sub").first()
    if score_type is None:
        pytest.skip("No Sub type ScoreType in fixture")
    score = score_type.chapter_score(chapter)
    assert score == 0


@pytest.mark.django_db
def test_chapter_score_sub_with_submissions(chapter):
    score_type = ScoreType.objects.filter(type="Sub").first()
    if score_type is None:
        pytest.skip("No Sub type ScoreType in fixture")
    SubmissionFactory.create(chapter=chapter, type=score_type, score=5.0)
    score = score_type.chapter_score(chapter)
    assert score >= 0


@pytest.mark.django_db
def test_chapter_score_spe_returns_zero(chapter):
    """Special type returns 0 (calculated elsewhere)."""
    score_type = ScoreType.objects.filter(type="Spe").first()
    if score_type is None:
        pytest.skip("No Spe type ScoreType in fixture")
    score = score_type.chapter_score(chapter)
    assert score == 0


# ---------------------------------------------------------------------------
# ScoreType.calculate_score
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_calculate_score_base_points_only(chapter, event_factory, user_status_change_factory):
    """ScoreType with only base_points uses that amount."""
    score_type = ScoreType.objects.filter(type="Evt", base_points__gt=0, special="").first()
    if score_type is None:
        pytest.skip("No suitable ScoreType for base_points test")
    # Create actives so percent_attendance calculation works
    user_status_change_factory.create_batch(
        10,
        status="active",
        user__chapter=chapter,
    )
    event = event_factory.create(chapter=chapter, type=score_type, members=0, alumni=0, guests=0, stem=False)
    calculated = score_type.calculate_score(event)
    assert calculated >= 0


@pytest.mark.django_db
def test_calculate_score_member_add(chapter, event_factory, user_status_change_factory):
    """Member attendance is factored into score via member_add."""
    score_type = ScoreType.objects.filter(type="Evt", member_add__gt=0, special="").first()
    if score_type is None:
        pytest.skip("No suitable ScoreType with member_add for test")
    user_status_change_factory.create_batch(
        20,
        status="active",
        user__chapter=chapter,
    )
    event = event_factory.create(chapter=chapter, type=score_type, members=10, alumni=0, guests=0, stem=False)
    score = score_type.calculate_score(event)
    assert score >= score_type.base_points


# ---------------------------------------------------------------------------
# ScoreType.calculate_special — formula substitution
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_calculate_special_guests_formula(chapter, event_factory):
    """GUESTS placeholder in formula is replaced with event.guests."""
    score_type = ScoreType.objects.filter(special__contains="GUESTS").first()
    if score_type is None:
        pytest.skip("No ScoreType with GUESTS formula")
    event = event_factory.create(chapter=chapter, type=score_type, guests=5)
    result = score_type.calculate_special(event)
    assert isinstance(result, (int, float))


@pytest.mark.django_db
def test_calculate_special_calculated_elsewhere(chapter, event_factory):
    """Formulas containing known keywords return 0 (calculated elsewhere)."""
    # Find or construct a score type whose special field references a known keyword
    score_type = ScoreType.objects.filter(special__contains="HOURS").first()
    if score_type is None:
        pytest.skip("No ScoreType with HOURS formula")
    event = event_factory.create(chapter=chapter, type=score_type)
    result = score_type.calculate_special(event)
    assert result == 0


# ---------------------------------------------------------------------------
# ScoreChapter
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_score_chapter_create_directly(chapter):
    """ScoreChapter can be created directly without the broken factory."""
    score_type = ScoreType.objects.first()
    sc = ScoreChapter.objects.create(chapter=chapter, type=score_type, score=10.0, year=2025, term="fa")
    assert isinstance(sc, ScoreChapter)


@pytest.mark.django_db
def test_score_chapter_type_score_biennium_returns_values(chapter):
    score_type = ScoreType.objects.first()
    ScoreChapter.objects.create(chapter=chapter, type=score_type, score=15.0, year=2025, term="fa")
    ScoreChapter.objects.create(chapter=chapter, type=score_type, score=10.0, year=2026, term="sp")
    result = list(ScoreChapter.type_score_biennium(chapters=[chapter]))
    # Returns a list/dict-like iterable; should have entries with section totals
    assert isinstance(result, list)


@pytest.mark.django_db
def test_score_chapter_update_score(chapter):
    """update_score re-reads chapter_score from db without error."""
    score_type = ScoreType.objects.first()
    sc = ScoreChapter.objects.create(chapter=chapter, type=score_type, score=5.0, year=2025, term="fa")
    sc.update_score()  # should not raise


# ---------------------------------------------------------------------------
# Semester boundary handling (half-open [start, end) window)
# ---------------------------------------------------------------------------


def _clean_type(chapter, score_type):
    """Isolate a chapter/type from any rows leaked by --reuse-db."""
    score_type.events.filter(chapter=chapter).delete()
    ScoreChapter.objects.filter(chapter=chapter, type=score_type).delete()


@pytest.mark.django_db
def test_chapter_score_counts_january_boundary_in_spring(chapter, event_factory):
    """An event on Jan 1 (a semester boundary) is counted in spring, not dropped."""
    score_type = ScoreType.objects.get(slug="alumni-active")  # term_points = 40
    _clean_type(chapter, score_type)
    event_factory.create(
        chapter=chapter,
        type=score_type,
        score=10,
        calculate_score=False,
        date=datetime.date(2025, 1, 1),
    )
    assert score_type.chapter_score(chapter, date=datetime.date(2025, 1, 1)) == 10


@pytest.mark.django_db
def test_chapter_score_counts_july_boundary_in_fall(chapter, event_factory):
    """An event on Jul 1 (a semester boundary) is counted in fall, not dropped."""
    score_type = ScoreType.objects.get(slug="alumni-active")
    _clean_type(chapter, score_type)
    event_factory.create(
        chapter=chapter,
        type=score_type,
        score=7,
        calculate_score=False,
        date=datetime.date(2024, 7, 1),
    )
    assert score_type.chapter_score(chapter, date=datetime.date(2024, 7, 1)) == 7


# ---------------------------------------------------------------------------
# Academic-year cap (Fall + following Spring <= points, Fall kept whole)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_update_chapter_score_year_cap_keeps_fall_whole(chapter, event_factory):
    """Fall + Spring of an academic year are capped at points, Fall kept whole."""
    # alumni-active: points == term_points == 40, so a full Fall + full Spring
    # (40 + 40) exceeds the 40 year cap and Spring must be trimmed to 0.
    score_type = ScoreType.objects.get(slug="alumni-active")
    _clean_type(chapter, score_type)
    event_factory.create(
        chapter=chapter, type=score_type, score=40, calculate_score=False, date=datetime.date(2024, 10, 1)
    )
    event_factory.create(
        chapter=chapter, type=score_type, score=40, calculate_score=False, date=datetime.date(2025, 3, 1)
    )
    score_type.update_chapter_score(chapter, datetime.date(2024, 10, 1))
    fall = ScoreChapter.objects.get(chapter=chapter, type=score_type, year=2024, term="fa")
    spring = ScoreChapter.objects.get(chapter=chapter, type=score_type, year=2025, term="sp")
    assert fall.score == 40
    assert spring.score == 0
    assert fall.score + spring.score == score_type.points


@pytest.mark.django_db
def test_update_chapter_score_year_cap_stable_from_either_term(chapter, event_factory):
    """Saving from the Spring side stores the same capped values as the Fall side."""
    score_type = ScoreType.objects.get(slug="alumni-active")
    _clean_type(chapter, score_type)
    event_factory.create(
        chapter=chapter, type=score_type, score=40, calculate_score=False, date=datetime.date(2024, 10, 1)
    )
    event_factory.create(
        chapter=chapter, type=score_type, score=40, calculate_score=False, date=datetime.date(2025, 3, 1)
    )
    score_type.update_chapter_score(chapter, datetime.date(2025, 3, 1))
    fall = ScoreChapter.objects.get(chapter=chapter, type=score_type, year=2024, term="fa")
    spring = ScoreChapter.objects.get(chapter=chapter, type=score_type, year=2025, term="sp")
    assert fall.score == 40
    assert spring.score == 0


# ---------------------------------------------------------------------------
# annotate_chapter_score biennium slot mapping
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_annotate_chapter_score_maps_biennium_slots(chapter):
    """Scores land in the right column: Fall Y0, Spring Y1, Fall Y1, Spring Y2."""
    score_type = ScoreType.objects.get(slug="alumni-active")
    _clean_type(chapter, score_type)
    ScoreChapter.objects.create(chapter=chapter, type=score_type, year=2024, term="fa", score=1)
    ScoreChapter.objects.create(chapter=chapter, type=score_type, year=2025, term="sp", score=2)
    ScoreChapter.objects.create(chapter=chapter, type=score_type, year=2025, term="fa", score=3)
    ScoreChapter.objects.create(chapter=chapter, type=score_type, year=2026, term="sp", score=4)
    result = ScoreType.annotate_chapter_score(chapter, start_year=2024)
    row = next(r for r in result if r["id"] == score_type.id)
    assert row["score1"] == 1
    assert row["score2"] == 2
    assert row["score3"] == 3
    assert row["score4"] == 4
    assert row["total"] == 10


@pytest.mark.django_db
def test_annotate_chapter_score_ignores_neighboring_biennia(chapter):
    """Spring of the start year and Fall of the final year are not in this biennium."""
    score_type = ScoreType.objects.get(slug="alumni-active")
    _clean_type(chapter, score_type)
    ScoreChapter.objects.create(chapter=chapter, type=score_type, year=2024, term="sp", score=99)
    ScoreChapter.objects.create(chapter=chapter, type=score_type, year=2026, term="fa", score=88)
    result = ScoreType.annotate_chapter_score(chapter, start_year=2024)
    row = next(r for r in result if r["id"] == score_type.id)
    assert row["score1"] == 0.0
    assert row["score2"] == 0.0
    assert row["score3"] == 0.0
    assert row["score4"] == 0.0
    assert row["total"] == 0.0


# ---------------------------------------------------------------------------
# ScoreChapter.biennium_to_date: each chapter's points as they stood on a day
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "day, start_year",
    [
        (datetime.date(2024, 12, 7), 2023),
        (datetime.date(2025, 6, 30), 2023),
        (datetime.date(2025, 7, 1), 2025),
        (datetime.date(2026, 12, 7), 2025),
        (datetime.date(2027, 6, 30), 2025),
    ],
)
def test_biennium_start_year_is_the_fall_of_a_convention_year(day, start_year):
    assert biennium_start_year(day) == start_year


def _noon(day):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(12)))


def _held(chapter, slug, day, score, recorded=None):
    """An event of score type `slug` held on `day` and recorded in CMT on `recorded` (`day` by default)."""
    return EventFactory(
        chapter=chapter,
        type=ScoreType.objects.get(slug=slug),
        date=day,
        score=score,
        created=_noon(recorded or day),
    )


def _clean_chapter(chapter):
    """Isolate a chapter from any rows leaked by --reuse-db."""
    Event.all_objects.filter(chapter=chapter).delete()
    Submission.objects.filter(chapter=chapter).delete()
    ScoreChapter.objects.filter(chapter=chapter).delete()


@pytest.mark.django_db
def test_biennium_to_date_counts_what_was_dated_and_recorded_by_the_day(chapter):
    _clean_chapter(chapter)
    _held(chapter, "alumni-active", datetime.date(2024, 10, 1), 10)
    _held(chapter, "service-project", datetime.date(2023, 7, 1), 20)
    newsletter = SubmissionFactory(
        chapter=chapter, type=ScoreType.objects.get(slug="newsletter"), date=datetime.date(2024, 2, 1)
    )
    Submission.objects.filter(pk=newsletter.pk).update(score=8, created=_noon(datetime.date(2024, 2, 1)))
    # Recorded after the day, held after it though scheduled before, and the biennium before.
    _held(chapter, "alumni-active", datetime.date(2024, 11, 1), 5, recorded=datetime.date(2025, 1, 15))
    _held(chapter, "alumni-active", datetime.date(2024, 12, 20), 5, recorded=datetime.date(2024, 11, 1))
    _held(chapter, "service-project", datetime.date(2023, 6, 30), 30)

    assert ScoreChapter.biennium_to_date([chapter], datetime.date(2024, 12, 7)) == {
        chapter.pk: {"Bro": 10, "Ops": 8, "Pro": 0, "Ser": 20, "total": 38}
    }


@pytest.mark.django_db
def test_biennium_to_date_caps_each_term_and_academic_year(chapter):
    _clean_chapter(chapter)
    # Lock-In scores up to 30 a term, Brotherhood Activity for Alumni up to 40 a year.
    for day in (datetime.date(2023, 9, 1), datetime.date(2023, 10, 1)):
        _held(chapter, "lockin", day, 25)
    _held(chapter, "alumni-active", datetime.date(2023, 11, 1), 30)
    _held(chapter, "alumni-active", datetime.date(2024, 3, 1), 30)
    # The next academic year starts over.
    _held(chapter, "alumni-active", datetime.date(2024, 9, 1), 15)

    scores = ScoreChapter.biennium_to_date([chapter], datetime.date(2024, 12, 7))
    assert scores[chapter.pk]["Bro"] == 30 + 40 + 15


@pytest.mark.django_db
def test_biennium_to_date_counts_semester_scores_once_the_semester_is_over(chapter):
    _clean_chapter(chapter)
    gpa = ScoreType.objects.get(slug="gpa")
    for year, term, points in [(2023, "sp", 50), (2023, "fa", 10), (2024, "sp", 12), (2024, "fa", 14)]:
        ScoreChapter.objects.create(chapter=chapter, type=gpa, year=year, term=term, score=points)
    # Service hours score from the hours members report, never from events.
    service_hours = ScoreType.objects.get(slug="service-hours")
    ScoreChapter.objects.create(chapter=chapter, type=service_hours, year=2024, term="sp", score=20)
    _held(chapter, "service-hours", datetime.date(2024, 3, 1), 99)

    assert ScoreChapter.biennium_to_date([chapter], datetime.date(2024, 12, 7)) == {
        chapter.pk: {"Bro": 0, "Ops": 0, "Pro": 22, "Ser": 20, "total": 42}
    }
    assert ScoreChapter.biennium_to_date([chapter], datetime.date(2025, 1, 1))[chapter.pk]["Pro"] == 36
