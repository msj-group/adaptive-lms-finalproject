"""Recognize the official Empower video and worksheet for the same unit."""
import re

_RESOURCE = re.compile(
    r"Empower (?P<edition>Starter|Pre-Intermediate) "
    r"(?P<resource>Documentary Video|Video Acti(?:vity|vty) Sheet) "
    r"Unit (?P<unit>\d{2})\.(?P<extension>mp4|pdf)",
    re.I,
)


def documentary_resource(category, filename):
    match = _RESOURCE.fullmatch(filename or "")
    if match is None:
        return None
    resource = match["resource"].casefold()
    extension = match["extension"].casefold()
    if category == "video" and resource == "documentary video" and extension == "mp4":
        kind = "video"
    elif category == "document" and resource.startswith("video acti") and extension == "pdf":
        kind = "worksheet"
    else:
        return None
    return match["edition"].casefold(), match["unit"], kind
