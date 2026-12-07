from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BudgetDecision:
    allow_stage2: bool
    warn: bool
    pause_notice: bool
    paused: bool


def decide_budget(
    spend_usd: float,
    cap_usd: float | None,
    warn_ratio: float = 0.8,
    warn_sent: bool = False,
    pause_sent: bool = False,
) -> BudgetDecision:
    """A cap of 0 or less means no monthly limit.

    Warning email fires once while spend is at or above the ratio and still
    under the cap. The pause email fires once when the cap is reached.
    """
    cap = float(cap_usd or 0)
    if cap <= 0:
        return BudgetDecision(True, False, False, False)
    ratio = min(max(float(warn_ratio or 0.8), 0.0), 1.0)
    spend = float(spend_usd or 0)
    paused = spend >= cap - 1e-9
    warn = (not paused) and spend >= cap * ratio and not warn_sent
    pause_notice = paused and not pause_sent
    return BudgetDecision(not paused, warn, pause_notice, paused)


def estimate_cost(provider: dict, prompt_tokens: int, completion_tokens: int) -> float:
    if provider.get("treat_as_free"):
        return 0.0
    model = str(provider.get("model") or "")
    if provider.get("provider") == "ollama" or model.startswith("ollama/") or ":free" in model:
        return 0.0
    incoming = float(provider.get("input_cost_per_million") or 0)
    outgoing = float(provider.get("output_cost_per_million") or 0)
    return (int(prompt_tokens or 0) * incoming + int(completion_tokens or 0) * outgoing) / 1_000_000
