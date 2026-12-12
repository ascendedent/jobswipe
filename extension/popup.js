const $ = id => document.getElementById(id);
const sel = $('resume'), msg = $('msg');
const newer = (a, b) => {
  const [x, y] = [a, b].map(v => v.split('.').map(n => parseInt(n, 10) || 0));
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
};
const say = (text, bad = false) => { msg.textContent = text; msg.className = bad ? 'err' : ''; };

async function load() {
  let d;
  try { d = await api('/info'); }
  catch (e) { $('status').textContent = 'App not running: open JobSwipe'; $('status').className = 'status bad'; return; }
  $('status').textContent = 'Connected to the app'; $('status').className = 'status ok';
  const mine = chrome.runtime.getManifest().version;
  const self = await chrome.management.getSelf();  // getSelf needs no permission
  if (self.installType === 'development' && d.version && newer(d.version, mine)) {  // Web Store copies update themselves; unpacked ones don't
    const box = $('extupdate'); box.hidden = false;
    box.append(`The app is on ${d.version}; this extension is ${mine}. `, Object.assign(document.createElement('a'), {
      href: 'https://github.com/ascendedent/jobswipe/releases/latest/download/JobSwipe-extension.zip', target: '_blank',
      textContent: 'Get the new extension' }), ', unzip it over this extension\'s folder, then click reload on chrome://extensions.');
  }
  sel.replaceChildren(...d.resumes.map(n => Object.assign(document.createElement('option'), { value: n, textContent: n })));
  sel.value = d.default || '';
  const ready = d.resumes.length > 0;
  sel.disabled = $('full').disabled = $('quick').disabled = !ready;
  if (!ready) say('Add your resume in the JobSwipe app first.', true);
  poll();
}

sel.addEventListener('change', async () => {
  try { await api('/resumes/default', { name: sel.value }); say(`Default resume: ${sel.value}`); }
  catch (e) { say(e.message, true); }
});

async function start(quick) {
  $('full').disabled = $('quick').disabled = true;
  say('Reading the listing…');
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const d = await sendJob(tab.id, { quick, resume: sel.value });
    say(`Started${quick ? ' (quick)' : ''}: ${d.title}`);
    poll();
  } catch (e) { say(e.message, true); }
  finally { $('full').disabled = $('quick').disabled = false; }
}
$('full').addEventListener('click', () => start(false));
$('quick').addEventListener('click', () => start(true));

let timer;
async function poll() {
  clearTimeout(timer);
  let runs;
  try { runs = (await api('/status')).filter(r => r.source === 'extension').slice(0, 5); } catch { return; }
  if (runs.length) $('jobs').replaceChildren(...runs.map(r => {
    const el = document.createElement('div'); el.className = 'job';
    const t = document.createElement('div'); t.className = 't';
    t.textContent = r.dir ? r.dir.split('/').slice(-2).join(' / ') : r.label;
    const s = document.createElement('div'); s.className = 's';
    s.textContent = r.error ? `Failed: ${r.error}` : r.done ? 'Done' : (r.log[r.log.length - 1] || 'Working…').replace(/^\S+ /, '');
    el.append(t, s);
    const link = (name, text) => Object.assign(document.createElement('a'), { textContent: text, target: '_blank',
      href: `${APP}/file?id=${encodeURIComponent(r.id)}&name=${encodeURIComponent(name)}` });
    const pdf = r.files.find(f => f.endsWith('.pdf') && !f.includes('Cover Letter'));
    const cover = r.files.find(f => f.includes('Cover Letter'));
    if (pdf) {
      const b = Object.assign(document.createElement('button'), { className: 'link', textContent: 'Show folder' });
      b.addEventListener('click', () => api('/open', { id: r.id }).catch(e => say(e.message, true)));
      el.append(link(pdf, 'Open PDF'), ...(cover ? [link(cover, 'Cover letter')] : []), b);
    }
    return el;
  }));
  if (runs.some(r => !r.done)) timer = setTimeout(poll, 2500);
}
load();
