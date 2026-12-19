import json
import time
from datetime import date
import pandas as pd
import streamlit as st
from supabase import create_client

st.set_page_config(page_title="Church Finance Agent", layout="wide")

INCOME_CATEGORIES = [
    "Tithes",
    "Offerings",
    "Thanksgiving",
    "Special Offering",
    "Donations",
]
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
HIGH_EXPENSE_THRESHOLD = 200_000.0  # NGN rule-based flag for testing


def get_supabase():
    client = create_client(
        st.secrets["SUPABASE_URL"],
        st.secrets["SUPABASE_ANON_KEY"],
    )
    session = st.session_state.get("auth_session")
    if session is not None:
        access_token = getattr(session, "access_token", None)
        refresh_token = getattr(session, "refresh_token", None)
        if access_token and refresh_token:
            try:
                client.auth.set_session(access_token, refresh_token)
            except Exception:
                client.postgrest.auth(access_token)
        elif access_token:
            client.postgrest.auth(access_token)
    return client


def detect_ai_provider() -> str | None:
    if "GEMINI_API_KEY" in st.secrets and st.secrets["GEMINI_API_KEY"]:
        return "gemini"
    if "GROQ_API_KEY" in st.secrets and st.secrets["GROQ_API_KEY"]:
        return "groq"
    if "OPENAI_API_KEY" in st.secrets and st.secrets["OPENAI_API_KEY"]:
        return "openai"
    return None


def _parse_transactions_json(raw_text: str) -> list[dict]:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    data = json.loads(cleaned)
    items = data.get("transactions", []) if isinstance(data, dict) else []
    return items if isinstance(items, list) else []


def _call_with_retry(fn, max_retries: int = 3):
    for attempt in range(max_retries):
        try:
            return fn()
        except Exception as exc:
            msg = str(exc)
            is_transient = any(code in msg for code in ("429", "503", "UNAVAILABLE", "rate_limit"))
            if is_transient and attempt < max_retries - 1:
                time.sleep(2 ** (attempt + 1))
                continue
            raise


def extract_transactions_with_ai(report_text: str, provider: str) -> list[dict]:
    """AI reads text and extracts transaction fields only. No arithmetic is done here."""
    clipped = report_text[:4000]
    instructions = (
        "Extract church financial transactions from the weekly report text. "
        "Do NOT calculate totals, balances, or percentages. "
        "Use null if tx_date, entry_type, or amount is missing or unclear. "
        f"Allowed categories: {ALL_CATEGORIES}."
    )

    if provider == "gemini":
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
        response_schema = {
            "type": "OBJECT",
            "properties": {
                "transactions": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "tx_date": {"type": "STRING", "nullable": True},
                            "entry_type": {
                                "type": "STRING",
                                "enum": ["income", "expense"],
                                "nullable": True,
                            },
                            "category": {"type": "STRING", "enum": ALL_CATEGORIES},
                            "description": {"type": "STRING"},
                            "amount": {"type": "NUMBER", "nullable": True},
                        },
                        "required": [
                            "tx_date",
                            "entry_type",
                            "category",
                            "description",
                            "amount",
                        ],
                    },
                }
            },
            "required": ["transactions"],
        }

        def _run():
            return client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=f"{instructions}\n\nReport:\n{clipped}",
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=response_schema,
                    temperature=0,
                    max_output_tokens=1200,
                ),
            )

        resp = _call_with_retry(_run)
        return _parse_transactions_json(resp.text or "{}")

    from openai import OpenAI

    if provider == "groq":
        client = OpenAI(
            api_key=st.secrets["GROQ_API_KEY"],
            base_url="[https://api.groq.com/openai/v1](https://api.groq.com/openai/v1)",
        )
        model_name = "openai/gpt-oss-20b"
    else:
        client = OpenAI(api_key=st.secrets["OPENAI_API_KEY"])
        model_name = "gpt-4o-mini"

    json_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "transactions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "tx_date": {"type": ["string", "null"]},
                        "entry_type": {
                            "type": ["string", "null"],
                            "enum": ["income", "expense", None],
                        },
                        "category": {"type": "string", "enum": ALL_CATEGORIES},
                        "description": {"type": "string"},
                        "amount": {"type": ["number", "null"]},
                    },
                    "required": [
                        "tx_date",
                        "entry_type",
                        "category",
                        "description",
                        "amount",
                    ],
                },
            }
        },
        "required": ["transactions"],
    }

    def _run():
        return client.chat.completions.create(
            model=model_name,
            temperature=0,
            max_tokens=1200,
            messages=[
                {"role": "system", "content": instructions},
                {"role": "user", "content": clipped},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "extracted_transactions",
                    "schema": json_schema,
                    "strict": True,
                },
            },
        )

    resp = _call_with_retry(_run)
    content = resp.choices[0].message.content if resp.choices else "{}"
    return _parse_transactions_json(content or "{}")


