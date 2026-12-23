import ast
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command

from thetatauCMT.forms.models import (
    get_chapter_exclusions_upload_path,
    get_discipline_upload_path,
    get_premature_alumn_upload_path,
    get_resign_upload_path,
)
from thetatauCMT.nominations.models import get_appointment_letter_path, get_denial_letter_path
from thetatauCMT.notes.models import get_upload_path as get_note_upload_path
from thetatauCMT.transitions.models import get_attachment_upload_path
from thetatauCMT.utils.storages import PrivatePrefixGoogleCloudStorage

COMMAND = "thetatauCMT.configs.management.commands.secure_private_media"


@pytest.fixture
def storage():
    storage = PrivatePrefixGoogleCloudStorage(bucket_name="test-bucket", default_acl="publicRead")
    storage._bucket = mock.MagicMock()
    blob = storage._bucket.blob.return_value
    blob.public_url = "https://public.example/file"
    blob.generate_signed_url.return_value = "https://signed.example/file"
    return storage


def _instance():
    chapter = SimpleNamespace(slug="beta")
    created = mock.Mock()
    created.strftime.return_value = "20261223"
    return SimpleNamespace(
        pk=7,
        chapter=chapter,
        user=SimpleNamespace(id=42, chapter=chapter),
        report=SimpleNamespace(pk=3, chapter=chapter),
        created=created,
    )


@pytest.mark.parametrize(
    "upload_to",
    [
        get_appointment_letter_path,
        get_attachment_upload_path,
        get_chapter_exclusions_upload_path,
        get_denial_letter_path,
        get_discipline_upload_path,
        get_note_upload_path,
        get_premature_alumn_upload_path,
        get_resign_upload_path,
    ],
)
def test_sensitive_upload_paths_get_signed_urls(storage, upload_to):
    name = upload_to(_instance(), "letter.pdf")

    assert storage.url(name) == "https://signed.example/file"


@pytest.mark.parametrize(
    "name",
    ["profile_pictures/2026/12/me.jpg", "submissions/article/beta_a.jpg", "submissions/resignations.pdf"],
)
def test_other_uploads_keep_public_urls(storage, name):
    assert storage.url(name) == "https://public.example/file"


@pytest.mark.parametrize(
    "name, acl",
    [("discipline/beta/42/letter.pdf", "projectPrivate"), ("event-pictures/beta/a.jpg", "publicRead")],
)
def test_save_sets_the_acl(storage, name, acl):
    storage._save(name, ContentFile(b"data"))

    upload = storage._bucket.get_blob.return_value.upload_from_file
    assert upload.call_args.kwargs["predefined_acl"] == acl


def test_private_prefixes_end_with_a_slash():
    assert all(prefix.endswith("/") for prefix in settings.PRIVATE_MEDIA_PREFIXES)


def test_production_uses_the_private_prefix_storage():
    source = Path(settings.ROOT_DIR, "config", "settings", "production.py").read_text(encoding="utf-8")
    values = {
        node.targets[0].id: node.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }

    backend = ast.literal_eval(values["STORAGES"])["default"]["BACKEND"]
    assert backend == "thetatauCMT.utils.storages.PrivatePrefixGoogleCloudStorage"


def _blobs_by_prefix(storage, blobs):
    storage._bucket.list_blobs.side_effect = lambda prefix: [b for b in blobs if b.name.startswith(prefix)]


def _blob(name):
    blob = mock.MagicMock()
    blob.name = name
    return blob


def test_command_closes_only_private_folders(storage):
    letter, photo = _blob("discipline/beta/42/letter.pdf"), _blob("event-pictures/beta/a.jpg")
    _blobs_by_prefix(storage, [letter, photo])

    out = StringIO()
    with mock.patch(f"{COMMAND}.default_storage", storage):
        call_command("secure_private_media", stdout=out)

    letter.acl.save_predefined.assert_called_once_with("projectPrivate")
    photo.acl.save_predefined.assert_not_called()
    assert "Made 1 file(s) private." in out.getvalue()


def test_command_dry_run_changes_nothing(storage):
    letter = _blob("discipline/beta/42/letter.pdf")
    _blobs_by_prefix(storage, [letter])

    out = StringIO()
    with mock.patch(f"{COMMAND}.default_storage", storage):
        call_command("secure_private_media", "--dry-run", stdout=out)

    letter.acl.save_predefined.assert_not_called()
    assert "Would make private: discipline/beta/42/letter.pdf" in out.getvalue()


def test_command_continues_past_a_failure_and_reports_it(storage):
    bad, good = _blob("discipline/beta/1/a.pdf"), _blob("discipline/beta/2/b.pdf")
    bad.acl.save_predefined.side_effect = RuntimeError("denied")
    _blobs_by_prefix(storage, [bad, good])

    with mock.patch(f"{COMMAND}.default_storage", storage), pytest.raises(CommandError, match="1 file"):
        call_command("secure_private_media", stdout=StringIO(), stderr=StringIO())

    good.acl.save_predefined.assert_called_once_with("projectPrivate")


def test_command_refuses_other_storages():
    with pytest.raises(CommandError, match="not PrivatePrefixGoogleCloudStorage"):
        call_command("secure_private_media")
