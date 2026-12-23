import csv
import io
import sys
from pathlib import Path
from flask import Flask, Response, jsonify, redirect, render_template, request, url_for
from db import get_connection, init_db


def resource_path(relative_path: str) -> str:
    base_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base_path / relative_path)


app = Flask(__name__, template_folder=resource_path("templates"))
init_db()

TIME_SLOTS = [
    "09:00 AM - 11:00 AM",
    "11:00 AM - 01:00 PM",
    "02:00 PM - 04:00 PM",
    "04:00 PM - 06:00 PM",
]


def normalize_time_slot(slot: str) -> str:
    return " ".join(slot.strip().split()).lower()


def compute_split(gross_amount: float, coop_fee_pct: float) -> tuple[float, float]:
    coop_pool = round(gross_amount * (coop_fee_pct / 100.0), 2)
    worker_payout = round(gross_amount - coop_pool, 2)
    return coop_pool, worker_payout


def compute_dividends(conn, distributable_pool: float) -> tuple[list[dict], int]:
    rows = conn.execute(
        """
        SELECT
            m.id,
            m.name,
            m.role,
            m.ward_or_area,
            m.coop_shares,
            ROUND(AVG(r.rating), 1) AS avg_rating,
            COUNT(r.id) AS review_count
        FROM members m
        LEFT JOIN services s ON s.provider_id = m.id
        LEFT JOIN bookings b ON b.service_id = s.id
        LEFT JOIN reviews r ON r.booking_id = b.id
        GROUP BY m.id
        ORDER BY m.coop_shares DESC, m.id ASC
        """
    ).fetchall()

    total_shares = sum(int(r["coop_shares"]) for r in rows)
    enriched = []
    for r in rows:
        shares = int(r["coop_shares"])
        share_pct = round((shares / total_shares) * 100.0, 2) if total_shares > 0 else 0.0
        dividend = (
            round(distributable_pool * (shares / total_shares), 2)
            if total_shares > 0 and distributable_pool > 0
            else 0.0
        )
        item = dict(r)
        item["share_pct"] = share_pct
        item["estimated_dividend"] = dividend
        enriched.append(item)

    return enriched, total_shares


def get_pool_summary(conn):
    return conn.execute(
        """
        SELECT
            COALESCE(SUM(gross_amount), 0) AS total_gross,
            COALESCE(SUM(coop_pool_amount), 0) AS total_pool,
            COALESCE(SUM(worker_payout), 0) AS total_payout,
            COALESCE(
                SUM(CASE WHEN status = 'completed' THEN coop_pool_amount ELSE 0 END),
                0
            ) AS completed_pool
        FROM bookings
        WHERE status != 'cancelled'
        """
    ).fetchone()


