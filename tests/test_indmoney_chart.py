"""The marks on INDmoney's chart, on a stand-in page with the same chart functions."""

import json
import os
from datetime import datetime, timedelta

import pytest

from odta.monitor.indmoney_chart import Overview, mark, read_signals, read_zones, save_plan

NOW = datetime(2027, 1, 1, 10, 30)

PAGE = """<body><iframe id="tradingview_1"></iframe><script>
const T = s => Date.parse(s + '+05:30') / 1000, days = [];
for (let d = new Date('2026-09-01T00:00Z'); d < new Date('2027-01-02T00:00Z'); d.setUTCDate(d.getUTCDate() + 1))
  if (d.getUTCDay() % 6) days.push(d.toISOString().slice(0, 10));
const daily = days.map((d, i) => [T(d + 'T09:15'), 25000, 25100 + i, 24900 - (days.length - i), 25050]);
const minutes = (size, n) => days.slice(-n).flatMap(d => {
  const out = [], end = d === '2027-01-01' ? T(d + 'T10:30') : T(d + 'T15:30');
  for (let t = T(d + 'T09:15'), i = 0; t <= end; t += size * 60, i++) {
    const c = 25000 + [0, 10, 20, 10, 0, -10, -20, -10][i % 8]; out.push([t, c, c + 5, c - 5, c]);
  }
  return out;
});
let res = '1', shapes = {}, next = 1; window.removed = []; window.studies = [{id: 'v1', name: 'Volume'}, {id: 'v2', name: 'Volume'}]; window.resets = 0;
const chart = {resolution: () => res, setResolution: (r, f) => { res = r; setTimeout(f, 5); },
  exportData: async () => ({data: res === '1D' ? daily : minutes(+res, 6).slice(-(window.loaded || 9999))}),
  createShape: async (p, o) => { const id = 's' + next++; shapes[id] = {...p, ...o}; return id; },
  createMultipointShape: async (p, o) => { if (window.noBoxes) throw new Error("no"); const id = 's' + next++; shapes[id] = {points: p, ...o}; return id; },
  getAllShapes: () => Object.keys(shapes).map(id => ({id})),
  getAllStudies: () => window.studies,
  removeEntity: id => { delete shapes[id]; removed.push(id); },
  setVisibleRange: async () => {}, resetData: () => { window.resets++; }};
window.drawnShapes = () => Object.values(shapes);
document.querySelector('iframe').contentWindow.tradingViewApi =
  {activeChart: () => chart, resetCache() {}, applyOverrides() {}};
</script></body>"""

ENTER = {"id": "a", "event": "ENTER", "setup": "indicator_stack", "time": "2027-01-01T10:02:00", "side": "CE", "spot": 25010,
         "option_symbol": "NIFTY05JAN2725000CE", "entry_premium": 150, "stop_premium": 90,
         "index_stop": 24960, "index_target": 25090}
EXIT = ENTER | {"event": "EXIT", "time": "2027-01-01T10:20:00", "spot": 25090, "exit_reason": "target"}


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        except api.Error:
            pytest.skip("no browser installed")
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    page.clock.set_fixed_time(NOW.isoformat() + "+05:30")
    page.set_content(PAGE)
    yield page
    page.close()


def write(folder, *events, checked=None):
    checked = checked or datetime.now().isoformat()
    (folder / "latest.json").write_text(json.dumps(
        {"checked_at": checked, "action": "NO_TRADE", "reason": "No setup gives a signal now",
         "previous_high": 25160.5, "support": 24985.2, "resistance": None}
    ))
    lines = "".join(json.dumps(e) + "\n" for e in events)
    (folder / "2027-01-01.jsonl").write_text(lines + '{"id": "half')


