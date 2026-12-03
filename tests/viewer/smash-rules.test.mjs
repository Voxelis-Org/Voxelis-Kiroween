// Pumpkin smash as a template: its rounds, scoring, combo, candy and bowls, the stars and the
// local best (smash-rules.js), where things go from a Layout or with none (smash-layout.js), Wisp's
// lines (smash-story.js), and the game's data files.
// Run by tests/test_viewer.py with Node's own test runner, so no npm package is needed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { buildTourPath } from '../../app/viewer/tour.js';
import { buildOpenGrid, isOpen, openDepth } from '../../app/viewer/smash-place.js';
import {
    DEFAULT_RULES, MAX_TARGETS, controlsLine, createGame, endLine, levelRules, readBest, readRules, roundLine,
    roundTargets, saveBest, starsFor,
} from '../../app/viewer/smash-rules.js';
import {
    HOP_HEIGHT, HOP_SECONDS, autoSpots, dealSpots, freeSpot, hopAt, inBlock, inBounds, keepOutOfBlocks,
    openestStart, planeHeight, readBlocks, readLayout, readPlane, seat,
} from '../../app/viewer/smash-layout.js';
import {
    CAPTION_LINGER_MS, CAPTION_SPEAKER, DEFAULT_LINES, INTRO, levelLines, lineSeconds, readLines, starText,
} from '../../app/viewer/smash-story.js';

const VIEWER = new URL('../../app/viewer/', import.meta.url);
const json = (name) => JSON.parse(readFileSync(new URL(name, VIEWER), 'utf8'));
const RULES = readRules(json('game/rounds.json'));

function seeded(seed) {
    let s = seed >>> 0;
    return () => {
        s = (s * 1664525 + 1013904223) >>> 0;
        return s / 4294967296;
    };
}

// Runs the clock on in small steps, at least one, until a state, collecting the events.
function runUntil(game, state, events = [], limit = 400) {
    let i = 0;
    do {
        events.push(...game.step(0.25));
        i += 1;
    } while (i < limit && game.state !== state);
    assert.equal(game.state, state);
    return events;
}

// From a cleared level to the next one: its rules page, Start, then its countdown.
function nextLevel(game, events = []) {
    runUntil(game, 'rules', events);
    assert.equal(game.next(), true);
    return runUntil(game, 'playing', events);
}

const smashAll = (game) => {
    for (const target of game.targets) {
        while (target.alive && game.hit(target.id) !== null) {
            // A lantern takes two.
        }
    }
};

// ---- the levels ----

// No respawns, so a level can be cleared, for the tests that walk through a whole game.
const CLEARABLE = readRules({ ...DEFAULT_RULES, rounds: DEFAULT_RULES.rounds.map((r) => ({ ...r, respawn_seconds: 0 })) });

test('the file and the defaults agree, and a game is three levels', () => {
    assert.deepEqual(RULES, readRules(DEFAULT_RULES));
    assert.equal(RULES.rounds.length, 3);
    assert.equal(RULES.combo_window, 1.5);
    assert.equal(RULES.golden_bonus_seconds, 5);
    assert.equal(RULES.golden_multiplier, 2);
    assert.equal(RULES.lantern_hits, 2);
    assert.deepEqual(RULES.points, { pumpkin: 1, lantern: 3, caught: 1 });
});

test('level 1 is the chase the first game had, and each level adds to it', () => {
    const [one, two, three] = RULES.rounds;
    // Level 1: pumpkins that come after you and come back once smashed, no hops, plenty of candy.
    assert.equal(one.chase, true);
    assert.ok(one.respawn_seconds > 0);
    assert.equal(one.hop_seconds, 0);
    assert.equal(one.lanterns + one.golden, 0);
    // Level 2 adds hoppers and less candy.
    assert.ok(two.chase && two.hop_seconds > 0 && two.lanterns === 0 && two.golden === 0);
    assert.ok(two.candy < one.candy);
    // Level 3 adds lanterns that take two hits and a golden pumpkin.
    assert.ok(three.chase && three.hop_seconds > 0 && three.lanterns > 0 && three.golden === 1);
    const lanterns = roundTargets(RULES, 2).filter((t) => t.kind === 'lantern');
    assert.equal(lanterns.length, three.lanterns);
    assert.ok(lanterns.every((t) => t.hitsLeft === 2));
    for (const round of RULES.rounds) {
        assert.ok(round.pumpkins + round.lanterns + round.golden <= MAX_TARGETS);
    }
});

