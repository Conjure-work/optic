"""The run 1 shape of the 26bb7f7 live retest (2026-11-28), reconstructed. The real model's raw draft was not kept;
RAW is a draft that the unfixed grounding path turns into run 1's text, RUN1_BEFORE, byte for byte."""
QUESTION = ("What were Apple's operating cash flow, capital spending and free cash flow in Q4 FY2026, and how did they "
            "compare with the previous four quarters? Show a table.")
QUARTERS = [("Q4 FY26", "Sep 30, 2026", 28101e6, 2242e6, 25859e6), ("Q3 FY26", "Jun 30, 2026", 34370e6, 2460e6, 31910e6),
            ("Q2 FY26", "Mar 31, 2026", 28700e6, 1970e6, 26730e6), ("Q1 FY26", "Dec 31, 2025", 53925e6, 2373e6, 51552e6),
            ("Q4 FY25", "Sep 30, 2025", 29728e6, 3242e6, 26486e6)]
CASH = {"status": "ok", "currency": "USD",
        "quarters": [{"period": p, "period_end": e, "operating_cash_flow": o, "capital_expenditure": -c,
                      "capital_spending": c, "free_cash_flow": f} for p, e, o, c, f in QUARTERS],
        "years": [{"period": "FY26", "operating_cash_flow": 145096e6, "capital_spending": 9040e6, "free_cash_flow": 136056e6},
                  {"period": "FY25", "free_cash_flow": 98767e6}]}
TABLE = ("| Quarter | Period end | Operating cash flow | Capital spending | Free cash flow |\n|---|---|---|---|---|\n"
         "| Q4 FY26 | Sep 30, 2026 | $28.10B | $2.24B | $25.86B |\n| Q3 FY26 | Jun 30, 2026 | $34.37B | $2.46B | $31.91B |\n"
         "| Q2 FY26 | Mar 31, 2026 | $28.70B | $1.97B | $26.73B |\n| Q1 FY26 | Dec 31, 2025 | $53.93B | $2.37B | $51.55B |\n"
         "| Q4 FY25 | Sep 30, 2025 | $29.73B | $3.24B | $26.49B |")
RAW = ("For AAPL, Q4 FY26 (quarter to Sep 30, 2026) produced $28.1 billion of operating cash flow, $2.24 billion of "
       "capital spending and $25.9 billion of free cash flow.\n\n" + TABLE + "\n\n"
       "Optic checked that the four FY26 quarters add up to the year's operating cash flow of $145.1 billion, so each "
       "figure is one quarter alone.\n\n**What stands out**\n\n"
       "- Free cash flow was the second lowest of the five quarters shown. It was below Q3 ($31.9B) and Q1 ($51.6B), "
       "and about 2% below Q2 ($26.7B).\n"
       "- Against Q4 FY25, free cash flow fell slightly, from $26.49B to $25.86B. Operating cash flow fell about 5.5% "
       "(28.10 against 29.73, my arithmetic).\n"
       "- FY26 free cash flow was $136.1B, against $98.8B in FY25.\n"
       "- Capital spending was $9.04B, about 1.9% of revenue, and down 28.9% on the year\n\n"
       "That left free cash flow $0.63 billion short of the year before.\n\n"
       "→ Why was Q1 so much higher?")
RUN1_BEFORE = ("Optic's data behind this answer does not carry some of the figures this question asks for, so Milo has "
               "left them out instead of estimating them.\n\nWhat the data does support:\n"
        "- For AAPL, Q4 FY26 (quarter to Sep 30, 2026) produced $28.1 billion of operating cash flow, $2.24 billion of capital spending and $25.9 billion of free cash flow.\n"
        "- Q4 FY26, Sep 30, 2026, $28.10B, $2.24B, $25.86B\n- Q3 FY26, Jun 30, 2026, $34.37B, $2.46B, $31.91B\n"
        "- Q2 FY26, Mar 31, 2026, $28.70B, $1.97B, $26.73B\n- Q1 FY26, Dec 31, 2025, $53.93B, $2.37B, $51.55B\n"
        "- Q4 FY25, Sep 30, 2025, $29.73B, $3.24B, $26.49B\n"
        "- Optic checked that the four FY26 quarters add up to the year's operating cash flow of $145.1 billion, so each figure is one quarter alone.\n"
        "- Free cash flow was the second lowest of the five quarters shown. It was below Q3 ($31.9B) and Q1 ($51.6B), and about 2% below Q2 ($26.7B).\n"
        "- Against Q4 FY25, free cash flow fell slightly, from $26.49B to $25.86B. Operating cash flow fell about 5.5% (28.10 against 29.73, my arithmetic).\n"
        "- FY26 free cash flow was $136.1B, against $98.8B in FY25.\n"
        "- Capital spending was $9.04B, about 1.9% of revenue, and down 28.9% on the year")
