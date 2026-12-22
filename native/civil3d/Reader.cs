// Civil 3D native entry point. This is the C#/.NET side of Civil 3D: the
//
// AeccDbMgd object model that only exists inside Civil 3D. It is not the
// LandXML reader in civil3d-reader/ (LandXML is the format Civil 3D exports;
// this reads the drawing itself).
//
// Fixed signature the registry calls:  Scene Read(string path)
//
// Status: NOT VERIFIED - compiled against the product's own assemblies and never
// run inside the product. Nothing in this repository may describe it as a reader
// that works; the proof that would lift this tag is a run inside the product,
// with the artefact kept.
//
// State: COMPILED against AeccDbMgd.dll / AecBaseMgd.dll for Civil 3D 2026
// (NuGet packages Civil3D.NET 13.8.1516 and AutoCAD.NET.Model/Core 25.1.1,
// third-party repackagings of the Autodesk assemblies; the assemblies are
// Autodesk's). NEVER RUN: Civil 3D is not installed here.
//
// When Civil 3D is not present, Read throws ProductNotInstalledException
// naming AeccDbMgd. It never returns an empty scene.

using System;
using System.Collections.Generic;
using AdskScene;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.Civil.ApplicationServices;
using Autodesk.Civil.DatabaseServices;

namespace AdskScene.Civil3D
{
    public sealed class Reader : ISceneReader
    {
        public const string ProductName = "Civil 3D";

        public static readonly string[] Assemblies = { "accoremgd", "acdbmgd", "AecBaseMgd", "AeccDbMgd" };

        public static string Check()
        {
            try
            {
                string missing = Availability.FindMissing(Assemblies);
                if (missing != null) return missing;

                // The assemblies being present is not the product being here: the
                // reference assemblies are redistributable, the host is not. Ask the
                // host for its document manager and let the failure name the reason.
                var dm = AcApp.DocumentManager;
                if (dm == null) return "Civil 3D host (DocumentManager is null)";
            }
            catch (Exception ex)
            {
                return "Civil 3D host (" + ex.GetType().Name + ": " + ex.Message + ")";
            }
            return null;
        }

        /// <summary>What the probe looked for, and what it found. Used by the registry in a refusal.</summary>
        public static string Probed()
        {
            return Availability.Describe(Assemblies);
        }