@pytest.fixture
def run(page, tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.replace(tzinfo=tz)

    monkeypatch.setattr("odta.monitor.indmoney_chart.datetime", Clock)

    def go(*events, view=("5", 1), planned=None):
        write(tmp_path, *events, checked=NOW.isoformat())
        return mark(page, view, tmp_path, planned, settle=10)

    return go


def texts(page):
    return [s["text"] for s in page.evaluate("drawnShapes()")]


def test_levels_of_completed_days_are_drawn_once(run, page):
    result = run()
    drawn = texts(page)
    assert any(t.startswith("Resistance:") and "5-day high" in t and "3-month high" in t for t in drawn)
    assert any(t.startswith("Support:") and "3-month low" in t for t in drawn)
    assert result["last"] == "10:30"
    assert run() and texts(page) == drawn


def test_entry_stop_and_target_then_exit(run, page):
    run(ENTER)
    drawn = texts(page)
    assert {"SKIP 45%, avg Rs +300 | Paper: entry", "Stop-loss", "Target"} <= set(drawn)
    assert any("NIFTY05JAN2725000CE at 150" in t for t in drawn)
    run(ENTER, EXIT)
    drawn = texts(page)
    assert {"SKIP 45%, avg Rs +300 | Paper: entry", "SKIP 45%, avg Rs +300 | Paper: exit, target"} <= set(drawn)
    assert "Stop-loss" not in drawn


def test_pair_that_is_not_traded_says_so(run, page):
    run(ENTER | {"tradable": False})
    assert "SKIP 45%, avg Rs +300 | Info only, not traded: entry" in texts(page)


def test_reload_draws_everything_again(run, page):
    run(ENTER)
    before = sorted(texts(page))
    page.set_content(PAGE)
    page.evaluate("delete window.__odta")
    run(ENTER)
    assert sorted(texts(page)) == before


def test_line_deleted_by_hand_comes_back(run, page):
    run(ENTER)
    before = sorted(texts(page))
    page.evaluate("() => { const c = document.querySelector('iframe').contentWindow.tradingViewApi"
                  ".activeChart(); c.removeEntity(c.getAllShapes()[0].id) }")
    run(ENTER)
    assert sorted(texts(page)) == before


def test_five_day_view(run):
    assert run(view=("15", 5))["drawn"]


def test_page_without_chart_waits(page, run):
    page.set_content("<body></body>")
    assert "waiting" in run()


def test_status_has_the_heaviest_stocks(tmp_path):
    latest = {"checked_at": NOW.isoformat(), "action": "NO_TRADE", "reason": "No setup"}
    for agents, text in (({}, "NO TRADE. No setup"), ({"heavyweights": {"group": "PUT"}},
                         "NO TRADE. Top 7 stocks PUT (info only). No setup")):
        (tmp_path / "latest.json").write_text(json.dumps(latest | {"agents": agents}))
        assert read_signals(tmp_path, NOW)[0].endswith(text)


def test_status_of_a_stopped_agent(tmp_path):
    write(tmp_path, ENTER, checked=(NOW - timedelta(minutes=9)).isoformat())
    status, _, events = read_signals(tmp_path, NOW)
    assert status.startswith("Agent is not running")
    assert [e["id"] for e in events] == ["a"]


def test_no_signal_files(tmp_path):
    assert read_signals(tmp_path, NOW) == ("Agent has not written a signal yet", {}, [])


def test_levels_of_the_agent_are_labelled_apart_from_the_official_ones(run, page):
    run()
    drawn = texts(page)
    assert any("previous day high (official)" in t for t in drawn)
    assert any("previous day high before 15:30" in t for t in drawn)
    assert "Support: swing low (agent)" in drawn


def test_candle_size_picked_by_the_person_is_kept(run, page):
    page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=PAGE))
    page.goto("https://chart.test/")
    run()
    page.evaluate("document.querySelector('iframe').contentWindow.tradingViewApi"
                  ".activeChart().setResolution('15', () => {})")
    run()
    page.reload()
    run()
    assert page.evaluate("document.querySelector('iframe').contentWindow.tradingViewApi"
                         ".activeChart().resolution()") == "15"


def test_close_lines_do_not_share_a_label_place(run, page):
    run(ENTER | {"index_stop": 25009.5, "index_target": 25010.5})
    places = [(s["overrides"]["horzLabelsAlign"], s["overrides"]["vertLabelsAlign"])
              for s in page.evaluate("drawnShapes()") if s["text"] in ("Stop-loss", "Target")
              or "premium stop" in s["text"]]
    assert len(places) == len(set(places)) == 3


def test_browser_sandbox_stays_on(monkeypatch, tmp_path):
    from odta.monitor import indmoney_chart

    class Chromium:
        def launch_persistent_context(self, **options):
            return options

    monkeypatch.setattr(indmoney_chart, "home", lambda: tmp_path)
    options = indmoney_chart.open_browser(type("P", (), {"chromium": Chromium()}))
    assert options["chromium_sandbox"] is True


def test_second_volume_indicator_is_removed(run, page):
    run()
    assert page.evaluate("removed") == ["v2"]


