from datetime import datetime, timezone
import os
from werkzeug.utils import secure_filename
from flask import Blueprint, render_template, session, redirect, url_for, flash, request
from services.supabase_client import supabase

student_bp = Blueprint("student", __name__, url_prefix="/student")


# ---------------------------------------------------------
# Helper: find the logged-in CIIT user
# ---------------------------------------------------------
def get_current_student():
    """
    Supports the common session formats used by the CIIT login route:
      session["user_id"]        -> public.users.id
      session["auth_user_id"]   -> Supabase Auth UUID
      session["user"]           -> dict containing id/auth_user_id
    """

    user_id = session.get("user_id")
    auth_user_id = session.get("auth_user_id")
    user_data = session.get("user")

    if isinstance(user_data, dict):
        user_id = user_id or user_data.get("id") or user_data.get("user_id")
        auth_user_id = (
            auth_user_id
            or user_data.get("auth_user_id")
            or user_data.get("auth_id")
        )

    # First preference: public.users.id
    if user_id:
        try:
            result = (
                supabase.table("users")
                .select("*")
                .eq("id", int(user_id))
                .limit(1)
                .execute()
            )

            if result.data:
                return result.data[0]
        except (ValueError, TypeError):
            pass

    # Second preference: Supabase Auth UUID stored in public.users
    if auth_user_id:
        result = (
            supabase.table("users")
            .select("*")
            .eq("auth_user_id", str(auth_user_id))
            .limit(1)
            .execute()
        )

        if result.data:
            return result.data[0]

    return None


# ---------------------------------------------------------
# Helper: calculate course-specific analytics
# ---------------------------------------------------------
def get_course_analytics(student_id, course_id, batch_id=None):
    analytics = {
        "progress": 0,
        "lessons_completed": 0,
        "total_lessons": 0,
        "average_score": 0,
        "attendance_percentage": 0,
        "subjects": [],
        "current_subject": None,
        "current_lesson": None,
    }

    # Subjects belonging to this course
    subjects_result = (
        supabase.table("subjects")
        .select("id, name, description, sequence_number")
        .eq("course_id", course_id)
        .order("sequence_number")
        .execute()
    )

    subjects = subjects_result.data or []
    subject_ids = [s["id"] for s in subjects]

    if not subject_ids:
        return analytics

    # All lessons for the course subjects
    lessons_result = (
        supabase.table("lessons")
        .select(
            "id, subject_id, title, description, video_url, "
            "notes_url, lesson_number, duration_minutes"
        )
        .in_("subject_id", subject_ids)
        .order("lesson_number")
        .execute()
    )

    lessons = lessons_result.data or []
    analytics["total_lessons"] = len(lessons)

    # Student progress per subject
    progress_result = (
        supabase.table("student_progress")
        .select(
            "id, subject_id, progress_percentage, "
            "lessons_completed, quizzes_completed, "
            "average_score, last_activity"
        )
        .eq("student_id", student_id)
        .in_("subject_id", subject_ids)
        .execute()
    )

    progress_rows = progress_result.data or []
    progress_by_subject = {
        row["subject_id"]: row for row in progress_rows
    }

    # Build module progress for the dashboard
    subject_cards = []

    for subject in subjects:
        row = progress_by_subject.get(subject["id"], {})

        subject_lessons = [
            lesson for lesson in lessons
            if lesson.get("subject_id") == subject["id"]
        ]
        subject_lessons.sort(
            key=lambda x: x.get("lesson_number") or 0
        )

        subject_cards.append({
            "id": subject["id"],
            "name": subject["name"],
            "description": subject.get("description"),
            "progress": float(row.get("progress_percentage") or 0),
            "lessons_completed": int(row.get("lessons_completed") or 0),
            "total_lessons": len(subject_lessons),
            "quizzes_completed": int(row.get("quizzes_completed") or 0),
            "average_score": float(row.get("average_score") or 0),
            "last_activity": row.get("last_activity"),
            "lessons": subject_lessons,
        })

    analytics["subjects"] = subject_cards

    # Overall course progress is based on completed lessons,
    # not on averaging only the subjects that already have progress rows.
    analytics["lessons_completed"] = sum(
        int(r.get("lessons_completed") or 0)
        for r in progress_rows
    )

    if analytics["total_lessons"] > 0:
        analytics["progress"] = round(
            (analytics["lessons_completed"] / analytics["total_lessons"]) * 100,
            1,
        )

    score_values = [
        float(r.get("average_score") or 0)
        for r in progress_rows
        if r.get("average_score") is not None
    ]

    if score_values:
        analytics["average_score"] = round(
            sum(score_values) / len(score_values),
            1,
        )

    # Most recently active subject
    active_rows = [
        r for r in progress_rows
        if r.get("last_activity")
    ]

    if active_rows:
        active_rows.sort(
            key=lambda r: r.get("last_activity") or "",
            reverse=True,
        )

        current_subject_id = active_rows[0]["subject_id"]

        analytics["current_subject"] = next(
            (
                s for s in subject_cards
                if s["id"] == current_subject_id
            ),
            None,
        )

    # Fallback current subject: first subject in sequence
    if analytics["current_subject"] is None and subject_cards:
        analytics["current_subject"] = subject_cards[0]

    # Current lesson:
    # Your schema stores aggregate lesson completion by subject,
    # not a per-lesson completion table. Therefore we select the
    # next lesson after lessons_completed for the current subject.
    if analytics["current_subject"]:
        subject_id = analytics["current_subject"]["id"]
        completed = analytics["current_subject"]["lessons_completed"]

        subject_lessons = [
            lesson for lesson in lessons
            if lesson["subject_id"] == subject_id
        ]

        subject_lessons.sort(
            key=lambda x: x.get("lesson_number") or 0
        )

        if subject_lessons:
            index = min(completed, len(subject_lessons) - 1)
            analytics["current_lesson"] = subject_lessons[index]

    # Attendance
    if batch_id:
        attendance_result = (
            supabase.table("attendance")
            .select("id, status")
            .eq("student_id", student_id)
            .eq("batch_id", batch_id)
            .execute()
        )

        attendance_rows = attendance_result.data or []

        if attendance_rows:
            present = sum(
                1
                for row in attendance_rows
                if row.get("status") in ("present", "late")
            )

            analytics["attendance_percentage"] = round(
                (present / len(attendance_rows)) * 100,
                1,
            )

    return analytics


