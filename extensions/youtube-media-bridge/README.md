# Smart Widgets YouTube Bridge (Chrome / Helium / Chromium Extension)

Two-way localhost WebSocket bridge (`ws://127.0.0.1:43825/ws`) connecting **YouTube** and **YouTube Music** tabs directly to the Smart Desktop Widgets Media Player (`06_music_player`):

- **Volume bar**: Moving the widget volume slider updates the in-page YouTube / YouTube Music player slider directly (and moving YouTube's volume slider updates the widget).
- **Like button**: Clicking the heart in the widget toggles YouTube's native Like button directly in the tab (no Google OAuth required) and reflects already-liked videos.
- **Shuffle & Repeat**: Syncs and toggles Shuffle and Repeat (`None` / `Playlist` / `Track`) natively on YouTube Music and YouTube.

## Install (Unpacked) in Helium / Chrome / Chromium

1. Open `chrome://extensions` in your browser.
2. Enable **Developer mode** (top right toggle).
3. Click **Load unpacked** and select this folder:
   - Universal install: `~/.local/opt/shapeless/extensions/youtube-media-bridge`
   - Arch package install: `/opt/shapeless/extensions/youtube-media-bridge`
   - From source: `<repo-root>/extensions/youtube-media-bridge`
4. Reload any already-open YouTube / YouTube Music tab — the extension popup will show **CONNECTED**.

