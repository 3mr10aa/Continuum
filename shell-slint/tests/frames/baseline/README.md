# The frame the gate compares against

One frame, one drawing, one commit. `frame_diff.py` measures every new photograph of
`Overall_Plan.dwg` against this one and prints what moved between them: the region, the number of
pixels, a magnified crop with the baseline above and the new frame below, and the lines the app
said it drew.

Why it is in the repository and not an artifact: an artifact expires. A step that compares against
an artifact that is no longer there breaks months later, silently, and the gate it was part of
goes on passing. A file in the repository cannot expire, and its history says who changed it.

`baseline.json` names the run, the commit and the date the picture was taken. `frame_diff.py`
prints those beside the commit of the run it is comparing, so a baseline from an old commit is
visible as an old commit rather than as a difference with no cause.

**Updating it is a commit of its own**, and its message says what changed and why. The baseline is
a claim that the screen is right; replacing it silently is how a gate stops meaning anything, and
the history of this file is what makes that visible.

One baseline, not two. A second one means there are two cases, and then they are two cases with
two names, not one baseline with two pictures.