@app.route("/")
def dashboard():
    with get_connection() as conn:
        pool_summary = get_pool_summary(conn)
        recent_bookings = conn.execute(
            """
            SELECT
                b.*,
                s.title AS service_title,
                m.name AS provider_name
            FROM bookings b
            JOIN services s ON b.service_id = s.id
            JOIN members m ON s.provider_id = m.id
            ORDER BY b.created_at DESC, b.id DESC
            LIMIT 5
            """
        ).fetchall()
        counts = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM members) AS member_count,
                (SELECT COUNT(*) FROM services) AS service_count,
                (SELECT COUNT(*) FROM bookings WHERE status != 'cancelled') AS booking_count
            """
        ).fetchone()

    return render_template(
        "dashboard.html",
        active_page="dashboard",
        pool_summary=pool_summary,
        recent_bookings=recent_bookings,
        counts=counts,
    )


@app.route("/transparency")
def transparency_page():
    with get_connection() as conn:
        pool_summary = get_pool_summary(conn)

    return render_template(
        "transparency.html",
        active_page="transparency",
        pool_summary=pool_summary,
    )


@app.route("/services", methods=["GET", "POST"])
def services_page():
    if request.method == "POST":
        provider_name = request.form.get("provider_name", "").strip()
        ward_or_area = request.form.get("ward_or_area", "").strip() or "General Ward"
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "Household").strip()
        base_rate = float(request.form.get("base_rate", 0) or 0)
        coop_fee_pct = float(request.form.get("coop_fee_pct", 10.0) or 10.0)

        if provider_name and title and base_rate > 0:
            with get_connection() as conn:
                existing = conn.execute(
                    "SELECT id FROM members WHERE LOWER(name) = LOWER(?)",
                    (provider_name,),
                ).fetchone()

                if existing:
                    provider_id = existing["id"]
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO members (name, role, ward_or_area, coop_shares)
                        VALUES (?, 'worker', ?, 1)
                        """,
                        (provider_name, ward_or_area),
                    )
                    provider_id = cur.lastrowid

                conn.execute(
                    """
                    INSERT INTO services (provider_id, title, category, base_rate, coop_fee_pct)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (provider_id, title, category, base_rate, max(0.0, min(coop_fee_pct, 50.0))),
                )
        return redirect(url_for("services_page"))

    with get_connection() as conn:
        services = conn.execute(
            """
            SELECT
                s.*,
                m.name AS provider_name,
                m.ward_or_area,
                ROUND(AVG(r.rating), 1) AS avg_rating,
                COUNT(r.id) AS review_count
            FROM services s
            JOIN members m ON s.provider_id = m.id
            LEFT JOIN bookings b ON b.service_id = s.id
            LEFT JOIN reviews r ON r.booking_id = b.id
            GROUP BY s.id
            ORDER BY s.id DESC
            """
        ).fetchall()

    return render_template(
        "services.html",
        active_page="services",
        services=services,
    )


@app.route("/bookings", methods=["GET", "POST"])
def bookings_page():
    error_message = None
    success_message = None

    if request.method == "POST":
        service_id = int(request.form.get("service_id", 0) or 0)
        client_name = request.form.get("client_name", "").strip()
        scheduled_date = request.form.get("scheduled_date", "").strip()
        time_slot = request.form.get("time_slot", "").strip()
        normalized_slot = normalize_time_slot(time_slot)

        if client_name and scheduled_date and normalized_slot and service_id > 0:
            with get_connection() as conn:
                service = conn.execute(
                    """
                    SELECT s.base_rate, s.coop_fee_pct, s.provider_id, m.name AS provider_name
                    FROM services s
                    JOIN members m ON s.provider_id = m.id
                    WHERE s.id = ?
                    """,
                    (service_id,),
                ).fetchone()

                if service:
                    conflict = conn.execute(
                        """
                        SELECT b.id, b.time_slot
                        FROM bookings b
                        JOIN services s ON b.service_id = s.id
                        WHERE s.provider_id = ?
                          AND b.scheduled_date = ?
                          AND LOWER(TRIM(b.time_slot)) = ?
                          AND b.status != 'cancelled'
                        LIMIT 1
                        """,
                        (service["provider_id"], scheduled_date, normalized_slot),
                    ).fetchone()

                    if conflict:
                        error_message = (
                            f"{service['provider_name']} is not available on {scheduled_date} "
                            f"during {conflict['time_slot']} (already booked — Booking #{conflict['id']}). "
                            "Please enter a different time slot or date."
                        )
                    else:
                        gross = float(service["base_rate"])
                        coop_pool, worker_payout = compute_split(gross, float(service["coop_fee_pct"]))
                        display_slot = " ".join(time_slot.split())
                        conn.execute(
                            """
                            INSERT INTO bookings (
                                service_id, client_name, scheduled_date, time_slot, status,
                                gross_amount, coop_pool_amount, worker_payout
                            )
                            VALUES (?, ?, ?, ?, 'requested', ?, ?, ?)
                            """,
                            (
                                service_id,
                                client_name,
                                scheduled_date,
                                display_slot,
                                gross,
                                coop_pool,
                                worker_payout,
                            ),
                        )
                        success_message = (
                            f"Booking confirmed! {service['provider_name']} is available and "
                            f"booked for {scheduled_date} ({display_slot})."
                        )

    with get_connection() as conn:
        services = conn.execute(
            """
            SELECT s.*, m.name AS provider_name
            FROM services s
            JOIN members m ON s.provider_id = m.id
            ORDER BY s.title ASC
            """
        ).fetchall()
        bookings = conn.execute(
            """
            SELECT
                b.*,
                s.title AS service_title,
                s.category,
                m.name AS provider_name,
                r.id AS review_id,
                r.rating AS review_rating,
                r.comment AS review_comment
            FROM bookings b
            JOIN services s ON b.service_id = s.id
            JOIN members m ON s.provider_id = m.id
            LEFT JOIN reviews r ON r.booking_id = b.id
            ORDER BY b.created_at DESC, b.id DESC
            """
        ).fetchall()

    return render_template(
        "bookings.html",
        active_page="bookings",
        services=services,
        bookings=bookings,
        time_slots=TIME_SLOTS,
        error_message=error_message,
        success_message=success_message,
    )


@app.post("/bookings/<int:booking_id>/status")
def update_booking_status(booking_id: int):
    new_status = request.form.get("status", "")
    if new_status in ("requested", "confirmed", "completed", "cancelled"):
        with get_connection() as conn:
            conn.execute(
                "UPDATE bookings SET status = ? WHERE id = ?", (new_status, booking_id)
            )
    return redirect(url_for("bookings_page"))


@app.post("/bookings/<int:booking_id>/review")
def submit_review(booking_id: int):
    try:
        rating = int(request.form.get("rating", 0))
    except ValueError:
        return redirect(url_for("bookings_page"))

    comment = request.form.get("comment", "").strip()
    if 1 <= rating <= 5:
        with get_connection() as conn:
            booking = conn.execute(
                "SELECT status FROM bookings WHERE id = ?", (booking_id,)
            ).fetchone()
            if booking and booking["status"] == "completed":
                conn.execute(
                    """
                    INSERT INTO reviews (booking_id, rating, comment)
                    VALUES (?, ?, ?)
                    ON CONFLICT(booking_id) DO UPDATE SET
                        rating = excluded.rating,
                        comment = excluded.comment,
                        created_at = CURRENT_TIMESTAMP
                    """,
                    (booking_id, rating, comment),
                )
    return redirect(url_for("bookings_page"))


@app.route("/members", methods=["GET", "POST"])
def members_page():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        role = request.form.get("role", "worker").strip()
        ward = request.form.get("ward_or_area", "").strip()
        shares = int(request.form.get("coop_shares", 1) or 1)

        if name and ward and role in ("worker", "resident"):
            with get_connection() as conn:
                conn.execute(
                    "INSERT INTO members (name, role, ward_or_area, coop_shares) VALUES (?, ?, ?, ?)",
                    (name, role, ward, max(1, shares)),
                )
        return redirect(url_for("members_page"))

    with get_connection() as conn:
        pool_summary = get_pool_summary(conn)
        members_with_dividends, total_shares = compute_dividends(
            conn, float(pool_summary["completed_pool"])
        )

    return render_template(
        "members.html",
        active_page="members",
        members=members_with_dividends,
        total_shares=total_shares,
        pool_summary=pool_summary,
    )


@app.post("/members/<int:member_id>/delete")
def delete_member(member_id: int):
    with get_connection() as conn:
        conn.execute("DELETE FROM members WHERE id = ?", (member_id,))
    return redirect(url_for("members_page"))


@app.get("/export/bookings.csv")
def export_bookings_csv():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                b.id,
                s.title AS service_title,
                s.category,
                m.name AS provider_name,
                b.client_name,
                b.scheduled_date,
                b.time_slot,
                b.status,
                b.gross_amount,
                b.coop_pool_amount,
                b.worker_payout,
                r.rating AS review_rating,
                r.comment AS review_comment,
                b.created_at
            FROM bookings b
            JOIN services s ON b.service_id = s.id
            JOIN members m ON s.provider_id = m.id
            LEFT JOIN reviews r ON r.booking_id = b.id
            ORDER BY b.id ASC
            """
        ).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Booking ID",
            "Service",
            "Category",
            "Provider",
            "Client",
            "Scheduled Date",
            "Time Slot",
            "Status",
            "Gross Amount",
            "Co-op Pool",
            "Worker Payout",
            "Rating (1-5)",
            "Review Comment",
            "Created At",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"],
                r["service_title"],
                r["category"],
                r["provider_name"],
                r["client_name"],
                r["scheduled_date"],
                r["time_slot"],
                r["status"],
                f"{r['gross_amount']:.2f}",
                f"{r['coop_pool_amount']:.2f}",
                f"{r['worker_payout']:.2f}",
                r["review_rating"] if r["review_rating"] is not None else "",
                r["review_comment"] or "",
                r["created_at"],
            ]
        )

    csv_bytes = output.getvalue().encode("utf-8-sig")
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="coop_bookings_ledger.csv"'},
    )


@app.get("/api/summary")
def api_summary():
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_bookings,
                COALESCE(SUM(gross_amount), 0) AS total_gross,
                COALESCE(SUM(coop_pool_amount), 0) AS total_coop_pool,
                COALESCE(SUM(worker_payout), 0) AS total_worker_payout,
                COALESCE(
                    SUM(CASE WHEN status = 'completed' THEN coop_pool_amount ELSE 0 END),
                    0
                ) AS completed_coop_pool,
                ROUND(AVG(r.rating), 2) AS overall_avg_rating
            FROM bookings b
            LEFT JOIN reviews r ON r.booking_id = b.id
            WHERE b.status != 'cancelled'
            """
        ).fetchone()
    return jsonify(dict(row))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)