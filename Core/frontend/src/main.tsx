import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './styles.css';

const root = document.getElementById('root');
if (!root) throw new Error('XGPT application root is missing');

createRoot(root).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  // A newly activated worker means a newer build is available. Reload once so
  // the owner never keeps looking at a shell that no longer exists on disk;
  // the session guard stops any reload loop if activation repeats.
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    const key = 'xgpt.sw.reloaded';
    if (sessionStorage.getItem(key)) return;
    sessionStorage.setItem(key, '1');
    window.location.reload();
  });
  window.addEventListener('load', () => {
    void navigator.serviceWorker.register('/sw.js').catch(() => undefined);
  });
}
