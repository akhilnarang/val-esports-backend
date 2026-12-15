"""Run the /ask eval suite against a model: ``uv run python -m tests.eval.run --help``."""

import asyncio
import json
import statistics
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from pydantic_evals.reporting import EvaluationReport

from app.constants import LLMApiFormat
from app.core.config import settings
from tests.eval import harness
from tests.eval.cases import CASES, AskCase
from tests.eval.page_replay import MAX_LIVE_REQUESTS, Mode
from tests.eval.world import eval_world

cli = typer.Typer(add_completion=False)


def summarize(runs: list[tuple[bool, harness.AskRun]]) -> dict:
    """Aggregate one run of the suite.

    :param runs: Each case's verdict and run.
    :return: Pass count and latency, turn, tool-call, token, and page statistics.
    """
    latencies = sorted(run.latency_seconds for _, run in runs)
    count = len(runs)

    def mean(values: list[int]) -> float:
        return round(sum(values) / count, 2)

    return {
        "passed": sum(passed for passed, _ in runs),
        "total": count,
        "latency_median_s": round(statistics.median(latencies), 1),
        "latency_p90_s": round(latencies[min(count - 1, round(0.9 * (count - 1)))], 1),
        "mean_llm_turns": mean([run.llm_turns for _, run in runs]),
        "mean_tool_calls": mean([len(run.tools) for _, run in runs]),
        "mean_input_tokens": round(mean([run.input_tokens for _, run in runs])),
        "mean_cached_input_tokens": round(mean([run.cached_input_tokens for _, run in runs])),
        "mean_output_tokens": round(mean([run.output_tokens for _, run in runs])),
        "live_page_fetches": sum(run.live_page_fetches for _, run in runs),
        "pages_replayed": sum(run.pages_replayed for _, run in runs),
        "pages_missing": sum(len(run.pages_missing) for _, run in runs),
    }


async def _evaluate(cases: list[AskCase], concurrency: int, mode: Mode, max_live_requests: int) -> EvaluationReport:
    async with eval_world(mode, max_live_requests) as world:
        if mode is Mode.RECORD:
            typer.echo(
                f"Recording: {len(world.pages.urls())} pages held, {len(world.pages.live_requests())} live "
                f"requests sent so far, at most {max_live_requests} in total, one every 3 seconds."
            )

        async def ask(case: AskCase) -> harness.AskRun:
            return await harness.run_case(case, world)

        with harness.metered_model_calls(), harness.canned_tools(cases):
            return await harness.build_dataset(cases).evaluate(
                ask, name=settings.LLM_MODEL, max_concurrency=concurrency, progress=False
            )


@cli.command()
def main(
    model: Annotated[str | None, typer.Option(help="Model name; defaults to LLM_MODEL.")] = None,
    base_url: Annotated[
        str | None, typer.Option(envvar="LLM_BASE_URL", help="OpenAI-format base URL of the provider.")
    ] = None,
    api_format: Annotated[
        LLMApiFormat | None, typer.Option(help="responses or chat; defaults to LLM_API_FORMAT.")
    ] = None,
    only: Annotated[list[str] | None, typer.Option(help="Case id to run; repeat for several.")] = None,
    concurrency: Annotated[int, typer.Option(min=1, help="Cases run at once.")] = 2,
    out: Annotated[Path | None, typer.Option(help="Write the JSON report here.")] = None,
    record: Annotated[bool, typer.Option(help="Fetch and save pages the recording lacks (throttled).")] = False,
    max_live_requests: Annotated[
        int, typer.Option(help="With --record: live page requests allowed in total, over every recording run.")
    ] = MAX_LIVE_REQUESTS,
) -> None:
    """Run the /ask eval suite against one model and print a pass/fail line per case."""
    if record and concurrency != 1:
        raise typer.BadParameter("--record runs one case at a time: pass --concurrency 1")
    if not (base_url or settings.LLM_BASE_URL):
        # Without it the SDK would send the key to its default endpoint.
        raise typer.BadParameter("set LLM_BASE_URL or pass --base-url")
    settings.LLM_BASE_URL = base_url or settings.LLM_BASE_URL
    settings.LLM_MODEL = model or settings.LLM_MODEL
    if api_format:
        settings.LLM_API_FORMAT = api_format

    cases = [case for case in CASES if not only or case.id in only]
    if not cases:
        raise typer.BadParameter(f"no case has the id {only}")
    report = asyncio.run(_evaluate(cases, concurrency, Mode.RECORD if record else Mode.REPLAY, max_live_requests))
    results = []
    for scored in report.cases:
        failed = {name: check.reason for name, check in scored.assertions.items() if not check.value}
        results.append((not failed, scored.output, scored.name, failed))
        run = scored.output
        typer.echo(
            f"[{'PASS' if not failed else 'FAIL'}] {scored.name}: {run.latency_seconds}s turns={run.llm_turns} "
            f"tools={run.tools} tokens={run.input_tokens}+{run.output_tokens} {failed or ''}"
        )
    for failure in report.failures:
        typer.echo(f"[ERROR] {failure.name}: the case could not be run")
    summary = {
        "model": settings.LLM_MODEL,
        "api_format": settings.LLM_API_FORMAT,
        **summarize([(passed, run) for passed, run, _, _ in results]),
        "errors": len(report.failures),
    }
    typer.echo(json.dumps(summary))
    if out:
        out.write_text(
            json.dumps(
                {
                    "summary": summary,
                    "cases": [
                        {"id": name, "passed": passed, "failed_checks": failed, **asdict(run)}
                        for passed, run, name, failed in results
                    ],
                },
                indent=1,
            )
        )
    raise typer.Exit(0 if summary["passed"] == summary["total"] and not report.failures else 1)


if __name__ == "__main__":
    cli()
