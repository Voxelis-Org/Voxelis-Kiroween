// The tour: a walk-through of the room from stop to stop, never a replay of the filming. Pure maths
// with no engine and no page, so the tests run it in Node. Everything is in the viewer's frame
// (+y up), as cameras.js's viewerPoses gives it, in the scene's own units.
//
// The stops are the owner's, saved on the job's page, or with none, picked here from the filmed
// cameras:
// 1. viewDepths: how far each camera sees, the median distance to the first solid cube of the
//    walls grid over a fan of rays across its view.
// 2. candidateStops: a camera is a candidate only when it sees at least DEPTH_SHARE of the median
//    camera's distance, stands in the middle 60% of the cameras' heights, looks within
//    LEVEL_DEGREES of level, and isn't in a fast turn: its heading is within FAST_TURN degrees of
//    both neighbouring picks'.
// 3. pickStops: STOP_COUNT equal sectors of heading, the first centred on the candidate that sees
//    furthest, and in each the candidate whose nearest NEAR_SHARE of the view is furthest away,
//    so a wide view of the room beats one with a wall close by or one looking out of a window.
//    An empty sector gives no stop. A stop looks level or a little down (STOP_PITCH), never up
//    at the ceiling.
// 4. loopOrder: the quickest closed walk through the stops, from the one nearest the first camera.
//
// Between stops, a planner finds a way through the walls grid's open cubes (A*), cuts the corners
// wherever the straight line stays open, and smooths what's left. createStopTour walks it at the
// filmed-path tour's pace, a scene length every PACE_SECONDS, easing in and out and turning at most
// TURN_SPEED degrees a second, and holds HOLD_SECONDS at each stop with its name.

import { forwardOf, yawPitchOf } from './cameras.js';
import { turn } from './controls.js';
import { openDepth, solidAt } from './smash-place.js';
import { TURN_SPEED, angleDelta } from './tour.js';

export const STOP_COUNT = 8;
export const HOLD_SECONDS = 3;
export const DEPTH_SHARE = 0.5;
export const HEIGHT_BAND = Object.freeze([0.2, 0.8]);
export const LEVEL_DEGREES = 25;
export const FAST_TURN = 10;
export const NEAR_SHARE = 0.25;
export const STOP_PITCH = Object.freeze([-15, 0]);
// Every order is tried for up to this many stops; past it, nearest neighbour and 2-opt.
export const EXACT_STOPS = 8;
// How long a leg takes to speed up, and to slow down, in seconds, and the shortest leg's walk.
export const RAMP_SECONDS = 1.2;
const MIN_LEG_SECONDS = 0.6;
// The fan of rays for a camera's depth, in shares of its half field of view, across and up.
const FAN_ACROSS = [-0.8, -0.4, 0, 0.4, 0.8];
const FAN_UP = [-0.6, 0, 0.6];
// A* steps up or down cost CLIMB_COST, so a leg stays near eye height, and a cube beside a solid
// one costs WALL_COST more, so a leg keeps off the walls. Past MAX_EXPANSIONS cubes it gives up.
const CLIMB_COST = 3;
const WALL_COST = 2;
const MAX_EXPANSIONS = 800000;
// A leg's points are at most this share of a cube apart.
const SAMPLE_SHARE = 0.25;
// After a drag, the look stays where it was put for LOOK_HOLD, then eases back with LOOK_RETURN.
const LOOK_HOLD = 1.5;
const LOOK_RETURN = 0.8;
const MAX_PITCH = 89;

const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const mix = (a, b, s) => [a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s, a[2] + (b[2] - a[2]) * s];
const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

// The value at a share of the way through the sorted values, between neighbours.
export function quantile(values, share) {
    const sorted = [...values].sort((a, b) => a - b);
    if (sorted.length === 0) {
        return Number.NaN;
    }
    const x = clamp(share, 0, 1) * (sorted.length - 1);
    const i = Math.floor(x);
    const j = Math.min(i + 1, sorted.length - 1);
    return sorted[i] + (sorted[j] - sorted[i]) * (x - i);
}

// ---- the stops ----

