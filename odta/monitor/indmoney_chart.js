// Runs inside INDmoney's public Nifty chart page. Draws only: it never clicks and never touches orders.
// Called again and again with {resolution, view, status, agent, events, settle}. Returns a status, or {waiting: reason}.
async (input) => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const frame = document.querySelector('iframe[id^=tradingview]');
  let api, chart;
  try { api = frame.contentWindow.tradingViewApi; chart = api.activeChart(); } catch (e) {}
  if (!chart) return {waiting: /2fa|login/.test(location.pathname) ? 'INDmoney asks for a login' : 'The chart is loading'};

  const ist = seconds => new Date((seconds + 19800) * 1000).toISOString();
  const day = seconds => ist(seconds).slice(0, 10), clock = seconds => ist(seconds).slice(11, 16);
  const now = Date.now() / 1000, today = day(now);
  const candles = async () => {
    const data = await chart.exportData({includeTime: true, includeSeries: true, includedStudies: []});
    return data.data.map(r => Array.from(r)).map(r => ({t: r[0], h: r[2], l: r[3], c: r[4]}));
  };
  const show = async resolution => {
    if (chart.resolution() !== resolution) {
      await new Promise(done => { chart.setResolution(resolution, done); setTimeout(done, 6000); });
      await wait(input.settle);
    }
  };

  const saved = value => {  // the candle size the person picked in this tab, kept over a reload
    try {
      if (value) sessionStorage.setItem('odta-resolution', value);
      return sessionStorage.getItem('odta-resolution');
    } catch (e) { return null; }
  };
  let s = window.__odta;
  if (s && chart.resolution() !== s.resolution) saved(s.resolution = chart.resolution());
  if (!s || s.day !== today) {
    for (const item of Object.values(s ? s.drawn : {})) try { chart.removeEntity(item.id); } catch (e) {}
    await wait(input.settle);
    await show('1D');
    const closed = (await candles()).filter(c => day(c.t) < today);
    if (closed.length < 5) return {waiting: 'No daily candles yet'};
    const last = day(closed[closed.length - 1].t);
    const since = months => {  // the same date, months earlier, or that month's last day
      const [y, m, d] = last.split('-').map(Number), end = new Date(Date.UTC(y, m - months, 0)).getUTCDate();
      return new Date(Date.UTC(y, m - 1 - months, Math.min(d, end))).toISOString().slice(0, 10);
    };
    const span = (name, rows) => [
      {price: Math.max(...rows.map(r => r.h)), name: name + ' high', high: true},
      {price: Math.min(...rows.map(r => r.l)), name: name + ' low'}];
    const month = n => closed.filter(c => day(c.t) > since(n));
    s = {day: today, drawn: {}, refreshed: now, levels: [
      ...span('previous day', closed.slice(-1)).map(l => ({...l, name: l.name + ' (official)'})), ...span('5-day', closed.slice(-5)),
      ...span('1-month', month(1)), ...span('2-month', month(2)), ...span('3-month', month(3))]};
    s.resolution = saved() || input.resolution;
    await show(s.resolution);
    s.resolution = chart.resolution();
    try { api.applyOverrides({'paneProperties.topMargin': 15, 'paneProperties.bottomMargin': 10}); } catch (e) {}
    const rows = await candles(), days = [...new Set(rows.map(r => day(r.t)))];
    const shown = rows.filter(r => r.t >= rows[0].t && day(r.t) >= days[Math.max(0, days.length - input.view)]);
    const from = shown.length < 12 ? rows[Math.max(0, rows.length - 75)].t : shown[0].t;
    try { await chart.setVisibleRange({from, to: rows[rows.length - 1].t}, {percentRightMargin: 15}); } catch (e) {}
    window.__odta = s;
  } else if (now - s.refreshed >= 55) {  // the page does not always update by itself
    try { api.resetCache(); chart.resetData(); await wait(input.settle); } catch (e) {}
    s.refreshed = now;
  }

  // The person may have picked another candle size. The swing rule needs 5 minutes, so use the chart as it is
  // only for the last price, and today's swings only on the 5-minute chart.
  const rows = await candles(), lastCandle = rows[rows.length - 1], price = lastCandle.c;
  const mine = rows.filter(r => day(r.t) === today);
  const levels = [...s.levels];
  if (mine.length) {
    levels.push({price: Math.max(...mine.map(r => r.h)), name: "today's high", high: true},
                {price: Math.min(...mine.map(r => r.l)), name: "today's low"});
  }
  const agent = input.agent;
  // The agent's setups leave out the 15:30 candle, which holds the official close, as their tests did.
  const add = (value, name, high) => {
    if (value != null && !levels.some(l => Math.abs(l.price - value) < 0.05)) levels.push({price: value, name, high});
  };
  add(agent.previous_high, "previous day high before 15:30 (agent's entry rules)", true);
  add(agent.previous_low, "previous day low before 15:30 (agent's entry rules)");
  add(agent.resistance, 'nearest for the agent', true);
  add(agent.support, 'nearest for the agent');
  if (agent.support == null && agent.resistance == null && chart.resolution() === '5') {
    const done = mine.filter(r => r.t + 300 <= now), lows = [], highs = [];
    for (let i = 2; i < done.length - 2; i++) {
      const near = [i - 2, i - 1, i + 1, i + 2].map(j => done[j]), after = done.slice(i + 1), c = done[i];
      if (near.every(n => c.l < n.l) && after.every(a => a.c >= c.l)) lows.push(c);
      if (near.every(n => c.h > n.h) && after.every(a => a.c <= c.h)) highs.push(c);
    }
    const low = lows.filter(c => c.l < price).sort((a, b) => b.l - a.l)[0];
    const high = highs.filter(c => c.h > price).sort((a, b) => a.h - b.h)[0];
    if (low) levels.push({price: low.l, name: clock(low.t) + ' low'});
    if (high) levels.push({price: high.h, name: clock(high.t) + ' high', high: true});
  }

  const wanted = {};
  for (const level of levels) {  // levels at one price share a line
    const key = 'level ' + level.price.toFixed(2);
    (wanted[key] ||= {price: level.price, names: []}).names.push(level.name);
  }
  for (const line of Object.values(wanted)) {
    const above = line.price >= price;
    Object.assign(line, {kind: 'line', color: above ? '#9c27b0' : '#2962ff', dashed: true,
                         align: 'right', text: (above ? 'Resistance: ' : 'Support: ') + line.names.join(', ')});
  }
  const size = ({1: 60, 3: 180, 5: 300, 15: 900, 30: 1800, 60: 3600})[chart.resolution()] || 300;
  const trades = {};
  for (const e of input.events) (trades[e.id] ||= {})[e.event] = e;
  for (const [id, trade] of Object.entries(trades)) {
    const enter = trade.ENTER, exit = trade.EXIT, call = (enter || exit).side === 'CE';
    const note = (enter || exit).tradable === false ? 'Info only, not traded' : 'Paper';
    const at = e => Math.floor(Date.parse(e.time + '+05:30') / 1000 / size) * size;
    if (enter) {
      wanted[id + ' in'] = {kind: call ? 'arrow_up' : 'arrow_down', price: enter.spot, time: at(enter), color: '#131722', text: note + ': entry'};
      if (!exit) {
        const line = (price, color, text) => ({kind: 'line', price, color, align: 'center', text});
        wanted[id + ' entry'] = line(enter.spot, '#131722', `${note}: entry ${enter.option_symbol} at ${enter.entry_premium}, premium stop ${enter.stop_premium}`);
        if (enter.index_stop != null) wanted[id + ' stop'] = line(enter.index_stop, '#d32f2f', 'Stop-loss');
        if (enter.index_target != null) wanted[id + ' target'] = line(enter.index_target, '#00897b', 'Target');
      }
    }
    if (exit && exit.spot != null) {
      wanted[id + ' out'] = {kind: call ? 'arrow_down' : 'arrow_up', price: exit.spot, time: at(exit), color: '#e65100', text: `${note}: exit, ${exit.exit_reason}`};
    }
  }

  // Labels: trades in the middle, levels at the right, and elsewhere if another label is too close.
  let span = Math.max(...rows.slice(-75).map(r => r.h)) - Math.min(...rows.slice(-75).map(r => r.l));
  try {
    const seen = chart.getPanes()[0].getMainSourcePriceScale().getVisiblePriceRange();
    span = seen.to - seen.from;
  } catch (e) {}
  const height = Math.max(span, 1) * 20 / Math.max(frame.clientHeight - 120, 200), taken = [];
  const lines = Object.values(wanted).filter(w => w.kind === 'line');
  const order = {center: ['center', 'left', 'right'], right: ['right', 'left', 'center']};
  for (const line of lines.sort((a, b) => (a.dashed ? 1 : 0) - (b.dashed ? 1 : 0) || b.price - a.price)) {
    const slots = order[line.align].flatMap(align => [[align, 'bottom', 0.5], [align, 'top', -0.5]]);
    const free = ([align, , side]) =>
      taken.every(t => t.align !== align || Math.abs(t.at - line.price - side * height) >= height * 0.95);
    const [align, vertical, side] = slots.find(free) || slots[0];
    Object.assign(line, {align, vertical});
    taken.push({align, at: line.price + side * height});
  }

  const present = new Set(chart.getAllShapes().map(shape => shape.id));
  for (const [key, item] of Object.entries(s.drawn)) {
    const want = wanted[key];
    if (want && want.text === item.text && want.align === item.align && want.vertical === item.vertical && present.has(item.id)) continue;
    if (present.has(item.id)) chart.removeEntity(item.id);
    delete s.drawn[key];
  }
  for (const [key, w] of Object.entries(wanted)) {
    if (s.drawn[key]) continue;
    const base = {text: w.text, lock: true, disableSave: true, disableUndo: true};
    const id = w.kind === 'line'
      ? await chart.createShape({time: lastCandle.t, price: w.price}, {...base, shape: 'horizontal_line', overrides: {
          linecolor: w.color, textcolor: w.color, linewidth: 2, linestyle: w.dashed ? 2 : 0, showLabel: true,
          horzLabelsAlign: w.align, vertLabelsAlign: w.vertical, fontsize: 12}})
      : await chart.createShape({time: w.time, price: w.price}, {...base, shape: w.kind, overrides: {
          color: w.color, arrowColor: w.color, fontsize: 13}});
    s.drawn[key] = {id, text: w.text, align: w.align, vertical: w.vertical};
  }

  let box = document.getElementById('odta-status');
  if (!box) {
    box = document.createElement('div');
    box.id = 'odta-status';
    box.style.cssText = 'position:fixed;z-index:99999;max-width:46vw;padding:4px 10px;border-radius:6px;opacity:.9;' +
      'background:#131722;color:#fff;font:12px/1.4 sans-serif;pointer-events:none';
    document.body.appendChild(box);
  }
  const place = frame.getBoundingClientRect();
  box.style.top = place.top + 46 + 'px';
  box.style.right = innerWidth - place.right + 90 + 'px';
  const candle = day(lastCandle.t) === today ? clock(lastCandle.t) : ist(lastCandle.t).slice(0, 16).replace('T', ' ');
  box.textContent = `${input.status} | Last candle on this chart: ${candle} | Paper only. No tested Nifty setup has made money after costs.`;
  return {last: candle, price, drawn: Object.values(s.drawn).map(d => d.text)};
}
