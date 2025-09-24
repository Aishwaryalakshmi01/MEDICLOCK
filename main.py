import json
import time
import random
import threading
import pytz
import os
from datetime import datetime, timedelta, date
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from flask_mail import Mail, Message
from flask_login import UserMixin, LoginManager, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from flask_migrate import Migrate
from pywebpush import webpush, WebPushException
from googletrans import Translator
from deep_translator import GoogleTranslator

translator = Translator()



# ✅ Load .env variables
from dotenv import load_dotenv
load_dotenv()

# ---------------- App Config ----------------
app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev-secret")

# ----- Email config -----
app.config['MAIL_SERVER'] = os.getenv("MAIL_SERVER", "smtp.gmail.com")
app.config['MAIL_PORT'] = int(os.getenv("MAIL_PORT", 587))
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = os.getenv("MAIL_USERNAME")
app.config['MAIL_PASSWORD'] = os.getenv("MAIL_PASSWORD")
mail = Mail(app)

# ----- Database config -----
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "medi_clock.db")
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv("DATABASE_URL", f"sqlite:///{DB_PATH}")
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
migrate = Migrate(app, db)

# ----- VAPID keys (for push) -----
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY")
VAPID_CLAIMS = {"sub": f"mailto:{os.getenv('MAIL_USERNAME', 'noreply@example.com')}"}

