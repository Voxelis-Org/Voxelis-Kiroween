// A public showcase entry's page: the viewer, filling the window. The page's <main id="stage">
// carries the entry's addresses in data attributes; see app/pages.py's stage_page.
import { ViewerError, viewerSources } from './params.js';
import { mountViewer } from './viewer.js';

const stage = document.getElementById('stage');
const viewer = document.createElement('div');
stage.append(viewer);
try {
    mountViewer(viewer, viewerSources(stage.dataset.splatUrl, stage.dataset.camerasUrl, location.href));
    viewer.focus({ preventScroll: true });
} catch (error) {
    const message = document.createElement('p');
    message.className = 'splat-viewer-status';
    message.textContent = error instanceof ViewerError ? error.message : String(error);
    viewer.replaceChildren(message);
}
