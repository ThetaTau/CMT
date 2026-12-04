"""Event photos: adding them, what members see, and the National Officers' review."""

from django.db.models import Count, F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from .models import Picture, can_edit_event

# What each review action does, as told back to the National Officer.
REVIEW_ACTIONS = {
    "best": "Marked as a Best Photo candidate.",
    "not_best": "No longer a Best Photo candidate.",
    "hide": "Marked inappropriate. Members no longer see it.",
    "unhide": "No longer marked inappropriate. Members see it again.",
}

# The review page's tabs, in order: (key, label, which photos).
REVIEW_TABS = (
    ("review", "To review", Q(reviewed_at__isnull=True)),
    ("best", "Best Photo candidates", Q(best_photo=True)),
    ("hidden", "Inappropriate", Q(inappropriate=True)),
    ("all", "All photos", Q()),
)
REVIEW_TAB_FILTERS = {key: photos for key, _label, photos in REVIEW_TABS}


def photos_for(event, user, can_edit=None):
    """The event's photos ``user`` may see, oldest first.

    A photo marked inappropriate is hidden from members. Whoever may change the
    event's photos still sees it, with the reason, so they can delete it.
    """
    if can_edit is None:
        can_edit = can_edit_event(user, event)
    photos = event.pictures.order_by("created", "pk")
    if can_edit:
        return photos
    return photos.filter(inappropriate=False)


def add_photos(event, uploads, description):
    """Save each checked upload as a photo of ``event``; returns the new photos."""
    return [Picture.objects.create(event=event, image=upload, description=description) for upload in uploads]


def review_queryset():
    """Every photo of an event that has not been deleted, newest upload first.

    Names come as annotations: loading a User costs a query of its own (its
    ``address_changed`` MonitorField), which would be one more query per photo.
    """
    return (
        Picture.objects.filter(event__deleted=False)
        .select_related("event", "event__chapter")
        .annotate(uploaded_by_name=F("uploaded_by__name"), reviewed_by_name=F("reviewed_by__name"))
        .order_by("-created", "-pk")
    )


def tab_counts(photos):
    """How many of ``photos`` each review tab holds, in one query."""
    counts = {key: Count("pk", filter=condition) for key, condition in REVIEW_TAB_FILTERS.items() if condition}
    return photos.aggregate(all=Count("pk"), **counts)


def review_photo(picture, user, action, reason=""):
    """Apply one review action. A photo cannot be both a Best Photo candidate and inappropriate."""
    if action not in REVIEW_ACTIONS:
        raise ValueError(f"Unknown review action {action!r}")
    if action == "best":
        picture.best_photo = True
        picture.inappropriate = False
        picture.inappropriate_reason = ""
    elif action == "not_best":
        picture.best_photo = False
    elif action == "hide":
        picture.inappropriate = True
        picture.inappropriate_reason = reason.strip()[: Picture._meta.get_field("inappropriate_reason").max_length]
        picture.best_photo = False
    else:
        picture.inappropriate = False
        picture.inappropriate_reason = ""
    picture.reviewed_by = user
    picture.reviewed_at = timezone.now()
    picture.save(
        update_fields=["best_photo", "inappropriate", "inappropriate_reason", "reviewed_by", "reviewed_at", "modified"]
    )
    return picture


def mark_reviewed(photos, user):
    """Record that ``user`` looked at each of ``photos`` nobody had reviewed yet; returns how many."""
    now = timezone.now()
    return photos.filter(reviewed_at__isnull=True).update(reviewed_by=user, reviewed_at=now, modified=now)


def _user_name(picture, field):
    """The name of ``picture.<field>``, from the ``review_queryset`` annotation when there is one."""
    name = getattr(picture, f"{field}_name", None)
    if name is None and getattr(picture, f"{field}_id"):
        name = getattr(picture, field).name
    return name or ""


def review_state(picture):
    """What the review page needs to show a photo; also the answer to a review action."""
    event = picture.event
    reviewed = ""
    if picture.reviewed_at:
        reviewer = _user_name(picture, "reviewed_by") or "a National Officer"
        reviewed = f"Reviewed by {reviewer} on {date_format(timezone.localtime(picture.reviewed_at), 'M j, Y')}"
    return {
        "id": picture.pk,
        "reviewUrl": reverse("events:photo_review_action", args=[picture.pk]),
        "full": picture.image.url if picture.image else "",
        "description": picture.description,
        "event": event.name,
        "eventUrl": event.get_absolute_url(),
        "chapter": event.chapter.name if event.chapter_id else "National",
        "date": date_format(event.date, "M j, Y"),
        "uploadedBy": _user_name(picture, "uploaded_by"),
        "best": picture.best_photo,
        "hidden": picture.inappropriate,
        "reason": picture.inappropriate_reason,
        "reviewed": reviewed,
    }
