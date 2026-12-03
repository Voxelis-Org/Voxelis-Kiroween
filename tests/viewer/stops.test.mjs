// The tour's stops (stops.js): the four rules of the automatic stops one at a time, picking by
// heading, the loop order, the way between stops through the walls grid, and the player's hold,
// pace, turning, pause, next, previous and end. Run by tests/test_viewer.py with Node's own test
// runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { forwardOf } from '../../app/viewer/cameras.js';
import {
    DEPTH_SHARE, FAST_TURN, HOLD_SECONDS, LEVEL_DEGREES, STOP_COUNT, STOP_PITCH, autoStops, candidateStops, createPlanner,
    createStopTour, headingSector, heightBand, legProgress, loopOrder, pathOpen, pickStops, segmentOpen, viewDepths,
} from '../../app/viewer/stops.js';
import { TURN_SPEED } from '../../app/viewer/tour.js';

function seeded(seed) {
    let s = seed >>> 0;
    return () => {
        s = (s * 1664525 + 1013904223) >>> 0;
        return s / 4294967296;
    };
}

const pose = (x, y, z, yaw, pitch = 0) => ({ centre: [x, y, z], forward: forwardOf(yaw, pitch) });
// A slow pan: ten poses about height 1, a little apart, turning 4 degrees a pick, all seeing 5.
// Pose 5 is at 1.05, in the middle of the heights.
const calm = () => Array.from({ length: 10 }, (_, i) => pose(i * 0.1, 1 + ((i * 7) % 10) * 0.01, 0, i * 4));
const DEPTHS = new Array(10).fill(5);

test('each rule of the filter on its own keeps a camera out', () => {
    const poses = calm();
    const everyone = candidateStops(poses, DEPTHS);
    assert.ok(everyone.includes(5));
    // Sees less than half the median distance.
    const depths = [...DEPTHS];
    depths[5] = 5 * DEPTH_SHARE - 0.01;
    assert.ok(!candidateStops(poses, depths).includes(5));
    depths[5] = 5 * DEPTH_SHARE;
    assert.ok(candidateStops(poses, depths).includes(5));
    // Outside the middle 60% of heights.
    const high = calm();
    high[5] = pose(0.5, 3, 0, 20);
    const [low, top] = heightBand(high);
    assert.ok(3 > top && low >= 1);
    assert.ok(!candidateStops(high, DEPTHS).includes(5));
    // Looking more than 25 degrees down, or up.
    for (const pitch of [-(LEVEL_DEGREES + 1), LEVEL_DEGREES + 1]) {
        const tilted = calm();
        tilted[5] = pose(0.5, 1.05, 0, 20, pitch);
        assert.ok(!candidateStops(tilted, DEPTHS).includes(5), `pitch ${pitch}`);
    }
    const level = calm();
    level[5] = pose(0.5, 1.05, 0, 20, -LEVEL_DEGREES + 0.5);
    assert.ok(candidateStops(level, DEPTHS).includes(5));
    // In the middle of a fast turn: both its neighbours lose it too.
    const turning = calm();
    turning[5] = pose(0.5, 1.05, 0, 20 + FAST_TURN + 6);
    const kept = candidateStops(turning, DEPTHS);
    for (const i of [4, 5, 6]) {
        assert.ok(!kept.includes(i), `pose ${i}`);
    }
});

test('the stops are spread by heading, the one that sees furthest in each sector', () => {
    assert.equal(headingSector(10, 10, 8), 0);
    assert.equal(headingSector(10 + 44, 10, 8), 1);
    assert.equal(headingSector(10 - 44, 10, 8), 7);
    // Sixteen cameras round a circle, every 22.5 degrees, one seeing furthest.
    const poses = Array.from({ length: 16 }, (_, i) => pose(Math.cos(i), 1, Math.sin(i), i * 22.5));
    const depths = poses.map((_, i) => 3 + (i % 2) * 0.5 + (i === 4 ? 2 : 0));
    const stops = pickStops(poses, poses.map((_, i) => i), depths);
    assert.equal(stops.length, STOP_COUNT);
    assert.equal(stops[0], 4);
    const sectors = stops.map((i) => headingSector(i * 22.5, 4 * 22.5, 8));
    assert.deepEqual([...sectors].sort((a, b) => a - b), [0, 1, 2, 3, 4, 5, 6, 7]);
    // Cameras that all look one way give one stop: the other sectors are empty.
    const one = pickStops(calm(), [0, 1, 2], DEPTHS);
    assert.equal(one.length, 1);
    assert.deepEqual(pickStops(calm(), [], DEPTHS), []);
});

