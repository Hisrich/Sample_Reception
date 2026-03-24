"""
models.py — Database models for the Sample Reception LIMS
"""

from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# Lookup / Configurable Tables  (Admin can manage these via UI)
# ─────────────────────────────────────────────────────────────────────────────

class LookupTable(db.Model):
    """Generic key-value lookup store so Admins can add options to dropdowns."""
    __tablename__ = "lookup_table"

    id       = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(80),  nullable=False, index=True)  # e.g. "sample_type"
    value    = db.Column(db.String(200), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    sort_order = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        db.UniqueConstraint("category", "value", name="uq_lookup_category_value"),
    )

    def to_dict(self):
        return {
            "id":        self.id,
            "category":  self.category,
            "value":     self.value,
            "is_active": self.is_active,
            "sort_order": self.sort_order,
        }

    def __repr__(self):
        return f"<Lookup {self.category}: {self.value}>"


# ─────────────────────────────────────────────────────────────────────────────
# Users & Roles
# ─────────────────────────────────────────────────────────────────────────────

class Role(db.Model):
    """Roles: staff | reviewer | admin"""
    __tablename__ = "role"

    id   = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)   # staff / reviewer / admin

    users = db.relationship("User", backref="role", lazy="dynamic")

    def __repr__(self):
        return f"<Role {self.name}>"


class User(UserMixin, db.Model):
    __tablename__ = "user"

    id           = db.Column(db.Integer, primary_key=True)
    username     = db.Column(db.String(80),  unique=True, nullable=False)
    email        = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    first_name   = db.Column(db.String(80))
    last_name    = db.Column(db.String(80))
    role_id      = db.Column(db.Integer, db.ForeignKey("role.id"), nullable=False)
    is_active    = db.Column(db.Boolean, default=True)
    created_at   = db.Column(db.DateTime(timezone=True), default=utcnow)
    last_login   = db.Column(db.DateTime(timezone=True))

    # Samples this user received
    samples_received = db.relationship(
        "SampleReception",
        foreign_keys="SampleReception.received_by_id",
        backref="received_by",
        lazy="dynamic",
    )

    # Samples this user reviewed
    samples_reviewed = db.relationship(
        "SampleReception",
        foreign_keys="SampleReception.reviewer_id",
        backref="reviewer",
        lazy="dynamic",
    )

    # ── password helpers ──────────────────────────────────────────────────────
    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    # ── computed helpers ──────────────────────────────────────────────────────
    @property
    def initials(self) -> str:
        parts = []
        if self.first_name:
            parts.append(self.first_name[0].upper())
        if self.last_name:
            parts.append(self.last_name[0].upper())
        return "".join(parts) or self.username[:2].upper()

    @property
    def full_name(self) -> str:
        parts = [self.first_name, self.last_name]
        return " ".join(p for p in parts if p) or self.username

    @property
    def role_name(self) -> str:
        return self.role.name if self.role else ""

    def to_dict(self):
        return {
            "id":         self.id,
            "username":   self.username,
            "email":      self.email,
            "first_name": self.first_name,
            "last_name":  self.last_name,
            "full_name":  self.full_name,
            "initials":   self.initials,
            "role":       self.role_name,
            "is_active":  self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_login": self.last_login.isoformat() if self.last_login else None,
        }

    def __repr__(self):
        return f"<User {self.username} [{self.role_name}]>"



class EmailConfig(db.Model):
    __tablename__ = "email_config"

    id                  = db.Column(db.Integer, primary_key=True)
    smtp_host           = db.Column(db.String(200))
    smtp_port           = db.Column(db.Integer, default=587)
    smtp_user           = db.Column(db.String(200))
    smtp_pass           = db.Column(db.String(200))   # store encrypted in production
    use_tls             = db.Column(db.Boolean, default=True)
    from_email          = db.Column(db.String(200))
    notification_emails = db.Column(db.Text)          # comma-separated recipient list
    updated_at          = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    def to_dict(self):
        return {
            "id":                  self.id,
            "smtp_host":           self.smtp_host,
            "smtp_port":           self.smtp_port,
            "smtp_user":           self.smtp_user,
            "use_tls":             self.use_tls,
            "from_email":          self.from_email,
            "notification_emails": self.notification_emails,
            # smtp_pass intentionally omitted from dict
        }


