# Third-party sources

This project is licensed under the GNU General Public License, version 3 or any later version (see LICENSE). This file records every
third-party source we have read or used, its licence as read at the commit, and what the licence allows us to do
with it now that the project is GPL-3.0.

Two rules. Read the licence's scope, not its headline. And read the version clause, because that is what decides
compatibility: GPL-2.0-only cannot enter a GPL-3.0 work, while GPL-2.0-or-later, GPL-3.0, AGPL-3.0, LGPL-2.1-or-later,
LGPL-3.0, MPL-2.0 and Apache-2.0 can.

Role column: **shipped** means it goes inside the application Amr installs. **dev-only** means it is an instrument
used here to check our work and is never required on his machine. **not used** means recorded, not taken.

## A. Inside the shipped application

| # | Component | What ships | Version / identity | Licence | Copyright line | Where the licence is read from |
|---|-----------|-----------|--------------------|---------|----------------|--------------------------------|
| S1 | whisper.cpp runner | `voice\whisper-cli.exe` with `whisper.dll`, `ggml.dll`, `ggml-base.dll` and the `ggml-cpu-*.dll` family: the program the engine calls to turn a WAV into text | ggml-org/whisper.cpp release b5907, x64 Windows build | MIT | Copyright (c) 2023-2026 The ggml authors | `LICENSE` at the root of ggml-org/whisper.cpp: "MIT License", first line of the copyright block |
| S2 | Whisper large-v3-turbo, q5_0 quantised | `models\ggml-large-v3-turbo-q5_0-394221709cd5.bin`, 574,041,195 bytes, sha256 394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2: the speech model itself | OpenAI Whisper large-v3-turbo weights, converted to ggml and quantised by the ggml authors; file `ggml-large-v3-turbo-q5_0.bin` in ggerganov/whisper.cpp, shipped here under a name that carries the first 12 hex of its sha256 | MIT | The model card at openai/whisper-large-v3-turbo states `license: mit`; the conversion is distributed in ggerganov/whisper.cpp, whose card states `license: mit`, and the conversion code itself carries "Copyright (c) 2023-2026 The ggml authors" | Hugging Face model card metadata for both repositories, read 15 Dec 2026 |
| S3 | rvt (rvt-rs Python bindings) | The `rvt` extension module the engine calls to read a `.rvt`/`.rfa`: the wheel's `rvt/_rvt.abi3.so` / `rvt\_rvt.pyd` | rvt 0.30.0, `cp38-abi3-win_amd64` (PyPI), abi3 so one wheel covers Python 3.8 to 3.12; it ships in `engine/continuum_mcp/_vendor/wheels/` with its sha256 in `WHEELS.json`. A Linux machine installs the same version from `engine/requirements-optional.txt` instead of carrying a wheel the app never loads | Apache-2.0 | Copyright 2026 Griffin Long (NOTICE) | `LICENSE` at the root of DrunkOnJava/rvt-rs: "Apache License / Version 2.0, January 2004"; the copyright line is in its `NOTICE` |

S3 is the direct Revit reader. It is not a viewer: it decodes the file's element table and
writes an IFC4 export of it, and the engine reads geometry out of that export. It ships
because relying on an installed Revit to read a Revit file is what kept failing: a file that
asks for an upgrade and then fails to open cannot be read by Revit at all, while this reader
opens it without Revit, without a network, and in seconds.

Apache-2.0 section 4(d) travels with it: the upstream `NOTICE` names the copyright holder and
carries its own trademark and attribution section, and that text must ship beside the wheel
wherever the wheel goes. `NOTICE` at the root of this repository carries the attribution line.