test('a game counts down 3, 2, 1, and every later level waits on its rules page for Start', () => {
    const game = createGame(CLEARABLE, seeded(1));
    assert.equal(game.state, 'ready');
    assert.equal(game.next(), false);
    game.start();
    const events = runUntil(game, 'playing');
    assert.deepEqual(events.filter((e) => e.type === 'count').map((e) => e.n), [3, 2, 1]);
    assert.deepEqual(events.at(-1), { type: 'go', round: 0 });
    assert.equal(game.chasing, true);
    const lines = [];
    for (let round = 0; round < 3; round++) {
        assert.equal(game.round, round);
        assert.equal(game.timeLeft, CLEARABLE.rounds[round].seconds);
        smashAll(game);
        if (round < 2) {
            const after = runUntil(game, 'rules');
            assert.deepEqual(after[0], { type: 'round-end', round, cleared: true });
            lines.push(...after.filter((e) => e.type === 'rules').map((e) => e.line));
            // However long the page stays up, nothing happens until Start.
            for (let k = 0; k < 50; k++) {
                assert.deepEqual(game.step(10), []);
            }
            assert.equal(game.state, 'rules');
            assert.equal(game.next(), true);
            const counted = runUntil(game, 'playing');
            assert.deepEqual(counted.filter((e) => e.type === 'count').map((e) => e.n), [3, 2, 1]);
        } else {
            assert.deepEqual(runUntil(game, 'over')[0], { type: 'round-end', round, cleared: true });
        }
    }
    assert.deepEqual(lines, ['round_2', 'round_3']);
    assert.equal(game.chasing, false);
    assert.deepEqual(game.step(1), []);
});

test('a smashed pumpkin comes back somewhere else after respawn_seconds, all level long', () => {
    const game = createGame(RULES, seeded(2));
    game.start();
    runUntil(game, 'playing');
    const first = game.targets[0];
    game.hit(first.id);
    assert.equal(game.targets.filter((t) => t.alive).length, RULES.rounds[0].pumpkins - 1);
    const spawned = [];
    for (let i = 0; i < 10 && spawned.length === 0; i++) {
        spawned.push(...game.step(0.2).filter((e) => e.type === 'spawn'));
    }
    assert.equal(spawned.length, 1);
    assert.equal(spawned[0].target.kind, 'pumpkin');
    assert.notEqual(spawned[0].target.id, first.id);
    assert.equal(game.targets.filter((t) => t.alive).length, RULES.rounds[0].pumpkins);
    // So the level runs its whole clock, however fast you are.
    for (let k = 0; k < 20; k++) {
        smashAll(game);
        game.step(RULES.rounds[0].respawn_seconds + 0.01);
        assert.equal(game.state, 'playing');
    }
    const end = runUntil(game, 'rules');
    assert.equal(end.find((e) => e.type === 'round-end').round, 0);
    assert.ok(game.results[0].smashed >= 20);
});

test('a pumpkin that catches you costs a point and comes back, and the score never goes below 0', () => {
    const game = createGame(RULES, seeded(3));
    game.start();
    runUntil(game, 'playing');
    const [a, b, c] = game.targets;
    assert.equal(game.caught(a.id), 0);                 // nothing to lose yet
    assert.equal(game.score, 0);
    game.hit(b.id);
    game.step(0.1);
    game.hit(c.id);
    assert.equal(game.score, 3);                        // 1, then 2 with the combo
    const d = game.targets.find((t) => t.alive);
    assert.equal(game.caught(d.id), 1);
    assert.equal(game.score, 2);
    assert.equal(game.combo, 0);                        // a catch ends the combo
    assert.equal(game.multiplierAt(), 1);
    assert.equal(game.caught(d.id), null);              // already gone
    assert.equal(game.results[0].caught, 2);
    assert.equal(game.results[0].points, 2);
    const back = [];
    for (let i = 0; i < 10; i++) {
        back.push(...game.step(0.2).filter((e) => e.type === 'spawn'));
    }
    assert.equal(back.length, 4);                       // a, b, c and d all came back
});

