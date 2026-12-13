"""Recent feedback links for the Student dashboard."""

from sqlalchemy import and_
from sqlalchemy.orm import aliased

from app.models import (
    Assignment, Enrollment, Group, SpeakingActivity, SpeakingFeedback,
    SpeakingSubmission, Submission, SubmissionFeedback, User, UserRole,
)
from app.services.assignment_queries import _visible_assignment_query
from app.services.schedule_occurrences import to_app_local
from app.services.speaking_queries import student_speaking_query


_HOME_FEEDBACK_LIMIT = 2


def recent_student_feedback(student_id, reference_utc, tz_name, url_for):
    """Read only link metadata from the same activity scope as each receipt."""
    reviewer = aliased(User)
    assignments = (
        _visible_assignment_query(student_id, reference_utc)
        .join(Submission, and_(
            Submission.assignment_id == Assignment.id,
            Submission.student_id == student_id,
            Submission.enrollment_id == Enrollment.id,
        ))
        .join(SubmissionFeedback, SubmissionFeedback.submission_id == Submission.id)
        .join(reviewer, SubmissionFeedback.reviewer_id == reviewer.id)
        .filter(reviewer.role == UserRole.TEACHER.value)
        .with_entities(
            Assignment.title, Group.public_id.label("group_public_id"),
            Assignment.public_id.label("activity_public_id"), SubmissionFeedback.updated_at,
        )
        .order_by(SubmissionFeedback.updated_at.desc(), SubmissionFeedback.id.desc())
        .limit(_HOME_FEEDBACK_LIMIT)
        .all()
    )
    speaking = (
        student_speaking_query(student_id, reference_utc)
        .join(SpeakingSubmission, and_(
            SpeakingSubmission.speaking_activity_id == SpeakingActivity.id,
            SpeakingSubmission.student_id == student_id,
            SpeakingSubmission.enrollment_id == Enrollment.id,
        ))
        .join(SpeakingFeedback, SpeakingFeedback.speaking_submission_id == SpeakingSubmission.id)
        .join(reviewer, SpeakingFeedback.reviewer_id == reviewer.id)
        .filter(reviewer.role == UserRole.TEACHER.value)
        .with_entities(
            Assignment.title, Group.public_id.label("group_public_id"),
            SpeakingActivity.public_id.label("activity_public_id"), SpeakingFeedback.updated_at,
        )
        .order_by(SpeakingFeedback.updated_at.desc(), SpeakingFeedback.id.desc())
        .limit(_HOME_FEEDBACK_LIMIT)
        .all()
    )

    candidates = [(row, "assignment") for row in assignments]
    candidates.extend((row, "speaking") for row in speaking)
    candidates.sort(key=lambda item: item[0].updated_at, reverse=True)

    links = []
    for row, kind in candidates[:_HOME_FEEDBACK_LIMIT]:
        endpoint, id_arg = (
            ("student.assignment_detail", "assignment_public_id") if kind == "assignment"
            else ("student.speaking_receipt", "speaking_public_id")
        )
        links.append({
            "title": row.title,
            "kind": kind,
            "updated_local": to_app_local(tz_name, row.updated_at),
            "url": url_for(
                endpoint, group_public_id=row.group_public_id, _anchor="teacher-feedback",
                **{id_arg: row.activity_public_id},
            ),
        })
    return links
