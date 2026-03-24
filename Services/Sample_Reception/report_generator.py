"""
report_generator.py
────────────────────────────────────────────────────────────────
Flask Blueprint that provides:

  GET  /api/reports/stats          – JSON data for the four live report tables
  GET  /api/export/report          – Excel export for a single report type

Query parameters (all optional):
  date_from      – ISO date string  (e.g. 2026-01-01)
  date_to        – ISO date string  (e.g. 2026-03-31)
  test_request   – exact test name  (matches within semicolon-separated list)
  progress       – one of: Pending | In Progress | On Hold | Completed | Rejected
  report         – (export only) sample | tests | progress | regional

Registration in app.py:
  from report_generator import report_bp
  app.register_blueprint(report_bp)
────────────────────────────────────────────────────────────────
"""

import io
from collections import defaultdict
from datetime import datetime
from functools import wraps

from flask import Blueprint, jsonify, request, send_file
from flask_login import current_user, login_required

# ── Blueprint ─────────────────────────────────────────────────
report_bp = Blueprint("report_generator", __name__)

# ── Lazy imports (resolved at request time to avoid circular imports) ─────────
def _get_db_and_model():
    """Return (db, SampleReception) — imported lazily to avoid circular deps."""
    from models import db, SampleReception          # noqa: PLC0415
    return db, SampleReception


