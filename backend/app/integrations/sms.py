"""Envoi des SMS par la passerelle du club (`sms-gateway`, POST /v1/messages).

La passerelle met le message en file et répond 202 ; l’envoi par le modem se fait ensuite. Les
tests remplacent `transport` par une passerelle simulée.
"""

import logging
import re

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)

# Remplacé dans les tests (httpx.MockTransport) ; None : réseau réel.
transport: httpx.BaseTransport | None = None


class SmsError(RuntimeError):
    pass


class InvalidNumber(SmsError):
    pass


def normalize(value: str) -> str:
    """Numéro au format E.164 ; un numéro national est français (« 06… » → « +336… »)."""
    compact = re.sub(r"[\s.\-()]", "", value)
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    if re.fullmatch(r"0[1-9]\d{8}", compact):
        compact = "+33" + compact[1:]
    if compact.startswith("+330"):
        compact = "+33" + compact[4:]
    if not re.fullmatch(r"\+[1-9]\d{7,14}", compact):
        raise InvalidNumber("Numéro de téléphone invalide")
    if compact.startswith("+33") and len(compact) != 12:
        raise InvalidNumber("Numéro de téléphone invalide")
    return compact


def send(to: str, text: str, reference: str) -> None:
    """Met le SMS en file ; `reference` rend une nouvelle tentative sans doublon."""
    if not settings.sms_api_key:
        if settings.environment == "production":
            raise SmsError("Passerelle SMS non configurée")
        log.warning("SMS non envoyé (LSOC_SMS_API_KEY vide) à %s : %s", to, text)
        return
    try:
        with httpx.Client(transport=transport, timeout=10) as client:
            response = client.post(
                f"{settings.sms_url.rstrip('/')}/v1/messages",
                headers={
                    "Authorization": f"Bearer {settings.sms_api_key}",
                    "Idempotency-Key": reference,
                },
                json={"to": to, "text": text, "client_ref": "lsoc-2fa"},
            )
    except httpx.HTTPError as error:
        log.warning("Passerelle SMS injoignable : %s", error)
        raise SmsError("Passerelle SMS injoignable") from error
    if response.status_code == 422:
        raise InvalidNumber("Numéro de téléphone refusé par l’opérateur")
    if response.status_code not in {200, 201, 202}:
        log.warning("Passerelle SMS : réponse %s %s", response.status_code, response.text[:300])
        raise SmsError("Passerelle SMS indisponible")
