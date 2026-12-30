import os
import json
from datetime import timezone, timedelta
from functools import wraps
from flask import Flask, render_template, request, jsonify, redirect, url_for, session
import joblib
import pandas as pd
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
from otp_service import (
    generate_otp,
    send_otp_email,
    store_otp,
    verify_otp_code,
    is_otp_verified,
    clear_otp_verification,
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "aqualeak_dev_secret")

ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASS", "aqualeak123")
DATABASE_URL = os.getenv("DATABASE_URL")

IST = timezone(timedelta(hours=5, minutes=30))

# Load ML Model & Metrics
flow_model = joblib.load("model/flow_model.pkl")
METRICS = {}
if os.path.exists("model/metrics.json"):
    with open("model/metrics.json", "r") as f:
        METRICS = json.load(f)

STATUS_LABELS = {0: "Normal", 1: "Minor Leak", 2: "Major Leak"}
FEATURE_COLS = ["inlet_lpm", "outlet_lpm", "water_loss_lpm", "loss_ratio_pct"]


def get_db_conn():
    if not DATABASE_URL:
        return None
    return psycopg2.connect(DATABASE_URL, sslmode="require")


def format_ist(dt, fmt="%d %b %Y, %I:%M:%S %p"):
    if not dt:
        return "No data yet"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).strftime(fmt)


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def run_prediction(inlet_lpm, outlet_lpm):
    water_loss = round(max(0.0, inlet_lpm - outlet_lpm), 2)
    loss_ratio = round((water_loss / inlet_lpm) * 100.0, 2) if inlet_lpm > 0 else 0.0

    X = pd.DataFrame([{
        "inlet_lpm": inlet_lpm,
        "outlet_lpm": outlet_lpm,
        "water_loss_lpm": water_loss,
        "loss_ratio_pct": loss_ratio,
    }])[FEATURE_COLS]

    pred_code = int(flow_model.predict(X)[0])
    probs = flow_model.predict_proba(X)[0]
    confidence = round(float(max(probs)) * 100.0, 1)

    return {
        "inlet_lpm": round(inlet_lpm, 2),
        "outlet_lpm": round(outlet_lpm, 2),
        "water_loss_lpm": water_loss,
        "loss_ratio_pct": loss_ratio,
        "status_code": pred_code,
        "status_label": STATUS_LABELS[pred_code],
        "confidence_pct": confidence,
    }


def save_reading(pred, source="simulator"):
    conn = get_db_conn()
    if not conn:
        return None
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sensor_logs
                (inlet_lpm, outlet_lpm, water_loss_lpm, loss_ratio_pct,
                 status_code, status_label, confidence_pct, source)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    pred["inlet_lpm"],
                    pred["outlet_lpm"],
                    pred["water_loss_lpm"],
                    pred["loss_ratio_pct"],
                    pred["status_code"],
                    pred["status_label"],
                    pred["confidence_pct"],
                    source,
                ),
            )
            new_id = cur.fetchone()[0]
            conn.commit()
            return new_id
    finally:
        conn.close()


def fetch_logs(limit=20):
    conn = get_db_conn()
    if not conn:
        return []
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM sensor_logs ORDER BY created_at DESC LIMIT %s;",
                (limit,),
            )
            rows = cur.fetchall()
            for r in rows:
                r["created_at_str"] = format_ist(r["created_at"], "%d %b %Y, %I:%M:%S %p")
                r["time_short"] = format_ist(r["created_at"], "%I:%M:%S %p")
            return rows
    finally:
        conn.close()