// How far each pose { centre, forward } sees: the median (or the share's quantile), over a fan of
// rays across its view, of the distance to the first solid cube, up to reach. fov is
// { horizontal, vertical } in degrees.
export function viewDepths(grid, poses, fov, reach, share = 0.5) {
    return poses.map((pose) => {
        const { yaw, pitch } = yawPitchOf(pose.forward);
        const depths = [];
        for (const up of FAN_UP) {
            for (const across of FAN_ACROSS) {
                const direction = forwardOf(yaw + (across * fov.horizontal) / 2,
                    clamp(pitch + (up * fov.vertical) / 2, -MAX_PITCH, MAX_PITCH));
                depths.push(openDepth(grid, pose.centre, direction, reach));
            }
        }
        return quantile(depths, share);
    });
}

// The middle 60% of the poses' heights, [low, high].
export function heightBand(poses) {
    const heights = poses.map((pose) => pose.centre[1]);
    return [quantile(heights, HEIGHT_BAND[0]), quantile(heights, HEIGHT_BAND[1])];
}

// The indices of the poses that may be a stop: all four rules at the top of this file.
export function candidateStops(poses, depths) {
    if (poses.length === 0) {
        return [];
    }
    const deep = DEPTH_SHARE * quantile(depths, 0.5);
    const [low, high] = heightBand(poses);
    const angles = poses.map((pose) => yawPitchOf(pose.forward));
    const turnTo = (i, j) => (j < 0 || j >= poses.length ? 0 : Math.abs(angleDelta(angles[i].yaw, angles[j].yaw)));
    const found = [];
    poses.forEach((pose, i) => {
        const height = pose.centre[1];
        if (depths[i] >= deep && height >= low && height <= high && Math.abs(angles[i].pitch) <= LEVEL_DEGREES
            && turnTo(i, i - 1) <= FAST_TURN && turnTo(i, i + 1) <= FAST_TURN) {
            found.push(i);
        }
    });
    return found;
}

// Which sector of heading a yaw is in, of count equal sectors, the first centred on origin's.
export function headingSector(yaw, origin, count) {
    const width = 360 / count;
    const turned = (((angleDelta(origin, yaw) + width / 2) % 360) + 360) % 360;
    return Math.min(count - 1, Math.floor(turned / width));
}

// At most count of the candidates, spread by heading: count sectors, the first centred on the
// candidate with the highest score, and in each the candidate with the highest score.
export function pickStops(poses, candidates, scores, count = STOP_COUNT) {
    if (candidates.length === 0 || !(count >= 1)) {
        return [];
    }
    const yaw = (i) => yawPitchOf(poses[i].forward).yaw;
    const best = candidates.reduce((top, i) => (scores[i] > scores[top] ? i : top), candidates[0]);
    const chosen = new Array(count).fill(-1);
    for (const i of candidates) {
        const sector = headingSector(yaw(i), yaw(best), count);
        if (chosen[sector] === -1 || scores[i] > scores[chosen[sector]]) {
            chosen[sector] = i;
        }
    }
    return chosen.filter((i) => i !== -1);
}

// How long the walk from view a to view b ({ position, yaw, pitch }) takes at speed, in seconds,
// turning at most TURN_SPEED degrees a second, before easing in and out.
export function legSeconds(a, b, speed) {
    return Math.max(dist(a.position, b.position) / speed, Math.abs(angleDelta(a.yaw, b.yaw)) / TURN_SPEED,
        Math.abs(b.pitch - a.pitch) / TURN_SPEED);
}

