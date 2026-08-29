from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from services.supabase_client import supabase


# ============================================================
# TEACHER BLUEPRINT
# ============================================================

teacher_bp = Blueprint("teacher", __name__)


def teacher_required():
    """Return True only when the logged-in user is a teacher."""
    return session.get("role") == "teacher"


def current_user():
    """Return the user data stored in the Flask session."""
    user = session.get("user")

    if isinstance(user, dict):
        return user

    return {
        "full_name": session.get("full_name", "Teacher"),
        "email": session.get("email", ""),
        "role": session.get("role", "teacher"),
    }


def teacher_login_redirect():
    """Redirect unauthenticated/non-teacher users to login."""
    flash("Teacher access required.", "error")
    return redirect(url_for("auth.login_page"))


# ============================================================
# TEACHER DASHBOARD
# ============================================================

@teacher_bp.route("/teacher/dashboard")
def dashboard():
    if not teacher_required():
        return teacher_login_redirect()

    try:
        response = (
            supabase.table("courses")
            .select("id, name, status")
            .order("id")
            .execute()
        )
        courses = response.data or []

    except Exception as e:
        print("TEACHER DASHBOARD ERROR:", type(e).__name__, str(e))
        courses = []
        flash("Could not load courses.", "error")

    return render_template(
        "teacher/dashboard.html",
        user=current_user(),
        courses=courses,
    )


# ============================================================
# ADD COURSE
# ============================================================

@teacher_bp.route("/teacher/add-course", methods=["POST"])
def add_course():
    if not teacher_required():
        return teacher_login_redirect()

    name = request.form.get("name", "").strip()
    status = request.form.get("status", "active").strip().lower()

    if not name:
        flash("Course name is required.", "error")
        return redirect(url_for("teacher.dashboard"))

    if status not in ("active", "inactive"):
        status = "active"

    try:
        existing = (
            supabase.table("courses")
            .select("id")
            .eq("name", name)
            .limit(1)
            .execute()
        )

        if existing.data:
            flash("A course with this name already exists.", "error")
            return redirect(url_for("teacher.dashboard"))

        result = (
            supabase.table("courses")
            .insert({
                "name": name,
                "status": status,
            })
            .execute()
        )

        if not result.data:
            raise RuntimeError("Course insert returned no data.")

        flash(f"Course '{name}' added successfully.", "success")

    except Exception as e:
        print("ADD COURSE ERROR:", type(e).__name__, str(e))
        flash("Could not add the course.", "error")

    return redirect(url_for("teacher.dashboard"))


# ============================================================
# MANAGE LESSONS
#
# IMPORTANT:
# The endpoint is explicitly named "teacher.lessons" because
# the HTML templates use url_for("teacher.lessons").
# ============================================================

@teacher_bp.route("/teacher/manage-lessons", endpoint="lessons")
def lessons():
    if not teacher_required():
        return teacher_login_redirect()

    selected_course_id = request.args.get("course_id", type=int)
    selected_subject_id = request.args.get("subject_id", type=int)

    courses = []
    subjects = []
    lessons_data = []
    selected_course = None
    selected_subject = None

    try:
        # ----------------------------------------------------
        # Load courses
        # ----------------------------------------------------
        courses_response = (
            supabase.table("courses")
            .select("id, name, status")
            .order("id")
            .execute()
        )
        courses = courses_response.data or []

        # ----------------------------------------------------
        # Load subjects for selected course
        # ----------------------------------------------------
        if selected_course_id:
            selected_course = next(
                (
                    course for course in courses
                    if course.get("id") == selected_course_id
                ),
                None,
            )

            if not selected_course:
                flash("Selected course was not found.", "error")
                selected_course_id = None
            else:
                subjects_response = (
                    supabase.table("subjects")
                    .select("id, course_id, name, description")
                    .eq("course_id", selected_course_id)
                    .order("id")
                    .execute()
                )
                subjects = subjects_response.data or []

        # ----------------------------------------------------
        # Load lessons for selected subject
        # ----------------------------------------------------
        if selected_subject_id and selected_course_id:
            selected_subject = next(
                (
                    subject for subject in subjects
                    if subject.get("id") == selected_subject_id
                ),
                None,
            )

            if selected_subject:
                lessons_response = (
                    supabase.table("lessons")
                    .select(
                        "id, subject_id, title, description, "
                        "video_url, notes_url, lesson_number, "
                        "duration_minutes, created_at"
                    )
                    .eq("subject_id", selected_subject_id)
                    .order("lesson_number")
                    .execute()
                )
                lessons_data = lessons_response.data or []
            else:
                selected_subject_id = None

        return render_template(
            "teacher/lessons.html",
            user=current_user(),
            courses=courses,
            subjects=subjects,
            lessons=lessons_data,
            selected_course=selected_course,
            selected_subject=selected_subject,
            selected_course_id=selected_course_id,
            selected_subject_id=selected_subject_id,
        )

    except Exception as e:
        print("MANAGE LESSONS ERROR:", type(e).__name__, str(e))
        flash("Could not load lessons.", "error")

        # Keep the page usable even if Supabase returns an error.
        return render_template(
            "teacher/lessons.html",
            user=current_user(),
            courses=courses,
            subjects=subjects,
            lessons=[],
            selected_course=selected_course,
            selected_subject=None,
            selected_course_id=selected_course_id,
            selected_subject_id=None,
        )


