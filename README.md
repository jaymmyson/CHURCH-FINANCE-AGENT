## Church Finance Agent

A web app that helps church finance officers turn weekly finance reports into checked, categorised records.

**Live app:** https://church-finance-agent-cfa1.streamlit.app (sign-in required)

## The problem
Church weekly reports are often written as free text and added up by hand. This takes time, and mistakes in totals, duplicates and missing details are easy to miss.

## How it works
1. An officer signs in and pastes a weekly report.
2. The AI (Google Gemini) extracts each transaction and suggests a category.
3. Python code checks the entries, calculates the totals and flags anything unusual.
4. The officer corrects, approves or rejects each entry, then saves.
5. The saved records appear on the dashboard and in reports.

The AI only reads the text. All calculations are done in Python.

## Features
- **Dashboard:** daily, weekly, monthly and yearly views, with fund balances
- **Weekly report submission:** AI extraction with human approval
- **Transaction review:** change an entry's approval status or fund
- **Historical import:** upload past records from Excel
- **Allocation policy:** plan expense percentages and compare with spending
- **General reports:** summaries with CSV downloads
- **Funds:** General, Building and Welfare

## Flag rules
An entry is flagged for review if it has a missing date, type or amount, is an expense of 200,000 naira or more, or repeats another entry in the same submission.

## Tools
| Tool 								        | Purpose |
| Python, pandas					        | App logic and calculations |
| Streamlit 							    | Web interface and hosting |
| Supabase 							        | Database and officer login |
| Google Gemini (`gemini-3.5-flash-lite`) 	| Reading reports |
| openpyxl 							        | Reading Excel files |
| GitHub 								    | Code storage |

## Setup
1. Clone the repository and run `pip install -r requirements.txt`.
2. Create a Supabase project with these tables:
   - `weekly_reports`: id, created_at, submitted_by, raw_text, total_income, total_expense, net_balance
   - `transactions`: id, report_id, tx_date, entry_type, category, fund, description, amount, flagged, flag_reasons, status, reviewed_by
   - `allocation_policy`: category, percent

   Enable Row Level Security and add policies so only signed-in officers can access the data.
3. Create officer accounts under Authentication, and turn off public sign-ups.
4. Create `.streamlit/secrets.toml`, and never upload it to GitHub:
   ```toml
   SUPABASE_URL = "your-project-url"
   SUPABASE_ANON_KEY = "your-anon-key"
   GEMINI_API_KEY = "your-gemini-key"
   ```
5. Run `streamlit run app.py`.

## Testing
Tested on 20 made-up weekly reports (92 transaction lines, 10 planted errors).

| Measure 			        | Result 			| Target |
|---|---|---|
| Amounts correct 		    | 92/92 			| 95% |
| Categories correct 	    | 92/92 			| 90% |
| Planted errors caught 	| 10/10 			| 8/10 |

## Limitations
- The test reports were neatly formatted, so real messages may give lower accuracy.
- Duplicates are only detected within one submission.
- A missing date is filled with today's date and must be corrected by the officer.
- Fund balances have no opening balances or bank reconciliation.

## Future work
Opening balances and transfers, bank reconciliation, duplicate upload protection, user roles with change history, and PDF reports.

## Data
The demo and tests use made-up data only. Do not upload real church records to this repository.

## Tutor Login Details
Email: tutor.demo@example.com
Password: Demo12345678
