// Sector Radar alerts: runs after the daily build and sends a Telegram message when
//  - a company in ALERT_TICKERS (your holdings, as Yahoo symbols) has an Exit or Trim signal, or
//  - a company newly reaches the Buy stage under the default rules (or ALERT_RULES, optional JSON copied from the app).
// It reuses the app's own rule engine from site/index.html, so the alerts match what the page shows.
// Secrets: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, ALERT_TICKERS (optional), ALERT_RULES (optional). SITE_URL is set by the workflow.
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync('site/index.html', 'utf8');
const script = (html.match(/<script>([\s\S]*)<\/script>/) || [])[1];
if (!script) { console.log('No app script found; skipping alerts.'); process.exit(0); }
const stub = "global.window={__TEST__:true,addEventListener(){}};global.document={addEventListener(){},getElementById(){return {set innerHTML(v){}}},querySelectorAll(){return []}};global.location={hash:''};global.localStorage={getItem(){return null},setItem(){}};\n";
const body = `
module.exports = async function () {
  const fs = require('fs');
  const data = JSON.parse(fs.readFileSync('site/data.json', 'utf8'));
  S.D = prepare(data, 'live');
  try { S.cfg = JSON.parse(process.env.ALERT_RULES || '{}') || {}; } catch (e) { S.cfg = {}; }
  applyUserThemes(); S.cache = {};
  const ix = coIndex();
  const keyOf = t => Object.keys(ix).find(k => [k, ix[k].c.yfTicker, ix[k].c.tk].some(x => String(x || '').toUpperCase() === t));
  const want = String(process.env.ALERT_TICKERS || '').split(/[,\\s]+/).map(x => x.trim().toUpperCase()).filter(Boolean);
  const holds = [];
  for (const t of want) {
    const k = keyOf(t);
    if (!k) { holds.push('- ' + t + ': not in the tracked companies (add it to config.json)'); continue; }
    const fl = flagsFor(k, null), a = actionOf(fl);
    if (a[0] === 'Exit' || a[0] === 'Trim') holds.push('- ' + a[0].toUpperCase() + ' ' + ix[k].c.name + ' (' + t + '): ' + fl.slice(0, 3).map(f => f.text).join('; '));
  }
  const statePath = 'cache/alerts_state.json';
  let state = {}; try { state = JSON.parse(fs.readFileSync(statePath, 'utf8')); } catch (e) {}
  const buys = scanUniverse().filter(x => x.stage === 'Buy');
  const seen = new Set(state.buys || []);
  const fresh = buys.filter(x => !seen.has(x.k)).slice(0, 8);
  fs.writeFileSync(statePath, JSON.stringify({ date: data.asOf, buys: buys.map(x => x.k) }));
  const lines = ['Sector Radar, data as of ' + data.asOf];
  if (holds.length) lines.push('', 'Your holdings:', ...holds);
  if (fresh.length) lines.push('', 'New buy signals:', ...fresh.map(x => '- ' + x.rec.c.name + ' (' + (x.rec.c.yfTicker || x.rec.c.tk) + ', ' + where(x.rec) + '): size ' + x.size + '%, stop ' + x.stop + '%'));
  if (process.env.SITE_URL) lines.push('', process.env.SITE_URL);
  lines.push('', 'Decision support only, not investment advice.');
  const text = lines.join('\\n').slice(0, 3900);
  if (!holds.length && !fresh.length) { console.log('Nothing to alert today.'); return; }
  console.log(text);
  const token = process.env.TELEGRAM_BOT_TOKEN, chat = process.env.TELEGRAM_CHAT_ID;
  if (!token || !chat) { console.log('Telegram secrets not set; message printed above only.'); return; }
  const res = await fetch('https://api.telegram.org/bot' + token + '/sendMessage', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ chat_id: chat, text, disable_web_page_preview: true }) });
  console.log('Telegram:', res.status);
};
`;
const tmp = path.join('out', '_alerts_run.js');
fs.mkdirSync('out', { recursive: true });
fs.writeFileSync(tmp, stub + script + '\n' + body);
require(path.resolve(tmp))().catch(e => { console.log('Alerts failed:', e && e.message); process.exitCode = 0; });
