from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys

from .config import load_config
from .data.norgate import NorgateProvider, NorgateUnavailableError
from .data.synthetic import SyntheticProvider
from .engine import BacktestEngine
from .reporting import write_report
from .validation import run_research


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="norgate-lab",
        description="Survivorship-bias-aware US equity strategy research",
    )
    parser.add_argument("--config", default="config/research.toml", help="TOML configuration path")
    subcommands = parser.add_subparsers(dest="command", required=True)

    subcommands.add_parser("doctor", help="Check local Norgate package, Updater, databases and watchlist")

    demo = subcommands.add_parser("demo", help="Run the complete pipeline on deterministic synthetic data")
    demo.add_argument("--output", default="artifacts")

    research = subcommands.add_parser("research", help="Run research on Norgate or synthetic data")
    research.add_argument("--provider", choices=["norgate", "synthetic"], default=None)
    research.add_argument("--max-symbols", type=int, default=None)
    research.add_argument("--workers", type=int, default=8)
    research.add_argument("--output", default="artifacts")
    return parser


def _print_summary(output_dir: Path, status: str) -> None:
    print(f"STATUS={status}")
    print(f"OUTPUT={output_dir.resolve()}")
    print(f"REPORT={(output_dir / 'report.md').resolve()}")
    print(f"TARGETS={(output_dir / 'latest_targets.csv').resolve()}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    config = load_config(args.config)

    if args.command == "doctor":
        try:
            result = NorgateProvider(config.data).doctor()
        except NorgateUnavailableError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            return 2
        result["ok"] = bool(result["updater_running"] and result["watchlist_available"])
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result["ok"] else 2

    if args.command == "demo":
        data = SyntheticProvider().load()
    else:
        provider_name = args.provider or config.data.provider
        if args.max_symbols is not None:
            config = replace(config, data=replace(config.data, max_symbols=args.max_symbols))
        if provider_name == "synthetic":
            data = SyntheticProvider().load()
        else:
            try:
                data = NorgateProvider(config.data, workers=args.workers).load()
            except NorgateUnavailableError as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 2

    engine = BacktestEngine(data, config.portfolio, config.risk)
    outcome = run_research(engine, config.search, config.validation)
    output_dir = write_report(outcome, data, config, args.output)
    _print_summary(output_dir, outcome.status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
