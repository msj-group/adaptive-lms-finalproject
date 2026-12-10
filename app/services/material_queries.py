"""Query-only helpers for Lesson-owned Materials (M12).

Flask-independent: no ``request`` / ``flash`` / route decorators -- plain
functions over the ORM, mirroring ``app/services/unit_queries.py``
(active/archived Materials follow the *same* active-only-ordering,
skip-archived-on-move pattern as M10 Units -- not the M11 Lesson
draft/published pattern, where every sibling participates in ordering).
Nothing here takes a lock or writes; the Teacher write path in
``app/blueprints/teacher/materials.py`` does the locking and re-checks
these against the locked rows.
"""

from collections import defaultdict

from sqlalchemy import func
from sqlalchemy.orm import aliased, joinedload

from app.extensions import db
from app.models import AcademicStatus, LessonStatus, Material, MaterialKind
from app.services.material_content import sanitize_rich_text_html


def material_origins(lesson, materials):
    """Derive shared ownership; prove same-Course lineage for Group copies."""
    from app.models import Lesson, Unit
    from app.models.teaching_asset import GroupMaterialSource

    if lesson.unit.course_id is not None:
        return {m.id: "course" for m in materials}
    source = aliased(Material)
    ids = [m.id for m in materials]
    originals = set()
    if ids:
        originals = {row[0] for row in db.session.query(GroupMaterialSource.material_id)
            .join(source, source.id == GroupMaterialSource.course_material_id)
            .join(Lesson, Lesson.id == source.lesson_id).join(Unit, Unit.id == Lesson.unit_id)
            .filter(GroupMaterialSource.material_id.in_(ids),
                    Unit.course_id == lesson.unit.group.course_id).all()}
    return {m.id: "course" if m.id in originals else "teacher" for m in materials}

_ACTIVE = AcademicStatus.ACTIVE.value
_RICH_TEXT = MaterialKind.RICH_TEXT.value
_EXTERNAL_LINK = MaterialKind.EXTERNAL_LINK.value
_FILE = MaterialKind.FILE.value
_PUBLISHED = LessonStatus.PUBLISHED.value


def next_material_display_order(lesson_id):
    """The ``display_order`` a newly created or reactivated Material
    should take: strictly after the Lesson's current highest order
    (active and archived), or ``1`` for the first Material --
    ``display_order`` is positive (``>= 1``), never ``0``. Gaps are
    acceptable, so this never renumbers existing rows.
    """
    highest = (
        db.session.query(func.max(Material.display_order))
        .filter(Material.lesson_id == lesson_id)
        .scalar()
    )
    return 1 if highest is None else highest + 1


def active_materials_ordered(lesson_id):
    """Every ACTIVE Material of the Lesson in display order
    (``display_order`` then ``id`` as a stable tie-break). Archived
    Materials are excluded -- they do not participate in active
    reordering."""
    return (
        Material.query.filter_by(lesson_id=lesson_id, status=_ACTIVE)
        .options(joinedload(Material.uploaded_file))
        .order_by(Material.display_order, Material.id)
        .all()
    )


def archived_materials_ordered(lesson_id):
    """Every ARCHIVED Material of the Lesson, in their stored order."""
    return (
        Material.query.filter(Material.lesson_id == lesson_id, Material.status != _ACTIVE)
        .options(joinedload(Material.uploaded_file))
        .order_by(Material.display_order, Material.id)
        .all()
    )


def material_by_nonce(creation_nonce):
    """The Material created by a given signed-token nonce, or ``None``.
    Used to resolve an ordinary or concurrent replay of a create request
    to the single already-created Material (Part M12 section 7)."""
    return Material.query.filter_by(creation_nonce=creation_nonce).first()


