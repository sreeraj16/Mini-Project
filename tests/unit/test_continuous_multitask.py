"""Tests for continuous multi-task splitting, write synonyms, shortcuts, scroll, and false-positive guards."""

from __future__ import annotations

from services.agent_runtime_service.skydive_agents import (
    _extract_write_text,
    classify_step_intent,
    split_continuous_steps,
)


def test_open_notepad_and_write_chains_all_steps() -> None:
    cmd = "open notepad and write Hello world and then open calculator and then take a screenshot"
    steps = split_continuous_steps(cmd)
    intents = [classify_step_intent(s) for s in steps]
    assert steps == [
        "open notepad",
        "write Hello world",
        "open calculator",
        "take a screenshot",
    ]
    assert intents == ["launch", "type_text", "launch", "screenshot"]
    assert _extract_write_text(steps[1]) == "Hello world"


def test_write_synonyms_and_quotes() -> None:
    for phrase, expected in [
        ("write meeting notes at 4pm", "meeting notes at 4pm"),
        ('type "hello sreeraj"', "hello sreeraj"),
        ("enter review slides tomorrow", "review slides tomorrow"),
        ("add line second bullet point", "second bullet point"),
        ("write in notepad Hello team", "Hello team"),
        ("insert project update", "project update"),
    ]:
        assert classify_step_intent(phrase) == "type_text"
        assert _extract_write_text(phrase) == expected


def test_universal_shortcuts_and_scroll_intents() -> None:
    for phrase in (
        "press enter",
        "new line",
        "save",
        "save it",
        "save as",
        "select all",
        "undo",
        "redo",
        "new tab",
        "close tab",
        "refresh",
        "switch window",
        "show desktop",
        "press ctrl+s",
        "press ctrl a",
        "press alt f4",
    ):
        assert classify_step_intent(phrase) == "shortcut", f"Failed for: {phrase}"

    assert classify_step_intent("clear all") == "clear_all"
    assert classify_step_intent("scroll down") == "scroll_down"
    assert classify_step_intent("scroll up") == "scroll_up"


def test_chained_app_edit_save_not_hijacked_as_csv_workflow() -> None:
    steps = split_continuous_steps("open notepad and write Q1 notes and save it and then scroll down")
    intents = [classify_step_intent(s) for s in steps]
    assert intents == ["launch", "type_text", "shortcut", "scroll_down"]

    steps2 = split_continuous_steps("open excel and write Revenue")
    assert [classify_step_intent(s) for s in steps2] == ["launch", "type_text"]


def test_multi_step_workflow_stays_intact() -> None:
    goal = (
        "Open my Documents folder, find the project CSV files, analyse the data, "
        "calculate monthly totals, create an Excel workbook with charts, generate a Word report, "
        "and save everything in a new output folder."
    )
    steps = split_continuous_steps(goal)
    assert len(steps) == 1
    assert classify_step_intent(steps[0]) == "workflow"


def test_universal_hands_free_voice_intents() -> None:
    from services.agent_runtime_service.skydive_agents import _safe_eval_math

    assert classify_step_intent("hello") == "conversation"
    assert classify_step_intent("what can you do") == "conversation"
    assert classify_step_intent("read screen") == "inspect_ui"
    assert classify_step_intent("click Save") == "click_ui"
    assert classify_step_intent("double click") == "double_click"
    assert classify_step_intent("right click") == "right_click"
    assert classify_step_intent("lock screen") == "lock_screen"
    assert classify_step_intent("shut down pc") == "power_blocked"
    assert classify_step_intent("snap left") == "shortcut"
    assert classify_step_intent("open start menu") == "shortcut"
    assert classify_step_intent("play lo-fi music on youtube") == "url"
    assert classify_step_intent("what is 25 times 4") == "math"
    assert _safe_eval_math("what is 25 times 4") == 100.0
    assert _safe_eval_math("calculate 15% of 200") == 30.0

    chain = split_continuous_steps("open youtube and then scroll down and then snap left")
    assert [classify_step_intent(s) for s in chain] == ["launch", "scroll_down", "shortcut"]
