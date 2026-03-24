"""
Veterinary Laboratory Inventory Report Pipeline — Single-File Flask API
=======================================================================
All pipeline stages (ingest, validate, analyze, insights, render) are
consolidated here so the Blueprint can be registered directly into your
existing Flask application.

Key changes from base version:
  1. Prompts & report structure updated for veterinary laboratory context
  2. Font: Times New Roman 12pt; left/right margins reduced to 0.75"
  3. Header image support (_add_header_image / _add_running_header_image)
  4. LOW STOCK THRESHOLD is now per-product, read from Products.MinimumQuantity
     in the database — no global hardcoded default.
  5. Expiry analysis covers 30 / 60 / 90-day windows
  6. Report sections match the 5-section veterinary prompt structure
  7. Transaction analysis section added

Dependencies:
    pip install flask pandas openpyxl python-docx google-genai python-dotenv sqlalchemy

Usage (register Blueprint in your main Flask app):
    from inventory_pipeline import inventory_bp
    app.register_blueprint(inventory_bp, url_prefix="/inventory")

Usage (standalone):
    python inventory_pipeline.py          # runs on port 8000

POST /inventory/report
    multipart/form-data fields:
        inventory_file  : file  — CSV or Excel  (required)
        template_file   : file  — .docx template (optional)
        header_image    : file  — PNG/JPG header  (optional)
        output_filename : str   — override download name (optional)
    Returns:
        application/vnd.openxmlformats-officedocument.wordprocessingml.document

GET /inventory/health
    Returns: {"status": "ok", "timestamp": "..."}
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import time
from datetime import datetime, date
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv
from google import genai
from google.genai import types
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Inches, Pt, RGBColor
from flask import Blueprint, Flask, jsonify, request, Response

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(name)s  %(levelname)s  %(message)s",
)
logger = logging.getLogger("inventory_pipeline")

load_dotenv()

# ─Constants 
CRITICAL_STOCK_THRESHOLD = 3
REQUIRED_COLUMNS = {"item_name", "quantity"}   # relaxed — unit/expiry/location warned if missing


# DB THRESHOLD HELPER

def fetch_product_thresholds(session) -> dict[str, float]:
    """
    Query Products.MinimumQuantity keyed by ProductName (lowercased).

    Returns a dict: { "product name lowercase": min_quantity_float }

    Called by the Flask route when a DB session is available so that the
    pipeline uses admin-configured thresholds rather than a hardcoded default.
    Returns an empty dict if the session is None or the query fails.

    HOW THRESHOLDS ARE APPLIED IN THE PIPELINE:
    ─────────────────────────────────────────────
    DataIngestion.normalize_columns() merges these thresholds into the
    DataFrame's 'min_stock' column.  Per-product values from the file take
    precedence; DB values fill in where min_stock is missing/null.

    If a product has no threshold in either the file OR the database,
    its 'min_stock' is set to NaN and it is excluded from low-stock analysis
    (a warning is logged).  No silent defaults are applied.
    """
    if session is None:
        return {}
    try:
        from models import Products  # imported here to keep pipeline portable
        rows = session.query(Products.ProductName, Products.MinimumQuantity).all()
        return {
            name.strip().lower(): float(min_qty)
            for name, min_qty in rows
            if name and min_qty is not None
        }
    except Exception as exc:
        logger.warning("Could not fetch product thresholds from DB: %s", exc)
        return {}



# STAGE 1 — DATA INGESTION


class DataIngestion:
    """Load and normalise veterinary laboratory inventory data from CSV or Excel."""

    COLUMN_ALIASES: dict[str, list[str]] = {
        "item_name":        ["item", "name", "chemical", "reagent", "product",
                             "description", "productname", "product_name",
                             "supply", "kit", "antibiotic", "media"],
        "quantity":         ["qty", "amount", "count", "stock", "units_in_stock",
                             "qty_on_hand", "balance", "currentstock"],
        "unit":             ["uom", "unit_of_measure", "units", "measure"],
        "expiry_date":      ["expiry", "expiration", "expires", "exp_date",
                             "use_by", "expirydate"],
        "location":         ["loc", "storage", "room", "shelf", "cabinet",
                             "position", "storagelocation"],
        "cas_number":       ["cas", "cas_no", "cas#"],
        "supplier":         ["vendor", "manufacturer", "mfr", "source",
                             "suppliername"],
        "lot_number":       ["lot", "batch", "lot_no", "batch_no", "lotnumber"],
        "min_stock":        ["minimum", "min_qty", "reorder_point", "reorder",
                             "minimumquantity", "minimum_quantity", "min_quantity",
                             "reorderpoint"],
        "category":         ["type", "item_type", "group", "classification",
                             "class", "categoryname", "category_name"],
        "unit_cost":        ["cost", "price", "unit_price", "rate", "unitprice"],
        "transaction_type": ["txn_type", "transactiontype", "movement", "action"],
        "transaction_date": ["date", "txn_date", "transactiondate", "movement_date"],
        "brand":            ["brandname", "brand_name"],
        "lot_batch":        ["lot_number", "batch_number"],
    }

    def load(
        self,
        file_path_or_bytes: str | bytes | io.BytesIO,
        filename: str = "",
    ) -> pd.DataFrame:
        name = filename or (file_path_or_bytes if isinstance(file_path_or_bytes, str) else "")
        ext  = Path(name).suffix.lower()

        if isinstance(file_path_or_bytes, (bytes, io.BytesIO)):
            buf = io.BytesIO(file_path_or_bytes) if isinstance(file_path_or_bytes, bytes) else file_path_or_bytes
            df  = pd.read_excel(buf) if ext in {".xlsx", ".xls"} else pd.read_csv(buf)
        else:
            path = Path(file_path_or_bytes)
            df   = pd.read_excel(path) if path.suffix.lower() in {".xlsx", ".xls"} else pd.read_csv(path)

        logger.info("Loaded %d rows, %d columns", len(df), len(df.columns))
        return df

    def normalize_columns(
        self,
        df: pd.DataFrame,
        db_thresholds: dict[str, float] | None = None,
    ) -> pd.DataFrame:
        """
        Map recognised synonym column names → canonical names, coerce types,
        and merge per-product min_stock thresholds from the database.

        db_thresholds: dict from fetch_product_thresholds().  DB values fill
        in only where the file's min_stock is absent or NaN.
        """
        rename_map: dict[str, str] = {}
        lower_cols = {c.lower().strip().replace(" ", "_"): c for c in df.columns}

        for canonical, aliases in self.COLUMN_ALIASES.items():
            if canonical in lower_cols:
                rename_map[lower_cols[canonical]] = canonical
                continue
            for alias in aliases:
                key = alias.lower().replace(" ", "_")
                if key in lower_cols:
                    rename_map[lower_cols[key]] = canonical
                    break

        df = df.rename(columns=rename_map)
        df.columns = [c.lower().strip().replace(" ", "_") for c in df.columns]

        # ── type coercions ─────────────────────────────────────────────────────
        if "expiry_date" in df.columns:
            df["expiry_date"] = pd.to_datetime(df["expiry_date"], errors="coerce")
        if "transaction_date" in df.columns:
            df["transaction_date"] = pd.to_datetime(df["transaction_date"], errors="coerce")
        if "quantity" in df.columns:
            df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce").fillna(0)
        if "unit_cost" in df.columns:
            df["unit_cost"] = pd.to_numeric(df["unit_cost"], errors="coerce")

        # ── min_stock: per-product from file, then DB, then NaN ───────────────
        if "min_stock" in df.columns:
            df["min_stock"] = pd.to_numeric(df["min_stock"], errors="coerce")
        else:
            df["min_stock"] = float("nan")

        # Merge DB thresholds for products where min_stock is still NaN
        if db_thresholds:
            if "item_name" in df.columns:
                def _resolve_threshold(row):
                    if pd.notna(row["min_stock"]):
                        return row["min_stock"]
                    key = str(row.get("item_name", "")).strip().lower()
                    return db_thresholds.get(key, float("nan"))

                df["min_stock"] = df.apply(_resolve_threshold, axis=1)

        # Warn about products with no threshold configured
        if "min_stock" in df.columns:
            missing_threshold = df["min_stock"].isna().sum()
            if missing_threshold > 0:
                logger.warning(
                    "%d product(s) have no MinimumQuantity configured — "
                    "excluded from low-stock analysis.", missing_threshold
                )

        return df



# STAGE 2 — SCHEMA VALIDATION

class SchemaValidator:
    """Validate required columns and flag data quality issues."""

    def __init__(self, required: set[str] | None = None):
        self.required = required or REQUIRED_COLUMNS

    def validate(self, df: pd.DataFrame) -> dict:
        errors:   list[str] = []
        warnings: list[str] = []

        missing = self.required - set(df.columns)
        if missing:
            errors.append(f"Missing required columns: {missing}")
        if df.empty:
            errors.append("DataFrame is empty — no records to process.")

        # Warn (don't fail) if useful columns are absent
        for col in ("unit", "expiry_date", "location", "category", "min_stock"):
            if col not in df.columns:
                warnings.append(f"Optional column '{col}' not found — related analysis will be skipped.")

        if not errors:
            for col in self.required:
                if col in df.columns:
                    null_pct = df[col].isna().mean() * 100
                    if null_pct > 20:
                        warnings.append(f"Column '{col}' has {null_pct:.0f}% missing values.")

        return {
            "valid":              len(errors) == 0,
            "errors":             errors,
            "warnings":           warnings,
            "records_validated":  len(df),
        }



# STAGE 3 — INVENTORY ANALYSIS

class InventoryAnalysis:
    """
    Compute health metrics, expiry risk (30/60/90-day), category breakdowns,
    and transaction analysis for veterinary laboratory inventory.

    Low-stock classification is based entirely on per-product min_stock values
    sourced from Products.MinimumQuantity (via the DataIngestion merge step).
    Products without a configured threshold are excluded from low-stock counts.
    """

    def analyze(
        self,
        df: pd.DataFrame,
        transactions_df: pd.DataFrame | None = None,
    ) -> dict:
        today   = datetime.today().date()
        results: dict[str, Any] = {"total_items": len(df)}

        # total quantity & value 
        results["total_quantity_on_hand"] = (
            int(df["quantity"].sum()) if "quantity" in df.columns else 0
        )
        if "unit_cost" in df.columns and "quantity" in df.columns:
            results["total_inventory_value"] = round(
                (df["unit_cost"].fillna(0) * df["quantity"]).sum(), 2
            )
        else:
            results["total_inventory_value"] = None

        # ── categories 
        results["total_categories"] = (
            df["category"].nunique() if "category" in df.columns else 0
        )

        # ── date range from transactions 
        if transactions_df is not None and "transaction_date" in transactions_df.columns:
            valid_dates = transactions_df["transaction_date"].dropna()
            results["date_range"] = {
                "start": str(valid_dates.min().date()) if len(valid_dates) else "N/A",
                "end":   str(valid_dates.max().date()) if len(valid_dates) else "N/A",
            }
        else:
            results["date_range"] = {"start": "N/A", "end": "N/A"}

        # ── stock health (per-product thresholds only) 
        healthy = critical = low = out = 0
        for _, row in df.iterrows():
            qty       = row.get("quantity", 0)
            threshold = row.get("min_stock")

            if qty == 0:
                out += 1
            elif qty <= CRITICAL_STOCK_THRESHOLD:
                critical += 1
            elif pd.notna(threshold) and qty <= threshold:
                low += 1
            else:
                healthy += 1

        total        = len(df)
        health_score = (healthy / total * 100) if total else 0
        status       = (
            "GOOD" if health_score >= 75 else
            "FAIR" if health_score >= 50 else "POOR"
        )

        results["stock_health_metrics"] = {
            "health_status":      status,
            "health_score":       round(health_score, 1),
            "healthy_items":      healthy,
            "low_stock_items":    low,
            "critical_items":     critical,
            "out_of_stock_items": out,
        }

        # ── expiry risk (30 / 60 / 90 days) ───────────────────────────────────
        expired = near_30 = near_60 = near_90 = 0
        if "expiry_date" in df.columns:
            for _, row in df.iterrows():
                exp = row.get("expiry_date")
                if pd.isna(exp):
                    continue
                exp_date = exp.date() if isinstance(exp, datetime) else exp
                days     = (exp_date - today).days
                if days < 0:
                    expired += 1
                elif days <= 30:
                    near_30 += 1
                elif days <= 60:
                    near_60 += 1
                elif days <= 90:
                    near_90 += 1

        risk_score = expired * 3 + critical * 2 + low + near_30
        risk_level = (
            "LOW"      if risk_score == 0 else
            "MEDIUM"   if risk_score <= 5  else
            "HIGH"     if risk_score <= 15 else "CRITICAL"
        )

        results["risk_assessment"] = {
            "overall_risk_level":  risk_level,
            "risk_score":          risk_score,
            "expired_items_count": expired,
            "near_expiry_count":   near_30,
            "expiring_60_days":    near_60,
            "expiring_90_days":    near_90,
        }

        # ── category breakdown ─────────────────────────────────────────────────
        if "category" in df.columns:
            results["by_category"] = (
                df.groupby("category")["quantity"]
                .agg(["count", "sum", "mean"])
                .rename(columns={"count": "items", "sum": "total_qty", "mean": "avg_qty"})
                .round(1)
                .to_dict("index")
            )

        # ── location breakdown ─────────────────────────────────────────────────
        if "location" in df.columns:
            results["by_location"] = (
                df.groupby("location")["quantity"]
                .agg(["count", "sum"])
                .rename(columns={"count": "items", "sum": "total_qty"})
                .to_dict("index")
            )

        # ── transaction analysis ───────────────────────────────────────────────
        if transactions_df is not None and not transactions_df.empty:
            results["transaction_analysis"] = self._analyze_transactions(transactions_df)
        else:
            results["transaction_analysis"] = {}

        # ── top 10 low-stock items (only where threshold is configured) ────────
        if "min_stock" in df.columns:
            threshold_known = df["min_stock"].notna()
            low_mask = threshold_known & (df["quantity"] <= df["min_stock"])
            low_df   = df[low_mask].copy()
            if not low_df.empty:
                low_df["deficit"] = (low_df["min_stock"] - low_df["quantity"]).clip(lower=0)
                low_df = low_df.sort_values("quantity").head(10)
                results["low_stock_items_detail"] = low_df[
                    [c for c in ["item_name", "category", "quantity", "min_stock",
                                 "deficit", "unit", "location"] if c in low_df.columns]
                ].to_dict("records")
            else:
                results["low_stock_items_detail"] = []
        else:
            results["low_stock_items_detail"] = []

        # ── expired items detail ───────────────────────────────────────────────
        if "expiry_date" in df.columns:
            exp_mask = df["expiry_date"].notna() & (df["expiry_date"].dt.date < today)
            results["expired_items_detail"] = df[exp_mask].head(20)[
                [c for c in ["item_name", "category", "quantity", "unit",
                             "expiry_date", "location"] if c in df.columns]
            ].to_dict("records")

            for window in [30, 60, 90]:
                cutoff  = pd.Timestamp(today) + pd.Timedelta(days=window)
                prev_cutoff = pd.Timestamp(today) + pd.Timedelta(days=window - 30)
                near_df = df[
                    df["expiry_date"].notna() &
                    (df["expiry_date"].dt.date >= today) &
                    (df["expiry_date"] <= cutoff) &
                    (df["expiry_date"] > prev_cutoff)
                ].head(20)
                results[f"near_expiry_{window}_detail"] = near_df[
                    [c for c in ["item_name", "category", "quantity", "unit", "expiry_date"]
                     if c in near_df.columns]
                ].to_dict("records")
        else:
            for key in ["expired_items_detail", "near_expiry_30_detail",
                        "near_expiry_60_detail", "near_expiry_90_detail"]:
                results[key] = []

        return results

    # ── transaction helpers ────────────────────────────────────────────────────
    def _analyze_transactions(self, txn_df: pd.DataFrame) -> dict:
        result: dict[str, Any] = {}

        if "transaction_type" in txn_df.columns:
            counts = txn_df["transaction_type"].str.lower().value_counts()
            result["stock_in"]  = int(counts.get("stock_in",  counts.get("in",  0)))
            result["stock_out"] = int(counts.get("stock_out", counts.get("out", 0)))

        if "item_name" in txn_df.columns:
            result["top_5_items"] = txn_df["item_name"].value_counts().head(5).index.tolist()

        if "transaction_date" in txn_df.columns and "item_name" in txn_df.columns:
            txn_df = txn_df.copy()
            txn_df["month"] = txn_df["transaction_date"].dt.to_period("M").astype(str)
            result["monthly_trends"] = (
                txn_df.groupby("month")["item_name"].count().to_dict()
            )

        return result



# STAGE 4 — INSIGHT GENERATION (LLM — Veterinary Laboratory Context)

class InsightGenerator:
    """
    Generates narrative insights using Google Gemini with rate limiting.
    Temperature ≤ 0.3 for deterministic, professional output.
    Safe for free-tier quotas (5 req/min) via 12-second inter-request delay.
    All prompts are tailored for a Veterinary Laboratory Analyst role.
    """

    def __init__(
        self,
        api_key:     str   | None = None,
        temperature: float        = 0.3,
        max_tokens:  int          = 2000,
    ):
        if temperature > 0.3:
            logger.warning("Temperature %.1f exceeds recommended max 0.3", temperature)
        self.temperature          = temperature
        self.max_tokens           = max_tokens
        self.last_request_time    = 0.0
        self.min_request_interval = 12  # seconds

        resolved_key  = api_key or os.environ.get("GOOGLE_API_KEY")
        self.client   = genai.Client(api_key=resolved_key)
        self.model_id = "gemini-2.5-flash"

    # ── public entry-point 
    def generate(self, df: pd.DataFrame, analysis: dict[str, Any]) -> dict:
        logger.info("Generating veterinary lab report insights via Gemini")
        facts = self._extract_facts(analysis)

        # 5-section veterinary report structure
        sections = [
            ("1_inventory_overview",   "Inventory Overview",                     self._build_inventory_overview_prompt),
            ("2_transaction_analysis", "Transaction Analysis",                   self._build_transaction_analysis_prompt),
            ("3_low_stock_risk",       "Low Stock & Stockout Risk",              self._build_low_stock_prompt),
            ("4_expiry_analysis",      "Expired & Expiring Laboratory Supplies", self._build_expiry_prompt),
            ("5_executive_summary",    "Executive Summary",                      self._build_executive_summary_prompt),
        ]

        insights: dict = {}
        for key, label, builder in sections:
            insights[key] = self._generate_with_rate_limit(label, builder, facts)

        insights["appendices"] = self._generate_appendices(analysis)
        logger.info("All %d report sections generated", len(sections))
        return insights

    # ── rate-limited call 
    def _generate_with_rate_limit(self, section_name, prompt_builder, facts) -> str:
        elapsed = time.time() - self.last_request_time
        wait    = max(0.0, self.min_request_interval - elapsed)
        if wait > 0:
            logger.info("Rate limiting: waiting %.1fs before '%s'", wait, section_name)
            time.sleep(wait)
        logger.info("Generating: %s", section_name)
        result = self._call_llm(prompt_builder(facts))
        self.last_request_time = time.time()
        return result

    # ── fact extraction 
    def _extract_facts(self, analysis: dict[str, Any]) -> dict[str, Any]:
        health  = analysis.get("stock_health_metrics", {})
        risk    = analysis.get("risk_assessment", {})
        txn     = analysis.get("transaction_analysis", {})
        by_cat  = analysis.get("by_category", {})
        date_range = analysis.get("date_range", {})

        return {
            "overview": {
                "total_items":           analysis.get("total_items", 0),
                "total_qty_on_hand":     analysis.get("total_quantity_on_hand", 0),
                "total_inventory_value": analysis.get("total_inventory_value"),
                "total_categories":      analysis.get("total_categories", 0),
                "date_range_start":      date_range.get("start", "N/A"),
                "date_range_end":        date_range.get("end",   "N/A"),
                "categories_summary": [
                    {"name": k, "items": v.get("items", 0), "total_qty": v.get("total_qty", 0)}
                    for k, v in list(by_cat.items())[:6]
                ],
                "analysis_date": datetime.now().strftime("%B %d, %Y"),
            },
            "transactions": {
                "stock_in":       txn.get("stock_in",      "N/A"),
                "stock_out":      txn.get("stock_out",     "N/A"),
                "top_5_items":    txn.get("top_5_items",   []),
                "monthly_trends": txn.get("monthly_trends", {}),
            },
            "stock_health": {
                "healthy_items":     health.get("healthy_items",     0),
                "low_stock_items":   health.get("low_stock_items",   0),
                "critical_items":    health.get("critical_items",    0),
                "out_of_stock":      health.get("out_of_stock_items",0),
                "health_score":      health.get("health_score",      0),
                "health_status":     health.get("health_status",     "UNKNOWN"),
                "low_stock_details": analysis.get("low_stock_items_detail", [])[:10],
            },
            "expiry": {
                "expired_count":  risk.get("expired_items_count", 0),
                "near_30_count":  risk.get("near_expiry_count",   0),
                "near_60_count":  risk.get("expiring_60_days",    0),
                "near_90_count":  risk.get("expiring_90_days",    0),
                "risk_level":     risk.get("overall_risk_level",  "LOW"),
                "expired_items":  analysis.get("expired_items_detail", [])[:10],
            },
            "risk": {
                "overall_risk_level":  risk.get("overall_risk_level",  "LOW"),
                "risk_score":          risk.get("risk_score",          0),
                "expired_items_count": risk.get("expired_items_count", 0),
                "low_stock_count":     health.get("low_stock_items",   0),
                "critical_count":      health.get("critical_items",    0),
            },
        }


    # PROMPT BUILDERS — Veterinary Laboratory Context

    def _build_inventory_overview_prompt(self, facts: dict) -> str:
        o = facts["overview"]
        cat_lines = "\n".join(
            f"  - {c['name']}: {c['items']} items (total qty: {c['total_qty']})"
            for c in o["categories_summary"]
        ) or "  - No category data available"
        value_str = (
            f"${o['total_inventory_value']:,.2f}"
            if isinstance(o["total_inventory_value"], (int, float))
            else "Not available (unit cost data absent from dataset)"
        )
        return f"""You are a Veterinary Laboratory Inventory and Supply Chain Analyst writing the Inventory Overview section of a formal management report.