# ============================================================
# ADD SUBJECT
# ============================================================

@teacher_bp.route("/teacher/add-subject", methods=["POST"])
def add_subject():
    if not teacher_required():
        return teacher_login_redirect()

    course_id = request.form.get("course_id", type=int)
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()

    if not course_id or not name:
        flash("Course and subject name are required.", "error")
        return redirect(
            url_for("teacher.lessons", course_id=course_id)
        )

    try:
        # Verify course.
        course_response = (
            supabase.table("courses")
            .select("id")
            .eq("id", course_id)
            .limit(1)
            .execute()
        )

        if not course_response.data:
            flash("Course not found.", "error")
            return redirect(url_for("teacher.dashboard"))

        # Prevent duplicate subject names inside the same course.
        duplicate = (
            supabase.table("subjects")
            .select("id")
            .eq("course_id", course_id)
            .eq("name", name)
            .limit(1)
            .execute()
        )

        if duplicate.data:
            flash("A subject with this name already exists.", "error")
            return redirect(
                url_for("teacher.lessons", course_id=course_id)
            )

        result = (
            supabase.table("subjects")
            .insert({
                "course_id": course_id,
                "name": name,
                "description": description or None,
            })
            .execute()
        )

        if not result.data:
            raise RuntimeError("Subject insert returned no data.")

        flash(f"Subject '{name}' added successfully.", "success")

    except Exception as e:
        print("ADD SUBJECT ERROR:", type(e).__name__, str(e))
        flash("Could not add the subject.", "error")

    return redirect(
        url_for("teacher.lessons", course_id=course_id)
    )


# ============================================================
# EDIT SUBJECT
# ============================================================

@teacher_bp.route(
    "/teacher/edit-subject/<int:subject_id>",
    methods=["POST"]
)
def edit_subject(subject_id):
    if not teacher_required():
        return teacher_login_redirect()

    course_id = request.form.get("course_id", type=int)
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()

    if not course_id or not name:
        flash("Course and subject name are required.", "error")
        return redirect(
            url_for("teacher.lessons", course_id=course_id)
        )

    try:
        subject_response = (
            supabase.table("subjects")
            .select("id, course_id")
            .eq("id", subject_id)
            .eq("course_id", course_id)
            .limit(1)
            .execute()
        )

        if not subject_response.data:
            flash("Subject not found.", "error")
            return redirect(
                url_for("teacher.lessons", course_id=course_id)
            )

        duplicate = (
            supabase.table("subjects")
            .select("id")
            .eq("course_id", course_id)
            .eq("name", name)
            .neq("id", subject_id)
            .limit(1)
            .execute()
        )

        if duplicate.data:
            flash("A subject with this name already exists.", "error")
            return redirect(
                url_for("teacher.lessons", course_id=course_id)
            )

        result = (
            supabase.table("subjects")
            .update({
                "name": name,
                "description": description or None,
            })
            .eq("id", subject_id)
            .execute()
        )

        if not result.data:
            raise RuntimeError("Subject update returned no data.")

        flash("Subject updated successfully.", "success")

    except Exception as e:
        print("EDIT SUBJECT ERROR:", type(e).__name__, str(e))
        flash("Could not update the subject.", "error")

    return redirect(
        url_for(
            "teacher.lessons",
            course_id=course_id,
            subject_id=subject_id,
        )
    )


# ============================================================
# DELETE SUBJECT
# ============================================================

