from flask import Blueprint, current_app, jsonify, render_template, request
from database.db import get_connection
import os
import re
import razorpay

cuet_bp = Blueprint("cuet", __name__)

# ₹2,499 expressed in paise. Never accept the amount from the browser.
COURSE_FEE = 249900
COURSE_CURRENCY = "INR"

def get_razorpay_client():
    """Create a Razorpay client using server-side environment variables."""
    key_id = os.getenv("RAZORPAY_KEY_ID")
    key_secret = os.getenv("RAZORPAY_KEY_SECRET")

    if not key_id or not key_secret:
        raise RuntimeError("Razorpay credentials are not configured")

    return razorpay.Client(auth=(key_id, key_secret))


def api_error(message, status_code):
    return jsonify({"success": False, "message": message}), status_code


def get_request_data():
    """Support JSON requests from the landing page and regular form posts."""
    return request.get_json(silent=True) or request.form


# ---------------------------------------------------------------------------
# Display CUET PG 2027 landing / registration page
# ---------------------------------------------------------------------------
@cuet_bp.route("/cuet", methods=["GET"])
def cuet_page():
    return render_template("cuet.html")


# ---------------------------------------------------------------------------
# Create student registration and Razorpay order
# Frontend endpoint: POST /api/cuet/register
# ---------------------------------------------------------------------------
@cuet_bp.route("/api/cuet/register", methods=["POST"])
def register_student():
    data = get_request_data()

    required_fields = (
        "full_name",
        "phone",
        "email",
        "qualification",
        "state",
    )

    values = {
        field: str(data.get(field, "") or "").strip()
        for field in required_fields
    }

    missing = [field for field, value in values.items() if not value]
    if missing:
        return api_error(f"{missing[0]} is required", 400)

    full_name = values["full_name"]
    phone = values["phone"]
    email = values["email"]
    qualification = values["qualification"]
    state = values["state"]
    college = str(data.get("college", "") or "").strip()
    message = str(data.get("message", "") or "").strip()

    if not phone.isdigit() or len(phone) != 10:
        return api_error("Enter a valid 10-digit mobile number", 400)

    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return api_error("Enter a valid email address", 400)

    conn = None
    cursor = None

    try:
        client = get_razorpay_client()

        conn = get_connection()
        cursor = conn.cursor()

        # Keep registration + order ID in one DB transaction. If Razorpay
        # order creation fails, the registration insert is rolled back.
        cursor.execute(
            """
            INSERT INTO cuet_registrations
                (full_name, phone, email, qualification, college, state,
                 message, payment_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                full_name,
                phone,
                email,
                qualification,
                college,
                state,
                message,
                "PENDING",
            ),
        )

        row = cursor.fetchone()
        if not row:
            raise RuntimeError("Could not create CUET registration")

        registration_id = row[0]

        order = client.order.create(
            {
                "amount": COURSE_FEE,
                "currency": COURSE_CURRENCY,
                "receipt": f"CUET{registration_id}",
                "notes": {
                    "registration_id": str(registration_id),
                    "course": "CUET PG 2027",
                },
            }
        )

        order_id = order["id"]

        cursor.execute(
            """
            UPDATE cuet_registrations
            SET razorpay_order_id = %s
            WHERE id = %s
            """,
            (order_id, registration_id),
        )

        conn.commit()

        return (
            jsonify(
                {
                    "success": True,
                    "message": "Registration created successfully",
                    "registration_id": registration_id,
                    "order_id": order_id,
                    "amount": COURSE_FEE,
                    "currency": COURSE_CURRENCY,
                    "razorpay_key": os.getenv("RAZORPAY_KEY_ID"),
                }
            ),
            201,
        )

    except Exception:
        if conn:
            conn.rollback()

        current_app.logger.exception(
            "CUET registration/order creation failed"
        )
        return api_error(
            "Unable to process registration. Please try again.",
            500,
        )

    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


# ---------------------------------------------------------------------------
# Verify Razorpay payment
# Frontend endpoint: POST /api/cuet/verify-payment
# ---------------------------------------------------------------------------
@cuet_bp.route("/api/cuet/verify-payment", methods=["POST"])
def verify_payment():
    data = request.get_json(silent=True) or {}

    registration_id = data.get("registration_id")
    payment_id = str(data.get("razorpay_payment_id", "") or "").strip()
    order_id = str(data.get("razorpay_order_id", "") or "").strip()
    signature = str(data.get("razorpay_signature", "") or "").strip()

    if not all([registration_id, payment_id, order_id, signature]):
        return api_error("Missing payment details", 400)

    try:
        registration_id = int(registration_id)
        if registration_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return api_error("Invalid registration ID", 400)

    conn = None
    cursor = None

    try:
        client = get_razorpay_client()

        conn = get_connection()
        cursor = conn.cursor()

        # Lock the registration row while checking/updating its payment.
        cursor.execute(
            """
            SELECT razorpay_order_id, payment_status, razorpay_payment_id
            FROM cuet_registrations
            WHERE id = %s
            FOR UPDATE
            """,
            (registration_id,),
        )

        registration = cursor.fetchone()

        if not registration:
            conn.rollback()
            return api_error("Registration not found", 404)

        saved_order_id, payment_status, saved_payment_id = registration

        if saved_order_id != order_id:
            conn.rollback()
            return api_error("Invalid Razorpay order", 400)

        # Make repeated verification requests safe.
        if payment_status == "PAID":
            if saved_payment_id == payment_id:
                conn.commit()
                return jsonify(
                    {
                        "success": True,
                        "message": "Payment was already verified",
                        "registration_id": registration_id,
                        "payment_status": "PAID",
                    }
                ), 200

            conn.rollback()
            return api_error(
                "This registration is already paid with a different payment",
                409,
            )

        # Verify the signature using the server-side Razorpay secret.
        client.utility.verify_payment_signature(
            {
                "razorpay_order_id": order_id,
                "razorpay_payment_id": payment_id,
                "razorpay_signature": signature,
            }
        )

        # Confirm the payment details directly with Razorpay.
        payment = client.payment.fetch(payment_id)

        if (
            payment.get("order_id") != order_id
            or payment.get("status") != "captured"
            or payment.get("amount") != COURSE_FEE
            or payment.get("currency") != COURSE_CURRENCY
        ):
            conn.rollback()
            return api_error(
                "Payment is not captured or payment details are invalid",
                400,
            )

        cursor.execute(
            """
            UPDATE cuet_registrations
            SET payment_status = 'PAID',
                razorpay_payment_id = %s
            WHERE id = %s
              AND razorpay_order_id = %s
              AND payment_status = 'PENDING'
            """,
            (payment_id, registration_id, order_id),
        )

        if cursor.rowcount != 1:
            conn.rollback()
            return api_error(
                "Payment status could not be updated. Please contact support.",
                409,
            )

        conn.commit()

        return jsonify(
            {
                "success": True,
                "message": "Payment verified successfully",
                "registration_id": registration_id,
                "payment_status": "PAID",
            }
        ), 200

    except razorpay.errors.SignatureVerificationError:
        if conn:
            conn.rollback()
        return api_error("Payment signature verification failed", 400)

    except Exception:
        if conn:
            conn.rollback()

        current_app.logger.exception("CUET payment verification failed")
        return api_error("Payment verification failed", 500)

    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