// The order to visit views [{ position, yaw, pitch }] as one loop, starting at views[first]: the
// quickest closed walk by legSeconds. Returns every index once, first first.
export function loopOrder(views, { first = 0, speed = 1 } = {}) {
    const n = views.length;
    if (n === 0) {
        return [];
    }
    const cost = views.map((a) => views.map((b) => legSeconds(a, b, speed)));
    const rest = [...Array(n).keys()].filter((i) => i !== first);
    const loopCost = (order) => order.reduce((sum, i, k) => sum + cost[i][order[(k + 1) % n]], 0);
    if (n <= EXACT_STOPS) {
        let best = [first, ...rest];
        let bestCost = loopCost(best);
        permute(rest, (order) => {
            const total = loopCost([first, ...order]);
            if (total < bestCost - 1e-9) {
                bestCost = total;
                best = [first, ...order];
            }
        });
        return best;
    }
    const order = [first];
    const left = new Set(rest);
    while (left.size > 0) {
        const at = order[order.length - 1];
        let next = -1;
        for (const i of left) {
            if (next === -1 || cost[at][i] < cost[at][next]) {
                next = i;
            }
        }
        order.push(next);
        left.delete(next);
    }
    // 2-opt: turn a stretch round wherever that shortens the loop, keeping the first stop first.
    for (let better = true, rounds = 0; better && rounds < 50; rounds++) {
        better = false;
        for (let i = 1; i < n - 1; i++) {
            for (let j = i + 1; j < n; j++) {
                const a = order[i - 1];
                const b = order[i];
                const c = order[j];
                const d = order[(j + 1) % n];
                if (cost[a][c] + cost[b][d] < cost[a][b] + cost[c][d] - 1e-9) {
                    order.splice(i, j - i + 1, ...order.slice(i, j + 1).reverse());
                    better = true;
                }
            }
        }
    }
    return order;
}

// Calls visit(order) for every order of items (Heap's algorithm).
function permute(items, visit) {
    const a = [...items];
    const c = new Array(a.length).fill(0);
    visit(a);
    for (let i = 1; i < a.length;) {
        if (c[i] < i) {
            const k = i % 2 === 0 ? 0 : c[i];
            [a[k], a[i]] = [a[i], a[k]];
            visit(a);
            c[i] += 1;
            i = 1;
        } else {
            c[i] = 0;
            i += 1;
        }
    }
}

// The stops a scene's cameras give, in loop order from the one nearest the first camera:
// [{ name, view }], named View 1, View 2 and on. cameras are viewerPoses' poses, fov is
// { horizontal, vertical } in degrees, reach how far a camera's depth is looked for.
export function autoStops({ grid, poses, fov, reach, speed, count = STOP_COUNT }) {
    const depths = viewDepths(grid, poses, fov, reach);
    const near = viewDepths(grid, poses, fov, reach, NEAR_SHARE);
    const picked = pickStops(poses, candidateStops(poses, depths), near, count);
    if (picked.length === 0) {
        return [];
    }
    const views = picked.map((i) => {
        const { yaw, pitch } = yawPitchOf(poses[i].forward);
        return { position: [...poses[i].centre], yaw, pitch: clamp(pitch, STOP_PITCH[0], STOP_PITCH[1]) };
    });
    const first = views.reduce((best, view, k) => (dist(view.position, poses[0].centre)
        < dist(views[best].position, poses[0].centre) ? k : best), 0);
    return loopOrder(views, { first, speed }).map((k, n) => ({ name: `View ${n + 1}`, view: views[k] }));
}

// ---- the way between stops ----

// Whether the straight line from a to b passes no solid cube of the grid: a walk through every
// cube it passes (Amanatides and Woo's). Outside the grid is open, as for solidAt.
export function segmentOpen(grid, a, b) {
    if (grid === null) {
        return true;
    }
    const { lo, cell, dims, mask } = grid;
    const [nx, ny, nz] = dims;
    const start = [0, 1, 2].map((c) => (a[c] - lo[c]) / cell);
    const end = [0, 1, 2].map((c) => (b[c] - lo[c]) / cell);
    const at = start.map(Math.floor);
    const delta = [0, 1, 2].map((c) => end[c] - start[c]);
    const step = delta.map(Math.sign);
    const tDelta = delta.map((d) => (d !== 0 ? Math.abs(1 / d) : Infinity));
    const tMax = [0, 1, 2].map((c) => (delta[c] > 0 ? (at[c] + 1 - start[c]) / delta[c]
        : delta[c] < 0 ? (at[c] - start[c]) / delta[c] : Infinity));
    const solid = () => at[0] >= 0 && at[1] >= 0 && at[2] >= 0 && at[0] < nx && at[1] < ny && at[2] < nz
        && mask[(at[2] * ny + at[1]) * nx + at[0]] === 1;
    if (solid()) {
        return false;
    }
    while (Math.min(tMax[0], tMax[1], tMax[2]) <= 1) {
        const c = tMax[0] <= tMax[1] && tMax[0] <= tMax[2] ? 0 : tMax[1] <= tMax[2] ? 1 : 2;
        at[c] += step[c];
        tMax[c] += tDelta[c];
        if (solid()) {
            return false;
        }
    }
    return true;
}

