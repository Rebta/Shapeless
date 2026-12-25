// Background Service Worker: maintains localhost WebSocket to Smart Widgets daemon (127.0.0.1:43825)
// Bridges YouTube / YouTube Music playback controls AND logged-in Gmail inbox state.
const BRIDGE_WS_URL = "ws://127.0.0.1:43825/ws";
const KEEPALIVE_ALARM = "smart-widgets-ws-keepalive";
const GMAIL_SYNC_ALARM = "smart-widgets-gmail-sync";
// Primary Inbox only (^smartlabel_personal excludes Spam, Ads/Promotions, Social, Updates, Forums)
const GMAIL_ATOM_URLS = [
  "https://mail.google.com/mail/u/0/feed/atom/%5Esmartlabel_personal",
  "https://mail.google.com/mail/u/0/feed/atom/inbox",
];

let socket = null;
let connected = false;
let reconnectTimer = null;
let reconnectDelayMs = 2000;
const tabStates = new Map();

let gmailAtomState = null;
let gmailDomState = null;
let lastGmailPayload = null;
let gmailSyncInFlight = false;
let ytmVideoWallpaperConfig = null;

function sendBinaryVideoChunkToDaemon(meta, bytes) {
  if (!socket || socket.readyState !== WebSocket.OPEN || !bytes || bytes.byteLength === 0) {
    return false;
  }
  try {
    const hdrBytes = new TextEncoder().encode(JSON.stringify(meta));
    const total = 4 + hdrBytes.byteLength + bytes.byteLength;
    const frame = new Uint8Array(total);
    const dv = new DataView(frame.buffer);
    dv.setUint32(0, hdrBytes.byteLength, false);
    frame.set(hdrBytes, 4);
    frame.set(bytes, 4 + hdrBytes.byteLength);
    socket.send(frame.buffer);
    return true;
  } catch (_err) {
    return false;
  }
}

function base64ToBytes(b64) {
  const bin = atob(String(b64 || ""));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function broadcastVideoConfigToYtmTabs(cfg) {
  if (!cfg) return;
  chrome.tabs.query({ url: ["https://music.youtube.com/*"] }, (tabs) => {
    for (const tab of tabs || []) {
      if (tab.id) {
        chrome.tabs
          .sendMessage(tab.id, {
            type: "command",
            tabId: tab.id,
            action: "set_video_wallpaper_config",
            enabled: Boolean(cfg.enabled),
            targetHeight: Number(cfg.targetHeight || 720),
            targetQuality: String(cfg.targetQuality || ""),
          })
          .catch(() => {});
      }
    }
  });
}

function sendToDaemon(payload) {
  if (socket && socket.readyState === WebSocket.OPEN) {
    try {
      socket.send(JSON.stringify(payload));
      return true;
    } catch (_err) {
      return false;
    }
  }
  return false;
}

function scheduleReconnect() {
  if (reconnectTimer !== null) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectWebSocket();
  }, reconnectDelayMs);
  reconnectDelayMs = Math.min(10000, Math.round(reconnectDelayMs * 1.4));
}

function pushAllKnownTabs() {
  for (const state of tabStates.values()) {
    sendToDaemon({ type: "state", ...state });
  }
}

// ---------------------------------------------------------------------------
// MV3-Safe Gmail Atom Feed XML Parser (no DOMParser in Service Workers)
// ---------------------------------------------------------------------------

function decodeXmlEntities(text) {
  if (!text) return "";
  return String(text)
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
    .replace(/&#x([0-9a-fA-F]+);/g, (_m, hex) => {
      const code = parseInt(hex, 16);
      return Number.isFinite(code) ? String.fromCodePoint(code) : "";
    })
    .replace(/&#(\d+);/g, (_m, dec) => {
      const code = parseInt(dec, 10);
      return Number.isFinite(code) ? String.fromCodePoint(code) : "";
    })
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&")
    .trim();
}

function extractTagText(xmlChunk, tagName) {
  const re = new RegExp(`<${tagName}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${tagName}>`, "i");
  const m = xmlChunk.match(re);
  return m ? decodeXmlEntities(m[1]) : "";
}

