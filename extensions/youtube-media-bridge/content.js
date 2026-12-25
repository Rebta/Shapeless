// ISOLATED-world content script for YouTube & YouTube Music
// Reads player state (volume, like, shuffle, repeat, videoId) and executes widget commands.
(function () {
  const CHANNEL = "SMART_WIDGETS_YT_MAIN";
  const VIDEO_CHANNEL = "SMART_WIDGETS_YT_VIDEO";
  const VIDEO_CHUNK_URL = "http://127.0.0.1:43825/ytm_video/chunk";
  const IS_YTM = location.hostname === "music.youtube.com";

  let lastSerialized = "";
  let lastClockPushMs = 0;
  let cachedNativeVol = { volume: 1.0, muted: false };
  let cachedMainArtUrl = "";
  let cachedTelemetry = {
    videoId: "",
    currentTimeMs: 0,
    durationMs: 0,
    playbackRate: 1.0,
    videoWidth: 0,
    videoHeight: 0,
    hasVideo: false,
    musicVideoType: "",
    ytmAvMode: "",
    linkedVideoId: "",
    qualityLabel: "",
    availableQualities: [],
    mseHooked: false,
  };
  let reqCounter = 0;
  let boundVideo = null;
  let useBackgroundVideoRelay = false;
  let videoUploadChain = Promise.resolve();

  function postToPage(action, extra) {
    reqCounter += 1;
    window.postMessage(
      {
        channel: CHANNEL,
        direction: "to_page",
        action,
        reqId: reqCounter,
        ...(extra || {}),
      },
      "*"
    );
  }

  function requestNativeVolume(action, volume) {
    postToPage(action, { volume });
  }

  function bytesToBase64(bytes) {
    let bin = "";
    const step = 0x8000;
    for (let i = 0; i < bytes.length; i += step) {
      const slice = bytes.subarray(i, Math.min(bytes.length, i + step));
      bin += String.fromCharCode.apply(null, slice);
    }
    return btoa(bin);
  }

  async function deliverVideoChunk(meta, bytes) {
    if (!IS_YTM || !bytes || bytes.byteLength === 0) return;

    if (!useBackgroundVideoRelay) {
      try {
        const qs = new URLSearchParams({
          videoId: String(meta.videoId || ""),
          mime: String(meta.mimeType || ""),
          sbId: String(meta.sbId || 0),
          seq: String(meta.seq || 0),
          isInit: meta.isInit ? "1" : "0",
        });
        const resp = await fetch(`${VIDEO_CHUNK_URL}?${qs.toString()}`, {
          method: "POST",
          mode: "cors",
          headers: { "Content-Type": "application/octet-stream" },
          body: bytes,
        });
        if (resp && resp.ok) {
          return;
        }
      } catch (_err) {
        useBackgroundVideoRelay = true;
      }
    }

    // Universal MV3 fallback via background Service Worker binary WebSocket frame
    try {
      const b64 = bytesToBase64(bytes);
      await chrome.runtime.sendMessage({
        type: "ytm_video_chunk_b64",
        videoId: String(meta.videoId || ""),
        mimeType: String(meta.mimeType || ""),
        sbId: Number(meta.sbId || 0),
        seq: Number(meta.seq || 0),
        isInit: Boolean(meta.isInit),
        dataB64: b64,
      });
    } catch (_err) {}
  }

  function enqueueVideoChunk(msg) {
    if (!IS_YTM || !msg || !(msg.buffer instanceof ArrayBuffer)) return;
    const bytes = new Uint8Array(msg.buffer);
    if (bytes.byteLength === 0) return;
    const meta = {
      videoId: msg.videoId || cachedTelemetry.videoId || extractVideoId(),
      mimeType: msg.mimeType || "",
      sbId: Number(msg.sbId || 0),
      seq: Number(msg.seq || 0),
      isInit: Boolean(msg.isInit),
    };
    videoUploadChain = videoUploadChain
      .then(() => deliverVideoChunk(meta, bytes))
      .catch(() => {});
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data) {
      return;
    }
    if (event.data.channel === VIDEO_CHANNEL && event.data.direction === "from_page_video") {
      enqueueVideoChunk(event.data);
      return;
    }
    if (event.data.channel !== CHANNEL) {
      return;
    }
    if (event.data.direction === "from_page") {
      let changed = false;
      if (typeof event.data.artUrl === "string" && event.data.artUrl.trim()) {
        const up = upgradeArtUrl(event.data.artUrl);
        if (up && up !== cachedMainArtUrl) {
          cachedMainArtUrl = up;
          changed = true;
        }
      }
      if (typeof event.data.volume === "number") {
        cachedNativeVol = {
          volume: Math.max(0, Math.min(1, event.data.volume)),
          muted: Boolean(event.data.muted),
        };
        changed = true;
      }
      if (event.data.telemetry && typeof event.data.telemetry === "object") {
        cachedTelemetry = { ...cachedTelemetry, ...event.data.telemetry };
        changed = true;
      }
      if (changed) {
        pushState(false);
      }
    }
  });

  function getVideo() {
    return document.querySelector("video.html5-main-video") || document.querySelector("video");
  }

  function extractVideoId() {
    try {
      const u = new URL(location.href);
      const v = u.searchParams.get("v");
      if (v && v.length === 11) return v;
      const m = u.pathname.match(/\/(?:shorts|live|embed)\/([A-Za-z0-9_-]{11})/);
      if (m) return m[1];
    } catch (_err) {}
    return "";
  }

  function findLikeButton() {
    if (IS_YTM) {
      return (
        document.querySelector("ytmusic-player-bar ytmusic-like-button-renderer #button-shape-like button") ||
        document.querySelector("ytmusic-player-bar ytmusic-like-button-renderer .like button") ||
        document.querySelector("ytmusic-player-bar tp-yt-paper-icon-button.like") ||
        document.querySelector("ytmusic-player-bar like-button-view-model button")
      );
    }
    return (
      document.querySelector("ytd-watch-metadata like-button-view-model button") ||
      document.querySelector("ytd-segmented-like-dislike-button-renderer like-button-view-model button") ||
      document.querySelector("#top-level-buttons-computed like-button-view-model button") ||
      document.querySelector("#top-level-buttons-computed ytd-toggle-button-renderer button")
    );
  }

  function readLikedState() {
    if (IS_YTM) {
      const renderer = document.querySelector("ytmusic-player-bar ytmusic-like-button-renderer");
      if (renderer) {
        const st = (renderer.getAttribute("like-status") || "").toUpperCase();
        if (st === "LIKE") return true;
        if (st === "INDIFFERENT" || st === "DISLIKE") return false;
      }
    }
    const btn = findLikeButton();
    if (!btn) return null;
    const pressed = btn.getAttribute("aria-pressed");
    if (pressed === "true") return true;
    if (pressed === "false") return false;
    return null;
  }

  function findShuffleButton() {
    if (IS_YTM) {
      return (
        document.querySelector("ytmusic-player-bar tp-yt-paper-icon-button.shuffle") ||
        document.querySelector("ytmusic-player-bar .shuffle button") ||
        document.querySelector('ytmusic-player-bar button[aria-label*="Shuffle" i]') ||
        document.querySelector('ytmusic-player-bar button[aria-label*="Aléatoire" i]') ||
        document.querySelector('ytmusic-player-bar button[aria-label*="Aleatoire" i]')
      );
    }
    return (
      document.querySelector('ytd-playlist-panel-renderer button[aria-label*="Shuffle" i]') ||
      document.querySelector('ytd-playlist-panel-renderer a[aria-label*="Shuffle" i]') ||
      document.querySelector('ytd-playlist-panel-renderer button[aria-label*="Aléatoire" i]') ||
      document.querySelector('ytd-playlist-panel-renderer button[aria-label*="aléatoire" i]')
    );
  }

  function readShuffleState() {
    const btn = findShuffleButton();
    if (!btn) return null;
    const pressed = btn.getAttribute("aria-pressed");
    if (pressed === "true") return true;
    if (pressed === "false") return false;
    const bar = document.querySelector("ytmusic-player-bar");
    if (bar && bar.hasAttribute("shuffle-on")) return true;
    return null;
  }

  function findRepeatButton() {
    if (IS_YTM) {
      return (
        document.querySelector("ytmusic-player-bar tp-yt-paper-icon-button.repeat") ||
        document.querySelector("ytmusic-player-bar .repeat button") ||
        document.querySelector('ytmusic-player-bar button[aria-label*="Repeat" i]') ||
        document.querySelector('ytmusic-player-bar button[aria-label*="Répéter" i]') ||
        document.querySelector('ytmusic-player-bar button[aria-label*="Repeter" i]')
      );
    }
    return (
      document.querySelector('ytd-playlist-panel-renderer button[aria-label*="Loop" i]') ||
      document.querySelector('ytd-playlist-panel-renderer button[aria-label*="boucle" i]')
    );
  }

  function readLoopStatus() {
    if (IS_YTM) {
      const bar = document.querySelector("ytmusic-player-bar");
      if (bar) {
        const mode = (bar.getAttribute("repeat-mode") || "").toUpperCase();
        if (mode === "ONE") return "Track";
        if (mode === "ALL") return "Playlist";
        if (mode === "NONE") return "None";
      }
      const btn = findRepeatButton();
      if (btn) {
        const lbl = (btn.getAttribute("aria-label") || btn.getAttribute("title") || "").toLowerCase();
        if (lbl.includes("one") || lbl.includes("1") || lbl.includes("titre")) return "Track";
        if (lbl.includes("all") || lbl.includes("playlist") || lbl.includes("tout")) return "Playlist";
        return "None";
      }
      return null;
    }
    const video = getVideo();
    if (video) {
      return video.loop ? "Track" : "None";
    }
    return null;
  }

  function readMetadata() {
    if (IS_YTM) {
      const titleEl = document.querySelector("ytmusic-player-bar .title");
      const bylineEl = document.querySelector("ytmusic-player-bar .byline");
      return {
        title: titleEl ? titleEl.textContent.trim() : document.title.replace(/ - YouTube Music$/, ""),
        artist: bylineEl ? bylineEl.textContent.trim().split("•")[0].trim() : "",
      };
    }
    const titleEl = document.querySelector("ytd-watch-metadata h1 yt-formatted-string");
    const channelEl = document.querySelector("ytd-watch-metadata ytd-channel-name a");
    return {
      title: titleEl ? titleEl.textContent.trim() : document.title.replace(/ - YouTube$/, ""),
      artist: channelEl ? channelEl.textContent.trim() : "",
    };
  }

  function upgradeArtUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== "string") return "";
    const url = rawUrl.trim();
    if (!url.startsWith("http")) return "";
    if (/googleusercontent\.com|ggpht\.com/i.test(url)) {
      if (/=w\d+-h\d+[^&?]*/i.test(url)) {
        return url.replace(/=w\d+-h\d+[^&?]*/i, "=w1080-h1080-l90-rj");
      }
      if (/=s\d+[^&?]*/i.test(url)) {
        return url.replace(/=s\d+[^&?]*/i, "=s1080-l90-rj");
      }
      return url;
    }
    const ytMatch = url.match(/(https?:\/\/i\d*\.ytimg\.com\/vi(?:_webp)?\/[A-Za-z0-9_-]{11})\/(?:default|mqdefault|hqdefault|sddefault)\.(?:jpg|webp)/i);
    if (ytMatch) {
      return `${ytMatch[1]}/maxresdefault.jpg`;
    }
    return url;
  }

  function readArtworkUrl() {
    if (cachedMainArtUrl) return cachedMainArtUrl;
    if (IS_YTM) {
      const img = document.querySelector("ytmusic-player-bar img.image") || document.querySelector("ytmusic-player img#img");
      if (img && img.src) return upgradeArtUrl(img.src);
    }
    return "";
  }

  function buildState() {
    const video = getVideo();
    const meta = readMetadata();
    const isPlaying = Boolean(video && !video.paused && !video.ended && video.readyState >= 2);
    const vol = cachedNativeVol.muted ? 0.0 : cachedNativeVol.volume;
    const vid = extractVideoId() || String(cachedTelemetry.videoId || "");
    const curMs = (video && Number.isFinite(video.currentTime) && video.currentTime >= 0)
      ? Math.round(video.currentTime * 1000)
      : Number(cachedTelemetry.currentTimeMs || 0);
    const durMs = (video && Number.isFinite(video.duration) && video.duration > 0)
      ? Math.round(video.duration * 1000)
      : Number(cachedTelemetry.durationMs || 0);
    const rate = (video && Number.isFinite(video.playbackRate) && video.playbackRate > 0)
      ? Math.round(video.playbackRate * 1000) / 1000
      : Number(cachedTelemetry.playbackRate || 1.0);
    const vw = video ? Number(video.videoWidth || 0) : Number(cachedTelemetry.videoWidth || 0);
    const vh = video ? Number(video.videoHeight || 0) : Number(cachedTelemetry.videoHeight || 0);
    const isAtv = cachedTelemetry.musicVideoType === "MUSIC_VIDEO_TYPE_ATV";
    const hasVideo = Boolean(
      IS_YTM &&
      !isAtv &&
      ((vw > 0 && vh > 0) || Boolean(cachedTelemetry.hasVideo))
    );

    return {
      site: IS_YTM ? "youtube_music" : "youtube",
      url: location.href,
      videoId: vid,
      title: meta.title,
      artist: meta.artist,
      artUrl: readArtworkUrl(),
      isPlaying,
      volume: Math.round(vol * 1000) / 1000,
      muted: Boolean(cachedNativeVol.muted),
      liked: readLikedState(),
      shuffle: readShuffleState(),
      loopStatus: readLoopStatus(),
      currentTimeMs: curMs,
      durationMs: durMs,
      playbackRate: rate,
      videoWidth: vw,
      videoHeight: vh,
      hasVideo,
      musicVideoType: String(cachedTelemetry.musicVideoType || ""),
      ytmAvMode: String(cachedTelemetry.ytmAvMode || ""),
      linkedVideoId: String(cachedTelemetry.linkedVideoId || ""),
      qualityLabel: String(cachedTelemetry.qualityLabel || ""),
      mseHooked: Boolean(cachedTelemetry.mseHooked),
    };
  }

  function pushState(force) {
    const state = buildState();
    const dedupState = { ...state };
    delete dedupState.currentTimeMs;
    const serialized = JSON.stringify(dedupState);
    const nowMs = Date.now();
    const clockHeartbeatDue = Boolean(state.isPlaying && (nowMs - lastClockPushMs) >= 3000);
    if (!force && serialized === lastSerialized && !clockHeartbeatDue) {
      return;
    }
    lastSerialized = serialized;
    lastClockPushMs = nowMs;
    try {
      chrome.runtime.sendMessage({ type: "tab_state", state }).catch(() => {});
    } catch (_err) {}
  }

  function bindVideoListeners() {
    const video = getVideo();
    if (video && video !== boundVideo) {
      boundVideo = video;
      const onChange = () => {
        requestNativeVolume("get_volume");
        pushState(false);
      };
      const onSeekOrPlay = () => {
        requestNativeVolume("get_volume");
        pushState(true);
      };
      video.addEventListener("volumechange", onChange);
      video.addEventListener("play", onSeekOrPlay);
      video.addEventListener("playing", onSeekOrPlay);
      video.addEventListener("pause", onSeekOrPlay);
      video.addEventListener("seeked", onSeekOrPlay);
      video.addEventListener("ratechange", onSeekOrPlay);
      video.addEventListener("resize", onChange);
      video.addEventListener("loadedmetadata", onSeekOrPlay);
    }
    if (IS_YTM) {
      const slider = document.querySelector("#volume-slider");
      if (slider && !slider.dataset.swVolBound) {
        slider.dataset.swVolBound = "1";
        const onSlider = () => {
          requestNativeVolume("get_volume");
        };
        slider.addEventListener("immediate-value-changed", onSlider);
        slider.addEventListener("value-change", onSlider);
        slider.addEventListener("change", onSlider);
      }
    }
  }

  function executeCommand(msg) {
    const action = msg.action;
    if (action === "set_volume") {
      const vol = Math.max(0, Math.min(1, Number(msg.volume)));
      cachedNativeVol = { volume: vol, muted: vol <= 0.001 };
      requestNativeVolume("set_volume", vol);
      setTimeout(() => {
        requestNativeVolume("get_volume");
        pushState(true);
      }, 60);
      return;
    }

    if (action === "toggle_like") {
      const btn = findLikeButton();
      if (btn) {
        btn.click();
        setTimeout(() => pushState(true), 180);
      }
      return;
    }

    if (action === "toggle_shuffle") {
      const btn = findShuffleButton();
      if (btn) {
        btn.click();
        setTimeout(() => pushState(true), 180);
      }
      return;
    }

    if (action === "cycle_loop") {
      if (IS_YTM) {
        const btn = findRepeatButton();
        if (btn) {
          btn.click();
          setTimeout(() => pushState(true), 180);
        }
      } else {
        const video = getVideo();
        if (video) {
          video.loop = !video.loop;
          pushState(true);
        }
      }
      return;
    }

    if (action === "next_track") {
      const btn = IS_YTM
        ? (
            document.querySelector("ytmusic-player-bar .next-button") ||
            document.querySelector('ytmusic-player-bar button[aria-label*="Next" i]') ||
            document.querySelector('ytmusic-player-bar button[aria-label*="Suivant" i]')
          )
        : document.querySelector("a.ytp-next-button");
      if (btn) {
        btn.click();
        setTimeout(() => pushState(true), 250);
      }
      return;
    }

    if (action === "previous_track") {
      const btn = IS_YTM
        ? (
            document.querySelector("ytmusic-player-bar .previous-button") ||
            document.querySelector('ytmusic-player-bar button[aria-label*="Previous" i]') ||
            document.querySelector('ytmusic-player-bar button[aria-label*="Précédent" i]') ||
            document.querySelector('ytmusic-player-bar button[aria-label*="Precedent" i]')
          )
        : document.querySelector("a.ytp-prev-button");
      if (btn) {
        btn.click();
        setTimeout(() => pushState(true), 250);
      }
      return;
    }

    if (action === "play") {
      const video = getVideo();
      if (video && video.paused) {
        video.play().catch(() => {});
        setTimeout(() => pushState(true), 120);
      }
      return;
    }

    if (action === "pause") {
      const video = getVideo();
      if (video && !video.paused) {
        video.pause();
        setTimeout(() => pushState(true), 120);
      }
      return;
    }

    if (action === "set_video_wallpaper_config" && IS_YTM) {
      postToPage("set_video_wallpaper_config", {
        enabled: Boolean(msg.enabled),
        targetHeight: Number(msg.targetHeight || 720),
        targetQuality: String(msg.targetQuality || ""),
      });
      setTimeout(() => pushState(true), 200);
      return;
    }

    if (action === "replay_ytm_video" && IS_YTM) {
      postToPage("replay_ytm_video", {});
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg || typeof msg !== "object") return false;
    if (msg.type === "request_state") {
      bindVideoListeners();
      requestNativeVolume("get_volume");
      pushState(true);
      return false;
    }
    if (msg.type === "command") {
      executeCommand(msg);
      return false;
    }
    return false;
  });

  // Periodic lightweight sync for SPA navigation, like/repeat DOM updates, and player init
  setInterval(() => {
    bindVideoListeners();
    requestNativeVolume("get_volume");
    pushState(false);
  }, 1000);

  bindVideoListeners();
  requestNativeVolume("get_volume");
  setTimeout(() => pushState(true), 400);
})();