test('the loop goes round a square, not across it, from the first stop', () => {
    const views = [[0, 0], [4, 4], [4, 0], [0, 4]].map(([x, z]) => ({ position: [x, 1, z], yaw: 0, pitch: 0 }));
    const order = loopOrder(views, { first: 0 });
    assert.equal(order[0], 0);
    const edges = order.map((i, k) => [i, order[(k + 1) % order.length]]);
    for (const [a, b] of edges) {
        const d = Math.hypot(views[a].position[0] - views[b].position[0], views[a].position[2] - views[b].position[2]);
        assert.equal(d, 4, `${a} to ${b}`);
    }
    assert.deepEqual(loopOrder([], {}), []);
    assert.deepEqual(loopOrder(views.slice(0, 1), {}), [0]);
});

test('property: every automatic stop keeps all four rules, and there are at most 8', () => {
    const random = seeded(3);
    for (let run = 0; run < 60; run++) {
        const n = 5 + Math.floor(random() * 60);
        let yaw = random() * 360;
        const poses = [];
        for (let i = 0; i < n; i++) {
            yaw += (random() - 0.5) * 2 * (random() < 0.2 ? 40 : 8);
            poses.push(pose(random() * 4, random() * 2, random() * 4, yaw, (random() - 0.5) * 80));
        }
        const depths = poses.map(() => 0.2 + random() * 5);
        const candidates = candidateStops(poses, depths);
        const stops = pickStops(poses, candidates, depths);
        assert.ok(stops.length <= STOP_COUNT);
        assert.equal(new Set(stops).size, stops.length);
        const median = [...depths].sort((a, b) => a - b);
        const mid = median.length % 2 ? median[(median.length - 1) / 2] : (median[median.length / 2 - 1] + median[median.length / 2]) / 2;
        const [low, high] = heightBand(poses);
        for (const i of stops) {
            assert.ok(candidates.includes(i));
            assert.ok(depths[i] >= DEPTH_SHARE * mid - 1e-9, `run ${run}: depth`);
            assert.ok(poses[i].centre[1] >= low && poses[i].centre[1] <= high, `run ${run}: height`);
            const pitch = (Math.asin(poses[i].forward[1]) * 180) / Math.PI;
            assert.ok(Math.abs(pitch) <= LEVEL_DEGREES + 1e-9, `run ${run}: level`);
        }
    }
});

test('property: the loop visits every stop exactly once, starting at the first', () => {
    const random = seeded(9);
    for (let run = 0; run < 80; run++) {
        const n = 1 + Math.floor(random() * 14);
        const views = Array.from({ length: n }, () => ({ position: [random() * 10, random(), random() * 10], yaw: random() * 360 - 180, pitch: 0 }));
        const first = Math.floor(random() * n);
        const order = loopOrder(views, { first, speed: 0.5 + random() });
        assert.equal(order.length, n);
        assert.equal(order[0], first);
        assert.deepEqual([...order].sort((a, b) => a - b), [...Array(n).keys()]);
    }
});

// A small walls grid: dims cubes of size 1 from the origin, solid where solid(x, y, z) says.
function makeGrid(dims, solid) {
    const [nx, ny, nz] = dims;
    const mask = new Uint8Array(nx * ny * nz);
    for (let z = 0; z < nz; z++) for (let y = 0; y < ny; y++) for (let x = 0; x < nx; x++) {
        mask[(z * ny + y) * nx + x] = solid(x, y, z) ? 1 : 0;
    }
    return { lo: [0, 0, 0], cell: 1, dims, mask };
}

test('a leg goes round a wall, never through it, and straight with no grid', () => {
    // A wall across the middle of a room, with a gap at one end.
    const grid = makeGrid([12, 3, 12], (x, y, z) => z === 6 && x < 9);
    assert.equal(segmentOpen(grid, [2.5, 1.5, 2.5], [2.5, 1.5, 9.5]), false);
    assert.equal(segmentOpen(grid, [10.5, 1.5, 2.5], [10.5, 1.5, 9.5]), true);
    const way = createPlanner(grid).plan([2.5, 1.5, 2.5], [2.5, 1.5, 9.5]);
    assert.equal(way.open, true);
    assert.ok(pathOpen(grid, way.points));
    assert.deepEqual(way.points[0], [2.5, 1.5, 2.5]);
    assert.deepEqual(way.points.at(-1), [2.5, 1.5, 9.5]);
    assert.ok(Math.max(...way.points.map((p) => p[0])) > 9, 'it goes through the gap');
    for (let k = 1; k < way.points.length; k++) {
        assert.ok(Math.hypot(...[0, 1, 2].map((c) => way.points[k][c] - way.points[k - 1][c])) <= 0.25 * 1.6);
    }
    // A stop sealed in, or inside a wall, is a cut, not a walk through it.
    const sealed = makeGrid([8, 3, 8], (x, y, z) => z === 4);
    assert.equal(createPlanner(sealed).plan([2.5, 1.5, 1.5], [2.5, 1.5, 6.5]).open, false);
    assert.equal(createPlanner(sealed).plan([2.5, 1.5, 1.5], [2.5, 1.5, 4.5]).open, false);
    assert.deepEqual(createPlanner(null).plan([0, 0, 0], [1, 2, 3]), { points: [[0, 0, 0], [1, 2, 3]], open: true });
});

