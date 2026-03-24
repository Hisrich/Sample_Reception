"""
report_routes.py — Flask Blueprint for report generation supporting routes.

Wires the generate_report.html template to the inventory pipeline using
your existing SessionLocal / SQLAlchemy setup from models.py.

Register in app.py:
    from report_routes import report_bp, generate_report_post
    app.register_blueprint(report_bp)

Then in your existing /generate-report route:
    if request.method == 'POST':
        return generate_report_post()
"""

from __future__ import annotations

import io
import os
import threading
from datetime import datetime, date, timedelta
from pathlib import Path

import pandas as pd
from flask import Blueprint, jsonify, request, send_file, session, current_app
from sqlalchemy.orm import joinedload

from models import (
    SessionLocal,
    Reports,
    Products,
    StaffInitials,
    Categories,
    UnitofMeasure,
    StorageLocation,
    Suppliers,
)
from report_pipeline import InventoryReportPipeline

report_bp = Blueprint("report_bp", __name__)

# Directory where generated .docx files are saved
REPORTS_DIR = Path("reports")
REPORTS_DIR.mkdir(exist_ok=True)


# POST handler — called from your existing /generate-report route

def generate_report_post():
    """
    Parse the form, create a Reports DB record, launch a background thread,
    and return JSON immediately so the template's AJAX handler can proceed.
    """
    form = request.form
    staff_id = session.get("staff_id") or session.get("user_id")

    if not staff_id:
        return jsonify({"success": False, "message": "Session expired. Please log in again."}), 401

    # Resolve date period 
    report_type = form.get("report_type", "monthly")
    start_date, end_date, period_label = _resolve_period(form, report_type)

    if start_date is None:
        return jsonify({"success": False, "message": "Please select a valid date period."}), 400

    # Parse include flags 
    include_transactions = "include_transactions" in form
    include_low_stock    = "include_low_stock"    in form
    include_expired      = "include_expired"      in form

    #  Create Reports record (status = generating) 
    db_session = SessionLocal()
    try:
        new_report = Reports(
            ReportName           = _build_report_name(report_type, period_label),
            ReportType           = report_type.capitalize(),
            DateGenerated        = datetime.utcnow(),
            Status               = "generating",
            StaffID              = staff_id,
            StartDate            = start_date,
            EndDate              = end_date,
            IncludeTransactions  = include_transactions,
            IncludeLowStock      = include_low_stock,
            IncludeExpired       = include_expired,
        )
        db_session.add(new_report)
        db_session.commit()
        report_id = new_report.ReportID
    finally:
        db_session.close()

    # ── Kick off background pipeline (passes app for context) ────────────
    app = current_app._get_current_object()
    thread = threading.Thread(
        target=_run_pipeline_in_background,
        args=(app, report_id, start_date, end_date),
        daemon=True,
    )
    thread.start()

    return jsonify({
        "success": True,
        "message": "Report generation started! It will be ready in about 2 minutes.",
        "report_id": report_id,
    })


# ROUTE 1 — Download completed report  (GET /download-report/<id>)

@report_bp.get("/download-report/<int:report_id>")
def download_report(report_id: int):
    db_session = SessionLocal()
    try:
        report = db_session.query(Reports).filter_by(ReportID=report_id).first()

        if not report:
            return jsonify({"error": "Report not found."}), 404

        if report.Status not in ("ready", "downloaded"):
            return jsonify({"error": "Report is not ready for download."}), 400

        if not report.FilePath or not Path(report.FilePath).exists():
            return jsonify({"error": "Report file not found on disk."}), 404

        # Read into memory before session closes
        file_bytes    = Path(report.FilePath).read_bytes()
        download_name = f"{report.ReportName}.docx"
    finally:
        db_session.close()

    return send_file(
        io.BytesIO(file_bytes),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=True,
        download_name=download_name,
    )


# ROUTE 2 — Mark as downloaded  (POST /mark-report-downloaded/<id>)

@report_bp.post("/mark-report-downloaded/<int:report_id>")
def mark_report_downloaded(report_id: int):
    db_session = SessionLocal()
    try:
        report = db_session.query(Reports).filter_by(ReportID=report_id).first()
        if not report:
            return jsonify({"success": False, "error": "Report not found."}), 404

        report.Status       = "downloaded"
        report.Downloaded   = True
        report.DownloadDate = datetime.utcnow()
        db_session.commit()
    finally:
        db_session.close()

    return jsonify({"success": True})



# ROUTE 3 — Poll for status  (GET /check-report-status/<id>)

@report_bp.get("/check-report-status/<int:report_id>")
def check_report_status(report_id: int):
    db_session = SessionLocal()
    try:
        report = db_session.query(Reports).filter_by(ReportID=report_id).first()
        if not report:
            return jsonify({"status": "error"}), 404
        return jsonify({
            "status": report.Status,
            "report_name": report.ReportName,
            "report_type": report.ReportType,
            "error_message": report.ErrorMessage
            })
    finally:
        db_session.close()



# BACKGROUND WORKER

