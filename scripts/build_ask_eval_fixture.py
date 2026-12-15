"""Build the pinned data the /ask eval suite runs on, from a database and Redis that hold real data.

Writes ``tests/eval/fixtures/ledger.json.gz`` (a subset of the ledger tables for a fixed set of teams
and events) and ``tests/eval/fixtures/cache.json.gz`` (the cached lists the tools read). Rerun it only
to change the fixture on purpose: every case's truth in ``tests/eval/cases.py`` is verified against
these files, so the offline eval test fails until the truths are brought back in line.

Usage (from the repo root), with DATABASE_URL and the Redis settings pointing at the source data:
    uv run python -m scripts.build_ask_eval_fixture --today 2026-12-14
"""

import asyncio
import gzip
import json
from datetime import date, datetime
from pathlib import Path
from typing import Annotated

import typer
from redis.asyncio import Redis
from sqlalchemy import FromClause, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.models import (
    EventRecord,
    MapRecord,
    MatchRecord,
    RankingResult,
    RiotMatch,
    Team,
    TeamCircuit,
    TeamElo,
)
from app.services import ledger_store

FIXTURES = Path(__file__).parent.parent / "tests" / "eval" / "fixtures"
# Every match these teams ever played is kept, so their records and head-to-heads are complete.
FOCUS_TEAMS = ["624", "120", "1034", "474", "2059", "2", "6961", "2593", "188", "11058"]
# Every match of these events is kept, so "who won" and stage questions are complete.
FOCUS_EVENTS = ["2283", "2760", "2765", "2766", "3121"]
# Names the cases ask about: every team one of them may mean is kept, so namesakes still compete.
TEAM_TERMS = ["PRX", "Paper Rex", "100T", "NRG", "TL", "Team Liquid", "Team Vitality", "Sentinels", "LOUD", "Fnatic"]
TEAM_TERMS += ["C9", "G2 Esports", "zzzznobody"]
# Matches whose stored round data is kept, without account identifiers or the positions a radar view needs.
ROUND_DATA_MATCHES = ["799377"]
CACHE_KEYS = ["matches", "events", "news", "standings_2026"]
_POSITION_KEYS = {"playerLocations", "victimLocation", "plantPlayerLocations", "defusePlayerLocations"}
_POSITION_KEYS |= {"plantLocation", "defuseLocation"}
# Account details of each player that nothing reads; the in-game name is kept for answers.
_ACCOUNT_KEYS = {"tagLine", "partyId", "playerCard", "playerTitle", "accountLevel", "competitiveTier"}

cli = typer.Typer(add_completion=False)


def _plain(value: object) -> object:
    """Make one column value JSON-serializable.

    :param value: Column value as the driver returned it.
    :return: The value, with dates as ISO strings and enums as their values.
    """
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return getattr(value, "value", value)


def _without_positions(value: object) -> object:
    """Drop every player and spike position, and the players' account details, from a stored game.

    :param value: Any part of the game's JSON.
    :return: The same structure without position or account keys.
    """
    if isinstance(value, dict):
        return {
            key: _without_positions(item)
            for key, item in value.items()
            if key not in _POSITION_KEYS and key not in _ACCOUNT_KEYS
        }
    if isinstance(value, list):
        return [_without_positions(item) for item in value]
    return value


