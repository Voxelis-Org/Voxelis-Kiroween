// Starts the viewer inside another page, like the website's Result_Page: every element with a
// data-splat-url attribute becomes a viewer. data-cameras-url is optional, data-settings holds a
// showcase entry's settings as JSON, and data-use-view-url, on a showcase owner's page, adds a
// "Use this view" button that saves where the camera is as the entry's start view. See README.md.
import { ViewerError, viewerSources } from './params.js';
import { mountViewer } from './viewer.js';

function readSettings(text) {
    if (!text) {
        return null;
    }
    try {
        return JSON.parse(text);
    } catch {
        return null;
    }
}

// The owner's "Use this view": posts the camera's position and direction with the page's
// CSRF_Token, as the website's other scripts do.
function addUseView(container, viewer, url) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'splat-viewer-use-view';
    button.textContent = 'Use this view';
    button.title = 'Save where the camera is now as this showcase entry\'s start view';
    const status = document.createElement('p');
    status.className = 'splat-viewer-use-view-status';
    status.setAttribute('role', 'status');
    button.addEventListener('click', async () => {
        const view = viewer.currentView();
        if (view === null) {
            status.textContent = 'Wait for the room to load first.';
            return;
        }
        const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? '';
        button.disabled = true;
        try {
            const answer = await fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
                body: JSON.stringify(view),
            });
            const data = await answer.json().catch(() => ({}));
            status.textContent = answer.ok ? 'Saved. The public page starts here now.'
                : (data.message ?? "That didn't save. Reload the page and try again.");
        } catch {
            status.textContent = "That didn't save. Check the connection and try again.";
        } finally {
            button.disabled = false;
        }
    });
    container.after(button, status);
}

for (const container of document.querySelectorAll('[data-splat-url]')) {
    try {
        const sources = viewerSources(container.dataset.splatUrl, container.dataset.camerasUrl, location.href);
        const viewer = mountViewer(container, sources, { settings: readSettings(container.dataset.settings) });
        if (container.dataset.useViewUrl) {
            addUseView(container, viewer, container.dataset.useViewUrl);
        }
    } catch (error) {
        const message = document.createElement('p');
        message.className = 'splat-viewer-status';
        message.textContent = error instanceof ViewerError ? error.message : String(error);
        container.replaceChildren(message);
    }
}
