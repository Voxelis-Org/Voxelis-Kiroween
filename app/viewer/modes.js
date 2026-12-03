// The showcase stage's three modes, one at a time: Explore (look around and walk with the
// viewer's own controls), Tour (the walk from stop to stop) and Play (Pumpkin smash). Pure, with
// no engine and no page, so the tests run it in Node.

export const MODES = Object.freeze(['explore', 'tour', 'play']);

// The mode a page's address asks for: ?mode=explore, ?mode=tour or ?mode=play. The old ?play is
// Play, and anything else is Explore.
export function modeFromSearch(search) {
    const params = new URLSearchParams(search ?? '');
    const asked = (params.get('mode') ?? '').trim().toLowerCase();
    if (MODES.includes(asked)) {
        return asked;
    }
    return params.has('play') ? 'play' : 'explore';
}

// One mode at a time. switchTo(next) stops the mode that's on, then starts next, and does nothing
// when next is on already; start(mode) may return false when that mode can't run here, like a
// scene with no tour, and then Explore is on. Explore needs no start or stop: the viewer's own
// controls take the camera back from wherever the tour or the game left it. sync(mode) is for a
// mode that started or stopped on its own, like a tour reaching its end or a game left from its
// score sheet: it says which mode is on, starting and stopping nothing. onChange(mode) after
// every change.
export function createModeSwitch({ start, stop, onChange = () => {} }) {
    let current = 'explore';
    const set = (mode) => {
        if (mode !== current) {
            current = mode;
            onChange(current);
        }
    };
    return {
        get mode() {
            return current;
        },
        switchTo(next) {
            if (!MODES.includes(next) || next === current) {
                return current;
            }
            if (current !== 'explore') {
                stop(current);
            }
            set(next === 'explore' || start(next) !== false ? next : 'explore');
            return current;
        },
        sync(mode) {
            if (MODES.includes(mode)) {
                set(mode);
            }
            return current;
        },
    };
}