// Whether every point is in an open cube and every line between neighbours stays open.
export function pathOpen(grid, points) {
    return points.every((p, k) => !solidAt(grid, p) && (k === 0 || segmentOpen(grid, points[k - 1], p)));
}

// Points along a polyline, at most spacing apart, keeping its corners.
function resample(points, spacing) {
    const out = [[...points[0]]];
    for (let k = 1; k < points.length; k++) {
        const pieces = Math.max(1, Math.ceil(dist(points[k - 1], points[k]) / spacing));
        for (let s = 1; s <= pieces; s++) {
            out.push(mix(points[k - 1], points[k], s / pieces));
        }
    }
    return out;
}

// A centripetal Catmull-Rom curve through the points, sampled at most spacing apart.
function smoothCurve(points, spacing) {
    if (points.length < 3) {
        return resample(points, spacing);
    }
    const last = points.length - 1;
    const ext = [mix(points[0], points[1], -1), ...points, mix(points[last], points[last - 1], -1)];
    const knot = (a, b) => Math.max(Math.sqrt(dist(a, b)), 1e-6);
    const lerpAt = (a, b, ta, tb, t) => mix(a, b, (t - ta) / (tb - ta));
    const out = [[...points[0]]];
    for (let k = 1; k < ext.length - 2; k++) {
        const [p0, p1, p2, p3] = [ext[k - 1], ext[k], ext[k + 1], ext[k + 2]];
        const t1 = knot(p0, p1);
        const t2 = t1 + knot(p1, p2);
        const t3 = t2 + knot(p2, p3);
        const pieces = Math.max(1, Math.ceil((1.5 * dist(p1, p2)) / spacing));
        for (let s = 1; s <= pieces; s++) {
            const t = t1 + ((t2 - t1) * s) / pieces;
            const a1 = lerpAt(p0, p1, 0, t1, t);
            const a2 = lerpAt(p1, p2, t1, t2, t);
            const a3 = lerpAt(p2, p3, t2, t3, t);
            const b1 = lerpAt(a1, a2, 0, t2, t);
            const b2 = lerpAt(a2, a3, t1, t3, t);
            out.push(s === pieces ? [...p2] : lerpAt(b1, b2, t1, t2, t));
        }
    }
    return out;
}

// A binary heap of cube indices by priority.
function createHeap() {
    const nodes = [];
    const keys = [];
    return {
        get size() {
            return nodes.length;
        },
        clear() {
            nodes.length = 0;
            keys.length = 0;
        },
        push(node, key) {
            let i = nodes.length;
            nodes.push(node);
            keys.push(key);
            while (i > 0) {
                const up = (i - 1) >> 1;
                if (keys[up] <= key) {
                    break;
                }
                nodes[i] = nodes[up];
                keys[i] = keys[up];
                i = up;
            }
            nodes[i] = node;
            keys[i] = key;
        },
        pop() {
            const top = nodes[0];
            const node = nodes.pop();
            const key = keys.pop();
            if (nodes.length > 0) {
                let i = 0;
                for (;;) {
                    let child = 2 * i + 1;
                    if (child >= nodes.length) {
                        break;
                    }
                    if (child + 1 < nodes.length && keys[child + 1] < keys[child]) {
                        child += 1;
                    }
                    if (keys[child] >= key) {
                        break;
                    }
                    nodes[i] = nodes[child];
                    keys[i] = keys[child];
                    i = child;
                }
                nodes[i] = node;
                keys[i] = key;
            }
            return top;
        },
    };
}

