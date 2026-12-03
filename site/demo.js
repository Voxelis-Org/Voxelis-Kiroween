// The landing page's ways into the Lantern Room: Explore opens it in the full-window stage, and
// Play opens it there with Pumpkin smash ready to start. #explore, #tour and #play in the address
// open it in that mode, and so do ?mode=explore, ?mode=tour and ?mode=play as on a showcase page,
// so the app's empty showcase can link straight here. Nothing 3D loads until then.
import { MODES, modeFromSearch } from '/viewer/modes.js';

const SCENE = { splat: '/assets/lantern-room.ply', cameras: '/assets/lantern-room.json' };
const LAYOUT = '/viewer/game/lantern-room.json';

const HASH_MODES = { '#explore': 'explore', '#tour': 'tour', '#play': 'play' };
let open = null;

// The mode the address asks for, or null when it asks for none.
function askedMode() {
    if (HASH_MODES[location.hash]) {
        return HASH_MODES[location.hash];
    }
    return new URLSearchParams(location.search).has('mode') ? modeFromSearch(location.search) : null;
}
async function readLayout() {
    try {
        const answer = await fetch(LAYOUT);
        return answer.ok ? await answer.json() : null;
    } catch {
        return null;
    }
}

function close(trigger) {
    open?.stage.destroy();
    open?.root.remove();
    open = null;
    document.body.classList.remove('stage-open');
    if (askedMode() !== null) {
        const params = new URLSearchParams(location.search);
        params.delete('mode');
        const search = params.toString();
        history.replaceState(null, '', location.pathname + (search ? `?${search}` : ''));
    }
    trigger?.focus({ preventScroll: true });
}

async function openRoom(intent, trigger) {
    if (open !== null) {
        return;
    }
    const root = document.createElement('div');
    root.className = 'stage';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-label', 'The Lantern Room in 3D');
    document.body.append(root);
    document.body.classList.add('stage-open');
    open = { root, stage: null };
    try {
        const [{ openStage }, { viewerSources }, layout] = await Promise.all([
            import('/viewer/stage.js'),
            import('/viewer/params.js'),
            readLayout(),
        ]);
        const stage = openStage(root, {
            sources: viewerSources(SCENE.splat, SCENE.cameras, location.href),
            settings: { fullscreen: true, tour: true, smash: true, layout },
            title: 'The Lantern Room',
            credit: 'A procedural demo scene, built in code',
            home: '/',
            logo: '/voxelis.svg',
            intent,
            onClose: () => close(trigger),
        });
        open.stage = stage;
    } catch (error) {
        console.error(error);
        root.remove();
        open = null;
        document.body.classList.remove('stage-open');
        const message = document.createElement('p');
        message.className = 'js-message';
        message.setAttribute('role', 'alert');
        message.textContent = 'The 3D viewer could not start. Reload the page and try again.';
        document.querySelector('.hero')?.append(message);
    }
}

// The stage loads its own stylesheets once, beside the viewer's modules.
for (const href of ['/viewer/viewer.css', '/viewer/stage.css']) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = href;
    document.head.append(link);
}

for (const link of document.querySelectorAll('[data-open]')) {
    link.addEventListener('click', (event) => {
        event.preventDefault();
        openRoom(MODES.includes(link.dataset.open) ? link.dataset.open : 'explore', link);
    });
}
document.addEventListener('keydown', (event) => {
    // Esc closes the room, unless it's leaving full screen, freeing the mouse, or ending a game or
    // the tour.
    if (event.key === 'Escape' && open?.stage && !open.stage.viewer.gameOn && !open.stage.viewer.touring && !document.fullscreenElement
        && !document.webkitFullscreenElement && !document.pointerLockElement) {
        close();
    }
// Heard before the game, which ends itself on the same Esc.
}, { capture: true });
if (askedMode() !== null) {
    openRoom(askedMode(), null);
}
