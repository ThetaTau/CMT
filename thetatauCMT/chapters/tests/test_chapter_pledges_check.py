"""Tests for chapters/management/commands/chapter_pledges_check.py."""

import datetime

import pytest
from django.core import mail
from django.core.management import call_command

from thetatauCMT.chapters.tests.factories import ChapterFactory
from thetatauCMT.users.tests.factories import UserFactory, UserStatusChangeFactory

NOT_INITIATED = "have not been initiated after 6 months"
NO_NEW_PNMS = "potential new members in the last 8 months"


def _add_pnm_since_300_days_ago(chapter):
    today = datetime.date.today()
    UserStatusChangeFactory(
        user=UserFactory(chapter=chapter, name="Pat Pending"),
        status="pnm",
        start=today - datetime.timedelta(days=300),
        end=today + datetime.timedelta(days=300),
    )


def _run_and_get_html(chapter):
    call_command("chapter_pledges_check", "-override", "-chapter", chapter.slug)
    return "\n".join(content for message in mail.outbox for content, _ in message.alternatives)


@pytest.mark.django_db
def test_chapter_is_warned_about_pnms_not_initiated_after_6_months():
    chapter = ChapterFactory(name="alpha", candidate_chapter=False)
    _add_pnm_since_300_days_ago(chapter)

    html = _run_and_get_html(chapter)

    assert NOT_INITIATED in html
    assert "Pat Pending" in html


@pytest.mark.django_db
def test_candidate_chapter_is_not_warned_about_pnms_not_initiated():
    chapter = ChapterFactory(name="beta", candidate_chapter=True)
    _add_pnm_since_300_days_ago(chapter)

    html = _run_and_get_html(chapter)

    assert NOT_INITIATED not in html
    assert "Pat Pending" not in html
    # Only the 6-month warning is off; the 8-month "no new PNMs" reminder still goes out.
    assert NO_NEW_PNMS in html