// Finds the tour's legs through the walls grid, keeping its work space between legs.
// plan(from, to) gives { points, open }: from `from` to `to`, at most a quarter of a cube apart,
// every one in an open cube. open is false when no way through the open cubes joins them, like a
// stop saved from outside the room; then points is [from, to], which the tour cuts to rather than
// walks through a wall. Without a grid, every leg is the straight line.
export function createPlanner(grid) {
    if (grid === null) {
        return { plan: (from, to) => ({ points: [[...from], [...to]], open: true }) };
    }
    const { lo, cell, dims, mask } = grid;
    const [nx, ny, nz] = dims;
    const plane = nx * ny;
    const size = plane * nz;
    const cost = new Float32Array(size);
    const parent = new Int32Array(size);
    const seen = new Uint32Array(size);
    const closed = new Uint32Array(size);
    const heap = createHeap();
    let stamp = 0;
    const cubeOf = (p) => {
        const i = [0, 1, 2].map((c) => Math.floor((p[c] - lo[c]) / cell));
        return i.some((v, c) => v < 0 || v >= dims[c]) ? -1 : (i[2] * ny + i[1]) * nx + i[0];
    };
    const middle = (k) => [lo[0] + ((k % nx) + 0.5) * cell, lo[1] + ((Math.floor(k / nx) % ny) + 0.5) * cell,
        lo[2] + (Math.floor(k / plane) + 0.5) * cell];
    const solid = (x, y, z) => x >= 0 && y >= 0 && z >= 0 && x < nx && y < ny && z < nz && mask[(z * ny + y) * nx + x] === 1;
    const steps = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]];

    function search(start, goal) {
        stamp += 1;
        heap.clear();
        const gx = goal % nx;
        const gy = Math.floor(goal / nx) % ny;
        const gz = Math.floor(goal / plane);
        const guess = (x, y, z) => Math.abs(x - gx) + Math.abs(z - gz) + CLIMB_COST * Math.abs(y - gy);
        cost[start] = 0;
        seen[start] = stamp;
        parent[start] = -1;
        heap.push(start, 0);
        let expanded = 0;
        while (heap.size > 0) {
            const k = heap.pop();
            if (closed[k] === stamp) {
                continue;
            }
            closed[k] = stamp;
            if (k === goal) {
                return true;
            }
            if (++expanded > MAX_EXPANSIONS) {
                return false;
            }
            const x = k % nx;
            const y = Math.floor(k / nx) % ny;
            const z = Math.floor(k / plane);
            for (const [dx, dy, dz] of steps) {
                const [x2, y2, z2] = [x + dx, y + dy, z + dz];
                if (x2 < 0 || y2 < 0 || z2 < 0 || x2 >= nx || y2 >= ny || z2 >= nz) {
                    continue;
                }
                const j = (z2 * ny + y2) * nx + x2;
                if (mask[j] === 1 || closed[j] === stamp) {
                    continue;
                }
                const nearWall = steps.some(([ex, ey, ez]) => solid(x2 + ex, y2 + ey, z2 + ez));
                const next = cost[k] + (dy !== 0 ? CLIMB_COST : 1) + (nearWall ? WALL_COST : 0);
                if (seen[j] !== stamp || next < cost[j]) {
                    cost[j] = next;
                    seen[j] = stamp;
                    parent[j] = k;
                    heap.push(j, next + guess(x2, y2, z2));
                }
            }
        }
        return false;
    }

    return {
        plan(from, to) {
            const a = cubeOf(from);
            const b = cubeOf(to);
            if (a < 0 || b < 0 || mask[a] === 1 || mask[b] === 1 || !search(a, b)) {
                return { points: [[...from], [...to]], open: false };
            }
            const cubes = [];
            for (let k = b; k !== -1; k = parent[k]) {
                cubes.push(k);
            }
            cubes.reverse();
            // The exact ends take their cubes' middles' places: each lies in that cube.
            const raw = [[...from], ...cubes.slice(1, -1).map(middle), [...to]];
            const pulled = [raw[0]];
            for (let i = 0; i < raw.length - 1;) {
                let j = raw.length - 1;
                while (j > i + 1 && !segmentOpen(grid, raw[i], raw[j])) {
                    j -= 1;
                }
                pulled.push(raw[j]);
                i = j;
            }
            const spacing = cell * SAMPLE_SHARE;
            for (const points of [smoothCurve(pulled, spacing), resample(pulled, spacing)]) {
                if (pathOpen(grid, points)) {
                    return { points, open: true };
                }
            }
            return { points: resample(raw, spacing), open: true };
        },
    };
}

