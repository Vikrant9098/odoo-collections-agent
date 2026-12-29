"""Writes the letter. Deciding needs a strong model, wording does not.

* Without a gateway: fixed templates in French and English.
* With a gateway: a cheap model follows the brief. If its text is unusable or the gateway is
  down, the template is used, so a run never fails because of the wording.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

_TEMPLATES = {
    ("en", "friendly"): (
        "Hello {{customer}},\n\n"
        "This is a friendly reminder that the following is still open. "
        "It may simply have been overlooked.\n\n{{invoices}}\n\n"
        "Could you please arrange the payment of {{total}}? If you have already paid or have a "
        "question about it, just reply to this message.\n\nKind regards,\n{{company}}"
    ),
    ("en", "firm"): (
        "Hello {{customer}},\n\n"
        "Our records show that the following is long overdue.\n\n"
        "{{invoices}}\n\n"
        "Please pay the open amount of {{total}} now. If something prevents you from paying, "
        "contact us so that we can find a solution.\n\nRegards,\n{{company}}"
    ),
    ("fr", "friendly"): (
        "Bonjour {{customer}},\n\n"
        "Sauf erreur de notre part, le règlement suivant est toujours en attente. "
        "Il s'agit peut-être d'un simple oubli.\n\n{{invoices}}\n\n"
        "Pourriez-vous procéder au règlement de {{total}} ? Si vous avez déjà payé ou si vous "
        "avez une question, répondez simplement à ce message.\n\nCordialement,\n{{company}}"
    ),
    ("fr", "firm"): (
        "Bonjour {{customer}},\n\n"
        "D'après nos dossiers, le règlement suivant accuse un retard important.\n\n{{invoices}}\n\n"
        "Nous vous remercions de régler dès maintenant le montant de {{total}}. En cas de "
        "difficulté, contactez-nous afin de trouver une solution.\n\nCordialement,\n{{company}}"
    ),
}
_PROMPT = """Write a short payment reminder letter in {language}. Tone: {tone}.
Situation: {brief}

Rules:
- Greet with {{{{customer}}}}, write {{{{total}}}} for the open amount, sign with {{{{company}}}}.
- Put {{{{invoices}}}} exactly once, alone in its own paragraph. A table is inserted there.
- No digits, dates, links, bank details or legal threats.
- Answer with the letter only, in plain text."""


@dataclass(frozen=True)
class Letter:
    body: str
    cost_usd: float = 0.0


class Writer:
    def __init__(self, gateway_url: str = "", api_key: str = "") -> None:
        self._url, self._api_key = gateway_url.rstrip("/"), api_key

    async def write(self, language: str, tone: str, brief: str) -> Letter:
        template = self.template(language, tone)
        if not self._url:
            return Letter(template)
        prompt = _PROMPT.format(
            language="French" if language == "fr" else "English", tone=tone, brief=brief
        )
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    f"{self._url}/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={
                        "model": "auto",
                        "max_tokens": 1000,
                        "messages": [{"role": "user", "content": prompt}],
                    },
                )
                response.raise_for_status()
            answer = response.json()
            text = str(answer["choices"][0]["message"]["content"]).strip()
            cost = float(answer.get("gateway", {}).get("cost_usd", 0))
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("gateway failed (%s), using the template", type(exc).__name__)
            return Letter(template)
        if text.count("{{invoices}}") != 1:
            logger.warning("the gateway's text has no invoice table, using the template")
            return Letter(template, cost)
        return Letter(text, cost)

    @staticmethod
    def template(language: str, tone: str) -> str:
        language = "fr" if language == "fr" else "en"
        return _TEMPLATES[(language, "firm" if tone == "firm" else "friendly")]