test('level 2 pumpkins hop, and level 1 pumpkins never do', () => {
    const game = createGame(CLEARABLE, seeded(4));
    game.start();
    runUntil(game, 'playing');
    const roundOne = [];
    for (let i = 0; i < 40; i++) {
        roundOne.push(...game.step(0.25));
    }
    assert.ok(!roundOne.some((e) => e.type === 'hop'));
    smashAll(game);
    nextLevel(game);
    const roundTwo = [];
    for (let i = 0; i < 40; i++) {
        roundTwo.push(...game.step(0.25));
    }
    const hops = roundTwo.filter((e) => e.type === 'hop');
    assert.ok(hops.length >= RULES.rounds[1].pumpkins, `${hops.length} hops`);
    const ids = new Set(game.targets.map((t) => t.id));
    assert.ok(hops.every((e) => ids.has(e.id)));
});

// ---- scoring and the combo ----

test('smashes within 1.5 s build a combo that multiplies the points, up to its cap', () => {
    const game = createGame(RULES, seeded(5));
    game.start();
    runUntil(game, 'playing');
    const [a, b, c, d] = game.targets;
    assert.deepEqual(game.hit(a.id), { result: 'smash', points: 1, multiplier: 1, bonusSeconds: 0 });
    game.step(1.4);
    assert.equal(game.hit(b.id).multiplier, 2);
    game.step(1.4);
    assert.equal(game.hit(c.id).points, 3);
    assert.equal(game.score, 6);
    game.step(1.6);                                     // too slow: the combo starts again
    assert.equal(game.hit(d.id).multiplier, 1);
    assert.equal(game.hit(d.id), null);                 // already smashed
    assert.equal(game.score, 7);
    const capped = createGame({ ...RULES, combo_max: 2 }, seeded(5));
    capped.start();
    runUntil(capped, 'playing');
    const m = capped.targets.map((t) => capped.hit(t.id).multiplier);
    assert.deepEqual(m.slice(0, 4), [1, 2, 2, 2]);
});

test('a lantern pumpkin cracks on the first hit and smashes on the second for its points', () => {
    const game = createGame(CLEARABLE, seeded(6));
    game.start();
    runUntil(game, 'playing');
    smashAll(game);
    nextLevel(game);
    smashAll(game);
    nextLevel(game);
    assert.equal(game.round, 2);
    const lantern = game.targets.find((t) => t.kind === 'lantern');
    const before = game.score;
    assert.deepEqual(game.hit(lantern.id), { result: 'crack', points: 0, multiplier: 1, bonusSeconds: 0 });
    assert.equal(game.score, before);
    const smash = game.hit(lantern.id);
    assert.equal(smash.result, 'smash');
    assert.equal(smash.points, RULES.points.lantern * smash.multiplier);
});

test('the golden pumpkin comes once in level 3, gives 5 s and double points, and leaves if missed', () => {
    const toLevel3 = (game) => {
        game.start();
        runUntil(game, 'playing');
        smashAll(game);
        nextLevel(game);
        smashAll(game);
        return nextLevel(game);
    };
    const game = createGame(CLEARABLE, seeded(7));
    assert.ok(!toLevel3(game).some((e) => e.type === 'golden'));
    let golden = null;
    for (let i = 0; i < 400 && golden === null; i++) {
        golden = game.step(0.1).find((e) => e.type === 'golden')?.target ?? null;
    }
    assert.ok(golden !== null && golden.kind === 'golden');
    assert.equal(game.caught(golden.id), null);        // gold never catches you
    const time = game.timeLeft;
    const hit = game.hit(golden.id);
    assert.equal(hit.bonusSeconds, 5);
    assert.equal(hit.points, RULES.points.pumpkin * RULES.golden_multiplier * hit.multiplier);
    assert.equal(game.timeLeft, time + 5);
    assert.equal(game.results[2].golden, true);
    assert.equal(game.results[2].smashed, 0);           // gold is a bonus, not one of the room's
    const other = createGame(CLEARABLE, seeded(7));
    toLevel3(other);
    const seen = [];
    for (let i = 0; i < 600; i++) {
        seen.push(...other.step(0.1));
    }
    assert.equal(seen.filter((e) => e.type === 'golden').length, 1);
    assert.equal(seen.filter((e) => e.type === 'golden-gone').length, 1);
});

// ---- candy and bowls ----

test('candy corn runs out, and a bowl refills it once until it fills again', () => {
    const game = createGame(RULES, seeded(8));
    assert.equal(game.throwCandy(), false);             // not before a level
    game.start();
    runUntil(game, 'playing');
    const candy = RULES.rounds[0].candy;
    assert.equal(game.candy, candy);
    for (let i = 0; i < candy; i++) {
        assert.equal(game.throwCandy(), true);
    }
    assert.equal(game.throwCandy(), false);
    assert.equal(game.grabBowl(0), RULES.rounds[0].bowl_refill);
    assert.equal(game.bowlFull(0), false);
    assert.equal(game.grabBowl(0), 0);                  // empty for a while
    assert.equal(game.grabBowl(1), RULES.rounds[0].bowl_refill);
    game.step(RULES.bowl_cooldown + 0.1);
    assert.equal(game.bowlFull(0), true);
    assert.equal(game.candy, 2 * RULES.rounds[0].bowl_refill);
});

