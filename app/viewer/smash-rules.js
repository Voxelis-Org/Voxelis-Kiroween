// Pumpkin smash's rules: three levels that start with the original game and add to it. Level 1
// is the chase: pumpkins float about the room, notice you and come after you, and a smashed one
// comes back somewhere else a moment later. Level 2 adds hoppers and a tighter candy supply.
// Level 3 adds glowing lanterns that take two hits and a rare golden pumpkin (+5 s, double points).
// Every level has a countdown or Wisp's line before it, a clock, a score with a combo for quick
// smashes, candy corn and candy bowls that refill it. A pumpkin that catches you costs a point,
// and the score never goes below 0. Stars come from the whole game's score.
//
// Pure, with no engine and no page, so the tests run it in Node. The numbers come from
// game/rounds.json, so a scene can change them without touching this file; DEFAULT_RULES is the
// same file, for when it can't load. It knows targets only by id and kind. Where they are, and
// where a hopping or chasing one goes, is smash-layout.js's and smash.js's business; this file
// says when.
//
// Words: players throw candy corn and smash pumpkins. Wisp, the host, is never a target.

export const DEFAULT_RULES = Object.freeze({
    countdown_seconds: 3,
    combo_window: 1.5,
    combo_max: 5,
    golden_bonus_seconds: 5,
    golden_multiplier: 2,
    golden_seconds: 6,
    lantern_hits: 2,
    bowl_cooldown: 6,
    two_stars_score: 25,
    three_stars_score: 50,
    points: { pumpkin: 1, lantern: 3, caught: 1 },
    rounds: [
        { name: 'The chase', seconds: 45, pumpkins: 5, lanterns: 0, golden: 0, candy: 40, bowl_refill: 12,
            hop_seconds: 0, respawn_seconds: 1.2, chase: true },
        { name: 'Hoppers', seconds: 45, pumpkins: 6, lanterns: 0, golden: 0, candy: 24, bowl_refill: 8,
            hop_seconds: 2.6, respawn_seconds: 1.2, chase: true },
        { name: 'Lanterns and gold', seconds: 50, pumpkins: 5, lanterns: 2, golden: 1, candy: 24, bowl_refill: 8,
            hop_seconds: 3, respawn_seconds: 1.5, chase: true },
    ],
});

// The most targets one round may have at once, so the engine's pools and lights have room.
export const MAX_TARGETS = 10;
const MAX_ROUNDS = 3;

const finite = (value) => typeof value === 'number' && Number.isFinite(value);
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

function number(value, fallback, low, high) {
    return finite(value) ? clamp(value, low, high) : fallback;
}

function whole(value, fallback, low, high) {
    return Math.round(number(value, fallback, low, high));
}

function checkRound(raw, fallback) {
    const r = raw !== null && typeof raw === 'object' ? raw : {};
    const lanterns = whole(r.lanterns, fallback.lanterns, 0, MAX_TARGETS);
    const golden = whole(r.golden, fallback.golden, 0, 1);
    return {
        name: typeof r.name === 'string' && r.name.trim() ? r.name.trim().slice(0, 40) : fallback.name,
        seconds: number(r.seconds, fallback.seconds, 5, 180),
        pumpkins: whole(r.pumpkins, fallback.pumpkins, 1, MAX_TARGETS - lanterns - golden),
        lanterns,
        golden,
        candy: whole(r.candy, fallback.candy, 1, 99),
        bowl_refill: whole(r.bowl_refill, fallback.bowl_refill, 1, 99),
        hop_seconds: number(r.hop_seconds, fallback.hop_seconds, 0, 60),
        respawn_seconds: number(r.respawn_seconds, fallback.respawn_seconds, 0, 30),
        chase: typeof r.chase === 'boolean' ? r.chase : fallback.chase,
    };
}

