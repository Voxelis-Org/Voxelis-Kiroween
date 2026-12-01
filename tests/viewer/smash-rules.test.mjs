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
    DEFAULT_RULES, MAX_TARGETS, createGame, endLine, readBest, readRules, roundLine, roundTargets, saveBest, starsFor,
} from '../../app/viewer/smash-rules.js';
import {
    HOP_HEIGHT, HOP_SECONDS, autoSpots, dealSpots, freeSpot, hopAt, inBounds, readLayout, seat,
} from '../../app/viewer/smash-layout.js';
import {
    CAPTION_LINGER_MS, CAPTION_SPEAKER, DEFAULT_LINES, INTRO, lineSeconds, readLines, starText,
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

const smashAll = (game) => {
    for (const target of game.targets) {
        while (target.alive && game.hit(target.id) !== null) {
            // A lantern takes two.
        }
    }
};

// ---- the rounds ----

test('the file and the defaults agree, and a game is three rounds', () => {
    assert.deepEqual(RULES, readRules(DEFAULT_RULES));
    assert.equal(RULES.rounds.length, 3);
    assert.equal(RULES.combo_window, 1.5);
    assert.equal(RULES.golden_bonus_seconds, 5);
    assert.equal(RULES.golden_multiplier, 2);
    assert.equal(RULES.lantern_hits, 2);
});

test('round 1 is still pumpkins, round 2 hops, round 3 adds lanterns and a golden one', () => {
    const [one, two, three] = RULES.rounds;
    assert.equal(one.hop_seconds, 0);
    assert.equal(one.lanterns + one.golden, 0);
    assert.ok(two.hop_seconds > 0 && two.lanterns === 0 && two.golden === 0);
    assert.ok(three.lanterns > 0 && three.golden === 1 && three.hop_seconds > 0);
    const targets = roundTargets(RULES, 2);
    assert.equal(targets.filter((t) => t.kind === 'lantern').length, three.lanterns);
    assert.ok(targets.filter((t) => t.kind === 'lantern').every((t) => t.hitsLeft === 2));
    assert.ok(targets.every((t) => t.kind !== 'golden'));            // gold comes later
    for (const round of RULES.rounds) {
        assert.ok(round.pumpkins + round.lanterns + round.golden <= MAX_TARGETS);
    }
});

test('a game counts down 3, 2, 1, plays three rounds with Wisp between, then ends', () => {
    const game = createGame(RULES, seeded(1));
    assert.equal(game.state, 'ready');
    game.start();
    const events = runUntil(game, 'playing');
    assert.deepEqual(events.filter((e) => e.type === 'count').map((e) => e.n), [3, 2, 1]);
    assert.deepEqual(events.at(-1), { type: 'go', round: 0 });
    const lines = [];
    for (let round = 0; round < 3; round++) {
        assert.equal(game.round, round);
        assert.equal(game.timeLeft, RULES.rounds[round].seconds);
        smashAll(game);
        const after = round < 2 ? runUntil(game, 'playing') : runUntil(game, 'over');
        assert.deepEqual(after[0], { type: 'round-end', round, cleared: true });
        lines.push(...after.filter((e) => e.type === 'between').map((e) => e.line));
        if (round === 2) {
            assert.deepEqual(after.at(-1), { type: 'over', stars: 3, line: 'end_great' });
        }
    }
    assert.deepEqual(lines, ['round_2', 'round_3']);
    assert.deepEqual(game.step(1), []);
});

test('a round ends when its time runs out, with what was left unsmashed', () => {
    const game = createGame(RULES, seeded(2));
    game.start();
    runUntil(game, 'playing');
    game.hit(game.targets[0].id);
    const events = runUntil(game, 'between');
    assert.deepEqual(events.find((e) => e.type === 'round-end'), { type: 'round-end', round: 0, cleared: false });
    assert.equal(game.results[0].smashed, 1);
    assert.equal(game.results[0].total, RULES.rounds[0].pumpkins);
    assert.equal(game.targets.length, 0);
});

test('round 2 pumpkins hop, and round 1 pumpkins never do', () => {
    const game = createGame(RULES, seeded(3));
    game.start();
    const first = runUntil(game, 'playing');
    const roundOne = [];
    for (let i = 0; i < 40; i++) {
        roundOne.push(...game.step(0.25));
    }
    assert.ok(!roundOne.some((e) => e.type === 'hop'));
    smashAll(game);
    runUntil(game, 'playing', first);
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
    const game = createGame(RULES, seeded(4));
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
    const capped = createGame({ ...RULES, combo_max: 2 }, seeded(4));
    capped.start();
    runUntil(capped, 'playing');
    const m = capped.targets.map((t) => capped.hit(t.id).multiplier);
    assert.deepEqual(m.slice(0, 4), [1, 2, 2, 2]);
});

test('a lantern pumpkin cracks on the first hit and smashes on the second for its points', () => {
    const game = createGame(RULES, seeded(5));
    game.start();
    runUntil(game, 'playing');
    smashAll(game);
    runUntil(game, 'playing');
    smashAll(game);
    runUntil(game, 'playing');
    assert.equal(game.round, 2);
    const lantern = game.targets.find((t) => t.kind === 'lantern');
    const before = game.score;
    assert.deepEqual(game.hit(lantern.id), { result: 'crack', points: 0, multiplier: 1, bonusSeconds: 0 });
    assert.equal(game.score, before);
    const smash = game.hit(lantern.id);
    assert.equal(smash.result, 'smash');
    assert.equal(smash.points, RULES.points.lantern * smash.multiplier);
});

test('the golden pumpkin comes once in round 3, gives 5 s and double points, and leaves if missed', () => {
    const game = createGame(RULES, seeded(6));
    game.start();
    runUntil(game, 'playing');
    smashAll(game);
    runUntil(game, 'playing');
    smashAll(game);
    const before = runUntil(game, 'playing');
    assert.ok(!before.some((e) => e.type === 'golden'));
    let golden = null;
    for (let i = 0; i < 400 && golden === null; i++) {
        golden = game.step(0.1).find((e) => e.type === 'golden')?.target ?? null;
    }
    assert.ok(golden !== null && golden.kind === 'golden');
    const time = game.timeLeft;
    const hit = game.hit(golden.id);
    assert.equal(hit.bonusSeconds, 5);
    assert.equal(hit.points, RULES.points.pumpkin * RULES.golden_multiplier * hit.multiplier);
    assert.equal(game.timeLeft, time + 5);
    assert.equal(game.results[2].golden, true);
    assert.equal(game.results[2].smashed, 0);           // gold is a bonus, not one of the room's
    // Missed, it goes after golden_seconds.
    const other = createGame(RULES, seeded(6));
    other.start();
    runUntil(other, 'playing');
    smashAll(other);
    runUntil(other, 'playing');
    smashAll(other);
    runUntil(other, 'playing');
    const seen = [];
    for (let i = 0; i < 400; i++) {
        seen.push(...other.step(0.1));
    }
    assert.equal(seen.filter((e) => e.type === 'golden').length, 1);
    assert.equal(seen.filter((e) => e.type === 'golden-gone').length, 1);
});

// ---- candy and bowls ----

test('candy corn runs out, and a bowl refills it once until it fills again', () => {
    const game = createGame(RULES, seeded(7));
    assert.equal(game.throwCandy(), false);               // not before a round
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
    assert.equal(game.grabBowl(0), 0);                    // empty for a while
    assert.equal(game.grabBowl(1), RULES.rounds[0].bowl_refill);
    game.step(RULES.bowl_cooldown + 0.1);
    assert.equal(game.bowlFull(0), true);
    assert.equal(game.candy, 2 * RULES.rounds[0].bowl_refill);
});

test('property: the score is the sum of the points the hits gave, and candy never goes below 0', () => {
    for (let run = 0; run < 25; run++) {
        const random = seeded(100 + run);
        const game = createGame(RULES, random);
        game.start();
        let total = 0;
        for (let i = 0; i < 2000 && game.state !== 'over'; i++) {
            const roll = random();
            if (roll < 0.3) {
                game.throwCandy();
            } else if (roll < 0.35) {
                game.grabBowl(Math.floor(random() * 3));
            } else if (roll < 0.6 && game.targets.length > 0) {
                const target = game.targets[Math.floor(random() * game.targets.length)];
                total += game.hit(target.id)?.points ?? 0;
            }
            game.step(random() * 0.3);
            assert.ok(game.candy >= 0);
            assert.equal(game.score, total);
        }
        assert.equal(game.results.reduce((sum, r) => sum + r.points, 0), game.score);
    }
});

// ---- stars, lines and the best ----

test('3 stars for every pumpkin, 2 for most, 1 otherwise, each with its end line', () => {
    assert.equal(starsFor(17, 17, RULES), 3);
    assert.equal(starsFor(11, 17, RULES), 2);
    assert.equal(starsFor(10, 17, RULES), 1);
    assert.equal(starsFor(0, 0, RULES), 1);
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

test('bad round settings fall back to the defaults, and a layout can change a round', () => {
    const rules = readRules({ combo_window: 'soon', rounds: [{ seconds: -5, pumpkins: 99 }, {}, {}] });
    assert.equal(rules.combo_window, DEFAULT_RULES.combo_window);
    assert.equal(rules.rounds[0].seconds, 5);
    assert.ok(rules.rounds[0].pumpkins <= MAX_TARGETS);
    assert.deepEqual(readRules(null), RULES);
    const own = readRules(DEFAULT_RULES, [{ pumpkins: 3 }, null, { lanterns: 1 }]);
    assert.equal(own.rounds[0].pumpkins, 3);
    assert.equal(own.rounds[1].pumpkins, RULES.rounds[1].pumpkins);
    assert.equal(own.rounds[2].lanterns, 1);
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

test("the walls' grid still covers where the player stands in a scene filmed from outside", () => {
    // A slab of splats, and a player well away from it: shrunk to the splats, the grid would leave
    // the player outside it, where everything counts as solid and every throw stops at once.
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
    assert.equal(isOpen(shrunk, player, 0.1), false);
    const grid = buildOpenGrid(new Float32Array(centres), identity, box, { minClump: 1, include: [player, [1.5, 2.5, 5]] });
    assert.equal(isOpen(grid, player, 0.1), true);
    const down = openDepth(grid, player, [0, -0.6, -0.8], 10);
    assert.ok(down > 2, `the ray goes ${down} before it meets the slab`);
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

test("Wisp's lines in lines.json are the game's lines, each with its clip", () => {
    const file = json('audio/lines.json');
    const ids = file.lines.map((line) => line.id);
    assert.deepEqual(ids.sort(), Object.keys(DEFAULT_LINES).sort());
    for (const line of file.lines) {
        assert.equal(line.text, DEFAULT_LINES[line.id], line.id);
        assert.equal(line.file, `${line.id}.mp3`);
    }
    assert.deepEqual(INTRO, ['intro_1', 'intro_2', 'intro_3', 'intro_4', 'intro_5', 'intro_6']);
    const base = 'https://x.test/viewer/smash-story.js';
    const edited = [{ id: 'intro_1', text: 'Boo, edited.', file: '../x.mp3' }, { id: 'nope', text: 'x' }];
    const lines = readLines({ speaker: 'aditi_en_stories', lines: edited }, base);
    assert.equal(lines.intro_1.text, 'Boo, edited.');
    assert.equal(lines.intro_1.url, 'https://x.test/viewer/audio/intro_1.mp3');   // no path tricks
    assert.equal(lines.nope, undefined);
    // Until make_voice.py names its voice, there are no clips to ask for, only the words.
    assert.equal(readLines({ speaker: '', lines: edited }, base).intro_1.url, null);
    assert.equal(readLines(null, base).intro_2.url, null);
    assert.equal(readLines(null, base).intro_2.text, DEFAULT_LINES.intro_2);
    assert.ok(lineSeconds('Three, two, one, go!') >= 1.4 && lineSeconds('x'.repeat(100)) > lineSeconds('x'));
});

test('every spoken line is captioned in time with the voice, and with the sound off too', () => {
    assert.equal(CAPTION_SPEAKER, 'Wisp');
    assert.ok(CAPTION_LINGER_MS > 0 && CAPTION_LINGER_MS < 2000);
    const story = readFileSync(new URL('smash-story.js', VIEWER), 'utf8');
    const say = story.slice(story.indexOf('const sayLine'), story.indexOf('const muteButton'));
    // The caption goes up before the sound starts or the muted wait begins, and comes down after.
    assert.ok(say.indexOf('showCaption(line.text)') < say.indexOf('if (muted() || !line.url)'));
    assert.match(say, /hideCaption\(CAPTION_LINGER_MS\)/);
    assert.doesNotMatch(story, /smash-bubble/);
    const css = readFileSync(new URL('smash.css', VIEWER), 'utf8');
    assert.match(css, /\.smash-caption \{/);
});

test('no line, rule or layout talks of shooting, guns or killing, and Wisp is never a target', () => {
    const words = /\b(shoot\w*|shot|gun\w*|kill\w*|bullet\w*|weapon\w*)\b/i;
    const texts = [
        readFileSync(new URL('audio/lines.json', VIEWER), 'utf8'),
        readFileSync(new URL('game/rounds.json', VIEWER), 'utf8'),
        readFileSync(new URL('game/lantern-room.json', VIEWER), 'utf8'),
        ...Object.values(DEFAULT_LINES),
    ];
    for (const text of texts) {
        assert.doesNotMatch(text, words);
    }
    const kinds = new Set(RULES.rounds.flatMap((_, i) => roundTargets(RULES, i).map((t) => t.kind)));
    assert.deepEqual([...kinds].sort(), ['lantern', 'pumpkin']);
});
