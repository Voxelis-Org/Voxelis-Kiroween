// Where Pumpkin smash puts things in a scene: a Layout, the scene's game data in JSON, or, for a
// scene with none, spots near the filmed path found the way smash-place.js places pumpkins. Pure
// maths with no engine and no page, so the tests run it in Node. Everything is in the viewer's
// frame (+y up), in the scene's own units, as docs/pumpkin-smash.md describes.
//
// A Layout:
//   { "version": 1, "scene": "lantern-room",
//     "radius": 0.33,                                  the pumpkins' radius, optional
//     "start": { "position": [x, y, z], "yaw": 0, "pitch": -20 },   where a game starts, optional
//     "pumpkins": [{ "position": [x, y, z], "normal": [x, y, z] }, ...],   spots on surfaces
//     "bowls": [{ "position": [x, y, z] }, ...],       candy bowl spots, on surfaces
//     "wisp": [x, y, z],                               where Wisp floats in from, optional
//     "bounds": { "min": [x, y, z], "max": [x, y, z] },   where the player may go, optional
//     "blocks": [{ "min": [x, y, z], "max": [x, y, z] }, ...],   boxes the player can't walk into
//     "floor": { "point": [x, y, z], "normal": [x, y, z] },   a plane the player never drops below
//     "rounds": [{ ... }, { ... }, { ... }] }          round settings over game/rounds.json, optional
import { placePumpkin } from './smash-place.js';

export const LAYOUT_VERSION = 1;
export const MAX_SPOTS = 64;
// With no Layout, this many more spots than a round's targets, so hoppers have somewhere to go,
// and this many candy bowls.
export const SPARE_SPOTS = 4;
export const AUTO_BOWLS = 2;
// A hop takes this long, in seconds, and rises this many radii at its top.
export const HOP_SECONDS = 0.45;
export const HOP_HEIGHT = 1.6;

const UP = [0, 1, 0];
const finite = (value) => typeof value === 'number' && Number.isFinite(value);

function point(value) {
    return Array.isArray(value) && value.length === 3 && value.every(finite) ? [...value] : null;
}

function unit(value) {
    const p = point(value);
    const n = p === null ? 0 : Math.hypot(p[0], p[1], p[2]);
    return n > 1e-9 ? p.map((c) => c / n) : null;
}

function readSpots(list, normals) {
    if (!Array.isArray(list)) {
        return [];
    }
    const spots = [];
    for (const item of list.slice(0, MAX_SPOTS)) {
        const position = point(item?.position);
        if (position !== null) {
            spots.push(normals ? { position, normal: unit(item.normal) ?? [...UP] } : { position, normal: [...UP] });
        }
    }
    return spots;
}

function readStart(raw) {
    const position = point(raw?.position);
    if (position === null || !finite(raw.yaw) || !finite(raw.pitch)) {
        return null;
    }
    return { position, yaw: raw.yaw, pitch: Math.max(-89, Math.min(89, raw.pitch)) };
}

// The Layout from its JSON, checked, or null when it has no usable pumpkin spot. A bad field is
// left out, not fatal, so a hand-edited file still plays.
export function readLayout(raw) {
    if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
        return null;
    }
    const pumpkins = readSpots(raw.pumpkins, true);
    if (pumpkins.length === 0) {
        return null;
    }
    const min = point(raw.bounds?.min);
    const max = point(raw.bounds?.max);
    const bounds = min !== null && max !== null && min.every((v, i) => v <= max[i]) ? { min, max } : null;
    return {
        scene: typeof raw.scene === 'string' ? raw.scene : null,
        radius: finite(raw.radius) && raw.radius > 0 ? raw.radius : null,
        start: readStart(raw.start),
        pumpkins,
        bowls: readSpots(raw.bowls, false),
        wisp: point(raw.wisp),
        bounds,
        blocks: readBlocks(raw.blocks),
        floor: readPlane(raw.floor),
        rounds: Array.isArray(raw.rounds) ? raw.rounds : null,
    };
}

// Where a thing of this radius sits on a spot: on the surface, its centre one radius out along the
// spot's normal, so it rests on a floor or a shelf and hangs off a wall.
export function seat(spot, radius) {
    return spot.position.map((value, c) => value + spot.normal[c] * radius);
}

// Spots for a scene with no Layout: count points near the filmed path, spread out and out of the
// walls, as smash-place.js places pumpkins, each facing up. Fewer when the scene has less room.
export function autoSpots({ path, grid, view, radius, count, random = Math.random, keepAway = null }) {
    const spots = [];
    for (let n = 0; n < count; n++) {
        const position = placePumpkin({
            path, grid, view, others: spots.map((spot) => spot.position), radius, keepAway, random,
        });
        if (position === null) {
            break;
        }
        spots.push({ position, normal: [...UP] });
    }
    return spots;
}

