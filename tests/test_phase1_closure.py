"""Targeted Phase 1 closure checks (owner review, 2026-11-07).

1. The 365-day repeat rate uses a full eligible follow-up window and excludes
   accounts without enough observation.
2. Canada's repeat rate is stated with its observation period and account count
   and is not presented as established poor retention.
3. Discount findings say whether they refer to aggregated bands or individual
   records, and avoid universal or causal wording.
4. Monetary values carry no unsupported currency symbol.
"""

from __future__ import annotations

import json
import re

import pandas as pd
import pytest

from ecom_analytics import metrics as m
from ecom_analytics.source import REPO_ROOT, load_snapshot

NOTEBOOK = REPO_ROOT / "notebooks" / "ecommerce_analysis.ipynb"


@pytest.fixture(scope="module")
def nb():
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def customers():
    return m.build_customers(m.build_orders(load_snapshot()))


def markdown(nb) -> str:
    return "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "markdown")


def recommendations(nb) -> str:
    md = markdown(nb)
    return md[md.index("## 8. Findings and recommendations") :]


def section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find("\n### ", start + len(heading))
    return text[start : nxt if nxt != -1 else len(text)]


# 1 ------------------------------------------------------------------------------


def test_365d_rate_only_counts_accounts_with_full_follow_up(customers):
    window_end = pd.Timestamp("2014-12-31")
    cutoff = window_end - pd.Timedelta(days=m.REPEAT_WINDOW_DAYS)
    assert cutoff == pd.Timestamp("2013-12-31")
    assert customers["eligible_365d"].equals(customers["first_order_date"] <= cutoff)
    assert int(customers["eligible_365d"].sum()) == 4628
    assert int((~customers["eligible_365d"]).sum()) == 245
    # Excluded accounts must not be counted as non-repeaters in the denominator.
    eligible = customers[customers["eligible_365d"]]
    rate = eligible["repeat_within_365d"].mean()
    assert rate == pytest.approx(0.642178046672, abs=1e-12)


def test_notebook_states_the_eligibility_rule(nb):
    md = markdown(nb)
    assert "on or before 2013-12-31" in md
    assert "excluded, not counted as non-repeaters" in md


# 2 ------------------------------------------------------------------------------


def test_canada_claim_has_period_and_account_count(nb, customers):
    canada = customers[customers["market"] == "Canada"]
    assert len(canada) == 181 and int(canada["is_repeat"].sum()) == 21
    text = section(recommendations(nb), "### Customer retention")
    assert "2011-01-02 to 2014-12-30" in text and "181 accounts" in text
    assert "does not by itself establish poor retention" in text


# 3 ------------------------------------------------------------------------------


def test_discount_findings_name_their_grain_and_avoid_causal_claims(nb):
    text = section(recommendations(nb), "### Discount profitability")
    assert "**Individual records (lines):**" in text
    assert "**Aggregated bands:**" in text
    assert "describe the *bands*, not every line" in text
    banned = r"\b(always|never|consistently|causes?|caused|holds in every|guarantee[sd]?)\b"
    # "cause" is allowed only inside the explicit "cannot be determined" limitation sentence.
    claims = text.split("- **Limits:**")[0]
    assert not re.search(banned, claims, flags=re.IGNORECASE), re.findall(banned, claims, re.I)


# 4 ------------------------------------------------------------------------------


def test_no_currency_symbols_in_notebook_outputs_or_prose(nb):
    blobs = [markdown(nb)]
    for c in nb["cells"]:
        for o in c.get("outputs", []):
            blobs.append("".join(o.get("text", "")))
            for key in ("text/plain", "text/html"):
                blobs.append("".join(o.get("data", {}).get(key, "")))
    hits = [h for b in blobs for h in re.findall(r".{0,20}[$€£¥₹]\s?\d[\d,.]*", b)]
    assert hits == []


def test_no_currency_symbols_in_docs():
    for name in ("METRIC_DICTIONARY.md", "DATA_AUDIT.md", "IMPLEMENTATION_STATUS.md"):
        text = (REPO_ROOT / "docs" / name).read_text(encoding="utf-8")
        assert not re.search(r"[$€£¥₹]\s?\d", text), name
