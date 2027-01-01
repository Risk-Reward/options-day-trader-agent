import '@astryxdesign/core/reset.css';
import '@astryxdesign/core/astryx.css';
import '@astryxdesign/theme-neutral/fonts.css';
import './app.css';
import {useCallback, useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AppShell} from '@astryxdesign/core/AppShell';
import {Button} from '@astryxdesign/core/Button';
import {Heading} from '@astryxdesign/core/Heading';
import {HStack} from '@astryxdesign/core/HStack';
import {Link} from '@astryxdesign/core/Link';
import {Tab, TabList} from '@astryxdesign/core/TabList';
import {Text} from '@astryxdesign/core/Text';
import {TextInput} from '@astryxdesign/core/TextInput';
import {Theme} from '@astryxdesign/core/theme';
import {TopNav} from '@astryxdesign/core/TopNav';
import {VStack} from '@astryxdesign/core/VStack';
import {Market} from './Market.jsx';
import {Nifty} from './Nifty.jsx';
import {Share} from './Share.jsx';
import {number, percent, plain, tone} from './format.js';
import {theme} from './theme.js';

const READY_SECONDS = 30, LOADING_SECONDS = 2, FAILED_SECONDS = 10;

class PinNeeded extends Error {}

async function read(path) {
  const response = await fetch(path, {cache: 'no-store'});
  if (response.status === 401) throw new PinNeeded();
  if (!response.ok) throw new Error(`The app answered with error ${response.status}.`);
  return response.json();
}

/** One share's data: from the app, or from a saved copy, which keeps several in a file. */
async function readShare(board, name) {
  if (!board.files) return read(`data/s/${encodeURIComponent(name)}.json`);
  return (await read(`data/shares-${board.files[name]}.json`))[name];
}

// No name is the NIFTY page, and "shares" the list of shares
const nameInLink = () => decodeURIComponent(location.hash.slice(1)) || 'NIFTY';
const isListed = (board, name) => board?.ready
  && (name === 'NIFTY' || board.rows.some(r => plain(r.symbol) === name));

function Pin({onOpen}) {
  const [pin, setPin] = useState(''), [problem, setProblem] = useState('');
  const send = async event => {
    event.preventDefault();
    const {ok, status} = await fetch('login', {method: 'POST', body: pin.trim()}).catch(() => ({}));
    setPin('');
    if (ok) return onOpen();
    setProblem(status === 429 ? 'Too many wrong PINs. Wait 5 minutes.'
      : status ? 'That PIN is not right.' : 'No connection to the laptop.');
  };
  return (
    <form className="pin" onSubmit={send}>
      <VStack gap={4}>
        <Heading level={1}>Zone desk</Heading>
        <TextInput
          label="PIN from the black window on your laptop" size="lg" width="100%" inputMode="numeric"
          autoComplete="off" value={pin} onChange={setPin}
          status={problem ? {type: 'error', message: problem} : undefined}
        />
        <Button label="Open" type="submit" variant="primary" size="lg" />
      </VStack>
    </form>
  );
}

function status(board) {
  if (board.message) return board.message;
  const day = board.day.split('-').reverse().join('-');
  if (board.files) return `Saved copy, ${day} ${board.prices_at}`;
  return `${board.open ? 'Live' : 'Closed'}, ${day} ${board.prices_at}`;
}

function App() {
  const [board, setBoard] = useState(null), [share, setShare] = useState(null);
  const [problem, setProblem] = useState(''), [locked, setLocked] = useState(false);
  const timer = useRef(0), latest = useRef(null);

  const showShare = useCallback(async () => {
    const name = nameInLink();
    if (!isListed(latest.current, name)) return setShare(null);
    try {
      const data = await readShare(latest.current, name);
      if (name === nameInLink()) setShare({name, data});
    } catch (e) {
      e instanceof PinNeeded ? setLocked(true) : setProblem(e.message);
    }
  }, []);

  const refresh = useCallback(async () => {
    clearTimeout(timer.current);
    let wait = FAILED_SECONDS;
    try {
      const found = await read('data/board.json');
      latest.current = found;
      setBoard(found);
      setProblem('');
      setLocked(false);
      wait = found.ready ? READY_SECONDS : LOADING_SECONDS;
      if (found.files) wait = 0;
      await showShare();
    } catch (e) {
      if (e instanceof PinNeeded) return setLocked(true);
      setProblem('No connection to the app on your laptop. Trying again.');
    }
    if (wait) timer.current = setTimeout(refresh, wait * 1000);
  }, [showShare]);

  useEffect(() => {
    const onHash = () => {
      scrollTo(0, 0);
      showShare();
    };
    const onSight = () => !document.hidden && !latest.current?.files && refresh();
    addEventListener('hashchange', onHash);
    document.addEventListener('visibilitychange', onSight);
    refresh();
    return () => {
      clearTimeout(timer.current);
      removeEventListener('hashchange', onHash);
      document.removeEventListener('visibilitychange', onSight);
    };
  }, [refresh, showShare]);

  if (locked) return <Pin onOpen={refresh} />;
  const nifty = board?.ready && board.nifty;
  return (
    <AppShell
      height="auto" variant="section" mobileNav={false}
      topNav={
        <TopNav
          label="Zone desk"
          heading={<VStack paddingInline={2}><Text weight="semibold">Zone desk</Text><Text type="supporting" color="secondary">{problem || (board ? status(board) : 'Opening')}</Text></VStack>}
          endContent={nifty && (
            <Link href="#NIFTY">
              <HStack gap={2} paddingInline={2}>
                <Text hasTabularNumbers>NIFTY {number(nifty.price)}</Text>
                <span className={tone(nifty.change)}><Text color="inherit" hasTabularNumbers>{percent(nifty.change)}</Text></span>
              </HStack>
            </Link>
          )}
        />
      }
    >
      {!board?.ready ? <div className="page"><Text>{problem || board?.message || 'Opening'}</Text></div>
        : <>
          <div className="page places">
            <TabList value={share?.name === 'NIFTY' ? 'NIFTY' : 'shares'} onChange={place => { location.hash = place; }} size="lg" layout="fill">
              <Tab value="NIFTY" label="Nifty" />
              <Tab value="shares" label="Shares" />
            </TabList>
          </div>
          {share?.name === 'NIFTY' ? <Nifty data={share.data} board={board} />
            : share ? <Share key={share.name} data={share.data} board={board} /> : <Market board={board} />}
        </>}
    </AppShell>
  );
}

createRoot(document.getElementById('root')).render(<Theme theme={theme} mode="dark"><App /></Theme>);