test('property: every point of a planned leg is in an open cube, and so is every line between them', () => {
    const random = seeded(21);
    let joined = 0;
    for (let run = 0; run < 120; run++) {
        const dims = [4 + Math.floor(random() * 9), 2 + Math.floor(random() * 4), 4 + Math.floor(random() * 9)];
        const share = random() * 0.35;
        const grid = makeGrid(dims, () => random() < share);
        const openPoint = () => {
            for (let k = 0; k < 50; k++) {
                const p = dims.map((d) => random() * d);
                const i = p.map(Math.floor);
                if (grid.mask[(i[2] * dims[1] + i[1]) * dims[0] + i[0]] === 0) return p;
            }
            return null;
        };
        const a = openPoint();
        const b = openPoint();
        if (a === null || b === null) continue;
        const way = createPlanner(grid).plan(a, b);
        if (!way.open) continue;
        joined += 1;
        assert.ok(pathOpen(grid, way.points), `run ${run}`);
        assert.deepEqual(way.points[0], a);
        assert.deepEqual(way.points.at(-1), b);
    }
    assert.ok(joined > 60, `${joined} legs joined`);
});

test('a leg speeds up and slows down smoothly and never beats its steady pace', () => {
    for (const ramp of [0.05, 0.2, 0.5]) {
        let last = 0;
        let fastest = 0;
        for (let k = 1; k <= 1000; k++) {
            const now = legProgress(k / 1000, ramp);
            assert.ok(now >= last - 1e-12);
            fastest = Math.max(fastest, (now - last) * 1000);
            last = now;
        }
        assert.ok(Math.abs(last - 1) < 1e-9);
        assert.ok(fastest <= 1 / (1 - ramp) + 1e-6, `ramp ${ramp}`);
    }
});

// Three stops in a row, 4 apart, the middle one turned 90 degrees.
const STOPS = [
    { name: 'Door', view: { position: [0, 1, 0], yaw: 0, pitch: 0 } },
    { name: 'Bed', view: { position: [4, 1, 0], yaw: 90, pitch: -10 } },
    { name: 'Window', view: { position: [8, 1, 0], yaw: 0, pitch: 0 } },
];

function run(tour, view, seconds, dt = 1 / 60) {
    const frames = [];
    let ended = false;
    for (let t = 0; t < seconds && !ended; t += dt) {
        const before = { position: [...view.position], yaw: view.yaw, pitch: view.pitch };
        ended = tour.step(dt, view);
        frames.push({ before, after: { position: [...view.position], yaw: view.yaw, pitch: view.pitch }, ended, state: tour.state });
    }
    return frames;
}

test('it holds 3 s at each stop with its name, walks at the pace, turns slowly and ends at the first', () => {
    assert.equal(HOLD_SECONDS, 3);
    const speed = 0.5;
    const tour = createStopTour(STOPS, { speed });
    const view = { position: [0, 1, 0], yaw: 0, pitch: 0 };
    assert.equal(tour.play(view), true);
    const frames = run(tour, view, 600);
    const last = frames.at(-1);
    assert.equal(last.ended, true);
    assert.equal(frames.filter((f) => f.ended).length, 1);
    assert.equal(tour.playing, false);
    assert.deepEqual(view.position, STOPS[0].view.position);
    let fastest = 0;
    let fastestTurn = 0;
    for (const { before, after } of frames) {
        fastest = Math.max(fastest, Math.hypot(...[0, 1, 2].map((c) => after.position[c] - before.position[c])) * 60);
        fastestTurn = Math.max(fastestTurn, Math.abs(((((after.yaw - before.yaw) % 360) + 540) % 360) - 180) * 60);
    }
    assert.ok(fastest <= speed * 1.001, `fastest ${fastest}`);
    assert.ok(fastestTurn <= TURN_SPEED * 1.001, `fastest turn ${fastestTurn}`);
    // Each stop is held, still and named, for 3 s.
    for (const [index, stop] of STOPS.entries()) {
        const held = frames.filter((f) => f.state?.holding && f.state.index === index);
        assert.equal(held[0].state.name, stop.name);
        assert.ok(Math.abs(held.length / 60 - HOLD_SECONDS) < 0.05, `${stop.name}: ${held.length / 60} s`);
        assert.ok(held.every((f) => f.after.position.every((v, c) => v === stop.view.position[c])));
    }
});