LINE = {"price": 24985.0, "side": "CE", "takeable": False, "text": "SKIP 29%, avg Rs -174 | PLAN CE entry: dip"}


def lines_of(page):
    return {s["text"]: s["overrides"] for s in page.evaluate("drawnShapes()") if "overrides" in s}


def test_possible_entries_are_thin_and_dotted_and_takeable_ones_thick(run, page):
    good = LINE | {"price": 25030.0, "takeable": True, "text": "TAKEABLE 80%, avg Rs +90 | X CE entry: now"}
    run(planned={"note": "1 possible entry at 55% or above", "pairs": [], "lines": [LINE, good]})
    drawn = lines_of(page)
    skip, take = drawn[LINE["text"]], drawn[good["text"]]
    assert (skip["linestyle"], skip["linewidth"]) == (1, 1)
    assert take["linewidth"] == 4
    assert "1 possible entry at 55% or above" in page.inner_text("#odta-status")


def test_lines_at_one_price_share_it(run, page):
    target = LINE | {"side": "PE", "text": "SKIP 29% | PLAN PE target, or exit at 15:00"}
    run(planned={"note": "", "pairs": [], "lines": [LINE, target]})
    assert f"{LINE['text']} + {target['text']}" in texts(page)


def test_open_and_closed_plan_pairs(run, page):
    pair = {"side": "PE", "minute": 600, "entry": 25020, "stop": 25031, "target": 24980,
            "exit_minute": None, "exit": None, "reason": None}
    run(planned={"note": "", "lines": [], "pairs": [pair]})
    drawn = lines_of(page)
    entry = drawn["SKIP 29%, avg Rs -174 | PLAN PE entered here on paper, 10:00"]
    assert (entry["linestyle"], entry["linewidth"]) == (0, 2)
    assert "SKIP 29% | PLAN PE stop-loss" in drawn
    closed = pair | {"exit_minute": 615, "exit": 24980, "reason": "target"}
    run(planned={"note": "", "lines": [], "pairs": [closed]})
    assert {"PE in", "PE out: target"} <= set(texts(page))
    assert "SKIP 29% | PLAN PE stop-loss" not in texts(page)


def test_plan_comes_from_the_candles_of_the_chart(run):
    plan = Overview()
    assert plan.update([run()["candles"]], [], NOW)
    assert plan.now["pairs"] or plan.now["lines"]
    assert all(line["text"].startswith("SKIP ") for line in plan.now["lines"])
    assert not plan.update([run()["candles"]], [], NOW)


def test_sizes_without_five_minutes_give_no_plan(run):
    assert run(view=("15", 5))["candles"] is None


def test_plan_stays_with_the_chart_that_has_most_candles(run):
    full = run()["candles"]
    cut = next(i for i, r in enumerate(full["rows"]) if r[0] >= full["rows"][-1][0] - 86400)
    short = full | {"rows": full["rows"][cut:]}
    plan = Overview()
    plan.update([short, full], [], NOW)
    best = plan.now
    assert not plan.update([None, short], [], NOW + timedelta(seconds=30))  # the better one is loading
    assert plan.now is best
    plan.update([None, short], [], NOW + timedelta(seconds=120))  # the better one is gone
    assert plan.now is not best
    assert plan.update([None, None], [], NOW + timedelta(seconds=600)) and plan.now is None


def test_line_of_both_directions_has_its_own_color(run, page):
    put = LINE | {"side": "PE", "text": "SKIP 45% | STACK PE exit"}
    run(planned={"note": "", "pairs": [], "lines": [LINE, put]})
    both = lines_of(page)[f"{LINE['text']} + {put['text']}"]["linecolor"]
    run(planned={"note": "", "pairs": [], "lines": [LINE]})
    assert lines_of(page)[LINE["text"]]["linecolor"] != both


def test_status_box_follows_the_chart_when_the_page_scrolls(run, page):
    page.evaluate("document.body.style.height = '3000px'")
    run()
    page.evaluate("scrollTo(0, 60)")
    page.wait_for_timeout(700)
    gap = page.evaluate("document.querySelector('iframe').getBoundingClientRect().bottom"
                        " - document.getElementById('odta-status').getBoundingClientRect().top")
    assert abs(gap - 40) < 1


