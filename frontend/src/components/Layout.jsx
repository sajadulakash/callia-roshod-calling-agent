import { useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import { useApp } from '../context/AppContext.jsx';
import { Toasts } from './common.jsx';

const NAV = [
  { to: '/', label: 'Overview', end: true },
  { to: '/call-settings', label: 'Call settings' },
  { to: '/live', label: 'Live calls' },
  { to: '/queue', label: 'Queue & callbacks' },
  { to: '/employees', label: 'Employees' },
  { to: '/credit-lists', label: 'Credit lists' },
  { to: '/calls', label: 'Call history' },
  { to: '/records', label: 'Records' },
  { to: '/prices', label: 'Price lists' },
  { to: '/campaigns', label: 'Campaigns' },
];

function StatusWarnings() {
  const { status, statusError, live } = useApp();
  // Only problems with the dashboard's own connection. Everything about calling is on Call settings.
  const items = [];
  if (statusError && !status) items.push({ tone: 'bad', text: 'Cannot reach the Callia server.' });
  if (!live.connected && (live.everConnected || status)) {
    items.push({ tone: 'warn', text: 'Reconnecting… (updating every 3 seconds)' });
  }
  if (!items.length) return null;
  return (
    <div className="status-strip">
      {items.map((i) => (
        <span key={i.text} className={`pill pill-${i.tone}`}>
          {i.text}
        </span>
      ))}
    </div>
  );
}

export default function Layout() {
  const { user, logout } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const location = useLocation();
  const [lastPath, setLastPath] = useState(location.pathname);
  if (lastPath !== location.pathname) {
    setLastPath(location.pathname);
    setMenuOpen(false);
  }

  return (
    <div className="app">
      <aside className={`sidebar ${menuOpen ? 'open' : ''}`}>
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">C</span>
          <div>
            <div className="brand-name">Callia</div>
            <div className="brand-sub">for Roshod</div>
          </div>
          <button type="button" className="menu-toggle" onClick={() => setMenuOpen((v) => !v)} aria-expanded={menuOpen}>
            {menuOpen ? 'Close' : 'Menu'}
          </button>
        </div>
        <nav className="nav">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="user-name">{user?.email}</div>
          <button type="button" className="btn btn-small" onClick={logout}>
            Log out
          </button>
        </div>
      </aside>
      <div className="main">
        <StatusWarnings />
        <main className="content">
          <Outlet />
        </main>
      </div>
      <Toasts />
    </div>
  );
}
