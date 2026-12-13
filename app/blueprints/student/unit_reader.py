"""Compose one continuous Unit using the existing own-Lesson/file guards."""
import re

from flask import abort, current_app, url_for
from app.models.teaching_asset import TeachingAssetPin

from app.services.book_links import book_links, book_reference_targets, book_references
from app.services.book_page_media import course_media_pages, reviewed_material_files, student_page_media
from app.services.documentary_activity import documentary_resource
from app.services.course_pdf import pdf_page_sizes
from app.services.group_memberships import eligible_teacher_names_by_group
from app.services.student_lessons import outline_units, student_unit_lesson_pages
from app.services.unit_progress_tokens import make_unit_progress_token


def unit_reader_context(student_id, group_public_id, unit_public_id, lesson_public_id, book='main', *, actor_public_id):
    authorized = student_unit_lesson_pages(student_id, group_public_id, unit_public_id, book=book)
    primary = authorized.get(lesson_public_id)
    if primary is None:
        abort(404)
    if book == 'workbook':
        from app.blueprints.student.books import workbook_context, _workbook_media
        group, workbook_document, outline, mappings, workbook_allowed = workbook_context(student_id, group_public_id)
        if not mappings.get(lesson_public_id):
            abort(404)
    else:
        outline = outline_units(primary.progress.group_id, student_id)
    unit = next((item for item in outline if item['public_id'] == unit_public_id), None)
    if unit is None:
        abort(404)
    pages = [authorized.get(item['public_id']) for item in unit['lessons']]
    if any(page is None for page in pages):
        abort(404)  # Publication changed during composition; never broaden the page.
    numbers, owners, materials, pins, resources = [], {}, [], {}, {}
    document = primary.view['course_document']
    entry_page = primary.view['page_start'] if document else None
    entry_material = next((item['public_id'] for item in primary.view['materials']), None)
    for page in pages:
        lesson_id = page.progress.lesson_public_id
        args = dict(group_public_id=group_public_id, unit_public_id=unit_public_id, lesson_public_id=lesson_id)
        if page.view['course_document'] and page.view['page_start'] is not None:
            document = page.view['course_document']
            for number in range(page.view['page_start'], page.view['page_end'] + 1):
                if number not in owners:
                    numbers.append(number)
                    owners[number] = args
        for source in page.view['materials']:
            material = dict(source, reader_media_args=args, reader_lesson_public_id=lesson_id)
            materials.append(material)
            if book == "main" and material["origin"] == "course" and page.view["page_end"]:
                resource = documentary_resource(material.get("category"), material.get("original_filename"))
                if resource:
                    edition, number, kind = resource
                    key = (lesson_id, edition, number)
                    activity = resources.setdefault(page.view["page_end"], {}).setdefault(key, {})
                    if activity.setdefault(kind, material) is material:
                        material["placed_in_book"] = True
            if material['origin'] == 'course' and material.get('pin_page') is not None:
                pins.setdefault(material['pin_page'], []).append(material)
    if book == 'main':
        reviewed = course_media_pages(document)
        reviewed_files = reviewed_material_files(reviewed)
        covered = {m["public_id"] for m in materials if m.get("file_sha256")
                   and reviewed_files.get(m["public_id"]) == m["file_sha256"]}
        if reviewed_files:
            for number in pins:
                pins[number] = [pin for pin in pins[number] if pin['public_id'] not in covered]
            for number, media in student_page_media(
                    reviewed, numbers, outline, primary.progress.group_id, group_public_id).items():
                pins.setdefault(number, []).extend(media)
            for material in materials:
                if material['public_id'] in covered:
                    material['placed_in_book'] = True
    if book == "main":
        _hide_published_workbook_copies(materials, group_public_id, student_id)
    reader_outline = outline
    if book == 'workbook':
        document = workbook_document
        mapped_unit = next((item for item in reader_outline if item['public_id'] == unit_public_id), None)
        if mapped_unit is None or not mappings.get(lesson_public_id):
            abort(404)
        entry_page = mappings[lesson_public_id][0]
        entry_material = None
        numbers = sorted({number for item in mapped_unit['lessons'] for number in mappings[item['public_id']]})
        owners, materials, pins = {}, [], {}
        for pin, asset in _workbook_media(group.course_id, numbers).order_by(TeachingAssetPin.id):
            pins.setdefault(pin.page_number, []).append(dict(public_id=asset.public_id,
                category=asset.uploaded_file.category, original_filename=asset.title,
                anchor_id=f'{asset.public_id}-{pin.page_number}-{pin.pin_x}-{pin.pin_y}',
                pin_x=pin.pin_x, pin_y=pin.pin_y))
    index = next(i for i, item in enumerate(reader_outline) if item['public_id'] == unit_public_id)
    next_unit = reader_outline[index + 1] if index + 1 < len(reader_outline) else None
    next_link = dict(unit_public_id=next_unit['public_id'], public_id=next_unit['lessons'][0]['public_id']) if next_unit else None
    view = dict(primary.view, course_document=document, materials=materials,
                page_start=numbers[0] if numbers else None, page_end=numbers[-1] if numbers else None)
    versions = {page.progress.lesson_public_id: page.progress.version for page in pages}
    reference_links = _reference_links(student_id, group_public_id,
                                       book, document, numbers, outline, primary.progress.group_id,
                                       group if book == 'workbook' else None,
                                       mappings if book == 'workbook' else {})
    reference_targets = book_reference_targets(document, numbers)
    group_id = primary.progress.group_id
    teacher_names = eligible_teacher_names_by_group([group_id]).get(group_id, ())
    return primary, dict(view, reader_book=book, teacher_names=teacher_names,
        reader_lesson_endpoint='student.workbook_lesson' if book == 'workbook' else 'student.lesson_detail',
        lesson_units=reader_outline, unit_page_numbers=numbers, unit_page_args=owners, unit_page_pins=pins,
        reader_book_sizes=pdf_page_sizes(document) if document else None,
        unit_book_links=reference_links, unit_book_targets=reference_targets, unit_page_resources=resources,
        book_device_plan=_book_device_plan(document, group_public_id, book, reader_outline,
                                           workbook_allowed if book == 'workbook' else ()),
        reader_entry_page=entry_page, reader_entry_material=entry_material,
        next_unit=next_link, unit_complete=all(page.progress.completed_at is not None for page in pages),
        unit_progress_state=make_unit_progress_token(actor_public_id, group_public_id, unit_public_id, book, versions),
        tz_name=current_app.config.get('APP_TIMEZONE', 'UTC'))


