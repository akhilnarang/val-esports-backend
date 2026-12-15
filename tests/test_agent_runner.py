from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic_ai import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.agent.guards import REJECTED_ANSWER
from app.agent.runner import run_ask
from app.exceptions import ScrapingError


def _tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]


def _scripted(calls: list[ToolCallPart], answers: list[str], seen: list[list[ModelMessage]]) -> FunctionModel:
    """Build a model that issues the tool calls on its first turn and then gives the answers in order."""

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(messages)
        if len(seen) == 1 and calls:
            return ModelResponse(parts=list(calls))
        return ModelResponse(parts=[TextPart(answers[min(len(seen) - (2 if calls else 1), len(answers) - 1)])])

    return FunctionModel(respond)


@pytest.mark.asyncio
async def test_run_ask_uses_a_tool_then_returns_an_answer(monkeypatch):
    monkeypatch.setattr("app.agent.runner.settings.LLM_DEBUG", True)
    seen: list[list[ModelMessage]] = []
    model = _scripted(
        [ToolCallPart("search", {"category": "teams", "term": "100T"})], ["100T have no match scheduled."], seen
    )
    found = SimpleNamespace(model_dump=lambda mode=None: {"id": "120", "name": "100 Thieves", "category": "teams"})

    with patch("app.services.search.get_data", new=AsyncMock(return_value=[found])):
        result = await run_ask("when does 100T play next", None, model)

    assert result.answer == "100T have no match scheduled."
    assert result.tools_used == [{"tool": "search", "args": {"category": "teams", "term": "100T"}}]
    assert "100 Thieves" in _tool_returns(seen[-1])[0].model_response_str()


@pytest.mark.asyncio
async def test_run_ask_turns_a_tool_failure_into_an_answer(monkeypatch):
    monkeypatch.setattr("app.agent.runner.settings.LLM_DEBUG", False)
    seen: list[list[ModelMessage]] = []
    model = _scripted([ToolCallPart("get_team", {"id": "624"})], ["I couldn't fetch that team right now."], seen)

    with patch(
        "app.services.team.get_team_data",
        new=AsyncMock(side_effect=ScrapingError(url="https://vlr.gg/team/624", upstream_status=500)),
    ):
        result = await run_ask("team info", None, model)

    assert result.answer == "I couldn't fetch that team right now."
    shown = _tool_returns(seen[-1])[0].model_response_str()
    # The model sees that the lookup failed, never which upstream failed, so no source name reaches an answer.
    assert "error" in shown and "VLR" not in shown and "ScrapingError" not in shown


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        (["Paper Rex won, per vlr.gg.", "Paper Rex won."], "Paper Rex won."),
        # Regression: a model that keeps naming its source must not get that answer through.
        (["Paper Rex won, per vlr.gg.", "VLR says Paper Rex won."], REJECTED_ANSWER),
    ],
)
async def test_run_ask_has_an_answer_naming_its_source_rewritten_once(answers, expected):
    result = await run_ask("who won", None, _scripted([], answers, []))

    assert result.answer == expected


@pytest.mark.asyncio
async def test_run_ask_stops_loading_live_pages_at_the_cap(monkeypatch):
    # Regression: one question must not fan out into unbounded page loads.
    monkeypatch.setattr("app.agent.runner.settings.LLM_MAX_LIVE_TOOL_CALLS", 1)
    seen: list[list[ModelMessage]] = []
    calls = [ToolCallPart("get_team", {"id": team_id}, tool_call_id=team_id) for team_id in ("624", "2")]
    team_data = AsyncMock(return_value=SimpleNamespace(model_dump=lambda **_: {"name": "Paper Rex"}))

    with patch("app.services.team.get_team_data", new=team_data):
        await run_ask("compare the rosters", None, _scripted(calls, ["Only one roster is available."], seen))

    assert team_data.await_count == 1
    assert sum("budget exhausted" in part.model_response_str() for part in _tool_returns(seen[-1])) == 1
