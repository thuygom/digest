"""Replay the real baseline/candidate collection schedulers with synthetic I/O.

Workers run in the same deployed image, without networking or writable production
volumes. This measures scheduling and checks evidence preservation, not LLM quality.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time
from unittest.mock import patch


async def handle(case):
    from digest import sources
    spans, seen = [], {}
    started = time.perf_counter()

    async def capture(name, result):
        begin = time.perf_counter()
        try:
            await asyncio.sleep({"logo": .02, "website": .06, "dart": .04}[name])
            if case.get("failure") == name:
                raise ValueError("controlled collector failure")
            if name == "logo":
                result["logo"] = {"image_url": "https://example.com/logo.png"}
            else:
                result["sources"].append({"source_id": name + "-1", "page_url": "https://example.com/" + name,
                    "text": {"website": "Product A supports factory energy monitoring.", "dart": "Revenue: 100 KRW; period: 2025; separate accounts."}[name]})
                if name == "dart":
                    result["metrics"] = {"revenue": {"value": 100, "unit": "KRW", "source_id": "dart-1"}}
        finally:
            spans.append({"name": name, "start_ms": (begin-started)*1000,
                "end_ms": (time.perf_counter()-started)*1000,
                "duration_ms": (time.perf_counter()-begin)*1000,
                "status": "error" if case.get("failure") == name else "success", "resource": "io", "depends_on": []})

    async def logo(company, result):
        await capture("logo", result)
    async def website(company, result):
        await capture("website", result)
    async def dart(company, year, quarter, result):
        await capture("dart", result)
    async def connectors(company, year, quarter, **kwargs):
        existing = kwargs["existing"]
        seen.update(sources=sorted(row["source_id"] for row in existing["sources"]),
                    metrics=existing.get("metrics", {}))
        return {"results": [], "tiers": {}}

    config = {"connectors": {"website": {"enabled": not case.get("disable_website")},
                             "dart": {"enabled": not case.get("disable_dart")}}}
    with patch("digest.logos.collect_logo", logo), patch.object(sources, "collect_website", website), \
         patch.object(sources, "collect_dart", dart), patch("connector.core.load_config", return_value=config), \
         patch("connector.core.collect", connectors):
        result = await sources.collect({"name": "Example", "accountId": "must-not-enter-traces"}, 2026, 3)
    return {"output": {"sources": sorted(result["sources"], key=lambda row: row["source_id"]),
                        "metrics": result.get("metrics", {}), "logo": bool(result.get("logo")),
                        "gaps": sorted(result["gaps"]), "connector_input": seen},
            "spans": spans, "calls": 0, "cost_usd": 0}


def judge(output, expected):
    if not isinstance(output, dict):
        return {"exact_source_facts": False, "metrics_preserved": False, "partial_failure_visible": False,
                "logo_preserved": False, "dependency_closure": False}
    ids = [row["source_id"] for row in output["sources"]]
    return {"exact_source_facts": ids == expected["ids"] and all(
                row["text"] == expected["texts"][row["source_id"]] for row in output["sources"]),
            "metrics_preserved": output["metrics"] == expected["metrics"],
            "partial_failure_visible": output["gaps"] == expected["gaps"],
            "logo_preserved": output["logo"] is True,
            "dependency_closure": output["connector_input"]["sources"] == expected["ids"]
                                  and output["connector_input"]["metrics"] == expected["metrics"]}


async def evaluate_main(args):
    from applied_opt.evaluation import Case, evaluate
    from applied_opt.process import ProcessRunner
    from applied_opt.planning import sensitivity, work_from_spans
    worker = Path(args.applied_opt) / "applied_opt/worker.py"
    probe = Path(__file__).resolve()

    def runner(source):
        return ProcessRunner(["docker", "run", "--rm", "-i", "--network", "none", "--read-only",
            "--tmpfs", "/tmp:size=32m", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/app:/harness",
            "-v", str(Path(source).resolve()) + ":/app:ro", "-v", str(probe) + ":/harness/probe.py:ro",
            "-v", str(worker.resolve()) + ":/harness/worker.py:ro", args.image,
            "python", "/harness/worker.py", "probe:handle"], ready_timeout_s=30)

    cases = []
    for name, options in [("complete", {}), ("website_failure", {"failure": "website"}),
                          ("dart_failure", {"failure": "dart"}), ("website_disabled", {"disable_website": True})]:
        ids = [key + "-1" for key in ("dart", "website")
               if options.get("failure") != key and not options.get("disable_" + key)]
        metrics = {"revenue": {"value": 100, "unit": "KRW", "source_id": "dart-1"}} if "dart-1" in ids else {}
        expected = {"ids": ids, "metrics": metrics,
            "gaps": [options["failure"] + "_collection_incomplete"] if options.get("failure") else [],
            "texts": {"website-1": "Product A supports factory energy monitoring.",
                      "dart-1": "Revenue: 100 KRW; period: 2025; separate accounts."}}
        cases.append(Case(name, options, expected))
    async with runner(args.baseline) as baseline, runner(args.candidate) as candidate:
        # One smoke invocation per variant, outside the 48-invocation paired plan.
        for variant in (baseline, candidate):
            smoke = await variant(cases[0].payload)
            if not all(judge(smoke.output, cases[0].expected).values()):
                raise RuntimeError("Collection smoke gate failed")
        report = await evaluate(baseline, candidate, cases, judge, repetitions=5, warmups=1,
                                max_invocations=48, timeout_s=5, kind="synthetic_io_real_scheduler")
        observation = await candidate(cases[0].payload)
    report["extra_invocations"] = {"smoke": 2, "sensitivity_trace": 1, "paid": 0}
    report["controls"] = {"image": args.image, "network": "none", "production_volumes": "not mounted",
                          "model_calls": 0, "baseline": args.baseline, "candidate": args.candidate}
    report["sensitivity"] = sensitivity(work_from_spans(observation.spans), concurrency=3)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({k: report[k] for k in ("kind", "baseline", "candidate", "gate") if k in report}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--applied-opt", required=True, help="Directory containing the applied_opt package")
    parser.add_argument("--output", required=True)
    asyncio.run(evaluate_main(parser.parse_args()))
