from flask import Flask, render_template

from routes.auth import auth_bp
from routes.student import student_bp
from routes.teacher import teacher_bp
from routes.admin import admin_bp


app = Flask(__name__)

# Flask session secret.
# For production, move this to an environment variable.
app.secret_key = "ciit-development-secret-change-later"


# Register all blueprints.
app.register_blueprint(auth_bp)
app.register_blueprint(student_bp)
app.register_blueprint(teacher_bp)
app.register_blueprint(admin_bp)


# ------------------------------------------------------------
# Debug: print teacher endpoints once at startup
# ------------------------------------------------------------

print("======================================")
print("REGISTERED TEACHER ENDPOINTS:")

for rule in app.url_map.iter_rules():
    if rule.endpoint.startswith("teacher."):
        print(f"{rule.endpoint} -> {rule.rule}")

print("======================================")


# ------------------------------------------------------------
# CIIT Landing Page
# ------------------------------------------------------------

@app.route("/")
def home():
    return render_template("index.html")


# ------------------------------------------------------------
# Run Flask
# ------------------------------------------------------------

if __name__ == "__main__":
    app.run(
        debug=True,
        host="127.0.0.1",
        port=5000
    )