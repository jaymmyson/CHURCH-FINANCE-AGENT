CREATE TABLE IF NOT EXISTS public.categories (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL UNIQUE,
  entry_type text NOT NULL CHECK (entry_type IN ('income', 'expense')),
  sort_order integer NOT NULL DEFAULT 100
);

INSERT INTO public.categories (name, entry_type, sort_order) VALUES
  ('Tithes', 'income', 1),
  ('Offerings', 'income', 2),
  ('Thanksgiving', 'income', 3),
  ('Special Offering', 'income', 4),
  ('Donations', 'income', 5),
  ('Rent', 'expense', 10),
  ('Salaries & Allowances', 'expense', 11),
  ('Utilities & Generator', 'expense', 12),
  ('Transport & Bus Fuel', 'expense', 13),
  ('Outreach & Welfare', 'expense', 14),
  ('Equipment & Maintenance', 'expense', 15),
  ('Other', 'expense', 99)
ON CONFLICT (name) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.weekly_reports (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  submitted_by uuid NOT NULL,
  raw_text text NOT NULL,
  total_income numeric(14, 2) NOT NULL DEFAULT 0,
  total_expense numeric(14, 2) NOT NULL DEFAULT 0,
  net_balance numeric(14, 2) NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.transactions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  report_id uuid REFERENCES public.weekly_reports(id) ON DELETE SET NULL,
  tx_date date NOT NULL,
  entry_type text NOT NULL CHECK (entry_type IN ('income', 'expense')),
  category text NOT NULL,
  description text NOT NULL,
  amount numeric(14, 2) NOT NULL CHECK (amount > 0),
  flagged boolean NOT NULL DEFAULT false,
  flag_reasons text[] NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'approved' CHECK (status IN ('approved', 'rejected')),
  reviewed_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.weekly_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.transactions ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Authenticated users read categories"
  ON public.categories FOR SELECT TO authenticated USING (true);

CREATE POLICY "Authenticated officers manage reports"
  ON public.weekly_reports FOR ALL TO authenticated
  USING (auth.uid() = submitted_by) WITH CHECK (auth.uid() = submitted_by);

CREATE POLICY "Authenticated officers manage transactions"
  ON public.transactions FOR ALL TO authenticated
  USING (auth.uid() = reviewed_by) WITH CHECK (auth.uid() = reviewed_by);
