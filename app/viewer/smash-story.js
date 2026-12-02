// Pumpkin smash's story, on the page over the canvas: Wisp, the haunted paper that unrolls with
// the rules, Wisp's voice and its words, the 3-2-1, Wisp's line between rounds, and the paper
// again as the score sheet. Wisp is a drawing on the page, never in the scene, so a throw can
// never reach it.
//
// The paper's rules are real text, in system fonts styled by smash.css, one line at a time as
// Wisp says it: each line has its clip in audio/ (lines.json), played through one audio element,
// which the Play click unlocked. Without a clip, or muted, a line stays up for a time that suits
// its length, so the words always show. With reduced motion the paper doesn't sway and every
// line shows at once.
import { readBest, saveBest } from './smash-rules.js';

// Wisp's lines, the same as audio/lines.json, for when that file can't load.
export const DEFAULT_LINES = Object.freeze({
    intro_1: "Boo! Welcome... to my haunted room. I'm Wisp!",
    intro_2: "Shh... these pumpkins sneak around all night. And if they see you? They'll come after you!",
    intro_3: "So throw your candy corn, and smash them, before the clock runs out!",
    intro_4: "Ooh, gold pumpkins give you bonus time! But the glowing lanterns? They need two hits.",
    intro_5: "Smash them quickly to build a combo! And when you run low... grab a candy bowl.",
    intro_6: "Ready? Press Start... if you dare!",
    countdown: "Three... two... one... go!",
    round_2: "Level two! Uh oh... now they're hopping!",
    round_3: "Final level! Watch out for the lanterns... and look for gold!",
    end_great: "A perfect haunt! You smashed every pumpkin in the room!",
    end_good: "Nice throwing! Those pumpkins will think twice... before coming back.",
    end_try: "Aww... the pumpkins won this round. Want another go?",
});
export const INTRO = ['intro_1', 'intro_2', 'intro_3', 'intro_4', 'intro_5', 'intro_6'];
// Who the captions name, and how long a caption stays up after its line ends, in milliseconds.
export const CAPTION_SPEAKER = 'Wisp';
export const CAPTION_LINGER_MS = 600;

// How long a line stays up without its clip, in seconds: about how long it takes to say.
export function lineSeconds(text) {
    return Math.max(1.4, 0.065 * String(text).length + 0.6);
}

