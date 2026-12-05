/* i-FIT Routes connector.
 *
 * Does what the "Connect iFIT" bookmark does, without the click: on app.ifit.com
 * it loads the bridge script from the i-FIT Routes app on this computer. If the
 * app is not running, nothing happens and it looks again every 20 seconds.
 * It talks only to 127.0.0.1; see static/bridge.js for what the bridge does.
 */
(() => {
  const BASE = 'http://127.0.0.1:8765';
  if (window.__raceRoutesConnector) return;
  window.__raceRoutesConnector = true;
  const attempt = () => {
    if (window.__raceRoutesBridge) return;
    const s = document.createElement('script');
    s.src = BASE + '/bridge.js?' + Date.now();
    s.onerror = () => { s.remove(); setTimeout(attempt, 20000); };
    (document.body || document.documentElement).appendChild(s);
  };
  attempt();
})();