# ---------------------------------------------------------
# STUDENT DASHBOARD
# ---------------------------------------------------------
@student_bp.route("/dashboard")
def dashboard():

    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Student profile
    # -----------------------------------------------------
    profile_result = (
        supabase.table("student_profiles")
        .select("*")
        .eq("user_id", student_id)
        .limit(1)
        .execute()
    )

    profile = (
        profile_result.data[0]
        if profile_result.data
        else {}
    )

    # -----------------------------------------------------
    # Active enrollments + course information
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select(
            "id, student_id, course_id, batch_id, "
            "enrollment_date, status"
        )
        .eq("student_id", student_id)
        .eq("status", "active")
        .execute()
    )

    enrollments = enrollment_result.data or []

    course_ids = list({
        e["course_id"]
        for e in enrollments
        if e.get("course_id") is not None
    })

    courses = []

    if course_ids:
        course_result = (
            supabase.table("courses")
            .select(
                "id, name, short_description, description, "
                "duration, level, image_url, status"
            )
            .in_("id", course_ids)
            .eq("status", "active")
            .execute()
        )

        courses = course_result.data or []

    courses_by_id = {
        course["id"]: course
        for course in courses
    }

    # -----------------------------------------------------
    # Prepare learning cards
    # -----------------------------------------------------
    learning_courses = []

    for enrollment in enrollments:
        course = courses_by_id.get(enrollment["course_id"])

        if not course:
            continue

        analytics = get_course_analytics(
            student_id=student_id,
            course_id=course["id"],
            batch_id=enrollment.get("batch_id"),
        )

        learning_courses.append({
            **course,
            "enrollment_id": enrollment["id"],
            "batch_id": enrollment.get("batch_id"),
            "enrollment_date": enrollment.get("enrollment_date"),
            "progress": analytics["progress"],
            "lessons_completed": analytics["lessons_completed"],
            "total_lessons": analytics["total_lessons"],
            "average_score": analytics["average_score"],
            "attendance_percentage": analytics["attendance_percentage"],
            "subjects": analytics["subjects"],
            "current_subject": analytics["current_subject"],
            "current_lesson": analytics["current_lesson"],
        })

    # -----------------------------------------------------
    # Overall dashboard numbers
    # -----------------------------------------------------
    active_courses = len(learning_courses)

    total_lessons_completed = sum(
        c["lessons_completed"]
        for c in learning_courses
    )

    total_lessons = sum(
        c["total_lessons"]
        for c in learning_courses
    )

    if learning_courses:
        overall_progress = round(
            sum(c["progress"] for c in learning_courses)
            / len(learning_courses),
            1,
        )

        attendance_values = [
            c["attendance_percentage"]
            for c in learning_courses
            if c["attendance_percentage"] > 0
        ]

        overall_attendance = (
            round(
                sum(attendance_values) / len(attendance_values),
                1,
            )
            if attendance_values
            else 0
        )

        score_values = [
            c["average_score"]
            for c in learning_courses
            if c["average_score"] > 0
        ]

        overall_score = (
            round(sum(score_values) / len(score_values), 1)
            if score_values
            else 0
        )

    else:
        overall_progress = 0
        overall_attendance = 0
        overall_score = 0

    # -----------------------------------------------------
    # Continue learning
    # -----------------------------------------------------
    continue_course = None

    if learning_courses:
        continue_course = max(
            learning_courses,
            key=lambda c: c["progress"]
        )

    # -----------------------------------------------------
    # Upcoming assignments for the student's courses
    # -----------------------------------------------------
    assignments = []

    if course_ids:
        subject_result = (
            supabase.table("subjects")
            .select("id, course_id, name")
            .in_("course_id", course_ids)
            .execute()
        )

        subject_rows = subject_result.data or []
        subject_ids = [s["id"] for s in subject_rows]

        if subject_ids:
            assignment_result = (
                supabase.table("assignments")
                .select(
                    "id, subject_id, title, description, due_date"
                )
                .in_("subject_id", subject_ids)
                .order("due_date")
                .limit(5)
                .execute()
            )

            assignments = assignment_result.data or []

    # -----------------------------------------------------
    # Recent notifications
    # -----------------------------------------------------
    notification_result = (
        supabase.table("notifications")
        .select(
            "id, title, message, is_read, created_at"
        )
        .eq("user_id", student_id)
        .order("created_at", desc=True)
        .limit(5)
        .execute()
    )

    notifications = notification_result.data or []

    # -----------------------------------------------------
    # Certificate count
    # -----------------------------------------------------
    certificate_result = (
        supabase.table("certificates")
        .select("id", count="exact")
        .eq("student_id", student_id)
        .execute()
    )

    certificate_count = certificate_result.count or 0

    # -----------------------------------------------------
    # Render
    # -----------------------------------------------------
    return render_template(
        "student/dashboard.html",
        user=user,
        profile=profile,
        learning_courses=learning_courses,
        continue_course=continue_course,
        assignments=assignments,
        notifications=notifications,
        active_courses=active_courses,
        total_lessons_completed=total_lessons_completed,
        total_lessons=total_lessons,
        overall_progress=overall_progress,
        overall_attendance=overall_attendance,
        overall_score=overall_score,
        certificate_count=certificate_count,
    )


