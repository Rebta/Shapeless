// MAIN-world page bridge: directly drives YouTube & YouTube Music native player API
// so setting volume updates BOTH audio loudness AND the visible in-page volume slider
// in exact 1:1 slider-percentage correspondence (never touching the song progress bar).
(function () {
  const CHANNEL = "SMART_WIDGETS_YT_MAIN";
  const IS_YTM = location.hostname === "music.youtube.com";

  function getMoviePlayer() {
    return document.getElementById("movie_player") || document.querySelector(".html5-video-player");
  }

  function getVideo() {
    return document.querySelector("video.html5-main-video") || document.querySelector("video");
  }

  function getYtmVolumeSliders() {
    // Strictly select ONLY volume sliders — NEVER generic tp-yt-paper-slider (which matches #progress-bar!)
    return Array.from(
      document.querySelectorAll(
        "ytmusic-player-bar #volume-slider, ytmusic-player-bar #expand-volume-slider, #volume-slider, #expand-volume-slider"
      )
    ).filter((el, idx, arr) => {
      if (!el || arr.indexOf(el) !== idx) return false;
      const id = (el.id || "").toLowerCase();
      return id === "volume-slider" || id === "expand-volume-slider";
    });
  }

  function readNativeVolume() {
    const player = getMoviePlayer();
    const video = getVideo();
    const isMuted =
      player && typeof player.isMuted === "function"
        ? Boolean(player.isMuted())
        : Boolean(video && video.muted);

    // 1. Authoritative: movie_player.getVolume() returns exact 0..100 YouTube/YTM UI slider percentage
    if (player && typeof player.getVolume === "function") {
      try {
        const pct = Number(player.getVolume());
        if (!Number.isNaN(pct) && pct >= 0 && pct <= 100) {
          return {
            volume: Math.max(0, Math.min(1, pct / 100)),
            muted: isMuted || pct === 0,
          };
        }
      } catch (_err) {}
    }

    // 2. DOM slider fallback when movie_player API is unavailable
    if (IS_YTM) {
      const sliders = getYtmVolumeSliders();
      for (const s of sliders) {
        const raw = Number(s.value);
        if (!Number.isNaN(raw) && raw >= 0 && raw <= 100) {
          if (raw > 0 || isMuted) {
            return { volume: raw / 100, muted: isMuted || raw === 0 };
          }
        }
      }
    } else {
      const ytPanel = document.querySelector(".ytp-volume-panel");
      if (ytPanel) {
        const ariaVal = Number(ytPanel.getAttribute("aria-valuenow"));
        if (!Number.isNaN(ariaVal) && ariaVal >= 0 && ariaVal <= 100) {
          return { volume: ariaVal / 100, muted: isMuted || ariaVal === 0 };
        }
      }
    }

    // 3. Last-resort fallback: invert perceptual curve from raw HTMLMediaElement.volume
    if (video) {
      const linearGain = Math.max(0, Math.min(1, Number(video.volume || 0)));
      const perceptualPos = linearGain > 0 ? Math.pow(linearGain, 1 / 2.2) : 0;
      return {
        volume: Math.max(0, Math.min(1, perceptualPos)),
        muted: Boolean(video.muted),
      };
    }
    return { volume: 1.0, muted: false };
  }

  function applyNativeVolume(volume01) {
    const clamped01 = Math.max(0, Math.min(1, Number(volume01)));
    const pct = Math.round(clamped01 * 100);
    const player = getMoviePlayer();

    // 1. Drive native movie_player API FIRST (handles YouTube's internal loudness curve AND UI knob!)
    if (player && typeof player.setVolume === "function") {
      try {
        if (pct === 0) {
          player.setVolume(0);
          if (typeof player.mute === "function") player.mute();
        } else {
          if (typeof player.isMuted === "function" && player.isMuted() && typeof player.unMute === "function") {
            player.unMute();
          }
          player.setVolume(pct);
        }
      } catch (_err) {}
    } else {
      const video = getVideo();
      if (video) {
        video.volume = pct === 0 ? 0 : Math.pow(clamped01, 2.2);
        video.muted = pct === 0;
      }
    }

    // 2. Sync YouTube Music's visible slider position cleanly without triggering stale reverse bindings
    if (IS_YTM) {
      const sliders = getYtmVolumeSliders();
      for (const slider of sliders) {
        try {
          slider.value = pct;
          if ("immediateValue" in slider) {
            slider.immediateValue = pct;
          }
          slider.setAttribute("aria-valuenow", String(pct));
        } catch (_err) {}
      }
    }

    return { volume: pct / 100, muted: pct === 0 };
  }

  function readMainWorldArtworkUrl() {
    try {
      const arts = navigator.mediaSession && navigator.mediaSession.metadata && navigator.mediaSession.metadata.artwork;
      if (Array.isArray(arts) && arts.length > 0) {
        let best = "";
        let bestArea = -1;
        for (const item of arts) {
          if (!item || !item.src) continue;
          let area = 0;
          if (typeof item.sizes === "string") {
            const m = item.sizes.match(/(\d+)\s*x\s*(\d+)/i);
            if (m) area = Number(m[1]) * Number(m[2]);
          }
          if (area >= bestArea) {
            bestArea = area;
            best = item.src;
          }
        }
        if (best) return best;
      }
    } catch (_err) {}
    return "";
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data || event.data.channel !== CHANNEL) {
      return;
    }
    const { direction, action, volume, reqId } = event.data;
    if (direction !== "to_page") return;

    if (action === "get_volume") {
      const info = readNativeVolume();
      const artUrl = readMainWorldArtworkUrl();
      window.postMessage({ channel: CHANNEL, direction: "from_page", reqId, ...info, artUrl }, "*");
    } else if (action === "set_volume") {
      const info = applyNativeVolume(volume);
      window.postMessage({ channel: CHANNEL, direction: "from_page", reqId, ...info }, "*");
    }
  });
})();
