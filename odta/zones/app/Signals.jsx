import {Badge} from '@astryxdesign/core/Badge';
import {Link} from '@astryxdesign/core/Link';
import {Text} from '@astryxdesign/core/Text';
import {number, plain} from './format.js';

export const rupees = n => n == null ? '' : `Rs ${n < 0 ? '−' : '+'}${number(Math.abs(n), 0)}`;

/** One row: what, a line about it, and at the right a badge or a value. */
export function Line({title, about, end}) {
  return (
    <div className="line">
      <div>
        <Text display="block">{title}</Text>
        {about && <Text type="supporting" color="secondary" display="block">{about}</Text>}
      </div>
      <div className="num">{end}</div>
    </div>
  );
}

export const Take = ({take, percent}) => (
  <Badge variant={take ? 'success' : 'warning'} label={`${take ? 'TAKE' : 'SKIP'} ${percent}%`} />
);

export function ShareSignal({signal: s}) {
  const out = s.exit ? `, out ${number(s.exit)} at ${s.exit_time}, ${s.exit_reason}` : '';
  return (
    <Line
      title={<><Link href={`#${plain(s.symbol)}`}>{s.symbol}</Link> {s.side}, {s.rule}</>}
      about={`${s.time} at ${number(s.entry)}, stop-loss ${number(s.stop)}${s.target ? `, target ${number(s.target)}` : ''}${out}. ${rupees(s.result)} after costs`}
      end={<Take take={s.enter} percent={s.confidence} />}
    />
  );
}

export function ShareSignals({signals, shares}) {
  return (
    <section>
      <Text color="secondary" as="p" display="block">
        {shares?.checked ? `The agent checked ${shares.count} of the 50 Nifty shares at ${shares.checked}.`
          : 'The agent has not checked the 50 Nifty shares yet.'}
        {shares?.checked && !signals.length && ' No signal today.'}
      </Text>
      {signals.map(s => <ShareSignal key={s.symbol + s.time + s.rule + s.side} signal={s} />)}
    </section>
  );
}
