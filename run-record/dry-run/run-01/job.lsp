;; job.lsp - generated for job job-85af44788b3d4f6a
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
  (adsk-marker (strcat "TAG:" "job-85af44788b3d4f6a"))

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
