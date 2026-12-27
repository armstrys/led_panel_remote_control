"""tools/push_config.py: the pusher must present the key, and refuse to run without one."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import push_config  # noqa: E402


def test_the_key_is_sent_as_a_bearer_and_absent_key_is_refused(monkeypatch, capsys):
    seen = {}

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"server_url": "http://x:8080"}).encode()

    def fake_urlopen(request, timeout=None):
        seen["auth"] = request.get_header("Authorization")
        seen["method"] = request.get_method()
        return Reply()

    monkeypatch.setattr(push_config.urllib.request, "urlopen", fake_urlopen)
    assert push_config.call("board", 8088, "GET", key="k") == {"server_url": "http://x:8080"}
    assert seen == {"auth": "Bearer k", "method": "GET"}

    monkeypatch.setattr(sys, "argv", ["push_config.py", "--host", "board", "--show"])
    monkeypatch.delenv("CONFIG_KEY", raising=False)
    with pytest.raises(SystemExit):
        push_config.main()
