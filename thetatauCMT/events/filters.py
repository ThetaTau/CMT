# filters.py
import django_filters
from django import forms
from django.db.models import Q

from core.filters import DateRangeFilter, DynamicScopeFilterSetMixin
from thetatauCMT.chapters.models import Chapter
from thetatauCMT.regions.models import Region
from thetatauCMT.scores.models import ScoreType

from .models import Event, Picture


class EventListFilter(django_filters.FilterSet):
    name = django_filters.CharFilter(lookup_expr="icontains")
    date = DateRangeFilter(field_name="date")
    type = django_filters.ModelChoiceFilter(queryset=ScoreType.objects.filter(type="Evt").all())
    is_public = django_filters.ChoiceFilter(
        label="Open to Other Chapters",
        choices=((True, "Open to other chapters"), (False, "Chapter only")),
        method="filter_is_public",
    )

    class Meta:
        model = Event
        fields = [
            "name",
            "date",
            "type",
        ]
        order_by = ["date"]

    def __init__(self, *args, **kwargs):
        natoff = kwargs.get("natoff", False)
        if natoff:
            kwargs.pop("natoff")
            self.base_filters["region"] = django_filters.ChoiceFilter(
                label="Region",
                choices=Region.region_choices(),
                method="filter_region",
            )
            self.base_filters["chapter"] = django_filters.ChoiceFilter(
                label="Chapter",
                choices=Chapter.chapter_choices(),
                method="filter_chapter",
            )
            self.base_filters["is_national"] = django_filters.ChoiceFilter(
                label="National",
                choices=((True, "National"), (False, "Not national")),
                method="filter_is_national",
            )
            self.base_filters["pictures"] = django_filters.ChoiceFilter(
                label="Pictures",
                choices=((True, "1+"), (False, "None")),
                method="filter_pictures",
            )
        super().__init__(*args, **kwargs)

    def filter_region(self, queryset, field_name, value):
        if value == "national":
            return queryset
        elif value == "candidate_chapter":
            queryset = queryset.filter(chapter__candidate_chapter=True)
        else:
            queryset = queryset.filter(chapter__region__slug=value)
        return queryset

    def filter_chapter(self, queryset, field_name, value):
        if value:
            queryset = queryset.filter(chapter__slug=value)
        return queryset

    def filter_is_public(self, queryset, field_name, value):
        if value == "True":
            queryset = queryset.filter(is_public=True)
        elif value == "False":
            queryset = queryset.filter(is_public=False)
        return queryset

    def filter_is_national(self, queryset, field_name, value):
        if value == "True":
            queryset = queryset.filter(is_national=True)
        elif value == "False":
            queryset = queryset.filter(is_national=False)
        return queryset

    def filter_pictures(self, queryset, field_name, value):
        if value == "True":
            queryset = queryset.filter(pictures__isnull=False).distinct()
        elif value == "False":
            queryset = queryset.filter(pictures__isnull=True)
        return queryset


class PhotoReviewFilter(DynamicScopeFilterSetMixin, django_filters.FilterSet):
    """The National Officers' photo review grid."""

    q = django_filters.CharFilter(label="Search", method="filter_q")
    region = django_filters.ChoiceFilter(label="Region", empty_label="All regions", method="filter_region")
    chapter = django_filters.ChoiceFilter(
        label="Chapter", empty_label="All chapters", field_name="event__chapter__slug"
    )
    date_from = django_filters.DateFilter(
        label="Event from", field_name="event__date", lookup_expr="gte", widget=forms.DateInput(attrs={"type": "date"})
    )
    date_to = django_filters.DateFilter(
        label="Event to", field_name="event__date", lookup_expr="lte", widget=forms.DateInput(attrs={"type": "date"})
    )
    event = django_filters.NumberFilter(field_name="event", widget=forms.HiddenInput)

    class Meta:
        model = Picture
        fields = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # "All regions" already covers everything, so "national" picks the national events.
        region = self.filters["region"]
        region.extra["choices"] = [
            (value, "National events" if value == "national" else label) for value, label in region.extra["choices"]
        ]
        for field in self.form.fields.values():
            css = (
                "form-select form-select-sm"
                if isinstance(field.widget, forms.Select)
                else "form-control form-control-sm"
            )
            field.widget.attrs.setdefault("class", css)
        self.form.fields["q"].widget.attrs.setdefault("placeholder", "Event name or description")

    def filter_q(self, queryset, name, value):
        return queryset.filter(Q(event__name__icontains=value) | Q(description__icontains=value))

    def filter_region(self, queryset, name, value):
        if value == "national":
            return queryset.filter(event__chapter__isnull=True)
        if value == "candidate_chapter":
            return queryset.filter(event__chapter__candidate_chapter=True)
        if value:
            return queryset.filter(event__chapter__region__slug=value)
        return queryset