// ---- the walk ----

// The share of a leg covered at a share u of its time: speeding up with smoothstep over the
// first `ramp` share of it, steady, then slowing down over the last, so the steady part goes at
// the leg's length over (1 - ramp) of its time and nothing goes faster.
export function legProgress(u, ramp) {
    const x = clamp(u, 0, 1);
    const a = clamp(ramp, 1e-6, 0.5);
    const rise = (s) => s * s * s - (s * s * s * s) / 2;
    let covered;
    if (x < a) {
        covered = a * rise(x / a);
    } else if (x <= 1 - a) {
        covered = a / 2 + (x - a);
    } else {
        covered = 1 - a - a * rise((1 - x) / a);
    }
    return covered / (1 - a);
}

// A leg from view `from` to stop `to` along a planned way: its points by distance along it,
// and its time, long enough that it never walks faster than speed or turns faster than
// TURN_SPEED. A way that isn't open is a cut, with no time, and so is a leg with nothing to do.
function makeLeg(way, from, to, speed) {
    const along = [0];
    for (let k = 1; k < way.points.length; k++) {
        along.push(along[k - 1] + dist(way.points[k - 1], way.points[k]));
    }
    const length = along[along.length - 1];
    const needed = Math.max(length / speed, Math.abs(angleDelta(from.yaw, to.yaw)) / TURN_SPEED,
        Math.abs(to.pitch - from.pitch) / TURN_SPEED);
    const seconds = way.open && needed > 1e-6 ? Math.max(needed, MIN_LEG_SECONDS) + RAMP_SECONDS : 0;
    return { points: way.points, along, length, from: { yaw: from.yaw, pitch: from.pitch }, to, seconds,
        ramp: seconds > 0 ? Math.min(0.5, RAMP_SECONDS / seconds) : 0.5, t: 0 };
}

// Where a leg is at a share s of its length: { position, yaw, pitch }.
function legPose(leg, s) {
    const d = s * leg.length;
    let k = 1;
    while (k < leg.along.length - 1 && leg.along[k] < d) {
        k += 1;
    }
    const span = leg.along[k] - leg.along[k - 1];
    const position = span > 0 ? mix(leg.points[k - 1], leg.points[k], (d - leg.along[k - 1]) / span) : [...leg.points[k]];
    return {
        position,
        yaw: leg.from.yaw + angleDelta(leg.from.yaw, leg.to.yaw) * s,
        pitch: leg.from.pitch + (leg.to.pitch - leg.from.pitch) * s,
    };
}

