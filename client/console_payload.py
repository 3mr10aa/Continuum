#!/usr/bin/env python3
"""console_payload.py - the .scr and LISP a console WorkItem runs.

The shape is fixed by the measured facts in the other account's brief (v4, 5.5):

  * The .scr holds setup and one load. A .scr cannot stop on error: every space
    is an Enter that feeds whatever prompt is live, so an error in one line is
    eaten as input by the next.
  * All logic sits in LISP, inside *error*, which writes FAIL:<step> on the way
    out. Not vl-catch-all-apply: that wrapper returned nothing for 62 seconds
    and the engine killed the job.
  * No MASSPROP. It is silent for 60 seconds from a script and the engine kills
    the job.
  * SAVEAS with FILEDIA at 0 is the save path, and the file on disk is the proof.
  * CLOSE is on the Core Console unsupported list, so nothing here closes the
    drawing.
  * The verdict is read from the marker file and the saved drawing. Never from
    stdout, and never from the engine's claim of success.
"""

import json
import os

SCR_TEMPLATE = """;; job.scr - setup only, then one load and one command.
;; Generated per job. Do not add logic here: a script file cannot stop on error.
(setvar "FILEDIA" 0)
(setvar "CMDDIA" 0)
(setvar "EXPERT" 5)
(if (findfile "job.lsp") (load "job.lsp") (princ "\\nFAIL:load-job.lsp-not-found"))
ADSKRUN
"""

LSP_TEMPLATE = r""";; job.lsp - generated for job {job_id}
;; Every step writes a marker. On any failure the handler writes FAIL:<step> and
;; END:0 and stops; the client reads the file, not stdout.

(defun adsk-marker (line / f)
  (setq f (open "aa_markers.log" "a"))
  (if f (progn (write-line line f) (close f)))
  (princ (strcat "\n" line))
  (princ)
)

(defun adsk-fail (step / )
  (adsk-marker (strcat "FAIL:" step))
  (adsk-marker "END:0")
  (setq *error* adsk-saved-error)
  (exit)
)

(defun adsk-handler (msg / )
  (adsk-marker (strcat "FAIL:unhandled:" (vl-princ-to-string msg)))
  (adsk-marker "END:0")
  (setq *error* adsk-saved-error)
  (princ (strcat "\nFAIL:unhandled:" (vl-princ-to-string msg)))
  (exit)
)

(defun c:ADSKRUN ( / ss box-ent )
  (setq adsk-saved-error *error*)
  (setq *error* adsk-handler)
  (adsk-marker "START:script")
  (adsk-marker (strcat "TAG:" "{job_id}"))

  ;; Step 1: a value that proves we are in a working drawing session.
  (if (not (setvar "FILEDIA" 0)) (adsk-fail "setvar-filedia"))
  (adsk-marker (strcat "DWGNAME:" (getvar "DWGNAME")))
  (adsk-marker (strcat "ACADVER:" (getvar "ACADVER")))

  ;; Step 2: the operation. A 100 x 100 x 100 box at the origin, the same shape
  ;; the other account's measured run used, so the geometry is comparable.
  (command "_.BOX" '(0.0 0.0 0.0) '(100.0 100.0 0.0) 100.0)
  (if (not (setq ss (ssget "_X" '((0 . "3DSOLID")))))
    (adsk-fail "no-solid-created")
  )
  (adsk-marker (strcat "SOLIDS:" (itoa (sslength ss))))

  ;; Step 3: entity count, so a reader can tell this ran on the input drawing
  ;; rather than on an empty template.
  (setq ss (ssget "_X"))
  (adsk-marker (strcat "ENTITIES:" (itoa (if ss (sslength ss) 0))))

  (adsk-marker "OK:script")

  ;; Step 4: save. FILEDIA is 0, so this is the console save path.
  (command "_.SAVEAS" "2018" "out.dwg")
  (if (not (findfile "out.dwg")) (adsk-fail "saveas-no-file"))
  (adsk-marker "END:1")
  (setq *error* adsk-saved-error)
  (princ)
)

(princ "\njob.lsp loaded")
(princ)
"""


def write_payload(outdir, job_id):
    """Write job.scr and job.lsp into outdir. Returns their paths."""
    os.makedirs(outdir, exist_ok=True)
    scr_path = os.path.join(outdir, "job.scr")
    lsp_path = os.path.join(outdir, "job.lsp")
    with open(scr_path, "w", encoding="ascii") as f:
        f.write(SCR_TEMPLATE)
    with open(lsp_path, "w", encoding="ascii") as f:
        f.write(LSP_TEMPLATE.format(job_id=job_id))
    return {"scr": scr_path, "lsp": lsp_path}


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    jid = sys.argv[2] if len(sys.argv) > 2 else "job-local"
    print(json.dumps(write_payload(out, jid), indent=2))