REPORTING CONTEXT:
- Analysis Date: {o['analysis_date']}
- Transaction Date Range: {o['date_range_start']} to {o['date_range_end']}

INVENTORY FACTS:
- Total unique inventory items: {o['total_items']}
- Total quantity on hand: {o['total_qty_on_hand']} units
- Total inventory value: {value_str}
- Number of inventory categories: {o['total_categories']}

CATEGORY BREAKDOWN:
{cat_lines}

Write 5–6 professional sentences covering:
  1. Overall composition of the veterinary laboratory inventory (reagents, consumables,
     diagnostic kits, antibiotics, media, laboratory supplies)
  2. Key category breakdown and relative proportions
  3. Total stock levels and value summary
  4. Date range of transactions analysed
  5. Any notable structural observations about inventory composition

Use formal, analytical language. State clearly if cost or category data is unavailable.
Do NOT fabricate or infer missing values. Do NOT mention specific item names."""

    def _build_transaction_analysis_prompt(self, facts: dict) -> str:
        t = facts["transactions"]
        top_items = ", ".join(t["top_5_items"]) if t["top_5_items"] else "Data not available"
        monthly   = json.dumps(t["monthly_trends"], default=str) if t["monthly_trends"] else "Not available"
        return f"""You are a Veterinary Laboratory Inventory and Supply Chain Analyst writing the Transaction Analysis section of a formal management report.