function extractLinkHref(xmlChunk) {
  const m = xmlChunk.match(/<link\b[^>]*\bhref=(["'])([^"']+)\1/i);
  return m ? decodeXmlEntities(m[2]) : "";
}

function parseGmailAtomXml(xmlText) {
  const raw = String(xmlText || "");
  if (!raw.includes("<feed")) {
    return null;
  }

  const headChunk = raw.split(/<entry\b/i)[0] || raw;
  const feedTitle = extractTagText(headChunk, "title");
  const emailMatch = feedTitle.match(/([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/);
  const email = emailMatch ? emailMatch[1] : "";

  const fullCountRaw = extractTagText(headChunk, "fullcount");
  let unreadCount = parseInt(fullCountRaw, 10);
  if (!Number.isFinite(unreadCount) || unreadCount < 0) {
    unreadCount = 0;
  }

  const messages = [];
  const entryRe = /<entry\b[^>]*>([\s\S]*?)<\/entry>/gi;
  let match;
  while ((match = entryRe.exec(raw)) !== null) {
    const chunk = match[1];
    const idRaw = extractTagText(chunk, "id");
    const uid = idRaw
      ? idRaw.replace(/^tag:gmail\.google\.com,\d+:/i, "").trim()
      : `atom_${messages.length}_${Date.now()}`;
    const subject = extractTagText(chunk, "title") || "(No Subject)";
    const summary = extractTagText(chunk, "summary");
    const issued = extractTagText(chunk, "issued") || extractTagText(chunk, "modified");
    const url = extractLinkHref(chunk) || "https://mail.google.com/mail/u/0/#inbox";

    const authorChunkMatch = chunk.match(/<author\b[^>]*>([\s\S]*?)<\/author>/i);
    const authorChunk = authorChunkMatch ? authorChunkMatch[1] : "";
    const senderName = extractTagText(authorChunk, "name");
    const senderEmail = extractTagText(authorChunk, "email");
    const sender = senderName || senderEmail || "Unknown Sender";

    const parsedMs = issued ? Date.parse(issued) : NaN;
    const receivedAt = Number.isFinite(parsedMs) ? Math.floor(parsedMs / 1000) : Math.floor(Date.now() / 1000);

    messages.push({
      uid,
      sender,
      senderEmail,
      subject,
      preview: summary,
      body: summary,
      receivedAt,
      unread: true,
      urgent: false,
      url,
    });
  }

  if (unreadCount === 0 && messages.length > 0) {
    unreadCount = messages.length;
  }

  return {
    ok: true,
    signedIn: true,
    email,
    unreadCount,
    messages,
    error: "",
    fetchedAt: Date.now(),
  };
}

async function fetchGmailAtomFeed() {
  try {
    let lastStatus = 0;
    for (const feedUrl of GMAIL_ATOM_URLS) {
      const resp = await fetch(feedUrl, {
        method: "GET",
        credentials: "include",
        cache: "no-store",
      });

      if (resp.status === 401 || resp.status === 403) {
        gmailAtomState = {
          ok: false,
          signedIn: false,
          email: "",
          unreadCount: 0,
          messages: [],
          error: "Sign in to mail.google.com in your browser to sync Gmail.",
          fetchedAt: Date.now(),
        };
        return gmailAtomState;
      }

      if (!resp.ok) {
        lastStatus = resp.status;
        continue;
      }

      const xmlText = await resp.text();
      const parsed = parseGmailAtomXml(xmlText);
      if (parsed) {
        gmailAtomState = parsed;
        return gmailAtomState;
      }
    }

    gmailAtomState = {
      ok: false,
      signedIn: Boolean(gmailDomState && gmailDomState.messages && gmailDomState.messages.length > 0),
      email: (gmailDomState && gmailDomState.email) || "",
      unreadCount: 0,
      messages: [],
      error: lastStatus
        ? `Gmail feed returned HTTP ${lastStatus}`
        : "Sign in to mail.google.com in your browser to sync Gmail.",
      fetchedAt: Date.now(),
    };
    return gmailAtomState;
  } catch (err) {
    gmailAtomState = {
      ok: false,
      signedIn: Boolean(gmailDomState && gmailDomState.messages && gmailDomState.messages.length > 0),
      email: (gmailDomState && gmailDomState.email) || "",
      unreadCount: 0,
      messages: [],
      error: `Gmail fetch failed: ${String(err && err.message ? err.message : err)}`,
      fetchedAt: Date.now(),
    };
    return gmailAtomState;
  }
}

function buildMergedGmailPayload() {
  const atomOk = Boolean(gmailAtomState && gmailAtomState.ok && gmailAtomState.signedIn);
  const domFresh = Boolean(
    gmailDomState &&
    Array.isArray(gmailDomState.messages) &&
    gmailDomState.messages.length > 0 &&
    (Date.now() - (gmailDomState.ts || 0)) < 15 * 60 * 1000
  );

  const signedIn = atomOk || domFresh;
  const email =
    (atomOk && gmailAtomState.email) ||
    (domFresh && gmailDomState.email) ||
    (gmailAtomState && gmailAtomState.email) ||
    "";

  const seenUids = new Set();
  const byKey = new Map();
  const merged = [];

  function addMessage(m) {
    if (!m || typeof m !== "object") return;
    const uid = String(m.uid || "").trim();
    const key = `${String(m.senderEmail || m.sender || "").toLowerCase()}|${String(m.subject || "").toLowerCase().trim()}`;
    const existing = (key !== "|" && byKey.get(key)) || null;
    if (existing) {
      // Enrich Atom message with DOM full body / images / authorization if available
      if (m.body && String(m.body).length > String(existing.body || "").length) {
        existing.body = String(m.body);
      }
      if (Array.isArray(m.imageUrls) && m.imageUrls.length > 0 && existing.imageUrls.length === 0) {
        existing.imageUrls = m.imageUrls.slice(0, 12);
      }
      if (m.imagesAuthorized) {
        existing.imagesAuthorized = true;
      }
      return;
    }
    if (uid && seenUids.has(uid)) {
      return;
    }
    if (uid) seenUids.add(uid);
    const entry = {
      uid: uid || `gm_${merged.length}`,
      sender: String(m.sender || m.senderEmail || "Unknown Sender"),
      senderEmail: String(m.senderEmail || ""),
      subject: String(m.subject || "(No Subject)"),
      preview: String(m.preview || ""),
      body: String(m.body || m.preview || ""),
      receivedAt: Number(m.receivedAt || Math.floor(Date.now() / 1000)),
      unread: Boolean(m.unread),
      urgent: Boolean(m.urgent),
      url: String(m.url || "https://mail.google.com/mail/u/0/#inbox"),
      imageUrls: Array.isArray(m.imageUrls) ? m.imageUrls.slice(0, 12) : [],
      imagesAuthorized: Boolean(m.imagesAuthorized),
    };
    if (key !== "|") byKey.set(key, entry);
    merged.push(entry);
  }

  if (atomOk) {
    for (const m of gmailAtomState.messages || []) {
      addMessage(m);
    }
  }
  if (domFresh) {
    for (const m of gmailDomState.messages || []) {
      addMessage(m);
    }
  }

  merged.sort((a, b) => {
    if (a.unread !== b.unread) return a.unread ? -1 : 1;
    return (b.receivedAt || 0) - (a.receivedAt || 0);
  });

  const unreadFromMsgs = merged.filter((m) => m.unread).length;
  const unreadCount = atomOk
    ? Math.max(Number(gmailAtomState.unreadCount || 0), unreadFromMsgs)
    : unreadFromMsgs;

  const source = atomOk && domFresh ? "atom+dom" : atomOk ? "atom" : domFresh ? "dom" : "none";
  const error = signedIn
    ? ""
    : ((gmailAtomState && gmailAtomState.error) || "Sign in to mail.google.com in your browser to sync Gmail.");

  const payload = {
    type: "gmail_state",
    signedIn,
    email,
    unreadCount,
    source,
    error,
    messages: merged.slice(0, 30),
    updatedAt: Math.floor(Date.now() / 1000),
  };
  lastGmailPayload = payload;
  return payload;
}

function pingOpenGmailTabs() {
  chrome.tabs.query({ url: ["https://mail.google.com/*"] }, (tabs) => {
    for (const tab of tabs || []) {
      if (tab.id) {
        chrome.tabs.sendMessage(tab.id, { type: "request_gmail" }).catch(() => {});
      }
    }
  });
}

async function syncAndPushGmail(fetchAtom = true) {
  if (gmailSyncInFlight && fetchAtom) {
    return lastGmailPayload || buildMergedGmailPayload();
  }
  if (fetchAtom) {
    gmailSyncInFlight = true;
    try {
      await fetchGmailAtomFeed();
    } finally {
      gmailSyncInFlight = false;
    }
  }
  const payload = buildMergedGmailPayload();
  sendToDaemon(payload);
  return payload;
}

// ---------------------------------------------------------------------------
// Localhost WebSocket Lifecycle
// ---------------------------------------------------------------------------

function connectWebSocket() {
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
    return;
  }

  try {
    socket = new WebSocket(BRIDGE_WS_URL);
  } catch (_err) {
    connected = false;
    scheduleReconnect();
    return;
  }

  socket.onopen = () => {
    connected = true;
    reconnectDelayMs = 2000;
    pushAllKnownTabs();
    // Ask all open YouTube / YouTube Music tabs to push fresh state immediately
    chrome.tabs.query(
      { url: ["https://www.youtube.com/*", "https://music.youtube.com/*"] },
      (tabs) => {
        for (const tab of tabs || []) {
          if (tab.id) {
            chrome.tabs.sendMessage(tab.id, { type: "request_state" }).catch(() => {});
          }
        }
      }
    );
    pingOpenGmailTabs();
    syncAndPushGmail(true);
  };

  socket.onmessage = (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (_err) {
      return;
    }
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "command") {
      if (msg.action === "refresh_gmail") {
        pingOpenGmailTabs();
        syncAndPushGmail(true);
        return;
      }
      if (msg.action === "set_video_wallpaper_config") {
        ytmVideoWallpaperConfig = {
          enabled: Boolean(msg.enabled),
          targetHeight: Number(msg.targetHeight || 720),
          targetQuality: String(msg.targetQuality || ""),
        };
        if (typeof msg.tabId === "number" && msg.tabId > 0) {
          chrome.tabs.sendMessage(msg.tabId, msg).catch(() => {});
        } else {
          broadcastVideoConfigToYtmTabs(ytmVideoWallpaperConfig);
        }
        return;
      }
      if (typeof msg.tabId === "number") {
        chrome.tabs.sendMessage(msg.tabId, msg).catch(() => {});
      }
    }
  };

  socket.onclose = () => {
    connected = false;
    socket = null;
    scheduleReconnect();
  };

  socket.onerror = () => {
    connected = false;
    try {
      if (socket) socket.close();
    } catch (_err) {}
  };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== "object") return false;

  if (message.type === "tab_state" && sender.tab && typeof sender.tab.id === "number") {
    const isNewTab = !tabStates.has(sender.tab.id);
    const state = { ...message.state, tabId: sender.tab.id };
    tabStates.set(sender.tab.id, state);
    if (!connected) connectWebSocket();
    sendToDaemon({ type: "state", ...state });
    if (isNewTab && state.site === "youtube_music" && ytmVideoWallpaperConfig) {
      chrome.tabs
        .sendMessage(sender.tab.id, {
          type: "command",
          tabId: sender.tab.id,
          action: "set_video_wallpaper_config",
          ...ytmVideoWallpaperConfig,
        })
        .catch(() => {});
    }
    return false;
  }

  if (message.type === "ytm_video_chunk_b64" && sender.tab && typeof sender.tab.id === "number") {
    if (!connected) connectWebSocket();
    try {
      const bytes = base64ToBytes(message.dataB64);
      sendBinaryVideoChunkToDaemon(
        {
          type: "ytm_video_chunk",
          tabId: sender.tab.id,
          videoId: String(message.videoId || ""),
          mimeType: String(message.mimeType || ""),
          sbId: Number(message.sbId || 0),
          seq: Number(message.seq || 0),
          isInit: Boolean(message.isInit),
        },
        bytes
      );
    } catch (_err) {}
    return false;
  }

  if (message.type === "gmail_dom_state") {
    gmailDomState = {
      email: String(message.email || ""),
      messages: Array.isArray(message.messages) ? message.messages : [],
      ts: Number(message.ts || Date.now()),
    };
    if (!connected) connectWebSocket();
    const payload = buildMergedGmailPayload();
    sendToDaemon(payload);
    return false;
  }

  if (message.type === "popup_status") {
    if (!connected) connectWebSocket();
    const tabs = Array.from(tabStates.values());
    const gmail = lastGmailPayload
      ? {
          signedIn: Boolean(lastGmailPayload.signedIn),
          email: lastGmailPayload.email || "",
          unreadCount: Number(lastGmailPayload.unreadCount || 0),
          source: lastGmailPayload.source || "none",
          error: lastGmailPayload.error || "",
          messageCount: Array.isArray(lastGmailPayload.messages) ? lastGmailPayload.messages.length : 0,
        }
      : null;
    sendResponse({
      connected,
      tabs,
      gmail,
    });
    return true;
  }

  if (message.type === "popup_reconnect") {
    reconnectDelayMs = 1500;
    connectWebSocket();
    syncAndPushGmail(true);
    sendResponse({ ok: true });
    return true;
  }

  if (message.type === "popup_refresh_gmail") {
    if (!connected) connectWebSocket();
    pingOpenGmailTabs();
    syncAndPushGmail(true).then((payload) => {
      sendResponse({
        ok: true,
        gmail: payload
          ? {
              signedIn: Boolean(payload.signedIn),
              email: payload.email || "",
              unreadCount: Number(payload.unreadCount || 0),
              source: payload.source || "none",
              error: payload.error || "",
              messageCount: Array.isArray(payload.messages) ? payload.messages.length : 0,
            }
          : null,
      });
    });
    return true;
  }

  return false;
});

chrome.tabs.onRemoved.addListener((tabId) => {
  if (tabStates.delete(tabId)) {
    sendToDaemon({ type: "tab_closed", tabId });
  }
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.url && tabStates.has(tabId)) {
    const u = String(changeInfo.url || "");
    if (!u.startsWith("https://www.youtube.com/") && !u.startsWith("https://music.youtube.com/")) {
      tabStates.delete(tabId);
      sendToDaemon({ type: "tab_closed", tabId });
    }
  }
  if (changeInfo.status === "complete" && tab && tab.url) {
    if (tab.url.startsWith("https://www.youtube.com/") || tab.url.startsWith("https://music.youtube.com/")) {
      connectWebSocket();
    } else if (tab.url.startsWith("https://mail.google.com/")) {
      connectWebSocket();
      syncAndPushGmail(true);
    }
  }
});

chrome.alarms.create(KEEPALIVE_ALARM, { periodInMinutes: 0.4 });
chrome.alarms.create(GMAIL_SYNC_ALARM, { periodInMinutes: 1.0 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === KEEPALIVE_ALARM) {
    if (connected) {
      sendToDaemon({ type: "ping" });
    } else {
      connectWebSocket();
    }
  } else if (alarm.name === GMAIL_SYNC_ALARM) {
    if (!connected) connectWebSocket();
    syncAndPushGmail(true);
  }
});

chrome.runtime.onInstalled.addListener(() => {
  connectWebSocket();
  syncAndPushGmail(true);
});

chrome.runtime.onStartup.addListener(() => {
  connectWebSocket();
  syncAndPushGmail(true);
});

connectWebSocket();
syncAndPushGmail(true);
