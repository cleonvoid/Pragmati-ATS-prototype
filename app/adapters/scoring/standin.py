"""StandInScorer (SPEC-15 FR-15-07): deterministic keyword matching, no network, no cost, not AI.

For each criterion, its words of 3+ letters (lower-cased, accents kept); each line containing one of them is a hit;
score = 100 × words found ÷ words; the quote is the first hit line of 8+ characters once trimmed, cut to 300 (none: no
quote), so the stand-in never fails validation."""

import json
import re
from decimal import Decimal

from app.ports.scoring import RawScore, Usage

WORD = re.compile(r"[^\W\d_]{3,}")  # letters only (any script), 3 or more


def _round(x: float) -> int:
    return int(x + 0.5)  # half up, not Python's half-to-even



class StandInScorer:
    model_code = "standin-v1"
    prompt_version = "standin-v1"
    price_prompt = Decimal(0)
    price_completion = Decimal(0)
    max_tokens = 2000
    counts_as_live = False

    def this_call(self):
        return self

    def build(self, masked_text: str, criteria: list[str]) -> bytes:
        return json.dumps({"text": masked_text, "criteria": criteria}, ensure_ascii=False).encode()

    def send(self, body: bytes) -> RawScore:
        request = json.loads(body)
        original = request["text"].splitlines()
        lower = [line.lower() for line in original]
        answer = []
        for criterion in request["criteria"]:
            words = list(dict.fromkeys(WORD.findall(criterion.lower())))  # ordered, no duplicates: byte-stable
            found = sum(any(w in line for line in lower) for w in words)
            hit = next((n for n, line in enumerate(lower)
                        if len(original[n].strip()) >= 8 and any(w in line for w in words)), None)
            answer.append({"score": _round(100 * found / len(words)) if words else 0,
                           "quotes": [original[hit].strip()[:300]] if hit is not None else []})
        return RawScore(json.dumps({"criteria": answer}, ensure_ascii=False), Usage(0, 0, Decimal(0)))

    def score(self, masked_text: str, criteria: list[str]) -> RawScore:
        return self.send(self.build(masked_text, criteria))