def test_marks_stay_while_the_chart_has_only_some_candles(run, page):
    run(ENTER)
    before = texts(page)
    page.evaluate("window.loaded = 4")
    assert "waiting" in run(ENTER) and texts(page) == before
    assert [("waiting" in run(ENTER)) for _ in range(3)] == [True, True, False]
    page.evaluate("window.loaded = 0")
    assert "waiting" not in run(ENTER)


@pytest.mark.parametrize("name", ["exportData", "createShape"])
def test_chart_between_two_loads_is_no_error(run, page, name):
    run()
    before = texts(page)
    page.evaluate("""name => { const c = document.querySelector('iframe').contentWindow.tradingViewApi.activeChart();
        window.kept = c[name]; c[name] = async () => { throw new Error('time scale points range is null'); } }""", name)
    assert "waiting" in run(ENTER)
    assert set(before) <= set(texts(page))
    page.evaluate("name => { document.querySelector('iframe').contentWindow.tradingViewApi.activeChart()[name] = kept }", name)
    for _ in range(2):
        result = run(ENTER)
    assert "waiting" not in result
    assert "SKIP 45%, avg Rs +300 | Paper: entry" in texts(page)


def block(side, low, text="Demand order block, fresh | SKIP 34%", at="2027-01-01T09:45"):
    time = int(datetime.fromisoformat(at + "+05:30").timestamp())
    return {"side": side, "low": low, "high": low + 20, "time": time, "text": text}


def write_zones(folder, zones, levels=(), checked=NOW):
    (folder / "zones.json").write_text(json.dumps(
        {"checked_at": checked.isoformat(), "zones": zones, "levels": list(levels)}))


def boxes(page):
    return [s for s in page.evaluate("drawnShapes()") if s.get("shape") == "rectangle"]


def test_order_blocks_of_zone_desk_are_boxes(run, page, tmp_path):
    near, far = block(1, 24950), block(1, 24900)
    write_zones(tmp_path, [near, far, block(-1, 25060, "Supply order block, tested | SKIP 34%")])
    assert run()["blocks"] == 2  # the one-day chart has the nearest on each side
    drawn = boxes(page)
    assert {b["text"] for b in drawn} == {near["text"], "Supply order block, tested | SKIP 34%"}
    first = next(b for b in drawn if b["text"] == near["text"])
    assert [p["price"] for p in first["points"]] == [24970, 24950]
    assert first["points"][0]["time"] == near["time"] and first["lock"]
    run()
    assert boxes(page) == drawn
    write_zones(tmp_path, [near])
    assert run()["blocks"] == 1 and len(boxes(page)) == 1
    assert run(view=("15", 5))["blocks"] == 1


def test_five_day_chart_has_two_order_blocks_on_a_side(run, page, tmp_path):
    write_zones(tmp_path, [block(1, 24950), block(1, 24900), block(1, 24850)])
    assert run(view=("15", 5))["blocks"] == 2


def test_liquidity_joins_a_level_at_the_same_price(run, page, tmp_path):
    write_zones(tmp_path, [], [{"side": -1, "price": 24986.0, "text": "liquidity x2"},
                               {"side": 1, "price": 25042.0, "text": "liquidity"}])
    run()
    drawn = texts(page)
    assert "Support: swing low (agent), liquidity x2" in drawn
    assert "Resistance: liquidity" in drawn


def test_old_order_blocks_are_not_drawn(run, page, tmp_path):
    write_zones(tmp_path, [block(1, 24950)], checked=NOW - timedelta(minutes=9))
    assert run()["blocks"] == 0
    assert "Zone desk is not running" in page.inner_text("#odta-status")
    assert read_zones(tmp_path / "none", NOW)["zones"] == []


def test_refused_order_blocks_leave_the_other_marks(run, page, tmp_path):
    write_zones(tmp_path, [block(1, 24950)])
    page.evaluate("window.noBoxes = true")
    result = run(ENTER)
    assert "waiting" not in result and "Stop-loss" in texts(page)
    assert "could not be drawn" in page.inner_text("#odta-status")


def test_possible_entries_are_saved_for_zone_desk(tmp_path, capsys):
    save_plan(tmp_path, None, NOW)
    assert not list(tmp_path.iterdir())
    save_plan(tmp_path, {"note": "n", "lines": [], "pairs": []}, NOW)
    assert json.loads((tmp_path / "plan.json").read_text())["checked_at"] == NOW.isoformat()
    save_plan(tmp_path / "missing", {"note": "n"}, NOW)  # only a message
    assert "did not get" in capsys.readouterr().out
