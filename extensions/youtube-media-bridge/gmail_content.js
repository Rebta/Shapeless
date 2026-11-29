// Content Script on mail.google.com: reads visible Gmail inbox rows and relays updates to background.js
(() => {
  if (window.__SMART_WIDGETS_GMAIL_LOADED__) return;
  window.__SMART_WIDGETS_GMAIL_LOADED__ = true;

  let debounceTimer = null;
  let lastDigest = "";

  function extractAccountEmail() {
    const title = String(document.title || "");
    const titleMatch = title.match(/([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/);
    if (titleMatch) return titleMatch[1];

    const acctEl = document.querySelector('a[aria-label*="@"], button[aria-label*="@"]');
    if (acctEl) {
      const label = String(acctEl.getAttribute("aria-label") || "");
      const m = label.match(/([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/);
      if (m) return m[1];
    }
    return "";
  }

  function simpleHash(text) {
    let h = 2166136261;
    for (let i = 0; i < text.length; i++) {
      h ^= text.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0).toString(16);
  }

  function cleanSnippet(raw) {
    return String(raw || "")
      .replace(/^[\s\u00a0\-\u2013\u2014]+/, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function parseDateTimestamp(dateTitle) {
    const clean = String(dateTitle || "").trim();
    if (!clean) return Math.floor(Date.now() / 1000);
    const parsed = Date.parse(clean);
    if (Number.isFinite(parsed) && parsed > 0) {
      return Math.floor(parsed / 1000);
    }
    return Math.floor(Date.now() / 1000);
  }

  function isPrimaryInboxView() {
    const rawHash = String(window.location.hash || "").trim().toLowerCase();
    // Only scrape when viewing Primary Inbox (#inbox or #inbox/<thread>), never Spam/Trash/Sent/Promotions/Social
    if (rawHash && rawHash !== "#inbox" && !rawHash.startsWith("#inbox/")) {
      return false;
    }
    const tabs = Array.from(document.querySelectorAll('div[role="tab"]'));
    if (tabs.length > 1) {
      const selectedIdx = tabs.findIndex((el) => el.getAttribute("aria-selected") === "true");
      if (selectedIdx > 0) {
        // Tab 0 is Primary; tabs 1+ are Promotions, Social, Updates, Forums
        return false;
      }
    }
    return true;
  }

  function isSponsoredAdRow(row) {
    if (!row) return true;
    if (row.classList.contains("a2q") || row.hasAttribute("data-ad") || row.hasAttribute("data-sponsored")) {
      return true;
    }
    if (row.querySelector("span.ast, .a2r, [data-ad], [data-sponsored]")) {
      return true;
    }
    // Check compact ad badges ("Ad", "Sponsored", "Annonce", "Sponsorise")
    const badges = row.querySelectorAll("span, div");
    for (const el of badges) {
      if (el.children.length === 0) {
        const txt = String(el.textContent || "").trim().toLowerCase();
        if (txt === "ad" || txt === "sponsored" || txt === "annonce" || txt === "sponsoris\u00e9") {
          return true;
        }
      }
    }
    return false;
  }

  function scrapeInboxRows() {
    if (!isPrimaryInboxView()) {
      return null;
    }
    const rows = Array.from(document.querySelectorAll("tr.zA"));
    const messages = [];
    const accountBase = (() => {
      const m = window.location.pathname.match(/^\/mail\/u\/(\d+)/);
      return m ? `https://mail.google.com/mail/u/${m[1]}` : "https://mail.google.com/mail/u/0";
    })();

    for (let i = 0; i < rows.length && messages.length < 25; i++) {
      const row = rows[i];
      if (isSponsoredAdRow(row)) {
        continue;
      }
      const unread = row.classList.contains("zE");

      const senderNode =
        row.querySelector(".yW span[email]") ||
        row.querySelector(".yW span[name]") ||
        row.querySelector(".yX .zF") ||
        row.querySelector(".yX .yP") ||
        row.querySelector(".yW");

      const senderEmail = senderNode ? String(senderNode.getAttribute("email") || "").trim() : "";
      const sender = senderNode
        ? String(senderNode.getAttribute("name") || senderNode.textContent || senderEmail || "Unknown").trim()
        : "Unknown";

      const subjectNode = row.querySelector(".bog") || row.querySelector(".bqe") || row.querySelector(".y6");
      const subject = subjectNode ? String(subjectNode.textContent || "").trim() : "(No Subject)";

      const snippetNode = row.querySelector(".y2");
      const snippet = snippetNode ? cleanSnippet(snippetNode.textContent || "") : "";

      const dateNode = row.querySelector(".xW span[title]") || row.querySelector(".xW span");
      const dateTitle = dateNode ? String(dateNode.getAttribute("title") || dateNode.textContent || "") : "";
      const receivedAt = parseDateTimestamp(dateTitle);

      const threadEl =
        row.querySelector("[data-legacy-thread-id]") ||
        row.querySelector("[data-thread-id]") ||
        row.querySelector("[data-legacy-last-message-id]");
      const legacyThreadId = threadEl
        ? String(
            threadEl.getAttribute("data-legacy-thread-id") ||
            threadEl.getAttribute("data-legacy-last-message-id") ||
            ""
          ).trim()
        : "";

      const uid = legacyThreadId || `dom_${simpleHash(`${senderEmail || sender}|${subject}|${dateTitle}`)}`;
      const url = legacyThreadId
        ? `${accountBase}/#inbox/${encodeURIComponent(legacyThreadId)}`
        : `${accountBase}/#inbox`;

      messages.push({
        uid,
        sender,
        senderEmail,
        subject: subject || "(No Subject)",
        preview: snippet,
        body: snippet,
        receivedAt,
        unread,
        urgent: false,
        url,
        imageUrls: [],
        imagesAuthorized: false,
      });
    }

    // Also inspect any currently open Gmail message view (div.a3s) to capture full line-broken text,
    // non-tracking image URLs, and whether Gmail itself auto-displayed images for this sender.
    const openBodyEl = document.querySelector("div.a3s.aiL, div.a3s");
    if (openBodyEl) {
      const subjectEl = document.querySelector("h2.hP");
      const openSubject = subjectEl ? String(subjectEl.textContent || "").trim() : "";
      const senderEl = document.querySelector("span.gD[email], .gD");
      const openSenderEmail = senderEl ? String(senderEl.getAttribute("email") || "").trim() : "";
      const openSender = senderEl
        ? String(senderEl.getAttribute("name") || senderEl.textContent || openSenderEmail || "Unknown").trim()
        : "Unknown";
      const openText = String(openBodyEl.innerText || openBodyEl.textContent || "").trim();

      const imgs = [];
      const seenImg = new Set();
      let hasProxiedAutoLoadedImg = false;
      for (const imgEl of Array.from(openBodyEl.querySelectorAll("img"))) {
        const src = String(imgEl.getAttribute("src") || "").trim();
        if (!src || (!src.startsWith("https://") && !src.startsWith("http://") && !src.startsWith("data:image/"))) {
          continue;
        }
        const attrW = parseInt(imgEl.getAttribute("width") || "0", 10);
        const attrH = parseInt(imgEl.getAttribute("height") || "0", 10);
        const natW = Number(imgEl.naturalWidth || 0);
        const natH = Number(imgEl.naturalHeight || 0);
        if ((attrW > 0 && attrW <= 3) || (attrH > 0 && attrH <= 3) || (natW > 0 && natW <= 3 && natH > 0 && natH <= 3)) {
          continue;
        }
        if (src.includes("googleusercontent.com") && imgEl.complete && natW > 4) {
          hasProxiedAutoLoadedImg = true;
        }
        if (!seenImg.has(src)) {
          seenImg.add(src);
          imgs.push(src);
          if (imgs.length >= 12) break;
        }
      }

      // Gmail shows a banner when images are blocked for an untrusted sender
      const blockedBanner = document.querySelector('div.hq, span[role="link"][id*="display"], [data-tooltip*="Display images"]');
      const bannerText = blockedBanner ? String(blockedBanner.textContent || "").toLowerCase() : "";
      const imagesBlockedByGmail = bannerText.includes("display images") || bannerText.includes("images are not displayed") || bannerText.includes("afficher les images");
      const imagesAuthorized = imgs.length > 0 && hasProxiedAutoLoadedImg && !imagesBlockedByGmail;

      if (openSubject || openText) {
        const existing = messages.find(
          (m) =>
            openSubject &&
            m.subject.toLowerCase().trim() === openSubject.toLowerCase().trim()
        );
        if (existing) {
          if (openText) existing.body = openText;
          if (imgs.length > 0) existing.imageUrls = imgs;
          if (imagesAuthorized) existing.imagesAuthorized = true;
        } else {
          messages.unshift({
            uid: `open_${simpleHash(`${openSenderEmail || openSender}|${openSubject}`)}`,
            sender: openSender,
            senderEmail: openSenderEmail,
            subject: openSubject || "(No Subject)",
            preview: cleanSnippet(openText).slice(0, 140),
            body: openText,
            receivedAt: Math.floor(Date.now() / 1000),
            unread: false,
            urgent: false,
            url: window.location.href || `${accountBase}/#inbox`,
            imageUrls: imgs,
            imagesAuthorized,
          });
        }
      }
    }

    return messages;
  }

  function pushDomState(force = false) {
    const email = extractAccountEmail();
    const messages = scrapeInboxRows();
    if (messages === null) {
      // User is browsing Spam, Trash, Promotions, Social, or another non-Inbox view;
      // do not replace Primary Inbox items with non-Inbox messages.
      return;
    }
    const digest = JSON.stringify({
      email,
      count: messages.length,
      head: messages.slice(0, 6).map((m) => [m.uid, m.unread, m.subject]),
    });
    if (!force && digest === lastDigest) return;
    lastDigest = digest;

    try {
      chrome.runtime.sendMessage({
        type: "gmail_dom_state",
        email,
        messages,
        ts: Date.now(),
      });
    } catch (_err) {
      // Extension context may be reloading
    }
  }

  function schedulePush() {
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      pushDomState(false);
    }, 1400);
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === "request_gmail") {
      pushDomState(true);
    }
  });

  const observer = new MutationObserver(() => {
    schedulePush();
  });

  if (document.body) {
    observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
  }

  setTimeout(() => pushDomState(true), 1200);
  setInterval(() => pushDomState(false), 30000);
})();