# ---------------------------------------------------------
# STUDENT CALENDAR
# ---------------------------------------------------------
@student_bp.route("/calendar")
def calendar():
    """
    Shows the logged-in student's classes using enrolled
    courses and their batches.

    Uses:
      enrollments -> batches -> courses
    """

    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get active enrollments
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select(
            "id, course_id, batch_id, enrollment_date, status"
        )
        .eq("student_id", student_id)
        .eq("status", "active")
        .execute()
    )

    enrollments = enrollment_result.data or []

    batch_ids = list({
        e.get("batch_id")
        for e in enrollments
        if e.get("batch_id") is not None
    })

    course_ids = list({
        e.get("course_id")
        for e in enrollments
        if e.get("course_id") is not None
    })

    batches = []
    courses = []

    # -----------------------------------------------------
    # Get batches
    # -----------------------------------------------------
    if batch_ids:
        batch_result = (
            supabase.table("batches")
            .select(
                "id, course_id, batch_name, teacher_id, "
                "start_date, end_date, start_time, end_time, "
                "mode, status"
            )
            .in_("id", batch_ids)
            .execute()
        )

        batches = batch_result.data or []

    # -----------------------------------------------------
    # Get enrolled courses
    # -----------------------------------------------------
    if course_ids:
        course_result = (
            supabase.table("courses")
            .select("id, name, image_url")
            .in_("id", course_ids)
            .execute()
        )

        courses = course_result.data or []

    courses_by_id = {
        course["id"]: course
        for course in courses
    }

    # -----------------------------------------------------
    # Build calendar events.
    #
    # A batch represents a class schedule from start_date
    # through end_date. We expose the batch date range to the
    # template rather than inventing individual class dates.
    # -----------------------------------------------------
    calendar_events = []

    for enrollment in enrollments:
        batch_id = enrollment.get("batch_id")

        if batch_id is None:
            continue

        batch = next(
            (
                item for item in batches
                if item.get("id") == batch_id
            ),
            None,
        )

        if not batch:
            continue

        course = courses_by_id.get(batch.get("course_id"), {})

        calendar_events.append({
            "enrollment_id": enrollment.get("id"),
            "batch_id": batch.get("id"),
            "course_id": batch.get("course_id"),
            "course_name": course.get("name", "Course"),
            "course_image": course.get("image_url"),
            "batch_name": batch.get("batch_name"),
            "teacher_id": batch.get("teacher_id"),
            "start_date": batch.get("start_date"),
            "end_date": batch.get("end_date"),
            "start_time": batch.get("start_time"),
            "end_time": batch.get("end_time"),
            "mode": batch.get("mode"),
            "status": batch.get("status"),
        })

    # Sort by start date/time where available.
    calendar_events.sort(
        key=lambda event: (
            event.get("start_date") or "9999-12-31",
            event.get("start_time") or "23:59:59",
        )
    )

    # -----------------------------------------------------
    # Split events into upcoming/current and previous.
    # We compare ISO date strings from PostgreSQL with today's
    # UTC date. This does not invent class dates.
    # -----------------------------------------------------
    today = datetime.now(timezone.utc).date().isoformat()

    upcoming_events = []
    previous_events = []

    for event in calendar_events:
        end_date = event.get("end_date") or event.get("start_date")

        if end_date and end_date < today:
            previous_events.append(event)
        else:
            upcoming_events.append(event)

    return render_template(
        "student/calendar.html",
        user=user,
        calendar_events=calendar_events,
        upcoming_events=upcoming_events,
        previous_events=previous_events,
        today=today,
    )


