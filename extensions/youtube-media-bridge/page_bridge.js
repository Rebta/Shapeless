// MAIN-world page bridge: directly drives YouTube & YouTube Music native player API
// so setting volume updates BOTH audio loudness AND the visible in-page volume slider
// in exact 1:1 slider-percentage correspondence (never touching the song progress bar).
(function () {
  const CHANNEL = "SMART_WIDGETS_YT_MAIN";
  const IS_YTM = location.hostname === "music.youtube.com";

  const QUALITY_RUNGS = [
    { label: "tiny", height: 144 },
    { label: "small", height: 240 },
    { label: "medium", height: 360 },
    { label: "large", height: 480 },
    { label: "hd720", height: 720 },
    { label: "hd1080", height: 1080 },
    { label: "hd1440", height: 1440 },
    { label: "hd2160", height: 2160 },
  ];

  let videoWallpaperCfg = { enabled: false, targetHeight: 720, targetQuality: "hd720" };
  let lastAppliedQualityKey = "";
  let qualityWasLocked = false;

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

  function pickClosestQuality(targetHeight, availableLevels) {
    const th = Math.max(144, Math.min(2160, Number(targetHeight) || 720));
    const availSet = new Set(
      Array.isArray(availableLevels) ? availableLevels.map((q) => String(q || "").trim()) : []
    );
    const pool = QUALITY_RUNGS.filter((r) => availSet.size === 0 || availSet.has(r.label));
    if (pool.length === 0) return "";
    // Prefer closest rung to targetHeight (breaking ties toward lower bandwidth)
    let best = pool[0];
    let bestDiff = Math.abs(best.height - th);
    for (let i = 1; i < pool.length; i++) {
      const diff = Math.abs(pool[i].height - th);
      if (diff < bestDiff) {
        best = pool[i];
        bestDiff = diff;
      }
    }
    return best.label;
  }

  function readYtmVideoTelemetry() {
    const player = getMoviePlayer();
    const video = getVideo();
    let videoId = "";
    let musicVideoType = "";
    let qualityLabel = "";
    let availableQualities = [];
    let currentTimeMs = 0;
    let durationMs = 0;
    let playbackRate = 1.0;

    if (video) {
      if (Number.isFinite(video.currentTime) && video.currentTime >= 0) {
        currentTimeMs = Math.round(video.currentTime * 1000);
      }
      if (Number.isFinite(video.duration) && video.duration > 0) {
        durationMs = Math.round(video.duration * 1000);
      }
      if (Number.isFinite(video.playbackRate) && video.playbackRate > 0) {
        playbackRate = Math.round(video.playbackRate * 1000) / 1000;
      }
    }

    if (player) {
      try {
        if (typeof player.getVideoData === "function") {
          const vd = player.getVideoData();
          if (vd && typeof vd.video_id === "string") videoId = vd.video_id;
        }
        if (typeof player.getPlayerResponse === "function") {
          const pr = player.getPlayerResponse();
          if (pr && pr.videoDetails) {
            if (!videoId && typeof pr.videoDetails.videoId === "string") {
              videoId = pr.videoDetails.videoId;
            }
            if (typeof pr.videoDetails.musicVideoType === "string") {
              musicVideoType = pr.videoDetails.musicVideoType;
            }
          }
        }
        if (typeof player.getPlaybackQuality === "function") {
          qualityLabel = String(player.getPlaybackQuality() || "");
        }
        if (typeof player.getAvailableQualityLevels === "function") {
          const lvls = player.getAvailableQualityLevels();
          if (Array.isArray(lvls)) {
            availableQualities = lvls.filter((q) => typeof q === "string" && q !== "auto");
          }
        }
        if (currentTimeMs === 0 && typeof player.getCurrentTime === "function") {
          const t = Number(player.getCurrentTime());
          if (Number.isFinite(t) && t >= 0) currentTimeMs = Math.round(t * 1000);
        }
        if (durationMs === 0 && typeof player.getDuration === "function") {
          const d = Number(player.getDuration());
          if (Number.isFinite(d) && d > 0) durationMs = Math.round(d * 1000);
        }
      } catch (_err) {}
    }

    const videoWidth = video ? Number(video.videoWidth || 0) : 0;
    const videoHeight = video ? Number(video.videoHeight || 0) : 0;

    // Detect Song vs Video mode on YouTube Music
    let ytmAvMode = "";
    let linkedVideoId = "";
    if (IS_YTM) {
      const avToggle = document.querySelector("ytmusic-av-toggle");
      if (avToggle) {
        const modeAttr = String(avToggle.getAttribute("playback-mode") || "").toUpperCase();
        if (modeAttr === "OMV_PREFERRED" || modeAttr === "VIDEO") {
          ytmAvMode = "video";
        } else if (modeAttr === "ATV_PREFERRED" || modeAttr === "SONG") {
          ytmAvMode = "song";
        }
        // Best-effort read of linked counterpart videoId from Polymer data when in Song mode
        try {
          const d = avToggle.__data || avToggle.data;
          const vidBtn = d && (d.videoModeButton || (d.data && d.data.videoModeButton));
          const ep = vidBtn && (vidBtn.navigationEndpoint || vidBtn.serviceEndpoint);
          const wVid = ep && ep.watchEndpoint && ep.watchEndpoint.videoId;
          if (typeof wVid === "string" && wVid.length === 11) {
            linkedVideoId = wVid;
          }
        } catch (_err) {}
      }
      if (!ytmAvMode) {
        if (musicVideoType === "MUSIC_VIDEO_TYPE_ATV") {
          ytmAvMode = "song";
        } else if (videoWidth > 0 && videoHeight > 0) {
          ytmAvMode = "video";
        }
      }
    }

    const mseStats = (IS_YTM && window.__shapelessYtmMse && typeof window.__shapelessYtmMse.getStats === "function")
      ? window.__shapelessYtmMse.getStats()
      : null;

    // Real video exists when videoWidth/Height > 0 and NOT static Audio Track Video (ATV)
    const isAtv = musicVideoType === "MUSIC_VIDEO_TYPE_ATV";
    const hasVideo = Boolean(
      IS_YTM &&
      !isAtv &&
      ((videoWidth > 0 && videoHeight > 0) || Boolean(mseStats && mseStats.hasInit))
    );

    return {
      videoId,
      currentTimeMs,
      durationMs,
      playbackRate,
      videoWidth,
      videoHeight,
      hasVideo,
      musicVideoType,
      ytmAvMode,
      linkedVideoId,
      qualityLabel,
      availableQualities,
      mseHooked: Boolean(mseStats && mseStats.hooked),
    };
  }

  function applyTargetVideoQuality(force) {
    if (!IS_YTM) return;
    const player = getMoviePlayer();
    if (!player) return;

    if (!videoWallpaperCfg.enabled) {
      if (qualityWasLocked) {
        qualityWasLocked = false;
        lastAppliedQualityKey = "";
        try {
          if (typeof player.setPlaybackQualityRange === "function") {
            player.setPlaybackQualityRange("tiny", "highres");
          }
        } catch (_err) {}
      }
      return;
    }

    const tel = readYtmVideoTelemetry();
    if (!tel.videoId || tel.musicVideoType === "MUSIC_VIDEO_TYPE_ATV") {
      return;
    }
    // Wait until YouTube actually reports available quality levels so we never force
    // an unsupported quality (which causes YouTube's player to flush/reload in a loop!).
    if (!Array.isArray(tel.availableQualities) || tel.availableQualities.length === 0) {
      return;
    }
    const chosen = pickClosestQuality(videoWallpaperCfg.targetHeight, tel.availableQualities);
    if (!chosen) return;

    const key = `${tel.videoId}|${chosen}`;
    if (!force && key === lastAppliedQualityKey) {
      return;
    }
    // If YouTube is already playing at the exact target quality, record & do NOT flush!
    if (tel.qualityLabel === chosen) {
      lastAppliedQualityKey = key;
      return;
    }

    try {
      if (typeof player.setPlaybackQualityRange === "function") {
        player.setPlaybackQualityRange(chosen, chosen);
        qualityWasLocked = true;
      }
      lastAppliedQualityKey = key;
    } catch (_err) {}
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
      const telemetry = readYtmVideoTelemetry();
      if (IS_YTM && videoWallpaperCfg.enabled) {
        applyTargetVideoQuality(false);
      }
      window.postMessage(
        { channel: CHANNEL, direction: "from_page", reqId, ...info, artUrl, telemetry },
        "*"
      );
    } else if (action === "set_volume") {
      const info = applyNativeVolume(volume);
      window.postMessage({ channel: CHANNEL, direction: "from_page", reqId, ...info }, "*");
    } else if (action === "set_video_wallpaper_config" && IS_YTM) {
      const enabled = Boolean(event.data.enabled);
      const targetHeight = Math.max(144, Math.min(2160, Number(event.data.targetHeight) || 720));
      const targetQuality = String(event.data.targetQuality || pickClosestQuality(targetHeight, []) || "hd720");
      const heightChanged = targetHeight !== videoWallpaperCfg.targetHeight;
      videoWallpaperCfg = { enabled, targetHeight, targetQuality };
      if (window.__shapelessYtmMse) {
        window.__shapelessYtmMse.setStreamingEnabled(enabled);
      }
      // Only force a quality re-apply when targetHeight actually changed (NEVER on repeated enables!)
      applyTargetVideoQuality(heightChanged);
      const telemetry = readYtmVideoTelemetry();
      window.postMessage({ channel: CHANNEL, direction: "from_page", reqId, telemetry }, "*");
    } else if (action === "replay_ytm_video" && IS_YTM) {
      if (window.__shapelessYtmMse) {
        window.__shapelessYtmMse.setStreamingEnabled(true);
        window.__shapelessYtmMse.replayCurrent();
      }
    }
  });
})();
