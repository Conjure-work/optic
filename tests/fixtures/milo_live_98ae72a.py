"""The three answers of the live check on 98ae72a (2026-11-28) that carried a wrong or loose comparison, as Markdown.
R5: a wrong rank with a figure for its subject. R1: bare numbers under unit headings, and "about twice". N2: a span
with mixed moves. The figures are the ones the check read from View data."""
import json
from tests.fixtures import milo_run1 as M
QUESTION, CASH = M.QUESTION, M.CASH
T5 = ("| Quarter (period end) | Operating cash flow | Capital spending | Free cash flow |\n|---|---|---|---|\n"
      "| Q4 FY26 (Sep 30, 2026) | $28.10B | $2.24B | $25.86B |\n| Q3 FY26 (Jun 30, 2026) | $34.37B | $2.46B | $31.91B |\n"
      "| Q2 FY26 (Mar 31, 2026) | $28.70B | $1.97B | $26.73B |\n| Q1 FY26 (Dec 31, 2025) | $53.93B | $2.37B | $51.55B |\n"
      "| Q4 FY25 (Sep 30, 2025) | $29.73B | $3.24B | $26.49B |")
R5_ITEM = "Capital spending of $2.24B was the third lowest of the five. Q2 FY26 was the lowest at $1.97B, and Q4 FY25 was the highest at $3.24B."
R5 = ("For AAPL, Q4 FY26 (quarter ended Sep 30, 2026) operating cash flow was $28.1 billion. Capital spending was $2.24 billion, "
      "and free cash flow was $25.9 billion.\n\n" + T5 + "\n\n**How Q4 compares**\n\n"
      "- Free cash flow of $25.86B was the lowest of the five quarters. It was just under Q4 FY25 ($26.49B) and Q2 FY26 ($26.73B).\n"
      "- Operating cash flow of $28.10B was also the lowest of the five. Q2 FY26 ($28.70B) and Q4 FY25 ($29.73B) were close behind.\n"
      "- " + R5_ITEM + "\n"
      "- Q1 FY26 stands out at $51.55B of free cash flow, almost double any other quarter.\n\n"
      "For the full fiscal year, free cash flow was $136.1B. That is up from $98.8B in FY25.")
T1 = ("| Quarter | Period end | Operating cash flow ($B) | Capital spending ($B) | Free cash flow ($B) |\n|---|---|---|---|---|\n"
      "| Q4 FY26 | 2026-09-30 | 28.10 | 2.24 | 25.86 |\n| Q3 FY26 | 2026-06-30 | 34.37 | 2.46 | 31.91 |\n"
      "| Q2 FY26 | 2026-03-31 | 28.70 | 1.97 | 26.73 |\n| Q1 FY26 | 2025-12-31 | 53.93 | 2.37 | 51.55 |\n"
      "| Q4 FY25 | 2025-09-30 | 29.73 | 3.24 | 26.49 |")
R1 = ("For AAPL, Q4 FY26 (quarter to Sep 30, 2026) operating cash flow was $28.1 billion. Capital spending was $2.24 billion, and "
      "free cash flow was $25.86 billion.\n\n" + T1 + "\n\n"
      "**How Q4 compares.** Of the five quarters, Q4 FY26 had the lowest operating cash flow and the lowest free cash flow. "
      "Free cash flow fell from $26.49 billion in Q4 FY25 to $25.86 billion, and operating cash flow fell from $29.73 billion to "
      "$28.10 billion. Capital spending of $2.24 billion was the second lowest of the five. Only Q2 FY26 ($1.97 billion) was lower. "
      "The holiday quarter, Q1 FY26, was far above the rest. It produced $51.55 billion of free cash flow, about twice any other quarter.")
MSFT = {"quarterly": {"periods": ["Q1 FY27", "Q4 FY26", "Q3 FY26", "Q2 FY26", "Q1 FY26"],
                      "operating_income": [45920e6, 40600e6, 38400e6, 38280e6, 37960e6],
                      "revenue": [92280e6, 90010e6, 82890e6, 81270e6, 77670e6]}}
TN = ("| Quarter | Operating income | Revenue | Operating margin |\n|---|---|---|---|\n"
      "| Q1 FY26 (Sep 2025) | $37.96B | $77.67B | 48.9% |\n| Q2 FY26 (Dec 2025) | $38.28B | $81.27B | 47.1% |\n"
      "| Q3 FY26 (Mar 2026) | $38.40B | $82.89B | 46.3% |\n| Q4 FY26 (Jun 2026) | $40.60B | $90.01B | 45.1% |\n"
      "| Q1 FY27 (Sep 2026) | $45.92B | $92.28B | 49.8% |")
N2_OPEN = "For MSFT, the operating margin has risen over the last four quarters, with one dip."
N2 = (N2_OPEN + " I worked these out from the quarterly operating income and revenue Optic loaded:\n\n" + TN + "\n\n"
      "Taking the latest four quarters (Q2 FY26 to Q1 FY27), the margin slid from 47.1% to 45.1% over three quarters, then jumped to "
      "49.8% in the September 2026 quarter.\n\nWhat argues against reading this as a clean upward trend: the margin fell for three "
      "straight quarters before the rebound, and one quarter is a small sample.")
