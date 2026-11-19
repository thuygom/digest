"""Per-report cost band in KRW. Plans model input size before each call."""
from __future__ import annotations

import os

# gpt-6-luna standard prices (USD per token) and Web Search per call; see docs/costs.md.
INPUT, CACHED, CACHE_WRITE, OUTPUT, WEB_SEARCH = .10e-6, .01e-6, .125e-6, .50e-6, .01
# Measured 2026-10-26 on full Digest prompts (instructions + JSON input): 1.94-2.02
# characters per input token. Slightly low so planning errs under the target.
CHARS_PER_TOKEN = 1.9
MIN_SOURCE_CHARS, MAX_SOURCE_CHARS = 24_000, 320_000
RESEARCH_RESERVE_USD = 3 * WEB_SEARCH + 120_000 * INPUT + 12_000 * OUTPUT


def setting(name, default):
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return float(default)


def usage_usd(usage):
    usage = usage or {}
    inputs, outputs = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    details = usage.get("input_tokens_details") or {}
    cached = min(inputs, int(details.get("cached_tokens") or 0))
    writes = min(inputs - cached, int(details.get("cache_write_tokens") or details.get("cache_creation_tokens") or 0))
    return (inputs - cached - writes) * INPUT + cached * CACHED + writes * CACHE_WRITE + outputs * OUTPUT


class Budget:
    def __init__(self):
        self.target_krw = setting("DIGEST_COST_TARGET_KRW", 150)
        self.tolerance = setting("DIGEST_COST_TOLERANCE", .10)
        self.usd_krw = setting("DIGEST_USD_KRW", 1325)
        self.spent_usd = 0.0

    @property
    def band_krw(self):
        return round(self.target_krw * (1 - self.tolerance), 1), round(self.target_krw * (1 + self.tolerance), 1)

    def charge(self, usage=None, web_search_calls=0):
        self.spent_usd += usage_usd(usage) + int(web_search_calls or 0) * WEB_SEARCH

    def remaining_usd(self, ceiling="target"):
        krw = self.target_krw if ceiling == "target" else self.band_krw[1]
        return krw / self.usd_krw - self.spent_usd

    def can_research(self, output_tokens, stages):
        """Sparse reports may spend leftover budget on search, never past the ceiling."""
        later = output_tokens * OUTPUT + stages * MIN_SOURCE_CHARS / CHARS_PER_TOKEN * INPUT
        return self.remaining_usd("max") - RESEARCH_RESERVE_USD - later > 0

    def source_chars(self, stages, output_tokens, fixed_chars=0):
        """Source characters per stage so `stages` calls with these output caps land near the target."""
        usd = self.remaining_usd("target") - output_tokens * OUTPUT
        chars = usd / max(stages, 1) / INPUT * CHARS_PER_TOKEN - fixed_chars
        return int(max(MIN_SOURCE_CHARS, min(MAX_SOURCE_CHARS, chars)))

    def summary(self, total_usd, reason=None):
        low, high = self.band_krw
        krw = None if total_usd is None else round(total_usd * self.usd_krw, 1)
        within = krw is not None and low <= krw <= high
        result = {"target_krw": self.target_krw, "min_krw": round(low, 1), "max_krw": round(high, 1),
                  "usd_krw": self.usd_krw, "estimated_total_krw": krw, "within_band": within}
        if krw is not None and krw < low:
            result["under_band_reason"] = reason or "all_available_evidence_used"
        if krw is not None and krw > high:
            result["over_band"] = True
        return result
