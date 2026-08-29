from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from services.supabase_client import supabase

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET"])
def login_page():
    return render_template("login.html")


@auth_bp.route("/register", methods=["GET"])
def register_page():
    return render_template("register.html")


@auth_bp.route("/register", methods=["POST"])
def register():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    mobile = request.form.get("mobile", "").strip()
    whatsapp = request.form.get("whatsapp", "").strip()
    role = request.form.get("role", "").strip().lower()

    # Only these roles can be selected from public registration.
    # Admin accounts must be created separately.
    if role not in {"student", "teacher"}:
        flash("Please select Student or Teacher.", "error")
        return redirect(url_for("auth.register_page"))

    if not full_name or not email or not password:
        flash("Please fill all required fields.", "error")
        return redirect(url_for("auth.register_page"))

    if len(password) < 6:
        flash("Password must contain at least 6 characters.", "error")
        return redirect(url_for("auth.register_page"))

    try:
        # Create account in Supabase Authentication.
        auth_response = supabase.auth.sign_up({
            "email": email,
            "password": password
        })

        if not auth_response.user:
            flash("Registration failed. Please try again.", "error")
            return redirect(url_for("auth.register_page"))

        auth_user = auth_response.user

        # Create the CIIT application profile.
        profile = {
            "auth_user_id": str(auth_user.id),
            "full_name": full_name,
            "email": email,
            "mobile": mobile,
            "whatsapp": whatsapp,
            "role": role,
            "status": "active"
        }

        user_response = supabase.table("users").insert(profile).execute()

        if not user_response.data:
            flash("Account was created, but the CIIT profile could not be created.", "error")
            return redirect(url_for("auth.login_page"))

        print(f"REGISTRATION SUCCESS | {email} | role={role}")

        flash(
            f"Registration successful as {role.title()}. Please login.",
            "success"
        )
        return redirect(url_for("auth.login_page"))

    except Exception as e:
        print("REGISTRATION ERROR:", type(e).__name__, str(e))

        # Show a useful message for duplicate email/account errors.
        error_text = str(e).lower()

        if "already registered" in error_text or "already exists" in error_text:
            flash("This email is already registered. Please login.", "error")
        else:
            flash("Registration failed. Please check your details and try again.", "error")

        return redirect(url_for("auth.register_page"))


@auth_bp.route("/login", methods=["POST"])
def login():
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    if not email or not password:
        flash("Email and password are required.", "error")
        return redirect(url_for("auth.login_page"))

    try:
        auth_response = supabase.auth.sign_in_with_password({
            "email": email,
            "password": password
        })

        if not auth_response.user:
            flash("Invalid email or password.", "error")
            return redirect(url_for("auth.login_page"))

        auth_user_id = str(auth_response.user.id)

        # Find the CIIT profile created during registration.
        result = (
            supabase.table("users")
            .select("id, auth_user_id, full_name, email, role, status")
            .eq("auth_user_id", auth_user_id)
            .limit(1)
            .execute()
        )

        if not result.data:
            supabase.auth.sign_out()
            flash(
                "Login succeeded, but the CIIT profile was not found. "
                "Please contact the administrator.",
                "error"
            )
            return redirect(url_for("auth.login_page"))

        user = result.data[0]
        role = (user.get("role") or "").strip().lower()
        status = (user.get("status") or "").strip().lower()

        if status != "active":
            supabase.auth.sign_out()
            flash("Your account is inactive. Please contact the administrator.", "error")
            return redirect(url_for("auth.login_page"))

        if role not in {"student", "teacher", "admin"}:
            supabase.auth.sign_out()
            flash("Invalid account role. Please contact the administrator.", "error")
            return redirect(url_for("auth.login_page"))

        # Store logged-in user information in Flask session.
        session.clear()
        session["user_id"] = user["id"]
        session["auth_user_id"] = auth_user_id
        session["full_name"] = user["full_name"]
        session["email"] = user["email"]
        session["role"] = role

        print(f"LOGIN SUCCESS | {user['email']} | role={role}")

        # Role-based dashboard.
        if role == "student":
            return redirect(url_for("student.dashboard"))

        if role == "teacher":
            return redirect(url_for("teacher.dashboard"))

        if role == "admin":
            return redirect(url_for("admin.dashboard"))

        supabase.auth.sign_out()
        session.clear()
        flash("Unable to determine dashboard.", "error")
        return redirect(url_for("auth.login_page"))

    except Exception as e:
        print("LOGIN ERROR:", type(e).__name__, str(e))
        session.clear()
        flash("Invalid email or password.", "error")
        return redirect(url_for("auth.login_page"))


@auth_bp.route("/logout")
def logout():
    try:
        supabase.auth.sign_out()
    except Exception:
        pass

    session.clear()
    return redirect(url_for("auth.login_page"))