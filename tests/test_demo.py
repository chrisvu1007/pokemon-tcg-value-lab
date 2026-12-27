import httpx
import pytest

from scripts.export_demo import render, snapshot


def test_offline_demo_refuses_live_data():
    def respond(request):
        return httpx.Response(200, json={"data_mode": "live"})

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError, match="synthetic fixtures"):
            snapshot(client)


def test_offline_demo_escapes_script_end():
    output = render([{"name": "</script><img onerror=alert(1)>"}])
    assert output.count("</script>") == 1
    assert "<img" not in output
    assert "default-src 'none'" in output
    assert "/* data */" not in output
