import { Component, StrictMode, Suspense, lazy } from 'react';
import { createRoot } from 'react-dom/client';
import './pc/pc.css';
import './pc/worlds.css';
import './pc/calm.css';
import './pc/apple.css';
import './pc/theme.css';
import './pc/immersa.css';
import './theme.js';

// Код разделён: ПК-режим не грузит three.js, VR-режим не грузит панели ПК.
const PcApp = lazy(() => import('./pc/PcApp.jsx'));
const VrApp = lazy(() => import('./vr/VrApp.jsx'));
const isPc = /^\/(pc|desk)\/?$/.test(location.pathname);
document.title = isPc ? 'Immersa' : 'Immersa';

// A crash in one screen must not leave a white page: show a way back instead.
class Guard extends Component {
  state = { err: null };
  static getDerivedStateFromError(err) { return { err }; }
  componentDidCatch(err) { console.error(err); }
  render() {
    if (!this.state.err) return this.props.children;
    return (
      <div className="boot" style={{ flexDirection: 'column', gap: 12, textAlign: 'center' }}>
        <div>Something went wrong on this screen.</div>
        <div style={{ opacity: .6, fontSize: 12, maxWidth: 480 }}>{String(this.state.err?.message || this.state.err)}</div>
        <button onClick={() => this.setState({ err: null })}>Try again</button>
        <button onClick={() => location.reload()}>Reload</button>
      </div>
    );
  }
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <Guard>
      <Suspense fallback={<div className="boot"><img src="/loader.svg" alt="" width="44" height="44" /></div>}>
        {isPc ? <PcApp /> : <VrApp />}
      </Suspense>
    </Guard>
  </StrictMode>,
);