# ─────────────────────────────────────────────────────────────────────────────
# Sample Reception
# ─────────────────────────────────────────────────────────────────────────────

class SampleReception(db.Model):
    __tablename__ = "sample_reception"

    id = db.Column(db.Integer, primary_key=True)

    # ── Identification ────────────────────────────────────────────────────────
    sn        = db.Column(db.String(30), unique=True, nullable=False)
    lab_id    = db.Column(db.String(30), unique=True, nullable=False)
    sample_id = db.Column(db.String(60), nullable=True)

    # Origin: Human | Animal | Food | Feed | Plant | Environment
    origin = db.Column(db.String(30))

    # ── Reception metadata ────────────────────────────────────────────────────
    # Date the sample was physically received (user-selected)
    date_received        = db.Column(db.DateTime(timezone=True))
    # Time the sample was physically received (user-selected, "HH:MM")  ── NEW
    time_received        = db.Column(db.String(10))
    # Logged-in staff member who registered the record
    received_by_id       = db.Column(db.Integer, db.ForeignKey("user.id"))
    # Initials snapshot at the time of creation (denormalised for display speed)
    received_by_initials = db.Column(db.String(10))

    # ── Sender Information ────────────────────────────────────────────────────
    sender_name    = db.Column(db.String(150), nullable=False)
    sender_contact = db.Column(db.String(30))
    email          = db.Column(db.String(150))

    # ── Owner / Animal Owner ──────────────────────────────────────────────────
    owner_name    = db.Column(db.String(150))
    owner_contact = db.Column(db.String(30))
    owner_email   = db.Column(db.String(150))

    # ── Location Data ─────────────────────────────────────────────────────────
    country             = db.Column(db.String(80))
    region              = db.Column(db.String(80))
    mmda                = db.Column(db.String(150))
    town                = db.Column(db.String(100))
    # Place of collection: Food Service Establishment | Processing Plant | Retail Store |
    #   Harbour | Market | Hospital or School | Farm | Airport | Other: <free text>
    place_of_collection = db.Column(db.String(200))
    gps_address         = db.Column(db.String(100))
    latitude            = db.Column(db.Float)
    longitude           = db.Column(db.Float)

    # ── Sample Details ────────────────────────────────────────────────────────
    sample_type        = db.Column(db.String(80), nullable=False)
    num_samples        = db.Column(db.Integer, nullable=False, default=1)
    # Unified arrival temperature
    sample_temperature = db.Column(db.Float)
    # Free-text description of sample quality on arrival (e.g. Good, Haemolysed)  ── NEW
    sample_quality     = db.Column(db.String(200))
    # Date & time the sample was collected at the source
    date_collected     = db.Column(db.DateTime(timezone=True))
    time_collected     = db.Column(db.String(10))   # "HH:MM"
    # Whether multiple specimens were pooled into this sample
    pooled_sample      = db.Column(db.String(10))   # Yes | No

    # ── Sample Descriptor: "Product" or "Specimen" ───────────────────────────
    # Indicates which sub-section of details applies to this sample
    sample_descriptor = db.Column(db.String(20))  # Product | Specimen

    # -- Product fields (populated when sample_descriptor == "Product") -------
    # Food type: Uncooked Food | Cooked Food | Processed Food  ── NEW
    food_type           = db.Column(db.String(30))
    product_category    = db.Column(db.String(100))
    product_name        = db.Column(db.String(200))
    brand_name          = db.Column(db.String(200))
    product_description = db.Column(db.Text)
    manufacturer        = db.Column(db.String(200))
    best_before_date    = db.Column(db.DateTime(timezone=True))
    lot_number          = db.Column(db.String(100))

    # -- Specimen fields (populated when sample_descriptor == "Specimen") -----
    # Whether a formal sampling plan was in place: Yes | No
    sampling_plan        = db.Column(db.String(10))
    # Animal species
    species              = db.Column(db.String(100))
    total_stock          = db.Column(db.Integer)
    age_stage            = db.Column(db.String(100))
    farm_type            = db.Column(db.String(150))
    specimen_description = db.Column(db.Text)
    clinical_history     = db.Column(db.Text)

    # ── Reason for Examination ────────────────────────────────────────────────
    # Semicolon-separated list of selected reasons, e.g.:
    #   "Routine Testing; Lab Referral; Project: AMR Baseline Study"
    # Values are driven by the "reason" lookup category (admin-configurable).
    reason               = db.Column(db.Text)
    surveillance_type    = db.Column(db.String(50))
    surveillance_level   = db.Column(db.String(50))
    # e.g. Animal | Clinical | Farm Level | Food Safety | Market Level | …
    surveillance_section = db.Column(db.String(80))
    # Free-text purpose field
    purpose              = db.Column(db.Text)

    # ── Laboratory Tests Requested ────────────────────────────────────────────
    # Semicolon-separated list, e.g.:
    #   "Pathogen Identification; AST; Serotyping: Salmonella"
    # Values are driven by the "test_request" lookup category (admin-configurable).
    test_request     = db.Column(db.Text)
    # Auto-assigned from selected tests on the frontend
    section_assigned = db.Column(db.String(200))

    # ── Additional Information ────────────────────────────────────────────────
    remarks = db.Column(db.Text)

    # ── Lab Referral ──────────────────────────────────────────────────────────
    send_to_other_lab        = db.Column(db.Boolean, default=False)
    referral_lab_name        = db.Column(db.String(200))
    referral_tests           = db.Column(db.Text)
    referral_description     = db.Column(db.Text)
    referral_handling        = db.Column(db.String(200))
    referral_requester_name  = db.Column(db.String(150))
    referral_date_of_request = db.Column(db.DateTime(timezone=True))
    referral_time_of_request = db.Column(db.String(20))
    referral_lab_address     = db.Column(db.String(300))
    referral_contact_person  = db.Column(db.String(150))
    referral_received_by     = db.Column(db.String(150))
    # Turnaround time (free text, e.g. "5 days")
    referral_tat             = db.Column(db.String(100))

    # ── Referral Technical Review (reviewer / admin only) ────────────────────
    referral_results_received_date = db.Column(db.DateTime(timezone=True))
    referral_technical_review      = db.Column(db.Text)
    referral_reviewed_by           = db.Column(db.String(150))
    referral_review_date           = db.Column(db.DateTime(timezone=True))
    referral_review_comments       = db.Column(db.Text)

    # ── Workflow Tracking ─────────────────────────────────────────────────────
    # Timestamp when the record itself was created in the system
    received_at     = db.Column(db.DateTime(timezone=True), default=utcnow)
    work_started_at = db.Column(db.DateTime(timezone=True))
    work_ended_at   = db.Column(db.DateTime(timezone=True))

    # progress: Pending | In Progress | On Hold | Completed | Rejected
    progress = db.Column(db.String(30), default="Pending")

    # ── Review & Audit ────────────────────────────────────────────────────────
    reviewer_id      = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewer_comment = db.Column(db.Text)
    is_reviewed      = db.Column(db.Boolean, default=False)
    reviewed_at      = db.Column(db.DateTime(timezone=True))

    digital_signature = db.Column(db.Boolean, default=False)
    signed_at         = db.Column(db.DateTime(timezone=True))
    signed_by         = db.Column(db.String(150))

    # ── Meta ──────────────────────────────────────────────────────────────────
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    is_draft   = db.Column(db.Boolean, default=False)

    # ── Relationships ─────────────────────────────────────────────────────────
    audit_trails = db.relationship(
        "AuditTrail",
        backref="sample",
        lazy="dynamic",
        cascade="all, delete-orphan",
        order_by="AuditTrail.timestamp.desc()",
    )

    # ── Helpers ───────────────────────────────────────────────────────────────
    def to_dict(self, include_audit=True):
        data = {
            # Identification
            "id":                    self.id,
            "sn":                    self.sn,
            "lab_id":                self.lab_id,
            "sample_id":             self.sample_id,
            "origin":                self.origin,
            "date_received":         self.date_received.isoformat()   if self.date_received   else None,
            "time_received":         self.time_received,                                          # ── NEW
            "received_by_id":        self.received_by_id,
            "received_by_initials":  self.received_by_initials,
            "received_by_name":      self.received_by.full_name       if self.received_by     else None,
            # Sender
            "sender_name":           self.sender_name,
            "sender_contact":        self.sender_contact,
            "email":                 self.email,
            # Owner
            "owner_name":            self.owner_name,
            "owner_contact":         self.owner_contact,
            "owner_email":           self.owner_email,
            # Location
            "country":               self.country,
            "region":                self.region,
            "mmda":                  self.mmda,
            "town":                  self.town,
            "place_of_collection":   self.place_of_collection,
            "gps_address":           self.gps_address,
            "latitude":              self.latitude,
            "longitude":             self.longitude,
            # Sample details
            "sample_type":           self.sample_type,
            "num_samples":           self.num_samples,
            "sample_temperature":    self.sample_temperature,
            "sample_quality":        self.sample_quality,                                         # ── NEW
            "date_collected":        self.date_collected.isoformat()  if self.date_collected  else None,
            "time_collected":        self.time_collected,
            "pooled_sample":         self.pooled_sample,
            # Sample descriptor
            "sample_descriptor":     self.sample_descriptor,
            # Product fields
            "food_type":             self.food_type,                                              # ── NEW
            "product_category":      self.product_category,
            "product_name":          self.product_name,
            "brand_name":            self.brand_name,
            "product_description":   self.product_description,
            "manufacturer":          self.manufacturer,
            "best_before_date":      self.best_before_date.isoformat() if self.best_before_date else None,
            "lot_number":            self.lot_number,
            # Specimen fields
            "sampling_plan":              self.sampling_plan,
            "species":                    self.species,
            "total_stock":                self.total_stock,
            "age_stage":                  self.age_stage,
            "farm_type":                  self.farm_type,
            "specimen_description":       self.specimen_description,
            "clinical_history":           self.clinical_history,
            # Reason for examination
            "reason":                self.reason,
            "surveillance_type":     self.surveillance_type,
            "surveillance_level":    self.surveillance_level,
            "surveillance_section":  self.surveillance_section,
            "purpose":               self.purpose,
            # Tests
            "test_request":          self.test_request,
            "section_assigned":      self.section_assigned,
            # Additional
            "remarks":               self.remarks,
            # Lab referral
            "send_to_other_lab":              self.send_to_other_lab,
            "referral_lab_name":              self.referral_lab_name,
            "referral_tests":                 self.referral_tests,
            "referral_description":           self.referral_description,
            "referral_handling":              self.referral_handling,
            "referral_requester_name":        self.referral_requester_name,
            "referral_date_of_request":       self.referral_date_of_request.isoformat() if self.referral_date_of_request else None,
            "referral_time_of_request":       self.referral_time_of_request,
            "referral_lab_address":           self.referral_lab_address,
            "referral_contact_person":        self.referral_contact_person,
            "referral_received_by":           self.referral_received_by,
            "referral_tat":                   self.referral_tat,
            # Referral technical review
            "referral_results_received_date": self.referral_results_received_date.isoformat() if self.referral_results_received_date else None,
            "referral_technical_review":      self.referral_technical_review,
            "referral_reviewed_by":           self.referral_reviewed_by,
            "referral_review_date":           self.referral_review_date.isoformat() if self.referral_review_date else None,
            "referral_review_comments":       self.referral_review_comments,
            # Workflow
            "received_at":           self.received_at.isoformat()     if self.received_at     else None,
            "work_started_at":       self.work_started_at.isoformat() if self.work_started_at else None,
            "work_ended_at":         self.work_ended_at.isoformat()   if self.work_ended_at   else None,
            "progress":              self.progress,
            # Review
            "reviewer_id":           self.reviewer_id,
            "reviewer_name":         self.reviewer.full_name          if self.reviewer        else None,
            "reviewer_comment":      self.reviewer_comment,
            "is_reviewed":           self.is_reviewed,
            "reviewed_at":           self.reviewed_at.isoformat()     if self.reviewed_at     else None,
            # Signature
            "digital_signature":     self.digital_signature,
            "signed_at":             self.signed_at.isoformat()       if self.signed_at       else None,
            "signed_by":             self.signed_by,
            # Meta
            "is_draft":              self.is_draft,
            "created_at":            self.created_at.isoformat()      if self.created_at      else None,
            "updated_at":            self.updated_at.isoformat()      if self.updated_at      else None,
        }
        if include_audit:
            data["audit_trails"] = [a.to_dict() for a in self.audit_trails]
        return data

    def __repr__(self):
        return f"<SampleReception {self.sn} | {self.progress}>"


