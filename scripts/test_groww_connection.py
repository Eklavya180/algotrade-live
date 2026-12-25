"""CLI diagnostic script to safely test Groww API market data connectivity."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app
from services.groww_service import groww_service


def main() -> None:
    app = create_app()
    with app.app_context():
        print("Testing Groww Official Market Data API connection (read-only quote check)...")
        res = groww_service.test_connection()
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