// The rules from game/rounds.json, and a scene Layout's own "rounds" over them, round by round.
// Anything missing or out of range takes the default, so a bad file never stops the game.
export function readRules(raw, layoutRounds = null) {
    const d = DEFAULT_RULES;
    const r = raw !== null && typeof raw === 'object' ? raw : {};
    const points = r.points !== null && typeof r.points === 'object' ? r.points : {};
    const base = Array.isArray(r.rounds) && r.rounds.length === MAX_ROUNDS ? r.rounds : d.rounds;
    const rounds = d.rounds.map((fallback, i) => {
        const round = checkRound(base[i], fallback);
        const own = Array.isArray(layoutRounds) ? layoutRounds[i] : null;
        return own ? checkRound({ ...round, ...own }, round) : round;
    });
    const two = whole(r.two_stars_score, d.two_stars_score, 1, 10000);
    return {
        countdown_seconds: whole(r.countdown_seconds, d.countdown_seconds, 1, 5),
        combo_window: number(r.combo_window, d.combo_window, 0.1, 10),
        combo_max: whole(r.combo_max, d.combo_max, 1, 10),
        golden_bonus_seconds: number(r.golden_bonus_seconds, d.golden_bonus_seconds, 0, 30),
        golden_multiplier: number(r.golden_multiplier, d.golden_multiplier, 1, 10),
        golden_seconds: number(r.golden_seconds, d.golden_seconds, 1, 30),
        lantern_hits: whole(r.lantern_hits, d.lantern_hits, 1, 5),
        bowl_cooldown: number(r.bowl_cooldown, d.bowl_cooldown, 0, 60),
        two_stars_score: two,
        three_stars_score: Math.max(two + 1, whole(r.three_stars_score, d.three_stars_score, 2, 10001)),
        points: {
            pumpkin: whole(points.pumpkin, d.points.pumpkin, 1, 100),
            lantern: whole(points.lantern, d.points.lantern, 1, 100),
            caught: whole(points.caught, d.points.caught, 0, 100),
        },
        rounds,
    };
}

// The targets round i starts with: its pumpkins, then its lantern pumpkins. The golden pumpkin
// isn't in the list at the start; it comes later in the round (see step()).
export function roundTargets(rules, i, firstId = 1) {
    const round = rules.rounds[i];
    const targets = [];
    let id = firstId;
    for (let n = 0; n < round.pumpkins; n++) {
        targets.push(newTarget(rules, id++, 'pumpkin'));
    }
    for (let n = 0; n < round.lanterns; n++) {
        targets.push(newTarget(rules, id++, 'lantern'));
    }
    return targets;
}

function newTarget(rules, id, kind) {
    return { id, kind, hitsLeft: kind === 'lantern' ? rules.lantern_hits : 1, alive: true };
}

