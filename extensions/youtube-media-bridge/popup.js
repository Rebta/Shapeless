function renderGmail(gmail) {
  const host = document.getElementById("gmailCard");
  if (!host) return;
  host.innerHTML = "";

  const card = document.createElement("div");
  card.className = "card";
  const title = document.createElement("div");
  title.className = "title";
  const meta = document.createElement("div");
  meta.className = "meta";

  if (gmail && gmail.signedIn) {
    title.textContent = `Gmail: ${gmail.email || "Connected"}`;
    const unread = Number(gmail.unreadCount || 0);
    meta.textContent = `${unread} unread | Synced via browser (${gmail.source || "atom"})`;
  } else {
    title.textContent = "Gmail Bridge";
    meta.textContent = (gmail && gmail.error)
      ? gmail.error
      : "Sign in to mail.google.com in this browser to sync mail automatically.";
  }

  card.appendChild(title);
  card.appendChild(meta);
  host.appendChild(card);
}

function render(status) {
  const pill = document.getElementById("statusPill");
  const list = document.getElementById("tabList");
  const connected = Boolean(status && status.connected);
  pill.textContent = connected ? "CONNECTED" : "OFFLINE";
  pill.className = connected ? "pill ok" : "pill";

  renderGmail(status ? status.gmail : null);

  const tabs = (status && Array.isArray(status.tabs)) ? status.tabs : [];
  if (tabs.length === 0) {
    list.innerHTML = '<div class="card"><div class="meta">Open a YouTube or YouTube Music tab to sync volume, like, shuffle, and repeat.</div></div>';
    return;
  }

  list.innerHTML = "";
  for (const t of tabs) {
    const card = document.createElement("div");
    card.className = "card";
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = t.title || t.site;
    const meta = document.createElement("div");
    meta.className = "meta";
    const pct = Math.round((Number(t.volume || 0)) * 100);
    const liked = t.liked === true ? "Liked" : "Not liked";
    const loop = t.loopStatus || "None";
    const vidInfo = (t.site === "youtube_music" && t.hasVideo)
      ? ` | Video ${t.videoHeight ? t.videoHeight + "p" : (t.qualityLabel || "ON")}`
      : "";
    meta.textContent = `${t.isPlaying ? "Playing" : "Paused"} | Vol ${pct}% | ${liked} | Loop ${loop}${vidInfo}`;
    card.appendChild(title);
    card.appendChild(meta);
    list.appendChild(card);
  }
}

function refresh() {
  chrome.runtime.sendMessage({ type: "popup_status" }, (resp) => {
    if (!chrome.runtime.lastError) {
      render(resp);
    }
  });
}

document.getElementById("syncGmailBtn").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "popup_refresh_gmail" }, () => {
    setTimeout(refresh, 300);
  });
});

document.getElementById("reconnectBtn").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "popup_reconnect" }, () => {
    setTimeout(refresh, 400);
  });
});

refresh();