TRANSACTION DATA:
- Total stock-in transactions:  {t['stock_in']}
- Total stock-out transactions: {t['stock_out']}
- Top 5 most frequently used items: {top_items}
- Monthly transaction summary: {monthly}

Write 5–6 professional sentences covering:
  1. Balance between inbound (stock-in) and outbound (stock-out) movements and what
     this indicates about stock replenishment vs consumption rates
  2. Monthly or weekly transaction trends and what they reflect about lab activity cycles
  3. The top 5 most frequently used items and their significance to diagnostic operations
  4. Items with unusually high or low usage patterns if identifiable from the data
  5. Supply chain or demand-planning implications of the observed patterns

If transaction data is unavailable or incomplete, state this explicitly and describe what
analysis would be possible with complete records. Use formal analytical language."""

    def _build_low_stock_prompt(self, facts: dict) -> str:
        s = facts["stock_health"]
        item_rows = "\n".join(
            f"  - {i.get('item_name','N/A')} | Category: {i.get('category','N/A')} | "
            f"Current: {i.get('quantity',0)} | Min Required: {i.get('min_stock',0)} | "
            f"Deficit: {i.get('deficit',0)}"
            for i in s["low_stock_details"]
        ) or "  - No low-stock items identified (or minimum quantities not configured)"
        return f"""You are a Veterinary Laboratory Inventory and Supply Chain Analyst writing the Low Stock & Stockout Risk section of a formal management report.

