// MAIN-world document_start hook for YouTube Music ONLY (https://music.youtube.com/*)
// Passively taps video/* MediaSource SourceBuffer.appendBuffer() chunks so Shapeless can
// decode & render the music video natively on the Wayland desktop wallpaper with zero PO-token
// issues, zero double-downloads, and zero background-tab canvas stalls.
(function () {
  if (location.hostname !== "music.youtube.com") return;
  if (window.__shapelessYtmMse) return;

  const VIDEO_CHANNEL = "SMART_WIDGETS_YT_VIDEO";
  const MAX_RING_BYTES = 4 * 1024 * 1024; // 4 MB bounded rolling ring for current videoId
  const MAX_SINGLE_CHUNK = 6 * 1024 * 1024;
  const MAX_REPLAY_CHUNKS = 3; // Only replay init + latest 3 chunks to avoid IPC burst stalls

  let streamingEnabled = false;
  let sbCounter = 0;
  let seqCounter = 0;

  let currentVideoId = "";
  let activeSbId = 0;
  let activeMime = "";
  let latestInitChunk = null; // { videoId, mimeType, sbId, seq, bytes: Uint8Array }
  let mediaRing = []; // Array<{ videoId, mimeType, sbId, seq, bytes: Uint8Array }>
  let mediaRingBytes = 0;

  function extractVideoId() {
    try {
      const player = document.getElementById("movie_player") || document.querySelector(".html5-video-player");
      if (player && typeof player.getVideoData === "function") {
        const vd = player.getVideoData();
        if (vd && typeof vd.video_id === "string" && vd.video_id.length === 11) {
          return vd.video_id;
        }
      }
      const u = new URL(location.href);
      const v = u.searchParams.get("v");
      if (v && v.length === 11) return v;
    } catch (_err) {}
    return "";
  }

  function isAdPlaying() {
    try {
      const player = document.getElementById("movie_player") || document.querySelector(".html5-video-player");
      if (!player) return false;
      if (player.classList && (player.classList.contains("ad-showing") || player.classList.contains("ad-interrupting"))) {
        return true;
      }
      if (typeof player.getAdState === "function" && Number(player.getAdState()) === 1) {
        return true;
      }
    } catch (_err) {}
    return false;
  }

  function detectInitSegment(bytes, mimeType) {
    if (!bytes || bytes.byteLength < 8) return false;
    const low = String(mimeType || "").toLowerCase();
    // WebM EBML header: 0x1A 0x45 0xDF 0xA3
    if (bytes[0] === 0x1a && bytes[1] === 0x45 && bytes[2] === 0xdf && bytes[3] === 0xa3) {
      return true;
    }
    // MP4 ftyp / moov box at byte offset 4..8
    if (low.includes("mp4")) {
      const b4 = bytes[4], b5 = bytes[5], b6 = bytes[6], b7 = bytes[7];
      // "ftyp" (0x66 0x74 0x79 0x70) or "moov" (0x6D 0x6F 0x6F 0x76)
      if ((b4 === 0x66 && b5 === 0x74 && b6 === 0x79 && b7 === 0x70) ||
          (b4 === 0x6d && b5 === 0x6f && b6 === 0x6f && b7 === 0x76)) {
        return true;
      }
    }
    return false;
  }

  function clearRing() {
    latestInitChunk = null;
    mediaRing = [];
    mediaRingBytes = 0;
  }

  function toUint8Copy(data) {
    if (!data) return null;
    try {
      if (data instanceof ArrayBuffer) {
        if (data.byteLength === 0 || data.byteLength > MAX_SINGLE_CHUNK) return null;
        return new Uint8Array(data.slice(0));
      }
      if (ArrayBuffer.isView(data)) {
        if (data.byteLength === 0 || data.byteLength > MAX_SINGLE_CHUNK) return null;
        const copy = new Uint8Array(data.byteLength);
        copy.set(new Uint8Array(data.buffer, data.byteOffset, data.byteLength));
        return copy;
      }
    } catch (_err) {}
    return null;
  }

  function postChunkToContent(entry, isInit) {
    if (!entry || !entry.bytes || entry.bytes.byteLength === 0) return;
    try {
      const transferCopy = new Uint8Array(entry.bytes.byteLength);
      transferCopy.set(entry.bytes);
      window.postMessage(
        {
          channel: VIDEO_CHANNEL,
          direction: "from_page_video",
          videoId: entry.videoId,
          mimeType: entry.mimeType,
          sbId: entry.sbId,
          seq: entry.seq,
          isInit: Boolean(isInit),
          buffer: transferCopy.buffer,
        },
        "*",
        [transferCopy.buffer]
      );
    } catch (_err) {}
  }

  function handleVideoChunk(sbId, mimeType, rawData) {
    if (isAdPlaying()) return;
    const bytes = toUint8Copy(rawData);
    if (!bytes) return;

    const vid = extractVideoId() || currentVideoId;
    if (vid && currentVideoId && vid !== currentVideoId) {
      clearRing();
    }
    if (sbId !== activeSbId) {
      // New SourceBuffer (e.g. codec or track switch)
      clearRing();
      activeSbId = sbId;
      activeMime = mimeType;
    }
    if (vid) {
      currentVideoId = vid;
    }

    const isInit = detectInitSegment(bytes, mimeType);
    const seq = ++seqCounter;
    const entry = {
      videoId: currentVideoId,
      mimeType: mimeType,
      sbId: sbId,
      seq: seq,
      bytes: bytes,
    };

    if (isInit) {
      latestInitChunk = entry;
    } else {
      mediaRing.push(entry);
      mediaRingBytes += bytes.byteLength;
      while (mediaRingBytes > MAX_RING_BYTES && mediaRing.length > 1) {
        const dropped = mediaRing.shift();
        if (dropped) mediaRingBytes = Math.max(0, mediaRingBytes - dropped.bytes.byteLength);
      }
    }

    if (streamingEnabled) {
      postChunkToContent(entry, isInit);
    }
  }

  function replayBuffered() {
    if (!streamingEnabled) return 0;
    let count = 0;
    if (latestInitChunk) {
      postChunkToContent(latestInitChunk, true);
      count += 1;
    }
    const startIdx = Math.max(0, mediaRing.length - MAX_REPLAY_CHUNKS);
    for (let i = startIdx; i < mediaRing.length; i += 1) {
      postChunkToContent(mediaRing[i], false);
      count += 1;
    }
    return count;
  }

  function hookMediaSourceCtor(Ctor) {
    if (!Ctor || !Ctor.prototype || Ctor.prototype.__swMseHooked) return;
    const origAddSB = Ctor.prototype.addSourceBuffer;
    if (typeof origAddSB !== "function") return;

    Ctor.prototype.__swMseHooked = true;
    Ctor.prototype.addSourceBuffer = function (mimeType) {
      const sb = origAddSB.apply(this, arguments);
      try {
        const mimeStr = String(mimeType || "");
        if (sb && mimeStr.toLowerCase().startsWith("video/") && !sb.__swSbHooked) {
          const mySbId = ++sbCounter;
          sb.__swSbHooked = true;
          sb.__swMimeType = mimeStr;
          sb.__swSbId = mySbId;
          const origAppend = sb.appendBuffer;
          if (typeof origAppend === "function") {
            sb.appendBuffer = function (data) {
              try {
                handleVideoChunk(mySbId, mimeStr, data);
              } catch (_err) {}
              return origAppend.apply(this, arguments);
            };
          }
        }
      } catch (_err) {}
      return sb;
    };
  }

  try {
    hookMediaSourceCtor(window.MediaSource);
    if (typeof window.ManagedMediaSource !== "undefined") {
      hookMediaSourceCtor(window.ManagedMediaSource);
    }
  } catch (_err) {}

  window.__shapelessYtmMse = {
    setStreamingEnabled(enabled) {
      const next = Boolean(enabled);
      const turnedOn = next && !streamingEnabled;
      streamingEnabled = next;
      if (turnedOn) {
        replayBuffered();
      }
    },
    replayCurrent() {
      return replayBuffered();
    },
    notifyTrackChanged(newVideoId) {
      const v = String(newVideoId || "");
      if (v && v !== currentVideoId) {
        currentVideoId = v;
        clearRing();
      }
    },
    getStats() {
      return {
        hooked: true,
        streamingEnabled,
        activeMime,
        currentVideoId,
        hasInit: Boolean(latestInitChunk),
        bufferedChunks: mediaRing.length,
        bufferedBytes: mediaRingBytes,
      };
    },
  };
})();
