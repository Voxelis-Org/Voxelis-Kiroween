// The 3D viewer: shows one job's splat with the PlayCanvas engine, starting at the job's first
// camera. mountViewer(container, sources) fills an element with the canvas and its controls.
//
// The engine is the pinned build that scripts/fetch_viewer_engine.py downloads into vendor/,
// which git ignores, with the engine's own camera controls beside it. navigate.js sets the
// controls up. Everything here is plain JavaScript with no build step.

import * as pc from './vendor/playcanvas.min.mjs';
import { CameraControls } from './vendor/camera-controls.mjs';
import { CamerasError, fallbackView, parseCameras, startView, verticalFov, viewerPoses } from './cameras.js';
import { WALK_KEYS, dolly, pinchLengths, turn, walk, wheelLengths } from './controls.js';
import { createHaunt, tapCounter } from './haunt.js';
import { loadingProgress } from './loading.js';
import { transformMoved } from './motion.js';
import {
    MOVE_KEYS, cameraDriver, configure, createNavigation, doubleTaps, joystickSpot, keepKeysInside,
} from './navigate.js';
import { JOB_SPLATS, ViewerError, splatKind } from './params.js';
import { checkView, viewerSettings } from './settings.js';
import { fullScreenFor } from './stage-controls.js';
import { createPumpkinSmash } from './smash.js';
import { readLayout } from './smash-layout.js';
import { buildWallsGrid } from './smash-place.js';
import { autoStops, createPlanner, createStopTour } from './stops.js';
import { PACE_SECONDS, buildTourPath } from './tour.js';

// Drawing at the screen's full pixel ratio costs a phone, or a laptop's integrated GPU, a lot for
// little gain on a splat, so every screen draws at most 1.5 pixels per CSS pixel. On a laptop's
// 2x screen that's about half the pixels, which keeps a filmed room above 30 frames a second.
const MAX_PIXEL_RATIO_TOUCH = 1.5;
const MAX_PIXEL_RATIO_MOUSE = 1.5;
// The clip planes, in scene lengths (the spread of the camera centres).
const NEAR_CLIP = 0.002;
const FAR_CLIP = 1000;
const BACKGROUND = new pc.Color(0.06, 0.06, 0.07);
// The point under a double-click or double tap comes from the engine's picker, which draws the
// splat again at this share of the canvas's CSS size. It counts splats down to PICK_ALPHA opacity,
// not the engine's 0.3, which missed about 1 spot in 20 inside a filmed room. 0.1 missed none of
// 576 there and found the same depths.
const PICK_SCALE = 0.5;
const PICK_ALPHA = 0.1;

// The viewer walks from the start: there's one way of moving and no button for it.
const HINT_TOUCH = 'Drag on the left of the screen to walk and on the right to look around. Double-tap to face a spot.';
const HINT_MOUSE = 'Drag to look around, WASD to walk, scroll to zoom, right-drag to pan, double-click to face a spot.';
const HINT_TOUR_TOUCH = ' Tap Tour for a walk through the room.';
const HINT_TOUR_MOUSE = ' Tour walks through the room, stop by stop: Space pauses it.';
// The Full screen button's words, in and out of full screen.
const FULL_ENTER = '⛶ Full screen';
const FULL_EXIT = '⤢ Exit full screen';
// How long a short message, like haunted mode's, stays up, in milliseconds.
const TOAST_MS = 2200;

// The controls read the Gamepad API every frame, and some browsers give it only to https pages
// and localhost. Over plain http, like a phone trying a laptop's copy over Wi-Fi, the controls
// would stop with a TypeError, so there they get no gamepads.
if (typeof navigator.getGamepads !== 'function') {
    navigator.getGamepads = () => [];
}

function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text) {
        node.textContent = text;
    }
    return node;
}

// The first of the candidate splat URLs that answers. A file URL is a single candidate and is
// used as it is; a job folder gives out/clean.sog then out/train.ply, checked with HEAD.
async function pickSplat(urls) {
    if (urls.length === 1) {
        return urls[0];
    }
    for (const url of urls) {
        try {
            const answer = await fetch(url, { method: 'HEAD', credentials: 'same-origin' });
            if (answer.ok) {
                return url;
            }
        } catch {
            // Try the next one.
        }
    }
    throw new ViewerError(`This job has neither out/${JOB_SPLATS[0]} nor out/${JOB_SPLATS[1]}.`);
}

