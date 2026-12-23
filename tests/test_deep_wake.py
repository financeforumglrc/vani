"""Wake words: Deep, Deep ki Vani and Vani all stay active."""
from unittest.mock import Mock

import pytest

from vani import launch, quick
from vani.app import Worker
from vani.voice import split_wake


@pytest.mark.parametrize("text, expected", [
    ("Hey Deep, open Chrome", "open Chrome"),
    ("Deep, open YouTube", "open YouTube"),
    ("Deep open notepad", "open notepad"),
    ("hey deep", ""),
    ("Deep ki Vani, open YouTube", "open YouTube"),
    ("Hey Deep ki Vaani, open Gmail", "open Gmail"),
    ("deep ki vani play 2048", "play 2048"),
    ("Hey Vani, open my camera", "open my camera"),
    ("Vani, open Gmail", "open Gmail"),
    ("Deep, sleep", "sleep"),
    ("Hey Deep, go to sleep", "go to sleep"),
    ("Hey Deepu, open my camera", "open my camera"),
    ("Deepu, open YouTube", "open YouTube"),
])
def test_all_three_names_wake(text, expected):
    called, command = split_wake(text)
    assert called is True
    assert command == expected


def test_hindi_wake_names():
    called, command = split_wake("\u0926\u0940\u092a, \u092f\u0942\u091f\u094d\u092f\u0942\u092c \u0916\u094b\u0932\u094b")
    assert called and command.startswith("\u092f\u0942\u091f\u094d\u092f\u0942\u092c")
    called, command = split_wake("\u0926\u0940\u092a \u0915\u0940 \u0935\u093e\u0923\u0940, \u0915\u0948\u092e\u0930\u093e \u0916\u094b\u0932\u094b")
    assert called and command.startswith("\u0915\u0948\u092e\u0930\u093e")


@pytest.mark.parametrize("text", [
    "deep learning is fun", "deep sleep is good", "deep sea diving", "I told Vani about lunch",
    "Deepak is here", "keep the deep thought for later", "Deepti, open Chrome", "Vanilla ice cream",
    "dip stick", "I said hey Deep to my friend yesterday", "that is a deep work session",
])
def test_false_wakes(text):
    called, _ = split_wake(text)
    assert called is False


@pytest.mark.parametrize("text, expected", [
    ("Hey Deep, open my camera", "camera"),
    ("Deep ki Vani, open camera", "camera"),
    ("Hey Deepu, open my camera", "camera"),
    ("Vani, open notepad", "notepad"),
    ("Hey Deep, open YouTube", None),  # website, not an app launch
])
def test_wake_names_reach_launch_and_quick(text, expected):
    called, command = split_wake(text)
    assert called
    assert launch.request(text) == expected
    if expected:
        assert quick.parse(command) == ("launch", expected)
    else:
        assert quick.parse(command) == ("sites", ["https://youtube.com/"])


def test_on_wake_runs_local_commands_without_ai():
    w = Worker.__new__(Worker)
    w._start_task = Mock()
    for text, check in [("Hey Deep, open YouTube", lambda a: a[0] == "sites"),
                        ("Deep ki Vani, what time is it", lambda a: a[0] == "answer"),
                        ("Hey Vani, open my camera", lambda a: a == ("launch", "camera")),
                        ("Deep, play 2048", lambda a: a == ("game", ()))]:
        w._start_task.reset_mock()
        w._on_wake(text, None)
        w._start_task.assert_called_once()
        assert check(quick.parse(w._start_task.call_args.args[0]))


def test_on_wake_sleep_command_does_not_open_conversation():
    w = Worker.__new__(Worker)
    w._start_task = Mock()
    w.close_talk = Mock()
    w._on_wake("Hey Deep, sleep", None)
    w.close_talk.assert_called_once_with("you said so")
    w._start_task.assert_not_called()
