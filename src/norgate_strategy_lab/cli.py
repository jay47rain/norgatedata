from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys

from .anti_spin import AntiSpinController, AntiSpinError, load_json, validate_authority
from .config import load_config
from .data.norgate import NorgateProvider, NorgateUnavailableError
from .data.synthetic import SyntheticProvider
from .engine import BacktestEngine
from .forward import load_candidate_manifest, record_forward_snapshot
from .reporting import write_report
from .validation import run_research
from .v2 import V2BacktestEngine, load_preregistration, run_v2_research
from .v2_reporting import write_v2_report
from .v3 import (
    V3BacktestEngine,
    load_v3_preregistration,
    run_v3_research,
    validate_v3_protocol,
)
from .v3_one_shot import V3OneShotError, V3OneShotGuard
from .v3_reporting import write_v3_report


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

    v2 = subcommands.add_parser(
        "research-v2",
        help="Run preregistered V2 development research without post-2024 data",
    )
    v2.add_argument("--v2-config", default="config/v2.toml")
    v2.add_argument("--preregistration", default="research/v2_preregistration.json")
    v2.add_argument("--seal-manifest", default="research/v2_candidate_manifest.json")
    v2.add_argument("--provider", choices=["norgate", "synthetic"], default=None)
    v2.add_argument("--workers", type=int, default=8)
    v2.add_argument("--output", default="artifacts")

    v3 = subcommands.add_parser(
        "research-v3",
        help="Run the frozen V3 protocol exactly once on Norgate data",
    )
    v3.add_argument("--v3-config", default="config/v3.toml")
    v3.add_argument(
        "--preregistration",
        default="research/v3_preregistration.json",
    )
    v3.add_argument(
        "--state",
        default="research/v3_evaluation_state.json",
    )
    v3.add_argument(
        "--result-manifest",
        default="research/v3_candidate_manifest.json",
    )
    v3.add_argument("--workers", type=int, default=8)
    v3.add_argument("--output", default="artifacts")

    forward = subcommands.add_parser(
        "forward-v2",
        help="Record a sealed V2 forward-observation snapshot without placing orders",
    )
    forward.add_argument("--v2-config", default="config/v2.toml")
    forward.add_argument("--manifest", default="research/v2_candidate_manifest.json")
    forward.add_argument("--ledger", default="forward/v2_ledger.csv")
    forward.add_argument("--provider", choices=["norgate", "synthetic"], default=None)
    forward.add_argument("--workers", type=int, default=8)

    anti_spin = subcommands.add_parser(
        "anti-spin",
        help="Validate development contracts and record deterministic anti-spin decisions",
    )
    anti_spin.add_argument("action", choices=("authority", "admit", "record", "status"))
    anti_spin.add_argument("--authority", default=".ai/program-goal.json")
    anti_spin.add_argument("--contract", default=".ai/tasks/current.json")
    anti_spin.add_argument("--ledger", default=".ai/runs/progress.jsonl")
    anti_spin.add_argument("--event", help="JSON event path required by record")
    return parser


def _print_summary(output_dir: Path, status: str) -> None:
    print(f"STATUS={status}")
    print(f"OUTPUT={output_dir.resolve()}")
    print(f"REPORT={(output_dir / 'report.md').resolve()}")
    print(f"TARGETS={(output_dir / 'latest_targets.csv').resolve()}")


