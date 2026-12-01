// Pumpkin smash's rules: three rounds with a countdown before them and Wisp between them, the
// clock, the score and its combo, the candy corn and the bowls that refill it, lantern pumpkins
// that need two hits, the rare golden pumpkin, the stars and the local best. Pure, with no engine
// and no page, so the tests run it in Node. The numbers come from game/rounds.json, so a scene can
// change them without touching this file; DEFAULT_RULES is the same file, for when it can't load.
//
// It knows targets only by id and kind. Where they are, and where a hopping one goes next, is
// smash-layout.js's and smash.js's business; this file says when.
//
// Words: players throw candy corn and smash pumpkins. Wisp, the host, is never a target.

export const DEFAULT_RULES = Object.freeze({
    countdown_seconds: 3,
    between_seconds: 3.5,
    combo_window: 1.5,
    combo_max: 5,
    golden_bonus_seconds: 5,
    golden_multiplier: 2,
    golden_seconds: 5,
    lantern_hits: 2,
    bowl_cooldown: 6,
    two_stars_share: 0.6,
    points: { pumpkin: 1, lantern: 3 },
    rounds: [
        { name: 'Still pumpkins', seconds: 30, pumpkins: 6, lanterns: 0, golden: 0, candy: 14, bowl_refill: 6, hop_seconds: 0 },
        { name: 'Hopping pumpkins', seconds: 30, pumpkins: 6, lanterns: 0, golden: 0, candy: 14, bowl_refill: 6, hop_seconds: 2.4 },
        { name: 'Lanterns and gold', seconds: 35, pumpkins: 5, lanterns: 2, golden: 1, candy: 16, bowl_refill: 6, hop_seconds: 3 },
    ],
});

// The most targets one round may have, so the engine's pools and lights have room.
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
    return {
        countdown_seconds: whole(r.countdown_seconds, d.countdown_seconds, 1, 5),
        between_seconds: number(r.between_seconds, d.between_seconds, 1, 10),
        combo_window: number(r.combo_window, d.combo_window, 0.1, 10),
        combo_max: whole(r.combo_max, d.combo_max, 1, 10),
        golden_bonus_seconds: number(r.golden_bonus_seconds, d.golden_bonus_seconds, 0, 30),
        golden_multiplier: number(r.golden_multiplier, d.golden_multiplier, 1, 10),
        golden_seconds: number(r.golden_seconds, d.golden_seconds, 1, 30),
        lantern_hits: whole(r.lantern_hits, d.lantern_hits, 1, 5),
        bowl_cooldown: number(r.bowl_cooldown, d.bowl_cooldown, 0, 60),
        two_stars_share: number(r.two_stars_share, d.two_stars_share, 0, 1),
        points: {
            pumpkin: whole(points.pumpkin, d.points.pumpkin, 1, 100),
            lantern: whole(points.lantern, d.points.lantern, 1, 100),
        },
        rounds,
    };
}

// The targets of round i: its pumpkins, then its lantern pumpkins. The golden pumpkin isn't in
// the list at the start; it comes later in the round (see step()).
export function roundTargets(rules, i, firstId = 1) {
    const round = rules.rounds[i];
    const targets = [];
    let id = firstId;
    for (let n = 0; n < round.pumpkins; n++) {
        targets.push({ id: id++, kind: 'pumpkin', hitsLeft: 1, alive: true });
    }
    for (let n = 0; n < round.lanterns; n++) {
        targets.push({ id: id++, kind: 'lantern', hitsLeft: rules.lantern_hits, alive: true });
    }
    return targets;
}

// The stars for a game: 3 for every pumpkin in the room smashed (the golden one is a bonus and
// doesn't count), 2 for at least two_stars_share of them, and 1 for anything less.
export function starsFor(smashed, total, rules = DEFAULT_RULES) {
    if (total > 0 && smashed >= total) {
        return 3;
    }
    return total > 0 && smashed / total >= rules.two_stars_share ? 2 : 1;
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
// state: 'ready' until start(), 'countdown', 'playing', 'between' (Wisp's line before the next
// round), and 'over' after the last round.
//
// step(dt) moves the clock on and returns what happened, as a list of events:
//   { type: 'count', n }            a countdown number, 3, 2, 1
//   { type: 'go', round }           a round starts; its targets are in targets
//   { type: 'golden', target }      the golden pumpkin appears
//   { type: 'golden-gone', id }     it leaves, unsmashed
//   { type: 'hop', id }             a target hops to a new spot
//   { type: 'round-end', round, cleared }
//   { type: 'between', round, line }  Wisp's line before the next round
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

    const current = () => rules.rounds[round];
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
        if (r.hop_seconds > 0) {
            for (const target of targets) {
                hops.set(target.id, clock + r.hop_seconds * (0.5 + random()));
            }
        }
        results.push({ name: r.name, smashed: 0, total: targets.length, points: 0, golden: false });
        events.push({ type: 'go', round });
    };
    const endRound = (events) => {
        const cleared = targets.every((target) => !target.alive);
        events.push({ type: 'round-end', round, cleared });
        targets = [];
        golden = null;
        hops.clear();
        if (round + 1 < rules.rounds.length) {
            round += 1;
            state = 'between';
            timeLeft = rules.between_seconds;
            events.push({ type: 'between', round, line: roundLine(round) });
        } else {
            state = 'over';
            const stars = starsFor(totals().smashed, totals().total, rules);
            events.push({ type: 'over', stars, line: endLine(stars) });
        }
    };
    const totals = () => results.reduce((sum, r) => ({ smashed: sum.smashed + r.smashed, total: sum.total + r.total }),
        { smashed: 0, total: 0 });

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
            timeLeft = rules.countdown_seconds;
            lastCount = rules.countdown_seconds + 1;
        },

        step(dt) {
            const events = [];
            const t = Math.max(0, dt);
            if (state === 'ready' || state === 'over') {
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
            if (state === 'between') {
                timeLeft -= t;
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
            const r = current();
            for (const [id, at] of hops) {
                if (clock >= at) {
                    const target = targets.find((item) => item.id === id);
                    if (target?.alive) {
                        events.push({ type: 'hop', id });
                        hops.set(id, clock + r.hop_seconds * (0.75 + 0.5 * random()));
                    } else {
                        hops.delete(id);
                    }
                }
            }
            if (timeLeft === 0 || targets.every((target) => !target.alive)) {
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
            const target = this.targets.find((item) => item.id === id && item.alive);
            if (!target) {
                return null;
            }
            target.hitsLeft -= 1;
            if (target.hitsLeft > 0) {
                return { result: 'crack', points: 0, multiplier: 1, bonusSeconds: 0 };
            }
            target.alive = false;
            const multiplier = this.multiplierAt(clock);
            combo = multiplier;
            lastSmash = clock;
            const base = target.kind === 'lantern' ? rules.points.lantern
                : target.kind === 'golden' ? rules.points.pumpkin * rules.golden_multiplier : rules.points.pumpkin;
            const points = base * multiplier;
            score += points;
            const result = results[results.length - 1];
            result.points += points;
            let bonusSeconds = 0;
            if (target.kind === 'golden') {
                bonusSeconds = rules.golden_bonus_seconds;
                timeLeft += bonusSeconds;
                result.golden = true;
                golden = null;
            } else {
                result.smashed += 1;
            }
            return { result: 'smash', points, multiplier, bonusSeconds };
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
        },
    };
}