test('property: the score is what the hits gave less the catches, never below 0, and candy never below 0', () => {
    for (let run = 0; run < 25; run++) {
        const random = seeded(100 + run);
        const game = createGame(RULES, random);
        game.start();
        let total = 0;
        for (let i = 0; i < 3000 && game.state !== 'over'; i++) {
            const roll = random();
            const alive = game.targets.filter((t) => t.alive);
            if (roll < 0.3) {
                game.throwCandy();
            } else if (roll < 0.35) {
                game.grabBowl(Math.floor(random() * 3));
            } else if (roll < 0.55 && alive.length > 0) {
                total += game.hit(alive[Math.floor(random() * alive.length)].id)?.points ?? 0;
            } else if (roll < 0.62 && alive.length > 0) {
                const lost = game.caught(alive[Math.floor(random() * alive.length)].id);
                total -= lost ?? 0;
            }
            game.step(random() * 0.3);
            assert.ok(game.candy >= 0 && game.score >= 0);
            assert.equal(game.score, total);
        }
        assert.equal(game.results.reduce((sum, r) => sum + r.points, 0), game.score);
    }
});

// ---- stars, lines and the best ----

test('stars come from the whole game score, each with its end line', () => {
    assert.equal(starsFor(RULES.three_stars_score, RULES), 3);
    assert.equal(starsFor(RULES.three_stars_score - 1, RULES), 2);
    assert.equal(starsFor(RULES.two_stars_score, RULES), 2);
    assert.equal(starsFor(RULES.two_stars_score - 1, RULES), 1);
    assert.equal(starsFor(1, RULES), 1);
    assert.equal(starsFor(0, RULES), 0);
    assert.equal(starText(0), '☆☆☆');
    assert.ok(RULES.three_stars_score > RULES.two_stars_score);
    assert.deepEqual([3, 2, 1].map(endLine), ['end_great', 'end_good', 'end_try']);
    assert.deepEqual([0, 1, 2].map(roundLine), [null, 'round_2', 'round_3']);
    assert.equal(starText(2), '★★☆');
});

test('the local best is kept per scene and survives a storage that throws', () => {
    const store = new Map();
    const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
    assert.equal(readBest(storage, 'lantern-room'), 0);
    assert.deepEqual(saveBest(storage, 'lantern-room', 12), { best: 12, isNew: true });
    assert.deepEqual(saveBest(storage, 'lantern-room', 9), { best: 12, isNew: false });
    assert.equal(readBest(storage, 'other'), 0);
    const broken = { getItem() { throw new Error('no'); }, setItem() { throw new Error('no'); } };
    assert.equal(readBest(broken, 'x'), 0);
    assert.deepEqual(saveBest(broken, 'x', 5), { best: 5, isNew: true });
    assert.equal(readBest(undefined, 'x'), 0);
});

test('bad level settings fall back to the defaults, and a layout can change a level', () => {
    const rules = readRules({ combo_window: 'soon', rounds: [{ seconds: -5, pumpkins: 99, chase: 'yes' }, {}, {}] });
    assert.equal(rules.combo_window, DEFAULT_RULES.combo_window);
    assert.equal(rules.rounds[0].seconds, 5);
    assert.ok(rules.rounds[0].pumpkins <= MAX_TARGETS);
    assert.equal(rules.rounds[0].chase, true);
    assert.deepEqual(readRules(null), RULES);
    const own = readRules(DEFAULT_RULES, [{ pumpkins: 3, chase: false }, null, { lanterns: 1 }]);
    assert.equal(own.rounds[0].pumpkins, 3);
    assert.equal(own.rounds[0].chase, false);
    assert.equal(own.rounds[1].pumpkins, RULES.rounds[1].pumpkins);
    assert.equal(own.rounds[2].lanterns, 1);
    assert.ok(readRules({ two_stars_score: 40, three_stars_score: 10 }).three_stars_score > 40);
});

// ---- where things go ----

