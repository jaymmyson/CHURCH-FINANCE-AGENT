import io
from datetime import datetime

import pandas as pd
import streamlit as st

TABS = ["Dashboard", "Weekly submission", "Transaction review",
        "Historical import", "Allocation policy", "General reports"]


def render_tabs(sb, user_id, provider, reports_df, tx_df, h):
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    t = st.tabs(TABS)
    with t[0]:
        h["render_overview_tab"](reports_df, tx_df)
    with t[1]:
        weekly_tab(sb, user_id, provider, h)
    with t[2]:
        review_tab(sb, user_id, tx_df, h)
    with t[3]:
        import_tab(sb, user_id, h)
    with t[4]:
        policy_tab(sb, tx_df, h)
    with t[5]:
        reports_tab(tx_df)


def approve_and_save(sb, user_id, key, h):
    """Editable draft table, then save to Supabase."""
    df, raw, source = st.session_state[key]
    edited = st.data_editor(
        df, key=f"{key}_editor", hide_index=True,
        disabled=["flagged", "flag_reasons"],
        column_config={
            "entry_type": st.column_config.SelectboxColumn(options=["income", "expense"], required=True),
            "category": st.column_config.SelectboxColumn(options=h["ALL_CATEGORIES"], required=True),
        },
    )
    inc, exp, net = h["compute_summary"](edited)
    st.write(f"Income **{inc:,.2f}** | Expense **{exp:,.2f}** | Net **{net:,.2f}**")

    if st.button("Save report", key=f"{key}_save"):
        approved = edited[edited["approve"].fillna(False).astype(bool)]
        if (pd.to_numeric(approved["amount"], errors="coerce").fillna(0) <= 0).any():
            st.error("An approved row has no valid amount. Fix it or untick it.")
            return
        try:
            report_id = h["_save_report_and_transactions"](sb, user_id, raw, edited, source)
        except Exception as exc:
            st.error(f"Could not save: {exc}")
            return
        del st.session_state[key]
        del st.session_state[f"{key}_editor"]
        st.session_state["flash"] = f"Report {report_id} saved."
        st.rerun()


def weekly_tab(sb, user_id, provider, h):
    text = st.text_area("Paste the weekly report", height=200)
    if st.button("Extract transactions", disabled=not (provider and text.strip())):
        try:
            with st.spinner("Reading the report..."):
                rows = h["extract_transactions_with_ai"](text, provider)
            st.session_state.pop("weekly_editor", None)
            st.session_state["weekly"] = (h["validate_and_flag_in_python"](rows), text, "agent")
        except Exception as exc:
            st.error(str(exc))
    if "weekly" in st.session_state:
        approve_and_save(sb, user_id, "weekly", h)


def import_tab(sb, user_id, h):
    template = io.BytesIO()
    pd.read_csv(io.StringIO(h["SAMPLE_CSV_TEMPLATE"])).to_excel(template, index=False)
    st.download_button("Download Excel template", template.getvalue(), "template.xlsx")
    file = st.file_uploader("Upload past records (Excel, first sheet only)", type="xlsx")
    if file and st.button("Check file"):
        try:
            data = pd.read_excel(file).dropna(how="all")
            data.columns = [str(c).strip().lower() for c in data.columns]
            needed = {"tx_date", "entry_type", "category", "description", "amount"}
            if not needed <= set(data.columns):
                st.error("Your sheet must have the same column names as the template.")
            else:
                rows = data.astype(object).where(data.notna(), None).to_dict("records")
                for r in rows:
                    if isinstance(r["tx_date"], datetime):
                        r["tx_date"] = r["tx_date"].strftime("%Y-%m-%d")
                    elif r["tx_date"] is not None:
                        # typed-as-text dates must be YYYY-MM-DD, otherwise leave them to be flagged
                        d = pd.to_datetime(str(r["tx_date"]).strip(), format="%Y-%m-%d", errors="coerce")
                        r["tx_date"] = None if pd.isna(d) else d.strftime("%Y-%m-%d")
                    if isinstance(r["amount"], str):
                        r["amount"] = r["amount"].replace(",", "").replace("\u20a6", "").strip()
                st.session_state.pop("history_editor", None)
                st.session_state["history"] = (
                    h["validate_and_flag_in_python"](rows), f"Excel file: {file.name}", "import")
        except Exception as exc:
            st.error(f"Could not read the file: {exc}")
    if "history" in st.session_state:
        approve_and_save(sb, user_id, "history", h)