# ----- Login manager -----
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# -------------------- MODELS --------------------
class User(db.Model, UserMixin):
    __tablename__ = 'user'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(128), nullable=False)

    medicines = db.relationship('Medicine', backref='user', lazy=True)
    push_subscriptions = db.relationship('PushSubscription', backref='user', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Medicine(db.Model):
    __tablename__ = 'medicine'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    dosage = db.Column(db.String(50), nullable=True)
    expiry = db.Column(db.Date, nullable=False)
    # legacy single reminder_time kept for backward-compat/backfill; nullable now
    reminder_time = db.Column(db.Time, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    times = db.relationship('ReminderTime', backref='medicine', cascade="all, delete-orphan", lazy=True)


class ReminderTime(db.Model):
    __tablename__ = 'reminder_time'
    id = db.Column(db.Integer, primary_key=True)
    time = db.Column(db.Time, nullable=False)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicine.id'), nullable=False)


class ReminderLog(db.Model):
    __tablename__ = 'reminder_log'
    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicine.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    time_str = db.Column(db.String(5), nullable=False)  # "HH:MM"
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('medicine_id', 'date', 'time_str', name='uq_medicine_date_time'),
    )


class PushSubscription(db.Model):
    __tablename__ = 'push_subscription'
    id = db.Column(db.Integer, primary_key=True)
    endpoint = db.Column(db.String, nullable=False, unique=True)
    keys_auth = db.Column(db.String, nullable=False)
    keys_p256dh = db.Column(db.String, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class PasswordResetOTP(db.Model):
    __tablename__ = "password_reset_otp"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    otp = db.Column(db.String(6), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ---------------- ROUTES (Pages) ----------------
@app.route("/")
def home():
    return redirect(url_for("login"))


@app.route("/test-push")
@login_required
def test_push():
    subscription = PushSubscription.query.filter_by(user_id=current_user.id).first()
    if not subscription:
        return jsonify({"error": "No subscription found"}), 404

    payload = json.dumps({
        "title": "💊 MediClock Reminder",
        "body": "Time to take your medicine!"
    })

    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {
                    "p256dh": subscription.keys_p256dh,
                    "auth": subscription.keys_auth
                },
            },
            data=payload,
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims=VAPID_CLAIMS
        )
        return jsonify({"success": True, "message": "📨 Test push notification sent!"})
    except WebPushException as ex:
        # Clean up dead sub if applicable
        if "410" in str(ex) or "404" in str(ex):
            db.session.delete(subscription)
            db.session.commit()
        return jsonify({"error": str(ex)}), 500


@app.route("/test-reminder")
def test_reminder():
    return "✅ Reminder test route working"



def translate_to_telugu(text):
    try:
        return translator.translate(text, src="en", dest="te").text
    except Exception:
        # fallback to deep-translator
        try:
            return GoogleTranslator(source="en", target="te").translate(text)
        except Exception:
            return "(Telugu translation unavailable)"

# -------------- Helper: Send OTP --------------
def send_otp(email):
    """
    Generates a 6-digit OTP, stores it in session['otp'] (string),
    and emails it from MAIL_USERNAME to the provided email.
    """
    try:
        otp = str(random.randint(100000, 999999))
        session["otp"] = otp  # store in session as string

        msg = Message(
            subject="MediClock OTP Verification",
            sender=app.config["MAIL_USERNAME"],
            recipients=[email],
            body=f"Hi,\n\nYour OTP code is: {otp}\n\nUse this to verify your email."
        )
        mail.send(msg)
        return otp
    except Exception as e:
        print("Error sending OTP:", e)
        return None


# -------------------- AUTH --------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip()
        password = request.form["password"]
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            login_user(user)
            flash("✅ Logged in successfully.", "success")
            return redirect(url_for("dashboard"))
        flash("❌ Invalid email or password.", "danger")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form["username"].strip()
        email = request.form["email"].strip()
        password = request.form["password"]

        # Check if email already exists
        if User.query.filter_by(email=email).first():
            flash("❌ Email already registered.", "warning")
            return redirect(url_for("register"))

        # Generate + send OTP
        otp = send_otp(email)
        if not otp:
            flash("❌ Failed to send OTP. Please try again.", "danger")
            return redirect(url_for("register"))

        # Store details for registration flow
        session["flow"] = "register"
        session["email"] = email
        session["username"] = username
        session["password"] = password  # raw, will be hashed later

        flash("📧 An OTP has been sent to your email. Please enter it to continue.", "info")
        return redirect(url_for("verify_otp"))

    return render_template("register.html")


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        user = User.query.filter_by(email=email).first()

        if not user:
            flash("❌ No account found with that email.", "danger")
            return redirect(url_for("forgot_password"))

        # Generate + send OTP and store reset flow
        otp = send_otp(email)
        if not otp:
            flash("❌ Failed to send OTP. Please try again.", "danger")
            return redirect(url_for("forgot_password"))

        session["flow"] = "reset"
        session["email"] = email  # used later in verify_otp → reset_password

        flash("✅ An OTP has been sent to your email.", "success")
        return redirect(url_for("verify_otp"))

    return render_template("forgot_password.html")


@app.route("/verify_otp", methods=["GET", "POST"])
def verify_otp():
    if request.method == "POST":
        entered_otp = (request.form.get("otp") or "").strip()
        session_otp = session.get("otp")  # stored as string by send_otp

        if not session_otp:
            flash("❌ OTP expired or missing. Please request a new one.", "danger")
            # Decide where to go: if flow was register → register, else → forgot-password
            return redirect(url_for("register") if session.get("flow") == "register" else url_for("forgot_password"))

        if entered_otp != session_otp:
            flash("❌ Invalid OTP, please try again.", "danger")
            return redirect(url_for("verify_otp"))

        # ✅ OTP matched
        flow = session.get("flow")
        email = session.get("email")

        if flow == "register" and "username" in session and "password" in session:
            # Create user
            new_user = User(username=session["username"], email=email)
            new_user.set_password(session["password"])
            db.session.add(new_user)
            db.session.commit()

            # Clear only auth-related session keys
            for k in ("otp", "email", "username", "password", "flow"):
                session.pop(k, None)

            flash("✅ Registration successful! Please log in.", "success")
            return redirect(url_for("login"))

        # Forgot password flow
        session["reset_email"] = email
        for k in ("otp", "flow"):
            session.pop(k, None)
        flash("✅ OTP verified! You can now reset your password.", "success")
        return redirect(url_for("reset_password"))

    return render_template("verify_otp.html")


@app.route("/reset_password", methods=["GET", "POST"])
def reset_password():
    if "reset_email" not in session:
        flash("❌ Session expired. Please request password reset again.", "danger")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        new_password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if new_password != confirm_password:
            flash("❌ Passwords do not match.", "danger")
            return redirect(url_for("reset_password"))

        user = User.query.filter_by(email=session["reset_email"]).first()
        if not user:
            flash("❌ User not found.", "danger")
            session.pop("reset_email", None)
            return redirect(url_for("forgot_password"))

        user.set_password(new_password)
        db.session.commit()

        session.pop("reset_email", None)
        flash("✅ Password reset successful. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("reset_password.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("✅ Logged out.")
    return redirect(url_for("login"))


# ---------------- Push Subscriptions ----------------
@app.route("/save-subscription", methods=["POST"])
@app.route("/subscribe", methods=["POST"])  # alias for common frontend code
def save_subscription():
    """Save or update a push subscription from the frontend."""
    subscription_info = request.get_json(silent=True)
    if not subscription_info or not isinstance(subscription_info, dict):
        return jsonify({"error": "No subscription info provided"}), 400

    endpoint = subscription_info.get("endpoint")
    keys = subscription_info.get("keys") or {}
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")

    if not endpoint or not p256dh or not auth:
        return jsonify({"error": "Invalid subscription payload"}), 400

    existing = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if existing:
        # Update owner if needed
        if current_user.is_authenticated and existing.user_id != current_user.id:
            existing.user_id = current_user.id
            db.session.commit()
        return jsonify({"success": True, "existing": True}), 200

    new_sub = PushSubscription(
        endpoint=endpoint,
        keys_p256dh=p256dh,
        keys_auth=auth,
        user_id=current_user.id if current_user.is_authenticated else None
    )
    db.session.add(new_sub)
    db.session.commit()
    return jsonify({"success": True, "created": True}), 201


@app.route("/broadcast-push", methods=["POST"])
def broadcast_push():
    """Send a simple broadcast push to all stored subscriptions."""
    payload = request.json or {}
    title = payload.get("title") or "💊 MediClock"
    body = payload.get("body") or "Reminder"

    subs = PushSubscription.query.all()
    sent = 0
    removed = 0
    for s in subs:
        try:
            webpush(
                subscription_info={
                    "endpoint": s.endpoint,
                    "keys": {"auth": s.keys_auth, "p256dh": s.keys_p256dh}
                },
                data=json.dumps({"title": title, "body": body}),
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims=VAPID_CLAIMS
            )
            sent += 1
        except WebPushException as ex:
            if "410" in str(ex) or "404" in str(ex):
                db.session.delete(s)
                db.session.commit()
                removed += 1
    return jsonify({"success": True, "sent": sent, "removed": removed})


# ---------------- Utilities ----------------
def parse_time_24h(s):
    """Expect HH:MM (24-hour) from <input type='time'>, or raise ValueError."""
    return datetime.strptime(s.strip(), "%H:%M").time()


def extract_times_from_request(field_name="reminder_time"):
    """
    Accept either multiple inputs with the same name or a single comma-separated string.
    Returns list[datetime.time]
    """
    times = []
    raw_list = request.form.getlist(field_name)
    if len(raw_list) == 1 and ("," in raw_list[0]):
        raw_list = [t.strip() for t in raw_list[0].split(",") if t.strip()]

    for t in raw_list:
        if not t:
            continue
        times.append(parse_time_24h(t))
    return times


def upsert_reminder_times(medicine, new_times_list):
    """Replace all ReminderTime rows for a medicine with new_times_list."""
    ReminderTime.query.filter_by(medicine_id=medicine.id).delete()
    for t in new_times_list:
        db.session.add(ReminderTime(time=t, medicine_id=medicine.id))


# ---------------- Medicine CRUD (Web UI) ----------------
@app.route('/add_medicine', methods=['GET', 'POST'])
@login_required
def add_medicine():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        dosage = request.form.get('dosage', '').strip()
        expiry = request.form.get('expiry', '').strip()

        try:
            if not name:
                flash("❌ Name is required.", "danger")
                return redirect(url_for('add_medicine'))

            if not expiry:
                flash("❌ Expiry date is required.", "danger")
                return redirect(url_for('add_medicine'))

            expiry_date = datetime.strptime(expiry, '%Y-%m-%d').date()
            times = request.form.getlist("reminder_times")

            med = Medicine(
                name=name,
                dosage=dosage,
                expiry=expiry_date,
                user_id=current_user.id
            )
            db.session.add(med)
            db.session.flush()  # so med.id is available

            for t in times:
                if t:
                    med.times.append(ReminderTime(time=datetime.strptime(t, "%H:%M").time()))

            db.session.commit()
            flash("✅ Medicine added successfully!", "success")
            return redirect(url_for('dashboard'))

        except ValueError as e:
            db.session.rollback()
            flash(f"❌ Invalid input: {e}", "danger")
            return redirect(url_for('add_medicine'))

        except Exception as e:
            db.session.rollback()
            app.logger.error(f"Add medicine error: {e}", exc_info=True)
            flash(f"❌ Error: {e}", "danger")
            return redirect(url_for('add_medicine'))

    return render_template('add_medicine.html')


@app.route("/edit_medicine/<int:medicine_id>", methods=['GET', 'POST'])  # ✅ fixed route (removed stray comma)
@login_required
def edit_medicine(medicine_id):
    med = Medicine.query.filter_by(id=medicine_id, user_id=current_user.id).first_or_404()

    if request.method == 'POST':
        med.name = request.form.get('name', '').strip()
        med.dosage = request.form.get('dosage', '').strip()

        try:
            expiry_val = request.form.get('expiry', '').strip()
            med.expiry = datetime.strptime(expiry_val, "%Y-%m-%d").date() if expiry_val else med.expiry

            times = request.form.getlist("reminder_times")
            med.times.clear()
            for t in times:
                if t:
                    med.times.append(ReminderTime(time=datetime.strptime(t, "%H:%M").time()))

            db.session.commit()
            flash("✅ Medicine updated successfully!", "success")
            return redirect(url_for('dashboard'))

        except ValueError as e:
            db.session.rollback()
            flash(f"❌ {e}", "danger")
            return redirect(url_for('edit_medicine', medicine_id=med.id))

        except Exception as e:
            db.session.rollback()
            app.logger.error(f"Edit medicine error: {e}", exc_info=True)
            flash("❌ Failed to update medicine. Please try again.", "danger")

    return render_template('edit_medicine.html', medicine=med)


@app.route("/delete_medicine/<int:medicine_id>", methods=["POST"])
@login_required
def delete_medicine(medicine_id):
    med = Medicine.query.filter_by(id=medicine_id, user_id=current_user.id).first_or_404()
    db.session.delete(med)
    db.session.commit()
    flash("✅ Medicine deleted successfully!", "success")
    return redirect(url_for("dashboard"))


@app.route('/dashboard')
@login_required
def dashboard():
    today = date.today()
    user_medicines = (
        Medicine.query
        .filter_by(user_id=current_user.id)
        .order_by(Medicine.expiry)
        .all()
    )

    expiring_soon = []
    for med in user_medicines:
        days_left = (med.expiry - today).days
        if days_left <= 7:
            expiring_soon.append({
                'name': med.name,
                'days_left': days_left,
                'expiry_date': med.expiry.strftime('%Y-%m-%d')
            })

    return render_template(
        'dashboard.html',
        medicines=user_medicines,
        expiring_soon=expiring_soon,
        vapid_public_key=VAPID_PUBLIC_KEY,
        username=current_user.username
    )

# --- 🔥 Add analytics route here ---
@app.route("/analytics")
@login_required
def analytics():
    total_meds = Medicine.query.filter_by(user_id=current_user.id).count()
    expiring_soon = Medicine.query.filter(
        Medicine.user_id == current_user.id,
        Medicine.expiry <= date.today() + timedelta(days=7)
    ).count()

    return render_template("analytics.html", total_meds=total_meds, expiring_soon=expiring_soon)


# ---------------- Push + Email helpers ----------------
def send_push_notification(subscription_info, title, body):
    """Send a push notification to a given subscription."""
    if not subscription_info:
        print("⚠️ No subscription info provided, skipping push.")
        return

    try:
        if not VAPID_PRIVATE_KEY or not VAPID_PUBLIC_KEY:
            print("ℹ️ VAPID keys missing; skipping push.")
            return

        webpush(
            subscription_info=subscription_info,
            data=json.dumps({
                "title": title or "MediClock",
                "body": body or "Reminder"
            }),
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims=VAPID_CLAIMS
        )
        print(f"✅ Push sent: {title} - {body}")

    except WebPushException as e:
        print("❌ WebPush error:", repr(e))
        if "410" in str(e) or "404" in str(e):
            try:
                endpoint = (subscription_info or {}).get("endpoint")
                if endpoint:
                    gone = PushSubscription.query.filter_by(endpoint=endpoint).first()
                    if gone:
                        db.session.delete(gone)
                        db.session.commit()
                        print("🗑️ Removed expired subscription from DB.")
            except Exception as de:
                print("⚠️ Failed to remove expired subscription:", de)
    except Exception as e:
        print("❌ Unexpected push error:", e)


def send_email_reminder(user_email, subject, body):
    try:
        if not app.config.get('MAIL_USERNAME') or not app.config.get('MAIL_PASSWORD'):
            print("ℹ️ MAIL credentials missing; skipping email.")
            return
        msg = Message(
            subject,
            sender=app.config['MAIL_USERNAME'],
            recipients=[user_email]
        )
        msg.body = body
        mail.send(msg)
        print(f"✅ Email sent to {user_email}")
    except Exception as e:
        print(f"❌ Email failed: {e}")


# ---------- NEW: unified message builder (EMAIL + PUSH) ----------
def build_reminder_messages(user, med, hhmm):
    """
    Returns (email_subject, email_body, push_title, push_body)
    Now includes both English + Telugu translations.
    """
    name = user.username if getattr(user, "username", None) else "there"
    med_line = med.name if med and med.name else "your medicine"
    if med and med.dosage:
        med_line = f"{med_line} — {med.dosage}"

    # English
    email_subject = f"Medicine Reminder - {med.name} at {hhmm}"
    email_body_en = (
        f"Hi {name},\n\n"
        f"It's time to take your medicine.\n\n"
        f"Medicine: {med_line}\n"
        f"Time: {hhmm}\n\n"
        f"Stay healthy!\n"
        f"- MediClock"
    )
    push_title = "MediClock Reminder"
    push_body_en = f"Hi {name}, take {med_line} at {hhmm}."

    # Telugu translation (with fallback)
    english_text = f"Take {med_line} at {hhmm}."
    telugu_text = translate_to_telugu(english_text)

    # Merge English + Telugu
    email_body = email_body_en + f"\n\nTelugu:\n{telugu_text}"
    push_body = push_body_en + f" | {telugu_text}"

    return email_subject, email_body, push_title, push_body


# ---------- /NEW ----------


def send_medicine_reminder(user, med, email_subject, email_body, push_title, push_body):
    """Send both push and email for a user/medicine with prepared messages."""
    subs = PushSubscription.query.filter_by(user_id=user.id).all()
    for s in subs:
        send_push_notification(
            {"endpoint": s.endpoint, "keys": {"auth": s.keys_auth, "p256dh": s.keys_p256dh}},
            push_title,
            push_body
        )

    if user.email:
        send_email_reminder(user.email, email_subject, email_body)


# -------- 🚀 Send Reminder Now (email + push) --------
@app.route("/send_now/<int:medicine_id>")
@login_required
def send_now(medicine_id):
    med = Medicine.query.filter_by(id=medicine_id, user_id=current_user.id).first_or_404()
    user = med.user

    tz = pytz.timezone('Asia/Kolkata')
    now_time = datetime.now(tz).strftime("%H:%M")

    # ---------- UPDATED to use the exact email format ----------
    email_subject, email_body, push_title, push_body = build_reminder_messages(user, med, now_time)
    send_medicine_reminder(user, med, email_subject, email_body, push_title, push_body)
    # -----------------------------------------------------------

    return jsonify({"success": True, "message": "Reminder sent!", "body": f"Sent to {user.email} for {med.name} at {now_time}"})


# -------- JSON API for reminders (fixed to use ReminderTime) --------
@app.route("/send-reminders", methods=["POST"])
def send_reminder():
    """
    Send reminder notifications (push + email) at scheduled times.
    - If 'user_id' is provided → only for that user
    - If 'medicine_id' is provided → only that medicine
    - Otherwise → check all users + all medicines

    Sends only when the current HH:MM matches one of the medicine times.
    """
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    medicine_id = data.get("medicine_id")

    total_sent = 0
    tz = pytz.timezone('Asia/Kolkata')
    now_hhmm = datetime.now(tz).strftime("%H:%M")

    def times_for(med: Medicine):
        t = [rt.time.strftime("%H:%M") for rt in med.times]
        if med.reminder_time:
            hhmm = med.reminder_time.strftime("%H:%M")
            if hhmm not in t:
                t.append(hhmm)
        return t

    try:
        meds_to_check = []

        if user_id and medicine_id:
            med = Medicine.query.get(medicine_id)
            if med and med.user_id == user_id:
                meds_to_check = [med]
        elif user_id:
            meds_to_check = Medicine.query.filter_by(user_id=user_id).all()
        elif medicine_id:
            med = Medicine.query.get(medicine_id)
            if med:
                meds_to_check = [med]
        else:
            meds_to_check = Medicine.query.all()

        for med in meds_to_check:
            if now_hhmm in times_for(med):
                # ---------- UPDATED to use the exact email format ----------
                email_subject, email_body, push_title, push_body = build_reminder_messages(med.user, med, now_hhmm)
                send_medicine_reminder(med.user, med, email_subject, email_body, push_title, push_body)
                # -----------------------------------------------------------
                total_sent += 1

    except Exception as e:
        app.logger.error(f"⚠️ Reminder sending failed: {e}")
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "message": "📨 Scheduled reminders checked!",
        "notifications_sent": total_sent,
        "time_checked": now_hhmm
    })


