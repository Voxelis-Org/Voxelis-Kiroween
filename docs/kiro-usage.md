# How Kiro shaped Voxelis

Voxelis uses Kiro's spec workflow to design and test each piece of the reconstruction pipeline and the website. The repository keeps those files in [`.kiro/`](../.kiro).

- **Specs.** The [camera solve spec](../.kiro/specs/cameras/) records the COLMAP inputs, outputs, and acceptance tests. The [website spec](../.kiro/specs/website/) applies the same approach to sign-in, upload, job limits, and result sharing.
- **Steering and skills.** The [testing steering](../.kiro/steering/testing.md) describes the CPU and GPU test split. The [COLMAP skill](../.kiro/skills/colmap-cli/SKILL.md) documents the command-line options used for pose solving, while the [PlayCanvas skill](../.kiro/skills/playcanvas-splats/SKILL.md) records the viewer's rendering and export constraints.
- **Showcase and game spec.** The [showcase and game spec](../.kiro/specs/showcase-and-game/) planned the last push before the 1 December freeze in one page each of requirements, design and tasks: the redirect from kiroween.voxelis.in into the app, the public showcase the owner curates, the full-window laptop viewer, the landing page, and Pumpkin smash as a template that a later chat fits to any scene with the [pumpkin smash steering](../.kiro/steering/pumpkin-smash.md).
- **Judging release spec.** The [judging release spec](../.kiro/specs/judging-release/) planned the last branch before judging, in one page each of requirements, design and tasks: the showcase viewer's three modes, a tour that walks from stop to stop and never replays the filming, Pumpkin smash fitted to the IMG_0653 room, and a sample video that judges can download or start a job with.
- **Hooks.** The [guard hook](../.kiro/hooks/guard.json) checks commands before execution, including commands that can launch paid AWS work. The [devlog hook](../.kiro/hooks/devlog.json) records completed development tasks.
- **Custom reviewer.** The [reviewer profile](../.kiro/agents/reviewer.md) is scoped to reading changes and running tests. The [devlog](devlog.md) records an early check of its permission boundaries.
- **Property tests.** The [website limit tests](../tests/test_website_limits.py) generate sequences of reservations to verify that spending counters stay bounded. The [handler tests](../tests/test_website_handler.py) generate signed-out requests to check that they cannot reach private routes or job files.

See the [project status](status.md) for the implementation and the work still open.