// Where a game starts in a scene with no Layout: the sample of the filmed path that sees the most
// open room ahead of it, so the player doesn't start nose to a wall or a door. openAhead(p, f) is
// how far the room is open from p along f; every `every`-th sample is tried. Returns the sample's
// index, or 0 with no path.
export function openestStart(path, openAhead, every = 10) {
    let best = 0;
    let bestDepth = -Infinity;
    const count = path?.positions?.length ?? 0;
    for (let i = 0; i < count; i += Math.max(1, every)) {
        const depth = openAhead(path.positions[i], path.forwards[i]);
        if (depth > bestDepth) {
            bestDepth = depth;
            best = i;
        }
    }
    return best;
}

// A spot for a target to go to: one no other target holds, never the one it's leaving. Returns
// its index, or -1 when every spot is taken.
export function freeSpot(count, taken, random = Math.random, leaving = -1) {
    const free = [];
    for (let i = 0; i < count; i++) {
        if (!taken.has(i) && i !== leaving) {
            free.push(i);
        }
    }
    return free.length === 0 ? -1 : free[Math.min(free.length - 1, Math.floor(random() * free.length))];
}

// Spots for a round's targets, all different, chosen at random. Fewer spots than targets leave the
// last ones out (index -1).
export function dealSpots(targetCount, spotCount, random = Math.random) {
    const taken = new Set();
    const dealt = [];
    for (let n = 0; n < targetCount; n++) {
        const i = freeSpot(spotCount, taken, random);
        if (i >= 0) {
            taken.add(i);
        }
        dealt.push(i);
    }
    return dealt;
}

// Where a hop from a to b is, t seconds in: along the straight line, raised on an arc HOP_HEIGHT
// radii high at its middle. done once it has landed.
export function hopAt(a, b, t, radius, out = [0, 0, 0]) {
    const s = Math.max(0, Math.min(1, t / HOP_SECONDS));
    const lift = 4 * s * (1 - s) * HOP_HEIGHT * radius;
    for (let c = 0; c < 3; c++) {
        out[c] = a[c] + (b[c] - a[c]) * s;
    }
    out[1] += lift;
    return { position: out, done: s >= 1 };
}

// A point kept inside the play bounds, or as it is with none.
export function inBounds(p, bounds) {
    if (bounds === null) {
        return p;
    }
    return p.map((value, c) => Math.max(bounds.min[c], Math.min(bounds.max[c], value)));
}

// A Layout's floor: a plane { point, normal } with its normal mostly up, for a scene whose floor
// the splat leaves thin or tilted, so the player stands on it instead of dropping through.
// null when there's none or it's unusable.
export function readPlane(raw) {
    const p = point(raw?.point);
    const n = point(raw?.normal);
    if (p === null || n === null) {
        return null;
    }
    const length = Math.hypot(n[0], n[1], n[2]);
    if (!(length > 0) || n[1] / length < 0.5) {
        return null;
    }
    return { point: p, normal: n.map((v) => v / length) };
}

// The floor plane's height under (x, z).
export function planeHeight(plane, x, z) {
    const [px, py, pz] = plane.point;
    const [nx, ny, nz] = plane.normal;
    return py - (nx * (x - px) + nz * (z - pz)) / ny;
}

// A Layout's blocks: boxes { min, max } the player can't walk into, like beds and tables, which
// the splat alone may leave open or let the body step up onto. A bad box is left out.
export function readBlocks(raw) {
    if (!Array.isArray(raw)) {
        return [];
    }
    const blocks = [];
    for (const item of raw.slice(0, MAX_SPOTS)) {
        const min = point(item?.min);
        const max = point(item?.max);
        if (min !== null && max !== null && min.every((v, i) => v <= max[i])) {
            blocks.push({ min, max });
        }
    }
    return blocks;
}

// Whether a body of this radius and height, with its feet at feet, overlaps one of the blocks.
export function inBlock(feet, radius, height, blocks) {
    return blocks.some((b) => feet[0] + radius > b.min[0] && feet[0] - radius < b.max[0]
        && feet[2] + radius > b.min[2] && feet[2] - radius < b.max[2]
        && feet[1] + height > b.min[1] && feet[1] < b.max[1]);
}

// Where feet may go when a step takes them from before to after: after, or, when that's in a
// block, the move along x alone or along z alone, so the body slides along the block's side, or
// else before. A body already in a block moves freely, so it can always walk out.
export function keepOutOfBlocks(before, after, radius, height, blocks) {
    if (blocks.length === 0 || !inBlock(after, radius, height, blocks)
        || inBlock(before, radius, height, blocks)) {
        return after;
    }
    const alongX = [after[0], after[1], before[2]];
    if (!inBlock(alongX, radius, height, blocks)) {
        return alongX;
    }
    const alongZ = [before[0], after[1], after[2]];
    if (!inBlock(alongZ, radius, height, blocks)) {
        return alongZ;
    }
    return [before[0], after[1], before[2]];
}
