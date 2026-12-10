"""Shared display policy; stored files, outcomes and notifications stay native."""
import re

from flask import get_flashed_messages


def visible_flash_messages(with_categories=False, category_filter=()):
    """Consume routine acknowledgements without rendering banners or popups."""
    def redundant(category, message):
        text = str(message).lower()
        return category == "success" or (category == "info" and
            any(word in text for word in ("already", "unchanged", "no changes")) and
            not any(word in text for word in ("final", "cannot", "must", "required")))

    messages = [(category, message) for category, message in
                get_flashed_messages(with_categories=True, category_filter=category_filter)
                if not redundant(category, message)]
    return messages if with_categories else [message for _, message in messages]


_MEDIA_SUFFIX = re.compile(r"\.(?:mp3|mp4|m4a|m4v|wav|ogg|oga|ogv|opus|webm|mov|aac|flac)\s*$", re.I)
_EMPOWER_PREFIX = re.compile(r"^Empower (?:Starter|Pre-Intermediate) ", re.I)
_EMPOWER_LABELS = (
    (r"Class Audio Track (\d{2})-(\d{2})", "Class audio · {0}.{1}"),
    (r"Workbook Audio Track (\d{2})-(\d{2})", "Workbook audio · {0}.{1}"),
    (r"Class Video Unit (\d{2}) Part (\d+)", "Class video · Unit {0} · Part {1}"),
    (r"Documentary Video Unit (\d{2})", "Documentary video · Unit {0}"),
    (r"Video Acti(?:vity|vty) Sheet Unit (\d{2})(?:\.pdf)?", "Video worksheet · Unit {0}"),
)
_LEGACY_STARTER_VIDEO = re.compile(r"empower-a1-starter-sb-(\d{1,2})-vkvideodownload(?: \d+)?", re.I)
_WORKBOOK_VIDEO = re.compile(r"(?:Workbook Video |Vox pop video · )(\d{1,2})([a-c])", re.I)


def media_label(value):
    """Format the imported Empower titles consistently for both readers."""
    text = _MEDIA_SUFFIX.sub("", str(value or "")).strip()
    legacy = _LEGACY_STARTER_VIDEO.fullmatch(text)
    if legacy:
        return f"Supplementary video · Unit {int(legacy[1]):02d}"
    prefix = _EMPOWER_PREFIX.match(text)
    name = text[prefix.end():] if prefix else text
    if prefix:
        for pattern, label in _EMPOWER_LABELS:
            if match := re.fullmatch(pattern, name, flags=re.I):
                return label.format(*match.groups())
    if prefix or name.startswith("Vox pop video · "):
        if match := _WORKBOOK_VIDEO.fullmatch(name):
            return f"Workbook video · Unit {int(match[1]):02d} · Part {match[2].upper()}"
    return text
