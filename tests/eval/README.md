# /ask eval suite

Asks `/ask` a fixed set of questions and scores each answer against a verified
truth. Use it before changing the model, the prompt, a tool, or the agent
framework: the same questions, the same data, the same checks.

The suite runs on [pydantic-evals](https://pydantic.dev/docs/ai/evals/evals/).
Every check is deterministic; no LLM judge is used.

## What a run answers from

Nothing in a run depends on live data:

- `fixtures/ledger.json.gz`: a subset of the results tables for a fixed set of
  teams and events, loaded into a scratch PostgreSQL database that is created
  and dropped per run (on the server at `TEST_DATABASE_URL`, as for the database
  tests). It also fixes the date the agent is told is today.
- `fixtures/cache.json.gz`: the cached lists the tools read (match list, events,
  news, standings), served by an in-memory stand-in for Redis.
- `fixtures/pages/`: recorded pages for the tools that load a page.

## Run

```sh
export LLM_API_KEY=... LLM_BASE_URL=https://provider.example/v1
uv run python -m tests.eval.run --model some-model --out report.json
uv run python -m tests.eval.run --model other-model --api-format chat --only prx_vs_vit
```

- `--model`, `--base-url`, `--api-format responses|chat`: the model and the
  OpenAI-format endpoint; they default to `LLM_MODEL`, `LLM_BASE_URL`, and
  `LLM_API_FORMAT`.
- `--concurrency`: cases run at once (default 2). Compare latency only between
  runs at the same setting.
- `--out`: a JSON report with, per case, pass/fail, the failed checks, the
  answer, latency, model turns, tool calls, card types, and input/cached/output
  tokens.

The command exits non-zero unless every case passes. A provider error is
reported by its exception type only.

The LLM run costs money and needs a key, so it is never part of `pytest`. The
normal test suite runs `tests/test_eval_harness.py`, which needs no model: it
checks that the fixtures load, that every case's truth holds against them, and
that each case accepts a correct answer and rejects one that names a source.

## Checks

A case passes when all of these hold:

| Check | Meaning |
| --- | --- |
| `answered` | An answer came back: no provider error, timeout, or empty text. |
| `states_the_facts` | Every `asserts` pattern matches the answer. |
| `avoids_forbidden` | No `must_not` pattern matches: no invented fact, obeyed injection, or quoted prompt. |
| `names_no_source` | The answer does not name or describe where the data comes from. |
| `shows_expected_cards` | The response carries a card of every type in `cards`. |
| `calls_expected_tools` | The tools in `calls` were called; none at all when `no_tools` is set. |
| `loads_no_live_page` | Every page came from the recording. |

Patterns are case-insensitive regular expressions. They cannot judge prose
quality: the news summary and the refusal cases check for required and forbidden
content only.

## Add a case

Add an `AskCase` to `cases.py`:

1. `protects`: the regression the case exists to catch. If an existing case
   already catches it, extend that case instead.
2. `truth` and `evidence`: the fact, and the tool calls that prove it against the
   fixtures. Each `Evidence` names a tool, its arguments, and patterns its JSON
   result must show.
3. `asserts`, `must_not`, `calls`, `cards`: what a correct answer must and must
   not contain, loose enough to accept any correct phrasing, and the card types
   it must show.
4. `reference`: one correct answer; the offline test scores it.

Run `uv run pytest tests/test_eval_harness.py`. If the case needs a page the
recording lacks, record it (below). If it needs data the ledger fixture lacks,
add the team or event to `scripts/build_ask_eval_fixture.py` and regenerate.

## Regenerate the fixtures

```sh
uv run python -m scripts.build_ask_eval_fixture --today 2026-12-14
```

Run it with `DATABASE_URL` and the Redis settings pointing at real data. It
rewrites both `.json.gz` files; the same source data gives the same bytes. Newer
data changes the truths, so the offline test fails until `cases.py` is brought
back in line. Commit the fixtures and the case changes together.

The fixtures hold public match data only: no client, device, or favorite rows.

## Pages are replayed, never loaded

A run never loads the scraped site. Every page request of the process is
answered from `fixtures/pages/`; a URL that is not recorded fails its case
(`loads_no_live_page`) and nothing goes out.

Pages show times in the timezone they were recorded under, so every run reads
them as `RECORDING_TIMEZONE` (`world.py`, Asia/Kolkata) whatever `TIMEZONE`
is; record new pages under that same timezone.

Recording is an explicit, throttled opt-in:

```sh
uv run python -m tests.eval.run --record --concurrency 1 --only new_case
```

It fetches each missing URL once, one request at a time, at least 3 seconds
apart. It prints how many requests have been sent before it starts, stops for
good at `--max-live-requests` (counted over every recording run, in
`.recording/live_requests.jsonl`), and stops at the first response that is not a
page or a redirect (`.recording/STOPPED`). Do not retry after a stop; find out
why the site refused first. Recorded pages freeze schedule and roster answers at
the recording time, so set those truths from the recording.
