import io
import os
import uuid
from datetime import datetime, timezone
from functools import wraps
import pandas as pd
from werkzeug.utils import secure_filename

from flask import (
    Flask, render_template, request, jsonify,
    abort, redirect, url_for, flash, send_file,
)
from flask_login import (
    LoginManager, login_user, logout_user,
    login_required, current_user,
)

from models import (
    db, User, Role, SampleReception, AuditTrail,
    LookupTable, EmailConfig, SOPDocument,
)

from email_service import send_sample_notification, send_test_email as _send_test_email

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from dotenv import load_dotenv


load_dotenv()

# ── SOP Upload Storage ────────────────────────────────────────────────────────
SOP_UPLOAD_FOLDER    = os.path.join(os.path.dirname(__file__), 'static', 'files', 'sops')
ALLOWED_SOP_EXTS     = {'pdf', 'doc', 'docx'}

def _allowed_sop(filename: str) -> bool:
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_SOP_EXTS

# ==================== SAMPLE CLASS DATA ====================
# Loaded once at startup from sample_class.json.
# This file is the ONLY place to add, remove, or edit sample types.
# No frontend or admin route modifies this data.

import json as _json

def _load_sample_class():
    """Load and return sample_class.json, or [] on error."""
    _path = os.path.join(os.path.dirname(__file__), 'sample_class.json')
    try:
        with open(_path, 'r', encoding='utf-8') as _f:
            data = _json.load(_f)
        print(f"✅ sample_class.json loaded — {len(data)} entries")
        return data
    except FileNotFoundError:
        print(f"⚠️  sample_class.json not found at: {_path}")
        return []
    except _json.JSONDecodeError as e:
        print(f"❌ sample_class.json is invalid JSON: {e}")
        return []

SAMPLE_CLASS_DATA = _load_sample_class()

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URI")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db.init_app(app)

# Report generator import
from report_generator import report_bp
app.register_blueprint(report_bp)


def _validate_contact(value: str, field_name: str):
    """Returns an error string if contact is invalid, else None."""
    if not value:
        return None  # optional field
    digits = ''.join(c for c in value if c.isdigit())
    if not digits:
        return f"{field_name} must contain numbers only"
    if len(digits) < 10 or len(digits) > 15:
        return f"{field_name} must be between 10 and 15 digits"
    return None


@app.route("/health")
def health():
    return jsonify({"status": "ok"}), 200


# Flask-Login
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "info"


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# Database Initialisation + Seed Data
def seed_defaults():
    """Seed roles, a default admin user, and default lookup values."""

    for role_name in ("staff", "reviewer", "admin"):
        if not Role.query.filter_by(name=role_name).first():
            db.session.add(Role(name=role_name))
    db.session.flush()

    admin_role = Role.query.filter_by(name="admin").first()
    if not User.query.filter_by(username="admin").first():
        admin = User(
            username="admin",
            email="admin@lab.local",
            first_name="System",
            last_name="Admin",
            role=admin_role,
            is_active=True,
        )
        admin.set_password("admin123")
        db.session.add(admin)

    defaults = {
        "sample_type": [
            "Blood", "Serum", "Urine", "Faeces", "Swab", "Tissue",
            "Milk", "Feed", "Water", "Soil", "Air Filter",
        ],
        "species": [
            "Canine (Dog)", "Feline (Cat)",
            "Cattle (Bull)", "Cattle (Cow)", "Cattle (Calf)",
            "Ovine (Sheep)", "Caprine (Goat)", "Porcine (Pig)",
            "Equine (Horse)", "Equine (Donkey)", "Camelid (Camel)",
            "Gallus (Chicken)", "Turkey", "Anatidae (Duck)", "Anatidae (Goose)",
            "Guinea Fowl", "Quail",
            "Tilapia", "Catfish", "Salmon", "Shrimp",
            "Lagomorph (Rabbit)",
            "Chiroptera (Bat)", "Rodent", "Non-human Primate", "Wild Bird",
            "Human", "Others",
        ],
        "test_request": [
            "Antimicrobial Susceptibility Testing (AST)",
            "Microbial Load",
            "Mycotoxins (Aflatoxins)",
            "Pathogen Identification",
            "Residue",
            "Serotyping",
            "Most Probable Number",
        ],
        "reason": [
            "Routine Testing", "Disease Outbreak Investigation",
            "Import / Export Certification", "Lab Referral", "Research",
            "Clinical Diagnosis", "Monitoring",
            "Project", "Proficiency Testing", "Others",
        ],
        "surveillance_type": ["Active", "Passive", "Event-based", "Lab Referral"],
        "surveillance_level": [
            "Diseased terrestrial animals",
            "Healthy terrestrial animals",
            "Diseased aquatic animals",
            "Healthy aquatic animals",
            "Food at processing and point of sale",
            "Sentinel Site Confirmation",
            "Environment",
            "Others",
        ],
        "surveillance_section": [
            "Animal Level", "Clinical", "Farm Level", "Food Safety",
            "Market Level", "Sentinel Site Confirmation", "Others",
        ],
        "section": [
            "Antimicrobial Susceptibility Test (AST)",
            "Microbial Load",
            "Mycotoxins (Aflatoxins)",
            "Pathogen Identification",
            "Residue",
            "Serotyping",
            "Most Probable Number",
        ],
        "place_of_collection": [
            "Food Service Establishment", "Processing Plant", "Retail Store",
            "Harbour", "Market", "Hospital or School", "Farm", "Airport", "Other",
        ],
        "sample_descriptor": ["Product", "Specimen"],
        "sampling_plan":     ["Yes", "No"],
        "product_category": [
            "Animal Feed", "Dairy Product",
            "Cereal", "Medicine", "Oil", "Meat Product",
            "Fish and Seafood",
            "Fruit and Vegetable",
            "Processed Food",
            "Herbal Product",
            "Spices and Seasonings",
            "Grains and Legumes",
            "Bakery Product",
            "Frozen Food",
            "Infant Food",
            "Dietary Supplement",
            "Food Additives",
            "Alcoholic Beverage",
            "Non-Alcoholic Beverage",
            "Other",
        ],
        "referral_lab": [
            "Kumasi Veterinary Laboratory (KVL)",
            "University of Ghana Medical Microbiology (UGMML)",
            "Accra Veterinary Laboratory (AVL)",
            "Noguchi Memorial Institute for Medical Research (NMIMR)",
            "Central Veterinary Laboratory, Kpong-Tamale (CVL)",
            "Ghana Standards Authority (GSA)",
            "Other"
        ],
    }

    for category, values in defaults.items():
        for i, val in enumerate(values):
            if not LookupTable.query.filter_by(category=category, value=val).first():
                db.session.add(LookupTable(category=category, value=val, sort_order=i))

    db.session.commit()


with app.app_context():
    db.create_all()
    seed_defaults()


# ─────────────────────────────────────────────
# Role-based Access Decorators
# ─────────────────────────────────────────────
def roles_required(*role_names):
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated(*args, **kwargs):
            if current_user.role_name not in role_names:
                abort(403)
            return f(*args, **kwargs)
        return decorated
    return decorator

def staff_or_above(f):    return roles_required("staff", "reviewer", "admin")(f)
def reviewer_or_above(f): return roles_required("reviewer", "admin")(f)
def admin_only(f):        return roles_required("admin")(f)


# ─────────────────────────────────────────────
# ID Generators
# ─────────────────────────────────────────────
def _next_seq(prefix: str, column) -> str:
    year    = datetime.now().year
    pattern = f"{prefix}-{year}-%"
    last    = (
        db.session.query(column)
        .filter(column.like(pattern))
        .order_by(column.desc())
        .first()
    )
    seq = int(last[0].split("-")[-1]) + 1 if last else 1
    return f"{prefix}-{year}-{seq:05d}"