test("the Lantern Room's layout reads whole: pumpkin spots on surfaces, bowls, Wisp and bounds", () => {
    const layout = readLayout(json('game/lantern-room.json'));
    assert.equal(layout.scene, 'lantern-room');
    const most = Math.max(...RULES.rounds.map((r) => r.pumpkins + r.lanterns + r.golden));
    assert.ok(layout.pumpkins.length >= most + 2, 'room for hoppers to go');
    assert.ok(layout.pumpkins.every((s) => Math.abs(Math.hypot(...s.normal) - 1) < 1e-9));
    assert.equal(layout.bowls.length, 2);
    assert.ok(layout.wisp !== null && layout.bounds !== null && layout.start !== null);
    for (const spot of [...layout.pumpkins, ...layout.bowls]) {
        assert.deepEqual(inBounds(spot.position, layout.bounds), spot.position);
    }
    // Spots are far enough apart for two pumpkins side by side.
    const r = layout.radius;
    for (let i = 0; i < layout.pumpkins.length; i++) {
        for (let j = i + 1; j < layout.pumpkins.length; j++) {
            const a = seat(layout.pumpkins[i], r);
            const b = seat(layout.pumpkins[j], r);
            assert.ok(Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) > 2 * r, `${i} ${j}`);
        }
    }
});

test("a player outside the walls' grid is never stuck, and a throw still meets the walls", () => {
    // A slab of splats, and a player well away from it. Shrunk to the splats, the grid leaves the
    // player outside it, which counts as open, so nothing there can hold the player in place.
    const centres = [];
    for (let x = 0; x <= 1; x += 0.05) {
        for (let z = 0; z <= 1; z += 0.05) {
            centres.push(x, 0, z);
        }
    }
    const identity = { rows: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], offset: [0, 0, 0] };
    const box = { lo: [-5, -5, -5], hi: [5, 5, 5] };
    const player = [0.5, 1.5, 4];
    const shrunk = buildOpenGrid(new Float32Array(centres), identity, box, { minClump: 1 });
    assert.equal(isOpen(shrunk, player, 0.1), true);
    assert.ok(openDepth(shrunk, player, [0, -0.6, -0.8], 10) > 2);
    const grid = buildOpenGrid(new Float32Array(centres), identity, box, { minClump: 1, include: [player, [1.5, 2.5, 5]] });
    assert.equal(isOpen(grid, player, 0.1), true);
    const down = openDepth(grid, player, [0, -0.6, -0.8], 10);
    assert.ok(down > 2, `the ray goes ${down} before it meets the slab`);
});

test("the IMG_0653 room's layout reads whole: still pumpkins on its surfaces, bowls, Wisp, bounds and blocks", () => {
    const raw = json('game/img0653-room.json');
    const layout = readLayout(raw);
    assert.equal(layout.scene, 'img0653-room');
    const rules = readRules(DEFAULT_RULES, layout.rounds);
    const most = Math.max(...rules.rounds.map((r) => r.pumpkins + r.lanterns + r.golden));
    assert.ok(layout.pumpkins.length >= most + 4, 'room for hoppers to go');
    assert.ok(layout.pumpkins.every((s) => Math.abs(Math.hypot(...s.normal) - 1) < 1e-3));
    assert.equal(layout.bowls.length, 2);
    assert.ok(layout.wisp !== null && layout.bounds !== null && layout.start !== null);
    assert.equal(layout.blocks.length, raw.blocks.length);
    assert.ok(layout.blocks.length >= 3, 'both beds and the table at least');
    for (const spot of [...layout.pumpkins, ...layout.bowls]) {
        assert.deepEqual(inBounds(spot.position, layout.bounds), spot.position);
    }
    // The player starts, and can reach the bowls, outside every block.
    const body = { radius: 0.48, height: 3.67 };
    const feet = [layout.start.position[0], layout.start.position[1] - 3.42, layout.start.position[2]];
    assert.equal(inBlock(feet, body.radius, body.height, layout.blocks), false);
    for (const bowl of layout.bowls) {
        assert.equal(inBlock(bowl.position, 0.1, 0.1, layout.blocks), false);
    }
    // Spots are far enough apart for two pumpkins side by side.
    const r = layout.radius;
    for (let i = 0; i < layout.pumpkins.length; i++) {
        for (let j = i + 1; j < layout.pumpkins.length; j++) {
            const a = seat(layout.pumpkins[i], r);
            const b = seat(layout.pumpkins[j], r);
            assert.ok(Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) > 2 * r, `${i} ${j}`);
        }
    }
    // Still pumpkins, then hoppers, then lanterns and gold, and nobody comes after you.
    const [one, two, three] = rules.rounds;
    assert.ok(!one.chase && one.hop_seconds === 0 && one.lanterns + one.golden === 0);
    assert.ok(!two.chase && two.hop_seconds > 0);
    assert.ok(!three.chase && three.lanterns > 0 && three.golden === 1);
    assert.equal(one.name, 'Still pumpkins');
});

