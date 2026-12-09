#!/usr/bin/env bash
# Assemble the Revit AppBundle zip from a fresh build. Nothing here is uploaded:
# it builds, stages the assemblies, hashes every file and writes the zip.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
NATIVE="$(dirname "$HERE")"
export DOTNET_ROOT="${DOTNET_ROOT:-$HOME/dotnet}"
export PATH="$DOTNET_ROOT:$PATH"
OUT="${1:-/downloads/AdskSceneRevit-appbundle.zip}"

(cd "$NATIVE/revit" && dotnet build -v q --nologo)

BIN="$NATIVE/revit/bin/Debug/net8.0-windows7.0"
BRIDGE="$(find "$HOME/.nuget/packages/autodesk.forge.designautomation.revit/2026.0.0" -name DesignAutomationBridge.dll | head -1)"

mkdir -p "$HERE/Contents"
cp "$BIN/AdskScene.Revit.dll" "$BIN/AdskScene.Contract.dll" "$BRIDGE" "$HERE/Contents/"

cd "$HERE"
( cd Contents && sha256sum AdskScene.Revit.dll AdskScene.Contract.dll DesignAutomationBridge.dll AdskScene.Revit.addin ) > Contents.sha256
{ cat Contents.sha256; sha256sum PackageContents.xml activity.json workitem.json README-for-add-in-line.md; } > SHA256SUMS.txt

rm -f "$OUT"
( cd "$HERE" && zip -q -r "$OUT" PackageContents.xml Contents activity.json workitem.json README-for-add-in-line.md SHA256SUMS.txt )
echo "zip: $OUT"
sha256sum "$OUT"
echo "--- per-file ---"
cat SHA256SUMS.txt
