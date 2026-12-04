// The full-window stage's small decisions, as pure functions with no engine and no page, so the
// tests run them in Node: which full screen API a browser has, what a key does, and when the top
// bar hides.

// The top bar hides after this long without input, in milliseconds.
export const IDLE_MS = 3000;

// The browser's full screen calls, the standard ones or WebKit's, or null when it has neither,
// like an iPhone, where the page stays full-window instead.
export function fullscreenApi(doc, element) {
    if (typeof element.requestFullscreen === 'function' && typeof doc.exitFullscreen === 'function') {
        return {
            enter: () => element.requestFullscreen({ navigationUI: 'hide' }),
            exit: () => doc.exitFullscreen(),
            active: () => doc.fullscreenElement != null,
            event: 'fullscreenchange',
        };
    }
    if (typeof element.webkitRequestFullscreen === 'function' && typeof doc.webkitExitFullscreen === 'function') {
        return {
            enter: () => element.webkitRequestFullscreen(),
            exit: () => doc.webkitExitFullscreen(),
            active: () => doc.webkitFullscreenElement != null,
            event: 'webkitfullscreenchange',
        };
    }
    return null;
}

// Full screen for one element, like a viewer inside a page: the browser's own where it has it.
// Where it hasn't, like an iPhone, or where it refuses, like a page in a frame that isn't allowed
// full screen, a class on the element makes it fill the window instead. on() says whether it's
// full now, toggle() switches, leave() ends it, event is the document event that tells of the
// browser's own changes, or null without them, and onChange() runs when the class goes on or off.
export function fullScreenFor(doc, element, onChange = () => {}, fillClass = 'is-filling') {
    const api = fullscreenApi(doc, element);
    const filling = () => element.classList.contains(fillClass);
    const fill = (on) => {
        element.classList.toggle(fillClass, on);
        onChange();
    };
    const leaveReal = () => api.exit()?.catch?.(() => {});
    return {
        event: api?.event ?? null,
        on: () => filling() || (api?.active() ?? false),
        toggle() {
            if (filling()) {
                fill(false);
            } else if (api === null) {
                fill(true);
            } else if (api.active()) {
                leaveReal();
            } else {
                api.enter()?.catch?.(() => fill(true));
            }
        },
        leave() {
            if (filling()) {
                fill(false);
            } else if (api?.active()) {
                leaveReal();
            }
        },
    };
}

// Whether a key went to a place where typing happens, so the stage's own keys stay out of it.
function typing(target) {
    const tag = target?.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable === true;
}

// What a key press does on the stage: 'fullscreen' for F, 'help' for ? and null for anything else,
// which the viewer and the game keep. Esc leaves full screen on its own, in the browser.
export function stageKey(event) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.repeat || typing(event.target)) {
        return null;
    }
    if (event.key === 'f' || event.key === 'F') {
        return 'fullscreen';
    }
    if (event.key === '?') {
        return 'help';
    }
    return null;
}

// The bar's idle clock: poke() on every input, and idle(now) says whether the bar should hide.
// It never hides while held, like while the help is open or the pointer is over the bar.
export function idleClock(now, wait = IDLE_MS) {
    let last = now;
    let holds = 0;
    return {
        poke(at) {
            last = at;
        },
        hold() {
            holds += 1;
        },
        release(at) {
            holds = Math.max(0, holds - 1);
            last = at;
        },
        idle(at) {
            return holds === 0 && at - last >= wait;
        },
    };
}

// The help panel's lines, for a touch screen or a laptop, and with the tour and the game when the
// scene has them.
export function helpLines({ touch, tour, game }) {
    const lines = touch
        ? ['You walk through the room: a joystick appears under each thumb.',
            'The left one moves you and the right one turns.', 'Double-tap to face a spot.']
        : ['You walk through the room. Drag to look around.',
            'WASD or the arrows walk, Q and E go down and up.', 'Right-drag or Shift-drag pans.',
            'Scroll, or pinch the trackpad, to zoom.', 'Double-click to face a spot.',
            'F toggles full screen, Esc leaves it. H turns haunted mode on.'];
    if (tour || game) {
        const names = ['Explore', ...(tour ? ['Tour'] : []), ...(game ? ['Play'] : [])];
        lines.push(`${names.slice(0, -1).join(', ')} and ${names.at(-1)} are in the top bar: one runs at a time.`);
    }
    if (tour) {
        lines.push(touch ? 'Tour walks from stop to stop.'
            : 'Tour walks from stop to stop: Space pauses it, ← and → change the stop, Esc ends it.');
    }
    if (game) {
        lines.push('Play starts Pumpkin smash: throw candy corn at the pumpkins.');
    }
    return lines;
}
