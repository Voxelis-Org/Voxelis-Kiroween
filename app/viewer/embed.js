// Starts the viewer inside another page, like the website's Result_Page: every element with a
// data-splat-url attribute becomes a viewer. data-cameras-url is optional, data-settings holds the
// viewer's settings as JSON, and data-use-view-url, on an owner's page, adds a "Use this view"
// button that saves where the camera is as the start view. A listing adds data-rooms, a JSON list
// of { name, view }, which become buttons that jump the camera to each room, and on its owner's
// page data-rooms-url, which adds a box to name the room the camera is in and save it. See
// README.md.
import { ViewerError, viewerSources } from './params.js';
import { mountViewer } from './viewer.js';

function readJson(text) {
    if (!text) {
        return null;
    }
    try {
        return JSON.parse(text);
    } catch {
        return null;
    }
}

function element(tag, className, text) {
    const made = document.createElement(tag);
    made.className = className;
    if (text !== undefined) {
        made.textContent = text;
    }
    return made;
}

// Posts JSON with the page's CSRF_Token, as the website's other scripts do. Gives { ok, data }.
async function post(url, body) {
    const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? '';
    const answer = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(body),
    });
    const data = await answer.json().catch(() => ({}));
    return { ok: answer.ok, data };
}

// The owner's "Use this view": saves the camera's position and direction as the start view.
function useViewTools(viewer, url) {
    const button = element('button', 'splat-viewer-use-view', 'Use this view');
    button.type = 'button';
    button.title = 'Save where the camera is now as the start view';
    const status = element('p', 'splat-viewer-use-view-status');
    status.setAttribute('role', 'status');
    button.addEventListener('click', async () => {
        const view = viewer.currentView();
        if (view === null) {
            status.textContent = 'Wait for the room to load first.';
            return;
        }
        button.disabled = true;
        try {
            const { ok, data } = await post(url, view);
            status.textContent = ok ? 'Saved. The public page starts here now.'
                : (data.message ?? "That didn't save. Reload the page and try again.");
        } catch {
            status.textContent = "That didn't save. Check the connection and try again.";
        } finally {
            button.disabled = false;
        }
    });
    return [button, status];
}

// A listing's rooms: one button per room, which puts the camera where its owner stood.
function roomButtons(viewer, rooms) {
    const list = element('nav', 'splat-viewer-rooms');
    list.setAttribute('aria-label', 'Rooms');
    list.append(element('span', 'splat-viewer-rooms-label', 'Jump to'));
    for (const room of rooms) {
        if (!room || typeof room.name !== 'string' || !room.view) {
            continue;
        }
        const button = element('button', 'splat-viewer-room', room.name);
        button.type = 'button';
        button.addEventListener('click', () => {
            for (const other of list.querySelectorAll('.splat-viewer-room')) {
                other.setAttribute('aria-pressed', String(other === button));
            }
            viewer.goToView(room.view);
        });
        button.setAttribute('aria-pressed', 'false');
        list.append(button);
    }
    return list;
}

// The listing owner's box: name the room the camera is in, and save it.
function roomTools(viewer, url) {
    const box = element('form', 'splat-viewer-room-add');
    const label = element('label', 'splat-viewer-room-add-label', 'Name the room the camera is in');
    const input = element('input', 'splat-viewer-room-name');
    input.id = 'room-name';
    label.htmlFor = input.id;
    input.maxLength = 120;
    input.placeholder = 'Kitchen';
    input.required = true;
    const button = element('button', 'splat-viewer-use-view', 'Save this room');
    button.type = 'submit';
    const status = element('p', 'splat-viewer-use-view-status');
    status.setAttribute('role', 'status');
    box.append(label, input, button, status);
    box.addEventListener('submit', async (event) => {
        event.preventDefault();
        const view = viewer.currentView();
        if (view === null) {
            status.textContent = 'Wait for the room to load first.';
            return;
        }
        button.disabled = true;
        try {
            const { ok, data } = await post(url, { name: input.value, view });
            if (ok) {
                status.textContent = `Saved ${data.name ?? 'the room'}. Reloading…`;
                location.reload();
                return;
            }
            status.textContent = data.message ?? "That didn't save. Reload the page and try again.";
        } catch {
            status.textContent = "That didn't save. Check the connection and try again.";
        }
        button.disabled = false;
    });
    return box;
}

for (const container of document.querySelectorAll('[data-splat-url]')) {
    try {
        const sources = viewerSources(container.dataset.splatUrl, container.dataset.camerasUrl, location.href);
        const viewer = mountViewer(container, sources, { settings: readJson(container.dataset.settings) });
        const after = [];
        const rooms = readJson(container.dataset.rooms);
        if (Array.isArray(rooms) && rooms.length > 0) {
            after.push(roomButtons(viewer, rooms));
        }
        if (container.dataset.roomsUrl) {
            after.push(roomTools(viewer, container.dataset.roomsUrl));
        }
        if (container.dataset.useViewUrl) {
            after.push(...useViewTools(viewer, container.dataset.useViewUrl));
        }
        container.after(...after);
    } catch (error) {
        const message = document.createElement('p');
        message.className = 'splat-viewer-status';
        message.textContent = error instanceof ViewerError ? error.message : String(error);
        container.replaceChildren(message);
    }
}
