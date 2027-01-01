import {useState} from 'react';
import {Heading} from '@astryxdesign/core/Heading';
import {List, ListItem} from '@astryxdesign/core/List';
import {SegmentedControl, SegmentedControlItem} from '@astryxdesign/core/SegmentedControl';
import {Tab, TabList} from '@astryxdesign/core/TabList';
import {Text} from '@astryxdesign/core/Text';
import {TextInput} from '@astryxdesign/core/TextInput';
import {VStack} from '@astryxdesign/core/VStack';
import {Conclusion} from './Conclusion.jsx';
import {Map} from './Map.jsx';
import {ShareSignals} from './Signals.jsx';
import {number, percent, plain, tone} from './format.js';

const SHOWN = 20;
const byStrength = rows => side => rows.filter(r => r.side === side && r.score > 0).slice(0, SHOWN);
const VIEWS = {
  board: {
    label: 'Strongest', titles: ['Bullish', 'Bearish'], pick: byStrength,
    empty: 'No share moves clearly this way yet.',
  },
  zones: {
    label: 'At a zone', titles: ['Near demand', 'Near supply'], distance: true,
    pick: rows => side => rows.filter(r => r.zone?.side === side)
      .sort((a, b) => a.zone.away - b.zone.away),
    empty: 'No share is near one now.',
  },
  traps: {
    label: 'Traps', titles: ['Fake falls', 'Fake rises'],
    pick: rows => side => rows.filter(r => r.trap?.side === side),
    empty: 'None in the last hour.',
  },
};

function about(row) {
  const notes = [];
  if (row.zone) notes.push(`${row.zone.inside ? 'In' : 'Near'} ${row.zone.side > 0 ? 'demand' : 'supply'} zone`);
  if (row.trap) notes.push(`fake ${row.trap.side > 0 ? 'fall' : 'rise'} ${row.trap.time}`);
  if (row.build_up) notes.push(row.build_up);
  if (row.volume_ratio >= 1.5) notes.push(`volume ${number(row.volume_ratio, 1)}x`);
  const text = notes.join(', ') || row.sector;
  return text[0].toUpperCase() + text.slice(1);
}

function Share({row, distance}) {
  const last = distance ? (row.zone.inside ? 'Inside' : `${number(row.zone.away, 1)}%`)
    : row.choppy ? 'Choppy' : row.score;
  return (
    <ListItem
      href={`#${plain(row.symbol)}`}
      label={<Text weight="semibold">{row.symbol}</Text>}
      description={about(row)}
      endContent={
        <div className="figures num">
          <div>
            <Text display="block" hasTabularNumbers>{number(row.price)}</Text>
            <span className={tone(row.change)}><Text type="supporting" color="inherit" hasTabularNumbers>{percent(row.change)}</Text></span>
          </div>
          <div className="score">
            <Text type={typeof last === 'number' ? 'body' : 'supporting'} hasTabularNumbers>{last}</Text>
            {!distance && <div className="bar"><i className={row.side > 0 ? 'bg-rise' : 'bg-fall'} style={{width: `${row.score}%`}} /></div>}
          </div>
        </div>
      }
    />
  );
}

function Column({title, rows, distance, empty}) {
  return (
    <VStack gap={1} as="section">
      <Heading level={2}>{title}</Heading>
      {rows.length
        ? <List hasDividers edge="flush">{rows.map(r => <Share key={r.symbol} row={r} distance={distance} />)}</List>
        : <Text color="secondary">{empty}</Text>}
    </VStack>
  );
}

function Sectors({sectors}) {
  const widest = Math.max(1, ...sectors.map(s => Math.abs(s.change)));
  return (
    <section>
      {sectors.map(s => (
        <div className="sector" key={s.name}>
          <div>
            <Text display="block">{s.name}</Text>
            <Text type="supporting" color="secondary">{s.up} of {s.count} up</Text>
          </div>
          <div className="middle">
            <i
              className={s.change > 0 ? 'bg-rise' : 'bg-fall'}
              style={{width: `${Math.abs(s.change) / widest * 50}%`, [s.change > 0 ? 'left' : 'right']: '50%'}}
            />
          </div>
          <span className="num"><Text hasTabularNumbers>{percent(s.change)}</Text></span>
        </div>
      ))}
    </section>
  );
}