# ---------------- Reminder Scheduler ----------------
def send_due_reminders(now=None):
    """Runs every minute. Sends reminders for any medicine whose time matches HH:MM now."""
    with app.app_context():
        tz = pytz.timezone('Asia/Kolkata')

        if now is None:
            now = datetime.now(tz)

        today = now.date()
        current_hhmm = now.strftime("%H:%M")

        meds = (
            db.session.query(Medicine)
            .filter(Medicine.expiry >= today)
            .all()
        )

        for med in meds:
            if not med.user:
                continue

            times = [rt.time.strftime("%H:%M") for rt in med.times]

            if med.reminder_time:
                single = med.reminder_time.strftime("%H:%M")
                if single not in times:
                    times.append(single)

            if not times:
                continue

            for hhmm in times:
                if hhmm == current_hhmm:
                    exists = ReminderLog.query.filter_by(
                        medicine_id=med.id,
                        date=today,
                        time_str=hhmm
                    ).first()

                    if exists:
                        continue

                    # ---------- UPDATED to use the exact email format ----------
                    email_subject, email_body, push_title, push_body = build_reminder_messages(med.user, med, hhmm)
                    send_medicine_reminder(med.user, med, email_subject, email_body, push_title, push_body)
                    # -----------------------------------------------------------

                    db.session.add(ReminderLog(medicine_id=med.id, date=today, time_str=hhmm))
                    db.session.commit()


