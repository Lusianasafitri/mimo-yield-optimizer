#!/usr/bin/env python3
"""MiMo Yield Optimizer - DeFi yield farming strategy optimization."""

import json
import math
import logging
import sqlite3
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, asdict, field
from datetime import datetime

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("yield-optimizer")


@dataclass
class YieldFarm:
    name: str
    protocol: str
    asset: str
    apy: float
    tvl: float
    risk_score: int
    lock_period: int = 0
    impermanent_loss_risk: float = 0.0
    gas_cost_estimate: float = 0.0
    min_deposit: float = 0.0
    category: str = "lending"

    @property
    def risk_adjusted_yield(self) -> float:
        risk_penalty = self.risk_score / 10 * 0.5
        il_penalty = self.impermanent_loss_risk * 0.3
        return self.apy * (1 - risk_penalty - il_penalty)

    @property
    def efficiency_score(self) -> float:
        if self.impermanent_loss_risk <= 0.01:
            return self.risk_adjusted_yield * 10
        return self.risk_adjusted_yield / self.impermanent_loss_risk

    @property
    def daily_yield(self) -> float:
        return self.apy / 365

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["risk_adjusted_yield"] = round(self.risk_adjusted_yield, 4)
        d["efficiency_score"] = round(self.efficiency_score, 4)
        d["daily_yield"] = round(self.daily_yield, 6)
        return d


@dataclass
class Allocation:
    farm: YieldFarm
    amount: float
    weight: float

    @property
    def expected_yearly(self) -> float:
        return self.amount * self.farm.apy

    @property
    def expected_daily(self) -> float:
        return self.amount * self.farm.daily_yield

    def to_dict(self) -> Dict:
        return {
            "farm": self.farm.name,
            "protocol": self.farm.protocol,
            "asset": self.farm.asset,
            "amount": f"${self.amount:,.2f}",
            "weight": f"{self.weight:.2%}",
            "apy": f"{self.farm.apy:.2%}",
            "expected_yearly": f"${self.expected_yearly:,.2f}",
            "expected_daily": f"${self.expected_daily:,.2f}",
            "risk_score": self.farm.risk_score,
        }