def _player_ids(value: object) -> set[str]:
    """Collect every account identifier in a stored game.

    :param value: Any part of the game's JSON.
    :return: The identifiers found under ``puuid`` keys.
    """
    if isinstance(value, dict):
        found = {value["puuid"]} if isinstance(value.get("puuid"), str) else set()
        return found.union(*(_player_ids(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_player_ids(item) for item in value))
    return set()


def _without_account_ids(game: object) -> object:
    """Replace the account identifiers of a stored game with short aliases, wherever they appear.

    :param game: The game's JSON.
    :return: The same game with ``player-N`` in place of each identifier.
    """
    text = json.dumps(game)
    for number, account in enumerate(sorted(_player_ids(game)), start=1):
        text = text.replace(account, f"player-{number:02d}")
    return json.loads(text)


async def _rows(session: AsyncSession, table: FromClause, *conditions) -> dict:
    """Read the selected rows of one table in primary-key order.

    :param session: Session on the source database.
    :param table: Table to read.
    :param conditions: Which rows to keep.
    :return: The table's column names and rows.
    """
    columns = [column.name for column in table.columns]
    result = await session.execute(select(table).where(*conditions).order_by(*table.primary_key))
    return {"columns": columns, "rows": [[_plain(value) for value in row] for row in result.all()]}


async def _ledger(session: AsyncSession) -> dict[str, dict]:
    """Select the ledger subset.

    :param session: Session on the source database.
    :return: Table name to its columns and rows, in an order that satisfies the foreign keys.
    """
    matches = MatchRecord.__table__
    kept_matches = or_(
        matches.c.team_a_id.in_(FOCUS_TEAMS), matches.c.team_b_id.in_(FOCUS_TEAMS), matches.c.event_id.in_(FOCUS_EVENTS)
    )
    match_rows = await _rows(session, matches, kept_matches)
    match_ids = [row[match_rows["columns"].index("id")] for row in match_rows["rows"]]
    team_ids = set(FOCUS_TEAMS)
    for column in ("team_a_id", "team_b_id"):
        team_ids |= {row[match_rows["columns"].index(column)] for row in match_rows["rows"]} - {None}
    for term in TEAM_TERMS:
        team_ids |= {found.id for found in await ledger_store.find_teams(session, term, 8)}
    event_ids = {row[match_rows["columns"].index("event_id")] for row in match_rows["rows"]}

    teams = await _rows(session, Team.__table__, Team.id.in_(team_ids))
    for row in teams["rows"]:
        for column in ("logo", "riot_logo"):
            row[teams["columns"].index(column)] = None
    rounds = await _rows(session, RiotMatch.__table__, RiotMatch.vlr_match_id.in_(ROUND_DATA_MATCHES))
    for row in rounds["rows"]:
        data, link = rounds["columns"].index("data"), rounds["columns"].index("link")
        row[data] = _without_account_ids(_without_positions(row[data]))
        row[link] = {**row[link], "reason": ""}
    return {
        "teams": teams,
        "events": await _rows(session, EventRecord.__table__, EventRecord.id.in_(event_ids)),
        "matches": match_rows,
        "maps": await _rows(session, MapRecord.__table__, MapRecord.match_id.in_(match_ids)),
        "team_elo": await _rows(session, TeamElo.__table__, TeamElo.team_id.in_(team_ids)),
        "team_circuits": await _rows(session, TeamCircuit.__table__, TeamCircuit.team_id.in_(team_ids)),
        "ranking_results": await _rows(session, RankingResult.__table__, RankingResult.match_id.in_(match_ids)),
        "riot_matches": rounds,
    }


def _write(path: Path, payload: dict) -> None:
    """Write a fixture as gzipped JSON whose bytes depend only on its content.

    :param path: File to write.
    :param payload: Fixture content.
    :return: None.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as packed:
        packed.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
    print(f"{path.name}: {path.stat().st_size // 1024} KiB")


async def _build(today: str) -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    redis = Redis(host=settings.REDIS_HOST, port=settings.REDIS_PORT, password=settings.REDIS_PASSWORD or None)
    try:
        async with async_sessionmaker(engine)() as session:
            tables = await _ledger(session)
        for name, table in tables.items():
            print(f"{name}: {len(table['rows'])} rows")
        _write(FIXTURES / "ledger.json.gz", {"today": today, "tables": tables})
        cached = {key: await redis.get(key) for key in CACHE_KEYS}
        _write(FIXTURES / "cache.json.gz", {key: json.loads(value) for key, value in cached.items() if value})
    finally:
        await redis.aclose()
        await engine.dispose()


@cli.command()
def main(
    today: Annotated[str, typer.Option(help="The date the suite treats as today, YYYY-MM-DD.")],
) -> None:
    """Write the ledger and cache fixtures of the /ask eval suite."""
    asyncio.run(_build(date.fromisoformat(today).isoformat()))


if __name__ == "__main__":
    cli()
