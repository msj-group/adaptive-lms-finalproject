"""Render the same reminder controls in two separately authorized workspaces."""
from flask import current_app, flash, redirect, render_template, request, url_for

from app.i18n import gettext
from app.services import reminder_settings


LABELS = {
    "activity": {
        "student_enabled": "Remind students who have been away",
        "student_hours": "Student reminder interval (hours)",
        "teacher_enabled": "Remind teachers who have not published an activity",
        "teacher_hours": "Teacher reminder interval (hours)",
    },
    "survey": {
        "enabled": "Send survey reminders after a session",
        "delay_minutes": "First reminder after leaving (minutes)",
        "unanswered_hours": "Repeat if the student has never answered (hours)",
        "returning_hours": "Repeat after a new eligible visit if the student has answered before (hours)",
    },
}


def reminder_controls(scope, template, endpoint, **url_values):
    settings = reminder_settings.read(scope)
    status = 200
    if request.method == "POST":
        try:
            updated = reminder_settings.parse_form(scope, request.form)
            if any(updated[name] != settings[name] for name in updated):
                reminder_settings.save(scope, updated)
        except ValueError:
            flash(gettext("Check the reminder intervals and try again."), "danger")
            status = 400
        except OSError:
            current_app.logger.exception("Could not save %s reminder settings", scope)
            flash(gettext("Reminder settings could not be saved."), "danger")
            status = 503
        else:
            flash(gettext("Reminder settings saved."), "success")
            return redirect(url_for(endpoint, **url_values), code=303)
    fields = []
    for name, label in LABELS[scope].items():
        flag = type(settings[name]) is bool
        minimum, maximum = reminder_settings.bounds(name)
        fields.append(dict(name=name, label=label, flag=flag, value=settings[name],
                           minimum=minimum, maximum=maximum))
    return render_template(template, fields=fields, reminder_action=url_for(endpoint, **url_values),
                           reminders_available=current_app.config.get("ENGAGEMENT_REMINDERS_ENABLED", False)), status