// The stars for a game's score: 3 from three_stars_score, 2 from two_stars_score, 1 for any
// points, and none for a game of 0.
export function starsFor(score, rules = DEFAULT_RULES) {
    if (!(score > 0)) {
        return 0;
    }
    return score >= rules.three_stars_score ? 3 : score >= rules.two_stars_score ? 2 : 1;
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// The rules page's list for level i (0, 1 or 2), from its settings, so it's right for every
// scene: what the targets do, what's new, the candy and the clock, and how to play on this
// screen. Plain words for every reader, and never a word of shooting.
export function levelRules(rules, i, touch = false) {
    const r = rules.rounds[i];
    const items = [];
    const pumpkins = plural(r.pumpkins, 'pumpkin', 'pumpkins');
    if (r.chase) {
        items.push(`${pumpkins} come after you once they see you. One that reaches you costs a point.`);
    } else if (r.hop_seconds > 0) {
        items.push(`${pumpkins} hop to a new spot every few seconds. Smash them before they move.`);
    } else {
        items.push(`${pumpkins} sit still around the room. Find them all.`);
    }
    if (r.chase && r.hop_seconds > 0) {
        items.push('They hop to a new spot every few seconds, too.');
    }
    if (r.lanterns > 0) {
        items.push(`${plural(r.lanterns, 'glowing lantern needs', 'glowing lanterns need')} ${rules.lantern_hits} hits, for ${rules.points.lantern} points each.`);
    }
    if (r.golden > 0) {
        items.push(`A rare golden pumpkin gives +${rules.golden_bonus_seconds} s and ${rules.golden_multiplier} times the points.`);
    }
    items.push(`Smash pumpkins within ${rules.combo_window} s of each other for a combo, up to ×${rules.combo_max}.`);
    items.push(`You have ${r.candy} candy corn. ${touch ? 'Tap' : 'Click'} a candy bowl, or walk up to one, for ${r.bowl_refill} more.`);
    items.push(`${Math.round(r.seconds)} seconds on the clock.`);
    return items;
}

// How to play on this screen, for the rules page.
export function controlsLine(touch = false) {
    return touch
        ? 'Tap to throw candy corn. Drag to look, pinch to move.'
        : 'Click to throw candy corn at the crosshair. Move the mouse to look, WASD to walk, Space to jump. Esc pauses.';
}

// Wisp's end line for a number of stars, an id of audio/lines.json.
export function endLine(stars) {
    return stars >= 3 ? 'end_great' : stars === 2 ? 'end_good' : 'end_try';
}

// Wisp's line before round i (0, 1 or 2), or null before the first, which has the countdown.
export function roundLine(i) {
    return i === 1 ? 'round_2' : i === 2 ? 'round_3' : null;
}

// The local best score for a scene, from localStorage or anything with getItem and setItem.
// A storage that throws (private browsing, a full disk) counts as having none.
export function readBest(storage, scene) {
    try {
        const value = Number(storage?.getItem(`voxelis-smash-best:${scene}`));
        return Number.isFinite(value) && value > 0 ? value : 0;
    } catch {
        return 0;
    }
}

// Keeps score as the scene's best when it beats the old one. Returns { best, isNew }.
export function saveBest(storage, scene, score) {
    const old = readBest(storage, scene);
    if (score <= old) {
        return { best: old, isNew: false };
    }
    try {
        storage?.setItem(`voxelis-smash-best:${scene}`, String(score));
    } catch {
        // Kept for this game only.
    }
    return { best: score, isNew: true };
}

// One game of three rounds. random() gives numbers in [0, 1), for when the golden pumpkin comes
// and when each target hops.
//
// state: 'ready' until start(), 'countdown', 'playing', 'rules' (the next level's rules page,
// until next() is called when the player presses Start), and 'over' after the last round.
//
// step(dt) moves the clock on and returns what happened, as a list of events:
//   { type: 'count', n }            a countdown number, 3, 2, 1
//   { type: 'go', round }           a round starts; its targets are in targets
//   { type: 'spawn', target }       a new target takes a smashed or caught one's place
//   { type: 'golden', target }      the golden pumpkin appears
//   { type: 'golden-gone', id }     it leaves, unsmashed
//   { type: 'hop', id }             a target hops to a new spot
//   { type: 'round-end', round, cleared }
//   { type: 'rules', round, line }  the next level's rules page, with Wisp's line for it
//   { type: 'over', stars, line }
export function createGame(rules, random = Math.random) {
    let state = 'ready';
    let round = 0;
    let clock = 0;
    let timeLeft = 0;
    let score = 0;
    let combo = 0;
    let lastSmash = -Infinity;
    let candy = 0;
    let targets = [];
    let nextId = 1;
    let goldenAt = Infinity;
    let goldenUntil = Infinity;
    let golden = null;
    let lastCount = 0;
    let results = [];
    const bowls = new Map();
    const hops = new Map();
    let spawns = [];

    const current = () => rules.rounds[round];
    const scheduleHop = (target) => {
        const r = current();
        if (r.hop_seconds > 0 && target.kind !== 'golden') {
            hops.set(target.id, clock + r.hop_seconds * (0.5 + random()));
        }
    };
    const startRound = (events) => {
        const r = current();
        state = 'playing';
        timeLeft = r.seconds;
        candy = r.candy;
        combo = 0;
        lastSmash = -Infinity;
        targets = roundTargets(rules, round, nextId);
        nextId += targets.length;
        golden = null;
        goldenAt = r.golden > 0 ? clock + r.seconds * (0.25 + 0.4 * random()) : Infinity;
        goldenUntil = Infinity;
        bowls.clear();
        hops.clear();
        spawns = [];
        targets.forEach(scheduleHop);
        results.push({ name: r.name, smashed: 0, caught: 0, points: 0, golden: false });
        events.push({ type: 'go', round });
    };
    const endRound = (events) => {
        const cleared = targets.every((target) => !target.alive);
        events.push({ type: 'round-end', round, cleared });
        targets = [];
        golden = null;
        hops.clear();
        spawns = [];
        if (round + 1 < rules.rounds.length) {
            round += 1;
            state = 'rules';
            timeLeft = 0;
            events.push({ type: 'rules', round, line: roundLine(round) });
        } else {
            state = 'over';
            const stars = starsFor(score, rules);
            events.push({ type: 'over', stars, line: endLine(stars) });
        }
    };
    // A smashed or caught pumpkin or lantern comes back elsewhere after respawn_seconds; with 0,
    // it's gone for the round.
    const replace = (target) => {
        const r = current();
        if (target.kind !== 'golden' && r.respawn_seconds > 0) {
            spawns.push({ at: clock + r.respawn_seconds, kind: target.kind });
        }
    };
    const totals = () => results.reduce((sum, r) => ({
        smashed: sum.smashed + r.smashed, caught: sum.caught + r.caught, points: sum.points + r.points,
    }), { smashed: 0, caught: 0, points: 0 });
    const addPoints = (change) => {
        const before = score;
        score = Math.max(0, score + change);
        results[results.length - 1].points += score - before;
    };
    const find = (id) => [...targets, ...(golden ? [golden] : [])].find((item) => item.id === id && item.alive);

    return {
        get state() { return state; },
        get round() { return round; },
        get timeLeft() { return timeLeft; },
        get score() { return score; },
        get combo() { return combo; },
        get candy() { return candy; },
        get targets() { return golden ? [...targets, golden] : targets; },
        get results() { return results.map((r) => ({ ...r })); },
        get totals() { return totals(); },
        get rules() { return rules; },
        // Whether the targets of the round on now come after you.
        get chasing() { return state === 'playing' && current().chase; },
        // How far into the round the clock is, in seconds, and the round's length.
        get elapsed() { return state === 'playing' ? current().seconds - timeLeft : 0; },
        get roundSeconds() { return current().seconds; },
        // The combo's multiplier for the next smash, if it came now.
        multiplierAt(now = clock) {
            return now - lastSmash <= rules.combo_window ? Math.min(rules.combo_max, combo + 1) : 1;
        },

        start() {
            state = 'countdown';
            round = 0;
            clock = 0;
            score = 0;
            results = [];
            targets = [];
            golden = null;
            nextId = 1;
            spawns = [];
            timeLeft = rules.countdown_seconds;
            lastCount = rules.countdown_seconds + 1;
        },

        // The player read the next level's rules and pressed Start: its countdown begins.
        next() {
            if (state !== 'rules') {
                return false;
            }
            state = 'countdown';
            timeLeft = rules.countdown_seconds;
            lastCount = rules.countdown_seconds + 1;
            return true;
        },

        step(dt) {
            const events = [];
            const t = Math.max(0, dt);
            if (state === 'ready' || state === 'over' || state === 'rules') {
                return events;
            }
            clock += t;
            if (state === 'countdown') {
                timeLeft -= t;
                const n = Math.ceil(timeLeft);
                if (n < lastCount && n >= 1) {
                    lastCount = n;
                    events.push({ type: 'count', n });
                }
                if (timeLeft <= 0) {
                    startRound(events);
                }
                return events;
            }
            // Playing.
            timeLeft = Math.max(0, timeLeft - t);
            if (golden === null && clock >= goldenAt && timeLeft > 0) {
                golden = { id: nextId++, kind: 'golden', hitsLeft: 1, alive: true };
                goldenAt = Infinity;
                goldenUntil = clock + rules.golden_seconds;
                events.push({ type: 'golden', target: golden });
            } else if (golden !== null && golden.alive && clock >= goldenUntil) {
                golden.alive = false;
                events.push({ type: 'golden-gone', id: golden.id });
                golden = null;
            }
            const due = spawns.filter((spawn) => clock >= spawn.at);
            spawns = spawns.filter((spawn) => clock < spawn.at);
            for (const spawn of due) {
                if (timeLeft > 0) {
                    const target = newTarget(rules, nextId++, spawn.kind);
                    targets = [...targets.filter((item) => item.alive), target];
                    scheduleHop(target);
                    events.push({ type: 'spawn', target });
                }
            }
            const r = current();
            for (const [id, at] of hops) {
                if (clock >= at) {
                    if (find(id)) {
                        events.push({ type: 'hop', id });
                        hops.set(id, clock + r.hop_seconds * (0.75 + 0.5 * random()));
                    } else {
                        hops.delete(id);
                    }
                }
            }
            const empty = targets.every((target) => !target.alive) && spawns.length === 0 && golden === null;
            if (timeLeft === 0 || empty) {
                endRound(events);
            }
            return events;
        },

        // A throw: uses one candy corn while a round runs. Returns whether there was one.
        throwCandy() {
            if (state !== 'playing' || candy <= 0) {
                return false;
            }
            candy -= 1;
            return true;
        },

        // A candy corn reaching the target with this id. Returns null when it doesn't count, or
        // { result: 'crack' | 'smash', points, multiplier, bonusSeconds }.
        hit(id) {
            if (state !== 'playing') {
                return null;
            }
            const target = find(id);
            if (!target) {
                return null;
            }
            target.hitsLeft -= 1;
            if (target.hitsLeft > 0) {
                return { result: 'crack', points: 0, multiplier: 1, bonusSeconds: 0 };
            }
            target.alive = false;
            hops.delete(id);
            const multiplier = this.multiplierAt(clock);
            combo = multiplier;
            lastSmash = clock;
            const base = target.kind === 'lantern' ? rules.points.lantern
                : target.kind === 'golden' ? rules.points.pumpkin * rules.golden_multiplier : rules.points.pumpkin;
            const points = base * multiplier;
            addPoints(points);
            const result = results[results.length - 1];
            let bonusSeconds = 0;
            if (target.kind === 'golden') {
                bonusSeconds = rules.golden_bonus_seconds;
                timeLeft += bonusSeconds;
                result.golden = true;
                golden = null;
            } else {
                result.smashed += 1;
                replace(target);
            }
            return { result: 'smash', points, multiplier, bonusSeconds };
        },

        // A chasing target with this id reached the player: it's gone, the combo ends and the
        // score loses points.caught, never going below 0. Returns the points lost, or null.
        caught(id) {
            if (state !== 'playing') {
                return null;
            }
            const target = find(id);
            if (!target || target.kind === 'golden') {
                return null;
            }
            target.alive = false;
            hops.delete(id);
            combo = 0;
            lastSmash = -Infinity;
            const before = score;
            addPoints(-rules.points.caught);
            results[results.length - 1].caught += 1;
            replace(target);
            return before - score;
        },

        // Grabbing candy bowl number index: refills the round's candy by its bowl_refill, then
        // that bowl is empty for bowl_cooldown seconds. Returns how many it gave.
        grabBowl(index) {
            if (state !== 'playing' || (bowls.get(index) ?? -Infinity) > clock) {
                return 0;
            }
            bowls.set(index, clock + rules.bowl_cooldown);
            const amount = current().bowl_refill;
            candy += amount;
            return amount;
        },

        // Whether bowl number index has candy in it now.
        bowlFull(index) {
            return (bowls.get(index) ?? -Infinity) <= clock;
        },

        end() {
            state = 'ready';
            targets = [];
            golden = null;
            spawns = [];
        },
    };
}
