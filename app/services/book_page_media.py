"""Read the verified media cues for the exact edition of a course PDF."""
from functools import lru_cache
import json
from pathlib import Path

from app.models import Lesson, Material
from app.services.curriculum_visibility import material_is_released


@lru_cache(maxsize=1)
def _catalogue():
    return json.loads(Path(__file__).with_name("empower_page_media.json").read_text(encoding="utf-8"))


def course_media_pages(document):
    if document is None:
        return {}
    return _catalogue().get(document.uploaded_file.sha256, {})


def _anchor(public_id, rank):
    return public_id if rank == 1 else f"{public_id}-cue-{rank}"


def page_media_pins(pages, numbers, materials):
    pins = {}
    for number in numbers:
        for public_id, checksum, x, y, rank, *alternative in pages.get(str(number), ()):
            row = materials.get(public_id)
            if row is None or row.uploaded_file.sha256 != checksum:
                continue
            pin = dict(public_id=public_id, anchor_id=_anchor(public_id, rank),
                       category=row.uploaded_file.category, original_filename=row.uploaded_file.original_filename,
                       pin_page=number, pin_x=x, pin_y=y)
            if alternative:
                pin["paired_audio"] = _anchor(*alternative[0])
            pins.setdefault(number, []).append(pin)
    return pins


def reviewed_material_files(pages):
    return {public_id: sha for rows in pages.values() for public_id, sha, *_ in rows}


def student_page_media(pages, numbers, outline, group_id, group_public_id):
    if not pages:
        return {}
    lessons = {lesson["public_id"]: unit["public_id"]
               for unit in outline for lesson in unit["lessons"]}
    needed = reviewed_material_files({str(n): pages.get(str(n), ()) for n in numbers})
    if not needed:
        return {}
    from sqlalchemy.orm import contains_eager, joinedload
    rows = (Material.query.join(Lesson).options(contains_eager(Material.lesson), joinedload(Material.uploaded_file))
            .filter(Lesson.public_id.in_(lessons), Material.public_id.in_(tuple(needed)), Material.status == "active",
                    Material.kind == "file", material_is_released(group_id)).all())
    by_id = {row.public_id: row for row in rows}
    pins = page_media_pins(pages, numbers, by_id)
    for page_pins in pins.values():
        for pin in page_pins:
            lesson = by_id[pin["public_id"]].lesson.public_id
            pin["reader_media_args"] = dict(group_public_id=group_public_id,
                unit_public_id=lessons[lesson], lesson_public_id=lesson)
    return pins