def _book_device_plan(document, group_public_id, book, outline, workbook_allowed):
    """Compact download plan from the same visible contents as the Reader.

    The image endpoints still authorize every missing page under its native
    lesson or Workbook scope, even if access changes after this render.
    """
    if document is None:
        return []
    args = dict(group_public_id=group_public_id, document_id=document.uploaded_file.public_id,
                page_number=0)
    if book == 'workbook':
        return [{"path": url_for('student.workbook_page', **args), "pages": sorted(workbook_allowed)}]
    return [
        {"path": url_for('student.lesson_document_page', **args,
                         unit_public_id=unit['public_id'], lesson_public_id=lesson['public_id']),
         "first": lesson['page_start'], "last": lesson['page_end']}
        for unit in outline for lesson in unit['lessons']
        if lesson['page_start'] is not None
        and 1 <= lesson['page_start'] <= lesson['page_end'] <= document.page_count
    ]


def _reference_links(student_id, group_public_id, kind, document, numbers,
                     outline, group_id, group, workbook_pages):
    references = book_references(document, numbers)
    if not references:
        return {}
    documents = {kind: document}
    outlines = {kind: outline}
    if kind == 'workbook' and any(ref[0] == 'main' for refs in references.values() for ref in refs):
        from app.services.course_books import books_for_course
        documents['main'] = books_for_course(group.course_id, group)['main']
        outlines['main'] = outline_units(group_id, student_id)

    destinations = {}
    for target_kind, units in outlines.items():
        book = documents[target_kind]
        if book is None:
            continue
        destinations[target_kind] = (book.uploaded_file.sha256, {})
        pages = destinations[target_kind][1]
        for unit in units:
            for lesson in unit['lessons']:
                if target_kind == 'workbook':
                    allowed = workbook_pages[lesson['public_id']]
                elif lesson['page_start'] is not None and lesson['page_end'] <= book.page_count:
                    allowed = range(lesson['page_start'], lesson['page_end'] + 1)
                else:
                    continue
                for number in allowed:
                    pages.setdefault(number, (unit['public_id'], lesson['public_id']))

    def resolve(target_kind, checksum, number, target_anchor=None):
        expected, pages = destinations.get(target_kind, (None, {}))
        if checksum != expected or number not in pages:
            return None
        if target_kind == kind and number in numbers:
            return f'#{target_anchor}' if target_anchor else f'#pdf-page-{number}'
        target_unit, target_lesson = pages[number]
        endpoint = 'student.workbook_lesson' if target_kind == 'workbook' else 'student.lesson_detail'
        return url_for(endpoint, group_public_id=group_public_id, unit_public_id=target_unit,
                       lesson_public_id=target_lesson,
                       _anchor=target_anchor or f'pdf-page-{number}')

    return book_links(document, numbers, resolve)


def _hide_published_workbook_copies(materials, group_public_id, student_id):
    copies = [row for row in materials if row["origin"] == "course" and re.fullmatch(
        r"Empower Starter Workbook Audio Track \d{2}-\d{2}\.mp3",
        row.get("original_filename", ""), re.I) and row.get("file_sha256")]
    if not copies:
        return
    from app.blueprints.student.books import _workbook_media
    from app.models import UploadedFile
    from app.models.teaching_asset import TeachingAsset
    from app.services.student_lessons import student_outline_group
    from app.services.workbook_access import workbook_access

    group = student_outline_group(student_id, group_public_id)
    if group is None:
        return
    workbook = workbook_access(student_id, group)
    if workbook is None:
        return
    matching = _workbook_media(group.course_id, workbook[3]).filter(
        TeachingAsset.purpose == "workbook_audio",
        UploadedFile.sha256.in_({row["file_sha256"] for row in copies}))
    available = {asset.uploaded_file.sha256 for _, asset in matching}
    for row in copies:
        if row["file_sha256"] in available:
            row["placed_in_book"] = True
