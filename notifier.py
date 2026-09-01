
from __future__ import annotations
import requests


def send_ntfy(server: str, topic: str, title: str, message: str, priority: int = 3, tags: str = "chart_with_upwards_trend"):
    if not topic.strip():
        return False, "No ntfy topic configured."
    url = f"{server.rstrip('/')}/{topic.strip()}"
    try:
        r = requests.post(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": title,
                "Priority": str(priority),
                "Tags": tags,
            },
            timeout=12,
        )
        r.raise_for_status()
        return True, "Notification sent."
    except Exception as exc:
        return False, str(exc)
