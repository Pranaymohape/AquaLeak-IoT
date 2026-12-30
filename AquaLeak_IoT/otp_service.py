# =========================================================
# otp_service.py — Email OTP Generate, Send & Verify (5 min)
# =========================================================
import os
import random
import smtplib
import time
from email.message import EmailMessage
from flask import session

OTP_EXPIRY_SECONDS = 300  # 5 minutes


def generate_otp():
    return f"{random.randint(100000, 999999)}"


def send_otp_email(to_email, otp_code, purpose="register"):
    smtp_email = os.getenv("SMTP_EMAIL", "").strip()
    smtp_pass = os.getenv("SMTP_APP_PASSWORD", "").strip()

    # Always print OTP in terminal as demo/backup
    print(f"\n[AQUALEAK OTP] Purpose={purpose} | Email={to_email} | OTP={otp_code}\n", flush=True)

    if not smtp_email or not smtp_pass:
        return True, "OTP generated! (Check VS Code terminal for demo OTP)"

    subject = (
        "AquaLeak Locator — Registration OTP"
        if purpose == "register"
        else "AquaLeak Locator — Password Reset OTP"
    )
    body = (
        f"Hello,\n\n"
        f"Your 6-digit OTP for AquaLeak Locator is: {otp_code}\n"
        f"This OTP is valid for 5 minutes.\n\n"
        f"If you did not request this, please ignore this email."
    )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_email
    msg["To"] = to_email
    msg.set_content(body)

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as server:
            server.login(smtp_email, smtp_pass)
            server.send_message(msg)
        return True, "OTP sent to your email address."
    except Exception as e:
        print(f"[SMTP ERROR] {e}", flush=True)
        return True, "Email send failed; check VS Code terminal for your OTP."


def store_otp(email, otp_code, purpose):
    session["otp_data"] = {
        "email": email,
        "otp": otp_code,
        "purpose": purpose,
        "expires_at": time.time() + OTP_EXPIRY_SECONDS,
    }
    session["otp_verified"] = False
    session.pop("otp_verified_email", None)
    session.pop("otp_verified_purpose", None)


def verify_otp_code(email, otp_input, purpose):
    data = session.get("otp_data")
    if not data:
        return False, "Please request an OTP first."
    if data.get("email") != email or data.get("purpose") != purpose:
        return False, "OTP does not match this email or action."
    if time.time() > data.get("expires_at", 0):
        session.pop("otp_data", None)
        return False, "OTP has expired. Please request a new OTP."
    if data.get("otp") != otp_input:
        return False, "Invalid OTP. Please check and try again."

    session["otp_verified"] = True
    session["otp_verified_email"] = email
    session["otp_verified_purpose"] = purpose
    session.pop("otp_data", None)
    return True, "OTP verified successfully."


def is_otp_verified(email, purpose):
    return (
        session.get("otp_verified") is True
        and session.get("otp_verified_email") == email
        and session.get("otp_verified_purpose") == purpose
    )


def clear_otp_verification():
    session.pop("otp_verified", None)
    session.pop("otp_verified_email", None)
    session.pop("otp_verified_purpose", None)