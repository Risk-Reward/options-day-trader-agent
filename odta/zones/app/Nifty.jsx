import {useMemo, useState} from 'react';
import {Badge} from '@astryxdesign/core/Badge';
import {Heading} from '@astryxdesign/core/Heading';
import {SegmentedControl, SegmentedControlItem} from '@astryxdesign/core/SegmentedControl';
import {Text} from '@astryxdesign/core/Text';
import {VStack} from '@astryxdesign/core/VStack';
import {Chart} from './Chart.jsx';
import {Conclusion} from './Conclusion.jsx';
import {Facts, FRAMES, Key, Plan} from './Share.jsx';
import {Line, Take, rupees} from './Signals.jsx';
import {colors} from './theme.js';
import {number, percent, word} from './format.js';

const strike = n => number(n, 0);
const first = text => text ? text[0].toUpperCase() + text.slice(1) : 'Not known';

function Section({title, checked, children}) {
  return (
    <VStack gap={1} as="section">
      <Heading level={2}>{title}</Heading>
      {checked && <Text type="supporting" color="secondary">{checked}</Text>}
      {children}
    </VStack>
  );
}

const Empty = ({children}) => <Text color="secondary" as="p" display="block">{children}</Text>;

function Agent({agent}) {
  return (
    <Section title="Agent signals today" checked={agent.checked && `${agent.running ? 'Running, checked' : 'Not running, last checked'} ${agent.checked}`}>
      {agent.reason && <Text as="p" display="block">{first(agent.action.toLowerCase())}. {agent.reason}.</Text>}
      {agent.signals.map(s => (
        <Line
          key={s.time + s.rule + s.side} title={`${s.side}, ${s.rule}: ${s.option}`}
          about={`${s.time} at ${number(s.entry)}, stop-loss ${number(s.stop)}${s.exit_time ? `. Out ${s.exit_time}${s.exit == null ? '' : ` at ${number(s.exit)}`}, ${s.exit_reason}. ${rupees(s.result)} for 1 lot before costs` : ', still open'}. Option chain: ${s.chain ?? 'not read'}`}
          end={<Take take={s.take} percent={s.confidence} />}
        />
      ))}
      {!agent.signals.length && <Empty>{agent.checked ? 'No entry signal today.' : 'The agent has not run yet.'}</Empty>}
    </Section>
  );
}

function Planned({plan}) {
  const entries = plan?.lines.filter(l => l.entry) ?? [];
  return (
    <Section title="Planned entries" checked={plan && `As on the INDmoney chart, ${plan.checked}`}>
      {entries.map(l => (
        <Line
          key={l.price + l.what} title={number(l.price)} about={l.what}
          end={<Badge variant={l.takeable ? 'success' : 'warning'} label={l.tag} />}
        />
      ))}
      {!plan ? <Empty>These come from the marked INDmoney chart. It is not open now.</Empty>
        : <Empty>{plan.note}.</Empty>}
    </Section>
  );
}

function Chain({chain}) {
  if (!chain) return <Section title="Option chain and open interest"><Empty>Not read yet.</Empty></Section>;
  const rows = [chain.whole && ['Whole expiry', chain.whole], ['Nearest 21 strikes', chain.near]].filter(Boolean);
  return (
    <Section title="Option chain and open interest" checked={`Read ${chain.checked}`}>
      <Line title="For a CALL" end={<Text>{first(chain.call)}</Text>} />
      <Line title="For a PUT" end={<Text>{first(chain.put)}</Text>} />
      {rows.map(([name, r]) => (
        <Line
          key={name} title={`Put-call ratio, ${name.toLowerCase()}`}
          about={`Largest put OI ${strike(r.put)}, largest call OI ${strike(r.call)}`}
          end={<Text weight="semibold" hasTabularNumbers>{number(r.ratio)}</Text>}
        />
      ))}
      <Line title="Calls near the price" end={<Text>{first(chain.calls)}</Text>} />
      <Line title="Puts near the price" end={<Text>{first(chain.puts)}</Text>} />
      {chain.shift && <Empty>{chain.shift}.</Empty>}
    </Section>
  );
}

