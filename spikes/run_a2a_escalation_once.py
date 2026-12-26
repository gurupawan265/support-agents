"""Run standalone A2A Escalation service + SupportWorkflow locally for ONE live escalation.

Uses a temporary `tickets.sqlite` so repo/data state stays clean.
Never prints or logs OPENROUTER_API_KEY or INTERNAL_S2S_TOKEN.
"""

from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import threading
import time
from dataclasses import asdict
from pathlib import Path

import uvicorn

from support_system.a2a_escalation.client import A2AEscalationClient
from support_system.a2a_escalation.server import create_a2a_app
from support_system.agents.workflow import SupportWorkflow
from support_system.auth import login_customer
from support_system.config import load_settings

DEMO_UID = "c8460e4251689ba205045f3ea17884a1"
QUERY = "I am very upset about my order delivery and I want to speak to a human agent right now."


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def main() -> int:
    settings = load_settings()
    session = login_customer(Path(settings.database_path), DEMO_UID)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    token = settings.internal_s2s_token.get_secret_value()

    with tempfile.TemporaryDirectory() as tmp:
        temp_tickets_db = Path(tmp) / "tickets.sqlite"
        app = create_a2a_app(
            settings=settings,
            host="127.0.0.1",
            port=port,
            tickets_db_path=temp_tickets_db,
            store_db_path=Path(settings.database_path),
            s2s_token=token,
        )
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        # Wait briefly until uvicorn binds.
        for _ in range(30):
            if server.started:
                break
            time.sleep(0.1)

        try:
            client = A2AEscalationClient(base_url=base_url, s2s_token=token)
            wf = SupportWorkflow(settings=settings, escalation_client=client)
            res = await wf.handle_message(session=session, user_message=QUERY)
            print(
                json.dumps(
                    {
                        "primary_model": settings.openrouter_model,
                        "a2a_url": base_url,
                        "used_temp_tickets_db": True,
                        "result": asdict(res),
                    },
                    indent=2,
                    default=str,
                )
            )
        finally:
            server.should_exit = True
            thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