// Walks stops [{ name, view: { position, yaw, pitch } }] as a loop: it glides from wherever the
// view is to the first stop, holds `hold` seconds at each, walks on to the next, and ends back at
// the first. stops may be a function, called on the first play, for stops that need the walls
// grid. options:
//   plan(from, to)  a leg's way, { points, open }, as createPlanner's plan gives it; straight
//                   by default
//   speed           the walking pace, in scene units a second
//   hold            seconds at each stop, HOLD_SECONDS by default
// The viewer calls step(dt, view) every frame while it plays, which writes the camera's view and
// gives true once, when the tour has ended. state says which stop it's at or walking to.
export function createStopTour(stopsOrMake, { plan = (from, to) => ({ points: [[...from], [...to]], open: true }),
    speed = 1, hold = HOLD_SECONDS } = {}) {
    let stops = typeof stopsOrMake === 'function' ? null : stopsOrMake;
    let playing = false;
    let paused = false;
    let holding = false;
    let target = 0;
    let homeward = false;
    let held = 0;
    let leg = null;
    let pending = null;
    let changes = 0;
    const pose = { position: [0, 0, 0], yaw: 0, pitch: 0 };
    const look = { yaw: 0, pitch: 0, idle: Infinity };

    const list = () => {
        stops ??= stopsOrMake() ?? [];
        return stops;
    };
    const legTo = (index) => {
        if (pending !== null && pending.index === index) {
            return pending.leg;
        }
        const to = stops[index].view;
        return makeLeg(plan(pose.position, to.position), pose, to, speed);
    };
    const walkTo = (index, last) => {
        leg = legTo(index);
        pending = null;
        target = index;
        homeward = last;
        holding = false;
        changes += 1;
    };
    const arrive = () => {
        const { view } = stops[target];
        pose.position = [...view.position];
        pose.yaw = view.yaw;
        pose.pitch = view.pitch;
        changes += 1;
        if (homeward) {
            playing = false;
            return true;
        }
        holding = true;
        held = 0;
        // The next leg is planned now, while the camera is still.
        const next = (target + 1) % stops.length;
        pending = { index: next, leg: legTo(next) };
        return false;
    };
    const advance = (dt) => {
        if (holding) {
            held += dt;
            if (held >= hold) {
                walkTo((target + 1) % stops.length, target === stops.length - 1);
            }
            return false;
        }
        leg.t += dt;
        if (leg.t >= leg.seconds) {
            return arrive();
        }
        Object.assign(pose, legPose(leg, legProgress(leg.t / leg.seconds, leg.ramp)));
        return false;
    };

    return {
        get playing() {
            return playing;
        },
        get paused() {
            return paused;
        },
        // { index, count, name, holding, paused, changes } while it plays, else null. changes
        // counts every arrival and every new leg, so a page redraws its bar only when it moves.
        get state() {
            if (!playing) {
                return null;
            }
            return { index: target, count: stops.length, name: stops[target].name, holding, paused, changes };
        },
        // Starts from the view: glides to the first stop. False when there are no stops.
        play(view) {
            if (list().length === 0) {
                return false;
            }
            pose.position = [...view.position];
            pose.yaw = view.yaw;
            pose.pitch = view.pitch;
            look.yaw = 0;
            look.pitch = 0;
            look.idle = Infinity;
            playing = true;
            paused = false;
            pending = null;
            walkTo(0, false);
            return true;
        },
        pause() {
            paused = true;
            changes += 1;
        },
        resume() {
            paused = false;
            changes += 1;
        },
        stop() {
            playing = false;
            paused = false;
        },
        // On to the stop after the one it's at or walking to, from where the camera is. Walking
        // home to the first stop, it ends the tour.
        next() {
            if (!playing) {
                return;
            }
            if (!holding && homeward) {
                playing = false;
                return;
            }
            walkTo((target + 1) % stops.length, target === stops.length - 1);
        },
        // Back to the stop before the one it's at, or to the one it was walking from.
        previous() {
            if (!playing) {
                return;
            }
            walkTo((target - 1 + stops.length) % stops.length, false);
        },
        // A drag while it plays, in pixels, the same way controls.js's turn() reads one.
        look(dx, dy, screenHeight, fov) {
            const offset = { yaw: look.yaw, pitch: look.pitch, fov };
            turn(offset, dx, dy, screenHeight);
            look.yaw = offset.yaw;
            look.pitch = offset.pitch;
            look.idle = 0;
        },
        step(dt, view) {
            if (!playing) {
                return false;
            }
            const ended = paused ? false : advance(dt);
            look.idle += dt;
            if (look.idle > LOOK_HOLD) {
                const keep = Math.exp(-dt / LOOK_RETURN);
                look.yaw *= keep;
                look.pitch *= keep;
            }
            view.position = [...pose.position];
            view.yaw = pose.yaw + look.yaw;
            view.pitch = clamp(pose.pitch + look.pitch, -MAX_PITCH, MAX_PITCH);
            return ended;
        },
    };
}
