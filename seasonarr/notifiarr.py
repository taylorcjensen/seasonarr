"""Send a new Discord embed through Notifiarr Passthrough."""

import re


def validate_notifiarr(settings: dict[str, str]) -> None:
    key = settings["api_key"]
    channel = settings["channel"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("Invalid Notifiarr API key")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", channel) or int(channel) >= 2**64:
        raise ValueError("Invalid Notifiarr Discord channel ID")


def send_notifiarr(settings: dict[str, str], message: str, post) -> None:
    validate_notifiarr(settings)
    key, channel = settings["api_key"], settings["channel"]
    payload = {
        "notification": {"name": "Seasonarr", "update": False},
        "discord": {
            "text": {"title": "Seasonarr", "description": message[:4096]},
            "ids": {"channel": int(channel)},
        },
    }
    try:
        response = post(f"https://notifiarr.com/api/v1/notification/passthrough/{key}", payload)
    except Exception:
        # Transport errors may contain the full webhook URL, including the key.
        raise RuntimeError("Notifiarr request failed") from None
    if isinstance(response, dict) and response.get("result") != "success":
        raise RuntimeError("Notifiarr did not confirm delivery")
