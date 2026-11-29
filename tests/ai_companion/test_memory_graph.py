"""Unit tests for Widget 07 Obsidian Synaptic Memory Graph & 14B Dream Gardener."""
from __future__ import annotations

import asyncio
import json
import math
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion.bus import AIBus, AIConfig, UserInputEvent, VadSpeechStartEvent  # noqa: E402
from ai_companion.memory_graph import (  # noqa: E402
    ARCHIVE_SALIENCE_THRESHOLD,
    EMBEDDING_DIM,
    MAX_OUTGOING_LINKS,
    SYNAPTIC_GARDENER_SCHEMA,
    VAULT_FOLDERS,
    MemoryGraph,
    MemoryNode,
    MultilingualEmbedder,
    SynapticEdge,
    format_memory_context,
    mem_available_gb,
    parse_obsidian_markdown,
    prune_outgoing_links,
    render_obsidian_markdown,
)


def _make_graph(
    tmp_path: Path,
    *,
    bus: AIBus | None = None,
    mem_gb: float = 18.0,
) -> MemoryGraph:
    vault = tmp_path / "SmartWidgetVault"
    cfg = AIConfig(vault_path=str(vault), models_dir=str(tmp_path / "no_models"))
    return MemoryGraph(
        cfg,
        vault_path=vault,
        bus=bus,
        mem_available_fn=lambda: mem_gb,
    )


