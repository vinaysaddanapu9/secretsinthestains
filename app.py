from flask import Flask, render_template, request, redirect, session, url_for,make_response
from flask_wtf.csrf import CSRFProtect
from routes import internship
from routes.message import save_message, get_messages
from routes.webinar import webinar_bp,get_all_webinars, get_past_webinars, get_webinar_registrations
from werkzeug.security import generate_password_hash, check_password_hash
from routes.auth_utils import admin_required
from routes.certificate import certificate_bp
from scheduler import start_scheduler
from routes.quiz import quiz_bp
from dotenv import load_dotenv
from flask import send_from_directory
from routes.payment import payment_bp
import os

load_dotenv()   # Loads DATABASE_URL from .env (ignored on Render)

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD_HASH = generate_password_hash("KanDukuri@99")

app = Flask(__name__)
app.secret_key = "SecretsInTheStains_AdminPanel_2026@SecureKey"

app.register_blueprint(quiz_bp)
app.register_blueprint(webinar_bp)
app.register_blueprint(certificate_bp)
app.register_blueprint(payment_bp)

csrf = CSRFProtect(app)

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("FLASK_ENV") == "production"
)

@app.before_request
def redirect_non_www():
   if request.host == 'secretsinthestains.in':
        return redirect(
            request.url.replace(
                'https://secretsinthestains.in',
                'https://www.secretsinthestains.in'
            ),
            code=301
        )


# Prevent browser caching
@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


@app.route('/sitemap.xml')
def sitemap():
    return send_from_directory('static', 'sitemap.xml')

@app.route('/robots.txt')
def robots():
    return send_from_directory('static', 'robots.txt')

# ADMIN LOGIN (basic version)
@app.route('/admin-login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        if username == ADMIN_USERNAME and check_password_hash(ADMIN_PASSWORD_HASH, password):
            session['admin'] = True
            session.permanent = True

            return redirect('/admin')
        else:
            return render_template("admin_login.html", error="Invalid credentials")

    return render_template("admin_login.html")

# ADMIN DASHBOARD (protected)
@app.route('/admin')
@admin_required
def admin():

    applications = internship.get_all_applications()
    messages = get_messages()
    webinar_registrations = get_webinar_registrations()

    webinar_success = request.args.get("webinar_success")

    response = make_response(render_template(
        "admin.html",
        applications=applications,
        messages=messages,
        webinar_registrations=webinar_registrations,
        webinar_success=webinar_success
    ))

    return response

# LOGOUT
@app.route('/logout')
def logout():
    session.clear()
    return redirect('/admin-login')


@app.route("/")
def home():
    return render_template("index.html")

@app.route("/programs")
def programs():
    return render_template("programs.html")

@app.route("/blogs")
def blogs():
    return render_template("blogs.html")

@app.route("/about")
def about():
    return render_template("about.html")

@app.route('/internships')
def internships():
    success = request.args.get("success")
    error = request.args.get("error")
    return render_template(
        "internships.html",
        success=success,
        error=error
    )

@app.route('/submit-internship', methods=['POST'])
def submit_internship():
    # Get values safely
    name = request.form.get('name', '').strip()
    email = request.form.get('email', '').strip()
    college = request.form.get('college', '').strip()
    domain = request.form.get('domain', '').strip()
    phone = request.form.get('phone', '').strip()

    # Server-side validation
    if not name or not email or not college or not domain or not phone:
        return redirect(url_for(
            'internships',
            error='Please fill all required fields.'
        ))

    # Optional: prevent default option submission
    if domain == 'Choose a domain' or domain == 'Select Domain':
        return redirect(url_for(
            'internships',
            error='Please select a valid internship domain.'
        ))

    try:
        internship.save_application(name, email, college, domain, phone)
        return redirect(url_for('internships', success=1))

    except Exception as e:
        return redirect(url_for('internships', error=str(e)))

@app.route('/contact', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        message = request.form['message']

        save_message(name, email, message)

        return redirect(url_for('contact', sent='1'))

    success = request.args.get('sent')
    return render_template("contact.html", success=success)

@app.route("/admin/webinars")
@admin_required
def admin_webinars():
    webinars = get_all_webinars()
    return render_template(
        "/webinar/admin_webinars.html",
        webinars=webinars
    )

@app.route('/webinars')
def all_webinars():
    webinars = get_past_webinars()
    return render_template('/webinar/all_webinars.html', webinars=webinars)

@app.route("/alumni")
def alumni():
    return render_template("alumni.html")


if __name__ == "__main__":
    start_scheduler()
    app.run(host="0.0.0.0", port=5000, debug=True)