# ================= OTP API ROUTES =================
@app.route("/api/send-otp", methods=["POST"])
def api_send_otp():
    payload = request.get_json(silent=True) or {}
    email = payload.get("email", "").strip().lower()
    purpose = payload.get("purpose", "register").strip().lower()

    if not email or "@" not in email:
        return jsonify({"ok": False, "message": "Please enter a valid email address."}), 400
    if purpose not in ("register", "reset"):
        return jsonify({"ok": False, "message": "Invalid OTP request."}), 400

    conn = get_db_conn()
    if conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM users WHERE LOWER(email) = %s;", (email,))
                exists = cur.fetchone() is not None
            if purpose == "register" and exists:
                return jsonify({"ok": False, "message": "This email is already registered."}), 400
            if purpose == "reset" and not exists:
                return jsonify({"ok": False, "message": "No account found with this email."}), 404
        except Exception as e:
            return jsonify({"ok": False, "message": f"Database error: {e}"}), 500
        finally:
            conn.close()

    otp_code = generate_otp()
    store_otp(email, otp_code, purpose)
    ok, msg = send_otp_email(email, otp_code, purpose)
    return jsonify({"ok": ok, "message": msg})


@app.route("/api/verify-otp", methods=["POST"])
def api_verify_otp():
    payload = request.get_json(silent=True) or {}
    email = payload.get("email", "").strip().lower()
    otp = str(payload.get("otp", "")).strip()
    purpose = payload.get("purpose", "register").strip().lower()

    ok, msg = verify_otp_code(email, otp, purpose)
    return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


# ================= AUTH ROUTES (Sign In / Sign Up / Forgot Password) =================
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    success = request.args.get("success")
    if request.method == "POST":
        identifier = request.form.get("username", "").strip().lower()
        pwd = request.form.get("password", "").strip()

        # 1. Backup Admin login (.env madhla)
        if identifier == ADMIN_USER.lower() and pwd == ADMIN_PASS:
            session["logged_in"] = True
            session["username"] = ADMIN_USER
            session["role"] = "admin"
            return redirect(url_for("dashboard"))

        # 2. Supabase PostgreSQL 'users' table check
        conn = get_db_conn()
        if conn:
            try:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute("SELECT * FROM users WHERE LOWER(email) = %s;", (identifier,))
                    user = cur.fetchone()
                if user and check_password_hash(user["password_hash"], pwd):
                    session["logged_in"] = True
                    session["username"] = user["name"]
                    session["role"] = user["role"]
                    return redirect(url_for("dashboard"))
                error = "Invalid email/username or password."
            except Exception as e:
                error = f"Database error: {e}"
            finally:
                conn.close()
        else:
            error = "Invalid username or password."

    return render_template("login.html", error=error, success=success)


