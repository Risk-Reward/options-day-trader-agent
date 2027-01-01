import {useState} from 'react';
import {Badge} from '@astryxdesign/core/Badge';
import {Divider} from '@astryxdesign/core/Divider';
import {Heading} from '@astryxdesign/core/Heading';
import {HStack} from '@astryxdesign/core/HStack';
import {Link} from '@astryxdesign/core/Link';
import {SegmentedControl, SegmentedControlItem} from '@astryxdesign/core/SegmentedControl';
import {Text} from '@astryxdesign/core/Text';
import {VStack} from '@astryxdesign/core/VStack';
import {Chart} from './Chart.jsx';
import {colors} from './theme.js';
import {ShareSignal} from './Signals.jsx';
import {number, percent, tone, word} from './format.js';

export const FRAMES = {5: '5 min', 15: '15 min', 60: '1 hour', D: 'Day'};

export function Facts({items}) {
  return (
    <dl className="facts">
      {items.map(([name, value]) => (
        <div key={name}>
          <dt><Text type="supporting" color="secondary">{name}</Text></dt>
          <dd><Text type="large" hasTabularNumbers>{value}</Text></dd>
        </div>
      ))}
    </dl>
  );
}

export function Key() {
  return (
    <div className="key">
      <Text type="supporting" color="secondary"><i style={{background: `${colors.up}59`, borderColor: colors.up}} />Demand order block</Text>
      <Text type="supporting" color="secondary"><i style={{background: `${colors.down}59`, borderColor: colors.down}} />Supply order block</Text>
      <Text type="supporting" color="secondary">Dashed box: price has been back</Text>
      <Text type="supporting" color="secondary">Dotted line: liquidity</Text>
      <Text type="supporting" color="secondary">Gold arrow: trap</Text>
    </div>
  );
}

export function Plan({plan}) {
  const why = plan.fits_rule ? 'Fresh zone, with the trend.' : [
    plan.state !== 'fresh' && 'Price has already been back to this zone.',
    !plan.with_trend && 'The zone is against the 15-minute trend.',
  ].filter(Boolean).join(' ');
  return (
    <VStack gap={3} as="section">
      <Divider />
      <VStack gap={1}>
        <HStack gap={2} align="center" wrap="wrap">
          <Heading level={3}>{plan.side > 0 ? 'CALL side, at the demand zone' : 'PUT side, at the supply zone'}</Heading>
          <Badge variant={plan.action === 'ENTER' ? 'success' : 'warning'} label={`${plan.action} ${plan.confidence}%`} />
        </HStack>
        <Text color="secondary">{why}</Text>
      </VStack>
      <Facts items={[
        ['Entry', number(plan.entry)], ['Stop-loss', number(plan.stop)],
        ['Target', number(plan.target)], ['Risk', `${number(plan.risk_percent)}%`],
      ]} />
    </VStack>
  );
}

export function Share({data, board}) {
  const [time, setTime] = useState('15');
  const {row, frames, plans} = data;
  const zone = row.zone;
  const near = !zone ? 'Price is not near an order block.'
    : `Price is ${zone.inside ? 'inside' : `${number(zone.away)}% from`} a ${zone.side > 0 ? 'demand' : 'supply'} zone, ${number(zone.low)} to ${number(zone.high)}.`;
  const signals = (board.agent.shares?.signals ?? []).filter(s => s.symbol === row.symbol);
  const enter = plans.some(p => p.action === 'ENTER') || signals.some(s => s.enter);
  const won = board.evidence.shares.zone.won;
  const facts = [
    ['Trend, 15 min', word(frames[15].trend)], ['Trend, 1 hour', word(frames[60].trend)],
    ['Trend, day', word(frames.D.trend)],
    ['Strength', row.choppy ? 'Choppy' : `${row.score} of 100`],
    ['Average price today', number(row.average_price)],
    row.volume_ratio && ['Volume', `${number(row.volume_ratio, 1)}x usual`],
    row.oi_change != null && ['Futures open interest', `${percent(row.oi_change)}${row.build_up ? `, ${row.build_up}` : ''}`],
  ].filter(Boolean);

  return (
    <div className="page">
      <VStack gap={4}>
        <VStack gap={1}>
          <Link href="#shares">Back to all shares</Link>
          <HStack gap={4} align="end" wrap="wrap">
            <Heading level={1} type="display-3">{row.symbol}</Heading>
            <HStack gap={2} align="end">
              <Text size="xl" hasTabularNumbers>{number(row.price)}</Text>
              <span className={tone(row.change)}><Text size="lg" color="inherit" hasTabularNumbers>{percent(row.change)}</Text></span>
            </HStack>
          </HStack>
          <Text type="supporting" color="secondary">{row.name}, {row.sector}, lot {row.lot}</Text>
        </VStack>
        <SegmentedControl label="Candle length" value={time} onChange={setTime} size="lg">
          {['5', '15', '60', 'D'].map(k => <SegmentedControlItem key={k} value={k} label={FRAMES[k]} />)}
        </SegmentedControl>
        <Chart frame={frames[time]} view={`${row.symbol} ${time}`} hasTime={time !== 'D'} />
        <Key />
        <Facts items={facts} />
        {signals.length > 0 && (
          <VStack gap={1} as="section">
            <Heading level={2}>Agent signals today</Heading>
            {signals.map(s => <ShareSignal key={s.time + s.rule} signal={s} />)}
          </VStack>
        )}
        {plans.map(p => <Plan key={p.side} plan={p} />)}
        <div className="end">
          <VStack gap={1}>
            <Heading level={2}>Final conclusion: {enter ? 'enter' : 'no trade'}</Heading>
            <Text as="p" display="block">
              {near}{' '}{!enter && `This rule won ${won}% in our test, and you enter only at ${board.limit}% or above.`}
            </Text>
          </VStack>
        </div>
      </VStack>
    </div>
  );
}