@teacher_bp.route(
    "/teacher/delete-subject/<int:subject_id>",
    methods=["POST"]
)
def delete_subject(subject_id):
    if not teacher_required():
        return teacher_login_redirect()

    course_id = request.form.get("course_id", type=int)

    try:
        subject_response = (
            supabase.table("subjects")
            .select("id, course_id, name")
            .eq("id", subject_id)
            .limit(1)
            .execute()
        )

        if not subject_response.data:
            flash("Subject not found.", "error")
            return redirect(
                url_for("teacher.lessons", course_id=course_id)
            )

        subject = subject_response.data[0]
        actual_course_id = subject["course_id"]

        if course_id and actual_course_id != course_id:
            flash("Invalid course/subject selection.", "error")
            return redirect(
                url_for("teacher.lessons", course_id=course_id)
            )

        # Delete lessons first so a foreign-key constraint does not
        # prevent the subject from being deleted.
        supabase.table("lessons").delete().eq(
            "subject_id", subject_id
        ).execute()

        supabase.table("subjects").delete().eq(
            "id", subject_id
        ).execute()

        flash(
            f"Subject '{subject['name']}' deleted successfully.",
            "success"
        )

        return redirect(
            url_for(
                "teacher.lessons",
                course_id=actual_course_id
            )
        )

    except Exception as e:
        print("DELETE SUBJECT ERROR:", type(e).__name__, str(e))
        flash(
            "Could not delete the subject. Check whether it is being used elsewhere.",
            "error"
        )

        return redirect(
            url_for(
                "teacher.lessons",
                course_id=course_id
            )
        )


# ============================================================
# ADD LESSON
# ============================================================

@teacher_bp.route("/teacher/add-lesson", methods=["POST"])
def add_lesson():
    if not teacher_required():
        return teacher_login_redirect()

    course_id = request.form.get("course_id", type=int)
    subject_id = request.form.get("subject_id", type=int)
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    video_url = request.form.get("video_url", "").strip() or None
    notes_url = request.form.get("notes_url", "").strip() or None
    lesson_number = request.form.get("lesson_number", type=int)
    duration_minutes = request.form.get("duration_minutes", type=int)

    if not course_id or not subject_id or not title:
        flash(
            "Course, subject and lesson title are required.",
            "error"
        )
        return redirect(
            url_for(
                "teacher.lessons",
                course_id=course_id,
                subject_id=subject_id,
            )
        )

    try:
        # Confirm subject belongs to selected course.
        subject_response = (
            supabase.table("subjects")
            .select("id, course_id")
            .eq("id", subject_id)
            .eq("course_id", course_id)
            .limit(1)
            .execute()
        )

        if not subject_response.data:
            flash("Invalid course/subject selection.", "error")
            return redirect(
                url_for(
                    "teacher.lessons",
                    course_id=course_id,
                )
            )

        # Automatically assign the next lesson number.
        if not lesson_number:
            last_response = (
                supabase.table("lessons")
                .select("lesson_number")
                .eq("subject_id", subject_id)
                .order("lesson_number", desc=True)
                .limit(1)
                .execute()
            )

            if (
                last_response.data
                and last_response.data[0].get("lesson_number") is not None
            ):
                lesson_number = (
                    int(last_response.data[0]["lesson_number"]) + 1
                )
            else:
                lesson_number = 1

        result = (
            supabase.table("lessons")
            .insert({
                "subject_id": subject_id,
                "title": title,
                "description": description or None,
                "video_url": video_url,
                "notes_url": notes_url,
                "lesson_number": lesson_number,
                "duration_minutes": duration_minutes,
            })
            .execute()
        )

        if not result.data:
            raise RuntimeError("Lesson insert returned no data.")

        flash("Lesson added successfully.", "success")

    except Exception as e:
        print("ADD LESSON ERROR:", type(e).__name__, str(e))
        flash("Could not add the lesson.", "error")

    return redirect(
        url_for(
            "teacher.lessons",
            course_id=course_id,
            subject_id=subject_id,
        )
    )


# ============================================================
# EDIT LESSON
# ============================================================

@teacher_bp.route(
    "/teacher/edit-lesson/<int:lesson_id>",
    methods=["POST"]
)
def edit_lesson(lesson_id):
    if not teacher_required():
        return teacher_login_redirect()

    course_id = request.form.get("course_id", type=int)
    subject_id = request.form.get("subject_id", type=int)

    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    video_url = request.form.get("video_url", "").strip() or None
    notes_url = request.form.get("notes_url", "").strip() or None
    lesson_number = request.form.get("lesson_number", type=int)
    duration_minutes = request.form.get("duration_minutes", type=int)

    if not title:
        flash("Lesson title is required.", "error")
        return redirect(
            url_for(
                "teacher.lessons",
                course_id=course_id,
                subject_id=subject_id,
            )
        )

    existing_subject_id = subject_id

    try:
        lesson_response = (
            supabase.table("lessons")
            .select("id, subject_id")
            .eq("id", lesson_id)
            .limit(1)
            .execute()
        )

        if not lesson_response.data:
            flash("Lesson not found.", "error")
            return redirect(
                url_for(
                    "teacher.lessons",
                    course_id=course_id,
                    subject_id=subject_id,
                )
            )

        existing_subject_id = lesson_response.data[0]["subject_id"]

        if subject_id and existing_subject_id != subject_id:
            flash("Invalid lesson/subject selection.", "error")
            return redirect(
                url_for(
                    "teacher.lessons",
                    course_id=course_id,
                    subject_id=subject_id,
                )
            )

        result = (
            supabase.table("lessons")
            .update({
                "title": title,
                "description": description or None,
                "video_url": video_url,
                "notes_url": notes_url,
                "lesson_number": lesson_number,
                "duration_minutes": duration_minutes,
            })
            .eq("id", lesson_id)
            .execute()
        )

        if not result.data:
            raise RuntimeError("Lesson update returned no data.")

        flash("Lesson updated successfully.", "success")

    except Exception as e:
        print("EDIT LESSON ERROR:", type(e).__name__, str(e))
        flash("Could not update the lesson.", "error")

    return redirect(
        url_for(
            "teacher.lessons",
            course_id=course_id,
            subject_id=subject_id or existing_subject_id,
        )
    )