def _load_market_data(config, provider_name: str, workers: int):
    if provider_name == "synthetic":
        return SyntheticProvider(
            start_date=config.data.start_date,
            end_date=config.data.end_date or "2026-12-31",
        ).load()
    return NorgateProvider(config.data, workers=workers).load()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    if args.command == "anti-spin":
        try:
            if args.action == "authority":
                goal = validate_authority(load_json(args.authority))
                result = {
                    "state": "AUTHORITY_VALID",
                    "program_goal_id": goal["id"],
                    "immutable_hash": goal["immutable_hash"],
                }
            else:
                contract_path = args.contract if args.action in {"admit", "record"} else None
                controller = AntiSpinController.from_paths(
                    args.authority,
                    contract_path,
                    args.ledger,
                )
                if args.action == "admit":
                    result = controller.admit().as_dict()
                elif args.action == "record":
                    if not args.event:
                        raise AntiSpinError("--event is required for the record action")
                    result = controller.record_event(load_json(args.event))
                else:
                    result = controller.status()
        except (AntiSpinError, OSError, json.JSONDecodeError) as exc:
            print(
                json.dumps(
                    {"state": "REJECTED", "reason": str(exc)},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 3
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0

    config = load_config(args.config)

    if args.command == "research-v3":
        v3_config = load_config(args.v3_config)
        protocol = load_v3_preregistration(args.preregistration)
        try:
            validate_v3_protocol(protocol, v3_config)
        except (KeyError, TypeError, ValueError) as exc:
            print(f"ERROR: V3 preflight rejected: {exc}", file=sys.stderr)
            return 3
        if v3_config.data.provider != "norgate":
            print("ERROR: V3 one-shot evaluation requires Norgate", file=sys.stderr)
            return 3

        guard = V3OneShotGuard(args.state, args.preregistration)
        try:
            guard.begin()
        except V3OneShotError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3

        try:
            data = _load_market_data(v3_config, "norgate", args.workers)
            engine = V3BacktestEngine(
                data,
                v3_config.portfolio,
                v3_config.risk,
                protocol,
            )
            outcome = run_v3_research(
                engine,
                v3_config.validation,
                protocol,
            )
            output_dir, manifest = write_v3_report(
                outcome,
                data,
                v3_config,
                args.preregistration,
                args.result_manifest,
                args.output,
            )
            final_state = guard.complete(outcome.status, manifest)
        except Exception as exc:
            final_state = guard.fail(exc)
            print(
                json.dumps(
                    {
                        "status": final_state["terminal_decision"],
                        "state": final_state["status"],
                        "error_signature": final_state["error_signature"],
                        "order_authorized": False,
                    },
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 2

        print(f"STATUS={outcome.status}")
        print(f"OUTPUT={output_dir.resolve()}")
        print(f"REPORT={(output_dir / 'report.md').resolve()}")
        print(f"SEALED_FOR_FORWARD={manifest['sealed_for_forward']}")
        print(f"CANDIDATE_MANIFEST={Path(args.result_manifest).resolve()}")
        print(f"ONE_SHOT_STATE={final_state['status']}")
        print("ORDER_AUTHORIZED=False")
        return 0

    if args.command == "research-v2":
        v2_config = load_config(args.v2_config)
        provider_name = args.provider or v2_config.data.provider
        protocol = load_preregistration(args.preregistration)
        try:
            data = _load_market_data(v2_config, provider_name, args.workers)
        except NorgateUnavailableError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        engine = V2BacktestEngine(data, v2_config.portfolio, v2_config.risk)
        outcome = run_v2_research(
            engine, v2_config.search, v2_config.validation, protocol
        )
        output_dir, manifest = write_v2_report(
            outcome,
            data,
            v2_config,
            args.preregistration,
            args.seal_manifest,
            args.output,
        )
        print(f"STATUS={outcome.status}")
        print(f"OUTPUT={output_dir.resolve()}")
        print(f"REPORT={(output_dir / 'report.md').resolve()}")
        print(f"SEALED_FOR_FORWARD={manifest['sealed_for_forward']}")
        print(f"CANDIDATE_MANIFEST={Path(args.seal_manifest).resolve()}")
        return 0

    if args.command == "forward-v2":
        manifest = load_candidate_manifest(args.manifest)
        if not manifest.get("sealed_for_forward", False):
            print(
                json.dumps(
                    {
                        "status": "NO_SEALED_FORWARD_CANDIDATE",
                        "order_authorized": False,
                    },
                    indent=2,
                )
            )
            return 0
        v2_config = load_config(args.v2_config)
        latest_data_config = replace(v2_config.data, end_date="")
        v2_config = replace(v2_config, data=latest_data_config)
        provider_name = args.provider or v2_config.data.provider
        try:
            data = _load_market_data(v2_config, provider_name, args.workers)
        except NorgateUnavailableError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        engine = V2BacktestEngine(data, v2_config.portfolio, v2_config.risk)
        row, appended = record_forward_snapshot(
            manifest, data, engine, args.ledger
        )
        print(json.dumps(row | {"appended": appended}, indent=2, default=str))
        return 0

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