export function Market({board}) {
  const [view, setView] = useState('board');
  const [side, setSide] = useState('1');
  const [query, setQuery] = useState('');
  const wanted = query.trim().toUpperCase();
  const found = board.rows.filter(r => r.symbol.includes(wanted) || r.name.toUpperCase().includes(wanted));
  const now = VIEWS[view];
  const signals = board.agent.shares?.signals ?? [];

  return (
    <div className="page">
      <VStack gap={4}>
        <VStack gap={1}>
          <Heading level={1} type="display-3">Shares</Heading>
          <Text as="p" display="block" textWrap="pretty">{board.mood}</Text>
        </VStack>
        <VStack gap={1}>
          <Map rows={board.rows} />
          <Text type="supporting" color="secondary">Gold ring: inside an order block. Faint: choppy.</Text>
        </VStack>
        <TextInput
          label="Find a share" isLabelHidden placeholder="Find a share" type="search" startIcon="search"
          size="lg" width="100%" hasClear value={query} onChange={setQuery}
        />
        {wanted ? <Column title={`${found.length} found`} rows={found.slice(0, 30)} empty="No F&O share has this name." /> : <>
          <TabList value={view} onChange={setView} size="lg" hasDivider edge="outset">
            {Object.entries(VIEWS).map(([k, v]) => <Tab key={k} value={k} label={v.label} />)}
            <Tab value="sectors" label="Sectors" />
            <Tab value="signals" label="Signals" />
          </TabList>
          {view === 'signals' ? <ShareSignals signals={signals} shares={board.agent.shares} />
            : view === 'sectors' ? <Sectors sectors={board.sectors} /> : <>
            <div className="phone">
              <SegmentedControl label="Direction" value={side} onChange={setSide} size="lg" layout="fill">
                <SegmentedControlItem value="1" label={now.titles[0]} />
                <SegmentedControlItem value="-1" label={now.titles[1]} />
              </SegmentedControl>
            </div>
            <div className="pair" data-side={side}>
              {[1, -1].map((s, i) => (
                <Column key={s} title={now.titles[i]} rows={now.pick(board.rows)(s)} distance={now.distance} empty={now.empty} />
              ))}
            </div>
          </>}
        </>}
        <Tested board={board} />
        <Conclusion board={board} />
      </VStack>
    </div>
  );
}

function Tested({board}) {
  const {shares, nifty} = board.evidence;
  const rows = [
    ['Share returns to an order block', shares.zone], ['Share makes a trap', shares.trap],
    ['NIFTY returns to an order block', nifty.zone], ['NIFTY makes a trap', nifty.trap],
    ['20 strongest shares each way, held to 15:00', shares.board],
  ];
  const missing = Object.keys(board.missing);
  return (
    <VStack gap={1} as="section">
      <Heading level={2}>How often these won in our test</Heading>
      {rows.map(([name, e]) => (
        <div className="sector" key={name} style={{gridTemplateColumns: 'minmax(0,1fr) auto'}}>
          <div>
            <Text display="block">{name}</Text>
            <Text type="supporting" color="secondary">{number(e.trades, 0)} trades, average loss Rs {number(-e.average, 0)} after costs</Text>
          </div>
          <span className="num"><Text weight="semibold" hasTabularNumbers>{number(e.won, 1)}%</Text></span>
        </div>
      ))}
      <Text type="supporting" color="secondary" as="p" display="block">
        Losses are per Rs 10,000 for shares and per lot for NIFTY. Paper use only, not investment advice. Prices come from Yahoo, about a minute late.
        {missing.length > 0 && ` Not fully read: ${missing.join(', ')}.`}
      </Text>
    </VStack>
  );
}