# ============================================================
# DELETE LESSON
# ============================================================

@teacher_bp.route(
    "/teacher/delete-lesson/<int:lesson_id>",
    methods=["POST"]
)
def delete_lesson(lesson_id):
    if not teacher_required():
        return teacher_login_redirect()

    course_id = request.form.get("course_id", type=int)
    subject_id = request.form.get("subject_id", type=int)

    actual_subject_id = subject_id
    actual_course_id = course_id

    try:
        lesson_response = (
            supabase.table("lessons")
            .select("id, subject_id")
            .eq("id", lesson_id)
            .limit(1)
            .execute()
        )

        if not lesson_response.data:
            flash("Lesson not found.", "error")
            return redirect(url_for("teacher.lessons"))

        actual_subject_id = lesson_response.data[0]["subject_id"]

        subject_response = (
            supabase.table("subjects")
            .select("course_id")
            .eq("id", actual_subject_id)
            .limit(1)
            .execute()
        )

        if subject_response.data:
            actual_course_id = subject_response.data[0]["course_id"]

        supabase.table("lessons").delete().eq(
            "id", lesson_id
        ).execute()

        flash("Lesson deleted successfully.", "success")

    except Exception as e:
        print("DELETE LESSON ERROR:", type(e).__name__, str(e))
        flash("Could not delete the lesson.", "error")

    return redirect(
        url_for(
            "teacher.lessons",
            course_id=actual_course_id,
            subject_id=actual_subject_id,
        )
    )
# ============================================================
# COURSE & SUBJECT MANAGEMENT
# ============================================================

@teacher_bp.route("/teacher/courses-subjects")
def courses_subjects():
    if not teacher_required():
        return teacher_login_redirect()

    courses = []
    subjects = []
    selected_course = None
    selected_course_id = request.args.get("course_id", type=int)

    try:
        # ----------------------------------------------------
        # 1. Load all courses
        # ----------------------------------------------------
        courses_response = (
            supabase
            .table("courses")
            .select("id, name, status")
            .order("id")
            .execute()
        )

        courses = courses_response.data or []

        # ----------------------------------------------------
        # 2. Find selected course
        # ----------------------------------------------------
        if selected_course_id:

            selected_course = next(
                (
                    course
                    for course in courses
                    if int(course.get("id")) == selected_course_id
                ),
                None
            )

            if not selected_course:
                flash("Selected course was not found.", "error")
                selected_course_id = None

            else:
                # ------------------------------------------------
                # 3. Load ONLY subjects belonging to this course
                # ------------------------------------------------
                subjects_response = (
                    supabase
                    .table("subjects")
                    .select(
                        "id, course_id, name, description"
                    )
                    .eq("course_id", selected_course_id)
                    .order("id")
                    .execute()
                )

                subjects = subjects_response.data or []

        print(
            "COURSES:",
            courses
        )

        print(
            "SELECTED COURSE ID:",
            selected_course_id
        )

        print(
            "SELECTED COURSE:",
            selected_course
        )

        print(
            "SUBJECTS:",
            subjects
        )

        return render_template(
            "teacher/courses_subjects.html",
            user=current_user(),
            courses=courses,
            selected_course_id=selected_course_id,
            selected_course=selected_course,
            subjects=subjects,
        )

    except Exception as e:

        print(
            "COURSE SUBJECT MANAGEMENT ERROR:",
            type(e).__name__,
            str(e)
        )

        flash(
            "Could not load courses and subjects.",
            "error"
        )

        return render_template(
            "teacher/courses_subjects.html",
            user=current_user(),
            courses=courses,
            selected_course_id=selected_course_id,
            selected_course=selected_course,
            subjects=[],
        )