function Heavy({heavy}) {
  if (!heavy) return <Section title="7 heaviest stocks"><Empty>Not read yet.</Empty></Section>;
  const both = heavy.agree == null ? '' : heavy.agree ? ', and they agree' : ', and they differ';
  return (
    <Section title="7 heaviest stocks" checked={`Read ${heavy.checked}, ${number(heavy.covers, 1)}% of the index`}>
      <Text as="p" display="block">
        {heavy.group ? `Together: ${heavy.group} (${number(heavy.average)}). Nifty itself: ${heavy.nifty ?? 'not known'}${both}.`
          : 'Open interest of some stocks is missing, so there is no average.'}
      </Text>
      {heavy.stocks.map(s => (
        <Line
          key={s.symbol} title={s.symbol}
          about={`Weight ${number(s.weight)}%, future ${percent(s.change)}, ${s.build_up ?? 'no clear build-up'}`}
          end={<Text weight="semibold">{s.group ?? 'Not known'}</Text>}
        />
      ))}
      <Empty>Information only. It did not show Nifty's next move in our test.</Empty>
    </Section>
  );
}

function Log({rows, limit}) {
  return (
    <Section title={`Signal log, ${limit}% and above`}>
      {rows.map(r => (
        <Line
          key={r.date + r.time + r.setup} title={`${r.date.split('-').reverse().join('-')}, ${r.side}: ${r.option_symbol}`}
          about={`${r.time.slice(0, 5)} at ${r.entry_premium}${r.exit_premium ? `, out at ${r.exit_premium}, ${r.exit_reason}. ${rupees(Number(r.result))} before costs` : ''}`}
          end={<Take take={r.action !== 'SKIP'} percent={r.confidence} />}
        />
      ))}
      {!rows.length && <Empty>No signal has reached {limit}% yet.</Empty>}
    </Section>
  );
}

export function Nifty({data, board}) {
  const [time, setTime] = useState('15');
  const {row, frames, plans} = data, {agent} = board;
  const open = JSON.stringify((agent.signals ?? []).filter(s => !s.exit_time));
  const lines = useMemo(() => JSON.parse(open).flatMap(s => [
    {price: s.spot, title: s.take ? `${s.side} entry` : `SKIP ${s.confidence}%, ${s.side}`, color: '#ffffff'},
    s.index_stop != null && {price: s.index_stop, title: 'Stop-loss', color: colors.down},
    s.index_target != null && {price: s.index_target, title: 'Target', color: colors.up},
  ].filter(Boolean)), [open]);
  const facts = [
    ['Trend, 15 min', word(frames[15].trend)], ['Trend, day', word(frames.D.trend)],
    agent.support != null && ['Agent support', number(agent.support)],
    agent.resistance != null && ['Agent resistance', number(agent.resistance)],
    agent.market?.vix != null && ['India VIX', `${number(agent.market.vix)}, ${percent(agent.market.vix_change)}`],
  ].filter(Boolean);
  const {action, reason} = agent.conclusion;
  return (
    <div className="page">
      <VStack gap={4}>
        <VStack gap={1}>
          <Heading level={1} type="display-3">{action}</Heading>
          <Text as="p" display="block" textWrap="pretty">{reason}</Text>
        </VStack>
        <SegmentedControl label="Candle length" value={time} onChange={setTime} size="lg">
          {['5', '15', '60', 'D'].map(k => <SegmentedControlItem key={k} value={k} label={FRAMES[k]} />)}
        </SegmentedControl>
        <Chart frame={frames[time]} view={`NIFTY ${time}`} hasTime={time !== 'D'} lines={lines} />
        <Key />
        <Facts items={facts} />
        {agent.problem ? <Empty>{agent.problem}</Empty> : <>
          <div className="two"><Agent agent={agent} /><Planned plan={agent.plan} /></div>
          <div className="two"><Chain chain={agent.chain} /><Heavy heavy={agent.heavy} /></div>
        </>}
        <Section title="Order block plans">
          <div className="two">{plans.map(p => <Plan key={p.side} plan={p} />)}</div>
        </Section>
        {agent.log && <Log rows={agent.log} limit={board.limit} />}
        <Conclusion board={board} />
      </VStack>
    </div>
  );
}
