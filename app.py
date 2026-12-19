import json
from datetime import date
import pandas as pd
import streamlit as st
from openai import OpenAI
from supabase import create_client

st.set_page_config(page_title="Church Finance Agent", layout="wide")

INCOME_CATEGORIES = ["Tithes", "Offerings", "Thanksgiving", "Special Offering", "Donations"]
EXPENSE_CATEGORIES = [
    "Rent",
    "Salaries & Allowances",
    "Utilities & Generator",
    "Transport & Bus Fuel",
    "Outreach & Welfare",
    "Equipment & Maintenance",
    "Other",
]
ALL_CATEGORIES = INCOME_CATEGORIES + EXPENSE_CATEGORIES
HIGH_EXPENSE_THRESHOLD = 200_000.0  # NGN rule-based flag for demo testing


def get_supabase():
    url = st.secrets["SUPABASE_URL"]
    key = st.secrets["SUPABASE_ANON_KEY"]
    return create_client(url, key)


def extract_transactions_with_ai(report_text: str) -> list[dict]:
    """AI reads text and extracts fields only. No arithmetic is performed here."""
    client = OpenAI(api_key=st.secrets["OPENAI_API_KEY"])

    schema = {
        "type": "object",
        "properties": {
            "transactions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "tx_date": {"type": ["string", "null"], "description": "YYYY-MM-DD or null"},
                        "entry_type": {"type": ["string", "null"], "enum": ["income", "expense", None]},
                        "category": {"type": "string", "enum": ALL_CATEGORIES},
                        "description": {"type": "string"},
                        "amount": {"type": ["number", "null"]},
                    },
                    "required": ["tx_date", "entry_type", "category", "description", "amount"],
                },
            }
        },
        "required": ["transactions"],
        "additionalProperties": False,
    }

    response = client.responses.create(
        model="gpt-4o-mini",
        max_output_tokens=1200,
        instructions=(
            "Extract church financial transactions from the weekly report text. "
            "Do not calculate totals or percentages. If date, type, or amount is missing or unclear, use null."
        ),
        input=report_text[:4000],
        text={
            "format": {
                "type": "json_schema",
                "name": "extracted_transactions",
                "schema": schema,
                "strict": True,
            }
        },
    )
    payload = json.loads(response.output_text)
    return payload.get("transactions", [])


def validate_and_flag_in_python(raw_items: list[dict]) -> pd.DataFrame:
    """Deterministic validation, category normalization, totals, and rule-based flags."""
    rows = []
    seen = set()

    for item in raw_items:
        flags = []
        tx_date = item.get("tx_date")
        entry_type = item.get("entry_type")
        category = item.get("category") if item.get("category") in ALL_CATEGORIES else "Other"
        desc = (item.get("description") or "").strip()
        amt_raw = item.get("amount")

        try:
            amount = float(amt_raw) if amt_raw is not None else None
        except (TypeError, ValueError):
            amount = None

        if not tx_date:
            flags.append("missing_date")
            tx_date = date.today().isoformat()

        if entry_type not in ("income", "expense"):
            flags.append("missing_type")
            entry_type = "expense" if category in EXPENSE_CATEGORIES else "income"

        if amount is None or amount <= 0:
            flags.append("missing_or_invalid_amount")
            amount = 0.0

        if entry_type == "expense" and amount >= HIGH_EXPENSE_THRESHOLD:
            flags.append("high_amount")

        dup_key = (tx_date, entry_type, round(amount, 2), desc.lower())
        if amount > 0 and dup_key in seen:
            flags.append("possible_duplicate")
        seen.add(dup_key)

        rows.append(
            {
                "approve": len(flags) == 0,
                "tx_date": tx_date,
                "entry_type": entry_type,
                "category": category,
                "description": desc or "Untitled entry",
                "amount": round(amount, 2),
                "flagged": len(flags) > 0,
                "flag_reasons": ", ".join(flags),
            }
        )

    return pd.DataFrame(rows)


