// Runs inside INDmoney's public Nifty chart page. Draws only: it never clicks and never touches orders.
// Called again and again with {resolution, view, status, agent, events, plan, blocks, settle}. Returns a status, or {waiting: reason}.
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
    let data;
    try {
      data = await chart.exportData({includeTime: true, includeSeries: true, includedStudies: []});
    } catch (e) { return []; }  // "time scale points range is null": the chart is between two loads
    return data.data.map(r => Array.from(r)).map(r => ({t: r[0], o: r[1], h: r[2], l: r[3], c: r[4]}));
  };
  const show = async resolution => {
    if (chart.resolution() !== resolution) {
      await new Promise(done => { chart.setResolution(resolution, done); setTimeout(done, 6000); });
      await wait(input.settle);
    }
  };

  const saved = value => {  // the candle size the person picked for this view, kept for the next start
    const key = 'odta-resolution-' + input.view;
    try {
      if (value) localStorage.setItem(key, value);
      return localStorage.getItem(key);
    } catch (e) { return null; }
  };
  let s = window.__odta;
  if (s && chart.resolution() !== s.resolution) saved(s.resolution = chart.resolution());
  if (!s || s.day !== today) {
    for (const item of s ? [...Object.values(s.drawn), ...Object.values(s.boxes || {})] : []) try { chart.removeEntity(item.id); } catch (e) {}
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
    const windows = [closed.slice(-5), month(1), month(2), month(3)]
      .map(part => [Math.min(...part.map(r => r.l)), Math.max(...part.map(r => r.h))]);
    s = {day: today, drawn: {}, refreshed: now, windows, levels: [
      ...span('previous day', closed.slice(-1)).map(l => ({...l, name: l.name + ' (official)'})), ...span('5-day', closed.slice(-5)),
      ...span('1-month', month(1)), ...span('2-month', month(2)), ...span('3-month', month(3))]};
    s.resolution = saved() || input.resolution;
    await show(s.resolution);
    s.resolution = chart.resolution();
    try { api.applyOverrides({'paneProperties.topMargin': 15, 'paneProperties.bottomMargin': 10}); } catch (e) {}
    const rows = await candles();
    if (!rows.length) return {waiting: 'The chart is loading its candles'};
    const days = [...new Set(rows.map(r => day(r.t)))];
    const shown = rows.filter(r => r.t >= rows[0].t && day(r.t) >= days[Math.max(0, days.length - input.view)]);
    const from = shown.length < 75 ? rows[Math.max(0, rows.length - 75)].t : shown[0].t;
    try { await chart.setVisibleRange({from, to: rows[rows.length - 1].t}, {percentRightMargin: 15}); } catch (e) {}
    try {  // INDmoney sometimes adds its volume bars twice
      chart.getAllStudies().filter(study => study.name === 'Volume').slice(1).forEach(study => chart.removeEntity(study.id));
    } catch (e) {}
    window.__odta = s;
  } else if (now - s.refreshed >= 55) {  // the page does not always update by itself
    try { api.resetCache(); chart.resetData(); await wait(input.settle); } catch (e) {}
    s.refreshed = now;
  }

  // The person may have picked another candle size. The swing rule needs 5 minutes, so use the chart as it is
  // only for the last price, and today's swings only on the 5-minute chart.
  // After a refresh or a new candle size, the page first has only a part of the candles. Then the marks
  // stay as they are. After three such rounds the chart just doesn't go back that far, so go on.
  const whole = part => {
    const own = part.filter(r => day(r.t) === today);
    return part.length > own.length && (!own.length || clock(own[0].t) === '09:15');
  };
  let rows = await candles();
  if (['1', '3', '5', '15', '30', '60'].includes(chart.resolution())) {
    for (let i = 0; i < 3 && !whole(rows); i++) { await wait(input.settle); rows = await candles(); }
    s.partial = whole(rows) ? 0 : (s.partial || 0) + 1;
    if (s.partial && s.partial <= 3) return {waiting: 'The chart is loading its candles'};
  }
  if (!rows.length) return {waiting: 'The chart is loading its candles'};
  const lastCandle = rows[rows.length - 1], price = lastCandle.c;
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
  add(agent.resistance, 'swing high (agent)', true);
  add(agent.support, 'swing low (agent)');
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
  // Liquidity from Zone desk. Close to a level that is drawn already, it only adds its name there.
  const perSide = input.view === 1 ? 1 : 2, blocks = input.blocks ?? {zones: [], levels: [], status: ''};
  const nearest = items => [1, -1].flatMap(side => items.filter(i => i.side === side).slice(0, perSide));
  for (const level of nearest(blocks.levels)) {
    const old = Object.values(wanted).find(line => Math.abs(line.price - level.price) < level.price * 0.0003);
    if (old) old.names.push(level.text);
    else wanted['liquidity ' + level.price.toFixed(2)] = {price: level.price, names: [level.text], thin: true};
  }
  for (const line of Object.values(wanted)) {
    const above = line.price >= price;
    Object.assign(line, {kind: 'line', color: above ? '#9c27b0' : '#2962ff', dashed: true, width: line.thin ? 1 : undefined,
                         align: 'right', text: (above ? 'Resistance: ' : 'Support: ') + line.names.join(', ')});
  }
  // Possible entries (possible_entries.py) are dotted, and triggered ones solid. Each has its confidence.
  // A thick line marks one that may be taken.
  const plan = input.plan, tags = input.tags, planColor = {CE: '#00796b', PE: '#c2410c', both: '#37474f'};
  const put = (price, side, text, style, takeable) => {
    const key = 'level ' + price.toFixed(2), old = wanted[key], width = takeable ? 4 : style ? 1 : 2;
    if (old?.plan) Object.assign(old, {text: old.text + ' + ' + text, width: Math.max(width, old.width), style: Math.min(style, old.style),
                                            side: old.side === side ? side : 'both', color: planColor[old.side === side ? side : 'both']});
    else wanted[key] = {kind: 'line', plan: true, side, price, color: planColor[side], style, width, align: 'right',
                        text: text + (old?.names.find(n => !n.includes('agent')) ? ` (${old.names.find(n => !n.includes('agent'))})` : '')};
  };
  for (const line of plan.lines) put(line.price, line.side, line.text, 1, line.takeable);

  const size = ({1: 60, 3: 180, 5: 300, 15: 900, 30: 1800, 60: 3600})[chart.resolution()] || 300;
  const trades = {};
  for (const e of input.events) (trades[e.id] ||= {})[e.event] = e;
  for (const [id, trade] of Object.entries(trades)) {
    const enter = trade.ENTER, exit = trade.EXIT, call = (enter || exit).side === 'CE';
    const note = (tags[(enter || exit).setup]?.tag ?? 'SKIP, not tested') + ((enter || exit).tradable === false ? ' | Info only, not traded' : ' | Paper');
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

  for (const p of plan.pairs) {
    const call = p.side === 'CE', {tag, percent, takeable} = tags.pair_all, name = `${percent} | PLAN ${p.side}`, key = `plan ${p.side} ${p.minute}`;
    const at = minute => {
      const end = Math.floor((now + 19800) / 86400) * 86400 - 19800 + minute * 60;
      return Math.floor((end - 1) / size) * size;
    };
    wanted[key + ' in'] = {kind: call ? 'arrow_up' : 'arrow_down', price: p.entry, time: at(p.minute), color: planColor[p.side],
                          text: p.reason ? `${p.side} in` : ''}  // the line of an open pair has the text;
    if (p.reason) {
      wanted[key + ' out'] = {kind: call ? 'arrow_down' : 'arrow_up', price: p.exit, time: at(p.exit_minute), color: '#6b7280', text: `${p.side} out: ${p.reason}`};
    } else {
      put(p.target, p.side, name + ' target', 0, takeable);
      put(p.entry, p.side, `${tag} | PLAN ${p.side} entered here on paper, ${clock(at(p.minute) + size)}`, 0, takeable);
      put(p.stop, p.side, name + ' stop-loss', 0, takeable);
    }
  }

  // Labels: trades in the middle, levels at the right, and elsewhere if another label is too close.
  let top = Infinity, span = Math.max(...rows.slice(-75).map(r => r.h)) - Math.min(...rows.slice(-75).map(r => r.l));
  try {
    const seen = chart.getPanes()[0].getMainSourcePriceScale().getVisiblePriceRange();
    span = seen.to - seen.from;
    top = seen.to;
  } catch (e) {}
  const height = Math.max(span, 1) * 20 / Math.max(frame.clientHeight - 120, 200), taken = [];
  const lines = Object.values(wanted).filter(w => w.kind === 'line');
  const rank = line => line.plan ? 1 : line.dashed ? 2 : 0;
  const order = {center: ['center', 'left', 'right'], right: ['right', 'left', 'center']};
  for (const line of lines.sort((a, b) => rank(a) - rank(b) || b.price - a.price)) {
    const slots = order[line.align].flatMap(align => [[align, 'bottom', 0.5], [align, 'top', -0.5]]);
    const free = ([align, , side]) =>  // the chart's title and indicator names are at the top left
      !(align === 'left' && line.price + side * height > top - 4.5 * height) &&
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
    try {
      const base = {text: w.text, lock: true, disableSave: true, disableUndo: true};
      const id = w.kind === 'line'
        ? await chart.createShape({time: lastCandle.t, price: w.price}, {...base, shape: 'horizontal_line', overrides: {
            linecolor: w.color, textcolor: w.color, linewidth: w.width ?? 2, linestyle: w.style ?? (w.dashed ? 2 : 0), showLabel: true,
            horzLabelsAlign: w.align, vertLabelsAlign: w.vertical, fontsize: 12}})
        : await chart.createShape({time: w.time, price: w.price}, {...base, shape: w.kind, overrides: {
            color: w.color, arrowColor: w.color, fontsize: 13}});
      s.drawn[key] = {id, text: w.text, align: w.align, vertical: w.vertical};
    } catch (e) { return {waiting: 'The chart is loading, marks follow'}; }
  }

  // Order blocks come last and on their own: if the page refuses a box, all other marks are there.
  const boxes = {}, start = rows[0].t;
  for (const z of nearest(blocks.zones)) {
    boxes[`zone ${z.side} ${z.time} ${z.low} ${z.high}`] = {...z, from: Math.max(z.time, start)};
  }
  s.boxes ||= {};
  let refused = '';
  for (const [key, item] of Object.entries(s.boxes)) {
    if (boxes[key] && boxes[key].text === item.text && boxes[key].from === item.from && present.has(item.id)) continue;
    try { if (present.has(item.id)) chart.removeEntity(item.id); } catch (e) {}
    delete s.boxes[key];
  }
  for (const [key, z] of Object.entries(boxes)) {
    if (s.boxes[key]) continue;
    const color = z.side > 0 ? '#2962ff' : '#9c27b0';  // as the support and resistance lines
    try {
      const id = await chart.createMultipointShape([{time: z.from, price: z.high}, {time: lastCandle.t, price: z.low}], {
        shape: 'rectangle', text: z.text, lock: true, disableSave: true, disableUndo: true, zOrder: 'bottom', overrides: {
          color, backgroundColor: color, fillBackground: true, transparency: 88, linewidth: 1, extendRight: true,
          showLabel: true, textColor: color, fontSize: 11, horzLabelsAlign: 'left', vertLabelsAlign: 'middle'}});
      s.boxes[key] = {id, text: z.text, from: z.from};
    } catch (e) { refused = 'Order blocks could not be drawn'; }
  }

  let box = document.getElementById('odta-status');
  if (!box) {
    box = document.createElement('div');
    box.id = 'odta-status';
    box.style.cssText = 'position:fixed;z-index:99999;padding:2px 8px;border-radius:4px;max-height:36px;overflow:hidden;' +
      'background:#131722;color:#fff;font:10.5px/12px sans-serif;pointer-events:none';
    document.body.appendChild(box);
    // Between the range buttons and the clock in the chart's bottom bar, where it covers nothing.
    // Often, because the chart moves when the page is scrolled or the window changes size.
    const follow = () => {
      const place = document.querySelector('iframe[id^=tradingview]')?.getBoundingClientRect();
      if (!place) return;
      box.style.left = place.left + 325 + 'px';
      box.style.right = innerWidth - place.right + 265 + 'px';
      box.style.top = place.bottom - 40 + 'px';
    };
    follow();
    setInterval(follow, 300);
  }
  const candle = day(lastCandle.t) === today ? clock(lastCandle.t) : ist(lastCandle.t).slice(0, 16).replace('T', ' ');
  box.textContent = `PAPER ONLY. ${plan.note}. | % = trades won in tests, not a promise. | Candle ${candle} | ${refused || blocks.status ? (refused || blocks.status) + '. ' : ''}${input.status}`;
  const source = {1: 60, 5: 300}[chart.resolution()];
  return {last: candle, price, resolution: chart.resolution(), candles: source && {size: source, as_of: s.refreshed, today, windows: s.windows,
          rows: rows.slice(-1500).map(r => [r.t, r.o, r.h, r.l, r.c])}, blocks: refused || Object.keys(s.boxes).length,
          drawn: [...Object.values(s.drawn), ...Object.values(s.boxes)].map(d => d.text)};
}
