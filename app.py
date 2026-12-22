import json
import os
import re
import time
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st
from supabase import Client, create_client

st.set_page_config(
    page_title="Church Finance Agent",
    page_icon="⛪",
    layout="wide",
)

INCOME_CATEGORIES = [
    "Tithes",
    "Offerings",
    "Thanksgiving",
    "Special Offering",
    "Donations",
    "Other Income",
]

EXPENSE_CATEGORIES = [
    "Utilities & Generator",
    "Transport & Bus Fuel",
    "Salaries & Allowances",
    "Rent",
    "Outreach & Welfare",
    "Equipment & Maintenance",
    "Other Expense",
]

ALL_CATEGORIES = INCOME_CATEGORIES + EXPENSE_CATEGORIES
HIGH_EXPENSE_THRESHOLD = 200_000.0

SAMPLE_CSV_TEMPLATE = """tx_date,entry_type,category,description,amount
2026-11-01,income,Tithes,Sunday tithes batch,145000
2026-11-01,income,Offerings,Main service offering,52000
2026-11-01,expense,Utilities & Generator,Diesel for backup generator,32000
2026-11-01,expense,Transport & Bus Fuel,Church bus fuel,24000
"""


def _get_secret(key: str, default: Optional[str] = None) -> Optional[str]:
    try:
        if key in st.secrets and st.secrets[key]:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    val = os.getenv(key)
    return val.strip() if val else default


def detect_ai_provider() -> Optional[str]:
    if _get_secret("GEMINI_API_KEY"):
        return "gemini"
    if _get_secret("GROQ_API_KEY"):
        return "groq"
    if _get_secret("OPENAI_API_KEY"):
        return "openai"
    return None


def get_supabase() -> Client:
    url = _get_secret("SUPABASE_URL")
    key = _get_secret("SUPABASE_ANON_KEY")
    if not url or not key:
        raise RuntimeError("Missing SUPABASE_URL or SUPABASE_ANON_KEY in Streamlit Secrets.")

    client = create_client(url, key)
    session = st.session_state.get("auth_session")
    if session is not None:
        try:
            # renews the login if it has expired
            res = client.auth.set_session(session.access_token, session.refresh_token)
            st.session_state["auth_session"] = res.session
            client.postgrest.auth(res.session.access_token)
        except Exception:
            # could not renew, so ask the officer to sign in again
            st.session_state["auth_session"] = None
            st.rerun()
    return client


def _extract_json_array(raw_text: str) -> List[Dict[str, Any]]:
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\[[\s\S]*\]", cleaned)
        if not match:
            raise ValueError("Model response did not contain a valid JSON array.")
        parsed = json.loads(match.group(0))

    if isinstance(parsed, dict) and isinstance(parsed.get("transactions"), list):
        return parsed["transactions"]
    if not isinstance(parsed, list):
        raise ValueError("Expected a JSON array of transaction objects.")
    return parsed


def extract_transactions_with_ai(report_text: str, provider: str) -> List[Dict[str, Any]]:
    system_prompt = (
        "You are a financial document parser for a church finance office. "
        "Extract each income or expense line item from the report text into a JSON array. "
        "Do NOT calculate totals or balances. "
        "Each object must have keys: tx_date (YYYY-MM-DD or null), "
        "entry_type ('income' or 'expense'), category (one of "
        + ", ".join(ALL_CATEGORIES)
        + "), description (short string), amount (number or null). "
        "Return ONLY valid JSON."
    )

    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            if provider == "gemini":
                from google import genai

                client = genai.Client(api_key=_get_secret("GEMINI_API_KEY"))
                resp = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=f"{system_prompt}\n\nReport:\n{report_text}",
                )
                content = resp.text or "[]"
            elif provider == "groq":
                from openai import OpenAI

                client = OpenAI(
                    api_key=_get_secret("GROQ_API_KEY"),
                    base_url="https://api.groq.com/openai/v1",
                )
                resp = client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    temperature=0,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": report_text},
                    ],
                )
                content = resp.choices[0].message.content or "[]"
            elif provider == "openai":
                from openai import OpenAI

                client = OpenAI(api_key=_get_secret("OPENAI_API_KEY"))
                resp = client.chat.completions.create(
                    model="gpt-4o-mini",
                    temperature=0,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": report_text},
                    ],
                )
                content = resp.choices[0].message.content or "[]"
            else:
                raise RuntimeError(f"Unsupported AI provider: {provider}")

            return _extract_json_array(content)
        except Exception as exc:
            last_err = exc
            time.sleep(1.5 * (attempt + 1))

    raise RuntimeError(f"AI extraction failed after retries: {last_err}")


