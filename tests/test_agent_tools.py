from datetime import date

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent.toolset import match_details, team_record
from app.constants import Circuit
from app.core import connections
from app.db.migrations import upgrade_to_head
from app.db.models import EventRecord, MapRecord, MatchRecord, Team


def _match(match_id: str, played_on: date, team_a_id: str, team_b_id: str, scores: tuple[int, int] | None):
    return MatchRecord(
        id=match_id,
        event_id="10",
        stage="Playoffs: Grand Final",
        played_on=played_on,
        team_a_id=team_a_id,
        team_b_id=team_b_id,
        team_a_score=scores[0] if scores else None,
        team_b_score=scores[1] if scores else None,
        patch=None,
        source="test",
        ingested_at=0,
    )


@pytest.mark.asyncio
async def test_team_record_counts_filtered_series_and_maps_from_the_teams_side(monkeypatch, make_database):
    # Regression: a series the team is listed second in must not be read with the scores swapped.
    database_url = make_database()
    await upgrade_to_head(database_url)
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(connections, "subscription_sessions", sessions)
    async with sessions.begin() as session:
        session.add(EventRecord(id="10", name="Valorant Masters Test 2026", circuit=Circuit.VCT))
        session.add_all(
            Team(id=team_id, name=name, source="test", first_seen_at=0, last_fetched_at=0)
            for team_id, name in (("1", "Subject"), ("2", "Rival"), ("3", "Other"))
        )
        await session.flush()
        session.add_all(
            [
                _match("100", date(2026, 3, 1), "1", "2", (2, 1)),
                _match("101", date(2026, 6, 1), "2", "1", (2, 0)),
                _match("102", date(2026, 7, 1), "2", "1", None),
                _match("103", date(2026, 8, 1), "1", "3", (2, 0)),
                _match("104", date(2025, 8, 1), "1", "2", (2, 0)),
            ]
        )
        await session.flush()
        session.add_all(
            [
                MapRecord(match_id="100", map_index=0, name="Lotus", team_a_score=13, team_b_score=5),
                MapRecord(match_id="101", map_index=0, name="Lotus", team_a_score=13, team_b_score=11),
                MapRecord(match_id="103", map_index=0, name="Lotus", team_a_score=13, team_b_score=2),
            ]
        )

    result = await team_record(
        team_id="1", opponent_id="2", event="masters 2026", stage="grand final", date_from="2026-01-01", limit=1
    )
    # Regression: a model sends "" for an optional argument it does not use.
    unfiltered = await team_record(team_id="1", opponent_id="", event="", stage="", date_from="")
    details = await match_details(match_id="101")
    await engine.dispose()

    assert result.series.model_dump() == {"played": 3, "won": 1, "lost": 1, "unscored": 1}
    assert [tally.model_dump() for tally in result.maps] == [
        {"map": "Lotus", "played": 2, "won": 1, "lost": 1, "unscored": 0}
    ]
    assert [(row.match_id, row.opponent, row.score, row.opponent_score) for row in result.matches] == [
        ("102", "Rival", None, None)
    ]
    assert unfiltered.series.played == 5
    # Map scores stay in the series' own team order, which here lists the subject second.
    assert (details["team_a"], details["team_b"], details["team_a_score"]) == ("Rival", "Subject", 2)
    assert details["maps"] == [{"number": 1, "map": "Lotus", "team_a_score": 13, "team_b_score": 11}]