def generate_sn():     return _next_seq("SN",  SampleReception.sn)

def generate_lab_id() -> str:
    year2 = str(datetime.now().year)[-2:]
    last = (
        db.session.query(SampleReception.lab_id)
        .filter(SampleReception.lab_id.like(f"FS/%/{year2}"))
        .order_by(SampleReception.lab_id.desc())
        .first()
    )
    if last:
        try:
            seq = int(last[0].split("/")[1]) + 1
        except (IndexError, ValueError):
            seq = 1
    else:
        seq = 1
    return f"FS/{seq:03d}/{year2}"


# ─────────────────────────────────────────────
# Audit Helper
# ─────────────────────────────────────────────
def log_audit(sample, action, field, detail, user=None):
    actor = user or (current_user.username if current_user.is_authenticated else "System")
    db.session.add(AuditTrail(
        sample_reception_id=sample.id,
        action=action, field=field, detail=detail, user=actor,
    ))


# ─────────────────────────────────────────────
# Date parse helper
# ─────────────────────────────────────────────
def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None

# ─────────────────────────────────────────────
# Export helpers
# ─────────────────────────────────────────────

# Master column list: (field_key, display_header)
EXPORT_COLUMNS = [
    ("sn",                      "Serial No."),
    ("lab_id",                  "Lab ID"),
    ("sample_id",               "Sample ID"),
    ("origin",                  "Origin"),
    ("date_received",           "Date Received"),
    ("time_received",           "Time Received"),           # ── NEW
    ("sender_name",             "Sender Name"),
    ("sender_contact",          "Sender Contact"),
    ("owner_name",              "Owner Name"),
    ("owner_contact",           "Owner Contact"),
    ("owner_email",             "Owner Email"),
    ("country",                 "Country"),
    ("region",                  "Region"),
    ("mmda",                    "MMDA"),
    ("town",                    "Town"),
    ("place_of_collection",     "Place of Collection"),
    ("gps_address",             "GPS Address"),
    ("latitude",                "Latitude"),
    ("longitude",               "Longitude"),
    ("sample_type",             "Sample Type"),
    ("num_samples",             "No. of Samples"),
    ("sample_temperature",      "Sample Temp (°C)"),
    ("sample_quality",          "Sample Quality"),          # ── NEW
    ("date_collected",          "Date Collected"),
    ("time_collected",          "Time Collected"),
    ("sampling_plan",           "Sampling Plan"),
    ("pooled_sample",           "Pooled Sample"),
    ("sample_descriptor",       "Descriptor"),
    # Product fields
    ("food_type",               "Food Type"),               # ── NEW
    ("product_category",        "Product Category"),
    ("product_name",            "Product Name"),
    ("brand_name",              "Brand Name"),
    ("manufacturer",            "Manufacturer"),
    ("best_before_date",        "Best Before Date"),
    ("lot_number",              "Lot No."),
    # Specimen fields
    ("species",                 "Species"),
    ("total_stock",             "Total Stock"),
    ("age_stage",               "Age / Stage"),
    ("farm_type",               "Farm Type"),
    ("specimen_description",    "Specimen Description"),
    ("clinical_history",        "Clinical History"),
    # Examination
    ("reason",                  "Reason for Examination"),
    ("surveillance_type",       "Surveillance Type"),
    ("surveillance_level",      "Surveillance Level"),
    ("surveillance_section",    "Surveillance Section"),
    ("purpose",                 "Purpose"),
    ("test_request",            "Tests Requested"),
    ("section_assigned",        "Section Assigned"),
    ("remarks",                 "Remarks"),
    # Referral
    ("send_to_other_lab",       "Sent to Other Lab"),
    ("referral_lab_name",       "Referral Lab"),
    ("referral_tests",          "Referral Tests"),
    # Workflow / timestamps
    ("progress",                "Status"),
    ("received_at",             "Received At"),
    ("work_started_at",         "Work Started"),
    ("work_ended_at",           "Work Ended"),
]

EXPORT_COL_MAP    = {k: v for k, v in EXPORT_COLUMNS}
EXPORT_VALID_KEYS = {k for k, _ in EXPORT_COLUMNS}


