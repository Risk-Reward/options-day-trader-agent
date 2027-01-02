import {useEffect, useRef} from 'react';
import {CandlestickSeries, createChart, createSeriesMarkers} from 'lightweight-charts';
import {colors} from './theme.js';

const hue = side => side > 0 ? colors.up : colors.down;

/** Draws the order blocks behind the candles, from their candle to the right edge. */
class Zones {
  constructor(zones) { this.zones = zones; }
  attached(chart) { this.chart = chart; }
  updateAllViews() {}
  paneViews() {
    return [{zOrder: () => 'bottom', renderer: () => ({draw: target => target.useBitmapCoordinateSpace(s => this.draw(s))})}];
  }
  draw({context: c, bitmapSize, horizontalPixelRatio: h, verticalPixelRatio: v}) {
    for (const zone of this.zones) {
      const top = this.chart.series.priceToCoordinate(zone.high);
      const bottom = this.chart.series.priceToCoordinate(zone.low);
      if (top == null || bottom == null) continue;
      const left = Math.max(0, (this.chart.chart.timeScale().timeToCoordinate(zone.time) ?? 0) * h);
      const box = [left, top * v, bitmapSize.width - left, Math.max(3 * v, (bottom - top) * v)];
      const fresh = zone.state === 'fresh';
      c.fillStyle = hue(zone.side) + (fresh ? '59' : '2e');
      c.fillRect(...box);
      c.strokeStyle = hue(zone.side);
      c.lineWidth = v;
      c.setLineDash(fresh ? [] : [5 * h, 4 * h]);
      c.strokeRect(...box);
    }
    c.setLineDash([]);
  }
}

const levelName = level => level.name === 'previous day'
  ? (level.side > 0 ? 'Yesterday high' : 'Yesterday low')
  : level.touches > 1 ? `Liquidity x${level.touches}` : '';

const NO_LINES = [];

/** lines: prices of the agent's open signals, each {price, title, color}.
 * view: what is shown, such as "TCS 15". The zoom is kept while only the prices change. */
export function Chart({frame, view, hasTime, lines = NO_LINES}) {
  const box = useRef(null), kept = useRef({});
  useEffect(() => {
    const chart = createChart(box.current, {
      autoSize: true,
      layout: {background: {color: colors.ground}, textColor: colors.soft, fontFamily: 'Figtree, sans-serif', fontSize: 12},
      grid: {vertLines: {visible: false}, horzLines: {color: colors.raised}},
      rightPriceScale: {borderVisible: false},
      timeScale: {borderVisible: false, timeVisible: hasTime, secondsVisible: false, rightOffset: 6},
      crosshair: {mode: 0},
    });
    const series = chart.addSeries(CandlestickSeries, {
      upColor: colors.up, wickUpColor: colors.up, borderUpColor: colors.up,
      downColor: colors.down, wickDownColor: colors.down, borderDownColor: colors.down,
      priceLineColor: '#ffffff',
    });
    series.setData(frame.candles.map(([time, open, high, low, close]) => ({time, open, high, low, close})));
    series.attachPrimitive(new Zones(frame.zones));
    for (const level of frame.levels) {
      const title = levelName(level);
      series.createPriceLine({
        price: level.price, color: colors.soft, lineWidth: 1, lineStyle: 2, title,
        axisLabelVisible: !!title, axisLabelColor: colors.line, axisLabelTextColor: '#ffffff',
      });
    }
    for (const line of lines) {
      series.createPriceLine({...line, lineWidth: 2, lineStyle: 0, axisLabelVisible: true, axisLabelTextColor: colors.ground});
    }
    createSeriesMarkers(series, frame.traps
      .map(t => ({
        time: t.time, color: colors.mark,
        position: t.side > 0 ? 'belowBar' : 'aboveBar', shape: t.side > 0 ? 'arrowUp' : 'arrowDown',
      }))
      .sort((a, b) => a.time - b.time));
    const scale = chart.timeScale(), count = frame.candles.length;
    const shown = Math.min(count, box.current.clientWidth < 600 ? 70 : 130);
    scale.setVisibleLogicalRange(
      kept.current.view === view ? kept.current.range : {from: count - shown, to: count + 5},
    );
    return () => {
      kept.current = {view, range: scale.getVisibleLogicalRange()};
      chart.remove();
    };
  }, [frame, view, hasTime, lines]);
  return <div ref={box} className="chart" role="img" aria-label="Candles with order blocks, liquidity levels and traps" />;
}
