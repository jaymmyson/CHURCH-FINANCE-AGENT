# CHURCH-FINANCE-AGENT
Church Account Agent
# Church Finance Agent

A capstone Streamlit app that helps church treasurers turn pasted weekly financial reports into checked, officer-approved records in Supabase.

## Core Workflow
1. **Sign in:** Authorised finance officers authenticate with email and password via Supabase Auth.
2. **Submit text:** Paste a weekly income/expense report (synthetic/demo text only).
3. **Extract (AI only):** An LLM (`GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENAI_API_KEY`) extracts transaction fields into strict JSON—no arithmetic is performed by the model.
4. **Validate & flag (Python only):** `pandas` and rule-based checks compute totals/balances, enforce fixed categories, and flag `missing_date`, `missing_type`, `missing_or_invalid_amount`, `high_amount`, and `possible_duplicate`.
5. **Approve & save:** An officer reviews/edits rows, approves or rejects them, and writes the report and transactions to Supabase (PostgreSQL).

## Repository Layout
```text
church-finance-agent/
├── app.py
├── requirements.txt
├── .gitignore
├── README.md
├── supabase_schema.sql
└── tests/
    └── synthetic_reports.json