        public Scene Read(string path)
        {
            string missing = Check();
            if (missing != null)
                throw new ProductNotInstalledException(ProductName, missing, Availability.Describe(Assemblies));

            var nodes = new List<object>();
            var counts = new Dictionary<string, object>();
            var unparsed = new List<object>();
            var warnings = new List<object>();

            // A .NET plugin inside Civil 3D does not open the drawing: the host does
            // (accoreconsole /i <dwg>, or the drawing already open in the session).
            // The reader therefore reads the document the host has open, and says so
            // if there is none instead of returning an empty scene.
            Document acadDoc = AcApp.DocumentManager.MdiActiveDocument;
            if (acadDoc == null)
                throw new ProductNotInstalledException(
                    ProductName + " (no open drawing)", "host document",
                    "no drawing is open in this process; a plugin reads the drawing the host opened");
            if (!string.Equals(acadDoc.Name, path, StringComparison.OrdinalIgnoreCase))
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "path_mismatch" },
                    { "asked_for", path },
                    { "document_open", acadDoc.Name },
                    { "detail", "the reader read the document the host has open, which is not the path it was given" },
                });

            try
            {
                CivilDocument civ = CivilApplication.ActiveDocument;

                foreach (ObjectId id in civ.GetAlignmentIds())
                {
                    Alignment al = id.GetObject(OpenMode.ForRead) as Alignment;
                    if (al == null) { unparsed.Add(Unreadable("alignment", id)); continue; }
                    var n = new Dictionary<string, object>();
                    n["id"] = id.Handle.Value;
                    n["kind"] = "alignment";
                    n["name"] = al.Name;
                    n["length"] = al.Length;
                    n["station_start"] = al.StartingStation;
                    n["station_end"] = al.EndingStation;
                    n["profiles"] = al.GetProfileIds().Count;
                    nodes.Add(n);
                }
                counts["alignments"] = civ.GetAlignmentIds().Count;

                foreach (ObjectId id in civ.GetSurfaceIds())
                {
                    var surf = id.GetObject(OpenMode.ForRead) as Autodesk.Civil.DatabaseServices.Surface;
                    if (surf == null) { unparsed.Add(Unreadable("surface", id)); continue; }
                    var n = new Dictionary<string, object>();
                    n["id"] = id.Handle.Value;
                    n["kind"] = "surface";
                    n["name"] = surf.Name;
                    n["surface_type"] = surf.GetType().Name;
                    nodes.Add(n);
                }
                counts["surfaces"] = civ.GetSurfaceIds().Count;

                foreach (ObjectId id in civ.GetPipeNetworkIds())
                {
                    var net = id.GetObject(OpenMode.ForRead) as Network;
                    if (net == null) { unparsed.Add(Unreadable("pipe_network", id)); continue; }
                    var n = new Dictionary<string, object>();
                    n["id"] = id.Handle.Value;
                    n["kind"] = "pipe_network";
                    n["name"] = net.Name;
                    n["parts"] = net.GetPipeIds().Count + net.GetStructureIds().Count;
                    nodes.Add(n);
                }
                counts["pipe_networks"] = civ.GetPipeNetworkIds().Count;

                // A DWG records the format it was saved in, not the Civil 3D year that
                // wrote it. Checked, not assumed: Autodesk.Civil.CivilVersion names the
                // years (Civil2009..Civil2026) but in AeccDbMgd 13.8 the only public
                // member that returns it is DeprecatedVersionAttribute, an API-deprecation
                // marker; no CivilDocument or database-object property exposes the
                // drawing's version. So the year is reported as unknown, with the DWG
                // format named so the field still carries something checkable.
                string programVersion;
                try
                {
                    DwgVersion savedAs = acadDoc.Database.OriginalFileSavedByVersion;
                    programVersion = "unknown: no reachable accessor for the Civil 3D year " +
                                     "(Autodesk.Civil.CivilVersion is returned only by DeprecatedVersionAttribute); " +
                                     "the drawing's DWG format is " + savedAs.ToString();
                }
                catch (Exception ex)
                {
                    programVersion = "unknown: no reachable accessor for the Civil 3D year (" +
                                     ex.GetType().Name + " while reading the DWG format)";
                }
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "program_version_unknown" },
                    { "detail", programVersion },
                });

                counts["nodes"] = nodes.Count;
                counts["unparsed"] = unparsed.Count;

                var file = new Dictionary<string, object>();
                file["path"] = path;
                file["name"] = System.IO.Path.GetFileName(path);
                file["civil_version"] = civ.Settings.DrawingSettings == null ? null : (object)null;

                var scene = new Scene
                {
                    Program = "civil3d",
                    ProgramVersion = programVersion,
                    Language = "C# / .NET 8 against the Civil 3D .NET API (AeccDbMgd.dll)",
                    SceneFormat = "Civil 3D drawing (.dwg) opened by Civil 3D itself",
                    File = file,
                    Data = new Dictionary<string, object> { { "nodes", nodes } },
                    Counts = counts,
                    Unparsed = unparsed,
                    Warnings = warnings,
                };
                return scene.Check();
            }
            finally
            {
                // The drawing stays open: the host that opened the session owns the
                // document, and closing it here would also discard anything the host
                // did to it.  Recorded rather than silently left out.
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "document_lifetime" },
                    { "detail", "drawing left open for the caller to close; this reader does not close it" },
                });
            }
        }

        private static Dictionary<string, object> Unreadable(string kind, ObjectId id)
        {
            return new Dictionary<string, object>
            {
                { "kind", kind },
                { "id", id.Handle.Value },
                { "detail", "object opened but is not the type this reader knows" },
            };
        }
    }
}
