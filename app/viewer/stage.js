// The full-window stage: the viewer filling the window under a small top bar, for laptops first.
// A public showcase entry's page (stage-page.js) and the Lantern Room on the public site both use
// it.
//
// - The bar has the logo, the title and credit, the three modes, Explore, Tour and Play, one at a
//   time (modes.js), and Full screen and Help. It hides after IDLE_MS without input and comes
//   back on any input.
// - Browsers only enter full screen from a click, so "Click to explore" covers the first frame.
//   That click enters real full screen when the settings say so, with WebKit's calls as the
//   fallback; an iPhone has neither and stays full-window. F toggles full screen and Esc leaves it.
// - The same click lets the game play sound, so "Click to play" opens Pumpkin smash straight away,
//   and "Click to start the tour" starts the tour.
import { createModeSwitch } from './modes.js';
import { IDLE_MS, fullscreenApi, helpLines, idleClock, stageKey } from './stage-controls.js';
import { viewerSettings } from './settings.js';
import { mountViewer } from './viewer.js';

function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text) {
        node.textContent = text;
    }
    return node;
}

function barButton(text, label) {
    const button = element('button', 'stage-button', text);
    button.type = 'button';
    button.setAttribute('aria-label', label);
    return button;
}

// Fills root with the stage. options:
//   sources       params.js's viewerSources result
//   settings      the entry's settings, as settings.js reads them
//   title         the scene's name; credit, an optional footage credit line
//   note          an optional line about the splat, like what was edited by hand
//   home, logo    where the logo goes, and its image
//   intent        the mode to start after the first click: 'explore', 'tour' or 'play'
//   onClose()     when given, the bar has a Close button that calls it
// Returns { viewer, destroy() }.
export function openStage(root, options) {
    const settings = viewerSettings(options.settings ?? null);
    const touch = window.matchMedia('(pointer: coarse)').matches;
    const cleanups = [];
    const listen = (target, type, handler, extra) => {
        target.addEventListener(type, handler, extra);
        cleanups.push(() => target.removeEventListener(type, handler, extra));
    };

    root.classList.add('stage');
    const holder = element('div', 'stage-viewer');
    const bar = element('header', 'stage-bar');
    const brand = element('a', 'stage-logo');
    brand.href = options.home ?? '/';
    const logo = element('img', '');
    logo.src = options.logo ?? '/voxelis.svg';
    logo.alt = 'Voxelis';
    logo.width = 28;
    logo.height = 28;
    brand.append(logo);
    const words = element('div', 'stage-words');
    words.append(element('p', 'stage-title', options.title ?? 'Room tour'));
    if (options.credit) {
        words.append(element('p', 'stage-credit', options.credit));
    }
    if (options.note) {
        words.append(element('p', 'stage-credit stage-note', options.note));
    }
    const full = barButton('⛶ Full screen', 'Full screen');
    const exploreButton = barButton('Explore', 'Explore: look around and walk');
    const tourButton = barButton('▶ Tour', 'Tour: a walk from stop to stop');
    const playButton = barButton('🎃 Play', 'Play Pumpkin smash');
    const modeButtons = { explore: exploreButton, tour: tourButton, play: playButton };
    const modeGroup = element('div', 'stage-modes');
    modeGroup.setAttribute('role', 'group');
    modeGroup.setAttribute('aria-label', 'Modes');
    modeGroup.append(exploreButton, tourButton, playButton);
    const helpButton = barButton('? Help', 'How to move around');
    helpButton.setAttribute('aria-expanded', 'false');
    const buttons = element('div', 'stage-buttons');
    buttons.append(modeGroup, full, helpButton);
    if (options.onClose) {
        const close = barButton('✕', 'Close the 3D view');
        close.classList.add('stage-close');
        listen(close, 'click', () => options.onClose());
        buttons.append(close);
    }
    bar.append(brand, words, buttons);
    tourButton.hidden = true;
    playButton.hidden = true;

    const help = element('section', 'stage-help');
    help.hidden = true;
    help.setAttribute('aria-label', 'How to move around');

    const start = element('button', 'stage-start');
    start.type = 'button';
    const intent = ['tour', 'play'].includes(options.intent) ? options.intent : 'explore';
    const startWords = {
        explore: ['Click to explore', touch ? 'Tap to look around' : 'Drag to look around, F for full screen'],
        tour: ['Click to start the tour', 'A walk-through, stop by stop'],
        play: ['Click to play', 'Pumpkin smash, with sound'],
    }[intent];
    start.append(element('span', 'stage-start-label', startWords[0]), element('span', 'stage-start-note', startWords[1]));
    root.replaceChildren(holder, bar, help, start);

    const api = fullscreenApi(document, root);
    full.hidden = api === null;
    const showFull = () => {
        const on = api?.active() ?? false;
        full.textContent = on ? '⤢ Exit full screen' : '⛶ Full screen';
        full.setAttribute('aria-pressed', String(on));
    };
    const toggleFull = () => {
        if (api === null) {
            return;
        }
        const asked = api.active() ? api.exit() : api.enter();
        asked?.catch?.(() => {});
    };
    if (api !== null) {
        listen(document, api.event, showFull);
    }

    let wanted = null;
    let ready = false;
    // One mode at a time: starting one stops the other, and the viewer's own controls take the
    // camera back from wherever the tour or the game left it.
    const modes = createModeSwitch({
        start: (mode) => (mode === 'tour' ? viewer.startTour() : viewer.playGame()),
        stop: (mode) => (mode === 'tour' ? viewer.stopTour() : viewer.stopGame()),
        onChange: () => showModes(),
    });
    const showModes = () => {
        for (const [mode, button] of Object.entries(modeButtons)) {
            button.setAttribute('aria-pressed', String(modes.mode === mode));
            button.classList.toggle('is-on', modes.mode === mode);
        }
    };
    const update = () => {
        tourButton.hidden = !viewer.hasTour;
        playButton.hidden = !viewer.hasGame;
        // A tour that reached its end, or a game left from its score sheet, is Explore again,
        // and Space on a laptop can start or stop the tour by itself.
        modes.sync(viewer.gameOn ? 'play' : viewer.touring ? 'tour' : 'explore');
        showModes();
        if (ready) {
            help.replaceChildren(element('h2', 'stage-help-title', 'Getting around'),
                ...helpLines({ touch, tour: viewer.hasTour, game: viewer.hasGame }).map((line) => element('p', '', line)));
        }
    };
    const switchTo = (mode) => {
        help.hidden = true;
        modes.switchTo(mode);
        if (mode !== 'play') {
            holder.focus({ preventScroll: true });
        }
    };
    const viewer = mountViewer(holder, options.sources, {
        settings,
        staged: true,
        onReady: () => {
            ready = true;
            update();
            if (wanted !== null) {
                switchTo(wanted);
                wanted = null;
            }
        },
        onChange: () => update(),
    });

    // The first click: full screen when the settings ask, and sound for the game.
    listen(start, 'click', () => {
        if (settings.fullscreen && api !== null && !api.active()) {
            toggleFull();
        }
        start.remove();
        holder.focus({ preventScroll: true });
        if (intent !== 'explore') {
            if (ready) {
                switchTo(intent);
            } else {
                wanted = intent;
            }
        }
    });
    listen(full, 'click', toggleFull);
    for (const [mode, button] of Object.entries(modeButtons)) {
        listen(button, 'click', () => switchTo(mode));
    }
    const toggleHelp = () => {
        help.hidden = !help.hidden;
        helpButton.setAttribute('aria-expanded', String(!help.hidden));
        if (help.hidden) {
            clock.release(performance.now());
        } else {
            clock.hold();
        }
    };
    listen(helpButton, 'click', toggleHelp);

    // The bar hides after a while without input, and the cursor with it.
    const clock = idleClock(performance.now(), IDLE_MS);
    const wake = () => {
        clock.poke(performance.now());
        root.classList.remove('is-idle');
    };
    for (const type of ['pointermove', 'pointerdown', 'keydown', 'wheel', 'touchstart']) {
        listen(root, type, wake, { passive: true });
    }
    listen(bar, 'pointerenter', () => clock.hold());
    listen(bar, 'pointerleave', () => clock.release(performance.now()));
    const timer = setInterval(() => {
        root.classList.toggle('is-idle', !start.isConnected && clock.idle(performance.now()));
    }, 250);
    cleanups.push(() => clearInterval(timer));

    listen(document, 'keydown', (event) => {
        const action = stageKey(event);
        if (action === 'fullscreen') {
            event.preventDefault();
            toggleFull();
        } else if (action === 'help') {
            toggleHelp();
        }
    });
    showFull();
    update();
    start.focus({ preventScroll: true });

    return {
        viewer,
        get mode() {
            return modes.mode;
        },
        switchTo,
        destroy() {
            cleanups.forEach((cleanup) => cleanup());
            if (api?.active()) {
                api.exit()?.catch?.(() => {});
            }
            viewer.destroy();
            root.replaceChildren();
            root.classList.remove('stage', 'is-idle');
        },
    };
}
