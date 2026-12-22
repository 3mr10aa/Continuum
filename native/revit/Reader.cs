// Revit entry point. Real code against Revit's own API (RevitAPI.dll), declared
// with the fixed signature the registry calls:
//
//     Scene Read(string path)
//
// Status: NOT VERIFIED - compiled against the product's own assemblies and never
// run inside the product. Nothing in this repository may describe it as a reader
// that works; the proof that would lift this tag is a run inside the product,
// with the artefact kept.
//
// State of this file: COMPILED against RevitAPI.dll for Revit 2026 (assembly
// from NuGet package Nice3point.Revit.Api.RevitAPI 2026.4.0, a third-party
// repackaging of the Revit reference assemblies; the assemblies are Autodesk's).
// NOT RUN HERE: Revit is not installed on this machine. The only route to
// running it is the cloud one already in this repository (client/adsk_da_client.py
// submitting an AppBundle to the Revit Design Automation engine), which is why
// this reader is packaged as an AppBundle in RevitApp.cs rather than as a second
// Revit path of its own.
//
// When Revit is not present, Read throws ProductNotInstalledException naming
// RevitAPI.dll. It never returns an empty scene.

using System;
using System.Collections.Generic;
using Autodesk.Revit.ApplicationServices;
using Autodesk.Revit.DB;
using AdskScene;

namespace AdskScene.Revit
{
    public sealed class Reader : ISceneReader
    {
        public const string ProductName = "Revit";

        public static readonly string[] Assemblies = { "RevitAPI" };

        /// <summary>The running Revit application, set by the add-in when it starts.</summary>
        public static Application Host;

        public static string Check()
        {
            string missing = Availability.FindMissing(Assemblies);
            if (missing != null) return missing;
            if (Host == null)
                return "a running Revit application (RevitAPI.dll is present, this process is not inside Revit)";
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

            Application app = Host;
            if (app == null)
                throw new ProductNotInstalledException(
                    ProductName + " (no application handle)", "RevitAPI",
                    "no running Revit application was handed to the reader: " +
                    "RevitAPI.dll loaded, but this process is not inside Revit");

            Document doc = app.OpenDocumentFile(path);
            if (doc == null)
                throw new InvalidOperationException("Revit opened no document for " + path);
            return ReadDocument(doc, path, true);
        }

        /// <summary>
        /// Read a document Revit already has open. This is the path the Design
        /// Automation entry uses: the engine opens the input file and hands the
        /// document over, so nothing here opens or closes it.
        /// </summary>
        public Scene ReadDocument(Document doc, string path, bool closeWhenDone)
        {
            if (doc == null) throw new ArgumentNullException("doc");

            var nodes = new List<object>();
            var counts = new Dictionary<string, object>();
            var unparsed = new List<object>();
            var warnings = new List<object>();

            try
            {
                var collector = new FilteredElementCollector(doc).WhereElementIsNotElementType();
                foreach (Element e in collector)
                {
                    var n = new Dictionary<string, object>();
                    n["id"] = e.Id.Value;
                    n["unique_id"] = e.UniqueId;
                    n["kind"] = "element";
                    n["name"] = e.Name;
                    n["class"] = e.GetType().Name;
                    n["category"] = e.Category != null ? e.Category.Name : null;
                    n["level"] = e.LevelId != ElementId.InvalidElementId ? e.LevelId.Value : (object)null;
                    nodes.Add(n);
                }

                counts["elements"] = nodes.Count;
                counts["element_types"] = new FilteredElementCollector(doc).WhereElementIsElementType().GetElementCount();
                counts["views"] = new FilteredElementCollector(doc).OfClass(typeof(View)).GetElementCount();
                counts["sheets"] = new FilteredElementCollector(doc).OfClass(typeof(ViewSheet)).GetElementCount();
                counts["levels"] = new FilteredElementCollector(doc).OfClass(typeof(Level)).GetElementCount();

                var links = new List<object>();
                foreach (Element e in new FilteredElementCollector(doc).OfClass(typeof(RevitLinkInstance)))
                {
                    var link = e as RevitLinkInstance;
                    if (link == null) continue;
                    var l = new Dictionary<string, object>();
                    l["id"] = link.Id.Value;
                    l["name"] = link.Name;
                    try { l["document"] = link.GetLinkDocument() != null ? link.GetLinkDocument().PathName : null; }
                    catch (Exception ex) { unparsed.Add(Detail("link_document", link.Id.Value.ToString(), ex)); }
                    links.Add(l);
                }
                counts["revit_links"] = links.Count;

                // The year comes from the file's own format, never from this build
                // and never from the running application.
                string programVersion = null;
                try
                {
                    string probe = !string.IsNullOrEmpty(path) ? path : doc.PathName;
                    if (!string.IsNullOrEmpty(probe))
                    {
                        BasicFileInfo info = BasicFileInfo.Extract(probe);
                        if (info != null) programVersion = info.Format;
                    }
                }
                catch (Exception ex)
                {
                    warnings.Add(Detail("program_version", "document", ex));
                }
                if (string.IsNullOrEmpty(programVersion))
                {
                    programVersion = "unknown: the document does not state its Revit file format year";
                    warnings.Add(new Dictionary<string, object>
                    {
                        { "kind", "program_version_unknown" },
                        { "detail", programVersion },
                    });
                }

                var file = new Dictionary<string, object>();
                file["path"] = path;
                file["name"] = System.IO.Path.GetFileName(path);
                file["title"] = doc.Title;
                file["is_family_document"] = doc.IsFamilyDocument;
                file["revit_version"] = doc.Application.VersionNumber;

                var scene = new Scene
                {
                    Program = "revit",
                    ProgramVersion = programVersion,
                    Language = "C# / .NET 8 against the Revit API (RevitAPI.dll)",
                    SceneFormat = "Revit project (.rvt) or family (.rfa) opened by Revit itself",
                    File = file,
                    Data = new Dictionary<string, object> { { "nodes", nodes }, { "revit_links", links } },
                    Counts = counts,
                    Unparsed = unparsed,
                    Warnings = warnings,
                };
                return scene.Check();
            }
            finally
            {
                if (closeWhenDone) doc.Close(false);
            }
        }

        private static Dictionary<string, object> Detail(string kind, string id, Exception ex)
        {
            return new Dictionary<string, object>
            {
                { "kind", kind },
                { "id", id },
                { "detail", ex.GetType().Name + ": " + ex.Message },
            };
        }
    }
}