STOCK STATUS (thresholds sourced per-product from administrator-configured minimum quantities):
- Items at healthy stock levels:          {s['healthy_items']}
- Items below their minimum threshold:    {s['low_stock_items']}
- Items at critical levels (≤ {CRITICAL_STOCK_THRESHOLD} units): {s['critical_items']}
- Items completely out of stock:          {s['out_of_stock']}
- Overall stock health score:             {s['health_score']}% — {s['health_status']}

TOP 10 CRITICAL LOW-STOCK ITEMS:
{item_rows}

Write 5–6 professional sentences covering:
  1. Overall stock adequacy for veterinary diagnostic laboratory operations
  2. Scale and severity of the low-stock and stockout situation
  3. Specific risk to diagnostic testing capability and antimicrobial susceptibility testing (AST)
  4. Items critical to biosafety and continuity of services that are at risk
  5. Recommended immediate restocking priorities

Use formal, risk-focused language appropriate for laboratory management.
Do NOT name items beyond those listed above."""

    def _build_expiry_prompt(self, facts: dict) -> str:
        e = facts["expiry"]
        exp_list = "\n".join(
            f"  - {i.get('item_name','N/A')} | Qty: {i.get('quantity',0)} {i.get('unit','')} "
            f"| Category: {i.get('category','N/A')} | Expired: {str(i.get('expiry_date','N/A'))[:10]}"
            for i in e["expired_items"]
        ) or "  - No expired items detected in the dataset"
        return f"""You are a Veterinary Laboratory Inventory and Supply Chain Analyst writing the Expired & Expiring Laboratory Supplies section of a formal management report.

