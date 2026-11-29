[AI Companion Home](INDEX.md) | [← 02 Bilingual Voice & PipeWire](02-bilingual-voice-pipewire.md) | [Next: 04 agy Cloud Routing →](04-agy-cloud-routing.md)

# 03 — Obsidian Synaptic Memory Graph & 14B Dream Gardener

* **Owned Module**: `src/ai_companion/memory_graph.py` (`H-AI-4`)
* **Vault Path**: Configurable in Settings (default: `~/Documents/SmartWidgetVault/`). Every memory is a **plain-text, human-readable Obsidian `.md` file** with YAML frontmatter and `[[Wikilinks]]`, so you can inspect, edit, or delete anything directly inside Obsidian.

---

## 1. Vault Directory & Markdown Node Schema

```text
~/Documents/SmartWidgetVault/
├── 00_Core_Identity/       # High-salience user profile, preferences, hardware specs (never decays)
├── 01_Projects/            # Active coding/design projects (e.g., SmartWidgetSystem.md)
├── 02_People_And_Social/   # Friends, Discord handles, recurring collaborators
├── 03_Interests/           # Anime list, osu! goals, Steam games, Pepperstone strategies
├── 04_Episodic_Logs/       # Daily compressed session summaries (YYYY-MM-DD.md)
└── .index/
    └── synaptic_cache.sqlite  # Local vector + adjacency cache (auto-rebuilt if missing)
```

### Standard Obsidian Node Format
```markdown
---
id: smart-widget-system
type: project
salience: 0.94
decay_exempt: false
last_activated: 2026-11-19T07:30:00Z
activation_count: 18
lang: mixed
tags: [kde, wayland, pyside6, ai-companion]
---

# Smart Widget System

Arch Linux KDE Plasma 6 desktop widget suite with DaVinci Fusion liquid glass
shaders and a Track 2 24fps PNGTuber AI companion.

## Synaptic Connections
- [[RTX_3050_VRAM_Budget]] (weight: 0.92, rel: constrained_by)
- [[KDE_Plasma_Wayland_LayerShell]] (weight: 0.88, rel: built_on)
- [[Starry_Neko_Avatar]] (weight: 0.85, rel: visual_form)
```

---

## 2. Fast Read Path (`<5 ms` Spreading Activation — CPU Only)

Whenever `bus.py` emits `user_input`, `memory_graph.py` retrieves the top `3–5` relevant memory snippets **before** sending the prompt to the `1.5B` or `3B` local LLM:

1. **Cross-Lingual Embedding (`intfloat/multilingual-e5-small`, `int8` ONNX CPU)**:
   * Embeds `"query: " + user_text` in **`~3.2 ms`** (`384`-dim normalized float vector).
   * Because `multilingual-e5-small` shares a unified FR/EN vector space, asking in French (*"on en est où sur le shader Wayland ?"*) retrieves English notes (`KDE_Plasma_Wayland_LayerShell.md`) with high cosine similarity.
2. **2-Hop Spreading Activation (`<1.5 ms` in-memory NumPy + Adjacency Graph)**:
   * **Hop 0**: Top-`3` direct cosine matches (`score >= 0.45`) multiplied by `salience`.
   * **Hop 1**: Traverse `[[Wikilinks]]` from those top-`3` seeds; propagate `neighbor_score += seed_score * edge_weight * 0.60`.
   * **Select**: Pick top `4` unique nodes (capped at **`350 tokens`** total) and inject them into the local LLM's `[MEMORY_CONTEXT]` block.
3. **Hot-Reload on Manual Obsidian Edits**: Uses `watchdog` (`inotify`) on the Vault folder so if you edit or delete a `.md` note in Obsidian, `.index/synaptic_cache.sqlite` updates only that file in `<10 ms`.

---

## 3. Asynchronous Write Path: `Qwen 2.5 14B` Dream Gardener

The live `1.5B`/`3B` models **never** mutate Obsidian files directly—they simply append raw conversation turns to an in-memory/SQLite `pending_turns` ring buffer.

### 3.1 Trigger & Preemption Rules
The **Dream Cycle** starts ONLY when **all 4 conditions** hold:
1. `pending_turns` has `>= 4` unprocessed turns (or `>= 1` turn older than `10 minutes`).
2. User idle time `> 30 seconds` (no keyboard/mic activity).
3. `is_gaming == False` (KWin reports no fullscreen game).
4. `/proc/meminfo` reports `MemAvailable > 12 GB`.

If `vad_speech_start` or `user_input` fires mid-dream, the HTTP call to `127.0.0.1:8082` is aborted immediately (`<10 ms`), and `pending_turns` remain queued for the next idle window.

### 3.2 Strict Structured Output Schema (`SynapticGraphGardenerDelta`)
`memory_graph.py` passes `pending_turns` + nearest existing Vault node titles to `Qwen 2.5 14B` (`127.0.0.1:8082`) with `response_format` JSON Schema enforcement:

```json
{
  "type": "object",
  "required": ["upsert_nodes", "add_edges", "reinforce_ids", "episodic_summary"],
  "properties": {
    "upsert_nodes": {
      "type": "array",
      "maxItems": 4,
      "items": {
        "type": "object",
        "required": ["id", "folder", "title", "type", "salience", "summary", "tags"],
        "properties": {
          "id": { "type": "string", "pattern": "^[a-z0-9_-]{3,48}$" },
          "folder": { "enum": ["00_Core_Identity", "01_Projects", "02_People_And_Social", "03_Interests"] },
          "title": { "type": "string" },
          "type": { "enum": ["fact", "project", "preference", "person", "goal"] },
          "salience": { "type": "number", "minimum": 0.1, "maximum": 1.0 },
          "summary": { "type": "string", "maxLength": 420 },
          "tags": { "type": "array", "items": { "type": "string" }, "maxItems": 6 }
        }
      }
    },
    "add_edges": {
      "type": "array",
      "maxItems": 8,
      "items": {
        "type": "object",
        "required": ["source_id", "target_id", "weight", "relation"],
        "properties": {
          "source_id": { "type": "string" },
          "target_id": { "type": "string" },
          "weight": { "type": "number", "minimum": 0.2, "maximum": 1.0 },
          "relation": { "type": "string", "maxLength": 32 }
        }
      }
    },
    "reinforce_ids": { "type": "array", "items": { "type": "string" } },
    "episodic_summary": { "type": "string", "maxLength": 300 }
  }
}
```

### 3.3 Deterministic Graph Hygiene (Python Enforced)
After `14B` returns a valid `SynapticGraphGardenerDelta`, `memory_graph.py` executes three deterministic hygiene passes before writing atomic `.md` files (`tmp` + `os.replace`):
1. **Cosine Deduplication / Entity Merge (`> 0.85`)**: Before creating a new node, embed its `title + summary` with `multilingual-e5-small`. If cosine similarity with an existing node exceeds **`0.85`**, merge the new summary and tags into the existing node instead of spawning duplicates.
2. **Max-6 Outgoing Links Pruning**: Every node keeps at most its **6 highest-weight** `[[Wikilinks]]`, preventing hairball graphs in Obsidian Graph View.
3. **14-Day Exponential Salience Decay**: Once per day (for nodes with `decay_exempt: false`), compute:
   $$\text{salience}_{\text{new}} = \text{salience} \times 0.5^{\Delta t_{\text{days}} / 14}$$
   Nodes decaying below `0.15` are archived to `04_Episodic_Logs/archive/` rather than hard-deleted.

