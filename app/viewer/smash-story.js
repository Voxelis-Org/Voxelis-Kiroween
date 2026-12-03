// Pumpkin smash's story, on the page over the canvas: Wisp, the haunted paper that unrolls with
// each level's rules before it starts, Wisp's words, the 3-2-1, and the paper again as the score
// sheet. Wisp is a drawing on the page, never in the scene, so a throw can never reach it.
//
// The paper's rules are real text, in system fonts styled by smash.css, one line at a time, each
// staying up for a time that suits its length. There's no recorded voice: Wisp's lines are words
// on screen (audio/lines.json), and the game's sounds are smash-sound.js's. With reduced motion
// the paper doesn't sway and every line shows at once.
import { readBest, saveBest } from './smash-rules.js';

// Wisp's lines, the same as audio/lines.json, for when that file can't load.
export const DEFAULT_LINES = Object.freeze({
    intro_1: "Boo! Welcome to my haunted room. I'm Wisp.",
    intro_2: "These pumpkins sneak around all night, and they'll come after you.",
    intro_3: 'Throw candy corn to smash them before the clock runs out.',
    intro_4: 'Gold pumpkins give you bonus time, and glowing lanterns need two hits.',
    intro_5: 'Smash them quickly to build a combo, and grab a candy bowl when you run low.',
    intro_6: "Press Start when you're ready.",
    countdown: 'Three, two, one, go!',
    round_2: "Level two! Now they're hopping.",
    round_3: 'Final level! Watch out for lanterns, and look for gold.',
    end_great: 'A perfect haunt! You smashed every pumpkin in the room.',
    end_good: 'Nice throwing! Those pumpkins will think twice before coming back.',
    end_try: 'The pumpkins won this round. Want another go?',
});
export const INTRO = ['intro_1', 'intro_2', 'intro_3', 'intro_4', 'intro_5', 'intro_6'];
// Wisp's lines on level i's rules page, for its round's settings: the welcome and how to play
// before level 1, with the chase line only when its pumpkins chase; the hoppers before level 2;
// and the lanterns and the gold before level 3.
export function levelLines(round, i) {
    if (i === 0) {
        return ['intro_1', ...(round?.chase ? ['intro_2'] : []), 'intro_3', 'intro_5', 'intro_6'];
    }
    return i === 1 ? ['round_2', 'intro_6'] : ['round_3', 'intro_4', 'intro_6'];
}
// Who the captions name, and how long a caption stays up after its line ends, in milliseconds.
export const CAPTION_SPEAKER = 'Wisp';
export const CAPTION_LINGER_MS = 600;

// How long a line stays up, in seconds: about how long it takes to read.
export function lineSeconds(text) {
    return Math.max(1.4, 0.065 * String(text).length + 0.6);
}

// The lines from lines.json's object: { id: { text } }, the defaults filling any gap. Only the
// game's own ids count, and only their text: nothing in the file names a file to load.
export function readLines(raw) {
    const lines = {};
    for (const [id, text] of Object.entries(DEFAULT_LINES)) {
        lines[id] = { text };
    }
    for (const line of Array.isArray(raw?.lines) ? raw.lines : []) {
        if (typeof line?.id === 'string' && line.id in lines && typeof line.text === 'string' && line.text.trim()) {
            lines[line.id] = { text: line.text.trim() };
        }
    }
    return lines;
}

// Stars as text for the sheet, like ★★☆.
export function starText(stars) {
    return '★'.repeat(stars) + '☆'.repeat(3 - stars);
}

function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) {
        node.textContent = text;
    }
    return node;
}

function button(text, className) {
    const node = element('button', `smash-paper-button ${className}`, text);
    node.type = 'button';
    return node;
}

