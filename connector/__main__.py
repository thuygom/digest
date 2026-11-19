"""python -m connector list|enable|disable|collect. No paid calls on list/toggle."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile

from .core import CONFIG, collect, inventory, load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(os.getenv("DIGEST_CONNECTOR_CONFIG") or CONFIG))
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--state", choices=["enabled", "disabled"])
    listing.add_argument("--tier", type=int, choices=[1, 2, 3])
    for command in ("enable", "disable"):
        sub.add_parser(command).add_argument("names", nargs="+")
    run = sub.add_parser("collect")
    run.add_argument("--company", type=Path, required=True, help="Registered company JSON (no account/person context)")
    run.add_argument("--year", type=int, required=True)
    run.add_argument("--quarter", type=int, required=True)
    run.add_argument("--only", nargs="+")
    run.add_argument("--cutoff", help="Analysis cutoff YYYY-MM-DD; default current UTC date")
    run.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = load_config(args.config)
    if args.command in {"enable", "disable"}:
        unknown = set(args.names) - config["connectors"].keys()
        if unknown:
            parser.error("Unknown connectors: " + ",".join(sorted(unknown)))
        # Persist the file's values, not unrelated environment overrides.
        original = json.loads(args.config.read_text())
        for name in args.names:
            original["connectors"][name]["enabled"] = args.command == "enable"
        with tempfile.NamedTemporaryFile(mode="w", dir=args.config.parent, delete=False) as stream:
            json.dump(original, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        Path(stream.name).replace(args.config)
        print(json.dumps({"enabled": args.command == "enable", "connectors": args.names}))
    elif args.command == "list":
        rows = inventory(config)
        rows = [r for r in rows if (args.state is None or r["enabled"] == (args.state == "enabled"))
                and (args.tier is None or r["tier"] == args.tier)]
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        company = json.loads(args.company.read_text())
        result = asyncio.run(collect(company, args.year, args.quarter, only=args.only, config=config, cutoff=args.cutoff))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Export raw evidence privately; report publication remains in the existing pipeline.
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(result, stream, ensure_ascii=False, indent=2)
        print(json.dumps({"output": str(args.output), "statuses": {r["provider"]: r["status"] for r in result["results"]},
                          "tiers": {k: len(v) for k, v in result["tiers"].items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
