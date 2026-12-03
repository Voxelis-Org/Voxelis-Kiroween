"""Refuse an oversized source or a cleanup that removes too much of the scene.

`check_limits` runs once the filters are done and before either output is written, in this
order, so a given splat and settings always give the same message:

1. The removal cap. The Gaussians that the cleanup filters remove (broken, faint below
   min_opacity, isolated and, when enabled, cropped) may together be at most
   max_removed_fraction of the trained splat. The two filters on top, the unseen (frustum)
   filter and the hard PLY floor at ply_min_opacity, don't count toward it: the PLY floor
   alone can remove about half of an MCMC splat by design, and a refused cleanup would publish the raw trained splat instead.
2. min_kept_splats. Fewer Gaussians left in the clean PLY than that fails.
3. warn_kept_fraction. Keeping less than that share of the source gives a report warning.

Each failure is an ExpectedFailure, so the job still ends with the trained splat in out/.
"""

from __future__ import annotations

from splatpipe.clean.filters import Kept
from splatpipe.clean.settings import CleanSettings
from splatpipe.errors import ExpectedFailure

# The settings in [clean] that make the capped filters drop fewer Gaussians.
_LOOSER_FILTERS = ("lower min_opacity, faint_min_per_cube or faint_min_paint_share, lower "
                   "faint_cube_divisions for bigger cubes, raise isolation_ratio, or turn "
                   "crop_enabled off")


def check_source_count(count: int, s: CleanSettings) -> None:
    """Check the source count before allocating the PLY vertex array."""
    if count > s.max_source_splats:
        raise ExpectedFailure(
            f"The trained splat holds {count} Gaussians, more than the {s.max_source_splats} "
            "that max_source_splats in [clean] lets the clean step take, so that they fit in "
            "the job machine's memory. On a machine with more memory, raise max_source_splats "
            "in [clean], then run the clean step again.")


def capped_removals(kept: Kept) -> int:
    """The removals that count toward max_removed_fraction: broken, faint, isolated and crop."""
    return kept.dropped_broken + kept.dropped_faint + kept.dropped_isolated + kept.dropped_crop


def check_limits(source: int, kept: Kept, s: CleanSettings) -> str | None:
    """Refuse a cleanup over the removal cap or under min_kept_splats; give a warning text when
    the kept share is below warn_kept_fraction, else None."""
    left = len(kept.rows)
    capped = capped_removals(kept)
    removed_share = capped / source if source else 0.0
    if removed_share > s.max_removed_fraction:
        raise ExpectedFailure(
            f"The clean step would remove {capped} of the trained splat's {source} Gaussians "
            f"({removed_share:.1%}), more than the {s.max_removed_fraction:.1%} that "
            f"max_removed_fraction in [clean] allows. {drops(kept)} The unseen filter and the "
            "PLY opacity floor don't count toward this cap. To keep more, "
            f"{_LOOSER_FILTERS} in [clean], or raise max_removed_fraction, then run the clean "
            "step again.")
    if left < s.min_kept_splats:
        raise ExpectedFailure(
            f"Only {left} of the trained splat's {source} Gaussians would be left in the clean "
            f"splat, fewer than the {s.min_kept_splats} that min_kept_splats in [clean] asks "
            f"for. {drops(kept)} To keep more, {_LOOSER_FILTERS}, lower min_seen_frames or "
            "ply_min_opacity in [clean], or lower min_kept_splats, then run the clean step "
            "again. The clean report holds every filter's count.")
    kept_share = left / source if source else 1.0
    if kept_share < s.warn_kept_fraction:
        return (f"The clean step kept {left} of the trained splat's {source} Gaussians "
                f"({kept_share:.1%}), less than warn_kept_fraction's "
                f"{s.warn_kept_fraction:.1%}. {drops(kept)} Check that the clean splat still "
                "shows the whole place.")
    return None


def drops(kept: Kept) -> str:
    """Each filter's drops, as one sentence for the messages."""
    return (f"The broken filter dropped {kept.dropped_broken}, the faint filter "
            f"{kept.dropped_faint}, the isolated filter {kept.dropped_isolated}, the crop "
            f"{kept.dropped_crop}, the unseen filter {kept.dropped_unseen} and the PLY opacity "
            f"floor {kept.dropped_ply_opacity}.")
