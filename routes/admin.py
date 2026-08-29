from flask import Blueprint, render_template, session, redirect, url_for

admin_bp = Blueprint(
    "admin",
    __name__,
    url_prefix="/admin"
)


@admin_bp.route("/dashboard")
def dashboard():

    if "user_id" not in session:
        return redirect(url_for("auth.login_page"))

    if session.get("role") != "admin":
        return "Access denied", 403

    return render_template(
        "admin/dashboard.html",
        user=session
    )