test('the blocks keep a body out of the beds: it stops at one, slides along it, and walks out of one it starts in', () => {
    const blocks = readBlocks([{ min: [0, 0, 0], max: [2, 1, 4] }, { min: [1], max: [0, 0, 0] }, 'bed']);
    assert.equal(blocks.length, 1);
    const radius = 0.25;
    const height = 1.7;
    // Walking straight at the bed's side stops at it.
    assert.deepEqual(keepOutOfBlocks([-0.5, 0, 2], [-0.1, 0, 2], radius, height, blocks), [-0.5, 0, 2]);
    // Walking at it slantwise slides along its side.
    assert.deepEqual(keepOutOfBlocks([-0.5, 0, 2], [-0.1, 0, 2.3], radius, height, blocks), [-0.5, 0, 2.3]);
    // Above the bed, or beside it, nothing stops the body.
    assert.deepEqual(keepOutOfBlocks([1, 1.2, 2], [1.1, 1.2, 2], radius, height, blocks), [1.1, 1.2, 2]);
    assert.deepEqual(keepOutOfBlocks([-1, 0, 2], [-0.8, 0, 2], radius, height, blocks), [-0.8, 0, 2]);
    // A body that starts inside walks out, never stuck.
    assert.deepEqual(keepOutOfBlocks([1, 0, 2], [1.2, 0, 2], radius, height, blocks), [1.2, 0, 2]);
    assert.deepEqual(keepOutOfBlocks([1, 0, 2], [1, 0, 2.1], radius, height, []), [1, 0, 2.1]);
});

test("a layout's floor plane gives the floor's height anywhere, and one that isn't a floor is none", () => {
    const flat = readPlane({ point: [0, 1, 0], normal: [0, 2, 0] });
    assert.deepEqual(flat.normal, [0, 1, 0]);
    assert.equal(planeHeight(flat, 3, -4), 1);
    // A floor that rises along +x by 0.1 a unit.
    const slope = readPlane({ point: [0, 0, 0], normal: [-0.1, 1, 0] });
    assert.ok(Math.abs(planeHeight(slope, 2, 5) - 0.2) < 1e-12);
    for (const bad of [null, {}, { point: [0, 0, 0] }, { point: [0, 0, 0], normal: [1, 0, 0] }, { point: [0, 0], normal: [0, 1, 0] }]) {
        assert.equal(readPlane(bad), null);
    }
    const room = readLayout(json('game/img0653-room.json'));
    assert.ok(room.floor !== null && room.floor.normal[1] > 0.9);
    // The room's start stands on its floor, at the eye height above it.
    const under = planeHeight(room.floor, room.start.position[0], room.start.position[2]);
    assert.ok(room.start.position[1] - under > 3 && room.start.position[1] - under < 4);
});

test('property: a walk from outside never ends inside a block', () => {
    const random = seeded(31);
    const blocks = [{ min: [0, 0, 0], max: [2, 1, 4] }, { min: [3, 0, -2], max: [4, 2, 0] }];
    for (let run = 0; run < 60; run++) {
        let feet = [-1 - random(), 0, random() * 4];
        for (let k = 0; k < 200; k++) {
            const step = [(random() - 0.5) * 0.3, 0, (random() - 0.5) * 0.3];
            feet = keepOutOfBlocks(feet, [feet[0] + step[0], 0, feet[2] + step[2]], 0.2, 1.7, blocks);
            assert.equal(inBlock(feet, 0.2, 1.7, blocks), false, `run ${run} step ${k}`);
        }
    }
});

