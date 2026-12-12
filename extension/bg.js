importScripts('common.js');

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: 'full', title: 'Tailor my resume to this job', contexts: ['page', 'selection'] });
  chrome.contextMenus.create({ id: 'quick', title: 'Quick tailor (Claude only)', contexts: ['page', 'selection'] });
});

function notify(title, message) {
  chrome.notifications.create({ type: 'basic', iconUrl: 'icons/icon128.png', title, message });
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  try {
    const d = await sendJob(tab.id, { quick: info.menuItemId === 'quick' });
    notify('Tailoring started', `${d.title}\nagainst ${d.resume}. Follow it in the JobSwipe app.`);
  } catch (e) {
    notify('Couldn\'t start', e.message);
  }
});
