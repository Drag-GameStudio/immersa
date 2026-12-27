import { useEffect, useRef, useState } from 'react';
import { startEngine } from './engine.js';
import { fontsReady, tone } from './theme.js';

export default function VrApp() {
  const host = useRef(null), eng = useRef(null);
  const [status, setStatus] = useState({ t: 'Loading 3D scene…', c: '#a9b3b6' });
  const [pin, setPin] = useState(false), [pinVal, setPinVal] = useState(''), [mic, setMic] = useState(false);

  useEffect(() => {
    document.documentElement.dataset.theme = 'dark'; // the room is always dark, so the bar above it is too
    window.__splash?.();
    let off = false;
    fontsReady().then(() => {
      if (off) return;
      eng.current = startEngine(host.current, { status: (t, c = '#c9d1d9') => setStatus({ t, c: tone(c) }), needPin: v => setPin(v) });
    });
    return () => { off = true; eng.current?.dispose(); eng.current = null; };
  }, []);

  const go = async () => { try { await eng.current.submitPin(pinVal.trim()); } catch (e) { setStatus({ t: e.message, c: '#f08d83' }); } };
  const micOn = async () => { try { await eng.current.initMic(); setMic(true); } catch (e) { setStatus({ t: 'Microphone: ' + e.message, c: '#f08d83' }); } };

  return (
    <>
      <div className="vr-canvas" ref={host} />
      <div className="vr-ui">
        <button onClick={micOn}>{mic ? 'Microphone ready' : 'Allow microphone'}</button>
        {pin && <>
          <input value={pinVal} onChange={e => setPinVal(e.target.value)} onKeyDown={e => e.key === 'Enter' && go()} placeholder="PIN" inputMode="numeric" style={{ width: 110 }} />
          <button onClick={go}>Sign in</button>
        </>}
        <a href="/pc">Open the PC app</a>
        <div className="st" style={{ color: status.c }}>{status.t}</div>
      </div>
    </>
  );
}