def validate_and_flag_in_python(raw_items: list[dict]) -> pd.DataFrame:
    """Deterministic validation, category check, and rule-based anomaly flags."""
    rows = []
    seen = set()

    for item in raw_items:
        flags = []
        tx_date_raw = item.get("tx_date")
        entry_type = item.get("entry_type")
        category = (
            item.get("category") if item.get("category") in ALL_CATEGORIES else "Other"
        )
        desc = (item.get("description") or "").strip()
        amt_raw = item.get("amount")

        try:
            tx_date = date.fromisoformat(str(tx_date_raw)).isoformat() if tx_date_raw else None
        except ValueError:
            tx_date = None

        if not tx_date:
            flags.append("missing_date")
            tx_date = date.today().isoformat()

        if entry_type not in ("income", "expense"):
            flags.append("missing_type")
            entry_type = "expense" if category in EXPENSE_CATEGORIES else "income"

        try:
            amount = float(amt_raw) if amt_raw is not None else None
        except (TypeError, ValueError):
            amount = None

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
    """All arithmetic runs deterministically in Python."""
    if df.empty:
        return 0.0, 0.0, 0.0
    approved = df[df["approve"] == True]
    income_total = float(approved[approved["entry_type"] == "income"]["amount"].sum())
    expense_total = float(approved[approved["entry_type"] == "expense"]["amount"].sum())
    return (
        round(income_total, 2),
        round(expense_total, 2),
        round(income_total - expense_total, 2),
    )


# --- Supabase & Auth Gate ---
try:
    sb = get_supabase()
except KeyError as exc:
    st.error(f"Missing required secret in .streamlit/secrets.toml or Cloud Secrets: {exc}")
    st.stop()

if "auth_session" not in st.session_state:
    st.session_state.auth_session = None

st.title("Church Finance Agent")
st.caption(
    "Paste a weekly report -> AI extracts fields -> Python checks & flags -> "
    "Officer approves -> Save to Supabase."
)

provider = detect_ai_provider()
if provider is None:
    st.warning(
        "No AI key found in secrets. Add GEMINI_API_KEY, GROQ_API_KEY, or OPENAI_API_KEY."
    )
    st.stop()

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
    st.write(f"AI extractor: **{provider}**")
    if st.button("Sign Out"):
        sb.auth.sign_out()
        st.session_state.auth_session = None
        st.session_state.pop("review_df", None)
        st.rerun()

# --- Main Workflow ---
sample_report = (
    "Sunday 14 Dec 2026: Offering 45500, Tithes 120000, Thanksgiving 15000. "
    "Expenses: Diesel for gen 30000, Church bus fuel 25000, Communion bread 10000, "
    "Salaries 105000, Diesel for gen 30000."
)
raw_text = st.text_area(
    "Paste weekly report (synthetic/demo data only)",
    value=sample_report,
    height=130,
)

if st.button("Extract & Check Transactions"):
    try:
        with st.spinner(f"Extracting fields with {provider}..."):
            extracted = extract_transactions_with_ai(raw_text, provider)
        st.session_state["review_df"] = validate_and_flag_in_python(extracted)
    except Exception as exc:
        st.error(f"Extraction failed: {exc}")

review_df = st.session_state.get("review_df")
if review_df is not None and not review_df.empty:
    st.subheader("Review & Approval Queue")
    edited_df = st.data_editor(
        review_df,
       column_config={
            "approve": st.column_config.CheckboxColumn("Approve"),
            "entry_type": st.column_config.SelectboxColumn("Type", options=["income", "expense"]),
            "category": st.column_config.SelectboxColumn("Category", options=ALL_CATEGORIES),
            "amount": st.column_config.NumberColumn("Amount", min_value=0.0, step=100.0),
        },
        use_container_width=True,
        hide_index=True,
    )

    total_inc, total_exp, net_bal = compute_summary(edited_df)
    c1, c2, c3 = st.columns(3)
    c1.metric("Approved Income", f"{total_inc:,.2f}")
    c2.metric("Approved Expense", f"{total_exp:,.2f}")
    c3.metric("Net Balance", f"{net_bal:,.2f}")

    if st.button("Save Approved Report to Supabase"):
        try:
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
                reasons = [
                    x.strip() for x in str(r["flag_reasons"]).split(",") if x.strip()
                ]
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
        except Exception as exc:
            st.error(f"Save failed: {exc}")