class TestVaultSchemaAndMarkdownRoundtrip:
    def test_vault_layout_and_atomic_markdown_roundtrip(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path)
        try:
            for folder in VAULT_FOLDERS:
                assert (graph.vault_path / folder).is_dir()
            assert graph.archive_dir.is_dir()
            assert graph.db_path.is_file()

            node = MemoryNode(
                id="smart-widget-system",
                folder="01_Projects",
                title="Smart Widget System",
                type="project",
                salience=0.94,
                decay_exempt=False,
                last_activated="2026-11-19T07:30:00Z",
                activation_count=18,
                lang="mixed",
                tags=["kde", "wayland", "pyside6", "ai-companion"],
                summary="Arch Linux KDE Plasma 6 desktop widget suite with liquid glass shaders.",
                links=[
                    SynapticEdge(target_id="RTX_3050_VRAM_Budget", weight=0.92, relation="constrained_by"),
                    SynapticEdge(target_id="KDE_Plasma_Wayland_LayerShell", weight=0.88, relation="built_on"),
                    SynapticEdge(target_id="Starry_Neko_Avatar", weight=0.85, relation="visual_form"),
                ],
            )
            saved = graph.upsert_node(node)
            assert saved.file_path is not None and saved.file_path.exists()

            raw_md = saved.file_path.read_text(encoding="utf-8")
            assert "id: smart-widget-system" in raw_md
            assert "## Synaptic Connections" in raw_md
            assert "- [[RTX_3050_VRAM_Budget]] (weight: 0.92, rel: constrained_by)" in raw_md

            reparsed = parse_obsidian_markdown(raw_md, file_path=saved.file_path, folder="01_Projects")
            assert reparsed.id == "smart-widget-system"
            assert reparsed.title == "Smart Widget System"
            assert reparsed.type == "project"
            assert math.isclose(reparsed.salience, 0.94, rel_tol=1e-4)
            assert reparsed.decay_exempt is False
            assert reparsed.last_activated == "2026-11-19T07:30:00Z"
            assert reparsed.activation_count == 18
            assert reparsed.lang == "mixed"
            assert reparsed.tags == ["kde", "wayland", "pyside6", "ai-companion"]
            assert "liquid glass shaders" in reparsed.summary
            assert len(reparsed.links) == 3
            assert reparsed.links[0].target_id == "RTX_3050_VRAM_Budget"
            assert math.isclose(reparsed.links[0].weight, 0.92, rel_tol=1e-4)
            assert reparsed.links[0].relation == "constrained_by"

            # Verify SQLite index persisted node & edges cleanly.
            conn = sqlite3.connect(str(graph.db_path))
            try:
                row = conn.execute(
                    "SELECT id, salience, activation_count FROM nodes WHERE id = ?",
                    ("smart-widget-system",),
                ).fetchone()
                assert row == ("smart-widget-system", 0.94, 18)
                edges = conn.execute(
                    "SELECT target_id, weight, relation FROM edges WHERE source_id = ? ORDER BY weight DESC",
                    ("smart-widget-system",),
                ).fetchall()
                assert len(edges) == 3
                assert edges[0][0] == "RTX_3050_VRAM_Budget"
            finally:
                conn.close()
        finally:
            graph.close()

    def test_watchdog_hot_reload_on_manual_edit(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path)
        graph.start_watcher()
        try:
            manual_path = graph.vault_path / "03_Interests" / "osu-mania.md"
            manual_node = MemoryNode(
                id="osu-mania",
                folder="03_Interests",
                title="osu! Mania 4K Goals",
                type="goal",
                salience=0.80,
                summary="Push 4K accuracy above 97 percent on ranked beatmaps.",
                tags=["osu", "rhythm"],
            )
            manual_path.write_text(render_obsidian_markdown(manual_node), encoding="utf-8")

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if graph.get_node("osu-mania") is not None:
                    break
                time.sleep(0.05)

            loaded = graph.get_node("osu-mania")
            assert loaded is not None
            assert "97 percent" in loaded.summary

            # Edit manually on disk and verify hot-reload updates SQLite & memory.
            manual_node.summary = "Push 4K accuracy above 99 percent with hidden mod."
            manual_path.write_text(render_obsidian_markdown(manual_node), encoding="utf-8")
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                cur = graph.get_node("osu-mania")
                if cur is not None and "99 percent" in cur.summary:
                    break
                time.sleep(0.05)
            cur = graph.get_node("osu-mania")
            assert cur is not None and "99 percent" in cur.summary

            # Delete file on disk and verify hot-removal from SQLite & memory.
            manual_path.unlink()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if graph.get_node("osu-mania") is None:
                    break
                time.sleep(0.05)
            assert graph.get_node("osu-mania") is None
        finally:
            graph.close()

    def test_sqlite_index_rebuilt_when_missing(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path)
        graph.upsert_node(
            MemoryNode(
                id="rebuild-check",
                folder="01_Projects",
                title="Rebuild Check",
                type="project",
                salience=0.85,
                summary="Verifies synaptic_cache.sqlite rebuilds from markdown files.",
            )
        )
        db_path = graph.db_path
        graph.close()

        db_path.unlink()
        assert not db_path.exists()

        reopened = _make_graph(tmp_path)
        try:
            assert db_path.is_file()
            restored = reopened.get_node("rebuild-check")
            assert restored is not None
            assert restored.title == "Rebuild Check"
        finally:
            reopened.close()


