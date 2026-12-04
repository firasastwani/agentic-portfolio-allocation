"""Independent-case replay with local simulated author bodies, never deployed as tools."""

import json
import os
from pathlib import Path
from shutil import copytree

import pytest

from tests.conftest import REPO_ROOT
from tests.test_quant_lifecycle import SOURCE, SUITE
from thesis_system.config import load_app_config
from thesis_system.quant.authoring import AuthoredArtifacts
from thesis_system.quant.construction import ConstructionContext, ConstructionRequest
from thesis_system.quant.registry import entries
from thesis_system.quant.workflow import BOOTSTRAP, bootstrap, build_tool
from thesis_system.storage import Store

PRICING = """
import math
from statistics import NormalDist

def values(p, vol):
    s, k, r = p["spot"], p["strike"], p["rate"]
    t = p["days"] / 365
    z = math.sqrt(t)
    a = (math.log(s/k) + (r + vol*vol/2)*t) / (vol*z)
    b = a - vol*z
    disc = math.exp(-r*t)
    n = NormalDist()
    sign = 1 if p["right"] == "call" else -1
    delta = sign*n.cdf(sign*a)
    cash = sign*k*disc*n.cdf(sign*b)
    return dict(price=s*delta-cash, delta=delta, gamma=n.pdf(a)/(s*vol*z),
                vega=s*n.pdf(a)*z, theta=-s*n.pdf(a)*vol/(2*z)-r*cash, rho=t*cash)
"""

BODIES = {
    "black_scholes_greeks": PRICING + '\ndef run(p):\n    return values(p, p["volatility"])',
    "implied_volatility": PRICING
    + """
def run(p):
    lo, hi = 0., 5.
    if p["premium"] > values(p, hi)["price"]:
        return {"error": "invalid_price"}
    for _ in range(60):
        v = (lo+hi)/2
        if values(p,v)["price"] < p["premium"]:
            lo = v
        else:
            hi = v
    return {"volatility": (lo+hi)/2}
""",
    "realized_volatility": """
import math
import statistics
def run(p):
    prices = p["closes"]
    changes = [math.log(b/a) for a,b in zip(prices, prices[1:])]
    return {"volatility": statistics.stdev(changes)*math.sqrt(p["sessions_per_year"])}
""",
    "payoff_break_even": """
def run(p):
    direction = 1 if p["right"] == "call" else -1
    debit = p["limit_price"] + p["fees"] / (p["multiplier"] * p["quantity"])
    return {"break_even": p["strike"] + direction*debit,
            "maximum_debit": debit*p["quantity"]*p["multiplier"]}
""",
    "binomial_tree": """
import math
def run(p):
    n = p["steps"]
    dt = p["years"]/n
    u = math.exp(p["volatility"]*math.sqrt(dt))
    disc = math.exp(-p["rate"]*dt)
    prob = (1/disc-1/u)/(u-1/u)
    sign = 1 if p["right"]=="call" else -1
    pay = [max(0, sign*(p["spot"]*u**(2*j-n)-p["strike"])) for j in range(n+1)]
    for _ in range(n):
        pay = [disc*((1-prob)*a+prob*b) for a,b in zip(pay,pay[1:])]
    return {"price": pay[0]}
""",
    "instrument_comparison": """
from decimal import Decimal

def compare(p):
    market, thesis, cap = p["market_snapshot"], p["thesis"], p["max_loss_usd"]
    spot = market["underlying"]["ask"]
    move = 1 if thesis["direction"] == "bullish" else -1
    terminal = round(spot*(1+move*0.10), 8)
    quotes = {q["contract_symbol"]: q for q in market["option_chain"]}
    best_gain, best = 0, None
    gains = {"no_trade": 0.0}
    for candidate in p["candidates"]:
        kind = candidate["structure"]
        if kind == "no_trade":
            continue
        option = {}
        fees = 0
        label = candidate["contract_symbol"] or kind
        output_key = "share_comparison" if kind == "shares" else "option_comparison"
        if kind == "shares":
            price = spot
            units = int(cap // (price*p["share_loss_fraction"]))
            gain = units*(terminal-price)
        else:
            quote = quotes[candidate["contract_symbol"]]
            price, m, strike = quote["ask"], quote["multiplier"], quote["strike"]
            units = int(Decimal(str(cap)) // (Decimal(str(price))*m))
            gain = units*m*(max(0, move*(terminal-strike))-price)
            keys = ("contract_symbol", "right", "strike", "expiry", "multiplier")
            option = {k: quote[k] for k in keys}
            option["break_even"] = strike + move*price
            if candidate.get("short_symbol"):
                short = quotes[candidate["short_symbol"]]
                debit = Decimal(str(price)) - Decimal(str(short["bid"]))
                provision = 2*Decimal(str(p["vertical_fee_per_leg"]))
                units = int(Decimal(str(cap)) // (debit*m + provision))
                fees, price = float(units*provision), float(debit)
                intrinsic = max(0,move*(terminal-strike))-max(0,move*(terminal-short["strike"]))
                gain = units*m*(intrinsic-price)-fees
                option.update(short_symbol=short["contract_symbol"], short_strike=short["strike"],
                              long_ask=quote["ask"], short_bid=short["bid"],
                              break_even=strike+move*float(debit+provision/m))
                output_key = "vertical_comparison"
                label += "/" + short["contract_symbol"]
        gains[label] = round(gain, 8)
        if gain > best_gain:
            best_gain = gain
            best = {output_key: dict(
                ticker=market["ticker"], quantity=units, limit_price=price, fees=fees,
                shares="Shares use the policy loss fraction.", no_trade="No trade has zero P&L.",
                options="Eligible long options risk the debit.",
                exit_plan="Review at scenario expiry.", change_mind="Revisit if the claim fails.",
                **option)}
    return {**(best or {}), "scenario_pnl_usd": gains, "terminal_spot": terminal}

def run(p):
    if "thesis" in p:
        return compare(p)
    terminal, m, budget = p["terminal_spot"], p["multiplier"], p["budget"]
    if p.get("eligible_contracts") == []:
        return dict(shares_pnl=budget//p["spot"]*(terminal-p["spot"]), no_trade_pnl=0,
                    call_pnl=None, spread_pnl=None)
    call = max(0,terminal-p["call_strike"])
    short = max(0,terminal-p["upper_strike"])
    def pnl(debit, payoff):
        return (budget//(debit*m))*m*(payoff-debit)
    return dict(shares_pnl=budget//p["spot"]*(terminal-p["spot"]), no_trade_pnl=0,
                call_pnl=pnl(p["call_debit"],call), spread_pnl=pnl(p["spread_debit"],call-short))
""",
}


