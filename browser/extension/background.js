// Hands an address to ClipDock.  Only http and https pages mean anything there.
function send(tab, address) {
  if (tab?.id !== undefined && /^https?:/.test(address ?? "")) {
    chrome.tabs.update(tab.id, { url: "clipdock://add?url=" + encodeURIComponent(address) });
  }
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: "save", title: "Save with ClipDock", contexts: ["page", "link", "video", "audio"] });
});

chrome.action.onClicked.addListener((tab) => send(tab, tab.url));

chrome.contextMenus.onClicked.addListener((info, tab) => send(tab, info.linkUrl ?? info.pageUrl));
