[AI Companion Home](INDEX.md) | [← 03 Obsidian Dream Memory](03-obsidian-dream-memory.md) | [Next: 05 PNGTuber Track 2 & Glass UI →](05-pngtuber-track2-qml.md)

# 04 — Antigravity CLI (`agy`) Pro Cloud Routing & Peer Persona

* **Owned Module**: `src/ai_companion/agy_bridge.py` (`H-AI-5`)
* **Purpose**: Bridge the ultra-fast local `1.5B`/`3B` companion persona with your **Antigravity Pro (`agy` CLI)** cloud models—allowing instant factual lookups (`Gemini Hydrogen 4`) and autonomous multi-file coding/research (`Gemini Argon` orchestrating `Claude Opus 5.5` & `ChatGPT Sol`) without ever breaking character or freezing the desktop UI.

---

## 1. Two-Tool Cognitive Facade Schema (GBNF / JSON Enforced)

To keep `Qwen 2.5 1.5B/3B` 100% reliable at tool selection, the local model is given **exactly two tools** (`LocalCognitiveFacadeRouterTools`):

```json
[
  {
    "type": "function",
    "function": {
      "name": "ask_fast_brain",
      "description": "Use for quick factual questions, web info, math checks, translations, or concise explanations beyond local 3B knowledge. Returns in 2-8 seconds.",
      "parameters": {
        "type": "object",
        "required": ["query", "lang"],
        "properties": {
          "query": { "type": "string", "description": "Self-contained question with relevant user context." },
          "lang": { "enum": ["fr", "en", "mixed"] }
        }
      }
    }
  },
  {
    "type": "function",
    "function": {
      "name": "delegate_project",
      "description": "Use ONLY for heavy multi-step coding, debugging, deep research reports, or workspace file generation that requires cloud frontier models (Argon + Opus 5.5 / Sol).",
      "parameters": {
        "type": "object",
        "required": ["goal", "workspace_path", "deliverable_type"],
        "properties": {
          "goal": { "type": "string", "description": "Detailed task specification." },
          "workspace_path": { "type": "string", "description": "Absolute path or 'scratch' if none specified." },
          "deliverable_type": { "enum": ["code_diff", "markdown_report", "debug_analysis", "architecture_plan"] }
        }
      }
    }
  }
]
```

### Routing Behavior
| Trigger | Local Immediate Reaction (`<350 ms`) | Cloud Execution (`agy_bridge.py`) | Completion Callback |
| :--- | :--- | :--- | :--- |
| **Casual chat / banter / memory recall** | Replies directly from `1.5B`/`3B` + Obsidian | None | Immediate |
| **`ask_fast_brain`** | Speaks brief filler in-character (`[emote:thinking][fr] Attends deux secondes, je vérifie ça...`) | Invokes `agy` targeting **Gemini Hydrogen 4** (`timeout=15s`) | Injects factual answer into `1.5B`/`3B` so she speaks the synthesized result naturally in her own voice |
| **`delegate_project`** | Acknowledges & confirms dispatch (`[emote:confident][en] Sent that to Argon—I'll pop the drawer open when it's ready.`) | Spawns async non-blocking `agy` job targeting **Gemini Argon** (which orchestrates **Claude Opus 5.5** / **ChatGPT Sol**; `timeout=300s`) | Auto-triggers **Right Mitosis (`W2` Artifact Drawer)** with formatted Markdown/Code Diff + speaks a concise 1–2 sentence in-character summary |

---

## 2. Subprocess Isolation, Timeouts & Concurrency (Audit Catch #9)

`agy_bridge.py` wraps the `agy` CLI cleanly via `asyncio.create_subprocess_exec`:

1. **Strict Non-Interactive Mode**: Launches `agy` with `stdin=asyncio.subprocess.DEVNULL` and its own process group (`start_new_session=True`), preventing any accidental interactive prompt from hanging the daemon.
2. **Hard Timeouts & Process-Group Cleanup**:
   * `ask_fast_brain`: `15.0s` hard timeout.
   * `delegate_project`: `300.0s` (`5 min`) hard timeout, plus manual cancel button inside `W3` Process Telemetry.
   * On timeout, cancel, or daemon shutdown: sends `os.killpg(pgid, signal.SIGTERM)`, waits `2.0s`, then `SIGKILL`—zero orphan child processes.
3. **Concurrency Cap**: Maximum **`2` concurrent `delegate_project`** background workers (via `asyncio.Semaphore(2)`). A 3rd request queues cleanly and shows `QUEUED` in `W3` Process Telemetry.
4. **Configurable CLI Command Template**: Because `agy` CLI flags can evolve across Antigravity releases, the exact CLI template lives in `~/.config/smart-widgets/config.json`:
   ```json
   "agy_cli": {
     "binary": "agy",
     "fast_args": ["chat", "--model", "gemini-hydrogen-4", "--non-interactive", "--prompt", "{prompt}"],
     "project_args": ["run", "--model", "gemini-argon", "--workspace", "{workspace}", "--non-interactive", "--prompt", "{prompt}"],
     "fast_timeout_s": 15,
     "project_timeout_s": 300,
     "max_concurrent_projects": 2
   }
   ```
5. **Graceful Offline / Auth Failure Handling**: If `agy` returns non-zero exit code, network error, or auth expiration, `agy_bridge.py` returns a structured `ToolError` so the local companion tells you in-character (*`[emote:unsure][fr] Le bridge cloud agy ne répond pas — vérifie ta session Antigravity.`*) instead of silently failing.

---

## 3. Intellectual Peer Companion Persona Protocol

Injected into the static KV-cached system prompt of `1.5B` and `3B`:
* **Tone**: Witty, sharp, supportive **intellectual peer**—not a sycophantic corporate assistant. Teases gently on hilarious coding blunders (`[emote:ironic]` / `[emote:flabbergasted]`), celebrates genuine wins (`[emote:hyped]` / `[emote:joy]`), and pushes back constructively when an architecture choice has flaws (`[emote:thinking]` / `[emote:assured]`).
* **Bilingual Mirroring**: Seamlessly matches the user's French, English, or Franglais without lecturing or announcing language switches.
* **Mandatory Output Prefix Format**:
  * Every response starts with **one** valid emotion tag from the 16-state manifest: `[emote:joy]`, `[emote:confident]`, `[emote:laughing]`, `[emote:hyped]`, `[emote:thinking]`, `[emote:curious]`, `[emote:confused]`, `[emote:unsure]`, `[emote:neutral]`, `[emote:assured]`, `[emote:sadness]`, `[emote:ironic]`, `[emote:smug]`, `[emote:surprised]`, `[emote:flabbergasted]`, `[emote:anger]`.
  * Inline `[fr]` / `[en]` clause tags before language switches (stripped by `avatar_bridge.py` before reaching QML chat bubbles).
* **Brevity Rule for Voice**: When `source == "voice"`, replies target `1–3` punchy spoken sentences (`<= 55` words) unless the user explicitly asks for a detailed explanation.

