"""Run Thetis as one process: the API and the built frontend on one port (`python -m app.serve`).

One worker on purpose: SQLite, the Claude daily cap and the sign-in limits all live in this process.
Behind a proxy that terminates https, set FORWARDED_ALLOW_IPS to the proxy's address (uvicorn reads it)
so the session cookie is marked Secure.
"""
from __future__ import annotations

import uvicorn

from app import config


def main() -> None:
    uvicorn.run("app.main:app", host=config.server_host(), port=config.server_port(), proxy_headers=True)


if __name__ == "__main__":
    main()
