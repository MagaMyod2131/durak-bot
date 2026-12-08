"""Уведомления на почту через HTTP API Brevo.
(Обычная отправка по SMTP на бесплатном Render заблокирована, поэтому — API по HTTPS.)
Нужны переменные окружения: BREVO_API_KEY, SENDER_EMAIL, NOTIFY_EMAIL.
Если их нет — письма просто не отправляются."""
import logging
import os

import aiohttp

API_URL = "https://api.brevo.com/v3/smtp/email"


async def send_email(subject, text):
    key = os.environ.get("BREVO_API_KEY", "").strip()
    sender = os.environ.get("SENDER_EMAIL", "").strip()
    to = os.environ.get("NOTIFY_EMAIL", "").strip()
    if not (key and sender and to):
        return
    payload = {
        "sender": {"name": "Durak bot", "email": sender},
        "to": [{"email": to}],
        "subject": subject,
        "textContent": text,
    }
    headers = {"api-key": key, "accept": "application/json"}
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(API_URL, json=payload, headers=headers) as resp:
                if resp.status >= 300:
                    logging.error("Brevo ответил %s: %s", resp.status, (await resp.text())[:300])
    except Exception:
        logging.exception("Не удалось отправить письмо")