# ─────────────────────────────────────────────────────────────────────────────
# Audit Trail
# ─────────────────────────────────────────────────────────────────────────────

class AuditTrail(db.Model):
    __tablename__ = "audit_trail"

    id                  = db.Column(db.Integer, primary_key=True)
    sample_reception_id = db.Column(
        db.Integer, db.ForeignKey("sample_reception.id"), nullable=False
    )
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow)
    # action: Created | Modified | Moved | Signed | Submitted | Status Change | Reviewed
    action    = db.Column(db.String(50))
    field     = db.Column(db.String(100))
    detail    = db.Column(db.Text)
    user      = db.Column(db.String(150))   # snapshot of username at the time

    def to_dict(self):
        return {
            "id":        self.id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "action":    self.action,
            "field":     self.field,
            "detail":    self.detail,
            "user":      self.user,
        }

    def __repr__(self):
        return f"<AuditTrail [{self.action}] {self.field}>"


# ─────────────────────────────────────────────────────────────────────────────
# SOP Documents  (admin-uploaded, staff-readable)
# ─────────────────────────────────────────────────────────────────────────────

class SOPDocument(db.Model):
    __tablename__ = "sop_document"

    id                = db.Column(db.Integer, primary_key=True)
    # Display name shown in the SOP table
    name              = db.Column(db.String(200), nullable=False)
    # Unique stored filename (uuid-based, e.g. "sop_abc123.pdf")
    filename          = db.Column(db.String(200), nullable=False)
    # Original filename as uploaded (for download hints)
    original_filename = db.Column(db.String(200))
    # File size in bytes
    file_size         = db.Column(db.Integer)
    # Who uploaded it
    uploaded_by_id    = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at       = db.Column(db.DateTime(timezone=True), default=utcnow)
    is_active         = db.Column(db.Boolean, default=True)

    uploaded_by = db.relationship("User", foreign_keys=[uploaded_by_id])

    def to_dict(self):
        return {
            "id":                self.id,
            "name":              self.name,
            "filename":          self.filename,
            "original_filename": self.original_filename,
            "file_size":         self.file_size,
            "uploaded_by":       self.uploaded_by.full_name if self.uploaded_by else None,
            "uploaded_at":       self.uploaded_at.isoformat() if self.uploaded_at else None,
            "is_active":         self.is_active,
        }

    def __repr__(self):
        return f"<SOPDocument {self.name}>"