def compute_summary(df: pd.DataFrame) -> tuple[float, float, float]:
    if df.empty:
        return 0.0, 0.0, 0.0
    approved_df = df[df["approve"] == True]
    inc = float(approved_df[approved_df["entry_type"] == "income"]["amount"].sum())
    exp = float(approved_df[approved_df["entry_type"] == "expense"]["amount"].sum())
    return round(inc, 2), round(exp, 2), round(inc - exp, 2)


# --- Auth Gate ---
sb = get_supabase()
if "auth_session" not in st.session_state:
    st.session_state.auth_session = None

st.title("Church Finance Agent")
st.caption("Paste a weekly report → AI extracts items → Python checks & flags → Officer approves → Save to Supabase.")

if st.session_state.auth_session is None:
    st.subheader("Finance Officer Sign In")
    with st.form("login_form"):
        email = st.text_input("Officer Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In")
    if submitted:
        try:
            res = sb.auth.sign_in_with_password({"email": email, "password": password})
            st.session_state.auth_session = res.session
            st.rerun()
        except Exception as exc:
            st.error(f"Sign-in failed: {exc}")
    st.stop()

user = st.session_state.auth_session.user
with st.sidebar:
    st.write(f"Signed in: **{user.email}**")
    if st.button("Sign Out"):
        sb.auth.sign_out()
        st.session_state.auth_session = None
        st.rerun()

# --- Main Workflow ---
sample_report = (
    "Sunday 14 Dec 2026: Offering ₦45,500, Tithes ₦120,000, Thanksgiving ₦15,000. "
    "Expenses: Diesel for gen ₦30,000, Church bus fuel ₦25,000, Communion bread ₦10,000, "
    "Salaries ₦105,000. Diesel for gen ₦30,000."
)
raw_text = st.text_area("Paste weekly report (synthetic/demo data only)", value=sample_report, height=130)

if st.button("Extract & Check Transactions"):
    with st.spinner("Extracting items with AI..."):
        extracted = extract_transactions_with_ai(raw_text)
    st.session_state["review_df"] = validate_and_flag_in_python(extracted)

review_df = st.session_state.get("review_df")
if review_df is not None and not review_df.empty:
    st.subheader("Review & Approval Queue")
    edited_df = st.data_editor(
        review_df,
        column_config={
            "approve": st.column_config.CheckboxColumn("Approve"),
            "entry_type": st.column_config.SelectColumn("Type", options=["income", "expense"]),
            "category": st.column_config.SelectColumn("Category", options=ALL_CATEGORIES),
            "amount": st.column_config.NumberColumn("Amount (₦)", min_value=0.0, step=100.0),
        },
        use_container_width=True,
        hide_index=True,
    )

    total_inc, total_exp, net_bal = compute_summary(edited_df)
    c1, c2, c3 = st.columns(3)
    c1.metric("Approved Income (₦)", f"{total_inc:,.2f}")
    c2.metric("Approved Expense (₦)", f"{total_exp:,.2f}")
    c3.metric("Net Balance (₦)", f"{net_bal:,.2f}")

    if st.button("Save Approved Report to Supabase"):
        report_res = (
            sb.table("weekly_reports")
            .insert(
                {
                    "submitted_by": user.id,
                    "raw_text": raw_text,
                    "total_income": total_inc,
                    "total_expense": total_exp,
                    "net_balance": net_bal,
                }
            )
            .execute()
        )
        report_id = report_res.data[0]["id"]

        tx_rows = []
        for _, r in edited_df.iterrows():
            reasons = [x.strip() for x in str(r["flag_reasons"]).split(",") if x.strip()]
            tx_rows.append(
                {
                    "report_id": report_id,
                    "tx_date": str(r["tx_date"]),
                    "entry_type": r["entry_type"],
                    "category": r["category"],
                    "description": r["description"],
                    "amount": float(r["amount"]),
                    "flagged": bool(r["flagged"]),
                    "flag_reasons": reasons,
                    "status": "approved" if bool(r["approve"]) else "rejected",
                    "reviewed_by": user.id,
                }
            )

        sb.table("transactions").insert(tx_rows).execute()
        st.success("Saved weekly report and reviewed transactions to Supabase.")