# ---------------------------------------------------------
# STUDY MATERIALS
# ---------------------------------------------------------
@student_bp.route("/materials/<int:subject_id>")
def materials(subject_id):
    """
    Shows study materials for a subject.

    Access is restricted to students who are actively enrolled
    in the course that owns this subject.
    """

    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get subject and its course
    # -----------------------------------------------------
    subject_result = (
        supabase.table("subjects")
        .select(
            "id, course_id, name, description, sequence_number"
        )
        .eq("id", subject_id)
        .limit(1)
        .execute()
    )

    if not subject_result.data:
        flash("Subject not found.", "error")
        return redirect(url_for("student.dashboard"))

    subject = subject_result.data[0]
    course_id = subject["course_id"]

    # -----------------------------------------------------
    # Verify active enrollment
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select(
            "id, course_id, batch_id, enrollment_date, status"
        )
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not enrollment_result.data:
        flash(
            "You must be enrolled in this course to access study materials.",
            "error",
        )
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    enrollment = enrollment_result.data[0]

    # -----------------------------------------------------
    # Get course
    # -----------------------------------------------------
    course_result = (
        supabase.table("courses")
        .select(
            "id, name, short_description, description, "
            "duration, level, image_url, status"
        )
        .eq("id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not course_result.data:
        flash("Course not found.", "error")
        return redirect(url_for("student.dashboard"))

    course = course_result.data[0]

    # -----------------------------------------------------
    # Get materials for this subject
    # -----------------------------------------------------
    material_result = (
        supabase.table("study_materials")
        .select(
            "id, subject_id, title, description, file_path, "
            "material_type, uploaded_by, created_at"
        )
        .eq("subject_id", subject_id)
        .order("created_at", desc=True)
        .execute()
    )

    materials_list = material_result.data or []

    return render_template(
        "student/materials.html",
        user=user,
        course=course,
        subject=subject,
        enrollment=enrollment,
        materials=materials_list,
    )


# ---------------------------------------------------------
# COURSE PAGE
# ---------------------------------------------------------

# ---------------------------------------------------------
# COURSE DETAILS / COURSE PREVIEW
# ---------------------------------------------------------
@student_bp.route("/course/<int:course_id>")
def course(course_id):
    """
    Course page.

    ENROLLED:
        Shows the complete course content, chapters, lessons,
        progress and learning information. Price is hidden.

    NOT ENROLLED:
        Shows course information, chapters/lesson counts and
        price. The student cannot access lessons. They must
        purchase the course first.
    """

    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get active course
    # -----------------------------------------------------
    course_result = (
        supabase.table("courses")
        .select(
            "id, name, short_description, description, "
            "duration, level, image_url, status, price"
        )
        .eq("id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not course_result.data:
        flash("Course not found.", "error")
        return redirect(url_for("student.courses"))

    course_data = course_result.data[0]

    # -----------------------------------------------------
    # Check whether the student is already enrolled
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select(
            "id, student_id, course_id, batch_id, "
            "enrollment_date, status"
        )
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    enrollment = (
        enrollment_result.data[0]
        if enrollment_result.data
        else None
    )

    is_enrolled = enrollment is not None

    # -----------------------------------------------------
    # Get chapters / subjects for both enrolled and
    # non-enrolled students.
    # -----------------------------------------------------
    subjects_result = (
        supabase.table("subjects")
        .select(
            "id, course_id, name, description, sequence_number"
        )
        .eq("course_id", course_id)
        .order("sequence_number")
        .execute()
    )

    subjects = subjects_result.data or []

    # -----------------------------------------------------
    # Get lesson counts. Full lesson content is exposed only
    # after enrollment.
    # -----------------------------------------------------
    total_lessons = 0

    for subject in subjects:
        lesson_result = (
            supabase.table("lessons")
            .select(
                "id, subject_id, title, description, video_url, "
                "notes_url, lesson_number, duration_minutes"
            )
            .eq("subject_id", subject["id"])
            .order("lesson_number")
            .execute()
        )

        subject_lessons = lesson_result.data or []
        subject["lesson_count"] = len(subject_lessons)
        total_lessons += len(subject_lessons)

        if is_enrolled:
            subject["lessons"] = subject_lessons
        else:
            # Chapter names/counts can be previewed, but lesson
            # content remains locked until purchase.
            subject["lessons"] = []

    # -----------------------------------------------------
    # ENROLLED COURSE
    # -----------------------------------------------------
    if is_enrolled:
        analytics = get_course_analytics(
            student_id=student_id,
            course_id=course_id,
            batch_id=enrollment.get("batch_id"),
        )

        # Never display the price on an enrolled course.
        course_data["price"] = None

        return render_template(
            "student/course-details.html",
            user=user,
            course=course_data,
            enrollment=enrollment,
            is_enrolled=True,
            subjects=analytics["subjects"],
            progress=analytics["progress"],
            lessons_completed=analytics["lessons_completed"],
            total_lessons=analytics["total_lessons"],
            average_score=analytics["average_score"],
            attendance_percentage=analytics["attendance_percentage"],
            current_subject=analytics["current_subject"],
            current_lesson=analytics["current_lesson"],
            total_course_lessons=total_lessons,
            price=None,
            amount=None,
        )

    # -----------------------------------------------------
    # NOT ENROLLED COURSE
    # -----------------------------------------------------
    amount = course_data.get("price") or 0

    return render_template(
        "student/course-details.html",
        user=user,
        course=course_data,
        enrollment=None,
        is_enrolled=False,
        subjects=subjects,
        progress=0,
        lessons_completed=0,
        total_lessons=total_lessons,
        average_score=0,
        attendance_percentage=0,
        current_subject=None,
        current_lesson=None,
        total_course_lessons=total_lessons,
        price=amount,
        amount=amount,
    )

@student_bp.route("/lesson/<int:lesson_id>")
def lesson(lesson_id):

    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    student_id = user["id"]

    lesson_result = (
        supabase.table("lessons")
        .select(
            "id, subject_id, title, description, video_url, "
            "notes_url, lesson_number, duration_minutes"
        )
        .eq("id", lesson_id)
        .limit(1)
        .execute()
    )

    if not lesson_result.data:
        flash("Lesson not found.", "error")
        return redirect(url_for("student.dashboard"))

    lesson_data = lesson_result.data[0]

    subject_result = (
        supabase.table("subjects")
        .select("id, course_id, name, description, sequence_number")
        .eq("id", lesson_data["subject_id"])
        .limit(1)
        .execute()
    )

    if not subject_result.data:
        flash("Lesson subject not found.", "error")
        return redirect(url_for("student.dashboard"))

    subject = subject_result.data[0]
    course_id = subject["course_id"]

    enrollment_result = (
        supabase.table("enrollments")
        .select("id, course_id, batch_id, status")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not enrollment_result.data:
        flash("You are not enrolled in this course.", "error")
        return redirect(url_for("student.dashboard"))

    course_result = (
        supabase.table("courses")
        .select("id, name, short_description, description")
        .eq("id", course_id)
        .limit(1)
        .execute()
    )

    if not course_result.data:
        flash("Course not found.", "error")
        return redirect(url_for("student.dashboard"))

    course_data = course_result.data[0]

    # Find all lessons in the same subject for navigation.
    subject_lessons_result = (
        supabase.table("lessons")
        .select(
            "id, subject_id, title, lesson_number, duration_minutes"
        )
        .eq("subject_id", subject["id"])
        .order("lesson_number")
        .execute()
    )

    subject_lessons = subject_lessons_result.data or []

    # Determine whether this lesson has already been completed
    # using the aggregate subject progress model.
    progress_result = (
        supabase.table("student_progress")
        .select(
            "id, progress_percentage, lessons_completed, "
            "quizzes_completed, average_score, last_activity"
        )
        .eq("student_id", student_id)
        .eq("subject_id", subject["id"])
        .limit(1)
        .execute()
    )

    progress_row = progress_result.data[0] if progress_result.data else {}
    lessons_completed = int(progress_row.get("lessons_completed") or 0)

    lesson_position = next(
        (
            index
            for index, item in enumerate(subject_lessons)
            if item["id"] == lesson_id
        ),
        None,
    )

    completed = (
        lesson_position is not None
        and lesson_position < lessons_completed
    )

    next_lesson = None
    if lesson_position is not None and lesson_position + 1 < len(subject_lessons):
        next_lesson = subject_lessons[lesson_position + 1]

    return render_template(
        "student/lessons.html",
        user=user,
        course=course_data,
        subject=subject,
        lesson=lesson_data,
        subject_lessons=subject_lessons,
        lessons_completed=lessons_completed,
        total_subject_lessons=len(subject_lessons),
        completed=completed,
        next_lesson=next_lesson,
    )


# ---------------------------------------------------------
# MARK LESSON COMPLETE
# ---------------------------------------------------------
@student_bp.route("/lesson/<int:lesson_id>/complete", methods=["POST"])
def complete_lesson(lesson_id):

    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    student_id = user["id"]

    lesson_result = (
        supabase.table("lessons")
        .select("id, subject_id, lesson_number")
        .eq("id", lesson_id)
        .limit(1)
        .execute()
    )

    if not lesson_result.data:
        flash("Lesson not found.", "error")
        return redirect(url_for("student.dashboard"))

    lesson_data = lesson_result.data[0]
    subject_id = lesson_data["subject_id"]

    subject_result = (
        supabase.table("subjects")
        .select("id, course_id, name")
        .eq("id", subject_id)
        .limit(1)
        .execute()
    )

    if not subject_result.data:
        flash("Subject not found.", "error")
        return redirect(url_for("student.dashboard"))

    subject = subject_result.data[0]
    course_id = subject["course_id"]

    enrollment_result = (
        supabase.table("enrollments")
        .select("id")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not enrollment_result.data:
        flash("You are not enrolled in this course.", "error")
        return redirect(url_for("student.dashboard"))

    # Get lessons in sequence for this subject.
    lessons_result = (
        supabase.table("lessons")
        .select("id, lesson_number")
        .eq("subject_id", subject_id)
        .order("lesson_number")
        .execute()
    )

    subject_lessons = lessons_result.data or []

    lesson_index = next(
        (
            index
            for index, item in enumerate(subject_lessons)
            if item["id"] == lesson_id
        ),
        None,
    )

    if lesson_index is None:
        flash("Lesson could not be located.", "error")
        return redirect(url_for("student.course", course_id=course_id))

    # Existing aggregate progress for this subject.
    progress_result = (
        supabase.table("student_progress")
        .select(
            "id, lessons_completed, quizzes_completed, "
            "average_score, progress_percentage"
        )
        .eq("student_id", student_id)
        .eq("subject_id", subject_id)
        .limit(1)
        .execute()
    )

    existing = progress_result.data[0] if progress_result.data else None
    current_completed = int(existing.get("lessons_completed") or 0) if existing else 0

    # Only the next incomplete lesson advances the counter.
    # This prevents clicking the same lesson repeatedly from inflating progress.
    if lesson_index >= current_completed:
        new_completed = min(lesson_index + 1, len(subject_lessons))
    else:
        new_completed = current_completed

    total_subject_lessons = len(subject_lessons)
    new_percentage = (
        round((new_completed / total_subject_lessons) * 100, 1)
        if total_subject_lessons
        else 0
    )

    payload = {
        "student_id": student_id,
        "subject_id": subject_id,
        "progress_percentage": new_percentage,
        "lessons_completed": new_completed,
        "quizzes_completed": int(existing.get("quizzes_completed") or 0) if existing else 0,
        "average_score": float(existing.get("average_score") or 0) if existing else 0,
        "last_activity": datetime.now(timezone.utc).isoformat(),
    }

    if existing:
        (
            supabase.table("student_progress")
            .update(payload)
            .eq("id", existing["id"])
            .execute()
        )
    else:
        supabase.table("student_progress").insert(payload).execute()

    flash("Lesson completed. Your progress has been updated.", "success")

    next_lesson = None
    if new_completed < len(subject_lessons):
        next_lesson = subject_lessons[new_completed]

    if next_lesson:
        return redirect(url_for("student.lesson", lesson_id=next_lesson["id"]))

    return redirect(url_for("student.course", course_id=course_id))

# ---------------------------------------------------------
# COURSE CATALOG / ALL COURSES
# ---------------------------------------------------------
@student_bp.route("/courses")
def courses():
    """
    Course Catalog:
    Shows ALL active CIIT courses.

    This is intentionally different from My Learning:
      - /student/courses     -> all active courses
      - /student/my-learning -> only courses already enrolled in
    """

    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get ALL active courses from the courses table.
    #
    # We use only columns that already exist in your current
    # course table. If you later add a price column, the
    # template can use course.get("price") safely.
    # -----------------------------------------------------
    course_result = (
        supabase.table("courses")
        .select(
            "id, name, short_description, description, "
            "duration, level, image_url, status, price"
        )
        .eq("status", "active")
        .order("name")
        .execute()
    )

    all_courses = course_result.data or []

    # -----------------------------------------------------
    # Get courses already purchased/enrolled by this student.
    # We DO NOT limit the course catalog to these rows.
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select(
            "id, student_id, course_id, batch_id, "
            "enrollment_date, status"
        )
        .eq("student_id", student_id)
        .execute()
    )

    enrollments = enrollment_result.data or []

    active_enrollments = [
        e for e in enrollments
        if e.get("status") == "active"
    ]

    enrolled_course_ids = {
        e.get("course_id")
        for e in active_enrollments
        if e.get("course_id") is not None
    }

    enrollment_by_course = {
        e.get("course_id"): e
        for e in active_enrollments
        if e.get("course_id") is not None
    }

    # -----------------------------------------------------
    # Add catalog state to every course.
    # -----------------------------------------------------
    catalog_courses = []

    for course in all_courses:
        course_id = course.get("id")
        is_enrolled = course_id in enrolled_course_ids

        catalog_courses.append({
            **course,
            "is_enrolled": is_enrolled,
            "enrollment": enrollment_by_course.get(course_id),
            # Optional for a future price column.
            "price": course.get("price"),
        })

    return render_template(
        "student/courses.html",
        user=user,
        courses=catalog_courses,
        page_type="catalog",
    )


# ---------------------------------------------------------
# MY LEARNING
# ---------------------------------------------------------
@student_bp.route("/my-learning")
def my_learning():
    """
    My Learning:
    Shows ONLY courses the logged-in student is already enrolled in.

    This is intentionally separate from /student/courses.
    """

    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get student's active enrollments only.
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select(
            "id, student_id, course_id, batch_id, "
            "enrollment_date, status"
        )
        .eq("student_id", student_id)
        .eq("status", "active")
        .execute()
    )

    enrollments = enrollment_result.data or []

    if not enrollments:
        return render_template(
            "student/my-learning.html",
            user=user,
            courses=[],
        )

    course_ids = list({
        e.get("course_id")
        for e in enrollments
        if e.get("course_id") is not None
    })

    if not course_ids:
        return render_template(
            "student/my-learning.html",
            user=user,
            courses=[],
        )

    # -----------------------------------------------------
    # Get the student's enrolled courses.
    # -----------------------------------------------------
    course_result = (
        supabase.table("courses")
        .select(
            "id, name, short_description, description, "
            "duration, level, image_url, status"
        )
        .in_("id", course_ids)
        .eq("status", "active")
        .execute()
    )

    course_rows = course_result.data or []

    courses_by_id = {
        course["id"]: course
        for course in course_rows
    }

    # -----------------------------------------------------
    # Build learning cards with progress and analytics.
    # -----------------------------------------------------
    learning_courses = []

    for enrollment in enrollments:

        course = courses_by_id.get(
            enrollment.get("course_id")
        )

        if not course:
            continue

        analytics = get_course_analytics(
            student_id=student_id,
            course_id=course["id"],
            batch_id=enrollment.get("batch_id"),
        )

        learning_courses.append({
            **course,

            "enrollment_id": enrollment["id"],
            "batch_id": enrollment.get("batch_id"),
            "enrollment_date": enrollment.get(
                "enrollment_date"
            ),

            "progress": analytics["progress"],
            "lessons_completed": analytics[
                "lessons_completed"
            ],
            "total_lessons": analytics[
                "total_lessons"
            ],

            "average_score": analytics[
                "average_score"
            ],

            "attendance_percentage": analytics[
                "attendance_percentage"
            ],

            "subjects": analytics["subjects"],

            "current_subject": analytics[
                "current_subject"
            ],

            "current_lesson": analytics[
                "current_lesson"
            ],

            "is_enrolled": True,
        })

    return render_template(
        "student/my-learning.html",
        user=user,
        courses=learning_courses,
    )


# ---------------------------------------------------------
# PAYMENT PAGE
# ---------------------------------------------------------
@student_bp.route("/course/<int:course_id>/payment")
def payment(course_id):
    """
    Displays the payment page for a course.

    This route does NOT create an enrollment.
    Enrollment must happen only after payment is successfully
    verified by the payment gateway.
    """

    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get active course
    # -----------------------------------------------------
    course_result = (
        supabase.table("courses")
        .select(
            "id, name, short_description, description, "
            "duration, level, image_url, status, price"
        )
        .eq("id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not course_result.data:
        flash("Course not found.", "error")
        return redirect(url_for("student.courses"))

    course = course_result.data[0]

    # -----------------------------------------------------
    # Already enrolled? No purchase required.
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select("id, course_id, batch_id, enrollment_date, status")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if enrollment_result.data:
        flash("You are already enrolled in this course.", "info")
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    # -----------------------------------------------------
    # Get chapters / subjects
    # -----------------------------------------------------
    subjects_result = (
        supabase.table("subjects")
        .select(
            "id, course_id, name, description, sequence_number"
        )
        .eq("course_id", course_id)
        .order("sequence_number")
        .execute()
    )

    subjects = subjects_result.data or []

    # -----------------------------------------------------
    # Get lesson count for each chapter
    # -----------------------------------------------------
    total_lessons = 0

    for subject in subjects:
        lesson_result = (
            supabase.table("lessons")
            .select("id", count="exact")
            .eq("subject_id", subject["id"])
            .execute()
        )

        subject["lesson_count"] = lesson_result.count or 0
        total_lessons += subject["lesson_count"]

    amount = course.get("price") or 0

    return render_template(
        "student/payment.html",
        user=user,
        course=course,
        subjects=subjects,
        total_lessons=total_lessons,
        amount=amount,
    )


# ---------------------------------------------------------
# CREATE PENDING PAYMENT
# ---------------------------------------------------------
@student_bp.route("/course/<int:course_id>/payment/create", methods=["POST"])
def create_payment(course_id):
    """
    Creates a pending payment record.

    IMPORTANT:
    This does NOT create an enrollment.
    The enrollment will be created only after a verified
    successful payment.
    """

    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # Get active course and price.
    course_result = (
        supabase.table("courses")
        .select(
            "id, name, short_description, description, "
            "duration, level, image_url, status, price"
        )
        .eq("id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not course_result.data:
        flash("Course is not available.", "error")
        return redirect(url_for("student.courses"))

    course = course_result.data[0]
    amount = float(course.get("price") or 0)

    # Do not allow another purchase if already enrolled.
    enrollment_result = (
        supabase.table("enrollments")
        .select("id")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if enrollment_result.data:
        flash("You are already enrolled in this course.", "info")
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    # Create a pending payment only.
    payment_result = (
        supabase.table("course_payments")
        .insert({
            "student_id": student_id,
            "course_id": course_id,
            "amount": amount,
            "payment_status": "pending",
        })
        .execute()
    )

    if not payment_result.data:
        flash("Could not create the payment request.", "error")
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    payment = payment_result.data[0]

    return render_template(
        "student/payment-checkout.html",
        user=user,
        course=course,
        payment=payment,
        amount=amount,
    )


# ---------------------------------------------------------
# TEMPORARY / MOCK PAYMENT SUCCESS
# ---------------------------------------------------------
@student_bp.route(
    "/course/payment/<int:payment_id>/mock-success",
    methods=["POST"]
)
def mock_payment_success(payment_id):
    """
    TEMPORARY payment simulation for development/testing.

    This route must be replaced by real payment verification
    (e.g. Razorpay) before production use.

    Flow:
        pending payment
             ↓
        mock success
             ↓
        payment = paid
             ↓
        create enrollment
    """

    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # -----------------------------------------------------
    # Get pending payment
    # -----------------------------------------------------
    payment_result = (
        supabase.table("course_payments")
        .select(
            "id, student_id, course_id, amount, "
            "payment_status, payment_method, transaction_id"
        )
        .eq("id", payment_id)
        .eq("student_id", student_id)
        .limit(1)
        .execute()
    )

    if not payment_result.data:
        flash("Payment request not found.", "error")
        return redirect(url_for("student.courses"))

    payment = payment_result.data[0]

    if payment.get("payment_status") == "paid":
        flash("This payment has already been completed.", "info")
        return redirect(
            url_for(
                "student.course",
                course_id=payment["course_id"]
            )
        )

    if payment.get("payment_status") != "pending":
        flash("This payment is no longer available.", "error")
        return redirect(
            url_for(
                "student.course",
                course_id=payment["course_id"]
            )
        )

    course_id = payment["course_id"]

    # -----------------------------------------------------
    # Verify the student is not already enrolled
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .select("id")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if enrollment_result.data:
        # Payment can be marked paid, but don't create
        # a duplicate enrollment.
        supabase.table("course_payments").update({
            "payment_status": "paid",
            "payment_method": "mock",
            "transaction_id": f"MOCK-{payment_id}",
            "paid_at": "now()",
        }).eq("id", payment_id).execute()

        flash("You are already enrolled in this course.", "info")

        return redirect(
            url_for(
                "student.course",
                course_id=course_id
            )
        )

    # -----------------------------------------------------
    # Mark payment as paid
    # -----------------------------------------------------
    paid_result = (
        supabase.table("course_payments")
        .update({
            "payment_status": "paid",
            "payment_method": "mock",
            "transaction_id": f"MOCK-{payment_id}",
        })
        .eq("id", payment_id)
        .eq("student_id", student_id)
        .eq("payment_status", "pending")
        .execute()
    )

    if not paid_result.data:
        flash(
            "Could not complete the temporary payment.",
            "error",
        )
        return redirect(
            url_for(
                "student.payment",
                course_id=course_id
            )
        )

    # -----------------------------------------------------
    # Create enrollment ONLY after payment is paid
    # -----------------------------------------------------
    enrollment_result = (
        supabase.table("enrollments")
        .insert({
            "student_id": student_id,
            "course_id": course_id,
            "status": "active",
        })
        .execute()
    )

    if not enrollment_result.data:
        # Payment is already paid. Do not silently pretend
        # enrollment succeeded.
        flash(
            "Payment succeeded, but enrollment could not be created. "
            "Please contact the administrator.",
            "error",
        )
        return redirect(
            url_for(
                "student.course",
                course_id=course_id
            )
        )

    flash(
        "Payment successful. You are now enrolled in the course.",
        "success",
    )

    return redirect(
        url_for(
            "student.course",
            course_id=course_id
        )
    )


# ---------------------------------------------------------
# START COURSE PURCHASE
# ---------------------------------------------------------
@student_bp.route("/course/<int:course_id>/buy", methods=["POST"])
def buy_course(course_id):
    """
    Opens the payment page.

    IMPORTANT:
    Clicking Buy Course does NOT create an enrollment.
    The payment-success callback will create the enrollment
    after the payment gateway confirms the payment.
    """

    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    # Verify course exists and is active.
    course_result = (
        supabase.table("courses")
        .select("id, name, status, price")
        .eq("id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not course_result.data:
        flash("Course is not available.", "error")
        return redirect(url_for("student.courses"))

    # Prevent an already-enrolled student from purchasing again.
    enrollment_result = (
        supabase.table("enrollments")
        .select("id")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if enrollment_result.data:
        flash("You are already enrolled in this course.", "info")
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    # IMPORTANT: no INSERT into enrollments here.
    return redirect(
        url_for("student.payment", course_id=course_id)
    )


# ---------------------------------------------------------
# STUDENT ASSIGNMENTS
# ---------------------------------------------------------
@student_bp.route("/assignments")
def assignments():
    """Show assignments belonging only to the student's active courses."""
    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    enrollment_result = (
        supabase.table("enrollments")
        .select("course_id")
        .eq("student_id", student_id)
        .eq("status", "active")
        .execute()
    )

    course_ids = list({
        row.get("course_id")
        for row in (enrollment_result.data or [])
        if row.get("course_id") is not None
    })

    assignment_cards = []

    if course_ids:
        subject_result = (
            supabase.table("subjects")
            .select("id, course_id, name")
            .in_("course_id", course_ids)
            .execute()
        )

        subjects = subject_result.data or []
        subject_ids = [row["id"] for row in subjects]

        if subject_ids:
            assignment_result = (
                supabase.table("assignments")
                .select(
                    "id, subject_id, title, description, "
                    "due_date, created_at"
                )
                .in_("subject_id", subject_ids)
                .order("due_date")
                .execute()
            )

            assignments_rows = assignment_result.data or []

            subject_by_id = {
                row["id"]: row for row in subjects
            }

            course_result = (
                supabase.table("courses")
                .select("id, name")
                .in_("id", course_ids)
                .execute()
            )

            course_by_id = {
                row["id"]: row
                for row in (course_result.data or [])
            }

            assignment_ids = [row["id"] for row in assignments_rows]

            submissions_by_assignment = {}

            if assignment_ids:
                submission_result = (
                    supabase.table("assignment_submissions")
                    .select(
                        "id, assignment_id, student_id, "
                        "file_path, submitted_at, marks, feedback"
                    )
                    .eq("student_id", student_id)
                    .in_("assignment_id", assignment_ids)
                    .order("submitted_at", desc=True)
                    .execute()
                )

                for submission in (submission_result.data or []):
                    # Keep the latest submission for each assignment.
                    if submission["assignment_id"] not in submissions_by_assignment:
                        submissions_by_assignment[
                            submission["assignment_id"]
                        ] = submission

            for assignment in assignments_rows:
                subject = subject_by_id.get(
                    assignment["subject_id"], {}
                )
                course = course_by_id.get(
                    subject.get("course_id"), {}
                )
                submission = submissions_by_assignment.get(
                    assignment["id"]
                )

                if submission:
                    if submission.get("marks") is not None:
                        status = f"Marks: {submission['marks']}"
                    else:
                        status = "Submitted"
                else:
                    status = "Not Submitted"

                assignment_cards.append({
                    **assignment,
                    "subject_name": subject.get("name"),
                    "course_name": course.get("name", "Course"),
                    "submission": submission,
                    "submission_status": status,
                })

    return render_template(
        "student/assignments.html",
        user=user,
        assignments=assignment_cards,
    )


# ---------------------------------------------------------
# ASSIGNMENT DETAILS
# ---------------------------------------------------------
@student_bp.route("/assignment/<int:assignment_id>")
def assignment(assignment_id):
    """Show one assignment, but only if the student is enrolled."""
    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    assignment_result = (
        supabase.table("assignments")
        .select(
            "id, subject_id, title, description, "
            "due_date, created_by, created_at"
        )
        .eq("id", assignment_id)
        .limit(1)
        .execute()
    )

    if not assignment_result.data:
        flash("Assignment not found.", "error")
        return redirect(url_for("student.assignments"))

    assignment_data = assignment_result.data[0]

    subject_result = (
        supabase.table("subjects")
        .select("id, course_id, name, description")
        .eq("id", assignment_data["subject_id"])
        .limit(1)
        .execute()
    )

    if not subject_result.data:
        flash("Assignment chapter not found.", "error")
        return redirect(url_for("student.assignments"))

    subject = subject_result.data[0]
    course_id = subject["course_id"]

    enrollment_result = (
        supabase.table("enrollments")
        .select("id, course_id, batch_id, status")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not enrollment_result.data:
        flash(
            "You must be enrolled in this course to access the assignment.",
            "error",
        )
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    course_result = (
        supabase.table("courses")
        .select("id, name")
        .eq("id", course_id)
        .limit(1)
        .execute()
    )

    course = (
        course_result.data[0]
        if course_result.data
        else {"id": course_id, "name": "Course"}
    )

    submission_result = (
        supabase.table("assignment_submissions")
        .select(
            "id, assignment_id, student_id, file_path, "
            "submitted_at, marks, feedback"
        )
        .eq("assignment_id", assignment_id)
        .eq("student_id", student_id)
        .order("submitted_at", desc=True)
        .limit(1)
        .execute()
    )

    submission = (
        submission_result.data[0]
        if submission_result.data
        else None
    )

    return render_template(
        "student/assignment-details.html",
        user=user,
        assignment=assignment_data,
        subject=subject,
        course=course,
        submission=submission,
    )
@student_bp.route("/results")
def tests_results():
    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    student_id = user["id"]

    result = (
        supabase.table("quiz_attempts")
        .select(
            "id, quiz_id, score, total_questions, percentage, "
            "started_at, completed_at, "
            "quizzes(title, subject_id, subjects(name, course_id, courses(name)))"
        )
        .eq("student_id", student_id)
        .order("completed_at", desc=True)
        .execute()
    )

    results = []

    for row in (result.data or []):
        quiz = row.get("quizzes") or {}
        subject = quiz.get("subjects") or {}
        course = subject.get("courses") or {}

        results.append({
            "id": row.get("id"),
            "title": quiz.get("title") or "Test",
            "course_name": course.get("name"),
            "subject_name": subject.get("name"),
            "score": row.get("score") or 0,
            "total_questions": row.get("total_questions") or 0,
            "percentage": row.get("percentage") or 0,
            "completed_at": row.get("completed_at"),
        })

    return render_template(
        "student/results.html",
        results=results
    )
@student_bp.route("/progress")
def progress():
    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    student_id = user["id"]

    # Get active enrollments
    enrollment_result = (
        supabase.table("enrollments")
        .select("course_id")
        .eq("student_id", student_id)
        .eq("status", "active")
        .execute()
    )

    course_ids = [
        row["course_id"]
        for row in (enrollment_result.data or [])
    ]

    courses = []
    total_lessons_completed = 0
    total_lessons = 0
    total_score = 0
    score_count = 0

    if course_ids:

        # Get enrolled courses
        course_result = (
            supabase.table("courses")
            .select("id, name, level")
            .in_("id", course_ids)
            .eq("status", "active")
            .execute()
        )

        # Get subjects for these courses
        subject_result = (
            supabase.table("subjects")
            .select("id, course_id")
            .in_("course_id", course_ids)
            .execute()
        )

        subjects = subject_result.data or []

        subject_ids = [s["id"] for s in subjects]

        # Get student progress
        progress_data = []

        if subject_ids:
            progress_result = (
                supabase.table("student_progress")
                .select(
                    "subject_id, progress_percentage, "
                    "lessons_completed, average_score"
                )
                .eq("student_id", student_id)
                .in_("subject_id", subject_ids)
                .execute()
            )

            progress_data = progress_result.data or []

        for course in (course_result.data or []):

            course_subjects = [
                s for s in subjects
                if s["course_id"] == course["id"]
            ]

            course_progress = [
                p for p in progress_data
                if p["subject_id"] in [
                    s["id"] for s in course_subjects
                ]
            ]

            lessons_completed = sum(
                int(p.get("lessons_completed") or 0)
                for p in course_progress
            )

            progress_values = [
                float(p.get("progress_percentage") or 0)
                for p in course_progress
            ]

            score_values = [
                float(p.get("average_score") or 0)
                for p in course_progress
                if p.get("average_score") is not None
            ]

            course_progress_percentage = (
                sum(progress_values) / len(progress_values)
                if progress_values
                else 0
            )

            average_score = (
                sum(score_values) / len(score_values)
                if score_values
                else 0
            )

            total_lessons_completed += lessons_completed
            total_lessons += len(course_progress)

            if score_values:
                total_score += sum(score_values)
                score_count += len(score_values)

            courses.append({
                "id": course["id"],
                "name": course["name"],
                "level": course.get("level"),
                "lessons_completed": lessons_completed,
                "total_lessons": len(course_progress),
                "progress": round(course_progress_percentage, 1),
                "average_score": round(average_score, 1),
            })

    overall_progress = (
        sum(c["progress"] for c in courses) / len(courses)
        if courses
        else 0
    )

    overall_score = (
        total_score / score_count
        if score_count
        else 0
    )

    return render_template(
        "student/progress.html",
        courses=courses,
        overall_progress=round(overall_progress, 1),
        total_lessons_completed=total_lessons_completed,
        overall_score=round(overall_score, 1)
    )
@student_bp.route("/certificates")
def certificates():
    user = get_current_student()

    if not user:
        return redirect(url_for("auth.login"))

    student_id = user["id"]

    result = (
        supabase.table("certificates")
        .select(
            "id, course_id, certificate_number, "
            "issue_date, certificate_url, courses(name)"
        )
        .eq("student_id", student_id)
        .order("issue_date", desc=True)
        .execute()
    )

    certificates = []

    for row in (result.data or []):
        course = row.get("courses") or {}

        certificates.append({
            "id": row.get("id"),
            "course_name": course.get("name") or "Completed Course",
            "certificate_number": row.get("certificate_number"),
            "issue_date": row.get("issue_date"),
            "certificate_url": row.get("certificate_url"),
        })

    return render_template(
        "student/certificates.html",
        certificates=certificates
    )
# ---------------------------------------------------------
# SUBMIT ASSIGNMENT
# ---------------------------------------------------------
@student_bp.route(
    "/assignment/<int:assignment_id>/submit",
    methods=["POST"]
)
def submit_assignment(assignment_id):
    """
    Save a student's assignment submission.

    The current database only has file_path for the uploaded file.
    This implementation stores the uploaded file under
    static/uploads/assignments and saves that relative path.
    """
    user = get_current_student()

    if not user:
        session.clear()
        return redirect(url_for("auth.login"))

    if user.get("role") != "student":
        flash("Student access is required.", "error")
        return redirect("/")

    student_id = user["id"]

    assignment_result = (
        supabase.table("assignments")
        .select("id, subject_id, due_date")
        .eq("id", assignment_id)
        .limit(1)
        .execute()
    )

    if not assignment_result.data:
        flash("Assignment not found.", "error")
        return redirect(url_for("student.assignments"))

    assignment_data = assignment_result.data[0]

    subject_result = (
        supabase.table("subjects")
        .select("id, course_id")
        .eq("id", assignment_data["subject_id"])
        .limit(1)
        .execute()
    )

    if not subject_result.data:
        flash("Assignment chapter not found.", "error")
        return redirect(url_for("student.assignments"))

    course_id = subject_result.data[0]["course_id"]

    enrollment_result = (
        supabase.table("enrollments")
        .select("id")
        .eq("student_id", student_id)
        .eq("course_id", course_id)
        .eq("status", "active")
        .limit(1)
        .execute()
    )

    if not enrollment_result.data:
        flash(
            "You must be enrolled in this course to submit the assignment.",
            "error",
        )
        return redirect(
            url_for("student.course", course_id=course_id)
        )

    uploaded_file = request.files.get("file")

    if not uploaded_file or not uploaded_file.filename:
        flash("Please choose a file before submitting.", "error")
        return redirect(
            url_for(
                "student.assignment",
                assignment_id=assignment_id,
            )
        )

    filename = secure_filename(uploaded_file.filename)

    if not filename:
        flash("Invalid file name.", "error")
        return redirect(
            url_for(
                "student.assignment",
                assignment_id=assignment_id,
            )
        )

    upload_dir = os.path.join(
        os.getcwd(),
        "static",
        "uploads",
        "assignments",
    )
    os.makedirs(upload_dir, exist_ok=True)

    unique_filename = (
        f"{student_id}_{assignment_id}_"
        f"{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}_"
        f"{filename}"
    )

    file_path = os.path.join(upload_dir, unique_filename)
    uploaded_file.save(file_path)

    relative_path = (
        f"/static/uploads/assignments/{unique_filename}"
    )

    # Keep the existing schema simple: each submission is a row.
    submission_result = (
        supabase.table("assignment_submissions")
        .insert({
            "assignment_id": assignment_id,
            "student_id": student_id,
            "file_path": relative_path,
        })
        .execute()
    )

    if not submission_result.data:
        # Remove the local file if the database insert failed.
        try:
            os.remove(file_path)
        except OSError:
            pass

        flash(
            "The file was uploaded, but the submission could not be saved.",
            "error",
        )
        return redirect(
            url_for(
                "student.assignment",
                assignment_id=assignment_id,
            )
        )

    flash("Assignment submitted successfully.", "success")

    return redirect(
        url_for(
            "student.assignment",
            assignment_id=assignment_id,
        )
    )
