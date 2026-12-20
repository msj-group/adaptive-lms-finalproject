from flask import Blueprint

student_bp = Blueprint("student", __name__, url_prefix="/student")

from app.blueprints.student import routes  # noqa: E402,F401
from app.blueprints.student import words  # noqa: E402,F401
from app.blueprints.student import learning  # noqa: E402,F401
from app.blueprints.student import books  # noqa: E402,F401
from app.blueprints.student import materials  # noqa: E402,F401
from app.blueprints.student import search  # noqa: E402,F401
from app.blueprints.student import assignments  # noqa: E402,F401
from app.blueprints.student import activities  # noqa: E402,F401
from app.blueprints.student import records  # noqa: E402,F401
from app.blueprints.student import quizzes  # noqa: E402,F401
from app.blueprints.student import listening  # noqa: E402,F401
from app.blueprints.student import speaking  # noqa: E402,F401
from app.blueprints.student import attendance  # noqa: E402,F401
from app.blueprints.student import grades  # noqa: E402,F401
from app.blueprints.student import announcements  # noqa: E402,F401
from app.blueprints.student import calendar  # noqa: E402,F401
from app.blueprints.student import discussions  # noqa: E402,F401
