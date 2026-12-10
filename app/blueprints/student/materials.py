"""Serve files and protected worksheet pages from an authorized Student Lesson."""
from types import SimpleNamespace

from flask import abort, jsonify, url_for
from flask_login import current_user

from app.blueprints.student import student_bp
from app.blueprints.student.routes import private_no_store
from app.i18n import gettext
from app.models import UserRole
from app.security.decorators import roles_required
from app.services.course_pdf import pdf_page_sizes, serve_pdf_page
from app.services.documentary_activity import documentary_resource
from app.services.material_serving import serve_uploaded_file
from app.services.student_lessons import student_file_material


def _is_video_worksheet(uploaded_file):
    item = documentary_resource(uploaded_file.category, uploaded_file.original_filename)
    return uploaded_file.extension == "pdf" and item is not None and item[2] == "worksheet"


def _authorized_material(group_public_id, unit_public_id, lesson_public_id, material_public_id):
    row = student_file_material(
        current_user.id, group_public_id, unit_public_id, lesson_public_id, material_public_id
    )
    if row is None:
        abort(404)
    return row


@student_bp.get(
    "/groups/<group_public_id>/units/<unit_public_id>/lessons/<lesson_public_id>"
    "/materials/<material_public_id>/open"
)
@roles_required(UserRole.STUDENT.value)
def material_open(group_public_id, unit_public_id, lesson_public_id, material_public_id):
    material, uploaded_file = _authorized_material(group_public_id, unit_public_id, lesson_public_id, material_public_id)
    if not _is_video_worksheet(uploaded_file):
        return serve_uploaded_file(uploaded_file, current_user.id, force_attachment=False, course_captions=True)
    sizes = pdf_page_sizes(material)
    if not sizes:
        abort(404)
    lesson_args = dict(group_public_id=group_public_id, unit_public_id=unit_public_id,
                       lesson_public_id=lesson_public_id)
    page_args = dict(lesson_args, material_public_id=material_public_id)
    return private_no_store("student/learning/video_worksheet.html", worksheet=material, pages=sizes,
        page_args=page_args,
        back_url=url_for("student.lesson_detail", **lesson_args, _anchor=f"material-{material_public_id}"))


@student_bp.get(
    "/groups/<group_public_id>/units/<unit_public_id>/lessons/<lesson_public_id>"
    "/materials/<material_public_id>/download"
)
@roles_required(UserRole.STUDENT.value)
def material_download(group_public_id, unit_public_id, lesson_public_id, material_public_id):
    _, uploaded_file = _authorized_material(group_public_id, unit_public_id, lesson_public_id, material_public_id)
    if _is_video_worksheet(uploaded_file):
        abort(404)
    return serve_uploaded_file(uploaded_file, current_user.id, force_attachment=True)


@student_bp.route(
    "/groups/<group_public_id>/units/<unit_public_id>/lessons/<lesson_public_id>"
    "/materials/<material_public_id>/worksheet-pages/<int:page_number>", methods=["GET", "POST"]
)
@roles_required(UserRole.STUDENT.value)
def material_worksheet_page(group_public_id, unit_public_id, lesson_public_id, material_public_id, page_number):
    material, uploaded_file = _authorized_material(group_public_id, unit_public_id, lesson_public_id, material_public_id)
    if not _is_video_worksheet(uploaded_file):
        abort(404)
    document = SimpleNamespace(uploaded_file=uploaded_file, page_count=len(pdf_page_sizes(material)))
    return serve_pdf_page(document, page_number, allow_notes=True)


@student_bp.get(
    "/groups/<group_public_id>/units/<unit_public_id>/lessons/<lesson_public_id>"
    "/materials/<material_public_id>/worksheet-pages"
)
@roles_required(UserRole.STUDENT.value)
def material_worksheet_manifest(group_public_id, unit_public_id, lesson_public_id, material_public_id):
    material, uploaded_file = _authorized_material(group_public_id, unit_public_id, lesson_public_id, material_public_id)
    if not _is_video_worksheet(uploaded_file):
        abort(404)
    sizes = pdf_page_sizes(material)
    if not sizes:
        abort(404)
    page_args = dict(group_public_id=group_public_id, unit_public_id=unit_public_id,
                     lesson_public_id=lesson_public_id, material_public_id=material_public_id)
    response = jsonify(pages=[
        dict(url=url_for("student.material_worksheet_page", page_number=number, **page_args),
             width=width, height=height, alt=gettext("Course PDF page %(page)s", page=number))
        for number, (width, height) in enumerate(sizes, 1)
    ])
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response
