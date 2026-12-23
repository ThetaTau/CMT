from django.conf import settings
from storages.backends.gcloud import GoogleCloudStorage


class StaticRootGoogleCloudStorage(GoogleCloudStorage):
    location = "static"
    default_acl = "publicRead"


class MediaRootGoogleCloudStorage(GoogleCloudStorage):
    location = "media"
    file_overwrite = False


class PrivatePrefixGoogleCloudStorage(GoogleCloudStorage):
    private_acl = "projectPrivate"

    def get_object_parameters(self, name):
        parameters = super().get_object_parameters(name)
        if name.startswith(tuple(settings.PRIVATE_MEDIA_PREFIXES)):
            parameters["acl"] = self.private_acl
        return parameters