@app.route("/check-expiry-alerts")
def check_expiry_alerts():
    today = date.today()
    medicines = Medicine.query.all()
    alerts_sent = 0

    for med in medicines:
        if med.expiry and (med.expiry - today).days == 7:
            user = User.query.get(med.user_id)
            if not user:
                continue

            message_body = f"⚠️ Your medicine {med.name} will expire on {med.expiry}.\nPlease refill soon!"

            try:
                msg = Message(
                    subject="⚠️ Expiry Alert - MediClock",
                    sender=app.config["MAIL_USERNAME"],
                    recipients=[user.email],
                    body=message_body
                )
                mail.send(msg)
                alerts_sent += 1
            except Exception as e:
                print(f"❌ Error sending expiry alert: {e}")

    return jsonify({"expiry_alerts_sent": alerts_sent})


# ---------------- Scheduler ----------------
scheduler = BackgroundScheduler()
scheduler.add_job(send_due_reminders, CronTrigger(minute="*"))
scheduler.start()


# ---------------- Local Desktop Reminder ----------------
def start_local_db_notifier():
    try:
        from plyer import notification
    except Exception as e:
        print("ℹ️ Local notifier disabled:", e)
        return

    import sqlite3

    def loop():
        sent_today = set()
        current_date = date.today()
        while True:
            now = datetime.now()
            hhmm = now.strftime("%H:%M")
            if now.date() != current_date:
                sent_today = set()
                current_date = now.date()
            try:
                conn = sqlite3.connect(DB_PATH)
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT m.id, m.name, m.dosage, m.expiry, rt.time
                    FROM medicine m
                    JOIN reminder_time rt ON rt.medicine_id = m.id
                    WHERE date(m.expiry) >= date(?)
                """, (current_date.isoformat(),))
                rows = cursor.fetchall()

                cursor.execute("""
                    SELECT id, name, dosage, expiry, reminder_time
                    FROM medicine
                    WHERE reminder_time IS NOT NULL AND date(expiry) >= date(?)
                """, (current_date.isoformat(),))
                rows_single = cursor.fetchall()

                conn.close()

                def maybe_notify(med_id, name, dosage, expiry, tval):
                    if not tval:
                        return
                    t_hhmm = str(tval)[:5]
                    unique_key = f"{med_id}-{current_date}-{t_hhmm}"
                    if hhmm == t_hhmm and unique_key not in sent_today:
                        msg = f"💊 {name}{f' ({dosage})' if dosage else ''}\n📅 Exp: {expiry}"
                        try:
                            notification.notify(title="MediClock Reminder", message=msg, timeout=15)
                            print(f"✅ Local reminder sent for {name} at {hhmm}")
                            sent_today.add(unique_key)
                        except Exception as ne:
                            print("❌ Local notification error:", ne)

                for med_id, name, dosage, expiry, tval in rows:
                    maybe_notify(med_id, name, dosage, expiry, tval)

                for med_id, name, dosage, expiry, tval in rows_single:
                    maybe_notify(med_id, name, dosage, expiry, tval)

            except Exception as e:
                print("❌ Local DB reminder error:", e)
            time.sleep(30)

    t = threading.Thread(target=loop, daemon=True)
    t.start()


# ---------------- One-time backfill ----------------
def backfill_single_time_to_reminder_time():
    """Copy Medicine.reminder_time -> ReminderTime once if medicine has no ReminderTime rows."""
    meds = Medicine.query.all()
    for m in meds:
        if m.reminder_time and len(m.times) == 0:
            db.session.add(ReminderTime(time=m.reminder_time, medicine_id=m.id))
    db.session.commit()


# ---------------- REST API ROUTES (JSON) ----------------
@app.route("/add-medicine", methods=["POST"])
def api_add_medicine():
    """
    JSON body: { "name": "...", "reminder_time": "HH:MM", "dosage": "...", "expiry": "YYYY-MM-DD" }
    If expiry omitted, defaults to today.
    If unauthenticated, assigns user_id=1 (adjust as needed).
    """
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    reminder_time = (data.get("reminder_time") or "").strip()
    dosage = (data.get("dosage") or "").strip() or None
    expiry_str = (data.get("expiry") or date.today().isoformat()).strip()

    if not name or not reminder_time:
        return jsonify({"error": "name and reminder_time are required"}), 400

    try:
        time_obj = datetime.strptime(reminder_time, "%H:%M").time()
    except ValueError:
        return jsonify({"error": "Invalid time format, expected HH:MM"}), 400

    try:
        expiry_date = datetime.strptime(expiry_str, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "Invalid expiry format, expected YYYY-MM-DD"}), 400

    user_id = current_user.id if current_user.is_authenticated else 1
    med = Medicine(
        name=name,
        dosage=dosage,
        expiry=expiry_date,
        reminder_time=time_obj,
        user_id=user_id
    )
    db.session.add(med)
    db.session.commit()

    return jsonify({
        "status": "Medicine added",
        "id": med.id,
        "name": med.name,
        "dosage": med.dosage,
        "expiry": med.expiry.isoformat(),
        "time": reminder_time
    }), 201


@app.route("/list-medicines", methods=["GET"])
def api_list_medicines():
    meds = Medicine.query.order_by(Medicine.id.desc()).all()
    return jsonify([
        {
            "id": m.id,
            "name": m.name,
            "dosage": m.dosage,
            "expiry": m.expiry.isoformat(),
            "reminder_time": m.reminder_time.strftime("%H:%M") if m.reminder_time else None,
            "times": [rt.time.strftime("%H:%M") for rt in m.times],
            "user_id": m.user_id
        }
        for m in meds
    ])


@app.route("/delete-medicine/<int:medicine_id>", methods=["DELETE"])
def api_delete_medicine(medicine_id):
    med = Medicine.query.get(medicine_id)
    if not med:
        return jsonify({"error": "Medicine not found"}), 404
    db.session.delete(med)
    db.session.commit()
    return jsonify({"status": "deleted", "id": medicine_id})


@app.route("/edit-medicine/<int:medicine_id>", methods=["PUT"])
def api_edit_medicine(medicine_id):
    med = Medicine.query.get(medicine_id)
    if not med:
        return jsonify({"error": "Medicine not found"}), 404

    data = request.get_json(silent=True) or {}

    if "name" in data:
        med.name = (data["name"] or "").strip()
    if "dosage" in data:
        med.dosage = (data["dosage"] or "").strip() or None
    if "expiry" in data:
        try:
            med.expiry = datetime.strptime(data["expiry"], "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "Invalid expiry format, expected YYYY-MM-DD"}), 400
    if "reminder_time" in data:
        rt_str = (data["reminder_time"] or "").strip()
        if rt_str:
            try:
                med.reminder_time = datetime.strptime(rt_str, "%H:%M").time()
            except ValueError:
                return jsonify({"error": "Invalid time format, expected HH:MM"}), 400
        else:
            med.reminder_time = None

    db.session.commit()
    return jsonify({
        "status": "updated",
        "id": med.id,
        "name": med.name,
        "dosage": med.dosage,
        "expiry": med.expiry.isoformat(),
        "time": med.reminder_time.strftime("%H:%M") if med.reminder_time else None
    })


# ---------------- Run ----------------
if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        backfill_single_time_to_reminder_time()
        db.session.commit()
    time.sleep(1)
    start_local_db_notifier()
    app.run(debug=True, use_reloader=False)
