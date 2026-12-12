// Shared by the popup and the background worker: read the listing from the tab, hand it to the desktop app.
const APP = 'http://127.0.0.1:8731';

async function api(path, body) {
  const opts = body === undefined ? {} : body instanceof FormData ? { method: 'POST', body }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  let r;
  try { r = await fetch(APP + path, opts); }
  catch { throw new Error('The JobSwipe app isn\'t running. Open it and try again.'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `The app answered ${r.status}.`);
  return d;
}

// Runs inside the page (and each frame we're allowed into): the rendered text, so listings behind a login work.
function readListing() {
  const pick = document.querySelector('main, [role=main], article');
  const root = pick && pick.innerText.trim().length > 500 ? pick : document.body;
  return {
    url: location.href, title: document.title, top: window === window.top,
    selection: String(getSelection() || '').trim(),
    text: ((root && root.innerText) || '').trim().slice(0, 120000),
  };
}

async function grabTab(tabId) {
  let frames;
  try { frames = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: readListing }); }
  catch { throw new Error('Chrome doesn\'t let extensions read this page. Open the job listing itself.'); }
  const res = frames.map(f => f.result).filter(Boolean);
  const top = res.find(r => r.top) || res[0];
  if (!top) throw new Error('Couldn\'t read this page.');
  const selection = res.map(r => r.selection).find(s => s.length > 200);
  // Job boards embedded in iframes (Greenhouse, Lever, Ashby) carry the posting in a frame
  const text = selection || res.map(r => r.text).filter(Boolean).join('\n\n---\n\n');
  return { url: top.url, title: top.title, text };
}

async function sendJob(tabId, { quick = false, resume = '' } = {}) {
  const job = await grabTab(tabId);
  const fd = new FormData();
  fd.append('jobs', '1');
  fd.append('text_0', `${job.title}\n${job.url}\n\n${job.text}`);
  if (job.text.length < 1500) fd.append('urls_0', job.url);  // too little text: let the app fetch the link as well
  if (quick) fd.append('mode', 'quick');
  if (resume) fd.append('resume_name', resume);
  fd.append('source', 'extension');
  const d = await api('/run', fd);
  return { ...d, title: job.title };
}