def _normalize_category(entry_type: str, category: Any) -> str:
    cat = str(category or "").strip()
    if cat in ALL_CATEGORIES:
        return cat
    lower = cat.lower()
    if entry_type == "income":
        if "tithe" in lower:
            return "Tithes"
        if "thanks" in lower:
            return "Thanksgiving"
        if "special" in lower:
            return "Special Offering"
        if "donat" in lower:
            return "Donations"
        if "offer" in lower:
            return "Offerings"
        return "Other Income"
    if any(k in lower for k in ("diesel", "gen", "util", "power", "nepa")):
        return "Utilities & Generator"
    if any(k in lower for k in ("bus", "fuel", "transport")):
        return "Transport & Bus Fuel"
    if any(k in lower for k in ("salar", "allow", "payroll")):
        return "Salaries & Allowances"
    if "rent" in lower:
        return "Rent"
    if any(k in lower for k in ("welfare", "outreach", "benevol")):
        return "Outreach & Welfare"
    if any(k in lower for k in ("equip", "maint", "repair")):
        return "Equipment & Maintenance"
    return "Other Expense"


def validate_and_flag_in_python(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    columns = [
        "approve",
        "tx_date",
        "entry_type",
        "category",
        "description",
        "amount",
        "flagged",
        "flag_reasons",
    ]
    if not rows:
        return pd.DataFrame(columns=columns)

    normalized: List[Dict[str, Any]] = []
    seen_keys: Dict[Tuple[str, str, float, str], int] = {}

    for raw in rows:
        reasons: List[str] = []

        raw_date = raw.get("tx_date")
        tx_date_str = "" if raw_date is None else str(raw_date).strip()
        if not tx_date_str or tx_date_str.lower() in {"none", "null", "nan", "nat"}:
            reasons.append("missing_date")
            tx_date_str = date.today().isoformat()

        entry_type = str(raw.get("entry_type") or "").strip().lower()
        if entry_type not in {"income", "expense"}:
            reasons.append("missing_type")
            entry_type = "expense"

        category = _normalize_category(entry_type, raw.get("category"))
        description = str(raw.get("description") or "").strip() or "Untitled item"

        amount_num = pd.to_numeric(raw.get("amount"), errors="coerce")
        if pd.isna(amount_num) or float(amount_num) <= 0:
            reasons.append("missing_or_invalid_amount")
            amount_val = 0.0
        else:
            amount_val = round(float(amount_num), 2)

        if entry_type == "expense" and amount_val >= HIGH_EXPENSE_THRESHOLD:
            reasons.append("high_amount")

        dup_key = (tx_date_str, entry_type, amount_val, description.lower())
        if amount_val > 0 and dup_key in seen_keys:
            reasons.append("possible_duplicate")
        else:
            seen_keys[dup_key] = 1

        flagged = len(reasons) > 0
        normalized.append(
            {
                "approve": not flagged,
                "tx_date": tx_date_str,
                "entry_type": entry_type,
                "category": category,
                "description": description,
                "amount": amount_val,
                "flagged": flagged,
                "flag_reasons": ", ".join(reasons),
            }
        )

    return pd.DataFrame(normalized, columns=columns)


def compute_summary(df: pd.DataFrame) -> Tuple[float, float, float]:
    if df is None or df.empty:
        return 0.0, 0.0, 0.0
    work = df.copy()
    if "approve" in work.columns:
        work = work[work["approve"].fillna(False).astype(bool)]
    if work.empty:
        return 0.0, 0.0, 0.0

    amounts = pd.to_numeric(work["amount"], errors="coerce").fillna(0.0)
    income = float(amounts[work["entry_type"] == "income"].sum())
    expense = float(amounts[work["entry_type"] == "expense"].sum())
    return round(income, 2), round(expense, 2), round(income - expense, 2)


def _save_report_and_transactions(
    sb: Client,
    user_id: str,
    raw_text: str,
    edited_df: pd.DataFrame,
    source_label: str = "agent",
) -> int:
    session = st.session_state.get("auth_session")
    if session and getattr(session, "access_token", None):
        sb.postgrest.auth(session.access_token)

    total_inc, total_exp, net_bal = compute_summary(edited_df)

    report_res = (
        sb.table("weekly_reports")
        .insert(
            {
                "submitted_by": user_id,
                "raw_text": f"[{source_label}] {raw_text}" if source_label != "agent" else raw_text,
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
        reasons = [x.strip() for x in str(r.get("flag_reasons", "")).split(",") if x.strip()]
        tx_rows.append(
            {
                "report_id": report_id,
                "tx_date": str(r["tx_date"]),
                "entry_type": r["entry_type"],
                "category": r["category"],
                "description": r["description"],
                "amount": float(pd.to_numeric(r["amount"], errors="coerce") or 0.0),
                "flagged": bool(r.get("flagged", False)),
                "flag_reasons": reasons,
                "status": "approved" if bool(r.get("approve", False)) else "rejected",
                "reviewed_by": user_id,
            }
        )

    if tx_rows:
        sb.table("transactions").insert(tx_rows).execute()
    return report_id


def load_ledger_data(sb: Client, limit: int = 200) -> Tuple[pd.DataFrame, pd.DataFrame]:
    reports_resp = (
        sb.table("weekly_reports")
        .select("id, created_at, total_income, total_expense, net_balance, raw_text")
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    tx_resp = (
        sb.table("transactions")
        .select(
            "id, report_id, tx_date, entry_type, category, description, amount, flagged, flag_reasons, status"
        )
        .order("tx_date", desc=True)
        .limit(limit * 10)
        .execute()
    )
    return pd.DataFrame(reports_resp.data or []), pd.DataFrame(tx_resp.data or [])


def render_login_screen() -> None:
    st.title("Church Finance Agent")
    st.caption("Sign in with your authorised finance officer account.")
    with st.form("login_form"):
        email = st.text_input("Officer Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In")

    if submitted:
        try:
            sb = get_supabase()
            auth_resp = sb.auth.sign_in_with_password({"email": email, "password": password})
            st.session_state["auth_session"] = auth_resp.session
            st.rerun()
        except Exception as exc:
            st.error(f"Sign-in failed: {exc}")


def render_overview_tab(reports_df: pd.DataFrame, tx_df: pd.DataFrame) -> None:
    st.subheader("Financial Report Overview")

    if reports_df.empty:
        st.info(
            "No saved reports yet. Use **Extract & Approve** to parse a weekly report "
            "or **Historical Import** to load prior records."
        )
        return

    rep = reports_df.copy()
    rep["created_at"] = pd.to_datetime(rep["created_at"], errors="coerce")
    for col in ["total_income", "total_expense", "net_balance"]:
        rep[col] = pd.to_numeric(rep[col], errors="coerce").fillna(0.0)

    total_inc = float(rep["total_income"].sum())
    total_exp = float(rep["total_expense"].sum())
    net_pos = float(rep["net_balance"].sum())
    flagged_cnt = int(tx_df["flagged"].fillna(False).sum()) if not tx_df.empty and "flagged" in tx_df.columns else 0
    approved_cnt = int((tx_df["status"] == "approved").sum()) if not tx_df.empty and "status" in tx_df.columns else 0

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Approved Income", f"{total_inc:,.2f}")
    k2.metric("Approved Expense", f"{total_exp:,.2f}")
    k3.metric("Net Balance", f"{net_pos:,.2f}")
    k4.metric("Approved Line Items", f"{approved_cnt}")
    k5.metric("Flagged Items", f"{flagged_cnt}")

    col_left, col_right = st.columns(2)
    with col_left:
        st.markdown("**Income vs. Expense Trend**")
        trend_df = (
            rep.dropna(subset=["created_at"])
            .sort_values("created_at")
            .set_index("created_at")[["total_income", "total_expense"]]
        )
        if not trend_df.empty:
            st.bar_chart(trend_df, width="stretch")

    with col_right:
        st.markdown("**Expense Breakdown by Category**")
        if not tx_df.empty:
            exp_df = tx_df[tx_df["entry_type"] == "expense"].copy()
            exp_df["amount"] = pd.to_numeric(exp_df["amount"], errors="coerce").fillna(0.0)
            if not exp_df.empty:
                by_cat = exp_df.groupby("category")["amount"].sum().sort_values(ascending=False)
                st.bar_chart(by_cat, width="stretch")
            else:
                st.caption("No expense rows recorded yet.")

    if not tx_df.empty and "flagged" in tx_df.columns:
        flagged_rows = tx_df[tx_df["flagged"].fillna(False)]
        if not flagged_rows.empty:
            with st.expander(f"Action Required: {len(flagged_rows)} Flagged Transactions"):
                st.dataframe(
                    flagged_rows[
                        ["report_id", "tx_date", "entry_type", "category", "description", "amount", "flag_reasons", "status"]
                    ],
                    width="stretch",
                    hide_index=True,
                )


def main() -> None:
    session = st.session_state.get("auth_session")
    if session is None or getattr(session, "user", None) is None:
        st.session_state["auth_session"] = None
        render_login_screen()
        st.stop()

    user = session.user
    sb = get_supabase()
    provider = detect_ai_provider()

    top_l, top_r = st.columns([4, 1])
    with top_l:
        st.title("Church Finance Agent")
        st.caption(f"Officer: {user.email}  •  Extractor: {provider or 'not configured'}")
    with top_r:
        st.write("")
        if st.button("Sign Out"):
            try:
                sb.auth.sign_out()
            except Exception:
                pass
            st.session_state["auth_session"] = None
            st.rerun()

    if not provider:
        st.warning("No AI key found in Secrets (GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY).")

    try:
        reports_df, tx_df = load_ledger_data(sb)
    except Exception as exc:
        st.error(f"Could not load data from Supabase: {exc}")
        return

    from tabs import render_tabs
    render_tabs(sb, user.id, provider, reports_df, tx_df, globals())


if __name__ == "__main__":
    main()
