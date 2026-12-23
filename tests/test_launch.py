from unittest.mock import Mock, patch
import pytest
from vani import launch


@pytest.mark.parametrize("words", ["open my camera of Windows", "Open the Windows Camera app.",
                                  "Hey Vani, open my camera", "please launch Camera", "open webcam"])
def test_camera_without_browser(words):
    from vani.app import Worker
    worker = Worker.__new__(Worker)
    worker.agent, worker.bridge, worker._finished = Mock(), Mock(), Mock()
    worker.agent.stop_event.is_set.return_value = False
    with patch.object(launch, "launch", return_value="ok") as start:
        worker._run_command(words)
        start.assert_called_once_with("camera")
    worker.agent.browser.state.assert_not_called()
    worker._finished.assert_called_once()


def test_local_wake():
    from vani.app import Worker
    w = Worker.__new__(Worker)
    w._start_task = Mock()
    w._on_wake("Hey Vani, open my camera of Windows", None)
    w._start_task.assert_called_once()
    assert launch.request(w._start_task.call_args.args[0]) == "camera"


def test_disambiguation():
    assert launch.request("open Google Chrome") == "chrome"
    for text in ("do not open camera", "open camera settings", "open a camera website",
                 "look at me", "take a picture", "open my camera and send a photo"):
        assert launch.request(text) is None

def test_bridge_auto_recovery():
    from vani.app import Worker
    from vani.browser import Browser
    from vani.everyday_chrome import EverydayChrome
    worker = Worker.__new__(Worker)
    worker.cfg = Mock(cdp_port=9222)
    worker.browser = EverydayChrome()
    first = worker._job_browser()
    assert isinstance(first, Browser) and first.bridge_fallback
    assert worker._job_browser() is not first
    worker.browser.link = Mock(conns=[object()])
    assert worker._job_browser() is worker.browser
    worker.browser.link = None
    worker.browser.wanted = "explicit profile"
    assert worker._job_browser() is worker.browser
