const stage = document.querySelector('#demo-stage');
const play = document.querySelector('#demo-play');

play.hidden = false;

async function openDemo() {
    if (stage.getAttribute('aria-busy') === 'true' || stage.querySelector('.splat-viewer')) return;
    stage.setAttribute('aria-busy', 'true');
    play.disabled = true;

    try {
        const [{ mountViewer }, { viewerSources }] = await Promise.all([
            import('/viewer/viewer.js'),
            import('/viewer/params.js'),
        ]);
        const sources = viewerSources('/assets/lantern-room.ply', '/assets/lantern-room.json', location.href);
        const viewer = document.createElement('div');
        mountViewer(viewer, sources);
        stage.replaceChildren(viewer);
        viewer.focus({ preventScroll: true });
    } catch (error) {
        console.error(error);
        play.disabled = false;
        play.setAttribute('aria-label', 'Retry opening the 3D viewer');
        play.textContent = 'Retry';
        const status = document.createElement('p');
        status.className = 'js-message';
        status.setAttribute('role', 'alert');
        status.textContent = 'Could not start the viewer. Try again.';
        stage.querySelector('.js-message')?.remove();
        stage.append(status);
    } finally {
        stage.removeAttribute('aria-busy');
    }
}

play.addEventListener('click', openDemo);
document.querySelector('[data-open-demo]').addEventListener('click', openDemo);
