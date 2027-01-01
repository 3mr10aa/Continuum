"""The numbers the two halves of the app have to agree on, written once.

The shell decides what a message may carry before it builds the request, and the engine decides
again when the request arrives. Those were two constants in two languages with the same value
and nothing tying them together: 8 * 1024 * 1024 in http_api.py and in files.rs, until one of
them moved to 6 MB and the other did not, and a 7 MB video passed one door and was refused at
the other.

So the number lives here, in the engine, and `native/tools/gen-attachment-limit.py` writes the
Rust constant from it. `engine/tests/test_one_attachment_limit.py` runs that generator in check
mode, so a change to this file without regenerating fails the suite instead of drifting.
"""

# What one message carries, in the file's own bytes.
#
# The engine receives base64, three bytes of payload for every four of file, so 6 MB of file is
# 8 MB on the wire. The person is told 6 MB because that is the number they can check against a
# file on their disk; "8 MB" of encoded text is a number nobody can check against anything.
MAX_ATTACHMENT_BYTES = 6 * 1024 * 1024