EXPIRY STATUS:
- Currently expired items:           {e['expired_count']}
- Items expiring within 30 days:     {e['near_30_count']}
- Items expiring within 31–60 days:  {e['near_60_count']}
- Items expiring within 61–90 days:  {e['near_90_count']}
- Overall risk level:                {e['risk_level']}

SAMPLE OF EXPIRED ITEMS:
{exp_list}

Write 5–6 professional sentences covering:
  1. Total volume and operational significance of expired inventory
  2. Near-expiry risk profile across the 30/60/90-day horizon
  3. High-risk categories most affected (reagents, culture media, diagnostic kits,
     antibiotic susceptibility discs)
  4. Regulatory and biosafety compliance implications of retaining expired laboratory supplies
  5. Financial impact if cost data is available; state clearly if it is not
  6. Recommended corrective actions — disposal protocols, FIFO/FEFO stock rotation,
     automated expiry alert systems

Use formal regulatory and biosafety-oriented language. Do NOT fabricate cost figures."""

    def _build_executive_summary_prompt(self, facts: dict) -> str:
        o = facts["overview"]
        s = facts["stock_health"]
        e = facts["expiry"]
        r = facts["risk"]
        t = facts["transactions"]
        top_items = ", ".join(t["top_5_items"][:3]) if t["top_5_items"] else "not available"
        return f"""You are a Veterinary Laboratory Inventory and Supply Chain Analyst writing the Executive Summary of a formal management report for laboratory management and senior decision-makers.

REPORT SNAPSHOT — {o['analysis_date']}:
- Total inventory items:           {o['total_items']} across {o['total_categories']} categories
- Overall stock health:            {s['health_status']} ({s['health_score']}%)
- Items below minimum stock level: {s['low_stock_items']}
- Critical items (≤ {CRITICAL_STOCK_THRESHOLD} units):       {s['critical_items']}
- Out of stock:                    {s['out_of_stock']}
- Expired items:                   {e['expired_count']}
- Expiring within 30 days:         {e['near_30_count']}
- Expiring within 60 days:         {e['near_60_count']}
- Expiring within 90 days:         {e['near_90_count']}
- Overall risk level:              {r['overall_risk_level']} (score: {r['risk_score']})
- Most used items:                 {top_items}