@pytest.mark.skipif(os.getenv("THESIS_TEST_DOCKER") != "1", reason="requires cached Docker image")
def test_financial_reference_bootstrap_and_reuse(tmp_path: Path) -> None:
    sandbox = load_app_config(REPO_ROOT / "config/app.toml").quant.sandbox
    store = Store(tmp_path / "state.db")
    for folder in ("reference_cases", "holdouts"):
        copytree(REPO_ROOT / "quant_tools" / folder, tmp_path / folder)
    calls = []

    def author(ctx: ConstructionContext, references: str) -> AuthoredArtifacts:
        name = ctx.request.tool_id
        calls.append(name)
        metadata = SOURCE.partition("def run")[0].replace("fixture_echo", name)
        return AuthoredArtifacts(
            candidate_source=metadata + BODIES[name],
            gate_suite_source=SUITE,
            reference_cases_json=references,
        )

    def weak_author(ctx: ConstructionContext, references: str) -> AuthoredArtifacts:
        artifacts = author(ctx, references)
        artifacts.candidate_source = artifacts.candidate_source.replace(
            "direction*debit", "direction*debit + 0.1"
        )
        authored = json.loads(references)
        authored["cases"][0]["tolerances"]["break_even"] = {"absolute": 9999}
        artifacts.reference_cases_json = json.dumps(authored)
        return artifacts

    request = ConstructionRequest(query="payoff", tool_id="payoff_break_even", tier="general")
    with pytest.raises(ValueError, match="gate failed"):
        build_tool(request, weak_author, sandbox, store, root=tmp_path)
    assert entries(tmp_path / "library") == []
    calls.clear()
    for _ in range(2):
        bootstrap(author, sandbox, store, root=tmp_path)
    assert calls == list(BOOTSTRAP)
    saved = entries(tmp_path / "library")
    assert {tool.id for tool in saved} == set(BOOTSTRAP)
    assert all(store.promotion_evidence(t.id, t.version, t.content_hash) for t in saved)
