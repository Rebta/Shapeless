"""Full-spec osu! (.osu + .osb) storyboard parser and fast frame evaluator."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import Any

from osu_storyboard_backend.easing import apply_easing

# Layer draw order: Background -> Pass -> Foreground -> Overlay (Fail is skipped in viewer mode)
LAYER_NAME_TO_ID: dict[str, int] = {
    "background": 0,
    "0": 0,
    "fail": 1,
    "1": 1,
    "pass": 2,
    "2": 2,
    "foreground": 3,
    "3": 3,
    "overlay": 4,
    "4": 4,
}

# Origin normalized pivot (ox, oy) in [0, 1] x [0, 1]
ORIGIN_MAP: dict[str, tuple[float, float]] = {
    "topleft": (0.0, 0.0),
    "0": (0.0, 0.0),
    "centre": (0.5, 0.5),
    "center": (0.5, 0.5),
    "1": (0.5, 0.5),
    "centreleft": (0.0, 0.5),
    "centerleft": (0.0, 0.5),
    "2": (0.0, 0.5),
    "topright": (1.0, 0.0),
    "3": (1.0, 0.0),
    "bottomcentre": (0.5, 1.0),
    "bottomcenter": (0.5, 1.0),
    "4": (0.5, 1.0),
    "topcentre": (0.5, 0.0),
    "topcenter": (0.5, 0.0),
    "5": (0.5, 0.0),
    "custom": (0.0, 0.0),
    "6": (0.0, 0.0),
    "centreright": (1.0, 0.5),
    "centerright": (1.0, 0.5),
    "7": (1.0, 0.5),
    "bottomleft": (0.0, 1.0),
    "8": (0.0, 1.0),
    "bottomright": (1.0, 1.0),
    "9": (1.0, 1.0),
}

_MAX_UNROLL_LOOPS = 128


def normalize_asset_path(raw: str) -> str:
    """Normalize Windows/osu! asset relative paths for case-insensitive Linux lookup."""
    s = (raw or "").strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        s = s[1:-1]
    s = s.replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    s = s.lstrip("/")
    return s.lower()


def animation_frame_path(base_path: str, frame_index: int) -> str:
    """Build osu! Animation frame path: ``sb/anim.png`` + idx ``2`` -> ``sb/anim2.png``."""
    dot = base_path.rfind(".")
    if dot <= 0:
        return f"{base_path}{frame_index}"
    return f"{base_path[:dot]}{frame_index}{base_path[dot:]}"


@dataclass(slots=True)
class ScalarCmd:
    start: float
    end: float
    easing: int
    v0: float
    v1: float


@dataclass(slots=True)
class ColorCmd:
    start: float
    end: float
    easing: int
    r0: float
    g0: float
    b0: float
    r1: float
    g1: float
    b1: float


@dataclass(slots=True)
class ParamCmd:
    start: float
    end: float  # math.inf when start == end (permanent toggle in osu! spec)


@dataclass(slots=True)
class LoopChannel:
    """Compact representation for high-count loops (loop_count > _MAX_UNROLL_LOOPS)."""

    loop_start: float
    loop_count: int
    loop_duration: float
    fade: list[ScalarCmd] = field(default_factory=list)
    move_x: list[ScalarCmd] = field(default_factory=list)
    move_y: list[ScalarCmd] = field(default_factory=list)
    scale_x: list[ScalarCmd] = field(default_factory=list)
    scale_y: list[ScalarCmd] = field(default_factory=list)
    rotate: list[ScalarCmd] = field(default_factory=list)
    color: list[ColorCmd] = field(default_factory=list)
    additive: list[ParamCmd] = field(default_factory=list)
    flip_h: list[ParamCmd] = field(default_factory=list)
    flip_v: list[ParamCmd] = field(default_factory=list)
    _fade_s: list[float] = field(default_factory=list, repr=False)
    _mx_s: list[float] = field(default_factory=list, repr=False)
    _my_s: list[float] = field(default_factory=list, repr=False)
    _sx_s: list[float] = field(default_factory=list, repr=False)
    _sy_s: list[float] = field(default_factory=list, repr=False)
    _rot_s: list[float] = field(default_factory=list, repr=False)
    _col_s: list[float] = field(default_factory=list, repr=False)

    def finalize_starts(self) -> None:
        self._fade_s = [c.start for c in self.fade]
        self._mx_s = [c.start for c in self.move_x]
        self._my_s = [c.start for c in self.move_y]
        self._sx_s = [c.start for c in self.scale_x]
        self._sy_s = [c.start for c in self.scale_y]
        self._rot_s = [c.start for c in self.rotate]
        self._col_s = [c.start for c in self.color]

    @property
    def end_time(self) -> float:
        return self.loop_start + self.loop_duration * self.loop_count


@dataclass(slots=True)
class EvaluatedSprite:
    """Render-ready transform & visual state of one active sprite at time ``t_ms``."""

    asset_key: str
    layer: int
    origin_x: float
    origin_y: float
    x: float
    y: float
    scale_x: float
    scale_y: float
    rotation: float
    alpha: float
    r: float
    g: float
    b: float
    additive: bool
    flip_h: bool
    flip_v: bool


def _eval_scalar_list(cmds: list[ScalarCmd], starts: list[float], t: float, default: float) -> float:
    if not cmds:
        return default
    if t < starts[0]:
        return cmds[0].v0
    idx = bisect_right(starts, t) - 1
    if idx < 0:
        return cmds[0].v0
    cmd = cmds[idx]
    if cmd.end <= cmd.start or t >= cmd.end:
        return cmd.v1
    u = apply_easing(cmd.easing, (t - cmd.start) / (cmd.end - cmd.start))
    return cmd.v0 + (cmd.v1 - cmd.v0) * u


def _eval_color_list(
    cmds: list[ColorCmd], starts: list[float], t: float
) -> tuple[float, float, float]:
    if not cmds:
        return (1.0, 1.0, 1.0)
    if t < starts[0]:
        c = cmds[0]
        return (c.r0, c.g0, c.b0)
    idx = bisect_right(starts, t) - 1
    if idx < 0:
        c = cmds[0]
        return (c.r0, c.g0, c.b0)
    c = cmds[idx]
    if c.end <= c.start or t >= c.end:
        return (c.r1, c.g1, c.b1)
    u = apply_easing(c.easing, (t - c.start) / (c.end - c.start))
    return (
        c.r0 + (c.r1 - c.r0) * u,
        c.g0 + (c.g1 - c.g0) * u,
        c.b0 + (c.b1 - c.b0) * u,
    )


def _eval_param_list(cmds: list[ParamCmd], t: float) -> bool:
    for p in cmds:
        if p.start <= t < p.end:
            return True
    return False


@dataclass
class StoryboardSprite:
    """Single osu! Sprite or Animation object with compiled command timelines."""

    asset_key: str
    layer: int
    origin_x: float
    origin_y: float
    init_x: float
    init_y: float
    order_index: int = 0
    is_animation: bool = False
    frame_count: int = 1
    frame_delay: float = 0.0
    loop_once: bool = False

    fade: list[ScalarCmd] = field(default_factory=list)
    move_x: list[ScalarCmd] = field(default_factory=list)
    move_y: list[ScalarCmd] = field(default_factory=list)
    scale_x: list[ScalarCmd] = field(default_factory=list)
    scale_y: list[ScalarCmd] = field(default_factory=list)
    rotate: list[ScalarCmd] = field(default_factory=list)
    color: list[ColorCmd] = field(default_factory=list)
    additive: list[ParamCmd] = field(default_factory=list)
    flip_h: list[ParamCmd] = field(default_factory=list)
    flip_v: list[ParamCmd] = field(default_factory=list)
    large_loops: list[LoopChannel] = field(default_factory=list)

    # Precomputed search indices & lifetime bounds
    start_time: float = math.inf
    end_time: float = -math.inf
    _fade_s: list[float] = field(default_factory=list, repr=False)
    _mx_s: list[float] = field(default_factory=list, repr=False)
    _my_s: list[float] = field(default_factory=list, repr=False)
    _sx_s: list[float] = field(default_factory=list, repr=False)
    _sy_s: list[float] = field(default_factory=list, repr=False)
    _rot_s: list[float] = field(default_factory=list, repr=False)
    _col_s: list[float] = field(default_factory=list, repr=False)
    _anim_keys: list[str] = field(default_factory=list, repr=False)

    def finalize(self) -> None:
        """Sort command timelines, precompute bisect keys, and determine exact sprite lifetime."""
        min_t = math.inf
        max_t = -math.inf

        def _prep_scalar(cmds: list[ScalarCmd]) -> list[float]:
            nonlocal min_t, max_t
            if not cmds:
                return []
            cmds.sort(key=lambda c: c.start)
            for c in cmds:
                if c.start < min_t:
                    min_t = c.start
                if c.end > max_t:
                    max_t = c.end
            return [c.start for c in cmds]

        self._fade_s = _prep_scalar(self.fade)
        self._mx_s = _prep_scalar(self.move_x)
        self._my_s = _prep_scalar(self.move_y)
        self._sx_s = _prep_scalar(self.scale_x)
        self._sy_s = _prep_scalar(self.scale_y)
        self._rot_s = _prep_scalar(self.rotate)

        if self.color:
            self.color.sort(key=lambda c: c.start)
            for c in self.color:
                if c.start < min_t:
                    min_t = c.start
                if c.end > max_t:
                    max_t = c.end
            self._col_s = [c.start for c in self.color]
        else:
            self._col_s = []

        for plist in (self.additive, self.flip_h, self.flip_v):
            if plist:
                plist.sort(key=lambda p: p.start)
                for p in plist:
                    if p.start < min_t:
                        min_t = p.start
                    finite_end = p.start if math.isinf(p.end) else p.end
                    if finite_end > max_t:
                        max_t = finite_end

        for lp in self.large_loops:
            if lp.loop_start < min_t:
                min_t = lp.loop_start
            if lp.end_time > max_t:
                max_t = lp.end_time

        self.start_time = min_t
        self.end_time = max_t

        if self.is_animation and self.frame_count > 1:
            self._anim_keys = [
                animation_frame_path(self.asset_key, idx) for idx in range(self.frame_count)
            ]
        else:
            self._anim_keys = []

    def evaluate(self, t_ms: float) -> EvaluatedSprite | None:
        """Evaluate this sprite at ``t_ms``; return None if inactive or invisible."""
        if t_ms < self.start_time or t_ms > self.end_time:
            return None

        # Alpha-first early-out: skip evaluating x/y/scale/rot/color/params for invisible sprites
        alpha = _eval_scalar_list(self.fade, self._fade_s, t_ms, 1.0)
        if alpha <= 0.002 and not any(lp.fade for lp in self.large_loops):
            return None

        x = _eval_scalar_list(self.move_x, self._mx_s, t_ms, self.init_x)
        y = _eval_scalar_list(self.move_y, self._my_s, t_ms, self.init_y)
        sx = _eval_scalar_list(self.scale_x, self._sx_s, t_ms, 1.0)
        sy = _eval_scalar_list(self.scale_y, self._sy_s, t_ms, 1.0)
        rot = _eval_scalar_list(self.rotate, self._rot_s, t_ms, 0.0)
        r, g, b = _eval_color_list(self.color, self._col_s, t_ms)
        additive = _eval_param_list(self.additive, t_ms)
        flip_h = _eval_param_list(self.flip_h, t_ms)
        flip_v = _eval_param_list(self.flip_v, t_ms)

        # Evaluate any large compact loops active at t_ms (using precomputed start arrays)
        for lp in self.large_loops:
            if t_ms < lp.loop_start or lp.loop_duration <= 0.0:
                continue
            elapsed = t_ms - lp.loop_start
            it = int(elapsed // lp.loop_duration)
            if it >= lp.loop_count:
                rel_t = lp.loop_duration
            else:
                rel_t = elapsed - it * lp.loop_duration
            if lp.fade:
                alpha = _eval_scalar_list(lp.fade, lp._fade_s, rel_t, alpha)
            if lp.move_x:
                x = _eval_scalar_list(lp.move_x, lp._mx_s, rel_t, x)
            if lp.move_y:
                y = _eval_scalar_list(lp.move_y, lp._my_s, rel_t, y)
            if lp.scale_x:
                sx = _eval_scalar_list(lp.scale_x, lp._sx_s, rel_t, sx)
            if lp.scale_y:
                sy = _eval_scalar_list(lp.scale_y, lp._sy_s, rel_t, sy)
            if lp.rotate:
                rot = _eval_scalar_list(lp.rotate, lp._rot_s, rel_t, rot)
            if lp.color:
                r, g, b = _eval_color_list(lp.color, lp._col_s, rel_t)
            if lp.additive and _eval_param_list(lp.additive, rel_t):
                additive = True
            if lp.flip_h and _eval_param_list(lp.flip_h, rel_t):
                flip_h = True
            if lp.flip_v and _eval_param_list(lp.flip_v, rel_t):
                flip_v = True

        if alpha <= 0.002 or abs(sx) <= 1e-5 or abs(sy) <= 1e-5:
            return None

        asset_key = self.asset_key
        if self._anim_keys and self.frame_delay > 0.0:
            elapsed = max(0.0, t_ms - self.start_time)
            fi = int(elapsed // self.frame_delay)
            if self.loop_once:
                fi = min(self.frame_count - 1, fi)
            else:
                fi = fi % self.frame_count
            asset_key = self._anim_keys[fi]

        return EvaluatedSprite(
            asset_key=asset_key,
            layer=self.layer,
            origin_x=self.origin_x,
            origin_y=self.origin_y,
            x=x,
            y=y,
            scale_x=sx,
            scale_y=sy,
            rotation=rot,
            alpha=max(0.0, min(1.0, alpha)),
            r=max(0.0, min(1.0, r)),
            g=max(0.0, min(1.0, g)),
            b=max(0.0, min(1.0, b)),
            additive=additive,
            flip_h=flip_h,
            flip_v=flip_v,
        )


@dataclass
class ParsedStoryboard:
    """Complete compiled osu! storyboard ready for high-FPS frame evaluation."""

    title: str = ""
    title_unicode: str = ""
    artist: str = ""
    artist_unicode: str = ""
    creator: str = ""
    version: str = ""
    audio_filename: str = ""
    audio_lead_in_ms: int = 0
    preview_time_ms: int = 0
    widescreen_storyboard: bool = True
    background_asset: str = ""
    background_overridden: bool = False
    video_asset: str = ""
    video_offset_ms: int = 0
    sprites: list[StoryboardSprite] = field(default_factory=list)
    duration_ms: float = 0.0
    referenced_assets: set[str] = field(default_factory=set)

    # 1-second time-bucket index for O(active) evaluation even on 10,000-sprite Storybrew maps
    _buckets: dict[int, list[int]] = field(default_factory=dict, repr=False)
    _long_lived: list[int] = field(default_factory=list, repr=False)

    def build_index(self) -> None:
        """Sort sprites by (layer, declaration order) and build 1-second interval buckets."""
        # Filter out Fail layer (layer == 1) and sprites with no valid commands
        active_sprites = [
            sp
            for sp in self.sprites
            if sp.layer != 1 and math.isfinite(sp.start_time) and math.isfinite(sp.end_time)
        ]
        active_sprites.sort(key=lambda sp: (sp.layer, sp.order_index))
        self.sprites = active_sprites

        self._buckets.clear()
        self._long_lived.clear()
        self.referenced_assets.clear()
        max_end = 0.0

        for idx, sp in enumerate(self.sprites):
            if sp.end_time > max_end:
                max_end = sp.end_time
            if sp._anim_keys:
                self.referenced_assets.update(sp._anim_keys)
            else:
                self.referenced_assets.add(sp.asset_key)

            if self.background_asset and sp.asset_key == self.background_asset:
                self.background_overridden = True

            s_sec = max(-60, int(math.floor(sp.start_time / 1000.0)))
            e_sec = min(3600, int(math.floor(sp.end_time / 1000.0)))
            if (e_sec - s_sec) > 600:
                self._long_lived.append(idx)
            # Insert directly in sorted Z-order so per-frame lookup needs zero set/sort work
            for sec in range(s_sec, e_sec + 1):
                self._buckets.setdefault(sec, []).append(idx)

        self.duration_ms = max(0.0, max_end)

    def evaluate_frame(self, t_ms: float) -> list[EvaluatedSprite]:
        """Return all visible sprites in exact Z-order at timestamp ``t_ms``."""
        sec = int(math.floor(t_ms / 1000.0))
        indices = self._buckets.get(sec)
        if not indices:
            indices = self._long_lived
            if not indices:
                return []

        out: list[EvaluatedSprite] = []
        sprites = self.sprites
        for idx in indices:
            ev = sprites[idx].evaluate(t_ms)
            if ev is not None:
                out.append(ev)
        return out


def _safe_float(val: str, default: float = 0.0) -> float:
    try:
        v = float(val.strip())
        return v if math.isfinite(v) else default
    except (ValueError, TypeError):
        return default


def _safe_int(val: str, default: int = 0) -> int:
    try:
        return int(round(float(val.strip())))
    except (ValueError, TypeError):
        return default


def _expand_variables(line: str, variables: dict[str, str]) -> str:
    if not variables or "$" not in line:
        return line
    out = line
    for k, v in variables.items():
        if k in out:
            out = out.replace(k, v)
    return out


def _indent_depth(raw_line: str) -> int:
    depth = 0
    for ch in raw_line:
        if ch in (" ", "_"):
            depth += 1
        elif ch == "\t":
            depth += 1
        else:
            break
    return depth


def _append_parsed_command(
    target: StoryboardSprite | LoopChannel,
    parts: list[str],
    time_offset: float = 0.0,
) -> float:
    """Parse one basic command (F/M/MX/MY/S/V/R/C/P), expanding chained steps.

    Returns the latest end time produced (relative to ``time_offset == 0``).
    """
    if len(parts) < 5:
        return 0.0
    ctype = parts[0].strip().upper()
    easing = _safe_int(parts[1], 0)
    t0 = _safe_float(parts[2], 0.0)
    t1_raw = parts[3].strip()
    t1 = t0 if t1_raw == "" else _safe_float(t1_raw, t0)
    if t1 < t0:
        t1 = t0
    step_dur = t1 - t0
    params = parts[4:]
    max_end = t1

    if ctype == "F":
        vals = [_safe_float(p, 1.0) for p in params if p.strip() != ""]
        if not vals:
            return max_end
        if len(vals) == 1:
            target.fade.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, vals[0], vals[0]))
        else:
            for i in range(len(vals) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                target.fade.append(ScalarCmd(s + time_offset, e + time_offset, easing, vals[i], vals[i + 1]))
        return max_end

    if ctype == "M":
        vals = [_safe_float(p, 0.0) for p in params if p.strip() != ""]
        if len(vals) < 2:
            return max_end
        pairs = [(vals[i], vals[i + 1]) for i in range(0, len(vals) - 1, 2)]
        if len(pairs) == 1:
            x0, y0 = pairs[0]
            target.move_x.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, x0, x0))
            target.move_y.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, y0, y0))
        else:
            for i in range(len(pairs) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                x0, y0 = pairs[i]
                x1, y1 = pairs[i + 1]
                target.move_x.append(ScalarCmd(s + time_offset, e + time_offset, easing, x0, x1))
                target.move_y.append(ScalarCmd(s + time_offset, e + time_offset, easing, y0, y1))
        return max_end

    if ctype == "MX":
        vals = [_safe_float(p, 0.0) for p in params if p.strip() != ""]
        if not vals:
            return max_end
        if len(vals) == 1:
            target.move_x.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, vals[0], vals[0]))
        else:
            for i in range(len(vals) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                target.move_x.append(ScalarCmd(s + time_offset, e + time_offset, easing, vals[i], vals[i + 1]))
        return max_end

    if ctype == "MY":
        vals = [_safe_float(p, 0.0) for p in params if p.strip() != ""]
        if not vals:
            return max_end
        if len(vals) == 1:
            target.move_y.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, vals[0], vals[0]))
        else:
            for i in range(len(vals) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                target.move_y.append(ScalarCmd(s + time_offset, e + time_offset, easing, vals[i], vals[i + 1]))
        return max_end

    if ctype == "S":
        vals = [_safe_float(p, 1.0) for p in params if p.strip() != ""]
        if not vals:
            return max_end
        if len(vals) == 1:
            target.scale_x.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, vals[0], vals[0]))
            target.scale_y.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, vals[0], vals[0]))
        else:
            for i in range(len(vals) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                target.scale_x.append(ScalarCmd(s + time_offset, e + time_offset, easing, vals[i], vals[i + 1]))
                target.scale_y.append(ScalarCmd(s + time_offset, e + time_offset, easing, vals[i], vals[i + 1]))
        return max_end

    if ctype == "V":
        vals = [_safe_float(p, 1.0) for p in params if p.strip() != ""]
        if len(vals) < 2:
            return max_end
        pairs = [(vals[i], vals[i + 1]) for i in range(0, len(vals) - 1, 2)]
        if len(pairs) == 1:
            sx0, sy0 = pairs[0]
            target.scale_x.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, sx0, sx0))
            target.scale_y.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, sy0, sy0))
        else:
            for i in range(len(pairs) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                sx0, sy0 = pairs[i]
                sx1, sy1 = pairs[i + 1]
                target.scale_x.append(ScalarCmd(s + time_offset, e + time_offset, easing, sx0, sx1))
                target.scale_y.append(ScalarCmd(s + time_offset, e + time_offset, easing, sy0, sy1))
        return max_end

    if ctype == "R":
        vals = [_safe_float(p, 0.0) for p in params if p.strip() != ""]
        if not vals:
            return max_end
        if len(vals) == 1:
            target.rotate.append(ScalarCmd(t0 + time_offset, t1 + time_offset, easing, vals[0], vals[0]))
        else:
            for i in range(len(vals) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                target.rotate.append(ScalarCmd(s + time_offset, e + time_offset, easing, vals[i], vals[i + 1]))
        return max_end

    if ctype == "C":
        vals = [_safe_float(p, 255.0) / 255.0 for p in params if p.strip() != ""]
        if len(vals) < 3:
            return max_end
        triples = [(vals[i], vals[i + 1], vals[i + 2]) for i in range(0, len(vals) - 2, 3)]
        if len(triples) == 1:
            r0, g0, b0 = triples[0]
            target.color.append(ColorCmd(t0 + time_offset, t1 + time_offset, easing, r0, g0, b0, r0, g0, b0))
        else:
            for i in range(len(triples) - 1):
                s = t0 + i * step_dur
                e = s + step_dur
                max_end = max(max_end, e)
                r0, g0, b0 = triples[i]
                r1, g1, b1 = triples[i + 1]
                target.color.append(ColorCmd(s + time_offset, e + time_offset, easing, r0, g0, b0, r1, g1, b1))
        return max_end

    if ctype == "P":
        flag = params[0].strip().upper()
        end_bound = math.inf if abs(t1 - t0) < 1e-6 else (t1 + time_offset)
        pc = ParamCmd(t0 + time_offset, end_bound)
        if flag == "A":
            target.additive.append(pc)
        elif flag == "H":
            target.flip_h.append(pc)
        elif flag == "V":
            target.flip_v.append(pc)
        return max_end

    return max_end


def _flush_loop(
    sprite: StoryboardSprite,
    loop_start: float,
    loop_count: int,
    loop_lines: list[list[str]],
) -> None:
    if loop_count <= 0 or not loop_lines:
        return
    # Measure single-iteration duration
    probe = LoopChannel(loop_start=loop_start, loop_count=loop_count, loop_duration=0.0)
    max_rel_end = 0.0
    for parts in loop_lines:
        end_t = _append_parsed_command(probe, parts, time_offset=0.0)
        if end_t > max_rel_end:
            max_rel_end = end_t
    if max_rel_end <= 0.0:
        max_rel_end = 1.0
    probe.loop_duration = max_rel_end

    if loop_count <= _MAX_UNROLL_LOOPS:
        for i in range(loop_count):
            offset = loop_start + i * max_rel_end
            for parts in loop_lines:
                _append_parsed_command(sprite, parts, time_offset=offset)
    else:
        for cmds in (
            probe.fade,
            probe.move_x,
            probe.move_y,
            probe.scale_x,
            probe.scale_y,
            probe.rotate,
            probe.color,
        ):
            cmds.sort(key=lambda c: c.start)
        probe.finalize_starts()
        sprite.large_loops.append(probe)


def _parse_section_lines(
    text: str,
    sb: ParsedStoryboard,
    order_counter: list[int],
    *,
    is_osb: bool = False,
) -> None:
    section = ""
    variables: dict[str, str] = {}
    current_sprite: StoryboardSprite | None = None
    in_loop = False
    in_trigger = False
    loop_start = 0.0
    loop_count = 0
    loop_lines: list[list[str]] = []

    def _close_compound() -> None:
        nonlocal in_loop, in_trigger, loop_lines
        if in_loop and current_sprite is not None and loop_lines:
            _flush_loop(current_sprite, loop_start, loop_count, loop_lines)
        in_loop = False
        in_trigger = False
        loop_lines = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            _close_compound()
            section = stripped[1:-1].strip().lower()
            continue

        if section == "variables":
            if "=" in stripped:
                k, v = stripped.split("=", 1)
                k = k.strip()
                if k:
                    variables[k] = v.strip()
            continue

        if not is_osb and section == "general":
            if ":" in stripped:
                k, v = stripped.split(":", 1)
                kl = k.strip().lower()
                vs = v.strip()
                if kl == "audiofilename":
                    sb.audio_filename = vs
                elif kl == "audioleadin":
                    sb.audio_lead_in_ms = _safe_int(vs, 0)
                elif kl == "previewtime":
                    sb.preview_time_ms = _safe_int(vs, 0)
                elif kl == "widescreenstoryboard":
                    sb.widescreen_storyboard = vs != "0"
            continue

        if not is_osb and section == "metadata":
            if ":" in stripped:
                k, v = stripped.split(":", 1)
                kl = k.strip().lower()
                vs = v.strip()
                if kl == "title":
                    sb.title = vs
                elif kl == "titleunicode":
                    sb.title_unicode = vs
                elif kl == "artist":
                    sb.artist = vs
                elif kl == "artistunicode":
                    sb.artist_unicode = vs
                elif kl == "creator":
                    sb.creator = vs
                elif kl == "version":
                    sb.version = vs
            continue

        if section != "events":
            continue

        expanded = _expand_variables(line, variables)
        depth = _indent_depth(expanded)
        body = expanded.lstrip(" _\t")
        if not body or body.startswith("//"):
            continue
        parts = [p.strip() for p in body.split(",")]
        head = parts[0]
        head_low = head.lower()

        if depth == 0:
            _close_compound()
            current_sprite = None

            # Background event: 0,0,"bg.jpg",xOffset,yOffset
            if head_low in ("0", "background") and len(parts) >= 3:
                if not sb.background_asset:
                    sb.background_asset = normalize_asset_path(parts[2])
                continue

            # Video event: Video,startTime,"video.mp4" or 1,startTime,"video.mp4"
            if head_low in ("1", "video") and len(parts) >= 3:
                if not sb.video_asset:
                    sb.video_offset_ms = _safe_int(parts[1], 0)
                    sb.video_asset = normalize_asset_path(parts[2])
                continue

            # Sprite,layer,origin,"filepath",x,y
            if head_low in ("sprite", "4") and len(parts) >= 6:
                layer = LAYER_NAME_TO_ID.get(parts[1].lower(), 0)
                ox, oy = ORIGIN_MAP.get(parts[2].lower(), (0.5, 0.5))
                asset = normalize_asset_path(parts[3])
                ix = _safe_float(parts[4], 320.0)
                iy = _safe_float(parts[5], 240.0)
                sp = StoryboardSprite(
                    asset_key=asset,
                    layer=layer,
                    origin_x=ox,
                    origin_y=oy,
                    init_x=ix,
                    init_y=iy,
                    order_index=order_counter[0],
                )
                order_counter[0] += 1
                sb.sprites.append(sp)
                current_sprite = sp
                continue

            # Animation,layer,origin,"filepath",x,y,frameCount,frameDelay[,looptype]
            if head_low in ("animation", "6") and len(parts) >= 8:
                layer = LAYER_NAME_TO_ID.get(parts[1].lower(), 0)
                ox, oy = ORIGIN_MAP.get(parts[2].lower(), (0.5, 0.5))
                asset = normalize_asset_path(parts[3])
                ix = _safe_float(parts[4], 320.0)
                iy = _safe_float(parts[5], 240.0)
                fcount = max(1, _safe_int(parts[6], 1))
                fdelay = max(1.0, _safe_float(parts[7], 100.0))
                ltype = parts[8].lower() if len(parts) >= 9 else "loopforever"
                sp = StoryboardSprite(
                    asset_key=asset,
                    layer=layer,
                    origin_x=ox,
                    origin_y=oy,
                    init_x=ix,
                    init_y=iy,
                    order_index=order_counter[0],
                    is_animation=True,
                    frame_count=fcount,
                    frame_delay=fdelay,
                    loop_once=(ltype == "looponce"),
                )
                order_counter[0] += 1
                sb.sprites.append(sp)
                current_sprite = sp
                continue
            continue

        # Indented command lines belonging to current_sprite
        if current_sprite is None:
            continue

        if depth == 1:
            _close_compound()
            cmd_up = head.upper()
            if cmd_up == "L" and len(parts) >= 3:
                in_loop = True
                loop_start = _safe_float(parts[1], 0.0)
                loop_count = max(0, _safe_int(parts[2], 0))
                loop_lines = []
            elif cmd_up == "T":
                in_trigger = True
            else:
                _append_parsed_command(current_sprite, parts, time_offset=0.0)
        elif depth >= 2:
            if in_loop:
                loop_lines.append(parts)
            elif in_trigger:
                # Gameplay triggers (HitSound / Passing / Failing) are ignored in passive wallpaper mode
                pass
            else:
                _append_parsed_command(current_sprite, parts, time_offset=0.0)

    _close_compound()


def parse_storyboard_texts(
    osu_text: str = "",
    osb_text: str = "",
) -> ParsedStoryboard:
    """Parse combined ``.osu`` and ``.osb`` text into an indexed :class:`ParsedStoryboard`."""
    sb = ParsedStoryboard()
    counter = [0]
    if osu_text:
        _parse_section_lines(osu_text, sb, counter, is_osb=False)
    if osb_text:
        _parse_section_lines(osb_text, sb, counter, is_osb=True)
    for sp in sb.sprites:
        sp.finalize()
    sb.build_index()
    return sb


def parse_osu_metadata_fast(osu_text: str) -> dict[str, Any]:
    """Fast header-only scanner for indexing thousands of beatmaps without compiling commands."""
    meta: dict[str, Any] = {
        "title": "",
        "title_unicode": "",
        "artist": "",
        "artist_unicode": "",
        "creator": "",
        "version": "",
        "beatmapset_id": 0,
        "beatmap_id": 0,
        "audio_filename": "",
        "background_asset": "",
        "video_asset": "",
        "inline_sprite_count": 0,
    }
    section = ""
    for raw_line in osu_text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith("//"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            if section in ("timingpoints", "colours", "hitobjects"):
                break
            continue
        if section == "general" and ":" in s:
            k, v = s.split(":", 1)
            if k.strip().lower() == "audiofilename":
                meta["audio_filename"] = v.strip()
        elif section == "metadata" and ":" in s:
            k, v = s.split(":", 1)
            kl = k.strip().lower()
            vs = v.strip()
            if kl == "title":
                meta["title"] = vs
            elif kl == "titleunicode":
                meta["title_unicode"] = vs
            elif kl == "artist":
                meta["artist"] = vs
            elif kl == "artistunicode":
                meta["artist_unicode"] = vs
            elif kl == "creator":
                meta["creator"] = vs
            elif kl == "version":
                meta["version"] = vs
            elif kl == "beatmapsetid":
                meta["beatmapset_id"] = _safe_int(vs, 0)
            elif kl == "beatmapid":
                meta["beatmap_id"] = _safe_int(vs, 0)
        elif section == "events":
            if raw_line[0:1] in (" ", "_", "\t"):
                continue
            low = s.lower()
            if low.startswith(("sprite,", "4,", "animation,", "6,")):
                meta["inline_sprite_count"] += 1
            elif low.startswith(("0,", "background,")) and not meta["background_asset"]:
                parts = s.split(",")
                if len(parts) >= 3:
                    meta["background_asset"] = normalize_asset_path(parts[2])
            elif low.startswith(("1,", "video,")) and not meta["video_asset"]:
                parts = s.split(",")
                if len(parts) >= 3:
                    meta["video_asset"] = normalize_asset_path(parts[2])
    return meta


def create_demo_storyboard(dest_dir: Path) -> Path:
    """Generate a ready-to-play cosmic osu! storyboard + ambient audio track for instant preview."""
    import struct
    import wave

    from PIL import Image, ImageDraw

    dest_dir.mkdir(parents=True, exist_ok=True)
    sb_dir = dest_dir / "sb"
    sb_dir.mkdir(parents=True, exist_ok=True)

    # 1. Deep space gradient background (1280x720)
    bg_path = dest_dir / "bg.png"
    if not bg_path.is_file():
        bg = Image.new("RGBA", (640, 360), (8, 10, 22, 255))
        px = bg.load()
        for y in range(360):
            ty = y / 359.0
            for x in range(640):
                tx = x / 639.0
                dx = tx - 0.5
                dy = ty - 0.45
                d = math.sqrt(dx * dx + dy * dy)
                glow = max(0.0, 1.0 - d * 1.45) ** 2
                r = int(min(255, 10 + 38 * glow + 16 * (1.0 - ty)))
                g = int(min(255, 12 + 26 * glow + 12 * tx))
                b = int(min(255, 28 + 86 * glow + 28 * ty))
                px[x, y] = (r, g, b, 255)
        bg.save(bg_path)

    # 2. Soft radial glow orb sprite (128x128)
    orb_path = sb_dir / "orb.png"
    if not orb_path.is_file():
        orb = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        px = orb.load()
        for y in range(128):
            dy = (y - 63.5) / 63.5
            for x in range(128):
                dx = (x - 63.5) / 63.5
                r = math.sqrt(dx * dx + dy * dy)
                a = max(0.0, 1.0 - r) ** 2.4
                px[x, y] = (255, 255, 255, int(a * 255))
        orb.save(orb_path)

    # 3. Crisp geometric ring sprite (256x256)
    ring_path = sb_dir / "ring.png"
    if not ring_path.is_file():
        ring = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw = ImageDraw.Draw(ring)
        draw.ellipse((14, 14, 242, 242), outline=(255, 255, 255, 230), width=4)
        draw.ellipse((28, 28, 228, 228), outline=(255, 255, 255, 90), width=2)
        ring.save(ring_path)

    # 4. Diamond/star prism sprite (128x128)
    prism_path = sb_dir / "prism.png"
    if not prism_path.is_file():
        prism = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        draw = ImageDraw.Draw(prism)
        draw.polygon([(64, 6), (122, 64), (64, 122), (6, 64)], outline=(255, 255, 255, 230), width=3)
        draw.polygon([(64, 26), (102, 64), (64, 102), (26, 64)], fill=(255, 255, 255, 42))
        prism.save(prism_path)

    # 5. Light ray bar (32x256)
    beam_path = sb_dir / "beam.png"
    if not beam_path.is_file():
        beam = Image.new("RGBA", (32, 256), (0, 0, 0, 0))
        px = beam.load()
        for y in range(256):
            vy = math.sin((y / 255.0) * math.pi)
            for x in range(32):
                vx = max(0.0, 1.0 - abs(x - 15.5) / 15.5) ** 2
                px[x, y] = (255, 255, 255, int(vx * vy * 220))
        beam.save(beam_path)

    # 6. Synthesize a warm 24-second ambient chord progression WAV (120 BPM, normalized loudness)
    audio_path = dest_dir / "demo_audio.wav"
    audio_ver_marker = dest_dir / ".demo_audio_v2"
    if not audio_path.is_file() or not audio_ver_marker.is_file():
        sr = 22050
        dur_s = 24
        chords = [
            (220.00, 261.63, 329.63, 392.00),  # Am7
            (174.61, 220.00, 261.63, 329.63),  # Fmaj7
            (196.00, 246.94, 293.66, 392.00),  # G6
            (164.81, 246.94, 293.66, 329.63),  # Em7
        ]
        frames = bytearray()
        for i in range(sr * dur_s):
            t = i / sr
            chord = chords[int(t // 6.0) % len(chords)]
            beat_phase = (t * 2.0) % 1.0
            pulse = 0.72 + 0.28 * math.exp(-beat_phase * 4.5)
            env = min(1.0, t / 0.4) * min(1.0, max(0.0, (dur_s - t) / 0.8))
            val = 0.0
            for idx_f, freq in enumerate(chord):
                val += math.sin(2.0 * math.pi * freq * t) * (0.24 if idx_f == 0 else 0.16)
                val += math.sin(2.0 * math.pi * (freq * 0.5) * t) * 0.07
            sample = max(-0.95, min(0.95, val * pulse * env * 0.82))
            frames.extend(struct.pack("<h", int(sample * 32767)))
        with wave.open(str(audio_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(frames))
        audio_ver_marker.write_text("v2\n", encoding="utf-8")

    # 7. Write .osu + rich .osb storyboard script (24,000 ms, 120 BPM)
    osu_path = dest_dir / "Shapeless - Cosmic Storyboard Demo (Shapeless) [Preview].osu"
    osu_path.write_text(
        "osu file format v14\n\n"
        "[General]\n"
        "AudioFilename: demo_audio.wav\n"
        "AudioLeadIn: 0\n"
        "PreviewTime: 2000\n"
        "WidescreenStoryboard: 1\n\n"
        "[Metadata]\n"
        "Title:Cosmic Storyboard Demo\n"
        "TitleUnicode:Cosmic Storyboard Demo\n"
        "Artist:Shapeless\n"
        "ArtistUnicode:Shapeless\n"
        "Creator:Shapeless\n"
        "Version:Preview\n"
        "BeatmapID:0\n"
        "BeatmapSetID:0\n\n"
        "[Events]\n"
        "0,0,\"bg.png\",0,0\n",
        encoding="utf-8",
    )

    osb_lines = [
        "[Variables]",
        "$orb=\"sb/orb.png\"",
        "$ring=\"sb/ring.png\"",
        "$prism=\"sb/prism.png\"",
        "$beam=\"sb/beam.png\"",
        "[Events]",
        "// Background pulse aura",
        "Sprite,Background,Centre,$orb,320,240",
        " F,0,0,1000,0,0.45",
        " F,0,22500,24000,0.45,0",
        " C,0,0,6000,110,165,255,235,120,255",
        " C,0,6000,12000,235,120,255,80,225,215",
        " C,0,12000,18000,80,225,215,255,185,90",
        " C,0,18000,24000,255,185,90,110,165,255",
        " P,0,0,0,A",
        " L,0,48",
        "  S,4,0,250,4.6,5.4",
        "  S,3,250,500,5.4,4.6",
    ]
    # Rotating geometric rings on beat
    for i, (r, g, b, mult) in enumerate(
        [(130, 195, 255, 1.0), (245, 145, 255, -0.7), (95, 240, 220, 1.4)]
    ):
        osb_lines.extend(
            [
                "Sprite,Foreground,Centre,$ring,320,240",
                f" C,0,0,24000,{r},{g},{b}",
                " P,0,0,0,A",
                f" R,0,0,24000,0,{mult * 6.28318:.4f}",
                f" L,{i * 500},23",
                f"  S,7,0,1000,{0.4 + i * 0.25:.2f},{1.9 + i * 0.35:.2f}",
                "  F,4,0,250,0,0.58",
                "  F,3,250,1000,0.58,0",
            ]
        )
    # Center rotating prism
    osb_lines.extend(
        [
            "Sprite,Foreground,Centre,$prism,320,240",
            " C,0,0,12000,180,220,255,255,205,140",
            " C,0,12000,24000,255,205,140,180,220,255",
            " P,0,0,0,A",
            " R,0,0,24000,0,12.566",
            " F,0,0,800,0,0.85",
            " F,0,22800,24000,0.85,0",
            " L,0,48",
            "  S,7,0,180,1.05,1.42",
            "  S,4,180,500,1.42,1.05",
        ]
    )
    # Sweeping light beams
    for i in range(8):
        angle = -0.9 + i * 0.26
        bx = -40 + i * 102
        osb_lines.extend(
            [
                f"Sprite,Background,Centre,$beam,{bx},240",
                " P,0,0,0,A",
                f" R,0,0,24000,{angle:.3f},{angle + 0.35:.3f}",
                " V,0,0,24000,1.8,3.2",
                f" C,0,0,24000,{120 + (i * 17) % 120},{165 + (i * 11) % 80},255",
                f" L,{i * 250},12",
                "  F,17,0,1000,0.06,0.34",
                "  F,17,1000,2000,0.34,0.06",
            ]
        )
    # 36 drifting stars across widescreen (-107..747)
    for i in range(36):
        sx = -95 + ((i * 73) % 830)
        sy = 490 + (i % 5) * 20
        ey = -25
        sc = 0.08 + (i % 6) * 0.045
        st = (i * 310) % 4000
        osb_lines.extend(
            [
                f"Sprite,Overlay,Centre,$orb,{sx},{sy}",
                " P,0,0,0,A",
                f" S,0,{st},24000,{sc:.3f}",
                f" C,0,{st},24000,{185 + (i * 19) % 70},{205 + (i * 13) % 50},255",
                f" L,{st},6",
                f"  MY,0,0,4000,{sy},{ey}",
                f"  MX,17,0,4000,{sx},{sx + ((i % 7) - 3) * 28}",
                "  F,0,0,800,0,0.72",
                "  F,0,3000,4000,0.72,0",
            ]
        )

    osb_path = dest_dir / "Shapeless - Cosmic Storyboard Demo (Shapeless).osb"
    osb_path.write_text("\n".join(osb_lines) + "\n", encoding="utf-8")
    return dest_dir