class TestEmbedderAndSpreadingActivation:
    def test_multilingual_embedder_fallback_cosine_semantics(self, tmp_path: Path) -> None:
        embedder = MultilingualEmbedder(tmp_path / "missing_e5")
        assert embedder.using_onnx is False

        v_query = embedder.embed_query("KDE Plasma Wayland shader")
        v_match = embedder.embed_passage("KDE Plasma Wayland LayerShell shader integration")
        v_other = embedder.embed_passage("Strawberry banana smoothie recipe with honey")

        assert v_query.shape == (EMBEDDING_DIM,)
        assert math.isclose(float(np.linalg.norm(v_query)), 1.0, rel_tol=1e-5)
        assert float(v_query @ v_match) > 0.55
        assert float(v_query @ v_other) < 0.30

    def test_two_hop_spreading_activation_latency_and_token_cap(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path)
        try:
            # Seed node matches query directly (Hop 0) and points to a neighbor (Hop 1)
            # whose text does not directly overlap the query.
            seed = MemoryNode(
                id="wayland-layershell",
                folder="01_Projects",
                title="KDE Plasma Wayland LayerShell",
                type="project",
                salience=0.95,
                summary="Wayland LayerShell compositor surface for KDE Plasma 6 glass widgets.",
                tags=["kde", "wayland", "shader"],
                links=[
                    SynapticEdge(target_id="rtx-3050-budget", weight=0.95, relation="constrained_by"),
                ],
            )
            neighbor = MemoryNode(
                id="rtx-3050-budget",
                folder="00_Core_Identity",
                title="RTX 3050 VRAM Budget",
                type="fact",
                salience=0.98,
                decay_exempt=True,
                summary="Strict 4 GB GDDR6 budget shared with Whisper and local inference.",
                tags=["gpu", "vram"],
            )
            distractor = MemoryNode(
                id="pepperstone-fx",
                folder="03_Interests",
                title="Pepperstone Forex Strategy",
                type="goal",
                salience=0.80,
                summary="London session breakout entries on EURUSD.",
                tags=["trading"],
            )
            graph.upsert_node(neighbor)
            graph.upsert_node(seed)
            graph.upsert_node(distractor)

            # Add 60 background nodes to verify <5 ms latency at realistic scale.
            for idx in range(60):
                graph.upsert_node(
                    MemoryNode(
                        id=f"bg-note-{idx:02d}",
                        folder="03_Interests",
                        title=f"Background Note {idx}",
                        type="fact",
                        salience=0.40,
                        summary=f"Unrelated archived hobby memo number {idx} about gardening and tea.",
                    )
                )

            t0 = time.perf_counter()
            snippets = graph.retrieve_context(
                "KDE Plasma Wayland LayerShell shader",
                max_nodes=4,
                max_tokens=350,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert elapsed_ms < 5.0, f"Spreading activation took {elapsed_ms:.2f} ms (>= 5 ms)"
            returned_ids = [s.id for s in snippets]
            assert "wayland-layershell" in returned_ids
            assert "rtx-3050-budget" in returned_ids
            assert "pepperstone-fx" not in returned_ids

            hop_map = {s.id: s.hop for s in snippets}
            assert hop_map["wayland-layershell"] == 0
            assert hop_map["rtx-3050-budget"] == 1

            # Verify token budget enforcement.
            tight = graph.retrieve_context(
                "KDE Plasma Wayland LayerShell shader",
                max_nodes=4,
                max_tokens=45,
            )
            assert len(tight) <= 1
            formatted = format_memory_context(snippets, max_tokens=350)
            assert formatted.startswith("[MEMORY_CONTEXT]")
            assert len(formatted) // 4 <= 360
        finally:
            graph.close()


class TestDreamGardenerAndPreemption:
    def test_schema_and_meminfo_parser(self, tmp_path: Path) -> None:
        assert set(SYNAPTIC_GARDENER_SCHEMA["required"]) == {
            "upsert_nodes",
            "add_edges",
            "reinforce_ids",
            "episodic_summary",
        }
        meminfo = tmp_path / "meminfo"
        meminfo.write_text(
            "MemTotal:       32645120 kB\nMemFree:         2000000 kB\nMemAvailable:   16777216 kB\n",
            encoding="utf-8",
        )
        assert math.isclose(mem_available_gb(meminfo), 16.0, rel_tol=1e-6)

    @pytest.mark.asyncio
    async def test_all_four_dream_trigger_guards(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path, mem_gb=18.0)
        called = False

        async def mock_dream_llm(messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]:
            nonlocal called
            called = True
            return {
                "upsert_nodes": [],
                "add_edges": [],
                "reinforce_ids": [],
                "episodic_summary": "Discussed system layout.",
            }

        try:
            now = 1_700_000_000.0
            # Guard 1: < 4 turns and not >= 600s old.
            for i in range(3):
                graph.record_turn("user", f"Turn {i}", timestamp=now - 10.0)
            res = await graph.run_dream_cycle(mock_dream_llm, idle_seconds=45.0, is_gaming=False, now=now)
            assert res.ran is False and res.reason == "insufficient_pending_turns"

            # Add 4th turn -> Guard 2 (idle_seconds <= 30s) blocks.
            graph.record_turn("assistant", "Reply", timestamp=now - 5.0)
            res = await graph.run_dream_cycle(mock_dream_llm, idle_seconds=25.0, is_gaming=False, now=now)
            assert res.ran is False and res.reason == "idle_threshold_not_met"

            # Guard 3: is_gaming=True blocks.
            res = await graph.run_dream_cycle(mock_dream_llm, idle_seconds=45.0, is_gaming=True, now=now)
            assert res.ran is False and res.reason == "gaming_active"

            # Guard 4: MemAvailable <= 12 GB blocks.
            res = await graph.run_dream_cycle(
                mock_dream_llm,
                idle_seconds=45.0,
                is_gaming=False,
                mem_available_gb_override=10.5,
                now=now,
            )
            assert res.ran is False and res.reason == "insufficient_ram"
            assert called is False

            # All 4 satisfied -> succeeds and clears pending_turns.
            res = await graph.run_dream_cycle(
                mock_dream_llm,
                idle_seconds=45.0,
                is_gaming=False,
                mem_available_gb_override=18.0,
                now=now,
            )
            assert res.ran is True
            assert called is True
            assert len(graph.pending_turns) == 0

            # Also verify 1 turn >= 600s old satisfies Guard 1.
            graph.record_turn("user", "Old single turn", timestamp=now - 610.0)
            guard_status = graph.check_dream_guards(idle_seconds=35.0, is_gaming=False, now=now)
            assert guard_status.allowed is True
        finally:
            graph.close()

    @pytest.mark.asyncio
    async def test_mid_dream_abort_event_preempts_and_preserves_turns(self, tmp_path: Path) -> None:
        bus = AIBus()
        graph = _make_graph(tmp_path, bus=bus, mem_gb=20.0)
        try:
            now = time.time()
            for i in range(4):
                graph.record_turn("user", f"Conversation turn {i}", timestamp=now - 5.0)
            assert len(graph.pending_turns) == 4
            bus.clear_dream_abort()

            started = asyncio.Event()

            async def slow_dream_llm(
                messages: list[dict[str, str]],
                schema: dict[str, Any],
            ) -> dict[str, Any]:
                started.set()
                await asyncio.sleep(5.0)
                return {
                    "upsert_nodes": [
                        {
                            "id": "should-not-exist",
                            "folder": "01_Projects",
                            "title": "Should Not Exist",
                            "type": "project",
                            "salience": 0.9,
                            "summary": "Never written due to barge-in.",
                            "tags": ["test"],
                        }
                    ],
                    "add_edges": [],
                    "reinforce_ids": [],
                    "episodic_summary": "Should not be logged.",
                }

            dream_task = asyncio.create_task(
                graph.run_dream_cycle(slow_dream_llm, idle_seconds=45.0, is_gaming=False)
            )
            await started.wait()

            # Simulate speech barge-in on AIBus mid-dream.
            t_abort = time.perf_counter()
            await bus.publish(VadSpeechStartEvent())
            result = await dream_task
            abort_latency_ms = (time.perf_counter() - t_abort) * 1000.0

            assert result.ran is False
            assert result.aborted is True
            assert result.reason == "dream_abort_event"
            assert abort_latency_ms < 50.0
            assert graph.get_node("should-not-exist") is None
            assert not (graph.vault_path / "01_Projects" / "should-not-exist.md").exists()
            assert len(graph.pending_turns) == 4
        finally:
            graph.close()

    @pytest.mark.asyncio
    async def test_bus_user_input_records_turns_and_aborts_dream(self, tmp_path: Path) -> None:
        bus = AIBus()
        graph = _make_graph(tmp_path, bus=bus, mem_gb=20.0)
        try:
            now = time.time()
            for i in range(4):
                await bus.publish(UserInputEvent(text=f"Salut #{i}", lang_hint="fr", timestamp=now - 5.0))
            assert len(graph.pending_turns) == 4
            assert bus.dream_abort_event.is_set()

            bus.clear_dream_abort()
            started = asyncio.Event()

            async def slow_llm(messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]:
                started.set()
                await asyncio.sleep(5.0)
                return {"upsert_nodes": [], "add_edges": [], "reinforce_ids": [], "episodic_summary": ""}

            task = asyncio.create_task(graph.run_dream_cycle(slow_llm, idle_seconds=40.0))
            await started.wait()
            await bus.publish(UserInputEvent(text="Interrupt!", lang_hint="en"))
            res = await task
            assert res.aborted is True
            assert len(graph.pending_turns) == 5
        finally:
            graph.close()


class TestGraphHygienePasses:
    @pytest.mark.asyncio
    async def test_cosine_entity_merge_over_085_deduplicates(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path, mem_gb=24.0)
        try:
            existing = MemoryNode(
                id="rtx-3050-vram-budget",
                folder="00_Core_Identity",
                title="RTX 3050 VRAM Budget",
                type="fact",
                salience=0.88,
                decay_exempt=True,
                summary="Strict 4 GB GDDR6 VRAM limit on the RTX 3050 Mobile GPU.",
                tags=["gpu", "vram"],
            )
            graph.upsert_node(existing)

            for i in range(4):
                graph.record_turn("user", f"VRAM note {i}")

            async def merge_dream_llm(
                messages: list[dict[str, str]],
                schema: dict[str, Any],
            ) -> dict[str, Any]:
                # Propose a different ID with near-identical title+summary (>0.85 cosine)
                # plus a genuinely distinct entity (<0.85 cosine).
                return {
                    "upsert_nodes": [
                        {
                            "id": "rtx3050-memory-cap",
                            "folder": "00_Core_Identity",
                            "title": "RTX 3050 VRAM Budget",
                            "type": "fact",
                            "salience": 0.95,
                            "summary": "Strict 4 GB GDDR6 VRAM limit on the RTX 3050 Mobile GPU for local models.",
                            "tags": ["rtx3050", "hardware"],
                        },
                        {
                            "id": "starry-neko-avatar",
                            "folder": "01_Projects",
                            "title": "Starry Neko PNGTuber Avatar",
                            "type": "project",
                            "salience": 0.85,
                            "summary": "24fps Track 2 animated anime avatar with 16 facial emotes.",
                            "tags": ["avatar", "qml"],
                        },
                    ],
                    "add_edges": [
                        {
                            "source_id": "starry-neko-avatar",
                            "target_id": "rtx3050-memory-cap",
                            "weight": 0.78,
                            "relation": "runs_alongside",
                        }
                    ],
                    "reinforce_ids": ["rtx3050-memory-cap"],
                    "episodic_summary": "Merged RTX 3050 GPU constraint and added Starry Neko.",
                }

            result = await graph.run_dream_cycle(merge_dream_llm, idle_seconds=60.0)
            assert result.ran is True
            assert "rtx-3050-vram-budget" in result.merged_ids
            assert "starry-neko-avatar" in result.created_ids
            assert graph.get_node("rtx3050-memory-cap") is None
            assert not (graph.vault_path / "00_Core_Identity" / "rtx3050-memory-cap.md").exists()

            merged = graph.get_node("rtx-3050-vram-budget")
            assert merged is not None
            assert "for local models" in merged.summary
            assert set(merged.tags) == {"gpu", "vram", "rtx3050", "hardware"}
            assert merged.salience >= 0.95

            # Alias resolution should remap the edge target to the canonical merged node.
            avatar = graph.get_node("starry-neko-avatar")
            assert avatar is not None
            assert avatar.links[0].target_id == "rtx-3050-vram-budget"
        finally:
            graph.close()

    def test_max_6_outgoing_links_pruning(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path)
        try:
            edges = [
                SynapticEdge(target_id=f"target-{i:02d}", weight=0.1 * (i + 1), relation="rel")
                for i in range(9)
            ]
            # 0.1..0.9 -> top 6 are target-08 (0.9) down to target-03 (0.4).
            node = MemoryNode(
                id="hub-node",
                folder="01_Projects",
                title="Hub Node",
                type="project",
                salience=0.9,
                summary="Node with too many candidate links.",
                links=edges,
            )
            saved = graph.upsert_node(node)
            assert len(saved.links) == MAX_OUTGOING_LINKS == 6
            kept_targets = [e.target_id for e in saved.links]
            assert kept_targets == [
                "target-08",
                "target-07",
                "target-06",
                "target-05",
                "target-04",
                "target-03",
            ]

            reparsed = parse_obsidian_markdown(
                saved.file_path.read_text(encoding="utf-8"),  # type: ignore[union-attr]
                file_path=saved.file_path,
                folder="01_Projects",
            )
            assert len(reparsed.links) == 6
            assert prune_outgoing_links(edges, self_id="hub-node")[0].target_id == "target-08"
        finally:
            graph.close()

    def test_14_day_exponential_decay_and_archiving(self, tmp_path: Path) -> None:
        graph = _make_graph(tmp_path)
        try:
            now = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)
            fourteen_days_ago = (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")

            half_node = MemoryNode(
                id="mid-salience",
                folder="01_Projects",
                title="Mid Salience",
                type="project",
                salience=0.80,
                decay_exempt=False,
                last_activated=fourteen_days_ago,
                summary="Should halve from 0.80 to 0.40 after 14 days.",
            )
            low_node = MemoryNode(
                id="fading-memory",
                folder="03_Interests",
                title="Fading Memory",
                type="fact",
                salience=0.25,
                decay_exempt=False,
                last_activated=fourteen_days_ago,
                summary="0.25 * 0.5 = 0.125 < 0.15, should archive rather than delete.",
            )
            exempt_node = MemoryNode(
                id="core-identity",
                folder="00_Core_Identity",
                title="Core Identity",
                type="fact",
                salience=0.99,
                decay_exempt=True,
                last_activated=(now - timedelta(days=120)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                summary="Never decays regardless of elapsed days.",
            )
            graph.upsert_node(half_node)
            graph.upsert_node(low_node)
            graph.upsert_node(exempt_node)

            report = graph.apply_salience_decay(now=now)
            assert report.evaluated == 3
            assert report.decayed == 1
            assert report.exempt_skipped == 1
            assert report.archived == ("fading-memory",)

            kept = graph.get_node("mid-salience")
            assert kept is not None
            assert math.isclose(kept.salience, 0.40, rel_tol=1e-3)

            exempt = graph.get_node("core-identity")
            assert exempt is not None
            assert math.isclose(exempt.salience, 0.99, rel_tol=1e-4)

            assert graph.get_node("fading-memory") is None
            assert not (graph.vault_path / "03_Interests" / "fading-memory.md").exists()
            archived_file = graph.archive_dir / "fading-memory.md"
            assert archived_file.is_file()
            archived_parsed = parse_obsidian_markdown(
                archived_file.read_text(encoding="utf-8"),
                file_path=archived_file,
                folder="04_Episodic_Logs",
            )
            assert archived_parsed.salience < ARCHIVE_SALIENCE_THRESHOLD
            assert math.isclose(archived_parsed.salience, 0.125, rel_tol=1e-3)
        finally:
            graph.close()


class TestJsonMemoryBrainNetwork:
    @pytest.mark.asyncio
    async def test_json_memory_brain_primary_storage_stats_and_legacy_md_interop(
        self, tmp_path: Path
    ) -> None:
        brain_dir = tmp_path / "memory_brain"
        cfg = AIConfig(memory_brain_path=str(brain_dir), models_dir=str(tmp_path / "no_models"))
        graph = MemoryGraph(cfg, memory_brain_path=brain_dir, mem_available_fn=lambda: 20.0)
        try:
            # Self-contained JSON Brain layout (no Obsidian VAULT_FOLDERS required)
            assert graph.brain_index_path.is_file()
            assert graph.nodes_dir.is_dir()
            assert graph.edges_path.is_file()
            assert graph.episodes_path.is_file()
            assert not (brain_dir / "01_Projects").exists()

            n1 = graph.upsert_node(
                MemoryNode(
                    id="gemma-4-local",
                    folder="01_Projects",
                    title="Gemma 4 Local Brain",
                    type="project",
                    salience=0.92,
                    summary="Local inference running Gemma 4 E4B on RTX 3050.",
                    tags=["llm", "gemma4"],
                    links=[SynapticEdge(target_id="kokoro-voice", weight=0.85, relation="speaks_via")],
                )
            )
            n2 = graph.upsert_node(
                MemoryNode(
                    id="kokoro-voice",
                    folder="03_Interests",
                    title="Kokoro Ring Audio",
                    type="fact",
                    salience=0.88,
                    summary="Callback-driven ring buffer audio output for smooth speech.",
                    tags=["tts", "audio"],
                )
            )
            assert n1.file_path == (graph.nodes_dir / "gemma-4-local.json").resolve()
            assert n2.file_path == (graph.nodes_dir / "kokoro-voice.json").resolve()

            # Legacy .md file placed in brain folder is still transparently loaded on sync
            legacy_dir = brain_dir / "00_Core_Identity"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (legacy_dir / "arch-kde.md").write_text(
                render_obsidian_markdown(
                    MemoryNode(
                        id="arch-kde",
                        folder="00_Core_Identity",
                        title="Arch KDE Desktop",
                        type="fact",
                        salience=0.95,
                        summary="Arch Linux KDE Plasma 6 Wayland.",
                    )
                ),
                encoding="utf-8",
            )
            graph.sync_from_disk()
            assert graph.get_node("arch-kde") is not None

            # Record turns and run dream cycle to populate episodes.json
            for i in range(4):
                graph.record_turn("user", f"Brain turn {i}", timestamp=time.time() - 60.0)

            async def _dream_fn(_msgs: Any, _schema: Any) -> dict[str, Any]:
                return {
                    "upsert_nodes": [],
                    "add_edges": [],
                    "reinforce_ids": ["gemma-4-local"],
                    "episodic_summary": "Verified JSON Memory Brain episode logging.",
                }

            res = await graph.run_dream_cycle(_dream_fn, idle_seconds=45.0, is_gaming=False)
            assert res.ran is True
            episodes = json.loads(graph.episodes_path.read_text(encoding="utf-8"))
            assert len(episodes) == 1
            assert "JSON Memory Brain" in episodes[0]["summary"]

            stats = graph.brain_stats()
            assert stats["node_count"] == 3
            assert stats["edge_count"] == 1
            assert stats["episode_count"] == 1
            assert stats["brain_path"] == str(brain_dir.resolve())

            index_data = json.loads(graph.brain_index_path.read_text(encoding="utf-8"))
            assert index_data["node_count"] == 3
            assert index_data["edge_count"] == 1
            assert index_data["episode_count"] == 1
            edges_data = json.loads(graph.edges_path.read_text(encoding="utf-8"))
            assert len(edges_data) == 1
            assert edges_data[0]["source_id"] == "gemma-4-local"
        finally:
            graph.close()

        # Reopen after deleting SQLite cache -> rebuilds cleanly from nodes/*.json
        graph.db_path.unlink()
        reopened = MemoryGraph(cfg, memory_brain_path=brain_dir, mem_available_fn=lambda: 20.0)
        try:
            assert reopened.brain_stats()["node_count"] == 3
            assert reopened.brain_stats()["episode_count"] == 1
            assert reopened.get_node("gemma-4-local") is not None
        finally:
            reopened.close()