test("each level's rules page says what that level does, for this scene's settings", () => {
    const lantern = readRules(DEFAULT_RULES);
    const room = readRules(DEFAULT_RULES, json('game/img0653-room.json').rounds);
    assert.match(levelRules(lantern, 0)[0], /come after you/);
    assert.match(levelRules(room, 0)[0], /sit still/);
    assert.match(levelRules(room, 1)[0], /hop/);
    const three = levelRules(room, 2).join(' ');
    assert.match(three, /lanterns need 2 hits/);
    assert.match(three, /golden pumpkin gives \+5 s/);
    for (const rules of [lantern, room]) {
        for (let i = 0; i < 3; i++) {
            const page = levelRules(rules, i).join(' ');
            assert.match(page, new RegExp(`You have ${rules.rounds[i].candy} candy corn`));
            assert.match(page, new RegExp(`${Math.round(rules.rounds[i].seconds)} seconds on the clock`));
        }
    }
    assert.match(levelRules(room, 0, true).join(' '), /Tap a candy bowl/);
    assert.match(controlsLine(false), /crosshair/);
    assert.match(controlsLine(true), /Tap to throw/);
    // Wisp's lines on each page: the chase line only when level 1 chases.
    assert.deepEqual(levelLines(lantern.rounds[0], 0), ['intro_1', 'intro_2', 'intro_3', 'intro_5', 'intro_6']);
    assert.deepEqual(levelLines(room.rounds[0], 0), ['intro_1', 'intro_3', 'intro_5', 'intro_6']);
    assert.deepEqual(levelLines(room.rounds[1], 1), ['round_2', 'intro_6']);
    assert.deepEqual(levelLines(room.rounds[2], 2), ['round_3', 'intro_4', 'intro_6']);
    for (const i of [0, 1, 2]) {
        assert.ok(levelLines(room.rounds[i], i).every((id) => id in DEFAULT_LINES));
    }
});

test('a pumpkin sits on its spot: one radius out along the normal', () => {
    assert.deepEqual(seat({ position: [1, 0, 2], normal: [0, 1, 0] }, 0.3), [1, 0.3, 2]);
    assert.deepEqual(seat({ position: [-2.58, 1.7, 0], normal: [1, 0, 0] }, 0.5), [-2.08, 1.7, 0]);
});

test('a bad layout keeps what it can, and one with no pumpkin spot is none', () => {
    assert.equal(readLayout(null), null);
    assert.equal(readLayout({ pumpkins: [] }), null);
    assert.equal(readLayout({ pumpkins: [{ position: [0, 0] }] }), null);
    const layout = readLayout({
        pumpkins: [{ position: [0, 0, 0] }, { position: [1, 0, 0], normal: [0, 0, 0] }, { position: [2, 0, 0], normal: [0, 2, 0] }],
        bowls: [{ position: [1, 2] }], bounds: { min: [1, 0, 0], max: [0, 0, 0] }, wisp: 'up', radius: -1,
    });
    assert.equal(layout.pumpkins.length, 3);
    assert.ok(layout.pumpkins.every((s) => s.normal[1] === 1));
    assert.deepEqual([layout.bowls, layout.bounds, layout.wisp, layout.radius], [[], null, null, null]);
});

test('every target gets its own spot, and a hop never lands on a taken one', () => {
    const random = seeded(9);
    for (let run = 0; run < 50; run++) {
        const dealt = dealSpots(8, 12, random);
        assert.equal(new Set(dealt).size, 8);
        const taken = new Set(dealt);
        const from = dealt[0];
        const to = freeSpot(12, taken, random, from);
        assert.ok(to >= 0 && !taken.has(to) && to !== from);
    }
    assert.deepEqual(dealSpots(3, 2, random).filter((i) => i < 0).length, 1);
    assert.equal(freeSpot(2, new Set([0, 1]), random), -1);
});

test('with no layout, a game starts at the filmed spot that sees the most open room', () => {
    const path = { positions: Array.from({ length: 40 }, (_, i) => [i, 0, 0]), forwards: Array.from({ length: 40 }, () => [0, 0, -1]) };
    // Facing a door everywhere but sample 30, which looks down a corridor.
    const ahead = (p) => (p[0] === 30 ? 5 : 0.2);
    assert.equal(openestStart(path, ahead), 30);
    // Every 7th sample is tried, 30 isn't one of them, and with ties the first wins.
    assert.equal(openestStart(path, ahead, 7), 0);
    assert.equal(openestStart(path, (p) => (p[0] === 28 ? 5 : 0.2), 7), 28);
    assert.equal(openestStart(null, ahead), 0);
});

test('a hop arcs up and lands where it was going', () => {
    const a = [0, 0, 0];
    const b = [2, 0, 0];
    const mid = hopAt(a, b, HOP_SECONDS / 2, 0.5);
    assert.ok(Math.abs(mid.position[0] - 1) < 1e-9 && Math.abs(mid.position[1] - HOP_HEIGHT * 0.5) < 1e-9);
    assert.equal(mid.done, false);
    const end = hopAt(a, b, HOP_SECONDS + 1, 0.5);
    assert.deepEqual([end.position, end.done], [[2, 0, 0], true]);
});