// The lines from lines.json's object: { id: { text, url } }, the defaults filling any gap. A line
// has a clip only once scripts/make_voice.py has made them and written its voice into "speaker";
// until then url is null and the words show on their own, with no requests for missing files.
export function readLines(raw, base) {
    const voiced = typeof raw?.speaker === 'string' && raw.speaker.trim() !== '';
    const lines = {};
    for (const [id, text] of Object.entries(DEFAULT_LINES)) {
        lines[id] = { text, url: null };
    }
    for (const line of Array.isArray(raw?.lines) ? raw.lines : []) {
        if (typeof line?.id === 'string' && line.id in lines && typeof line.text === 'string' && line.text.trim()) {
            const file = typeof line.file === 'string' && /^[a-z0-9_]+\.mp3$/.test(line.file) ? line.file : `${line.id}.mp3`;
            lines[line.id] = { text: line.text.trim(), url: voiced ? new URL(`./audio/${file}`, base).href : null };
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
//   muted(), setMuted(on)   the game's sound switch, which the voice follows
//   wispFrom()        where Wisp floats in from on screen, { x, y } in pixels, or null
// Returns { open, countdown, say, sheet, hide, destroy }.
export function createStory({ container, still, scene, storage, muted, setMuted, wispFrom }) {
    const base = import.meta.url;
    let lines = readLines(null, base);
    fetch(new URL('./audio/lines.json', base))
        .then((answer) => (answer.ok ? answer.json() : null))
        .then((raw) => {
            if (raw) {
                lines = readLines(raw, base);
            }
        })
        .catch(() => {});

    const layer = element('div', 'smash-story');
    layer.hidden = true;
    const wisp = element('img', 'smash-wisp');
    wisp.src = new URL('./wisp.svg', base).href;
    wisp.alt = 'Wisp the ghost';
    // The captions: whatever Wisp is saying, along the bottom, in time with the voice, and with
    // the sound off too, so every listener can follow, whatever their first language.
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

    const voice = new Audio();
    voice.preload = 'auto';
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
    // The caption stays up a moment after the voice ends, so a slow reader finishes it.
    const hideCaption = (after = 0) => {
        clearTimeout(captionTimer);
        captionTimer = setTimeout(() => {
            caption.hidden = true;
        }, after);
    };

    const stopVoice = () => {
        token += 1;
        clearTimeout(timer);
        voice.pause();
        waiting?.();
        waiting = null;
        hideCaption();
    };

    // Says one line and resolves once it's done: when its clip ends, or after lineSeconds when
    // there's no clip or the sound is off. Resolves at once if something else stopped it.
    const sayLine = (id) => new Promise((resolve) => {
        stopVoice();
        const mine = token;
        const line = lines[id] ?? { text: '', url: '' };
        let done = false;
        showCaption(line.text);
        const finish = () => {
            if (!done) {
                done = true;
                if (mine === token) {
                    hideCaption(CAPTION_LINGER_MS);
                }
                clearTimeout(timer);
                voice.onended = null;
                voice.onerror = null;
                resolve(mine === token);
            }
        };
        waiting = finish;
        const fallback = () => {
            clearTimeout(timer);
            timer = setTimeout(finish, lineSeconds(line.text) * 1000);
        };
        if (muted() || !line.url) {
            fallback();
            return;
        }
        voice.onended = finish;
        voice.onerror = fallback;
        voice.src = line.url;
        voice.currentTime = 0;
        const playing = voice.play();
        playing?.catch?.(fallback);
        // A clip that never starts or never ends still moves on.
        timer = setTimeout(finish, (lineSeconds(line.text) + 4) * 1000);
    });

    const muteButton = () => {
        const node = button('', 'smash-paper-mute');
        const show = () => {
            node.textContent = muted() ? '🔇 Sound off' : '🔊 Sound on';
            node.setAttribute('aria-pressed', String(muted()));
        };
        node.addEventListener('click', () => {
            setMuted(!muted());
            if (muted()) {
                voice.pause();
            }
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
        // The opening: Wisp, the paper, and the rules one line at a time. onStart() when the
        // player presses Start.
        open({ onStart }) {
            hide();
            layer.hidden = false;
            layer.classList.add('is-reading');
            bringWisp('is-side');
            const title = element('h2', 'smash-paper-title', 'Pumpkin smash');
            const list = element('ol', 'smash-paper-lines');
            const items = INTRO.map((id) => {
                const item = element('li', 'smash-paper-line', lines[id].text);
                list.append(item);
                return item;
            });
            const start = button('Start', 'is-main');
            const skip = button('Skip', '');
            const actions = element('div', 'smash-paper-actions');
            actions.append(start, skip, muteButton());
            paper.replaceChildren(title, list, actions);
            paperWrap.hidden = false;
            paperWrap.classList.remove('is-unrolled');
            requestAnimationFrame(() => requestAnimationFrame(() => paperWrap.classList.add('is-unrolled')));
            const inkAll = () => items.forEach((item) => item.classList.add('is-inked'));
            if (still) {
                inkAll();
            }
            const read = async () => {
                for (let i = 0; i < INTRO.length; i++) {
                    items[i].classList.add('is-inked', 'is-speaking');
                    const finished = await sayLine(INTRO[i]);
                    items[i].classList.remove('is-speaking');
                    if (!finished) {
                        return;
                    }
                }
            };
            // The paper unrolls first, then Wisp starts.
            timer = setTimeout(read, still ? 0 : 700);
            skip.addEventListener('click', () => {
                stopVoice();
                items.forEach((item) => item.classList.remove('is-speaking'));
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

        // Wisp pops in with a line, between rounds, with its caption, and goes again after seconds.
        say(id, seconds) {
            layer.hidden = false;
            bringWisp('is-pop');
            sayLine(id);
            clearTimeout(sayTimer);
            sayTimer = setTimeout(() => {
                wisp.classList.remove('is-in');
            }, seconds * 1000);
        },

        // The score sheet, on the paper again, while Wisp says its end line.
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
            voice.removeAttribute('src');
            layer.remove();
        },
    };
}