// The job's cameras, or null when there's no file or it can't be used. Then the viewer frames
// the splat on its own, so a missing cameras file never stops the splat from showing.
async function loadCameras(url) {
    if (url === null) {
        return null;
    }
    try {
        const answer = await fetch(url, { credentials: 'same-origin' });
        if (!answer.ok) {
            console.warn(`viewer: no cameras file at ${new URL(url).pathname} (${answer.status})`);
            return null;
        }
        return parseCameras(await answer.json());
    } catch (error) {
        console.warn(`viewer: the cameras file can't be used: ${error instanceof CamerasError ? error.message : error}`);
        return null;
    }
}

function loadSplat(app, url, onProgress) {
    return new Promise((resolve, reject) => {
        const asset = new pc.Asset('splat', 'gsplat', { url });
        asset.on('progress', onProgress);
        asset.once('load', () => resolve(asset));
        asset.once('error', (error) => reject(new ViewerError(`The splat didn't load: ${error}`)));
        app.assets.add(asset);
        app.assets.load(asset);
    });
}

// Fills container with the viewer. sources is { splatUrls, camerasUrl }, as params.js's
// viewerSources gives it. options, all optional:
//   settings    a showcase entry's settings, as settings.js reads them: field of view, start
//               view, tour, haunted mode, move speed, Pumpkin smash and its layout
//   staged      true when a page around the viewer has its own Tour, Play and Full screen
//               buttons (stage.js), so the viewer leaves out its own
//   onReady()   called once the splat has loaded
//   onChange()  called when the tour starts or stops, or a game starts or ends
// Returns the viewer's handle at once; loading goes on in the background and shows its progress
// and any error in the container. The handle:
//   destroy()      takes the viewer down
//   toggleTour()   starts the tour, or pauses it and carries on while it plays
//   startTour()    starts the tour, giving false when there's none or a game has the camera
//   stopTour()     ends the tour where it is, handing the camera to the controls
//   playGame()     opens Pumpkin smash, from its opening, giving false when there's no game
//   stopGame()     ends Pumpkin smash and puts the room back
//   currentView()  { position, yaw, pitch } of the camera now, or null before it loads
//   goToView(view) puts the camera at a { position, yaw, pitch } view, like a listing's room,
//                  stopping the tour; false before the splat loads or while a game has the camera
//   touring, hasTour, hasGame, gameOn
export function mountViewer(container, sources, options = {}) {
    const settings = viewerSettings(options.settings ?? null);
    const touch = window.matchMedia('(pointer: coarse)').matches;
    const canvas = element('canvas', 'splat-viewer-canvas');
    const status = element('p', 'splat-viewer-status');
    const hint = element('p', 'splat-viewer-hint', touch ? HINT_TOUCH : HINT_MOUSE);
    status.setAttribute('role', 'alert');
    status.hidden = true;
    hint.hidden = true;

    // The loading screen: what's loading, a bar, and the megabytes so far.
    const loading = element('div', 'splat-viewer-loading');
    const loadingTitle = element('p', 'splat-viewer-loading-title', 'Loading the 3D viewer…');
    const bar = element('div', 'splat-viewer-bar is-waiting');
    const fill = element('div', 'splat-viewer-bar-fill');
    const loadingDetail = element('p', 'splat-viewer-loading-detail');
    loading.setAttribute('role', 'status');
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-label', 'Loading the splat');
    bar.setAttribute('aria-valuemin', '0');
    bar.setAttribute('aria-valuemax', '100');
    bar.append(fill);
    loading.append(loadingTitle, bar, loadingDetail);

    const logo = element('button', 'splat-viewer-logo', 'Voxelis');
    logo.type = 'button';
    const play = element('button', 'splat-viewer-play');
    play.type = 'button';
    play.hidden = true;
    // Full screen, top right, on every viewer but the stage's, whose bar has its own. Where the
    // browser can't put an element in full screen, like an iPhone, or refuses to, the viewer
    // fills the window.
    const full = element('button', 'splat-viewer-full', FULL_ENTER);
    full.type = 'button';
    full.hidden = Boolean(options.staged);
    // The tour's bar while it plays (stops.js): the stop it's at or walking to, with Previous,
    // Pause, Next and End.
    const tourBar = element('div', 'splat-viewer-tour');
    tourBar.hidden = true;
    const tourWhere = element('p', 'splat-viewer-tour-where');
    tourWhere.setAttribute('aria-live', 'polite');
    const tourButton = (text, label) => {
        const made = element('button', 'splat-viewer-tour-button', text);
        made.type = 'button';
        made.title = label;
        made.setAttribute('aria-label', label);
        return made;
    };
    const tourPrevious = tourButton('⏮', 'Previous stop');
    const tourPause = tourButton('❚❚', 'Pause the tour');
    const tourNext = tourButton('⏭', 'Next stop');
    const tourEnd = tourButton('✕', 'End the tour');
    tourBar.append(tourWhere, tourPrevious, tourPause, tourNext, tourEnd);
    const toast = element('p', 'splat-viewer-toast');
    toast.setAttribute('aria-live', 'polite');
    toast.hidden = true;

    // The two joysticks on a touch screen, drawn where the engine says they are.
    const sticks = element('div', 'splat-viewer-sticks');
    sticks.setAttribute('aria-hidden', 'true');
    const joysticks = {};
    for (const side of ['left', 'right']) {
        const base = element('div', 'splat-viewer-stick-base');
        const knob = element('div', 'splat-viewer-stick-knob');
        base.hidden = true;
        knob.hidden = true;
        sticks.append(base, knob);
        joysticks[side] = { base, knob };
    }

    container.classList.add('splat-viewer');
    container.tabIndex = 0;
    container.setAttribute('aria-label', `3D view. ${touch ? HINT_TOUCH : HINT_MOUSE}`);
    container.replaceChildren(canvas);

    const cleanups = [];
    const listen = (target, type, handler, options) => {
        target.addEventListener(type, handler, options);
        cleanups.push(() => target.removeEventListener(type, handler, options));
    };
    let app = null;
    let destroyed = false;
    let view = null;
    let tour = null;
    let nav = null;
    let driver = null;
    // Anything else that drives the camera for a while, like a pumpkin smash round: objects whose
    // active is true while they have the camera. One that's active moves the camera through view
    // and place(), and the viewer's own drag, pinch, wheel and WASD handling moves view as it did
    // before the engine's controls, for a game's movement to build on. Once none is active, the
    // camera goes back to the controls where it was left.
    const borrowers = [];
    // Pumpkin smash, once the splat has loaded with a tour. It's one of the borrowers.
    let smash = null;

    let toastTimer = 0;
    const announce = (text) => {
        toast.textContent = text;
        toast.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => {
            toast.hidden = true;
        }, TOAST_MS);
    };
    cleanups.push(() => clearTimeout(toastTimer));
    const haunt = createHaunt(container, announce);
    container.append(sticks, loading, status, hint, logo, full, play, tourBar, toast);

    if (!options.staged) {
        const fullScreen = fullScreenFor(document, container, () => showFull());
        const showFull = () => {
            const on = fullScreen.on();
            full.textContent = on ? FULL_EXIT : FULL_ENTER;
            full.setAttribute('aria-pressed', String(on));
        };
        listen(full, 'click', () => {
            fullScreen.toggle();
            showFull();
            container.focus({ preventScroll: true });
        });
        if (fullScreen.event !== null) {
            listen(document, fullScreen.event, showFull);
        }
        showFull();
        cleanups.push(() => fullScreen.leave());
    }
    const show = (text) => {
        status.textContent = text;
        status.hidden = text === '';
    };

    const setProgress = (received, total) => {
        const progress = loadingProgress(received, total);
        bar.classList.toggle('is-waiting', progress.fraction === null);
        if (progress.fraction === null) {
            bar.removeAttribute('aria-valuenow');
            fill.style.width = '';
        } else {
            bar.setAttribute('aria-valuenow', String(Math.floor(progress.fraction * 100)));
            fill.style.width = `${progress.fraction * 100}%`;
        }
        loadingDetail.textContent = progress.percent ? `${progress.percent} · ${progress.detail}` : progress.detail;
        return progress;
    };

    // Haunted mode works from the start, even on the loading screen.
    const taps = tapCounter();
    // Pumpkin smash turns haunted mode off while a round runs, so H waits until it ends. A
    // listing's settings leave haunted mode out altogether.
    const toggleHaunt = () => {
        if (settings.ghosts && !smash?.active) {
            haunt.toggle(view);
        }
    };
    listen(logo, 'click', () => {
        if (taps(performance.now())) {
            toggleHaunt();
        }
    });
    listen(container, 'keydown', (event) => {
        if (event.key.toLowerCase() === 'h' && !event.altKey && !event.ctrlKey && !event.metaKey && !event.repeat) {
            toggleHaunt();
        }
    });

    // Who has the camera now, handing it back to the controls if the tour or a borrower just let go.
    const settle = () => (driver === null ? 'controls'
        : driver.update(tour !== null && tour.playing, borrowers.some((borrower) => borrower.active)));

    const hideSticks = () => {
        for (const { base, knob } of Object.values(joysticks)) {
            base.hidden = true;
            knob.hidden = true;
        }
    };
    // The tour's bar shows the stop it's at, by name, or the one it's walking to, redrawn only
    // when the tour moves on.
    let shownChanges = -1;
    const showTour = () => {
        const state = tour?.state ?? null;
        tourBar.hidden = state === null;
        if (state === null || state.changes === shownChanges) {
            shownChanges = state === null ? -1 : shownChanges;
            return;
        }
        shownChanges = state.changes;
        const where = `${state.index + 1} of ${state.count}`;
        tourWhere.textContent = state.holding ? `${state.name} · ${where}` : `Next: ${state.name} · ${where}`;
        tourWhere.classList.toggle('is-holding', state.holding);
        tourPause.textContent = state.paused ? '▶' : '❚❚';
        const label = state.paused ? 'Carry on with the tour' : 'Pause the tour';
        tourPause.title = label;
        tourPause.setAttribute('aria-label', label);
    };
    const updatePlay = () => {
        const on = tour !== null && tour.playing;
        play.textContent = on ? '■ End tour' : '▶ Tour';
        play.setAttribute('aria-label', on ? 'End the tour' : 'Walk through the room, stop by stop');
        play.setAttribute('aria-pressed', String(on));
        showTour();
        options.onChange?.();
    };
    // Moving with the controls ends the tour and takes the camera back where the tour left it.
    // Turning doesn't: that looks around while the tour walks on.
    const takeOver = () => {
        if (tour !== null && tour.playing) {
            tour.stop();
            updatePlay();
            settle();
        }
    };
    const startTour = () => {
        if (!tour.play(view)) {
            announce('This room has no tour stops.');
            return;
        }
        hint.hidden = true;
        hideSticks();
        updatePlay();
        settle();
    };
    const togglePlay = () => {
        // While something borrows the camera the tour waits. Pumpkin smash has Space for jumping.
        if (tour === null || view === null || settle() === 'borrowed') {
            return;
        }
        if (!tour.playing) {
            startTour();
        } else if (tour.paused) {
            tour.resume();
        } else {
            tour.pause();
        }
        showTour();
    };
    listen(play, 'click', () => (tour?.playing ? takeOver() : togglePlay()));
    const fromBar = (act) => () => {
        if (tour?.playing) {
            act();
            if (tour.playing) {
                showTour();
            } else {
                updatePlay();
                settle();
            }
        }
        container.focus({ preventScroll: true });
    };
    listen(tourPrevious, 'click', fromBar(() => tour.previous()));
    listen(tourPause, 'click', fromBar(() => togglePlay()));
    listen(tourNext, 'click', fromBar(() => tour.next()));
    listen(tourEnd, 'click', fromBar(() => takeOver()));
    async function start() {
        const camerasPromise = loadCameras(sources.camerasUrl);
        let device;
        try {
            device = await pc.createGraphicsDevice(canvas, {
                deviceTypes: ['webgl2'],
                antialias: false,
                alpha: false,
                powerPreference: 'high-performance',
            });
        } catch {
            throw new ViewerError("This browser can't show the 3D viewer: it needs WebGL 2.");
        }
        if (destroyed) {
            device.destroy();
            return;
        }
        // One pixel ratio for the viewer's whole life. The canvas changes size only when its
        // container does, never for moving: resizing a WebGL canvas clears its picture, so a
        // switch to a lower resolution while the camera moves blurs the view and flashes it black.
        device.maxPixelRatio = Math.min(window.devicePixelRatio || 1, touch ? MAX_PIXEL_RATIO_TOUCH : MAX_PIXEL_RATIO_MOUSE);
        const appOptions = new pc.AppOptions();
        appOptions.graphicsDevice = device;
        appOptions.componentSystems = [pc.CameraComponentSystem, pc.GSplatComponentSystem, pc.ScriptComponentSystem];
        appOptions.resourceHandlers = [pc.TextureHandler, pc.GSplatHandler];
        app = new pc.AppBase(canvas);
        app.init(appOptions);
        app.setCanvasFillMode(pc.FILLMODE_NONE);
        app.setCanvasResolution(pc.RESOLUTION_AUTO);
        // The horizontal field of view stays put on every window shape, so the vertical one is
        // worked out again whenever the window changes.
        let fitFov = () => {};
        const resize = () => {
            app.resizeCanvas(container.clientWidth, container.clientHeight);
            fitFov();
        };
        const sizer = new ResizeObserver(resize);
        sizer.observe(container);
        cleanups.push(() => sizer.disconnect());
        resize();

        // Draw only while the viewer is on screen, so a phone doesn't spend its battery on a
        // viewer the visitor has scrolled past.
        const onScreen = new IntersectionObserver((entries) => {
            app.autoRender = entries[entries.length - 1].isIntersecting;
            app.renderNextFrame = true;
        });
        onScreen.observe(container);
        cleanups.push(() => onScreen.disconnect());

        const camera = new pc.Entity('camera');
        camera.addComponent('camera', { clearColor: BACKGROUND });
        app.root.addChild(camera);

        // Frames keep coming while the camera moves: every frame's end compares the camera's
        // world transform with the last frame's (motion.js), and a camera that moved asks for the
        // next frame, even while the engine isn't drawing on its own.
        const lastTransform = new Float32Array(16);
        let seen = false;
        app.on('frameend', () => {
            const now = camera.getWorldTransform().data;
            if (seen && transformMoved(now, lastTransform, view?.sceneLength ?? 1)) {
                app.renderNextFrame = true;
            }
            lastTransform.set(now);
            seen = true;
        });
        app.start();

        const splatUrl = await pickSplat(sources.splatUrls);
        const kind = splatKind(splatUrl) === 'ply' ? 'trained splat (out/train.ply)' : 'splat';
        loadingTitle.textContent = `Loading the ${kind}…`;
        setProgress(0, 0);
        const [cameras, asset] = await Promise.all([
            camerasPromise,
            loadSplat(app, splatUrl, (received, total) => {
                if (setProgress(received, total).fraction === 1) {
                    loadingTitle.textContent = `Unpacking the ${kind}…`;
                }
            }),
        ]);
        if (destroyed) {
            return;
        }

        let path = null;
        let poses = [];
        if (cameras !== null) {
            view = startView(cameras);
            poses = viewerPoses(cameras).poses;
            path = buildTourPath(poses, view.sceneLength);
        } else {
            const box = asset.resource?.aabb;
            const centre = box ? [box.center.x, box.center.y, box.center.z] : [0, 0, 0];
            const half = box ? [box.halfExtents.x, box.halfExtents.y, box.halfExtents.z] : [1, 1, 1];
            view = fallbackView(centre, half);
        }
        // A showcase entry's owner can choose where it starts, and how wide it looks.
        if (settings.startView !== null) {
            view.position = [...settings.startView.position];
            view.yaw = settings.startView.yaw;
            view.pitch = settings.startView.pitch;
        }
        const horizontal = settings.fov ?? view.horizontalFov;
        fitFov = () => {
            view.fov = verticalFov(horizontal, container.clientWidth, container.clientHeight);
            camera.camera.fov = view.fov;
            app.renderNextFrame = true;
        };
        // The alpha clip applies only to the shadow, pick and depth passes, and the viewer draws
        // no shadows or depth, so it changes only what a double-click can land on.
        app.scene.gsplat.alphaClip = PICK_ALPHA;
        const splat = new pc.Entity('splat');
        splat.addComponent('gsplat', { asset });
        splat.setLocalRotation(new pc.Quat(...view.sceneRotation));
        app.root.addChild(splat);
        fitFov();
        camera.camera.nearClip = Math.max(view.sceneLength * NEAR_CLIP, 1e-4);
        camera.camera.farClip = view.sceneLength * FAR_CLIP;

        const yawQ = new pc.Quat();
        const pitchQ = new pc.Quat();
        const place = () => {
            camera.setPosition(view.position[0], view.position[1], view.position[2]);
            yawQ.setFromAxisAngle(pc.Vec3.UP, view.yaw);
            pitchQ.setFromAxisAngle(pc.Vec3.RIGHT, view.pitch);
            camera.setRotation(yawQ.mul(pitchQ));
            app.renderNextFrame = true;
        };

        // The engine's camera controls, walking from the starting camera.
        camera.addComponent('script');
        const controls = camera.script.create(CameraControls);
        configure(controls, view.sceneLength, pc.Vec2, settings.moveSpeed);
        nav = createNavigation({ controls, camera, Vec3: pc.Vec3, view, centre: view.centre, touch, place });
        nav.attach();
        // _desktopInput is the controls' keyboard and mouse source, pinned with the engine.
        cleanups.push(keepKeysInside(controls._desktopInput, container, window));
        driver = cameraDriver(() => nav.attach());

        // The walls grid from the splat's centres, built once when the tour or the game first
        // needs it, so both keep to the same walls. It covers the filmed path and a Layout's
        // pumpkin and bowl spots, as the game always built it.
        let walls;
        const wallsGrid = () => {
            if (walls === undefined) {
                const m = splat.getWorldTransform().data;
                const toViewer = { rows: [[m[0], m[4], m[8]], [m[1], m[5], m[9]], [m[2], m[6], m[10]]], offset: [m[12], m[13], m[14]] };
                const scene = readLayout(settings.layout);
                const extra = scene === null ? [] : [...scene.pumpkins, ...scene.bowls].map((spot) => spot.position);
                walls = path === null ? null : buildWallsGrid(asset.resource?.centers ?? null, toViewer, path, extra, view.sceneLength);
            }
            return walls;
        };
        if (path !== null) {
            haunt.setPath(path, view);
        }
        // The tour walks the owner's stops, or with none, stops picked from the filmed cameras,
        // worked out on its first play, at the filmed-path tour's walking pace.
        if (settings.tour && (settings.tourStops.length > 0 || path !== null)) {
            const speed = view.sceneLength / PACE_SECONDS;
            let planner = null;
            tour = createStopTour(() => (settings.tourStops.length > 0 ? settings.tourStops
                : autoStops({ grid: wallsGrid(), poses, fov: { horizontal, vertical: view.fov }, reach: view.sceneLength, speed })), {
                plan: (from, to) => (planner ??= createPlanner(wallsGrid())).plan(from, to),
                speed,
            });
            updatePlay();
            play.hidden = Boolean(options.staged);
            hint.textContent += touch ? HINT_TOUR_TOUCH : HINT_TOUR_MOUSE;
        }
        bindInput(camera, place);
        if (path !== null && settings.smash) {
            smash = createPumpkinSmash({
                app, container, canvas, view, place, path, wallsGrid, touch, announce,
                stopTour: takeOver, haunt, before: play, layout: settings.layout, staged: Boolean(options.staged),
                onChange: () => options.onChange?.(),
            });
            // A round drives the camera with its own look and movement, and the controls take
            // it back when the round ends.
            borrowers.push(smash);
            cleanups.push(() => smash.destroy());
        }
        if (settings.haunted && !haunt.on) {
            haunt.toggle(view);
        }
        loading.hidden = true;
        hint.hidden = false;
        options.onReady?.();
        options.onChange?.();
    }

    // The point of the splat under a spot on the canvas, in CSS pixels, or null over nothing.
    let picker = null;
    cleanups.push(() => picker?.destroy());
    async function pointAt(camera, x, y) {
        const width = Math.max(1, Math.round(canvas.clientWidth * PICK_SCALE));
        const height = Math.max(1, Math.round(canvas.clientHeight * PICK_SCALE));
        picker ??= new pc.Picker(app, width, height, true);
        picker.resize(width, height);
        picker.prepare(camera.camera, app.scene, [app.scene.layers.getLayerById(pc.LAYERID_WORLD)]);
        const point = await picker.getWorldPointAsync(x * PICK_SCALE, y * PICK_SCALE);
        return point === null ? null : [point.x, point.y, point.z];
    }

    function bindInput(camera, place) {
        const pointers = new Map();
        const doubles = doubleTaps();
        let spread = 0;
        let lastPointer = 'mouse';
        const spreadOf = () => {
            const [a, b] = [...pointers.values()];
            return Math.hypot(a.x - b.x, a.y - b.y);
        };
        const firstInput = () => {
            hint.hidden = true;
        };
        // A double-click or double tap focuses on the point of the splat under it.
        const focusAt = async (clientX, clientY) => {
            if (settle() === 'borrowed') {
                return;
            }
            takeOver();
            const box = canvas.getBoundingClientRect();
            try {
                const point = await pointAt(camera, clientX - box.left, clientY - box.top);
                if (point !== null && !destroyed && settle() === 'controls') {
                    nav.focusOn(point);
                }
            } catch (error) {
                console.warn(`viewer: couldn't find the point to focus on: ${error}`);
            }
        };

        listen(canvas, 'pointerdown', (event) => {
            lastPointer = event.pointerType;
            container.focus({ preventScroll: true });
            firstInput();
            if (event.pointerType === 'mouse') {
                if (event.button === 0) {
                    nav.press(event.shiftKey);
                }
                // A right or middle drag pans, and so does a left one with Shift, which takes the
                // camera back from the tour.
                if (event.button !== 0 || event.shiftKey) {
                    takeOver();
                }
                if (event.button !== 0) {
                    return;
                }
            } else {
                doubles.down(event.pointerId, event.clientX, event.clientY, event.timeStamp);
            }
            canvas.setPointerCapture(event.pointerId);
            pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
            if (pointers.size === 2) {
                spread = spreadOf();
                takeOver();
            }
        });
        listen(canvas, 'pointermove', (event) => {
            doubles.move(event.pointerId, event.clientX, event.clientY);
            const last = pointers.get(event.pointerId);
            if (!last) {
                return;
            }
            const dx = event.clientX - last.x;
            const dy = event.clientY - last.y;
            last.x = event.clientX;
            last.y = event.clientY;
            const who = driver.current;
            if (who === 'tour' && pointers.size === 1) {
                tour.look(dx, dy, canvas.clientHeight, view.fov);
            } else if (who === 'borrowed') {
                if (pointers.size === 1) {
                    turn(view, dx, dy, canvas.clientHeight);
                } else if (pointers.size === 2) {
                    const now = spreadOf();
                    dolly(view, pinchLengths(now - spread, canvas.clientHeight));
                    spread = now;
                }
                place();
            }
        });
        const lift = (event) => {
            pointers.delete(event.pointerId);
            if (pointers.size === 2) {
                spread = spreadOf();
            }
        };
        listen(canvas, 'pointerup', (event) => {
            lift(event);
            if (event.pointerType !== 'mouse'
                && doubles.up(event.pointerId, event.clientX, event.clientY, event.timeStamp)) {
                focusAt(event.clientX, event.clientY);
            }
        });
        listen(canvas, 'pointercancel', (event) => {
            lift(event);
            doubles.cancel(event.pointerId);
        });
        listen(canvas, 'dblclick', (event) => {
            // A touch screen's double tap is found from its pointers, whatever the browser sends.
            if (lastPointer === 'mouse') {
                focusAt(event.clientX, event.clientY);
            }
        });
        listen(canvas, 'wheel', (event) => {
            event.preventDefault();
            firstInput();
            if (settle() === 'borrowed') {
                dolly(view, wheelLengths(event.deltaY, event.deltaMode, canvas.clientHeight));
                place();
                return;
            }
            takeOver();
        }, { passive: false });

        // The engine fires where the joysticks are, in client pixels, while they're held.
        const showStick = (side, values) => {
            const { base, knob } = joysticks[side];
            const spot = driver.current === 'controls'
                ? joystickSpot(values, container.getBoundingClientRect()) : null;
            base.hidden = spot === null;
            knob.hidden = spot === null;
            if (spot !== null) {
                base.style.transform = `translate(${spot.base[0]}px, ${spot.base[1]}px)`;
                knob.style.transform = `translate(${spot.knob[0]}px, ${spot.knob[1]}px)`;
            }
        };
        app.on('joystick:left', (bx, by, sx, sy) => showStick('left', [bx, by, sx, sy]));
        app.on('joystick:right', (bx, by, sx, sy) => showStick('right', [bx, by, sx, sy]));

        const held = new Set();
        listen(container, 'keydown', (event) => {
            if (event.altKey || event.ctrlKey || event.metaKey) {
                return;
            }
            // While the tour plays, the left and right arrows go to the previous and next stop,
            // and Esc ends it.
            if (tour !== null && tour.playing && (event.code === 'ArrowLeft' || event.code === 'ArrowRight' || event.key === 'Escape')) {
                event.preventDefault();
                if (event.key === 'Escape') {
                    takeOver();
                } else if (!event.repeat) {
                    fromBar(() => (event.code === 'ArrowLeft' ? tour.previous() : tour.next()))();
                }
                return;
            }
            // A focused button handles its own Space.
            if (event.code === 'Space' && !(event.target instanceof HTMLButtonElement)) {
                event.preventDefault();
                if (!event.repeat) {
                    togglePlay();
                }
                return;
            }
            if (MOVE_KEYS.has(event.code)) {
                event.preventDefault();
                takeOver();
                firstInput();
            }
            const direction = WALK_KEYS[event.code];
            if (direction) {
                held.add(direction);
            }
        });
        listen(container, 'keyup', (event) => {
            const direction = WALK_KEYS[event.code];
            if (direction) {
                held.delete(direction);
            }
        });
        listen(container, 'blur', () => held.clear());

        // The controls have already moved the camera this frame. The tour or a borrower puts it
        // where they want it instead, and otherwise view follows the controls.
        app.on('update', (dt) => {
            const step = Math.min(dt, 0.1);
            const who = settle();
            if (who === 'tour') {
                const ended = tour.step(step, view);
                place();
                if (ended) {
                    updatePlay();
                    settle();
                } else {
                    showTour();
                }
            } else if (who === 'borrowed') {
                walk(view, held, step);
                place();
            } else {
                nav.read();
            }
            haunt.update(step, view, canvas.clientWidth, canvas.clientHeight);
        });
    }

    start().catch((error) => {
        console.error(error);
        loading.hidden = true;
        show(error instanceof ViewerError ? error.message : "The 3D viewer stopped because of an error. Try reloading the page.");
    });

    if (options.staged) {
        container.classList.add('is-staged');
    }

    return {
        destroy() {
            destroyed = true;
            cleanups.forEach((cleanup) => cleanup());
            app?.destroy();
            app = null;
        },
        toggleTour: togglePlay,
        startTour() {
            if (tour === null) {
                return false;
            }
            if (!tour.playing) {
                togglePlay();
            }
            return tour.playing;
        },
        // The tour's stop now, as stops.js's state gives it, or null when it isn't playing.
        get tourState() {
            return tour?.state ?? null;
        },
        stopTour() {
            takeOver();
        },
        playGame() {
            if (smash === null) {
                return false;
            }
            smash.play();
            return true;
        },
        stopGame() {
            smash?.stop();
        },
        currentView() {
            return view === null ? null : { position: [...view.position], yaw: view.yaw, pitch: view.pitch };
        },
        goToView(target) {
            const checked = checkView(target);
            if (checked === null || view === null || nav === null || settle() === 'borrowed') {
                return false;
            }
            takeOver();
            view.position = [...checked.position];
            view.yaw = checked.yaw;
            view.pitch = checked.pitch;
            nav.attach();
            container.focus({ preventScroll: true });
            return true;
        },
        get touring() {
            return tour !== null && tour.playing;
        },
        get hasTour() {
            return tour !== null;
        },
        get hasGame() {
            return smash !== null;
        },
        get gameOn() {
            return smash?.active ?? false;
        },
    };
}