def _build_excel(samples, columns):
    """Return a BytesIO .xlsx for the given samples and column list."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Samples"

    hdr_font  = Font(name="Arial", bold=True, color="FFFFFF", size=11)
    hdr_fill  = PatternFill("solid", fgColor="00875A")
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell_font  = Font(name="Arial", size=10)
    cell_align = Alignment(vertical="center")
    alt_fill   = PatternFill("solid", fgColor="EAF7F2")
    thin       = Side(style="thin", color="C8E0D8")
    bdr        = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Header row
    ws.append([EXPORT_COL_MAP.get(c, c) for c in columns])
    for ci in range(1, len(columns) + 1):
        cell = ws.cell(row=1, column=ci)
        cell.font = hdr_font; cell.fill = hdr_fill
        cell.alignment = hdr_align; cell.border = bdr
    ws.row_dimensions[1].height = 28

    # Data rows
    for ri, s in enumerate(samples, start=2):
        row = []
        for col in columns:
            v = getattr(s, col, None)
            if isinstance(v, datetime):
                v = v.strftime("%Y-%m-%d %H:%M") if v else ""
            elif isinstance(v, bool):
                v = "Yes" if v else "No"
            row.append(v if v is not None else "")
        ws.append(row)
        fill = alt_fill if ri % 2 == 0 else None
        for ci in range(1, len(columns) + 1):
            cell = ws.cell(row=ri, column=ci)
            cell.font = cell_font; cell.alignment = cell_align; cell.border = bdr
            if fill: cell.fill = fill

    # Column widths
    for ci, col_key in enumerate(columns, start=1):
        hdr_len  = len(EXPORT_COL_MAP.get(col_key, col_key))
        max_len  = hdr_len
        for ri in range(2, len(samples) + 2):
            v = ws.cell(row=ri, column=ci).value
            if v:
                max_len = max(max_len, min(len(str(v)), 42))
        ws.column_dimensions[get_column_letter(ci)].width = max_len + 4

    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _apply_filters(query, args):
    """Apply URL-arg filters to a SampleReception query."""
    if args.get("progress"):
        query = query.filter(SampleReception.progress == args["progress"])
    if args.get("section"):
        query = query.filter(SampleReception.section_assigned == args["section"])
    if args.get("origin"):
        query = query.filter(SampleReception.origin == args["origin"])
    if args.get("descriptor"):
        query = query.filter(SampleReception.sample_descriptor == args["descriptor"])
    if args.get("country"):
        query = query.filter(SampleReception.country == args["country"])
    if args.get("sample_type"):
        query = query.filter(SampleReception.sample_type == args["sample_type"])
    if args.get("date_from"):
        dt = _parse_date(args["date_from"])
        if dt:
            query = query.filter(SampleReception.date_received >= dt)
    if args.get("date_to"):
        dt = _parse_date(args["date_to"])
        if dt:
            query = query.filter(SampleReception.date_received <= dt)
    return query


# ─────────────────────────────────────────────
# Authentication Routes
# ─────────────────────────────────────────────
@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        data           = request.get_json(silent=True) or request.form
        username       = data.get("username", "").strip()
        password       = data.get("password", "")
        role_requested = data.get("role", "").strip()

        user = User.query.filter_by(username=username, is_active=True).first()

        if not user or not user.check_password(password):
            if request.is_json:
                return jsonify({"error": "Invalid credentials"}), 401
            flash("Invalid username or password.", "danger")
            return render_template("login.html"), 401

        if role_requested and user.role_name != role_requested:
            if request.is_json:
                return jsonify({"error": f"Account is not registered as '{role_requested}'"}), 403
            flash(f"Your account does not have the '{role_requested}' role.", "danger")
            return render_template("login.html"), 403

        user.last_login = datetime.now(timezone.utc)
        db.session.commit()
        login_user(user, remember=bool(data.get("remember")))

        if request.is_json:
            return jsonify({"message": "Login successful", "user": user.to_dict()})

        return redirect(request.args.get("next") or url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# ─────────────────────────────────────────────
# Page Routes
# ─────────────────────────────────────────────
@app.route("/")
def root():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/dashboard")
@staff_or_above
def dashboard():
    samples = SampleReception.query.order_by(SampleReception.id.desc()).all()
    last_lab_id = samples[0].lab_id if samples else '—'
    return render_template('dashboard.html', samples=samples, last_lab_id=last_lab_id)


@app.route("/samples")
@staff_or_above
def samples():
    all_samples = SampleReception.query.order_by(SampleReception.received_at.desc()).all()
    return render_template("samples.html", samples=all_samples)


@app.route("/workflows")
@staff_or_above
def workflows():
    samples = SampleReception.query.order_by(SampleReception.received_at.desc()).all()
    return render_template("workflows.html", samples=samples)


@app.route("/sop")
@staff_or_above
def sop():
    docs = SOPDocument.query.filter_by(is_active=True).order_by(SOPDocument.uploaded_at.desc()).all()
    return render_template("sop.html", sop_docs=docs)


@app.route("/review")
@reviewer_or_above
def review():
    samples = SampleReception.query.order_by(SampleReception.received_at.desc()).all()
    return render_template("review.html", samples=samples)


@app.route("/lab-referral")
@staff_or_above
def lab_referral():
    """Lab Referral page — shows all samples marked send_to_other_lab=True."""
    referrals = (
        SampleReception.query
        .filter(SampleReception.send_to_other_lab == True)  # noqa: E712
        .order_by(SampleReception.received_at.desc())
        .all()
    )
    return render_template("lab_referral.html", referrals=referrals)


@app.route("/rejected-samples")
@staff_or_above
def rejected_samples():
    samples = (
        SampleReception.query
        .filter(SampleReception.progress == "Rejected")
        .order_by(SampleReception.received_at.desc())
        .all()
    )
    return render_template("rejected_samples.html", samples=samples)


@app.route("/files")
@staff_or_above
def file_management():
    """File management page — export & bulk upload."""
    countries    = sorted({r[0] for r in db.session.query(SampleReception.country).all()   if r[0]})
    sample_types = sorted({r[0] for r in db.session.query(SampleReception.sample_type).all() if r[0]})
    filter_options = {"countries": countries, "sample_types": sample_types}
    return render_template("file_management.html", filter_options=filter_options)


@app.route("/report-generator")
@staff_or_above
def report_generator():
    return render_template("report_generator.html")

# ── Admin pages ───────────────────────────────────────────────────────────────
@app.route("/admin/users")
@admin_only
def admin_users():
    return render_template("manage_users.html",
                           users=User.query.order_by(User.username).all(),
                           roles=Role.query.all())


@app.route("/admin/lookup-tables")
@admin_only
def admin_lookup_tables():
    categories = (
        db.session.query(LookupTable.category).distinct().order_by(LookupTable.category).all()
    )
    lookups = {
        cat[0]: LookupTable.query.filter_by(category=cat[0])
                .order_by(LookupTable.sort_order, LookupTable.value).all()
        for cat in categories
    }
    return render_template("update_tables.html", lookups=lookups)


@app.route("/admin/email-config")
@admin_only
def admin_email_config():
    config = EmailConfig.query.first() or EmailConfig()
    return render_template("email_config.html", config=config)


# ─────────────────────────────────────────────
# API — Auth helpers
# ─────────────────────────────────────────────
@app.route("/api/me")
@login_required
def api_me():
    return jsonify(current_user.to_dict())


# ─────────────────────────────────────────────
# API — Lookup Tables
# ─────────────────────────────────────────────
@app.route("/api/lookups")
@staff_or_above
def api_lookups_all():
    rows = LookupTable.query.filter_by(is_active=True).order_by(
        LookupTable.category, LookupTable.sort_order, LookupTable.value
    ).all()
    result = {}
    for row in rows:
        result.setdefault(row.category, []).append(row.value)
    return jsonify(result)


@app.route("/api/lookups/<category>")
@staff_or_above
def api_lookups_category(category):
    rows = (
        LookupTable.query.filter_by(category=category, is_active=True)
        .order_by(LookupTable.sort_order, LookupTable.value).all()
    )
    return jsonify([r.to_dict() for r in rows])


@app.route("/api/lookups/<category>", methods=["POST"])
@admin_only
def api_lookup_add(category):
    data  = request.get_json(force=True)
    value = (data.get("value") or "").strip()
    if not value:
        return jsonify({"error": "value is required"}), 422
    if LookupTable.query.filter_by(category=category, value=value).first():
        return jsonify({"error": "Value already exists"}), 409
    entry = LookupTable(category=category, value=value, sort_order=data.get("sort_order", 0))
    db.session.add(entry)
    db.session.commit()
    return jsonify(entry.to_dict()), 201


@app.route("/api/lookups/<int:pk>", methods=["PUT"])
@admin_only
def api_lookup_update(pk):
    entry = LookupTable.query.get_or_404(pk)
    data  = request.get_json(force=True)
    if "value"      in data: entry.value      = data["value"].strip()
    if "is_active"  in data: entry.is_active  = bool(data["is_active"])
    if "sort_order" in data: entry.sort_order = int(data["sort_order"])
    db.session.commit()
    return jsonify(entry.to_dict())


@app.route("/api/lookups/<int:pk>", methods=["DELETE"])
@admin_only
def api_lookup_delete(pk):
    entry = LookupTable.query.get_or_404(pk)
    db.session.delete(entry)
    db.session.commit()
    return jsonify({"message": "Deleted"})


# ─────────────────────────────────────────────
# API — User Management
# ─────────────────────────────────────────────
@app.route("/api/users", methods=["GET"])
@admin_only
def api_list_users():
    return jsonify([u.to_dict() for u in User.query.order_by(User.username).all()])


@app.route("/api/users", methods=["POST"])
@admin_only
def api_create_user():
    data    = request.get_json(force=True)
    missing = [f for f in ("username", "email", "password", "role") if not data.get(f)]
    if missing:
        return jsonify({"error": f"Missing fields: {', '.join(missing)}"}), 422
    role = Role.query.filter_by(name=data["role"]).first()
    if not role:
        return jsonify({"error": f"Unknown role '{data['role']}'"}), 422
    if User.query.filter_by(username=data["username"]).first():
        return jsonify({"error": "Username already exists"}), 409
    if User.query.filter_by(email=data["email"]).first():
        return jsonify({"error": "Email already exists"}), 409
    user = User(
        username=data["username"], email=data["email"],
        first_name=data.get("first_name", ""), last_name=data.get("last_name", ""),
        role=role, is_active=bool(data.get("is_active", True)),
    )
    user.set_password(data["password"])
    db.session.add(user)
    db.session.commit()
    return jsonify(user.to_dict()), 201


@app.route("/api/users/<int:pk>", methods=["PUT"])
@admin_only
def api_update_user(pk):
    user = User.query.get_or_404(pk)
    data = request.get_json(force=True)
    if "role" in data:
        role = Role.query.filter_by(name=data["role"]).first()
        if not role:
            return jsonify({"error": f"Unknown role '{data['role']}'"}), 422
        user.role = role
    for field in ("first_name", "last_name", "email", "is_active"):
        if field in data:
            setattr(user, field, data[field])
    if "password" in data and data["password"]:
        user.set_password(data["password"])
    db.session.commit()
    return jsonify(user.to_dict())


@app.route("/api/users/<int:pk>", methods=["DELETE"])
@admin_only
def api_delete_user(pk):
    user = User.query.get_or_404(pk)
    if user.username == "admin":
        return jsonify({"error": "Cannot delete the default admin account"}), 403
    db.session.delete(user)
    db.session.commit()
    return jsonify({"message": "User deleted"})


# API — Email Configuration
@app.route("/api/email-config", methods=["PUT"])
@admin_only
def api_save_email_config():
    data   = request.get_json(force=True)
    config = EmailConfig.query.first() or EmailConfig()
    for field in ("smtp_host", "smtp_port", "smtp_user", "use_tls",
                  "from_email", "notification_emails"):
        if field in data:
            setattr(config, field, data[field])
    if "smtp_pass" in data and data["smtp_pass"]:
        config.smtp_pass = data["smtp_pass"]
    if not config.id:
        db.session.add(config)
    db.session.commit()
    return jsonify(config.to_dict())


@app.route("/api/email-config/test", methods=["POST"])
@admin_only
def api_test_email():
    data       = request.get_json(force=True) or {}
    to_address = (data.get("to") or "").strip()
    if not to_address:
        return jsonify({"error": "Please enter a recipient address."}), 422
    result = _send_test_email(to_address)
    if result["ok"]:
        return jsonify({"message": f"Test email sent to {to_address}"})
    return jsonify({"error": result["error"]}), 500


# ─────────────────────────────────────────────
# API — Sample Class (read-only, driven by sample_class.json)
# ─────────────────────────────────────────────
@app.route('/api/sample-class', methods=['GET'])
def get_sample_class():
    """
    Returns sample_class.json data.
    Optional query params: ?origin=Human|Animal|Food|Feed|Plant|Environment
                           ?type=specimen|product
    These filters can be combined. All modifications must be made
    directly in sample_class.json — there is no write endpoint.
    """
    ORIGIN_KEY_MAP = {
        'human':       'human',
        'animal':      'animal',
        'food':        'food',
        'feed':        'feed',
        'plant':       'plant',
        'environment': 'enviro',
    }

    data = list(SAMPLE_CLASS_DATA)  # shallow copy — never mutate the original

    origin = request.args.get('origin', '').strip().lower()
    type_  = request.args.get('type',   '').strip().lower()

    if origin:
        cat_key = ORIGIN_KEY_MAP.get(origin)
        if cat_key:
            data = [
                entry for entry in data
                if entry.get('categories', {}).get(cat_key) is True
            ]

    if type_ in ('specimen', 'product'):
        data = [entry for entry in data if entry.get('type') == type_]

    return jsonify(data)


# ─────────────────────────────────────────────
# API — Sample CRUD
# ─────────────────────────────────────────────
@app.route("/api/samples", methods=["GET"])
@staff_or_above
def api_list_samples():
    samples = SampleReception.query.order_by(SampleReception.received_at.desc()).all()
    return jsonify([s.to_dict(include_audit=False) for s in samples])


@app.route("/api/samples/<int:pk>", methods=["GET"])
@staff_or_above
def api_get_sample(pk):
    return jsonify(SampleReception.query.get_or_404(pk).to_dict())


@app.route("/api/samples", methods=["POST"])
@staff_or_above
def api_create_sample():
    data    = request.get_json(force=True)
    is_draft = bool(data.get("is_draft", False))

    if not is_draft:
        missing = [f for f in ("sender_name", "sample_type", "num_samples") if not data.get(f)]
        if missing:
            return jsonify({"error": f"Missing fields: {', '.join(missing)}"}), 422
        
        contact_errors = [
            _validate_contact(data.get("sender_contact", ""), "Sender Contact"),
            _validate_contact(data.get("owner_contact",  ""), "Owner Contact"),
        ]
        contact_errors = [e for e in contact_errors if e]
        if contact_errors:
            return jsonify({"error": "; ".join(contact_errors)}), 422
    

    # Auto-fill required DB fields that are not nullable
    if not data.get("sender_name"):
        data["sender_name"] = "Draft"
    if not data.get("sample_type"):
        data["sample_type"] = "Draft"
    if not data.get("num_samples"):
        data["num_samples"] = 1
        

    sample = SampleReception(
        sn=generate_sn(),
        lab_id=generate_lab_id(),
        sample_id=data.get("sample_id") or None,
        origin=data.get("origin"),
        date_received=_parse_date(data.get("date_received")),
        time_received=data.get("time_received"),                   # ── NEW
        received_by_id=current_user.id,
        received_by_initials=current_user.initials,
        received_by_name=current_user.full_name,
        sender_name=data["sender_name"],
        sender_contact=data.get("sender_contact"),
        email=data.get("email"),
        owner_name=data.get("owner_name"),
        owner_contact=data.get("owner_contact"),
        owner_email=data.get("owner_email"),
        country=data.get("country"),
        region=data.get("region"),
        mmda=data.get("mmda"),
        town=data.get("town"),
        place_of_collection=data.get("place_of_collection"),
        gps_address=data.get("gps_address"),
        latitude=data.get("latitude"),
        longitude=data.get("longitude"),
        sample_type=data["sample_type"],
        num_samples=int(data["num_samples"]),
        sample_temperature=data.get("sample_temperature"),
        sample_quality=data.get("sample_quality"),                 # ── NEW
        date_collected=_parse_date(data.get("date_collected")),
        time_collected=data.get("time_collected"),
        sampling_plan=data.get("sampling_plan"),
        pooled_sample=data.get("pooled_sample"),
        sample_descriptor=data.get("sample_descriptor"),
        food_type=data.get("food_type"),                           # ── NEW
        # Product fields
        product_category=data.get("product_category"),
        product_name=data.get("product_name"),
        brand_name=data.get("brand_name"),
        product_description=data.get("product_description"),
        manufacturer=data.get("manufacturer"),
        best_before_date=_parse_date(data.get("best_before_date")),
        lot_number=data.get("lot_number"),
        # Specimen fields
        species=data.get("species"),
        total_stock=data.get("total_stock"),
        age_stage=data.get("age_stage"),
        farm_type=data.get("farm_type"),
        specimen_description=data.get("specimen_description"),
        clinical_history=data.get("clinical_history"),
        # Examination
        reason=data.get("reason"),
        surveillance_type=data.get("surveillance_type"),
        surveillance_level=data.get("surveillance_level"),
        surveillance_section=data.get("surveillance_section"),
        purpose=data.get("purpose"),
        test_request=data.get("test_request"),
        section_assigned=data.get("section_assigned"),
        remarks=data.get("remarks"),
        # Lab referral
        send_to_other_lab=bool(data.get("send_to_other_lab", False)),
        referral_lab_name=data.get("referral_lab_name"),
        referral_tests=data.get("referral_tests"),
        referral_description=data.get("referral_description"),
        referral_handling=data.get("referral_handling"),
        referral_requester_name=data.get("referral_requester_name"),
        referral_date_of_request=_parse_date(data.get("referral_date_of_request")),
        referral_time_of_request=data.get("referral_time_of_request"),
        referral_lab_address=data.get("referral_lab_address"),
        referral_contact_person=data.get("referral_contact_person"),
        referral_received_by=data.get("referral_received_by"),
        referral_tat=data.get("referral_tat"),
        # Technical review
        referral_results_received_date=_parse_date(data.get("referral_results_received_date")),
        referral_technical_review=data.get("referral_technical_review"),
        referral_reviewed_by=data.get("referral_reviewed_by"),
        referral_review_date=_parse_date(data.get("referral_review_date")),
        referral_review_comments=data.get("referral_review_comments"),
        # Workflow
        progress=data.get("progress", "Pending"),
        is_draft=bool(data.get("is_draft", False)),
    )
    db.session.add(sample)
    db.session.flush()
    log_audit(sample, "Created", "record",
              f"Sample {sample.sn} received by {current_user.full_name} ({current_user.initials})")
    db.session.commit()
    send_sample_notification(sample, app=app)
    return jsonify(sample.to_dict()), 201


@app.route("/api/samples/<int:pk>", methods=["PUT"])
@staff_or_above
def api_update_sample(pk):
    sample = SampleReception.query.get_or_404(pk)
    data   = request.get_json(force=True)

    contact_errors = [
        _validate_contact(data.get("sender_contact", ""), "Sender Contact"),
        _validate_contact(data.get("owner_contact",  ""), "Owner Contact"),
    ]
    contact_errors = [e for e in contact_errors if e]
    if contact_errors:
        return jsonify({"error": "; ".join(contact_errors)}), 422

    simple_fields = [
        "origin", "sender_name", "sender_contact", "email",
        "owner_name", "owner_contact", "owner_email",
        "country", "region", "mmda", "town",
        "place_of_collection", "gps_address", "latitude", "longitude",
        "sample_type", "num_samples", "sample_temperature",
        "time_received",                                            # ── NEW
        "sample_quality",                                           # ── NEW
        "time_collected",
        "sampling_plan", "pooled_sample", "sample_descriptor",
        "food_type",                                                # ── NEW
        "product_category", "product_name", "brand_name",
        "product_description", "manufacturer", "lot_number",
        "species", "total_stock", "age_stage", "farm_type",
        "specimen_description", "clinical_history",
        "reason", "surveillance_type", "surveillance_level",
        "surveillance_section", "purpose", "test_request",
        "section_assigned",
        "remarks",
        "progress", "is_draft",
        "send_to_other_lab",
        "referral_lab_name", "referral_tests", "referral_description",
        "referral_handling", "referral_requester_name",
        "referral_time_of_request", "referral_lab_address",
        "referral_contact_person", "referral_received_by", "referral_tat",
        "referral_technical_review", "referral_reviewed_by",
        "referral_review_comments",
    ]

    date_fields = [
        "date_received", "best_before_date",
        "date_collected",
        "referral_date_of_request", "referral_results_received_date",
        "referral_review_date",
        "work_started_at",
        "work_ended_at",
    ]

    for field in simple_fields:
        if field in data:
            old_val = getattr(sample, field, None)
            new_val = data[field]
            if str(old_val) != str(new_val):
                setattr(sample, field, new_val)
                log_audit(sample, "Modified", field, f"{old_val} → {new_val}")

    for field in date_fields:
        if field in data:
            old_val = getattr(sample, field, None)
            new_val = _parse_date(data[field])
            if old_val != new_val:
                setattr(sample, field, new_val)
                log_audit(sample, "Modified", field,
                          f"{old_val.isoformat() if old_val else None} → "
                          f"{new_val.isoformat() if new_val else None}")

    db.session.commit()
    return jsonify(sample.to_dict())


@app.route("/api/samples/<int:pk>", methods=["DELETE"])
@staff_or_above
def api_delete_sample(pk):
    sample = SampleReception.query.get_or_404(pk)
    db.session.delete(sample)
    db.session.commit()
    return jsonify({"message": "Deleted successfully"})


# ─────────────────────────────────────────────
# API — Review
# ─────────────────────────────────────────────
@app.route("/api/samples/<int:pk>/review", methods=["POST"])
@reviewer_or_above
def api_review_sample(pk):
    sample = SampleReception.query.get_or_404(pk)
    data   = request.get_json(force=True)
    sample.reviewer_id      = current_user.id
    sample.reviewer_comment = data.get("reviewer_comment", sample.reviewer_comment)
    sample.is_reviewed      = bool(data.get("is_reviewed", False))
    if sample.is_reviewed:
        sample.reviewed_at = datetime.now(timezone.utc)
        log_audit(sample, "Reviewed", "is_reviewed",
                  f"Reviewed by {current_user.full_name}. Comment: {sample.reviewer_comment or '—'}")
    else:
        sample.reviewed_at = None
        log_audit(sample, "Review Removed", "is_reviewed",
                  f"Review mark removed by {current_user.full_name}")
    db.session.commit()
    return jsonify(sample.to_dict())


# ─────────────────────────────────────────────
# API — ID preview
# ─────────────────────────────────────────────
@app.route("/api/next-ids", methods=["GET"])
@staff_or_above
def api_next_ids():
    return jsonify({"sn": generate_sn(), "lab_id": generate_lab_id()})


# ─────────────────────────────────────────────
# API — Quick Export
# ─────────────────────────────────────────────
@app.route("/api/export/samples")
@staff_or_above
def export_samples():
    preset  = request.args.get("preset", "all")
    query   = SampleReception.query.order_by(SampleReception.received_at.desc())
    if preset and preset.lower() != "all":
        query = query.filter(SampleReception.progress == preset)
    samples = query.all()
    columns = [k for k, _ in EXPORT_COLUMNS]
    buf     = _build_excel(samples, columns)
    ts      = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname   = f"samples_{preset.lower().replace(' ', '_')}_{ts}.xlsx"
    return send_file(buf,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name=fname)


# ─────────────────────────────────────────────
# API — Advanced Export
# ─────────────────────────────────────────────
@app.route("/api/export/samples/advanced")
@staff_or_above
def export_samples_advanced():
    requested = request.args.getlist("cols")
    columns   = [c for c in requested if c in EXPORT_VALID_KEYS] or [k for k, _ in EXPORT_COLUMNS]
    query     = SampleReception.query.order_by(SampleReception.received_at.desc())
    query     = _apply_filters(query, request.args)
    samples   = query.all()
    buf       = _build_excel(samples, columns)
    ts        = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname     = f"samples_export_{ts}.xlsx"
    return send_file(buf,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name=fname)


# API — Dynamic Export (POST)
@app.route("/api/export-samples", methods=["POST"])
@staff_or_above
def api_export_samples_dynamic():
    data         = request.get_json(force=True) or {}
    columns      = data.get("columns") or []
    value_filters = data.get("value_filters") or {}
    fmt          = (data.get("format") or "excel").lower()

    valid = EXPORT_VALID_KEYS | {"email", "reviewer_comment", "created_at", "updated_at"}
    columns = [c for c in columns if c in valid] or [k for k, _ in EXPORT_COLUMNS]

    query = SampleReception.query
    for col_key, allowed_vals in value_filters.items():
        if not allowed_vals or not hasattr(SampleReception, col_key):
            continue
        col_attr = getattr(SampleReception, col_key)
        real_vals = [v for v in allowed_vals if v != '__null__']
        include_null = '__null__' in allowed_vals
        if include_null and real_vals:
            from sqlalchemy import or_
            query = query.filter(or_(col_attr.in_(real_vals), col_attr == None))
        elif include_null:
            query = query.filter(col_attr == None)
        elif real_vals:
            query = query.filter(col_attr.in_(real_vals))

    samples = query.order_by(SampleReception.received_at.desc()).all()

    rows = []
    for s in samples:
        row = {}
        for col in columns:
            v = getattr(s, col, None)
            if isinstance(v, datetime):
                v = v.strftime("%Y-%m-%d %H:%M")
            elif isinstance(v, bool):
                v = "Yes" if v else "No"
            row[EXPORT_COL_MAP.get(col, col)] = v if v is not None else ""
        rows.append(row)

    import pandas as pd
    df  = pd.DataFrame(rows) if rows else pd.DataFrame(columns=[EXPORT_COL_MAP.get(c, c) for c in columns])
    ts  = datetime.now().strftime("%Y%m%d_%H%M%S")
    buf = io.BytesIO()

    if fmt == "csv":
        df.to_csv(buf, index=False, encoding="utf-8-sig")
        buf.seek(0)
        return send_file(buf, mimetype="text/csv", as_attachment=True,
                         download_name=f"samples_export_{ts}.csv")

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Samples")
        ws = writer.sheets["Samples"]
        hdr_font  = Font(name="Arial", bold=True, color="FFFFFF", size=11)
        hdr_fill  = PatternFill("solid", fgColor="00875A")
        hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
        thin      = Side(style="thin", color="C8E0D8")
        bdr       = Border(left=thin, right=thin, top=thin, bottom=thin)
        alt_fill  = PatternFill("solid", fgColor="EAF7F2")
        for cell in ws[1]:
            cell.font = hdr_font; cell.fill = hdr_fill
            cell.alignment = hdr_align; cell.border = bdr
        ws.row_dimensions[1].height = 28
        for ri in range(2, len(rows) + 2):
            for cell in ws[ri]:
                cell.font = Font(name="Arial", size=10)
                cell.alignment = Alignment(vertical="center"); cell.border = bdr
                if ri % 2 == 0: cell.fill = alt_fill
        for ci, col in enumerate(df.columns, start=1):
            data_lengths = [len(str(ws.cell(r, ci).value or "")) for r in range(2, min(len(rows) + 2, 52))]
            max_len = max(len(str(col)), *data_lengths) if data_lengths else len(str(col))
            ws.column_dimensions[get_column_letter(ci)].width = min(max_len + 4, 46)
        ws.freeze_panes = "A2"

    buf.seek(0)
    return send_file(buf,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name=f"samples_export_{ts}.xlsx")


# API — Export Referrals
@app.route("/api/export/referrals")
@staff_or_above
def export_referrals():
    samples = (
        SampleReception.query
        .filter(SampleReception.send_to_other_lab == True)  # noqa: E712
        .order_by(SampleReception.received_at.desc())
        .all()
    )

    columns = [
        "sn", "lab_id", "sample_id", "origin", "date_received",
        "sender_name", "sender_contact", "sample_type", "num_samples", "progress",
        "referral_lab_name", "referral_tests", "referral_description",
        "referral_handling", "referral_requester_name", "referral_date_of_request",
        "referral_time_of_request", "referral_lab_address", "referral_contact_person",
        "referral_received_by", "referral_tat",
        "referral_results_received_date", "referral_technical_review",
        "referral_reviewed_by", "referral_review_date", "referral_review_comments",
        "received_at",
    ]

    referral_col_map = {
        "referral_lab_name":              "Referral Lab",
        "referral_tests":                 "Referral Tests",
        "referral_description":           "Description / Matrix",
        "referral_handling":              "Handling Instructions",
        "referral_requester_name":        "Requester Name",
        "referral_date_of_request":       "Date of Request",
        "referral_time_of_request":       "Time of Request",
        "referral_lab_address":           "Lab Address",
        "referral_contact_person":        "Contact Person",
        "referral_received_by":           "Received By (Lab)",
        "referral_tat":                   "Turnaround Time",
        "referral_results_received_date": "Results Received Date",
        "referral_technical_review":      "Technical Review",
        "referral_reviewed_by":           "Reviewed By",
        "referral_review_date":           "Review Date",
        "referral_review_comments":       "Review Comments",
    }

    original_map = EXPORT_COL_MAP.copy()
    EXPORT_COL_MAP.update(referral_col_map)
    try:
        buf = _build_excel(samples, columns)
    finally:
        EXPORT_COL_MAP.clear()
        EXPORT_COL_MAP.update(original_map)

    ts    = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"lab_referrals_{ts}.xlsx"
    return send_file(buf,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name=fname)


# API — Download blank upload template
@app.route("/api/export/samples/template")
@staff_or_above
def export_samples_template():
    template_cols = [
        "SampleID", "SenderName", "SampleType", "NumSamples",
        "Origin", "DateReceived", "TimeReceived", "SenderContact",  # ── TimeReceived added
        "OwnerName", "OwnerContact", "OwnerEmail",
        "Country", "Region", "MMDA", "Town",
        "PlaceOfCollection", "GPSAddress", "Latitude", "Longitude",
        "SampleTemperature", "SampleQuality", "DateCollected", "TimeCollected",  # ── SampleQuality added
        "SamplingPlan", "PooledSample",
        "SampleDescriptor", "FoodType",                              # ── FoodType added
        "ProductCategory", "ProductName", "BrandName", "Manufacturer",
        "BestBeforeDate", "LotNumber",
        "Species", "TotalStock", "AgeStage", "FarmType",
        "SpecimenDescription", "ClinicalHistory",
        "Reason", "SurveillanceType", "SurveillanceLevel", "SurveillanceSection",
        "Purpose", "TestRequest", "SectionAssigned", "Remarks",
    ]

    wb = Workbook()
    ws = wb.active
    ws.title = "Samples Upload"

    hdr_font  = Font(name="Arial", bold=True, color="FFFFFF", size=11)
    hdr_fill  = PatternFill("solid", fgColor="00875A")
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin      = Side(style="thin", color="C8E0D8")
    bdr       = Border(left=thin, right=thin, top=thin, bottom=thin)

    for ci, col_name in enumerate(template_cols, start=1):
        cell           = ws.cell(row=1, column=ci, value=col_name)
        cell.font      = hdr_font
        cell.fill      = hdr_fill
        cell.alignment = hdr_align
        cell.border    = bdr
        ws.column_dimensions[get_column_letter(ci)].width = max(len(col_name) + 4, 16)

    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"

    example = [
        "NFSL-EXAMPLE-001", "Dr. Example Sender", "Blood", "3",
        "Animal", "2026-03-01", "08:30", "+233200000000",
        "Owner Name", "+233244000000", "owner@example.com",
        "Ghana", "Greater Accra", "Accra Metropolitan", "Madina",
        "Farm", "GA-123-4567", "5.6037", "-0.1870",
        "4.0", "Good", "2026-03-01", "08:30",
        "Yes", "No",
        "Specimen", "",
        "", "Cattle (Cow)", "", "", "200", "Adult", "Intensive",
        "Sample from dairy herd", "No prior treatment",
        "Routine Testing", "Active", "Healthy terrestrial animals", "Farm Level",
        "Surveillance", "Pathogen Identification; AST", "Pathogen Identification; AST",
        "Collected in the morning",
    ]
    ex_font = Font(name="Arial", size=10, italic=True, color="6A9080")
    for ci, val in enumerate(example, start=1):
        cell        = ws.cell(row=2, column=ci, value=val)
        cell.font   = ex_font
        cell.border = bdr

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True,
                     download_name="samples_bulk_upload_template.xlsx")


# API — Bulk Upload
@app.route("/api/samples/bulk-upload", methods=["POST"])
@staff_or_above
def api_bulk_upload():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 422

    f = request.files["file"]
    fname = (f.filename or "").lower()
    if not (fname.endswith(".xlsx") or fname.endswith(".xls")):
        return jsonify({"error": "Only .xlsx / .xls files are accepted"}), 422

    try:
        wb = load_workbook(filename=io.BytesIO(f.read()), data_only=True)
    except Exception as e:
        return jsonify({"error": f"Could not read Excel file: {e}"}), 422

    ws      = wb.active
    headers = [str(ws.cell(row=1, column=c).value or "").strip()
               for c in range(1, ws.max_column + 1)]
    if not any(headers):
        return jsonify({"error": "Spreadsheet appears to be empty"}), 422

    def _col(row_vals, col_name):
        try:
            idx = headers.index(col_name)
            v   = row_vals[idx]
            return str(v).strip() if v is not None else ""
        except (ValueError, IndexError):
            return ""

    def _int(v):
        try:   return int(float(v)) if v else None
        except: return None

    def _float(v):
        try:   return float(v) if v else None
        except: return None

    inserted = skipped = failed = 0
    errors   = []

    for row_num in range(2, ws.max_row + 1):
        row_vals = [ws.cell(row=row_num, column=c).value
                    for c in range(1, ws.max_column + 1)]

        if all(v is None or str(v).strip() == "" for v in row_vals):
            continue

        sample_id   = _col(row_vals, "SampleID")
        sender_name = _col(row_vals, "SenderName")
        sample_type = _col(row_vals, "SampleType")

        missing_req = [
            lbl for lbl, val in
            [("SenderName", sender_name), ("SampleType", sample_type)]
            if not val
        ]
        if missing_req:
            failed += 1
            errors.append({"row": row_num,
                           "message": f"Missing required field(s): {', '.join(missing_req)}"})
            continue


        try:
            sample = SampleReception(
                sn=generate_sn(), lab_id=generate_lab_id(),
                sample_id=sample_id,
                origin=_col(row_vals, "Origin") or None,
                date_received=_parse_date(_col(row_vals, "DateReceived")),
                time_received=_col(row_vals, "TimeReceived") or None,          # ── NEW
                received_by_id=current_user.id,
                received_by_initials=current_user.initials,
                sender_name=sender_name,
                sender_contact=_col(row_vals, "SenderContact") or None,
                owner_name=_col(row_vals, "OwnerName") or None,
                owner_contact=_col(row_vals, "OwnerContact") or None,
                owner_email=_col(row_vals, "OwnerEmail") or None,
                country=_col(row_vals, "Country") or None,
                region=_col(row_vals, "Region") or None,
                mmda=_col(row_vals, "MMDA") or None,
                town=_col(row_vals, "Town") or None,
                place_of_collection=_col(row_vals, "PlaceOfCollection") or None,
                gps_address=_col(row_vals, "GPSAddress") or None,
                latitude=_float(_col(row_vals, "Latitude")),
                longitude=_float(_col(row_vals, "Longitude")),
                sample_type=sample_type,
                num_samples=_int(_col(row_vals, "NumSamples")) or 1,
                sample_temperature=_float(_col(row_vals, "SampleTemperature")),
                sample_quality=_col(row_vals, "SampleQuality") or None,        # ── NEW
                date_collected=_parse_date(_col(row_vals, "DateCollected")),
                time_collected=_col(row_vals, "TimeCollected") or None,
                sampling_plan=_col(row_vals, "SamplingPlan") or None,
                pooled_sample=_col(row_vals, "PooledSample") or None,
                sample_descriptor=_col(row_vals, "SampleDescriptor") or None,
                food_type=_col(row_vals, "FoodType") or None,                  # ── NEW
                product_category=_col(row_vals, "ProductCategory") or None,
                product_name=_col(row_vals, "ProductName") or None,
                brand_name=_col(row_vals, "BrandName") or None,
                manufacturer=_col(row_vals, "Manufacturer") or None,
                best_before_date=_parse_date(_col(row_vals, "BestBeforeDate")),
                lot_number=_col(row_vals, "LotNumber") or None,
                species=_col(row_vals, "Species") or None,
                total_stock=_int(_col(row_vals, "TotalStock")),
                age_stage=_col(row_vals, "AgeStage") or None,
                farm_type=_col(row_vals, "FarmType") or None,
                specimen_description=_col(row_vals, "SpecimenDescription") or None,
                clinical_history=_col(row_vals, "ClinicalHistory") or None,
                reason=_col(row_vals, "Reason") or None,
                surveillance_type=_col(row_vals, "SurveillanceType") or None,
                surveillance_level=_col(row_vals, "SurveillanceLevel") or None,
                surveillance_section=_col(row_vals, "SurveillanceSection") or None,
                purpose=_col(row_vals, "Purpose") or None,
                test_request=_col(row_vals, "TestRequest") or None,
                section_assigned=_col(row_vals, "SectionAssigned") or None,
                remarks=_col(row_vals, "Remarks") or None,
                progress="Pending",
                is_draft=False,
            )
            db.session.add(sample)
            db.session.flush()
            log_audit(sample, "Bulk Upload", "record",
                      f"Inserted via bulk upload by {current_user.full_name}")
            inserted += 1

        except Exception as e:
            db.session.rollback()
            failed += 1
            errors.append({"row": row_num, "message": str(e)})
            continue

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": f"Database commit failed: {e}"}), 500

    return jsonify({"inserted": inserted, "skipped": skipped, "failed": failed, "errors": errors})


# ─────────────────────────────────────────────
# API — SOP Documents
# ─────────────────────────────────────────────

@app.route("/sop/files/<path:filename>")
@staff_or_above
def serve_sop_file(filename):
    """Serve an uploaded SOP file."""
    return send_file(os.path.join(SOP_UPLOAD_FOLDER, filename))


@app.route("/api/sop/upload", methods=["POST"])
@admin_only
def api_sop_upload():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 422

    file = request.files["file"]
    name = request.form.get("name", "").strip()

    if not file.filename:
        return jsonify({"error": "No file selected"}), 422
    if not _allowed_sop(file.filename):
        return jsonify({"error": "Only PDF, DOC, DOCX files are accepted"}), 422
    if not name:
        name = file.filename

    # Ensure storage directory exists
    os.makedirs(SOP_UPLOAD_FOLDER, exist_ok=True)

    ext             = file.filename.rsplit(".", 1)[1].lower()
    unique_filename = f"sop_{uuid.uuid4().hex}.{ext}"
    filepath        = os.path.join(SOP_UPLOAD_FOLDER, unique_filename)
    file.save(filepath)
    file_size = os.path.getsize(filepath)

    doc = SOPDocument(
        name=name,
        filename=unique_filename,
        original_filename=secure_filename(file.filename),
        file_size=file_size,
        uploaded_by_id=current_user.id,
    )
    db.session.add(doc)
    db.session.commit()
    return jsonify(doc.to_dict()), 201


@app.route("/api/sop/<int:pk>", methods=["DELETE"])
@admin_only
def api_sop_delete(pk):
    doc = SOPDocument.query.get_or_404(pk)

    # Remove file from disk
    filepath = os.path.join(SOP_UPLOAD_FOLDER, doc.filename)
    if os.path.exists(filepath):
        os.remove(filepath)

    db.session.delete(doc)
    db.session.commit()
    return jsonify({"message": "Deleted successfully"})


@app.route('/print')
@staff_or_above
def print_page():
    samples = SampleReception.query.order_by(SampleReception.id.asc()).all()
    return render_template('print.html', samples=samples)


@app.route('/api/samples/range')
@staff_or_above
def samples_range():
    from_id = request.args.get('from_id', type=int)
    to_id   = request.args.get('to_id',   type=int)
    if not from_id or not to_id:
        return jsonify({'error': 'from_id and to_id are required'}), 400
    samples = SampleReception.query.filter(
        SampleReception.id >= from_id,
        SampleReception.id <= to_id
    ).order_by(SampleReception.id.asc()).all()
    return jsonify([s.to_dict() for s in samples])


@app.route("/api/export/samples/blank-form")
@staff_or_above
def export_blank_sample_form():
    """Download a blank printable sample receiving form as a PDF-ready HTML file."""
    from flask import Response

    html = """<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>Blank Sample Receiving Form</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: 'Inter', Arial, sans-serif; font-size: 10px; color: #111; padding: 12px 16px 30px; }
  .header-img { width: 100%; max-height: 90px; object-fit: contain; display: block; margin-bottom: 14px; }
  h1 { text-align: center; font-size: 13px; font-weight: 700; text-transform: uppercase;
       letter-spacing: .1em; border-top: 2px solid #000; border-bottom: 2px solid #000;
       padding: 8px 0; margin-bottom: 16px; }
  .columns { display: grid; grid-template-columns: 1fr 1fr; gap: 0 18px; }
  .section { margin-bottom: 10px; break-inside: avoid; }
  .section-title { font-size: 9px; font-weight: 700; text-transform: uppercase;
                   letter-spacing: .08em; background: #eef4fc; padding: 4px 8px;
                   border-left: 3px solid #000; margin-bottom: 0; }
  table { width: 100%; border-collapse: collapse; border: 1px solid #ddd; border-top: none; }
  tr { border-bottom: 1px solid #eee; }
  tr:last-child { border-bottom: none; }
  tr:nth-child(even) { background: #fafbfc; }
  td { padding: 5px 7px; vertical-align: top; line-height: 1.5; }
  td.lbl { width: 42%; color: #444; font-weight: 600; font-size: 9.5px; white-space: nowrap; }
  td.val { color: #111; font-size: 10px; border-bottom: 1px dotted #bbb; min-width: 80px; }
  .footer { margin-top: 16px; padding-top: 8px; border-top: 2px solid #000;
            font-size: 9px; color: #000; line-height: 1.8; text-align: center; }
  .note { text-align: center; font-size: 9px; color: #888; margin-bottom: 12px; font-style: italic; }
  @media print { body { padding: 6px 10px; } @page { margin: 6mm; size: A4 portrait; } }
</style>
</head>
<body>
<img class="header-img" src="/static/images/header.png" alt="Letterhead">
<h1>Sample Receiving Form</h1>
<p class="note">Complete all fields in ink. Use block letters. Submit with sample(s).</p>

<div class="columns">
<div class="col">

  <div class="section">
    <div class="section-title">Identification</div>
    <table>
      <tr><td class="lbl">Serial No.</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Lab ID</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Sample ID</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Origin</td><td class="val">&#9633; Human &nbsp; &#9633; Animal &nbsp; &#9633; Food &nbsp; &#9633; Feed &nbsp; &#9633; Plant &nbsp; &#9633; Environment</td></tr>
      <tr><td class="lbl">Date Received</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Time Received</td><td class="val">&nbsp;</td></tr>
    </table>
  </div>

  <div class="section">
    <div class="section-title">Client Information</div>
    <table>
      <tr><td class="lbl">Sender Name</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Sender Contact</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Owner Name</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Owner Contact</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Contact Email</td><td class="val">&nbsp;</td></tr>
    </table>
  </div>

  <div class="section">
    <div class="section-title">Location Information</div>
    <table>
      <tr><td class="lbl">Country</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Region</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">MMDA</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Town</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Place of Collection</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">GPS Address</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Latitude</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Longitude</td><td class="val">&nbsp;</td></tr>
    </table>
  </div>

  <div class="section">
    <div class="section-title">Laboratory Tests Requested</div>
    <table>
      <tr><td class="lbl">Test(s) Requested</td><td class="val" style="line-height:2;">
        &#9633; AST &nbsp; &#9633; Microbial Load &nbsp; &#9633; Mycotoxins (Aflatoxins)<br>
        &#9633; Pathogen Identification &nbsp; &#9633; Residue &nbsp; &#9633; Serotyping<br>
        &#9633; Most Probable Number
      </td></tr>
      <tr><td class="lbl">Specify (if needed)</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Section Assigned</td><td class="val">&nbsp;</td></tr>
    </table>
  </div>

</div>
<div class="col">

  <div class="section">
    <div class="section-title">Sample Details</div>
    <table>
      <tr><td class="lbl">Sample Type</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">No. of Samples</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Descriptor</td><td class="val">&#9633; Product &nbsp;&nbsp; &#9633; Specimen</td></tr>
      <tr><td class="lbl">Temperature (°C)</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Sample Quality</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Date Collected</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Time Collected</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Sampling Plan</td><td class="val">&#9633; Yes &nbsp;&nbsp; &#9633; No</td></tr>
      <tr><td class="lbl">Pooled Sample</td><td class="val">&#9633; Yes &nbsp;&nbsp; &#9633; No</td></tr>
    </table>
  </div>

  <div class="section">
    <div class="section-title">Product Details (if Product)</div>
    <table>
      <tr><td class="lbl">Food Type</td><td class="val">&#9633; Uncooked &nbsp; &#9633; Cooked &nbsp; &#9633; Processed</td></tr>
      <tr><td class="lbl">Product Category</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Product Name</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Brand Name</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Description</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Manufacturer</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Best Before / Batch Date</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Code / Lot No.</td><td class="val">&nbsp;</td></tr>
    </table>
  </div>

  <div class="section">
    <div class="section-title">Specimen Details (if Specimen)</div>
    <table>
      <tr><td class="lbl">Animal Species</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Total Stock</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Age / Stage</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Farm Type</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Description of Specimen</td><td class="val">&nbsp;<br>&nbsp;</td></tr>
      <tr><td class="lbl">Clinical History</td><td class="val">&nbsp;<br>&nbsp;</td></tr>
    </table>
  </div>

  <div class="section">
    <div class="section-title">Reason for Examination</div>
    <table>
      <tr><td class="lbl">Reason(s)</td><td class="val" style="line-height:2;">
        &#9633; Routine Testing &nbsp; &#9633; Disease Outbreak &nbsp; &#9633; Import/Export<br>
        &#9633; Lab Referral &nbsp; &#9633; Research &nbsp; &#9633; Clinical Diagnosis<br>
        &#9633; Monitoring &nbsp; &#9633; Project &nbsp; &#9633; Proficiency Testing &nbsp; &#9633; Others
      </td></tr>
      <tr><td class="lbl">Surveillance Type</td><td class="val">&#9633; Active &nbsp; &#9633; Passive &nbsp; &#9633; Event-based &nbsp; &#9633; Lab Referral</td></tr>
      <tr><td class="lbl">Surveillance Level</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Surveillance Section</td><td class="val">&nbsp;</td></tr>
      <tr><td class="lbl">Purpose</td><td class="val">&nbsp;<br>&nbsp;</td></tr>
    </table>
  </div>

</div>
</div>

<div class="section" style="margin-top:12px;">
  <div class="section-title">Additional Information</div>
  <table>
    <tr><td class="lbl" style="width:21%;">Remarks</td><td class="val">&nbsp;<br>&nbsp;</td></tr>
    <tr><td class="lbl">Received By</td><td class="val">&nbsp;</td></tr>
    <tr><td class="lbl">Signature</td><td class="val">&nbsp;</td></tr>
    <tr><td class="lbl">Date &amp; Time Recorded</td><td class="val">&nbsp;</td></tr>
  </table>
</div>

<div class="footer">
  <div><strong>Address:</strong> Veterinary Services Directorate, Post Office, P. O. Box M 161, Ministries - Accra, Ghana</div>
  <div><strong>Ghana Post Address:</strong> GL-005-6899</div>
  <div><strong>Email:</strong> nationalfoodsafetylab@gmail.com; qa.nfsamrlab@gmail.com</div>
  <div><strong>Contact:</strong> +233-55-333-9667; +233-27-983-7715</div>
</div>

<script>window.onload = () => { window.print(); }<\/script>
</body></html>"""

    return Response(
        html,
        mimetype="text/html",
        headers={"Content-Disposition": "inline; filename=blank_sample_form.html"}
    )


# ─────────────────────────────────────────────
# Error Handlers
# ─────────────────────────────────────────────
@app.errorhandler(403)
def forbidden(e):
    if request.accept_mimetypes.accept_json:
        return jsonify({"error": "Forbidden — insufficient permissions"}), 403
    return render_template("errors/403.html"), 403


@app.errorhandler(404)
def not_found(e):
    if request.accept_mimetypes.accept_json:
        return jsonify({"error": "Not found"}), 404
    return render_template("errors/404.html"), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5002))
    app.run(debug=True, host='0.0.0.0', port=port, use_reloader=False)