@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "").strip()
        confirm_password = request.form.get("confirm_password", "").strip()

        if not name or not email:
            error = "Please enter your full name and email."
        elif not is_otp_verified(email, "register"):
            error = "Please verify your email with OTP first."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        elif password != confirm_password:
            error = "Passwords do not match."
        else:
            conn = get_db_conn()
            if not conn:
                error = "Database not connected. Check DATABASE_URL in .env."
            else:
                try:
                    pw_hash = generate_password_hash(password)
                    ans_hash = generate_password_hash("verified")
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO users (name, email, password_hash, security_question, security_answer_hash)
                            VALUES (%s, %s, %s, %s, %s);
                            """,
                            (name, email, pw_hash, "Email OTP", ans_hash),
                        )
                        conn.commit()
                    clear_otp_verification()
                    return redirect(url_for("login", success="Account created! Please sign in."))
                except psycopg2.errors.UniqueViolation:
                    conn.rollback()
                    error = "An account with this email already exists."
                except Exception as e:
                    conn.rollback()
                    error = f"Error creating account: {e}"
                finally:
                    conn.close()

    return render_template("register.html", error=error)


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        new_pwd = request.form.get("new_password", "").strip()
        confirm_pwd = request.form.get("confirm_password", "").strip()

        if not email:
            error = "Please enter your registered email."
        elif not is_otp_verified(email, "reset"):
            error = "Please verify your email with OTP first."
        elif len(new_pwd) < 6:
            error = "New password must be at least 6 characters."
        elif new_pwd != confirm_pwd:
            error = "Passwords do not match."
        else:
            conn = get_db_conn()
            if not conn:
                error = "Database not connected."
            else:
                try:
                    new_hash = generate_password_hash(new_pwd)
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE users SET password_hash = %s WHERE LOWER(email) = %s;",
                            (new_hash, email),
                        )
                        if cur.rowcount == 0:
                            error = "No account found with that email."
                        else:
                            conn.commit()
                            clear_otp_verification()
                            return redirect(url_for("login", success="Password reset successful! Please sign in."))
                except Exception as e:
                    conn.rollback()
                    error = f"Error: {e}"
                finally:
                    conn.close()

    return render_template("forgot_password.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ================= REST API =================
@app.route("/api/sensor-data", methods=["POST"])
def api_sensor_data():
    data = request.get_json(silent=True) or {}
    try:
        inlet = float(data.get("inlet_lpm"))
        outlet = float(data.get("outlet_lpm"))
        source = str(data.get("source", "esp32"))[:20]
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid JSON. Send numeric inlet_lpm and outlet_lpm."}), 400

    if inlet < 0 or outlet < 0 or inlet > 50 or outlet > 50:
        return jsonify({"error": "Sensor values out of valid range (0–50 L/min)."}), 400

    pred = run_prediction(inlet, outlet)
    try:
        record_id = save_reading(pred, source=source)
        pred["id"] = record_id
        pred["db_saved"] = record_id is not None
    except Exception as e:
        pred["db_saved"] = False
        pred["db_error"] = str(e)

    return jsonify(pred), 201


@app.route("/api/latest")
def api_latest():
    try:
        rows = fetch_logs(limit=20)
        latest = rows[0] if rows else None
        chart_rows = list(reversed(rows))
        return jsonify({
            "latest": {
                "id": latest["id"],
                "inlet_lpm": latest["inlet_lpm"],
                "outlet_lpm": latest["outlet_lpm"],
                "water_loss_lpm": latest["water_loss_lpm"],
                "loss_ratio_pct": latest["loss_ratio_pct"],
                "status_code": latest["status_code"],
                "status_label": latest["status_label"],
                "confidence_pct": latest["confidence_pct"],
                "source": latest["source"],
                "time": latest["time_short"],
            } if latest else None,
            "labels": [r["time_short"] for r in chart_rows],
            "inlet": [r["inlet_lpm"] for r in chart_rows],
            "outlet": [r["outlet_lpm"] for r in chart_rows],
            "loss": [r["water_loss_lpm"] for r in chart_rows],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/resolve/<int:log_id>", methods=["POST"])
@login_required
def api_resolve(log_id):
    conn = get_db_conn()
    if not conn:
        return jsonify({"error": "Database not configured"}), 500
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE sensor_logs SET is_resolved = TRUE WHERE id = %s;", (log_id,))
            conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


# ================= WEB PAGES =================
@app.route("/")
@login_required
def dashboard():
    return render_template("dashboard.html", metrics=METRICS)


@app.route("/history")
@login_required
def history():
    try:
        logs = fetch_logs(limit=100)
        db_error = None
    except Exception as e:
        logs = []
        db_error = str(e)
    return render_template("history.html", logs=logs, db_error=db_error)


@app.route("/metrics")
@login_required
def metrics():
    return render_template("metrics.html", metrics=METRICS)


@app.route("/health")
@login_required
def health():
    db_ok = False
    db_msg = "DATABASE_URL missing"
    total_rows = 0
    last_seen = "No data yet"

    try:
        conn = get_db_conn()
        if conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*), MAX(created_at) FROM sensor_logs;")
                total_rows, last_ts = cur.fetchone()
                db_ok = True
                db_msg = "Connected to Supabase PostgreSQL"
                if last_ts:
                    last_seen = format_ist(last_ts, "%d %b %Y, %I:%M:%S %p")
            conn.close()
    except Exception as e:
        db_msg = str(e)

    return render_template(
        "health.html",
        db_ok=db_ok,
        db_msg=db_msg,
        model_ok=flow_model is not None,
        total_rows=total_rows,
        last_seen=last_seen,
    )


@app.route("/about")
@login_required
def about():
    return render_template("about.html", metrics=METRICS)


if __name__ == "__main__":
    app.run(debug=True, use_reloader=False)