Write a concise, high-impact executive summary of 6–8 sentences:
  1. Purpose and scope of this veterinary laboratory inventory assessment
  2. Overall inventory health and operational readiness
  3. CRITICAL ISSUES requiring immediate management attention
  4. IMMEDIATE ACTIONS required (expired item disposal, emergency restocking of
     diagnostic and AST reagents)
  5. SHORT-TERM recommendations (reorder automation, FIFO/FEFO rotation, supplier review)
  6. LONG-TERM recommendations (inventory management system, demand forecasting,
     regulatory compliance programme)
  7. Accountability statement and recommended next review date

Use authoritative executive-level language. Be direct about risks.
State assumptions where data is incomplete. Do NOT name specific items."""

    # ── appendices 
    def _generate_appendices(self, analysis: dict[str, Any]) -> dict[str, pd.DataFrame]:
        appendices: dict[str, pd.DataFrame] = {}
        builders = [
            ("A_expired_items",    "expired_items_detail",    self._df_expired),
            ("B_low_stock_items",  "low_stock_items_detail",  self._df_low_stock),
            ("C_near_expiry_30",   "near_expiry_30_detail",   self._df_near_expiry),
            ("D_near_expiry_60",   "near_expiry_60_detail",   self._df_near_expiry),
            ("E_near_expiry_90",   "near_expiry_90_detail",   self._df_near_expiry),
        ]
        for key, data_key, builder in builders:
            items = analysis.get(data_key, [])
            if items:
                appendices[key] = builder(items)
        return appendices

    def _df_expired(self, items: list) -> pd.DataFrame:
        rows = []
        for item in items:
            exp = item.get("expiry_date", "")
            if isinstance(exp, (datetime, pd.Timestamp)):
                exp = exp.date()
            rows.append({
                "Item Name":   item.get("item_name",  "N/A"),
                "Category":    item.get("category",   "N/A"),
                "Quantity":    item.get("quantity",   0),
                "Unit":        item.get("unit",       "N/A"),
                "Expiry Date": str(exp)[:10],
                "Location":    item.get("location",   "N/A"),
                "Action":      "Remove & Dispose per SOPs",
            })
        return pd.DataFrame(rows)

    def _df_low_stock(self, items: list) -> pd.DataFrame:
        rows = []
        for item in items:
            rows.append({
                "Item Name":    item.get("item_name",  "N/A"),
                "Category":     item.get("category",   "N/A"),
                "Current Stock":item.get("quantity",   0),
                "Unit":         item.get("unit",       "N/A"),
                "Min Required": item.get("min_stock",  "—"),
                "Deficit":      max(0, item.get("min_stock", 0) - item.get("quantity", 0))
                                if isinstance(item.get("min_stock"), (int, float)) else "—",
                "Location":     item.get("location",   "N/A"),
            })
        return pd.DataFrame(rows)

    def _df_near_expiry(self, items: list) -> pd.DataFrame:
        rows = []
        for item in items:
            exp = item.get("expiry_date", "")
            if isinstance(exp, (datetime, pd.Timestamp)):
                exp = exp.date()
            rows.append({
                "Item Name":  item.get("item_name", "N/A"),
                "Category":   item.get("category",  "N/A"),
                "Quantity":   item.get("quantity",  0),
                "Unit":       item.get("unit",      "N/A"),
                "Expiry Date":str(exp)[:10],
            })
        return pd.DataFrame(rows)

    # LLM call 
    def _call_llm(self, prompt: str) -> str:
        if not self._validate_prompt(prompt):
            return "Narrative unavailable: prompt validation failed."
        try:
            response = self.client.models.generate_content(
                model=self.model_id,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=self.temperature,
                    max_output_tokens=self.max_tokens,
                ),
            )
            return response.text
        except Exception as exc:
            logger.error("Gemini API call failed: %s", exc)
            raise

    @staticmethod
    def _validate_prompt(prompt: str) -> bool:
        for pattern in ("SELECT", "INSERT", "UPDATE", "DELETE", "DROP"):
            if pattern in prompt.upper():
                logger.warning("Blocked SQL pattern in prompt: %s", pattern)
                return False
        return True


# STAGE 5 — REPORT RENDERER

class ReportRenderer:
    """
    Build a .docx veterinary laboratory inventory report.

    """

    NARRATIVE_SECTIONS = {
        "5_executive_summary":     "Executive Summary",
        "1_inventory_overview":    "1. Inventory Overview",
        "2_transaction_analysis":  "2. Transaction Analysis",
        "3_low_stock_risk":        "3. Low Stock & Stockout Risk",
        "4_expiry_analysis":       "4. Expired & Expiring Laboratory Supplies",
    }

    APPENDIX_HEADINGS = {
        "A_expired_items":   ("Appendix A — Expired Items",             "BF0000"),
        "B_low_stock_items": ("Appendix B — Low Stock Items",           "C55A11"),
        "C_near_expiry_30":  ("Appendix C — Items Expiring ≤ 30 Days",  "CC4400"),
        "D_near_expiry_60":  ("Appendix D — Items Expiring ≤ 60 Days",  "CC7700"),
        "E_near_expiry_90":  ("Appendix E — Items Expiring ≤ 90 Days",  "AA9900"),
    }

    # ── public entry-point 
    def render(
        self,
        analysis:           dict,
        insights:           dict,
        report_date:        str,
        template_bytes:     bytes | None = None,
        header_image_bytes: bytes | None = None,
    ) -> bytes:
        doc = Document(io.BytesIO(template_bytes)) if template_bytes else Document()

        if template_bytes:
            for element in list(doc.element.body):
                doc.element.body.remove(element)

        self._apply_styles(doc)         # Times New Roman 12pt
        self._apply_page_margins(doc)   # 0.75" left/right margins

        appendices = insights.pop("appendices", {})

        # ── Body image header (change to _add_running_header_image for repeating header)
        self._add_header_image(doc, header_image_bytes)

        self._add_title(doc, report_date)
        self._add_summary_table(doc, analysis)
        self._add_insights(doc, insights)
        self._add_appendices(doc, appendices)
        self._add_footer(doc)

        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()

    def _apply_page_margins(self, doc: Document):
        for section in doc.sections:
            section.left_margin   = Inches(0.75)   # ← left margin
            section.right_margin  = Inches(0.75)   # ← right margin
            section.top_margin    = Inches(1.0)
            section.bottom_margin = Inches(1.0)


    def _apply_styles(self, doc: Document):
        style           = doc.styles["Normal"]
        style.font.name = "Times New Roman"   # ← font name
        style.font.size = Pt(12)              # ← font size

        for heading_style in ["Heading 1", "Heading 2", "Heading 3"]:
            try:
                h = doc.styles[heading_style]
                h.font.name = "Times New Roman"
            except KeyError:
                pass

 
    # HEADER IMAGE — body placement (once, top of document)
    # width=Inches(6.5) fills content area with 0.75" margins on US Letter
    def _add_header_image(self, doc: Document, image_bytes: bytes | None):
        if not image_bytes:
            return
        para           = doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run            = para.add_run()
        run.add_picture(io.BytesIO(image_bytes), width=Inches(6.5))  # ← adjust width here


    # RUNNING HEADER IMAGE — repeats on every page
    # Swap the _add_header_image call in render() for this to use it

    def _add_running_header_image(self, doc: Document, image_bytes: bytes | None):
        if not image_bytes:
            return
        for section in doc.sections:
            section.different_first_page_header_footer = False
            header = section.header
            header.is_linked_to_previous = False
            para   = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run    = para.add_run()
            run.add_picture(io.BytesIO(image_bytes), width=Inches(6.5))  # ← adjust width here

    # DOCUMENT BODY BUILDERS

    def _add_title(self, doc: Document, report_date: str):
        title           = doc.add_heading("NFSL Inventory Report", level=0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        sub             = doc.add_paragraph(f"Date Generated: {report_date}")
        sub.alignment   = WD_ALIGN_PARAGRAPH.CENTER
        sub.runs[0].font.color.rgb = RGBColor(0x60, 0x60, 0x60)
        sub.runs[0].font.italic    = True
        doc.add_paragraph()

    def _add_summary_table(self, doc: Document, analysis: dict):
        doc.add_heading("Inventory Summary Dashboard", level=1)
        health   = analysis.get("stock_health_metrics", {})
        risk     = analysis.get("risk_assessment",      {})
        date_r   = analysis.get("date_range",           {})
        value    = analysis.get("total_inventory_value")
        value_str = f"${value:,.2f}" if isinstance(value, (int, float)) else "N/A"

        data = [
            ("Total Unique Items",              str(analysis.get("total_items", 0))),
            ("Total Quantity on Hand",           str(analysis.get("total_quantity_on_hand", 0))),
            ("Total Inventory Value",            value_str),
            ("Number of Categories",             str(analysis.get("total_categories", 0))),
            ("Transaction Date Range",
             f"{date_r.get('start','N/A')} – {date_r.get('end','N/A')}"),
            ("Overall Health Status",            health.get("health_status", "—")),
            ("Health Score",                     f"{health.get('health_score', 0)}%"),
            ("Healthy Items",                    str(health.get("healthy_items", 0))),
            ("Low Stock Items",                  str(health.get("low_stock_items", 0))),
            (f"Critical Items (≤ {CRITICAL_STOCK_THRESHOLD} units)",
             str(health.get("critical_items", 0))),
            ("Out of Stock",                     str(health.get("out_of_stock_items", 0))),
            ("Overall Risk Level",               risk.get("overall_risk_level", "—")),
            ("Expired Items",                    str(risk.get("expired_items_count", 0))),
            ("Expiring ≤ 30 Days",               str(risk.get("near_expiry_count", 0))),
            ("Expiring ≤ 60 Days",               str(risk.get("expiring_60_days", 0))),
            ("Expiring ≤ 90 Days",               str(risk.get("expiring_90_days", 0))),
        ]

        table = doc.add_table(rows=1, cols=2)
        table.style = "Table Grid"
        hdr = table.rows[0].cells
        for cell, text in zip(hdr, ["Metric", "Value"]):
            cell.text = text
            cell.paragraphs[0].runs[0].bold = True
            self._shade_cell(cell, "1F5C8B")
            cell.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

        for label, value in data:
            row         = table.add_row().cells
            row[0].text = label
            row[1].text = value

        doc.add_paragraph()

    def _add_insights(self, doc: Document, insights: dict):
        doc.add_heading("Analysis & Findings", level=1)
        for key, title in self.NARRATIVE_SECTIONS.items():
            text = insights.get(key, "")
            if not text:
                continue
            doc.add_heading(title, level=2)
            doc.add_paragraph(text)

    def _add_appendices(self, doc: Document, appendices: dict):
        if not appendices:
            return
        doc.add_heading("Appendices", level=1)
        for key, df in appendices.items():
            if df.empty:
                continue
            heading_text, header_color = self.APPENDIX_HEADINGS.get(
                key, (key.replace("_", " ").title(), "444444")
            )
            doc.add_heading(heading_text, level=2)
            cols  = list(df.columns)
            table = doc.add_table(rows=1, cols=len(cols))
            table.style = "Table Grid"

            hdr = table.rows[0].cells
            for cell, col in zip(hdr, cols):
                cell.text = col
                cell.paragraphs[0].runs[0].bold = True
                self._shade_cell(cell, header_color)
                cell.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

            for _, row_data in df.iterrows():
                row = table.add_row().cells
                for cell, col in zip(row, cols):
                    cell.text = str(row_data[col])

            doc.add_paragraph()

    def _add_footer(self, doc: Document):
        para            = doc.add_paragraph("— End of Report —")
        para.alignment  = WD_ALIGN_PARAGRAPH.CENTER
        run             = para.runs[0]
        run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)
        run.font.italic    = True

    @staticmethod
    def _shade_cell(cell, hex_color: str):
        tc_pr = cell._tc.get_or_add_tcPr()
        shd   = OxmlElement("w:shd")
        shd.set(qn("w:val"),   "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"),  hex_color)
        tc_pr.append(shd)



# PIPELINE ORCHESTRATOR

class InventoryReportPipeline:
    """
    Orchestrates all pipeline stages end-to-end.

    db_session (optional): a SQLAlchemy session used to load per-product
    MinimumQuantity values from the Products table.  If None, only thresholds
    present in the uploaded file's min_stock column are used; products without
    a configured threshold are excluded from low-stock analysis.
    """

    def __init__(
        self,
        google_api_key: str   | None = None,
        db_session              = None,
    ):
        self.ingestion  = DataIngestion()
        self.validator  = SchemaValidator()
        self.analysis   = InventoryAnalysis()
        self.insights   = InsightGenerator(api_key=google_api_key)
        self.renderer   = ReportRenderer()
        self.db_session = db_session

    def run(
        self,
        inventory_bytes:    bytes,
        inventory_filename: str,
        template_bytes:     bytes | None = None,
        header_image_bytes: bytes | None = None,
    ) -> bytes:
        logger.info("=== Pipeline start ===")

        # 1. Ingest
        df = self.ingestion.load(io.BytesIO(inventory_bytes), filename=inventory_filename)

        # 2. Fetch per-product thresholds from DB (Products.MinimumQuantity)
        db_thresholds = fetch_product_thresholds(self.db_session)
        if db_thresholds:
            logger.info("Loaded %d product thresholds from DB", len(db_thresholds))
        else:
            logger.info("No DB thresholds loaded — using file min_stock column only")

        # 3. Normalise (merges DB thresholds into min_stock column)
        df = self.ingestion.normalize_columns(df, db_thresholds=db_thresholds)

        # 4. Validate
        validation = self.validator.validate(df)
        if not validation["valid"]:
            raise ValueError(f"Validation failed: {validation['errors']}")
        for w in validation["warnings"]:
            logger.warning(w)
        logger.info("Validation OK — %d records", validation["records_validated"])

        # 5. Analyse
        analysis = self.analysis.analyze(df)
        logger.info(
            "Analysis done — health=%s  risk=%s",
            analysis["stock_health_metrics"]["health_status"],
            analysis["risk_assessment"]["overall_risk_level"],
        )

        # 6. Generate insights
        narrative = self.insights.generate(df, analysis)
        logger.info("Insights generated — %d sections", len(narrative))

        # 7. Render
        report_date = datetime.now().strftime("%B %d, %Y")
        doc_bytes   = self.renderer.render(
            analysis           = analysis,
            insights           = narrative,
            report_date        = report_date,
            template_bytes     = template_bytes,
            header_image_bytes = header_image_bytes,
        )
        logger.info("=== Pipeline complete ===")
        return doc_bytes



# FLASK BLUEPRINT

inventory_bp = Blueprint("inventory", __name__)

ALLOWED_INVENTORY_EXTENSIONS = {".csv", ".xlsx", ".xls"}
ALLOWED_IMAGE_EXTENSIONS     = {".png", ".jpg", ".jpeg"}


@inventory_bp.post("/report")
def generate_report():
    """
    Generate a veterinary laboratory inventory report (.docx).
    Header is loaded from a Word template on the server.
    """
    # ── Validate required upload ───────────────────────────────────────────────
    if "inventory_file" not in request.files:
        return jsonify({"error": "inventory_file is required"}), 400

    inv_file = request.files["inventory_file"]
    if not inv_file.filename:
        return jsonify({"error": "inventory_file has no filename"}), 400

    inv_ext = Path(inv_file.filename).suffix.lower()
    if inv_ext not in ALLOWED_INVENTORY_EXTENSIONS:
        return jsonify({"error": f"inventory_file must be one of {ALLOWED_INVENTORY_EXTENSIONS}"}), 400

    # ── Read inventory bytes ───────────────────────────────────────────────────
    inventory_bytes = inv_file.read()
    output_filename = request.form.get("output_filename", "vet_lab_inventory_report.docx")

    # ── Load Word template with header from server ─────────────────────────────
    TEMPLATE_PATH = "static/files/NFSL_Header.docx"  
    try:
        with open(TEMPLATE_PATH, "rb") as f:
            template_bytes = f.read()
    except FileNotFoundError:
        logger.warning("Template not found at %s — report will have no header", TEMPLATE_PATH)
        template_bytes = None

    # ── Open DB session to load per-product MinimumQuantity thresholds ─────────
    db_session = None
    try:
        from models import SessionLocal
        db_session = SessionLocal()
    except Exception as exc:
        logger.warning("Could not open DB session for threshold lookup: %s", exc)

    # ── Run pipeline ───────────────────────────────────────────────────────────
    try:
        pipeline  = InventoryReportPipeline(db_session=db_session)
        doc_bytes = pipeline.run(
            inventory_bytes    = inventory_bytes,
            inventory_filename = inv_file.filename,
            template_bytes     = template_bytes,
            header_image_bytes = None,  # not needed, Word template handles the header
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except Exception as exc:
        logger.exception("Pipeline error")
        return jsonify({"error": f"Pipeline error: {exc}"}), 500
    finally:
        if db_session:
            db_session.close()

    # ── Stream .docx back ──────────────────────────────────────────────────────
    safe_name = re.sub(r"[^\w\-.]", "_", output_filename)
    if not safe_name.endswith(".docx"):
        safe_name += ".docx"

    return Response(
        doc_bytes,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )

@inventory_bp.get("/health")
def health():
    """Quick liveness check."""
    return jsonify({"status": "ok", "timestamp": datetime.now().isoformat()})


if __name__ == "__main__":
    _app = Flask(__name__)
    _app.register_blueprint(inventory_bp, url_prefix="/inventory")
    _app.run(host="0.0.0.0", port=8000, debug=True)