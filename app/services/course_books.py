"""Administrator/Teacher book tools; Student Workbook has separate scoped routes."""
from flask import abort, current_app, render_template, request
from flask_login import current_user
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import CourseReferenceBook, Lesson, Material, Unit
from app.models.course_document import CourseDocument
from app.models.group_curriculum import GroupCurriculum
from app.services.book_links import book_links, book_reference_targets
from app.services.book_page_media import course_media_pages, page_media_pins, reviewed_material_files
from app.services.course_pdf import serve_pdf_page
from app.services.material_serving import serve_uploaded_file

BOOK_LABELS = {"main": "Main course book", "teacher_book": "Teacher's book", "workbook": "Workbook"}
REFERENCE_KINDS = frozenset({"teacher_book", "workbook"})


def books_for_course(course_id, group=None):
    main = (db.session.get(GroupCurriculum, group.id) if group is not None else None)
    if main is not None and main.course_id != course_id:
        abort(404)
    if main is None:
        main = db.session.get(CourseDocument, course_id)
    return {
        "main": main if main is not None and main.uploaded_file_id else None,
        **{row.kind: row for row in CourseReferenceBook.query.options(joinedload(CourseReferenceBook.uploaded_file))
           .filter_by(course_id=course_id).all()},
    }


def book_or_404(course_id, kind, group=None, file_id=None):
    if kind not in BOOK_LABELS:
        abort(404)
    book = books_for_course(course_id, group).get(kind)
    if (book is None or book.uploaded_file.extension != "pdf"
            or (file_id is not None and book.uploaded_file.public_id != file_id)):
        abort(404)
    return book


def private_render(template, **context):
    response = current_app.make_response(render_template(template, **context))
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


def read_book(course, kind, urls, group=None):
    books = books_for_course(course.id, group)
    book = books.get(kind)
    if book is None or book.uploaded_file.extension != "pdf":
        abort(404)
    page = request.args.get("page", default=1, type=int)
    if page is None or not 1 <= page <= book.page_count:
        abort(404)
    from app.services.teaching_assets import reference_pins
    def resolve(target_kind, checksum, number, target_anchor=None):
        target = books.get(target_kind)
        if target is None or target.uploaded_file.sha256 != checksum or not 1 <= number <= target.page_count:
            return None
        if group is not None and target_kind == kind:
            return f"#{target_anchor}" if target_anchor else f"#teacher-book-page-{number}"
        href = urls("read", kind=target_kind, page=number)
        return f"{href}#{target_anchor}" if target_anchor else href

    numbers = range(1, book.page_count + 1) if group else (page,)
    links = book_links(book, numbers, resolve)
    targets = book_reference_targets(book, numbers)
    teacher_cues = {}
    if kind == "teacher_book":
        catalogue = course_media_pages(book)
        reviewed = reviewed_material_files(catalogue)
        if reviewed:
            files = _main_materials(course.id, group).filter(Material.public_id.in_(tuple(reviewed))).all()
            teacher_cues = page_media_pins(catalogue, numbers, {row.public_id: row for row in files})
            for pins in teacher_cues.values():
                for pin in pins:
                    pin["reader_media_endpoint"] = ("teacher" if group else "admin") + ".course_book_material_file"
    if group is not None:
        from collections import defaultdict
        from app.services.course_pdf import pdf_page_sizes
        pages = defaultdict(list)
        if kind == "main":
            pages.update(_main_book_pins(course.id, group, book, numbers))
            endpoint = "teacher.course_book_material_file"
        else:
            for pin in reference_pins(course.id, book_kind=kind):
                if 1 <= pin["pin_page"] <= book.page_count:
                    pages[pin["pin_page"]].append(pin)
            endpoint = "teacher.teaching_asset_file"
            for number, pins in teacher_cues.items():
                pages[number].extend(pins)
        return private_render("teacher/book_reader.html", course=course, group=group,
            book=book, kind=kind, label=BOOK_LABELS[kind], page=page,
            book_sizes=pdf_page_sizes(book), page_pins=pages, reference_links=links,
            reference_targets=targets, pin_endpoint=endpoint,
            pin_args={"group_public_id":group.public_id}, book_urls=urls, enable_book_notes=True)
    if kind == "main":
        pins = _main_book_pins(course.id, group, book, numbers).get(page, ())
        pin_endpoint = ("teacher" if group else "admin") + ".course_book_material_file"
    else:
        pins = reference_pins(course.id, page, book_kind=kind) + teacher_cues.get(page, [])
        pin_endpoint = ("teacher" if group else "admin") + ".teaching_asset_file"
    return private_render("curriculum/book_reader.html", course=course, group=group,
                          book=book, kind=kind, label=BOOK_LABELS[kind], page=page,
                          page_pins=pins, reference_links=links, reference_targets=targets,
                          pin_endpoint=pin_endpoint,
                          pin_args={"group_public_id": group.public_id} if group else {"public_id": course.public_id},
                          book_urls=urls, enable_book_notes=True,
                          reader_layout="layouts/portal_base.html" if group else "layouts/admin_base.html")


def book_page(course_id, kind, file_id, page_number, group=None):
    book = book_or_404(course_id, kind, group, file_id)
    return serve_pdf_page(book, page_number, allow_notes=True)


def download_book(course_id, kind, file_id, group=None):
    book = book_or_404(course_id, kind, group, file_id)
    return serve_uploaded_file(book.uploaded_file, current_user.id, True)


def _main_materials(course_id, group=None):
    copy = db.session.get(GroupCurriculum, group.id) if group else None
    if copy and copy.course_id != course_id:
        abort(404)
    scope = Unit.group_id == group.id if copy else Unit.course_id == course_id
    return (Material.query.join(Lesson).join(Unit).options(joinedload(Material.uploaded_file))
            .filter(scope, Unit.status == "active", Material.status == "active", Material.kind == "file"))


def _main_book_pins(course_id, group, book, numbers):
    from collections import defaultdict
    from sqlalchemy import or_

    reviewed = course_media_pages(book)
    reviewed_files = reviewed_material_files(reviewed)
    rows = _main_materials(course_id, group).filter(
        or_(Material.pin_page.in_(numbers), Material.public_id.in_(tuple(reviewed_files)))).all()
    pages = defaultdict(list, page_media_pins(reviewed, numbers, {m.public_id: m for m in rows}))
    for material in rows:
        if material.pin_page in numbers and reviewed_files.get(material.public_id) != material.uploaded_file.sha256:
            pages[material.pin_page].append(material)
    return pages


def main_material_file(course_id, public_id, group=None):
    material = _main_materials(course_id, group).filter(Material.public_id == public_id).first_or_404()
    if material.uploaded_file.category not in {"audio", "video"}:
        abort(404)
    return serve_uploaded_file(material.uploaded_file, current_user.id, False, course_captions=True)
