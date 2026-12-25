# Transport caps, measured (not guessed)

Each number below was returned by the tool itself, on 25 December 2026.

| where | cap | how it was measured |
|---|---|---|
| Google Drive upload (`google-drive upload`) | **26,214,400 bytes** per file | uploading `core-page-full.bundle` (39,871,580 B) failed with `file exceeds 26214400 byte limit`; the same file went up in three parts of 14,000,000 / 14,000,000 / 11,871,580 B |
| message attachments (`agent_message send --attachments`) | **20,000,000 bytes total**, at most 10 files | the tool contract; a 39,871,580 B bundle cannot go in one message, so it was sent as three single-part messages |

Consequence for bundles: a full bundle of this repository is about 40 MB, so every delivery is
three parts of 14 MB, and every Drive archive is three files. The reassembly command belongs in
the report that carries them:

    cat <name>.part* > <name>.bundle && git clone <name>.bundle