# ── Access decorator (mirrors the one in app.py) ──────────────
def staff_or_above(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if current_user.role_name not in ("staff", "reviewer", "admin"):
            from flask import abort
            abort(403)
        return f(*args, **kwargs)
    return decorated


# ── Shared helpers ────────────────────────────────────────────

ALL_STATUSES = ["Pending", "In Progress", "On Hold", "Completed", "Rejected"]


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _split_tests(raw: str) -> list[str]:
    """Split a semicolon-separated test_request string into individual names."""
    if not raw:
        return []
    return [t.strip() for t in raw.split(";") if t.strip()]


def _normalise_test_key(raw: str) -> str:
    """
    Normalise a test_request value so that order does not matter.
    "AST; Residue" and "Residue; AST" both become "AST; Residue"
    (parts sorted alphabetically, joined with "; ").
    Returns "(Not specified)" for empty/null values.
    """
    if not raw or not raw.strip():
        return "(Not specified)"
    parts = sorted(p.strip() for p in raw.split(";") if p.strip())
    return "; ".join(parts)


def _apply_report_filters(args):
    """
    Build and return a filtered list of SampleReception objects.
    Applies: date_from, date_to, progress (SQL-level) then test_request (Python-level).
    """
    _, SampleReception = _get_db_and_model()

    query = SampleReception.query

    if args.get("progress"):
        query = query.filter(SampleReception.progress == args["progress"])

    if args.get("date_from"):
        dt = _parse_date(args["date_from"])
        if dt:
            query = query.filter(SampleReception.date_received >= dt)

    if args.get("date_to"):
        dt = _parse_date(args["date_to"])
        if dt:
            query = query.filter(SampleReception.date_received <= dt)

    samples = query.all()

    # Test-request filter — normalised match so order does not matter.
    # "AST; Residue" and "Residue; AST" both match a filter of "AST; Residue".
    raw_filter = (args.get("test_request") or "").strip()
    if raw_filter:
        normalised_filter = _normalise_test_key(raw_filter).lower()
        samples = [
            s for s in samples
            if _normalise_test_key(s.test_request or "").lower() == normalised_filter
        ]

    return samples


# ── Statistical aggregation functions ────────────────────────

def _compute_sample_statistics(samples: list) -> list[dict]:
    """One row per SampleReception record — raw breakdown."""
    return [
        {
            "surveillance_type":  s.surveillance_type  or "—",
            "surveillance_level": s.surveillance_level or "—",
            "species":            s.species            or "—",
            "product_category":   s.product_category   or "—",
            "purpose":            s.purpose            or "—",
            "sample_type":        s.sample_type        or "—",
            "num_samples":        s.num_samples        or 0,
        }
        for s in samples
    ]


def _compute_test_statistics(samples: list) -> list[dict]:
    """
    Group by normalised test_request — order of tests does not matter.
    "AST; Residue" and "Residue; AST" are counted as the same combination.
    Combinations are never split: "AST; Residue" is its own row, separate
    from "AST" alone.
    Sorted descending by count.
    """
    counter: dict[str, int] = defaultdict(int)
    for s in samples:
        key = _normalise_test_key(s.test_request or "")
        counter[key] += s.num_samples or 0

    return sorted(
        [{"test_request": k, "num_samples": v} for k, v in counter.items()],
        key=lambda x: -x["num_samples"],
    )


def _compute_progress_statistics(samples: list) -> list[dict]:
    """
    Sum of num_samples per status — consistent with other report types.
    All five statuses always appear, even if zero.
    """
    counter: dict[str, int] = defaultdict(int)
    for s in samples:
        counter[s.progress or "Pending"] += s.num_samples or 0

    return [
        {"status": st, "num_samples": counter.get(st, 0)}
        for st in ALL_STATUSES
    ]


def _compute_regional_statistics(samples: list) -> list[dict]:
    """
    Aggregated num_samples grouped by (region, sample_type).
    Sorted alphabetically by region then sample_type.
    """
    bucket: dict[tuple, int] = {}
    for s in samples:
        key = (s.region or "—", s.sample_type or "—")
        bucket[key] = bucket.get(key, 0) + (s.num_samples or 0)

    return sorted(
        [{"region": k[0], "sample_type": k[1], "num_samples": v} for k, v in bucket.items()],
        key=lambda x: (x["region"], x["sample_type"]),
    )


# ── Excel builder ─────────────────────────────────────────────

def _make_workbook(report_type: str, samples: list) -> io.BytesIO:
    """Build and return a BytesIO .xlsx for the requested report type."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)   # drop default sheet

    # ── Style constants ───────────────────────────────────────
    hdr_font   = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
    hdr_fill   = PatternFill("solid", fgColor="00875A")
    hdr_align  = Alignment(horizontal="center", vertical="center", wrap_text=True)
    body_font  = Font(name="Calibri", size=10)
    body_align = Alignment(vertical="center")
    alt_fill   = PatternFill("solid", fgColor="EAF7F2")
    tot_fill   = PatternFill("solid", fgColor="D1F0E3")
    tot_font   = Font(name="Calibri", bold=True, size=10, color="006644")
    thin       = Side(style="thin", color="C8E0D8")
    bdr        = Border(left=thin, right=thin, top=thin, bottom=thin)

    def _write_sheet(ws, headers: list, rows: list[list], total_row: list | None = None):
        # Header
        ws.append(headers)
        for ci in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=ci)
            c.font = hdr_font; c.fill = hdr_fill
            c.alignment = hdr_align; c.border = bdr
        ws.row_dimensions[1].height = 28

        # Data rows
        for ri, row in enumerate(rows, start=2):
            ws.append(row)
            fill = alt_fill if ri % 2 == 0 else None
            for ci in range(1, len(headers) + 1):
                c = ws.cell(row=ri, column=ci)
                c.font = body_font; c.alignment = body_align; c.border = bdr
                if fill:
                    c.fill = fill

        # Grand Total row
        if total_row is not None:
            tr_idx = len(rows) + 2
            ws.append(total_row)
            for ci in range(1, len(headers) + 1):
                c = ws.cell(row=tr_idx, column=ci)
                c.font = tot_font; c.fill = tot_fill; c.border = bdr

        # Auto column widths
        for ci in range(1, len(headers) + 1):
            max_len = len(str(headers[ci - 1]))
            for ri in range(2, ws.max_row + 1):
                v = ws.cell(row=ri, column=ci).value
                if v:
                    max_len = max(max_len, min(len(str(v)), 50))
            ws.column_dimensions[get_column_letter(ci)].width = max_len + 4

        ws.freeze_panes = "A2"

    # ── Report-specific sheet construction ────────────────────
    if report_type == "sample":
        ws = wb.create_sheet("Sample Statistics")
        headers = [
            "Surveillance Type", "Surveillance Level", "Animal Species",
            "Product Category", "Purpose", "Sample Type", "No. of Samples",
        ]
        rows = [
            [
                s.surveillance_type  or "—",
                s.surveillance_level or "—",
                s.species            or "—",
                s.product_category   or "—",
                s.purpose            or "—",
                s.sample_type        or "—",
                s.num_samples        or 0,
            ]
            for s in samples
        ]
        _write_sheet(ws, headers, rows)

    elif report_type == "tests":
        ws = wb.create_sheet("Test Statistics")
        headers = ["Test Requested", "No. of Samples"]
        stats = _compute_test_statistics(samples)
        rows  = [[r["test_request"], r["num_samples"]] for r in stats]
        grand = sum(r[1] for r in rows)
        _write_sheet(ws, headers, rows, total_row=["Grand Total", grand])

    elif report_type == "progress":
        ws = wb.create_sheet("Progress Statistics")
        headers = ["Sample Status", "No. of Samples"]
        stats = _compute_progress_statistics(samples)
        rows  = [[r["status"], r["num_samples"]] for r in stats]
        grand = sum(r[1] for r in rows)
        _write_sheet(ws, headers, rows, total_row=["Grand Total", grand])

    elif report_type == "regional":
        ws = wb.create_sheet("Regional Statistics")
        headers = ["Region", "Sample Type", "No. of Samples"]
        stats = _compute_regional_statistics(samples)
        rows  = [[r["region"], r["sample_type"], r["num_samples"]] for r in stats]
        grand = sum(r[2] for r in rows)
        _write_sheet(ws, headers, rows, total_row=["Grand Total", "", grand])

    else:
        raise ValueError(f"Unknown report type: {report_type!r}")

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ── Routes ────────────────────────────────────────────────────

@report_bp.route("/api/reports/tests-available")
@staff_or_above
def api_tests_available():
    """
    Return a deduplicated, sorted list of every unique test_request value
    found in sample data. Combinations like "AST; Residue" are returned
    as a single entry — they are never split.
    """
    _, SampleReception = _get_db_and_model()

    rows = (
        SampleReception.query
        .with_entities(SampleReception.test_request)
        .filter(SampleReception.test_request.isnot(None))
        .all()
    )

    found: set[str] = set()
    for (raw,) in rows:
        val = _normalise_test_key(raw or "")
        if val != "(Not specified)":
            found.add(val)

    return jsonify(sorted(found))

@report_bp.route("/api/reports/stats")
@staff_or_above
def api_report_stats():
    """
    Return JSON data for all four live report tables.

    Response shape:
    {
      "sample_statistics":   [...],
      "test_statistics":     [...],
      "progress_statistics": [...],
      "regional_statistics": [...],
      "total_records":       int
    }
    """
    samples = _apply_report_filters(request.args)

    return jsonify({
        "sample_statistics":   _compute_sample_statistics(samples),
        "test_statistics":     _compute_test_statistics(samples),
        "progress_statistics": _compute_progress_statistics(samples),
        "regional_statistics": _compute_regional_statistics(samples),
        "total_records":       len(samples),
    })


@report_bp.route("/api/export/report")
@staff_or_above
def api_export_report():
    """
    Export a single report type as .xlsx.

    Required query param:  report = sample | tests | progress | regional
    Optional filter params: date_from, date_to, test_request, progress
    """
    report_type = (request.args.get("report") or "").strip().lower()
    valid_types = {"sample", "tests", "progress", "regional"}

    if report_type not in valid_types:
        return jsonify({
            "error": f"Invalid report type '{report_type}'. "
                     f"Must be one of: {', '.join(sorted(valid_types))}."
        }), 422

    samples = _apply_report_filters(request.args)

    try:
        buf = _make_workbook(report_type, samples)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422

    ts    = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"report_{report_type}_{ts}.xlsx"

    return send_file(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=fname,
    )