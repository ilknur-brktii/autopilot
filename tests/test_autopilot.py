import json
import textwrap

import pytest

from autopilot.cli import main
from autopilot.config import ConfigError, load_config
from autopilot.runner import run_job
from autopilot.state import StateStore
from autopilot.transforms import parse_number

SHOP_V1 = """
<html><body>
  <div class="product"><h2>Laptop Pro 14</h2><span class="price">32.499,00 TL</span><a href="/p/laptop">x</a></div>
  <div class="product"><h2>USB-C Hub</h2><span class="price">899,90 TL</span><a href="/p/hub">x</a></div>
  <div class="product"><h2>Monitor 27</h2><span class="price">7.250 TL</span><a href="/p/monitor">x</a></div>
</body></html>
"""
SHOP_V2 = SHOP_V1.replace("899,90", "749,90").replace(
    "</body>", '<div class="product"><h2>Webcam HD</h2><span class="price">1.199 TL</span><a href="/p/cam">x</a></div></body>')


def price_job(base, tmp_path):
    return {
        "name": "price-watch",
        "source": {"type": "html", "url": f"{base}/shop", "items": "div.product",
                   "fields": {"title": "h2", "price": ".price", "link": "a@href"}},
        "transforms": [
            {"type": "parse_number", "fields": ["price"]},
            {"type": "diff", "key": "link", "watch": ["price"]},
        ],
        "sinks": [{"type": "json", "path": str(tmp_path / "out.json")}],
    }


@pytest.mark.parametrize("raw,expected", [
    ("32.499,00 TL", 32499.0), ("$1,299.90", 1299.9), ("899,90", 899.9), ("7.250 TL", 7250.0),
    ("1,000", 1000.0), ("12", 12.0), ("free", None), (None, None), (5, 5),
])
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


def test_html_source_and_change_detection(server, tmp_path):
    base, pages = server
    pages["/shop"] = (200, "text/html", SHOP_V1)
    state = StateStore(tmp_path / "s.db")
    job = price_job(base, tmp_path)

    r1 = run_job(job, state)
    assert r1.ok and r1.fetched == 3 and r1.new == 3 and r1.changed == 0
    out = json.loads((tmp_path / "out.json").read_text())["items"]
    assert out[0]["link"] == f"{base}/p/laptop"          # relative links are made absolute
    assert out[0]["price"] == 32499.0

    r2 = run_job(job, state)                            # nothing changed
    assert r2.ok and r2.emitted == 0

    pages["/shop"] = (200, "text/html", SHOP_V2)
    r3 = run_job(job, state)
    assert r3.new == 1 and r3.changed == 1
    items = {i["title"]: i for i in json.loads((tmp_path / "out.json").read_text())["items"]}
    assert items["USB-C Hub"]["previous_price"] == 899.9 and items["USB-C Hub"]["price"] == 749.9
    assert "Webcam HD" in items


def test_failed_sink_keeps_items_new_for_retry(server, tmp_path, monkeypatch):
    base, pages = server
    pages["/shop"] = (200, "text/html", SHOP_V1)
    state = StateStore(tmp_path / "s.db")
    job = price_job(base, tmp_path)
    job["sinks"] = [{"type": "telegram", "token": "x", "chat_id": "1"}]

    import autopilot.sinks as sinks

    def fail(*a, **k):
        raise ConnectionError("telegram down")

    monkeypatch.setattr(sinks.http, "post", fail)
    r = run_job(job, state)
    assert not r.ok and "Telegram delivery failed" in r.error
    assert state.count("price-watch") == 0               # rolled back

    sent = []
    monkeypatch.setattr(sinks.http, "post", lambda url, json=None, **k: sent.append(json))
    r = run_job(job, state)
    assert r.ok and r.new == 3 and len(sent) == 1
    assert "Laptop Pro 14" in sent[0]["text"]


def test_dry_run_does_not_touch_state(server, tmp_path):
    base, pages = server
    pages["/shop"] = (200, "text/html", SHOP_V1)
    state = StateStore(tmp_path / "s.db")
    r = run_job(price_job(base, tmp_path), state, dry_run=True)
    assert r.ok and r.new == 3
    assert state.count("price-watch") == 0
    assert not (tmp_path / "out.json").exists()


def test_http_json_rss_and_filters(server, tmp_path):
    base, pages = server
    pages["/api"] = (200, "application/json", json.dumps({"data": {"coins": [
        {"symbol": "BTC", "quote": {"usd": 97000}}, {"symbol": "DOGE", "quote": {"usd": 0.31}}]}}))
    pages["/feed"] = (200, "application/rss+xml", textwrap.dedent("""\
        <rss><channel>
          <item><title>Remote Python developer</title><link>https://jobs/1</link><guid>1</guid></item>
          <item><title>Office Java role</title><link>https://jobs/2</link><guid>2</guid></item>
        </channel></rss>"""))
    state = StateStore(":memory:")

    api_job = {"name": "coins", "source": {"type": "http_json", "url": f"{base}/api", "items_path": "data.coins",
                                           "fields": {"symbol": "symbol", "usd": "quote.usd"}},
               "transforms": [{"type": "filter", "where": [{"field": "usd", "op": "gt", "value": 1}]}],
               "sinks": [{"type": "json", "path": str(tmp_path / "coins.json")}]}
    assert run_job(api_job, state).emitted == 1

    rss_job = {"name": "jobs", "source": {"type": "rss", "url": f"{base}/feed"},
               "transforms": [{"type": "filter", "where": [{"field": "title", "op": "contains", "value": "python"}]},
                              {"type": "diff", "key": "id"}],
               "sinks": [{"type": "csv", "path": str(tmp_path / "jobs.csv")}]}
    r = run_job(rss_job, state)
    assert r.emitted == 1
    assert "Remote Python developer" in (tmp_path / "jobs.csv").read_text()