def _run_pipeline_in_background(app, report_id: int, start_date: date, end_date: date):
    """
    Runs in a daemon thread with its own DB session (request context is gone).
    Saves the generated .docx to REPORTS_DIR and stores the path in FilePath.
    """
    with app.app_context():
        db_session = SessionLocal()
        try:
            # 1. Build DataFrame from Products
            df = _query_inventory_df(db_session, start_date, end_date)

            if df.empty:
                _set_status(db_session, report_id, "error",
                            "No inventory records found for the selected period.")
                return

            # 2. Run the pipeline (~90 s due to Gemini rate limiting)
            pipeline = InventoryReportPipeline()
            doc_bytes = pipeline.run(
                inventory_bytes    = df.to_csv(index=False).encode(),
                inventory_filename = "inventory.csv",
            )

            # 3. Save .docx to disk
            report    = db_session.query(Reports).filter_by(ReportID=report_id).first()
            safe_name = f"report_{report_id}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.docx"
            file_path = REPORTS_DIR / safe_name
            file_path.write_bytes(doc_bytes)

            # 4. Mark ready
            report.FilePath = str(file_path)
            report.Status   = "ready"
            db_session.commit()

        except Exception as exc:
            app.logger.error("Pipeline failed for report %s: %s", report_id, exc, exc_info=True)
            _set_status(db_session, report_id, "error", str(exc))
        finally:
            db_session.close()


def _set_status(db_session, report_id: int, status: str, error_msg: str = None):
    report = db_session.query(Reports).filter_by(ReportID=report_id).first()
    if report:
        report.Status = status
        if error_msg:
            report.ErrorMessage = error_msg
        db_session.commit()


# INVENTORY QUERY — Products + relationships → pipeline DataFrame

def _query_inventory_df(db_session, start_date: date, end_date: date) -> pd.DataFrame:
    """
    Queries non-archived Products whose DateAdded falls within the period.
    Eagerly loads all relationships so the background thread does not hit
    lazy-load errors after the session would otherwise expire.

    All columns are mapped to the pipeline's canonical names.
    """
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt   = datetime.combine(end_date,   datetime.max.time())

    products = (
        db_session.query(Products)
        .options(
            joinedload(Products.category),
            joinedload(Products.unit),
            joinedload(Products.storage_location),
            joinedload(Products.supplier),
            joinedload(Products.brand),
        )
        .filter(
            Products.IsArchived == False,
            Products.DateAdded  >= start_dt,
            Products.DateAdded  <= end_dt,
        )
        .all()
    )

    if not products:
        return pd.DataFrame()

    rows = []
    for p in products:
        rows.append({
            # ── Required pipeline columns 
            "item_name":    p.ProductName,
            "quantity":     float(p.Quantity)                        if p.Quantity         else 0.0,
            "unit":         p.unit.Units                             if p.unit             else None,
            "expiry_date":  p.ExpiryDate,
            "location":     p.storage_location.StorageLocation       if p.storage_location else None,
            "min_stock":    float(p.MinimumQuantity)                 if p.MinimumQuantity  else 10.0,
            # ── Optional enrichment 
            "category":     p.category.CategoryName                  if p.category         else None,
            "supplier":     p.supplier.SupplierName                  if p.supplier         else None,
            "lot_number":   p.LotNumber,
            "batch_number": p.BatchNumber,
            "brand":        p.brand.BrandNames                       if p.brand            else None,
            "unit_price":   float(p.UnitPrice)                       if p.UnitPrice        else None,
            "date_added":   p.DateAdded,
            "date_received":p.DateReceived,
        })

    return pd.DataFrame(rows)


# HELPERS

def _resolve_period(form, report_type: str) -> tuple[date | None, date | None, str]:
    """Return (start_date, end_date, label) or (None, None, '') on bad input."""
    try:
        if report_type == "monthly":
            month_str = form.get("report_month", "")       # "2025-02"
            if not month_str:
                return None, None, ""
            year, month = int(month_str[:4]), int(month_str[5:7])
            start = date(year, month, 1)
            end   = (date(year, month + 1, 1) if month < 12 else date(year + 1, 1, 1)) - timedelta(days=1)
            return start, end, start.strftime("%B %Y")

        elif report_type == "quarterly":
            year    = int(form.get("quarter_year", 0) or 0)
            quarter = form.get("quarter", "")
            if not year or not quarter:
                return None, None, ""
            q_map = {
                "Q1": (date(year, 1, 1),  date(year, 3, 31)),
                "Q2": (date(year, 4, 1),  date(year, 6, 30)),
                "Q3": (date(year, 7, 1),  date(year, 9, 30)),
                "Q4": (date(year, 10, 1), date(year, 12, 31)),
            }
            if quarter not in q_map:
                return None, None, ""
            start, end = q_map[quarter]
            return start, end, f"{quarter} {year}"

        elif report_type == "yearly":
            year = int(form.get("report_year", 0) or 0)
            if not year:
                return None, None, ""
            return date(year, 1, 1), date(year, 12, 31), str(year)

        elif report_type == "custom":
            start = date.fromisoformat(form.get("start_date", ""))
            end   = date.fromisoformat(form.get("end_date",   ""))
            if start > end:
                return None, None, ""
            return start, end, f"{start.strftime('%d %b %Y')} – {end.strftime('%d %b %Y')}"

        return None, None, ""

    except (ValueError, KeyError, TypeError):
        return None, None, ""


def _build_report_name(report_type: str, period_label: str) -> str:
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M")
    return f"Inventory Report — {period_label} ({ts})"