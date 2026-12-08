"""Research template CLI: summary + signals export for one symbol/timeframe."""

from __future__ import annotations

import argparse
import json

from server.research import export_signals, research_summary


def main() -> int:
    parser = argparse.ArgumentParser(description="QT research template")
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--timeframe", default="M15")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    summary = research_summary(args.symbol, args.timeframe, args.limit)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    result = export_signals(args.symbol, args.timeframe, args.output, args.limit)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