| S3 | GNU LibreDWG's `dwg2dxf` | `dwg\dwg2dxf.exe` with `libredwg-0.dll`, `libiconv-2.dll`, `libpcre2-8-0.dll` and `libpcre2-16-0.dll`: the converter that turns a DWG into the DXF the reader draws | LibreDWG 0.15.9622, the official Windows x64 release `libredwg-0.15.9622-win64.zip`, archive sha256 `3b80d3d3f1c000fa8d134eb7a360e5303a8519bcc2c7a82431a82e4bc09e069d`; each shipped file's own sha256 is in `dwg\PROVENANCE.txt` | GPL-3.0-or-later | Copyright (C) the LibreDWG authors, GNU Project | `COPYING` at the root of LibreDWG/libredwg, which is the GPL version 3 text and ships in the payload as `dwg\COPYING`; the tree states "GNU LibreDWG is free software; you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version." |
| S5 | Microsoft Visual C++ runtime | `shell\msvcp140.dll`, `shell\vcruntime140.dll`, `shell\vcruntime140_1.dll`: the C++ runtime the interface's own binary loads, copied beside it by the build so the app starts on a machine that has never had Visual Studio | The x64 runtime that ships with Visual Studio 2022's redistributable, as the files name themselves | Microsoft Software License Terms for the Microsoft Visual C++ Redistributable (redistributable with an application) | Copyright (C) Microsoft Corporation | The licence is Microsoft's own and is not reproduced here; the terms travel with the redistributable at https://learn.microsoft.com/visualstudio/releases/2022/redistribution |
| S4 | llama.cpp's `llama-server` | `llama\b13269\llama-server.exe` with `llama-server-impl.dll`, `llama-common.dll`, `llama.dll`, `mtmd.dll`, `ggml.dll`, `ggml-base.dll`, the 14 `ggml-cpu-*.dll` kernels and `libomp.dll`: the runtime the engine starts on loopback to answer with a local model when there is no key and no network | ggml-org/llama.cpp release b13269, `llama-b13269-bin-win-cpu-x64.zip`, 27,236,400 bytes, archive sha256 `a3e2427a5b3ad338328836e5a1567b3b93a0ac03a80551a3dc129255c45e5a8a`; each shipped file's own sha256 is in `llama\b13269\PROVENANCE.txt` | MIT, **and** the OpenMP runtime beside it is LLVM: Apache-2.0 WITH LLVM-exception (two licences, both permissive, both named here so neither has to be discovered in a DLL's folder) | llama.cpp: "Copyright (c) 2023-2026 The ggml authors"; `libomp.dll`: "Copyright (c) 2003-2025 University of Illinois at Urbana-Champaign" under the LLVM licence | llama.cpp: `LICENSE` at the root of ggml-org/llama.cpp, "MIT License". LLVM: the licence text for `libomp.dll` ships inside the payload as `llama\b13269\LICENSE-LLVM-OpenMP`, and it is the Apache License 2.0 with the LLVM exception text, not a bare Apache header |

S1, S2 and S4 are MIT. S4 also carries a second licence: the OpenMP runtime beside it, `libomp.dll`,
is LLVM's Apache-2.0 WITH LLVM-exception, and its text ships in the same folder as `LICENSE-LLVM-OpenMP`.
All three enter a GPL-3.0 work without a condition beyond keeping the notice: the
notices are in `NOTICE`, the whole file is installed beside the program and shown by the
installer before it writes anything.

S3 is GPL-3.0-or-later, the same licence as this program, so it combines with no condition
beyond the ones we already carry: the licence text ships beside the binary as `dwg\COPYING`,
the offer of the corresponding source ships as `dwg\SOURCE-OFFER.txt` (version, tag, and the
exact archive that matches the binary), the version and the hash of every shipped file are in
`dwg\PROVENANCE.txt`, and `NOTICE` names the component. It is the only GPL-3 component inside
the payload that is not ours; the rest of section A is permissive.

Everything else that ships is in section F: the Python runtime, the 50 Python packages, the
native libraries, the two Rust interfaces and the installer engine, each with the version and
the licence its own package states.

Every entry here must also appear in section F once the build inventory lands.

## B. Development-only instruments

| # | Project | URL | Commit | Licence | Copyright line | What we take |
|---|---------|-----|--------|---------|----------------|--------------|
| 1 | ezdxf | https://github.com/mozman/ezdxf | aa64a27b38efce32af0a696d817efce61eb3e516 | MIT | Copyright (c) 2020 Manfred Moitzi | The DXF side of the DWG/DXF pair check. Never installed on his machine. |
| 2 | ACadSharp | https://github.com/DomCR/ACadSharp | 8389f74c9fb32f15ff789496ad41421012afed6b | MIT | Copyright (c) 2021 Albert Domenech | Independent DWG reader for the pair check, and the 55-type entity coverage checklist generated from it. |
| 3 | netDxf | https://github.com/haplokuon/netDxf | 2023-10-11 push | MIT | Copyright (c) 2019-2023 Daniel Carvajal (haplokuon@gmail.com) | DXF write side, if we emit a drawing. |

## C. Now allowed, because the project is GPL-3.0

| # | Project | URL | Licence and the line it was read from | Copyright line | What it gives us | What it takes |
|---|---------|-----|--------------------------------------|----------------|------------------|---------------|
| 4 | LibreDWG | https://github.com/LibreDWG/libredwg | GPL-3.0-or-later. COPYING line 639: "either version 3 of the License, or (at your option) any later version" | Copyright (C) 2009-2026 LibreDWG contributors | A complete DWG reader, every format version, the one the drawing lane already trusted as an outside check | Build it (autotools or CMake), wrap it behind our reader interface, ship its source and this licence with the product |
| 5 | QCAD | https://github.com/qcad/qcad | GPL-3.0 with optional exceptions. LICENSE.txt: "distributed under GPL version 3 with optional exceptions" | Copyright (C) RibbonSoft GmbH and contributors | A mature DXF engine and a second reading of the format | Read gpl-3.0-exceptions.txt before taking any file; the exceptions restrict some uses |
| 6 | FreeCAD | https://github.com/FreeCAD/FreeCAD | LGPL-2.1-or-later. src/App/Application.cpp lines 9-10: "either version 2.1 of the License, or (at your option) any later version" | Copyright (C) 2001-2026 FreeCAD contributors | A geometry kernel, an IFC reader, and importers for DXF and DWG | Heavy: a full application to vendor or drive as a process |
| 7 | BIMserver | https://github.com/opensourceBIM/BIMserver | AGPL-3.0. LICENSE line 2: "Version 3, 19 November 2007" | Copyright (C) BIMserver contributors | An IFC model server with revision history | AGPL section 13 allows the combination, but the network-use obligation travels with its parts |
| 8 | xeokit-sdk | https://github.com/xeokit/xeokit-sdk | AGPL-3.0. LICENSE line 2 | Copyright (C) 2026 xeokit contributors | A fast IFC and BIM web viewer | Same AGPL caveat |
| 9 | OpenConstructionERP | https://github.com/datadrivenconstruction/OpenConstructionERP | AGPL-3.0. LICENSE line 2 | Copyright (C) Artem Boiko / DataDrivenConstruction.io | A takeoff and cost engine | Same AGPL caveat |
| 10 | open-pdf-studio | https://github.com/OpenAEC-Foundation/open-pdf-studio | LGPL-3.0. LICENSE.md line 1: "GNU LESSER GENERAL PUBLIC LICENSE Version 3" | Copyright (C) OpenAEC Foundation | Markup and measurement on drawing PDFs | LGPL-3.0 is GPL-3.0 by construction: keep its notices, allow relinking |
| 11 | ifc-lite | https://github.com/LTplus-AG/ifc-lite | MPL-2.0 | Copyright (C) LTplus AG | A small, fast IFC parser with a WebGPU viewer | Files stay MPL; modifications to their files are published |
| 12 | engine_web-ifc | https://github.com/ThatOpen/engine_web-ifc | MPL-2.0 | Copyright (C) That Open Company | Fast IFC reading and writing in JavaScript | Same file-level rule |
| 13 | mlightcad | https://github.com/mlightcad/mlightcad | Viewer MIT, DWG path GPL-3.0 (@mlightcad/libredwg-converter) | Copyright (c) 2026 mlightcad | A third DWG implementation in TypeScript and a browser viewer | Both halves are now compatible; its own docs still recommend the commercial parser for closed products |
| 14 | llamafile | https://github.com/mozilla-ai/llamafile | Apache-2.0. LICENSE line 1: "The Apache 2.0 License" | Copyright 2023 Mozilla Foundation | A single-file local model runner | Apache-2.0 into GPL-3.0 is one-way compatible |
| 15 | lytenyte | https://github.com/1771-Technologies/lytenyte | Core packages Apache-2.0, PRO packages proprietary. LICENSE: "Core Packages: Licensed under the Apache License 2.0" | Copyright 2026 1771 Technologies Ltd. | A zero-dependency React data grid for the large-list screens | Core only. The PRO packages are commercial and stay out. |

## D. Still impossible

| # | Project | URL | Licence | Why it still cannot be used | What it would have given us |
|---|---------|-----|---------|------------------------------|------------------------------|
| 16 | LibreCAD | https://github.com/LibreCAD/LibreCAD | GPL-2.0-only. LICENSE line 4: "GNU General Public License version 2 (GPLv2) as published by the Free Software Foundation", and the source header repeats it with no "or later" | GPL-2.0-only cannot be combined into a GPL-3.0 work. This is the one whole-application copyleft that the licence change does not unlock | A 2D CAD editor with DXF read and write |
| 17 | XbimEssentials | https://github.com/xBimTeam/XbimEssentials | CDDL-1.0 | The CDDL is free but not GPL-compatible, and this is version 1.0, which has no secondary-licence route | A mature IFC toolkit in .NET, the same runtime as the add-in |
| 18 | handsontable | https://github.com/handsontable/handsontable | Non-commercial | Cannot be used in software he gives away | A spreadsheet-grade grid |
| 19 | cad2data-Revit-IFC-DWG | https://github.com/datadrivenconstruction/cad2data-Revit-IFC-DWG | MIT for workflows, ddc-tools, notebooks, scripts and docs only; converters are proprietary, non-commercial (EULA, effective 2026-10-20) | The converters cannot ship in a product he distributes | DWG to DXF and SVG, RVT to IFC and GLB reference conversions |
| 20 | hasp | https://github.com/gethasp/hasp | Fair Core License 1.0 with an Apache-2.0 future licence | Not open source today. It becomes Apache-2.0, and therefore compatible, on the second anniversary of its release | A local secrets broker for agent workflows |
| 21 | vault | https://github.com/hashicorp/vault | BUSL-1.1 | Not open source | Lease-based credential issuing |

## E. Ideas taken, no code copied

| # | Project | URL | Licence | Copyright line | What we took |
|---|---------|-----|---------|----------------|--------------|
| 22 | agent-vault | https://github.com/Infisical/agent-vault | MIT except anything under ee/ | Copyright (c) 2022 Infisical Inc. | A key is bound to a destination rule; the credential is injected on the way out. |
| 23 | keywhiz | https://github.com/square/keywhiz | Apache-2.0 | Copyright (C) 2015 Square, Inc. | Secret series with numbered versions and a current pointer. |
| 24 | pool-anything | https://github.com/Parithosh-Varma/pool-anything | Apache-2.0 | Copyright 2026 Parithosh Varma | Key state as cooldown_until plus consecutive failures, with capped doubling backoff. |
| 25 | vahta | https://github.com/vahta-team/vahta | Apache-2.0 | Copyright 2026 key-amnesia contributors | A guard process holds the plaintext; the caller never does. |
| 26 | NVIDIA llm-router | https://github.com/NVIDIA-AI-Blueprints/llm-router | Apache-2.0 | Copyright (c) 2025, NVIDIA CORPORATION & AFFILIATES | Cheapest model that clears its own confidence threshold. |
| 27 | semantic-router | https://github.com/vllm-project/semantic-router | Apache-2.0 | Copyright 2025 vLLM Semantic Router. | One decision record per request with a per-attempt outcomes array. |
| 28 | olla | https://github.com/thushan/olla | Apache-2.0 | Copyright (c) 2016-2025 Thushan Fernando, Jason Wright and contributors | Endpoint state machine with a legal-transition table. |
| 29 | yolorouter | https://github.com/yolorouter/yolorouter | Apache-2.0 | Copyright 2026 The Yolorouter Authors | One decision table from fact to loop, status, circuit, budget and settle. |
| 30 | Polly | https://github.com/App-vNext/Polly | BSD-3-Clause | Copyright (c) 2015-2025, App vNext | Manual isolation kept apart from a tripped breaker. |
| 31 | revogrid | https://github.com/revolist/revogrid | MIT | Copyright (c) 2024 Revolist OU | Visible rows as a derived index list. |
| 32 | Rapid-MLX | https://github.com/raullenchai/Rapid-MLX | Apache-2.0 | Copyright 2025-2026 the Rapid-MLX contributors | Liveness and readiness are different answers. |
| 33 | OmniCAD-Skill | https://github.com/Haruhi764/OmniCAD-Skill | MIT | Copyright (c) 2026 OmniCAD-Skill contributors | A drafting QA checklist for DXF output. |
| 34 | file-viewer | https://github.com/flyfish-dev/file-viewer | Apache-2.0 | No copyright line stated; Apache-2.0 with no NOTICE file | A browser CAD preview path worth reading. |

## F. Packages distributed in the build

The inventory is taken from the shipped installer of 0.3.3 and is being folded in here. What it
found, in summary, so this file does not read as if the shipped side were empty:

- Python 3.12.10 embeddable runtime, PSF-2.0: `py\python.exe`, `py\pythonw.exe`, `py\python3.dll`
  and `py\python312.dll`. `py\LICENSE.txt` ships - the archive's own file, unedited. It also
  carries OpenSSL 3 (`py\libcrypto-3.dll`, `py\libssl-3.dll`, Apache-2.0), SQLite
  (`py\sqlite3.dll`, public domain), libffi (`py\libffi-8.dll`, MIT), expat (MIT), Unicode data
  (Unicode-3.0) and mpdecimal (BSD-2), and its own licence file names only the PSF terms, libffi
  and bzip2. OpenSSL's Apache-2.0 text is the one with a written obligation to travel, and since
  28 December it does: the build copies `LICENSES/Apache-2.0.txt` into the payload as
  `py\LICENSE-OpenSSL.txt`.
- pywin32 312, PSF-2.0: `py\pywintypes312.dll`, copied beside `python.exe` so the DLL search
  finds it, and shipped a second time inside the wheel at
  `py\Lib\site-packages\pywin32_system32\pywintypes312.dll`. Pinned in
  `engine/requirements-lock-win.txt` as `pywin32==312 ; sys_platform == "win32"`, because a lock
  generated on Linux cannot see a Windows-only requirement.
- ONNX Runtime 1.20.1, MIT: `voice\metro\onnxruntime.dll`, the package's own
  `runtimes\win-x64\native` file, unmodified, pinned by sha256 in the voice step.
- 50 Python packages from `engine/requirements-lock-win.txt`. All permissive except certifi and fqdn,
  which are MPL-2.0 (file-level, unmodified, notices ship in their `dist-info`). Every one of the 50
  ships its licence text.
- One Rust interface ships: `continuum-ui.exe` (Slint). Its `shell-slint/Cargo.lock` resolves 576
  packages (527 distinct crate names; the rest are second versions of the same name), all permissive
  except the Slint family, which is why the project is GPL-3.0. The Windows build compiles the
  packages that apply to Windows, so 576 is what the lock names rather than what ends up in the
  binary. The earlier interface (`continuum-shell.exe`, iced, 540 packages in `shell/Cargo.lock`) is
  still in the source repository but is no longer built into or shipped with this installer, so it is
  not part of this list. No crate licence text ships: the binary is stripped and there is no LICENSES
  folder.
- Inno Setup 6.7.0 as the installer engine, and the three MSVC runtime DLLs beside the exe.

The full table, package by package with version and copyright line, is attached to the installer
lane's report and lands here next.

## F1. Provider marks on the keys page

The keys page draws each provider's own mark. The files came from **models.dev**, sent as a package
of 349 SVGs on 17 December 2026, and they are the providers' own marks: trademarks of their owners,
not licensed assets. No licence is claimed for them and they are not described as open or free to
reuse. Where a provider has no usable mark - 104 of them - the page draws the provider's initial on a
colour derived from its id, and `shell-slint/assets/providers/SOURCES.json` names every one of them
and every file that was rejected with the reason.

## F2. The geometry kernel shipped in the payload

Sculta, the pure-Rust polyhedral modeller behind «اعمل سوليد», is a separate program rather than a
library, so no kernel code is linked into this tree. The build ships upstream's own release artifact,
unmodified:

- **Sculta v0.4.7**, GPL-3.0-or-later. Upstream: https://github.com/wrong-nebula/sculta
- Commit `72f85d57e766fcaab7cf7d23e638c77cd653566a`, asset `sculta-windows-x86_64.zip`,
  sha256 `e3219806d314595138a8cba5ab9cbee6c8dc3f2d212ceaa5bbff75808eb30eea`.
- Installed at `{app}\sculta\sculta.exe` and `{app}\sculta\sculta-mcp.exe` - both are upstream's
  files, expanded from the one archive - with upstream's `LICENSE` beside them and `SOURCE.md`
  naming the version, the commit, the asset and its digest.
- The corresponding source is the upstream repository at that tag. Because the binary is upstream's
  artifact with no modification, there is no diff to publish; if that ever changes, the diff ships
  with this file and `native/sculta/SOURCE.md` says where.
- The About page names the kernel, its version and its licence, and carries a control that opens the
  upstream repository.

## F3. The Arabic engine in the payload

Metro, the Arabic speech engine, is built from this repository's own source in `native/metro`
(`ctc.cpp`, `mel.cpp`, `mel_main.cpp`, `main.cpp`) and ships as `voice\metro\metro.exe`. It is
first-party: it carries this program's licence, and `NOTICE` names it because every binary in the
payload is named there.

What it loads and reads beside itself: `voice\metro\onnxruntime.dll` (ONNX Runtime 1.20.1, MIT,
section F), the weights `voice\metro\metro_fp16.onnx` (2,766,617 bytes, sha256
`956c95f5ae74c03448852e6a492fe14f8f61f7eea5585a029d19955a09bb5c2f`) and `metro_fp16.data`
(169,554,448 bytes, sha256 `fdeb7845a2c146d3234680ed969abb0b69b97fcbc78695b555a2855c4f8a93cc`),
fetched from this repository's own `voice-bundle-0.4.2` release by hash and checked against those
numbers by the build.

The weights' upstream provenance and licence are **not recorded in this tree yet**. That is a gap
in this file, not a permission: a row naming the source model, its card and its licence is owed
before the next release, and it is written down here rather than left to be discovered.

## G. Corrections this file has made to itself

1. cad2data was recorded as MIT. Its LICENSE headline says MIT and its scope excludes the converters, which are
   proprietary and non-commercial. Corrected.
2. llamafile and lytenyte were recorded as having no licence at the root. Both were fetched from the wrong default
   branch. llamafile is Apache-2.0; lytenyte's core is Apache-2.0 and only its PRO packages are commercial. Corrected.
3. LibreDWG's use in the drawing lane was an open question. It was resolved clean: no .wasm, no tarball, no manifest
   entry, nothing in the tree or the installer, a downloaded tool run outside the tree with the network unshared.

## H. Sweep 24 December 2026: candidates read, nothing taken

Read through the GitHub API on 24 December 2026; the "last push" and star columns are that day's values and will drift. No code
was copied from any row here. The decision column is the only thing that governs: `code reused` only where a row above already
ships it, `idea credited` where the idea is ours to write from scratch, `not used` otherwise. A project with no licence row has no
licence to read, so nothing may be taken from it at all, not even an idea attributed to it.

| # | Project | Licence as read | Last push | Stars | What it is | Decision |
|---|---------|-----------------|-----------|-------|------------|----------|
| H1 | mozman/ezdxf | MIT | 2026-12-24 | 1,600 | Python DXF reader/writer; DWG only through ODA's own converter | not used |
| H2 | LibreCAD/libdxfrw | GPL-2.0-or-later | 2026-12-22 | 297 | C++17 DXF and DWG, ships `dwg2dxf`, keeps a raw carrier for what it cannot decode | **idea credited**: a record the reader does not understand is kept raw and counted, never dropped. No code taken |
| H3 | mozman/dxfgrabber | none stated, repository archived | 2020-01-01 | 71 | Its own README: "Outdated DXF reader, please switch to ezdxf (UNMAINTAINED)" | not used |
| H4 | gdsestimating/dxf-parser | MIT | 2024-06-20 | 565 | JavaScript DXF parser | not used |
| H5 | art-programmer/FloorplanTransformation | MIT | 2022-06-21 | 694 | Raster-to-Vector (ICCV 2017): image to wall graph | not used: raster input, our drawings arrive as vector |
| H6 | pjm4github/FloorPlanner | MIT | 2026-12-21 | 6 | PyQt6 floor-plan editor with walls, doors, windows and room detection | not used |
| H7 | aec-platform/roomgraph | MIT | 2026-08-10 | 4 | Vector floor-plan PDF to rooms, openings and an adjacency graph | not used: PDF input |
| H8 | pimenoffd/floor-plan-vectorizer | **none stated** | 2025-12-18 | 3 | Deep-learning vectoriser for plan images | nothing may be taken |
| H9 | Uvi-labs/DrawLift | **none stated** | 2026-11-16 | 1 | PDF drawings to editable 2D | nothing may be taken |
| H10 | jesusbill/ifc2ca | LGPL-3.0 | 2026-12-20 | 14 | IFC to Code_Aster | not used |
| H11 | mlaura1996/OpenBIMtoFEM | MIT | 2025-01-17 | 17 | IFC to FEM in an open stack | not used |
| H12 | brunopostle/ifc_structural_mechanics | GPL-3.0 | 2026-12-24 | 3 | IFC structural analysis through Gmsh and CalculiX | not used |
| H13 | idaholab/bim2fem | LGPL-3.0 | 2026-06-18 | 2 | BIM models to FEM | not used |
| H14 | Son012375/opensees-kds-bim-pipeline | MIT | 2026-07-02 | 2 | IFC to loads to OpenSeesPy | not used |
| H15 | brunozilli/structDXF | GPL-3.0 | 2026-07-01 | 2 | DXF to a PyNite 2D frame with Eurocode checks: the only candidate that starts from our own input | not used |
| H16 | BsmYksln/CAD2Sees | AGPL-3.0 | 2026-02-13 | 11 | CAD to reinforcement analysis | not used: AGPL-3.0 cannot enter a GPL-3.0 work |
| H17 | veselovich/EZstruct | GPL-3.0 | 2024-07-10 | 5 | Static calculator reading CAD files | not used |
| H18 | ogunc/opensees-studio | AGPL-3.0 | 2026-12-22 | 13 | OpenSees with a GUI | not used: AGPL-3.0 cannot enter a GPL-3.0 work |

The three rows that matter to the work in hand are H2 (the raw carrier), H1 (the only candidate that reads DXF natively, MIT, and
its audit model) and H15 (the only DXF-first structural converter). All three are recorded as ideas; none of their code is in this tree.