test('pause holds the view, next and previous change the stop, and stop ends it', () => {
    const tour = createStopTour(STOPS, { speed: 1 });
    const view = { position: [0, 1, 0], yaw: 0, pitch: 0 };
    tour.play(view);
    run(tour, view, 1);
    assert.equal(tour.state.holding, true);
    assert.equal(tour.state.name, 'Door');
    tour.next();
    assert.equal(tour.state.index, 1);
    assert.equal(tour.state.holding, false);
    run(tour, view, 1);
    tour.pause();
    const still = { position: [...view.position], yaw: view.yaw };
    run(tour, view, 2);
    assert.deepEqual(view.position, still.position);
    assert.equal(view.yaw, still.yaw);
    assert.equal(tour.state.paused, true);
    tour.resume();
    run(tour, view, 0.5);
    assert.notDeepEqual(view.position, still.position);
    tour.previous();
    assert.equal(tour.state.index, 0);
    run(tour, view, 3);
    assert.equal(tour.state.index, 0);
    assert.equal(tour.state.holding, true);
    assert.deepEqual(view.position, STOPS[0].view.position);
    tour.stop();
    assert.equal(tour.playing, false);
    assert.equal(tour.state, null);
    assert.equal(tour.step(1, view), false);
});

test('stops made on the first play, none means no tour, and a drag looks around then eases back', () => {
    let made = 0;
    const tour = createStopTour(() => {
        made += 1;
        return STOPS;
    }, { hold: 10 });
    assert.equal(made, 0);
    const view = { position: [0, 1, 0], yaw: 0, pitch: 0 };
    tour.play(view);
    tour.play(view);
    assert.equal(made, 1);
    run(tour, view, 0.5);
    tour.look(200, 0, 800, 60);
    tour.step(1 / 60, view);
    assert.ok(Math.abs(view.yaw) > 1);
    run(tour, view, 4.5);
    assert.ok(Math.abs(view.yaw) < 1);
    assert.equal(createStopTour([]).play(view), false);
    assert.equal(createStopTour(() => null).play(view), false);
});

test('a view with a wall close by loses its sector to a wide one, and stops never look up', () => {
    // A closed room 18 across: one camera looks down its length, one faces the wall close up.
    const grid = makeGrid([20, 8, 20], (x, y, z) => x === 0 || x === 19 || y === 0 || y === 7 || z === 0 || z === 19);
    const wide = pose(10.5, 3.5, 17.5, 0);
    const blocked = pose(10.5, 3.5, 2.5, 5);
    const fov = { horizontal: 90, vertical: 60 };
    const median = viewDepths(grid, [wide, blocked], fov, 40);
    const near = viewDepths(grid, [wide, blocked], fov, 40, 0.25);
    assert.ok(near[0] > 3 * near[1], `near ${near}`);
    for (const k of [0, 1]) {
        assert.ok(near[k] <= median[k] + 1e-9);
    }
    assert.deepEqual(pickStops([wide, blocked], [0, 1], near, 8), [0]);
    const up = Array.from({ length: 6 }, (_, i) => pose(10 + i * 0.1, 3, 10, i * 2, 20));
    const stops = autoStops({ grid, poses: up, fov, reach: 30, speed: 1 });
    assert.ok(stops.length > 0);
    for (const stop of stops) {
        assert.ok(stop.view.pitch >= STOP_PITCH[0] && stop.view.pitch <= STOP_PITCH[1]);
    }
});

test('automatic stops from a scene: at most 8, named in order, and with no candidates none', () => {
    const poses = Array.from({ length: 40 }, (_, i) => pose(Math.cos(i / 6) * 3, 1 + (i % 3) * 0.01, Math.sin(i / 6) * 3, i * 9));
    const stops = autoStops({ grid: null, poses, fov: { horizontal: 90, vertical: 60 }, reach: 10, speed: 1 });
    assert.ok(stops.length > 0 && stops.length <= STOP_COUNT);
    assert.deepEqual(stops.map((s) => s.name), stops.map((_, n) => `View ${n + 1}`));
    const down = poses.map((p) => ({ ...p, forward: forwardOf(0, -60) }));
    assert.deepEqual(autoStops({ grid: null, poses: down, fov: { horizontal: 90, vertical: 60 }, reach: 10, speed: 1 }), []);
});
