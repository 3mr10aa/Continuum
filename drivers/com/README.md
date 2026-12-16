# drivers/com/ - AutoCAD and Civil 3D over COM

This directory is where the SDK-free route lives. A separate process attaches to AutoCAD through the ActiveX
Automation object model (the Application object, the Documents collection, Open, SendCommand, Save, the Layout and
Plot objects) and to Civil 3D through its own COM root, `AeccXUiLand.AeccApplication`. Nothing here references a
managed AutoCAD or Civil 3D assembly at build time, so nothing here needs the bridge exception.

Four facts about this route, recorded before anyone discovers them in production:

1. **Windows only.** COM automation exists on no other platform.
2. **AutoCAD must be running or launchable.** This drives a live session, not a file.
3. **AutoCAD LT does not work.** LT has no automation interface; the route needs full AutoCAD.
4. **It is slower than in-process.** Every call crosses a process boundary, so the design should batch: one attach,
   many operations, one detach.

Stage 2 status: the design and one working end-to-end command come before anything replaces `native/autocad/` or
`native/civil3d/`, which stay untouched until then.