def review_tab(sb, user_id, tx_df, h):
    if tx_df.empty:
        st.info("No transactions yet.")
        return
    view = st.radio("Show", ["Flagged", "Rejected", "All"], horizontal=True)
    rows = tx_df
    if view == "Flagged":
        rows = tx_df[tx_df["flagged"].fillna(False).astype(bool)]
    elif view == "Rejected":
        rows = tx_df[tx_df["status"] == "rejected"]
    cols = ["id", "report_id", "tx_date", "entry_type", "description", "amount", "flag_reasons", "status"]
    edited = st.data_editor(
        rows[cols], key=f"review_{view}", hide_index=True,
        disabled=cols[:-1],
        column_config={"status": st.column_config.SelectboxColumn(
            options=["approved", "rejected"], required=True)},
    )
    if st.button("Save decisions"):
        changed = edited[edited["status"] != rows["status"]]
        if changed.empty:
            st.info("Nothing changed.")
            return
        try:
            for _, r in changed.iterrows():
                res = sb.table("transactions").update(
                    {"status": r["status"], "reviewed_by": user_id}).eq("id", r["id"]).execute()
                if not res.data:
                    raise RuntimeError("Update blocked. Add the update policies in Supabase.")
            # Keep the saved report totals in step with the decisions
            for report_id in changed["report_id"].unique().tolist():
                items = pd.DataFrame(sb.table("transactions").select("entry_type, amount, status")
                                     .eq("report_id", report_id).execute().data)
                items["approve"] = items["status"] == "approved"
                inc, exp, net = h["compute_summary"](items)
                res = sb.table("weekly_reports").update(
                    {"total_income": inc, "total_expense": exp, "net_balance": net}
                ).eq("id", report_id).execute()
                if not res.data:
                    raise RuntimeError("Totals not updated. Add the update policies in Supabase.")
        except Exception as exc:
            st.error(str(exc))
            return
        st.session_state["flash"] = "Decisions saved."
        st.rerun()


def policy_tab(sb, tx_df, h):
    try:
        saved = sb.table("allocation_policy").select("category, percent").execute().data
    except Exception as exc:
        st.error(f"Could not load the policy. Have you run the SQL? {exc}")
        return
    current = {r["category"]: float(r["percent"]) for r in saved}
    st.caption("Share of approved income planned for each expense category.")
    table = st.data_editor(
        pd.DataFrame({"category": h["EXPENSE_CATEGORIES"],
                      "percent": [current.get(c, 0.0) for c in h["EXPENSE_CATEGORIES"]]}),
        hide_index=True, disabled=["category"], key="policy",
    )
    total = table["percent"].fillna(0).sum()
    st.write(f"Total allocated: **{total:.1f}%**")
    if st.button("Save policy", disabled=total > 100):
        try:
            sb.table("allocation_policy").upsert(table.fillna(0).to_dict("records")).execute()
            st.success("Policy saved.")
        except Exception as exc:
            st.error(f"Could not save: {exc}")

    if not tx_df.empty:
        ok = tx_df[tx_df["status"] == "approved"].copy()
        ok["amount"] = pd.to_numeric(ok["amount"], errors="coerce").fillna(0)
        income = ok.loc[ok["entry_type"] == "income", "amount"].sum()
        spent = ok[ok["entry_type"] == "expense"].groupby("category")["amount"].sum()
        table["budget"] = table["percent"].fillna(0) / 100 * income
        table["spent"] = table["category"].map(spent).fillna(0)
        table["remaining"] = table["budget"] - table["spent"]
        st.dataframe(table, hide_index=True)


def reports_tab(tx_df):
    if tx_df.empty:
        st.info("No transactions yet.")
        return
    df = tx_df[tx_df["status"] == "approved"].copy()
    df["tx_date"] = pd.to_datetime(df["tx_date"], errors="coerce")
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0)
    df = df.dropna(subset=["tx_date"])
    if df.empty:
        st.info("No approved transactions yet.")
        return
    c1, c2 = st.columns(2)
    start = c1.date_input("From", df["tx_date"].min().date())
    end = c2.date_input("To", df["tx_date"].max().date())
    df = df[df["tx_date"].dt.date.between(start, end)]
    summary = df.groupby(["entry_type", "category"], as_index=False)["amount"].sum()
    st.dataframe(summary, hide_index=True)
    st.download_button("Download summary (CSV)", summary.to_csv(index=False), "summary.csv")
    st.download_button("Download transactions (CSV)", df.to_csv(index=False), "transactions.csv")