class YieldOptimizer:
    def __init__(self, total_capital: float, db_path: str = "yield_optimizer.db"):
        self.total_capital = total_capital
        self.farms: List[YieldFarm] = []
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS optimizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                capital REAL, strategy TEXT, expected_yield REAL,
                avg_risk REAL, allocations TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS farms (
                name TEXT PRIMARY KEY, protocol TEXT, asset TEXT,
                apy REAL, tvl REAL, risk_score INTEGER,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""")

    def add_farm(self, farm: YieldFarm):
        self.farms.append(farm)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO farms VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                (farm.name, farm.protocol, farm.asset, farm.apy, farm.tvl, farm.risk_score)
            )

    def optimize(self, max_risk: int = 7, min_tvl: float = 1000000,
                 max_farms: int = 5, strategy: str = "balanced") -> Dict:
        eligible = [f for f in self.farms if f.risk_score <= max_risk and f.tvl >= min_tvl]
        if not eligible:
            return {"error": "No eligible farms found", "criteria": {"max_risk": max_risk, "min_tvl": min_tvl}}

        eligible.sort(key=lambda f: f.risk_adjusted_yield, reverse=True)
        selected = eligible[:max_farms]

        if strategy == "conservative":
            weights = self._conservative_weights(selected)
        elif strategy == "aggressive":
            weights = self._aggressive_weights(selected)
        else:
            weights = self._balanced_weights(selected)

        allocations = []
        total_expected = 0
        for farm, weight in zip(selected, weights):
            amount = self.total_capital * weight
            alloc = Allocation(farm=farm, amount=amount, weight=weight)
            allocations.append(alloc)
            total_expected += alloc.expected_yearly

        avg_risk = sum(f.risk_score * w for f, w in zip(selected, weights))
        total_gas = sum(f.gas_cost_estimate * w for f, w in zip(selected, weights))

        result = {
            "strategy": strategy,
            "total_capital": f"${self.total_capital:,.2f}",
            "selected_farms": len(selected),
            "expected_yearly_yield": f"${total_expected:,.2f}",
            "effective_apy": f"{total_expected / self.total_capital:.2%}",
            "avg_risk_score": f"{avg_risk:.1f}/10",
            "estimated_gas_cost": f"${total_gas:,.2f}",
            "allocations": [a.to_dict() for a in allocations],
        }

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO optimizations (capital, strategy, expected_yield, avg_risk, allocations) VALUES (?,?,?,?,?)",
                (self.total_capital, strategy, total_expected, avg_risk, json.dumps(result["allocations"]))
            )

        return result

    def _balanced_weights(self, farms: List[YieldFarm]) -> List[float]:
        scores = [f.risk_adjusted_yield for f in farms]
        total = sum(scores)
        return [s / total for s in scores]

    def _conservative_weights(self, farms: List[YieldFarm]) -> List[float]:
        scores = [max(0, 10 - f.risk_score) * f.apy for f in farms]
        total = sum(scores)
        return [s / total for s in scores] if total > 0 else [1/len(farms)] * len(farms)

    def _aggressive_weights(self, farms: List[YieldFarm]) -> List[float]:
        scores = [f.apy ** 2 for f in farms]
        total = sum(scores)
        return [s / total for s in scores]

    def compare_strategies(self) -> List[Dict]:
        results = []
        for strategy in ["conservative", "balanced", "aggressive"]:
            result = self.optimize(strategy=strategy)
            if "error" not in result:
                results.append(result)
        return results

    def calculate_compound(self, years: float = 1.0, compounds_per_year: int = 365) -> Dict:
        result = self.optimize()
        if "error" in result:
            return result
        effective_rate = float(result["effective_apy"].strip("%")) / 100
        final = self.total_capital * (1 + effective_rate / compounds_per_year) ** (compounds_per_year * years)
        return {
            "initial": f"${self.total_capital:,.2f}",
            "final": f"${final:,.2f}",
            "total_yield": f"${final - self.total_capital:,.2f}",
            "effective_apy": result["effective_apy"],
            "years": years,
            "compounds_per_year": compounds_per_year,
        }


def main():
    import argparse
    parser = argparse.ArgumentParser(description="MiMo Yield Optimizer")
    parser.add_argument("--capital", type=float, default=100000)
    parser.add_argument("--strategy", choices=["conservative", "balanced", "aggressive"], default="balanced")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--compound", type=float, help="Compound for N years")
    parser.add_argument("--db", default="yield_optimizer.db")
    args = parser.parse_args()

    optimizer = YieldOptimizer(total_capital=args.capital, db_path=args.db)

    farms = [
        YieldFarm("Aave USDC", "Aave V3", "USDC", 0.045, 5e9, 2, 0, 0.0, 15, 100, "lending"),
        YieldFarm("Compound DAI", "Compound V3", "DAI", 0.038, 3e9, 2, 0, 0.0, 12, 100, "lending"),
        YieldFarm("Curve 3pool", "Curve", "3CRV", 0.065, 2e9, 4, 0, 0.03, 25, 1000, "stableswap"),
        YieldFarm("Uniswap ETH/USDC", "Uniswap V3", "ETH/USDC", 0.25, 1e9, 7, 0, 0.15, 50, 0, "amm"),
        YieldFarm("Convex stETH", "Convex", "stETH", 0.08, 8e8, 5, 0, 0.05, 30, 100, "liquid-staking"),
        YieldFarm("Yearn USDC", "Yearn V3", "USDC", 0.052, 5e8, 3, 0, 0.0, 20, 500, "vault"),
    ]
    for farm in farms:
        optimizer.add_farm(farm)

    if args.compare:
        results = optimizer.compare_strategies()
        print("Strategy Comparison:")
        for r in results:
            print(f"  {r['strategy']}: APY {r['effective_apy']} | Risk {r['avg_risk_score']}")
    elif args.compound:
        result = optimizer.calculate_compound(years=args.compound)
        print(json.dumps(result, indent=2))
    else:
        result = optimizer.optimize(strategy=args.strategy)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