// options:
//   container         the viewer's element
//   still             reduced motion
//   scene             the scene's name, for the local best
//   storage           localStorage, or anything like it
//   muted(), setMuted(on)   the game's sound switch
//   wispFrom()        where Wisp floats in from on screen, { x, y } in pixels, or null
// Returns { rules, countdown, sheet, best, hide, destroy }.
export function createStory({ container, still, scene, storage, muted, setMuted, wispFrom }) {
    const base = import.meta.url;
    let lines = readLines(null);
    fetch(new URL('./audio/lines.json', base))
        .then((answer) => (answer.ok ? answer.json() : null))
        .then((raw) => {
            if (raw) {
                lines = readLines(raw);
            }
        })
        .catch(() => {});

    const layer = element('div', 'smash-story');
    layer.hidden = true;
    const wisp = element('img', 'smash-wisp');
    wisp.src = new URL('./wisp.svg', base).href;
    wisp.alt = 'Wisp the ghost';
    // The captions: Wisp's line along the bottom, for as long as it takes to read.
    const caption = element('p', 'smash-caption');
    caption.setAttribute('aria-live', 'polite');
    caption.hidden = true;
    const captionWho = element('span', 'smash-caption-who', CAPTION_SPEAKER);
    const captionText = element('span', 'smash-caption-text');
    caption.append(captionWho, captionText);
    const paper = element('section', 'smash-paper');
    paper.setAttribute('aria-label', 'Pumpkin smash');
    const paperWrap = element('div', 'smash-paper-wrap');
    paperWrap.hidden = true;
    paperWrap.append(paper);
    const count = element('p', 'smash-count');
    count.setAttribute('aria-live', 'assertive');
    count.hidden = true;
    layer.append(wisp, paperWrap, count, caption);
    container.append(layer);
    if (still) {
        layer.classList.add('is-still');
    }

    let token = 0;
    let timer = 0;
    let waiting = null;
    let sayTimer = 0;
    let captionTimer = 0;

    const showCaption = (text) => {
        clearTimeout(captionTimer);
        captionText.textContent = text;
        caption.hidden = text === '';
    };
    // The caption stays up a moment after its time, so a slow reader finishes it.
    const hideCaption = (after = 0) => {
        clearTimeout(captionTimer);
        captionTimer = setTimeout(() => {
            caption.hidden = true;
        }, after);
    };

    const stopVoice = () => {
        token += 1;
        clearTimeout(timer);
        waiting?.();
        waiting = null;
        hideCaption();
    };

    // Shows one line and resolves once its reading time is up. Resolves at once if something
    // else stopped it.
    const sayLine = (id) => new Promise((resolve) => {
        stopVoice();
        const mine = token;
        const line = lines[id] ?? { text: '' };
        let done = false;
        showCaption(line.text);
        const finish = () => {
            if (!done) {
                done = true;
                if (mine === token) {
                    hideCaption(CAPTION_LINGER_MS);
                }
                clearTimeout(timer);
                resolve(mine === token);
            }
        };
        waiting = finish;
        timer = setTimeout(finish, lineSeconds(line.text) * 1000);
    });

    const muteButton = () => {
        const node = button('', 'smash-paper-mute');
        const show = () => {
            node.textContent = muted() ? '🔇 Sound off' : '🔊 Sound on';
            node.setAttribute('aria-pressed', String(muted()));
        };
        node.addEventListener('click', () => {
            setMuted(!muted());
            show();
        });
        show();
        return node;
    };

    // Wisp floats in from where the scene says, or from the right, to beside the paper.
    const bringWisp = (where) => {
        const from = wispFrom?.() ?? null;
        wisp.classList.remove('is-in', 'is-pop', 'is-side');
        if (from !== null && !still) {
            const box = container.getBoundingClientRect();
            wisp.style.setProperty('--from-x', `${from.x - box.width / 2}px`);
            wisp.style.setProperty('--from-y', `${from.y - box.height / 2}px`);
        } else {
            wisp.style.setProperty('--from-x', '60vw');
            wisp.style.setProperty('--from-y', '-10vh');
        }
        wisp.classList.add(where);
        wisp.hidden = false;
        requestAnimationFrame(() => requestAnimationFrame(() => wisp.classList.add('is-in')));
    };

    function hide() {
        stopVoice();
        layer.hidden = true;
        paperWrap.hidden = true;
        count.hidden = true;
        wisp.classList.remove('is-in');
        layer.classList.remove('is-reading', 'is-sheet');
    }

    return {
        // A level's rules page: Wisp and the paper, which writes out Wisp's lines one at a time at
        // reading speed, each with its subtitle, then the level's rules and how to play. Skip
        // writes it all out at once. onStart() when the player presses Start.
        rules({ title, lines: ids, items, controls, onStart }) {
            hide();
            layer.hidden = false;
            layer.classList.add('is-reading');
            bringWisp('is-side');
            const heading = element('h2', 'smash-paper-title', title);
            const list = element('ol', 'smash-paper-lines');
            const said = ids.map((id) => {
                const item = element('li', 'smash-paper-line', lines[id]?.text ?? '');
                list.append(item);
                return item;
            });
            const rulesList = element('ul', 'smash-paper-rules');
            for (const rule of items) {
                rulesList.append(element('li', 'smash-paper-rule', rule));
            }
            const how = element('p', 'smash-paper-how', controls);
            const start = button('Start', 'is-main');
            const skip = button('Skip', '');
            const actions = element('div', 'smash-paper-actions');
            actions.append(start, skip, muteButton());
            paper.replaceChildren(heading, list, rulesList, how, actions);
            paperWrap.hidden = false;
            paperWrap.classList.remove('is-unrolled');
            requestAnimationFrame(() => requestAnimationFrame(() => paperWrap.classList.add('is-unrolled')));
            const inkAll = () => {
                said.forEach((item) => item.classList.add('is-inked'));
                rulesList.classList.add('is-inked');
                how.classList.add('is-inked');
            };
            if (still) {
                inkAll();
            }
            const read = async () => {
                for (let i = 0; i < ids.length; i++) {
                    said[i].classList.add('is-inked', 'is-speaking');
                    const finished = await sayLine(ids[i]);
                    said[i].classList.remove('is-speaking');
                    if (!finished) {
                        return;
                    }
                }
                inkAll();
            };
            // The paper unrolls first, then Wisp starts.
            timer = setTimeout(read, still ? 0 : 700);
            skip.addEventListener('click', () => {
                stopVoice();
                said.forEach((item) => item.classList.remove('is-speaking'));
                inkAll();
                start.focus({ preventScroll: true });
            });
            start.addEventListener('click', () => {
                stopVoice();
                hide();
                onStart();
            });
            start.focus({ preventScroll: true });
        },

        // The countdown's number, or null to clear it. The first number says the whole line.
        countdown(n, first = false) {
            layer.hidden = false;
            count.hidden = n === null;
            if (n === null) {
                return;
            }
            count.textContent = n === 0 ? 'Go!' : String(n);
            count.classList.remove('is-tick');
            void count.offsetWidth;
            count.classList.add('is-tick');
            if (first) {
                sayLine('countdown');
            }
        },

        // The score sheet, on the paper again, with Wisp's end line as its subtitle.
        sheet({ score, stars, results, line, onAgain, onBack }) {
            hide();
            const { best, isNew } = saveBest(storage, scene, score);
            layer.hidden = false;
            layer.classList.add('is-sheet');
            bringWisp('is-side');
            const title = element('h2', 'smash-paper-title', 'Score sheet');
            const starLine = element('p', 'smash-stars', starText(stars));
            starLine.setAttribute('aria-label', `${stars} of 3 stars`);
            const total = element('p', 'smash-total', `${score} points`);
            const table = element('ol', 'smash-rounds');
            results.forEach((round, i) => {
                const row = element('li', 'smash-round');
                row.append(element('span', 'smash-round-name', `Level ${i + 1}: ${round.name}`),
                    element('span', 'smash-round-score', `${round.smashed} smashed${round.caught ? ` · caught ${round.caught}` : ''} · ${round.points} pts${round.golden ? ' · gold!' : ''}`));
                table.append(row);
            });
            const bestLine = element('p', 'smash-best', isNew ? `New best here: ${best}!` : `Best here: ${best}`);
            const again = button('Play again', 'is-main');
            const back = button('Back to exploring', '');
            const actions = element('div', 'smash-paper-actions');
            actions.append(again, back, muteButton());
            paper.replaceChildren(title, starLine, total, table, bestLine, actions);
            paperWrap.hidden = false;
            paperWrap.classList.remove('is-unrolled');
            requestAnimationFrame(() => requestAnimationFrame(() => paperWrap.classList.add('is-unrolled')));
            sayLine(line);
            again.addEventListener('click', () => {
                hide();
                onAgain();
            });
            back.addEventListener('click', () => {
                hide();
                onBack();
            });
            again.focus({ preventScroll: true });
        },

        best() {
            return readBest(storage, scene);
        },

        hide,

        destroy() {
            stopVoice();
            clearTimeout(sayTimer);
            clearTimeout(captionTimer);
            layer.remove();
        },
    };
}
