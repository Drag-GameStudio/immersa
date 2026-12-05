import { useEffect, useRef, useState } from 'react';
import { startEngine } from './engine.js';

export default function VrApp() {
  const host = useRef(null), eng = useRef(null);
  const [status, setStatus] = useState({ t: 'Loading 3D scene…', c: '#8b949e' });
  const [pin, setPin] = useState(false), [pinVal, setPinVal] = useState(''), [mic, setMic] = useState(false);

  useEffect(() => {
    window.__splash?.();
    const e = startEngine(host.current, {
      status: (t, c = '#c9d1d9') => setStatus({ t, c }),
      needPin: v => setPin(v),
    });
    eng.current = e;
    return () => e.dispose();
  }, []);

  const go = async () => { try { await eng.current.submitPin(pinVal.trim()); } catch (e) { setStatus({ t: e.message, c: '#ff7b72' }); } };
  const micOn = async () => { try { await eng.current.initMic(); setMic(true); } catch (e) { setStatus({ t: 'Microphone: ' + e.message, c: '#ff7b72' }); } };

  return (
    <>
      <div className="vr-canvas" ref={host} />
      <div className="vr-ui">
        <button onClick={micOn}>{mic ? 'Microphone ready' : 'Allow microphone'}</button>
        {pin && <>
          <input value={pinVal} onChange={e => setPinVal(e.target.value)} onKeyDown={e => e.key === 'Enter' && go()} placeholder="PIN" inputMode="numeric" style={{ width: 110 }} />
          <button onClick={go}>Sign in</button>
        </>}
        <a href="/pc">PC mode →</a>
        <div className="st" style={{ color: status.c }}>{status.t}</div>
      </div>
    </>
  );
}