test('with no layout, spots go near the filmed path, as smash-place.js places pumpkins', () => {
    const poses = Array.from({ length: 40 }, (_, i) => ({ centre: [i * 0.2, 1.5, 0], forward: [0, 0, -1] }));
    const path = buildTourPath(poses, 4);
    const view = { position: [0, 1.5, 0], fov: 60, sceneLength: 4 };
    const spots = autoSpots({ path, grid: null, view, radius: 0.14, count: 10, random: seeded(11) });
    assert.ok(spots.length >= 6);
    for (const spot of spots) {
        assert.deepEqual(spot.normal, [0, 1, 0]);
        const near = Math.min(...path.positions.map((p) => Math.hypot(p[0] - spot.position[0], p[1] - spot.position[1], p[2] - spot.position[2])));
        assert.ok(near < 0.8 * 4, `${near}`);
    }
});

// ---- Wisp's lines ----

test("Wisp's lines in lines.json are the game's lines, as words with no voice clips", () => {
    const file = json('audio/lines.json');
    const ids = file.lines.map((line) => line.id);
    assert.deepEqual(ids.sort(), Object.keys(DEFAULT_LINES).sort());
    for (const line of file.lines) {
        assert.equal(line.text, DEFAULT_LINES[line.id], line.id);
        assert.deepEqual(Object.keys(line).sort(), ['id', 'text'], line.id);
    }
    assert.equal(file.speaker, undefined);
    assert.deepEqual(INTRO, ['intro_1', 'intro_2', 'intro_3', 'intro_4', 'intro_5', 'intro_6']);
    const edited = [{ id: 'intro_1', text: 'Boo, edited.', file: '../x.mp3' }, { id: 'nope', text: 'x' }];
    const lines = readLines({ speaker: 'anyone', lines: edited });
    assert.deepEqual(lines.intro_1, { text: 'Boo, edited.' });     // a file named in the JSON is never used
    assert.equal(lines.nope, undefined);
    assert.equal(readLines(null).intro_2.text, DEFAULT_LINES.intro_2);
    assert.ok(lineSeconds('Three, two, one, go!') >= 1.4 && lineSeconds('x'.repeat(100)) > lineSeconds('x'));
});

test("Wisp's lines show for their reading time, and nothing plays a recording", () => {
    assert.equal(CAPTION_SPEAKER, 'Wisp');
    assert.ok(CAPTION_LINGER_MS > 0 && CAPTION_LINGER_MS < 2000);
    const story = readFileSync(new URL('smash-story.js', VIEWER), 'utf8');
    const say = story.slice(story.indexOf('const sayLine'), story.indexOf('const muteButton'));
    assert.match(say, /showCaption\(line\.text\)/);
    assert.match(say, /lineSeconds\(line\.text\) \* 1000/);
    assert.match(say, /hideCaption\(CAPTION_LINGER_MS\)/);
    for (const name of ['smash-story.js', 'smash.js', 'smash-sound.js', 'viewer.js', 'stage.js']) {
        assert.doesNotMatch(readFileSync(new URL(name, VIEWER), 'utf8'), /new Audio\(|\.mp3/, name);
    }
});

test('no line, rule or layout talks of shooting, guns or killing, and Wisp is never a target', () => {
    const words = /\b(shoot\w*|shot|gun\w*|kill\w*|bullet\w*|weapon\w*)\b/i;
    const texts = [
        readFileSync(new URL('audio/lines.json', VIEWER), 'utf8'),
        readFileSync(new URL('game/rounds.json', VIEWER), 'utf8'),
        readFileSync(new URL('game/lantern-room.json', VIEWER), 'utf8'),
        readFileSync(new URL('game/img0653-room.json', VIEWER), 'utf8'),
        ...Object.values(DEFAULT_LINES),
        controlsLine(false), controlsLine(true),
        ...[0, 1, 2].flatMap((i) => [...levelRules(RULES, i), ...levelRules(RULES, i, true)]),
    ];
    for (const text of texts) {
        assert.doesNotMatch(text, words);
    }
    const kinds = new Set(RULES.rounds.flatMap((_, i) => roundTargets(RULES, i).map((t) => t.kind)));
    assert.deepEqual([...kinds].sort(), ['lantern', 'pumpkin']);
});
