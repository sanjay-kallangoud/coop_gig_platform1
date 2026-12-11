from flask import Flask, jsonify, redirect, render_template, request, url_for
from db import get_connection, init_db

app = Flask(__name__)
init_db()


def compute_split(gross_amount: float, coop_fee_pct: float) -> tuple[float, float]:
    coop_pool = round(gross_amount * (coop_fee_pct / 100.0), 2)
    worker_payout = round(gross_amount - coop_pool, 2)
    return coop_pool, worker_payout


@app.route("/")
def index():
    with get_connection() as conn:
        members = conn.execute(
            "SELECT * FROM members ORDER BY created_at DESC, id DESC"
        ).fetchall()
        services = conn.execute(
            """
            SELECT s.*, m.name AS provider_name, m.ward_or_area
            FROM services s
            JOIN members m ON s.provider_id = m.id
            ORDER BY s.id DESC
            """
        ).fetchall()
        bookings = conn.execute(
            """
            SELECT b.*, s.title AS service_title, s.category
            FROM bookings b
            JOIN services s ON b.service_id = s.id
            ORDER BY b.created_at DESC, b.id DESC
            """
        ).fetchall()
        pool_summary = conn.execute(
            """
            SELECT
                COALESCE(SUM(gross_amount), 0) AS total_gross,
                COALESCE(SUM(coop_pool_amount), 0) AS total_pool,
                COALESCE(SUM(worker_payout), 0) AS total_payout
            FROM bookings
            WHERE status != 'cancelled'
            """
        ).fetchone()

    return render_template(
        "index.html",
        members=members,
        services=services,
        bookings=bookings,
        pool_summary=pool_summary,
    )


@app.post("/members")
def add_member():
    name = request.form.get("name", "").strip()
    role = request.form.get("role", "worker").strip()
    ward = request.form.get("ward_or_area", "").strip()
    shares = int(request.form.get("coop_shares", 1) or 1)

    if not name or not ward or role not in ("worker", "resident"):
        return redirect(url_for("index"))

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO members (name, role, ward_or_area, coop_shares) VALUES (?, ?, ?, ?)",
            (name, role, ward, max(1, shares)),
        )
    return redirect(url_for("index"))


@app.post("/services")
def add_service():
    provider_id = int(request.form.get("provider_id", 0))
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Household").strip()
    base_rate = float(request.form.get("base_rate", 0))
    coop_fee_pct = float(request.form.get("coop_fee_pct", 10.0))

    if not title or base_rate <= 0 or provider_id <= 0:
        return redirect(url_for("index"))

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO services (provider_id, title, category, base_rate, coop_fee_pct)
            VALUES (?, ?, ?, ?, ?)
            """,
            (provider_id, title, category, base_rate, max(0.0, min(coop_fee_pct, 50.0))),
        )
    return redirect(url_for("index"))


@app.post("/bookings")
def create_booking():
    service_id = int(request.form.get("service_id", 0))
    client_name = request.form.get("client_name", "").strip()
    scheduled_date = request.form.get("scheduled_date", "").strip()

    if not client_name or not scheduled_date or service_id <= 0:
        return redirect(url_for("index"))

    with get_connection() as conn:
        service = conn.execute(
            "SELECT base_rate, coop_fee_pct FROM services WHERE id = ?", (service_id,)
        ).fetchone()
        if not service:
            return redirect(url_for("index"))

        gross = float(service["base_rate"])
        coop_pool, worker_payout = compute_split(gross, float(service["coop_fee_pct"]))

        conn.execute(
            """
            INSERT INTO bookings (
                service_id, client_name, scheduled_date, status,
                gross_amount, coop_pool_amount, worker_payout
            )
            VALUES (?, ?, ?, 'requested', ?, ?, ?)
            """,
            (service_id, client_name, scheduled_date, gross, coop_pool, worker_payout),
        )
    return redirect(url_for("index"))


@app.post("/bookings/<int:booking_id>/status")
def update_booking_status(booking_id: int):
    new_status = request.form.get("status", "")
    if new_status not in ("requested", "confirmed", "completed", "cancelled"):
        return redirect(url_for("index"))

    with get_connection() as conn:
        conn.execute(
            "UPDATE bookings SET status = ? WHERE id = ?", (new_status, booking_id)
        )
    return redirect(url_for("index"))


@app.get("/api/summary")
def api_summary():
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_bookings,
                COALESCE(SUM(gross_amount), 0) AS total_gross,
                COALESCE(SUM(coop_pool_amount), 0) AS total_coop_pool,
                COALESCE(SUM(worker_payout), 0) AS total_worker_payout
            FROM bookings
            WHERE status != 'cancelled'
            """
        ).fetchone()
    return jsonify(dict(row))


if __name__ == "__main__":
    app.run(debug=True)