def test_robots_txt_is_respected(server, tmp_path):
    base, pages = server
    pages["/robots.txt"] = (200, "text/plain", "User-agent: *\nDisallow: /private\n")
    pages["/private"] = (200, "text/html", SHOP_V1)
    job = price_job(base, tmp_path)
    job["source"]["url"] = f"{base}/private"
    r = run_job(job, StateStore(":memory:"))
    assert not r.ok and "robots.txt" in r.error
    del pages["/robots.txt"]


def test_config_env_expansion_and_validation(tmp_path, monkeypatch):
    cfg_file = tmp_path / "c.yml"
    cfg_file.write_text(textwrap.dedent("""\
        jobs:
          - name: demo
            source: {type: static, items: [{title: a}]}
            sinks:
              - {type: telegram, token: "${TG_TOKEN}", chat_id: "${TG_CHAT:-42}"}
        """))
    with pytest.raises(ConfigError, match="TG_TOKEN"):
        load_config(cfg_file)
    monkeypatch.setenv("TG_TOKEN", "abc")
    cfg = load_config(cfg_file)
    assert cfg["jobs"][0]["sinks"][0] == {"type": "telegram", "token": "abc", "chat_id": "42"}

    cfg_file.write_text("jobs:\n  - name: x\n    source: {type: nope}\n    sinks: [{type: console}]\n")
    with pytest.raises(ConfigError, match="unknown source"):
        load_config(cfg_file)


def test_cli_run_and_history(tmp_path, capsys):
    cfg_file = tmp_path / "c.yml"
    cfg_file.write_text(textwrap.dedent("""\
        jobs:
          - name: hello
            source: {type: static, items: [{title: first, id: 1}, {title: second, id: 2}]}
            transforms: [{type: diff, key: id}]
            sinks: [{type: console, header: "New: {new_count}", template: "* {title}"}]
        """))
    state = str(tmp_path / "s.db")
    assert main(["run", str(cfg_file), "--state", state]) == 0
    out = capsys.readouterr().out
    assert "New: 2" in out and "* second" in out
    assert main(["history", "--state", state]) == 0
    assert "hello" in capsys.readouterr().out
    assert main(["validate", str(cfg_file)]) == 0


def test_diff_without_watch_reports_changes(tmp_path):
    state = StateStore(":memory:")
    job = {"name": "w", "source": {"type": "static", "items": [{"id": 1, "title": "a"}]},
           "transforms": [{"type": "diff", "key": "id"}],
           "sinks": [{"type": "json", "path": str(tmp_path / "o.json")}]}
    assert run_job(job, state).new == 1
    job["source"]["items"] = [{"id": 1, "title": "b"}]
    r = run_job(job, state)
    assert r.ok and r.changed == 1, r.error
    item = json.loads((tmp_path / "o.json").read_text())["items"][0]
    assert item["previous_title"] == "a" and item["title"] == "b"


def test_filter_and_sort_survive_messy_values(tmp_path):
    items = [{"t": "a", "p": "1.299,90 TL"}, {"t": "b", "p": 15}, {"t": "c", "p": None}, {"t": "d", "p": "n/a"}]
    job = {"name": "m", "source": {"type": "static", "items": items},
           "transforms": [{"type": "filter", "where": [{"field": "p", "op": "lt", "value": 100}]},
                          {"type": "sort", "by": "p"}],
           "sinks": [{"type": "json", "path": str(tmp_path / "o.json")}]}
    r = run_job(job, StateStore(":memory:"))
    assert r.ok, r.error
    assert [i["t"] for i in json.loads((tmp_path / "o.json").read_text())["items"]] == ["b"]

    job["transforms"] = [{"type": "sort", "by": "p"}]
    assert run_job(job, StateStore(":memory:")).ok


def test_csv_header_grows_with_new_columns(tmp_path):
    out = tmp_path / "o.csv"
    base = {"name": "c", "transforms": [], "sinks": [{"type": "csv", "path": str(out), "timestamp": False}]}
    run_job({**base, "source": {"type": "static", "items": [{"a": 1}]}}, StateStore(":memory:"))
    run_job({**base, "source": {"type": "static", "items": [{"a": 2, "b": 3}]}}, StateStore(":memory:"))
    import csv as _csv
    rows = list(_csv.DictReader(out.open()))
    assert rows == [{"a": "1", "b": ""}, {"a": "2", "b": "3"}]


def test_secrets_are_redacted_from_errors(tmp_path, monkeypatch):
    import requests
    import autopilot.sinks as sinks
    token = "123456789:AAHsecretSecretSecretSecret_xyz"  # noqa: S105  fake token
    cfg_file = tmp_path / "c.yml"
    cfg_file.write_text("jobs:\n  - name: s\n    source: {type: static, items: [{title: x}]}\n"
                        "    sinks: [{type: telegram, token: \"${TG}\", chat_id: \"1\"}]\n")
    monkeypatch.setenv("TG", token)
    cfg = load_config(cfg_file)

    def fail(url, **k):
        raise requests.HTTPError(f"401 Client Error for url: {url}")

    monkeypatch.setattr(sinks.http, "post", fail)
    state = StateStore(tmp_path / "s.db")
    r = run_job(cfg["jobs"][0], state)
    assert not r.ok and token not in r.error
    assert all(token not in (row[-1] or "") for row in state.last_runs())

    from autopilot.redact import redact
    assert token not in redact(f"https://api.telegram.org/bot{token}/sendMessage")