def _teacher_material_row(material):
    """Plain presentation dict for one Material on the Teacher list page
    -- public identifiers only, no internal id, no storage key/path."""
    row = {
        "public_id": material.public_id,
        "title": material.title,
        "kind": material.kind,
        "status": material.status,
    }
    if material.kind == _RICH_TEXT:
        # The Course Studio reader receives only freshly sanitized display HTML.
        row["content_html"] = sanitize_rich_text_html(material.content_html) or ""
    elif material.kind == _EXTERNAL_LINK:
        row["external_url"] = material.external_url
    elif material.kind == _FILE:
        uploaded = material.uploaded_file
        row["category"] = uploaded.category
        row["extension"] = uploaded.extension
        row["original_filename"] = uploaded.original_filename
        row["byte_size"] = uploaded.byte_size
    return row


def teacher_lesson_materials_view(group, unit, lesson):
    """Plain, eager-loaded presentation data for the Teacher materials
    list page (Part M12 review finding 6): a context dict of display
    strings + public ids, plus the active and archived Materials each as
    plain dicts. The template navigates **no** ORM relationship.

    Bounded query count regardless of Material count: the ancestor
    strings come from the already-eager-loaded ``group`` (M10/M11
    ``_teacher_group_or_404`` joinedloads course/level/term), and the two
    Material lists are one query each (``uploaded_file`` joined in).
    """
    context = {
        "group_name": group.name,
        "group_public_id": group.public_id,
        "unit_title": unit.title,
        "unit_public_id": unit.public_id,
        "unit_active": unit.status == _ACTIVE,
        "lesson_title": lesson.title,
        "lesson_public_id": lesson.public_id,
        "lesson_published": lesson.status == _PUBLISHED,
        "course_title": group.course.title,
        "level_name": group.course.level.name,
        "term_name": group.academic_term.name,
    }
    active_rows, archived_rows = active_materials_ordered(lesson.id), archived_materials_ordered(lesson.id)
    origins = material_origins(lesson, active_rows + archived_rows)
    active = [dict(_teacher_material_row(m), origin=origins[m.id]) for m in active_rows]
    archived = [dict(_teacher_material_row(m), origin=origins[m.id]) for m in archived_rows]
    return context, active, archived


def student_visible_materials(lesson_id, group_id=None):
    """The active Materials of an **already-authorized** Lesson, as plain
    view dicts for the Student Lesson page -- one batched, eager-loaded
    query, never one query per Material.

    Rich text is re-sanitised here (defense in depth, Part M12 section 8)
    immediately before being handed to the template, which is the only
    place allowed to mark it safe HTML. No Teacher identity and no
    internal numeric id ever appears in the returned dicts.
    """
    from app.models import Lesson
    lesson = db.session.get(Lesson, lesson_id)
    if group_id is not None:
        return student_unit_materials([lesson], group_id).get(lesson_id, [])
    materials = active_materials_ordered(lesson_id)
    origins = material_origins(lesson, materials)
    return [_student_material_row(material, origins[material.id]) for material in materials]


def student_unit_materials(lessons, group_id):
    """Fetch materials once for the authorized lessons of the same Unit."""
    from app.services.curriculum_visibility import material_is_released

    materials = (Material.query.options(joinedload(Material.uploaded_file))
        .filter(Material.lesson_id.in_([lesson.id for lesson in lessons]), Material.status == _ACTIVE,
                material_is_released(group_id))
        .order_by(Material.lesson_id, Material.display_order, Material.id).all())
    origins = material_origins(lessons[0], materials)
    result = defaultdict(list)
    for material in materials:
        result[material.lesson_id].append(_student_material_row(material, origins[material.id]))
    return result


def _student_material_row(material, origin):
    item = {"public_id": material.public_id, "title": material.title, "kind": material.kind,
            "origin": origin, "pin_page": material.pin_page, "pin_x": material.pin_x,
            "pin_y": material.pin_y, "pin_show_name": material.pin_show_name}
    if material.kind == _RICH_TEXT:
        item["content_html"] = sanitize_rich_text_html(material.content_html) or ""
    elif material.kind == _EXTERNAL_LINK:
        item["external_url"] = material.external_url
    elif material.kind == _FILE:
        uploaded = material.uploaded_file
        item.update(category=uploaded.category, extension=uploaded.extension, content_type=uploaded.content_type,
                    original_filename=uploaded.original_filename, byte_size=uploaded.byte_size, file_sha256=uploaded.sha256)
    return item
