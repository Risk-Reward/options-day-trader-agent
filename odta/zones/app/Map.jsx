import {useEffect, useRef, useState} from 'react';
import {colors} from './theme.js';
import {percent, plain} from './format.js';

const EDGE = 5; // percent. Larger moves are drawn at the edge

/** Every share as a dot, placed by today's move and stacked so that none overlap. */
export function Map({rows}) {
  const ref = useRef(null);
  const [[width, height], setSize] = useState([0, 0]);
  useEffect(() => {
    const observer = new ResizeObserver(([e]) => setSize([e.contentRect.width, e.contentRect.height]));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);

  const radius = width < 600 ? 4.2 : 6, floor = height - 26;
  const x = change => 24 + (Math.max(-EDGE, Math.min(EDGE, change)) + EDGE) / (2 * EDGE) * (width - 48);
  const placed = [];
  const dots = width ? [...rows].sort((a, b) => a.change - b.change).map(row => {
    const cx = x(row.change);
    let cy = floor / 2;
    for (let step = 0; step < 400; step++) {
      const y = floor / 2 + (step % 2 ? 1 : -1) * Math.ceil(step / 2) * 2.2;
      if (y < radius || y > floor - radius) continue;
      if (placed.every(p => (p[0] - cx) ** 2 + (p[1] - y) ** 2 >= (2 * radius + 1.5) ** 2)) {
        cy = y;
        break;
      }
    }
    placed.push([cx, cy]);
    return {row, cx, cy};
  }) : [];
  const ticks = width < 600 ? [-4, -2, 0, 2, 4] : [-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5];

  return (
    <svg ref={ref} className="map" role="group" aria-label="Every F&O share by today's move">
      {width > 0 && ticks.map(t => (
        <g key={t}>
          <line x1={x(t)} x2={x(t)} y1="0" y2={height - 24} />
          <text x={x(t)} y={height - 6} textAnchor="middle">{percent(t).replace('.00', '')}</text>
        </g>
      ))}
      {dots.map(({row, cx, cy}) => (
        <a key={row.symbol} href={`#${plain(row.symbol)}`} tabIndex={-1}>
          <circle
            cx={cx} cy={cy} r={radius} opacity={row.choppy ? 0.45 : 1}
            fill={row.change > 0 ? colors.up : row.change < 0 ? colors.down : colors.soft}
            stroke={row.zone?.inside ? colors.mark : 'none'} strokeWidth="2"
          >
            <title>{`${row.symbol} ${percent(row.change)}`}</title>
          </circle>
        </a>
      ))}
    </svg>
  );
}
