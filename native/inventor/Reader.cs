// Inventor entry point. Real code against Inventor's own API
// (Autodesk.Inventor.Interop, the interop assembly that ships with Inventor),
// declared with the fixed signature the registry calls:
//
//     Scene Read(string path)
//
// Status: NOT VERIFIED - compiled against the product's own assemblies and never
// run inside the product. Nothing in this repository may describe it as a reader
// that works; the proof that would lift this tag is a run inside the product,
// with the artefact kept.
//
// State of this file: COMPILED against Autodesk.Inventor.Interop 2026 (assembly
// from NuGet package TylerWarner.Inventor.Api.Interop 2026.4.1, a third-party
// repackaging of the Autodesk interop assembly; the assembly itself is
// Autodesk's). NEVER RUN: Inventor is not installed on the machine that built
// it, so nothing here has been executed inside Inventor.
//
// When Inventor is not installed, Read throws ProductNotInstalledException
// naming the assembly it looked for. It never returns an empty scene.

using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using AdskScene;
using Inventor;

namespace AdskScene.Inventor
{
    public sealed class Reader : ISceneReader
    {
        public const string ProductName = "Inventor";

        /// <summary>The assembly a machine must have for this reader to work.</summary>
        public static readonly string[] Assemblies = { "Autodesk.Inventor.Interop" };

        /// <summary>Null when the product is here, else the name of the missing assembly.</summary>
        public static string Check()
        {
            string missing = Availability.FindMissing(Assemblies);
            if (missing != null) return missing;
            // The assembly can sit next to this DLL and still not be the product:
            // the registered COM server is what Inventor installs.
            if (Type.GetTypeFromProgID("Inventor.Application") == null)
                return "ProgID Inventor.Application (Inventor is not registered on this machine)";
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

            // .NET 8 has no Marshal.GetActiveObject; the ProgID is the same probe.
            // On a machine without Inventor the ProgID resolves to nothing.
            Type progId = Type.GetTypeFromProgID("Inventor.Application");
            if (progId == null)
                throw new ProductNotInstalledException(
                    ProductName + " (no registered server)", "ProgID Inventor.Application",
                    "Type.GetTypeFromProgID(\"Inventor.Application\") returned null");

            Application app;
            try
            {
                app = (Application)Activator.CreateInstance(progId);
            }
            catch (COMException ex)
            {
                throw new ProductNotInstalledException(
                    ProductName + " (registered but not startable)", "ProgID Inventor.Application",
                    "Activator.CreateInstance failed: " + ex.Message);
            }

            Document doc = app.Documents.Open(path, false);

            var nodes = new List<object>();
            var counts = new Dictionary<string, object>();
            var unparsed = new List<object>();
            var warnings = new List<object>();

            // The year comes from the document, never from this build.
            string programVersion = null;
            try
            {
                SoftwareVersion created = doc.SoftwareVersionCreated;
                if (created != null) programVersion = created.DisplayName;
            }
            catch (Exception ex)
            {
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "program_version" },
                    { "id", "document" },
                    { "detail", ex.GetType().Name + ": " + ex.Message },
                });
            }
            if (string.IsNullOrEmpty(programVersion))
            {
                programVersion = "unknown: the document does not state which Inventor version created it";
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "program_version_unknown" },
                    { "detail", programVersion },
                });
            }

            counts["documents_opened"] = 1;
            counts["document_type"] = doc.DocumentType.ToString();

            var asmDoc = doc as AssemblyDocument;
            if (asmDoc != null)
            {
                WalkAssembly(asmDoc.ComponentDefinition, "", nodes, unparsed, 0);
                counts["occurrences"] = CountNodesOfKind(nodes, "occurrence");
                counts["occurrence_suppressed"] = CountFlag(nodes, "suppressed");
            }
            else
            {
                var partDoc = doc as PartDocument;
                if (partDoc != null)
                {
                    PartComponentDefinition def = partDoc.ComponentDefinition;
                    foreach (PartFeature feat in def.Features)
                    {
                        var n = new Dictionary<string, object>();
                        n["id"] = feat.Name;
                        n["kind"] = "feature";
                        n["type"] = feat.Type.ToString();
                        nodes.Add(n);
                    }
                    counts["features"] = def.Features.Count;
                }
                else
                {
                    unparsed.Add(new Dictionary<string, object>
                    {
                        { "kind", "document_type" },
                        { "detail", "document type " + doc.DocumentType.ToString() + " is opened but its content is not walked by this reader" },
                    });
                }
            }

            counts["nodes"] = nodes.Count;
            counts["unparsed"] = unparsed.Count;

            var file = new Dictionary<string, object>();
            file["path"] = path;
            file["name"] = System.IO.Path.GetFileName(path);
            file["display_name"] = doc.DisplayName;

            doc.Close(true);

            var scene = new Scene
            {
                Program = "inventor",
                ProgramVersion = programVersion,
                Language = "C# / .NET 8 against the Inventor COM interop (Inventor API)",
                SceneFormat = "Inventor document (.ipt/.iam/.idw/.ipn) opened by Inventor itself",
                File = file,
                Data = new Dictionary<string, object> { { "nodes", nodes } },
                Counts = counts,
                Unparsed = unparsed,
                Warnings = warnings,
            };
            return scene.Check();
        }

        private static void WalkAssembly(AssemblyComponentDefinition def, string prefix,
                                         List<object> nodes, List<object> unparsed, int depth)
        {
            if (depth > 64)
            {
                unparsed.Add(new Dictionary<string, object>
                {
                    { "kind", "nesting_depth" },
                    { "path", prefix },
                    { "detail", "assembly nesting deeper than 64 levels was not walked" },
                });
                return;
            }

            foreach (ComponentOccurrence occ in def.Occurrences)
            {
                string id = prefix.Length == 0 ? occ.Name : prefix + "/" + occ.Name;
                var n = new Dictionary<string, object>();
                n["id"] = id;
                n["kind"] = "occurrence";
                n["suppressed"] = occ.Suppressed;
                try
                {
                    n["definition"] = ((Document)occ.Definition.Document).DisplayName;
                    Matrix t = occ.Transformation;
                    Vector tr = t.Translation;
                    n["translation"] = new List<object> { tr.X, tr.Y, tr.Z };
                }
                catch (Exception ex)
                {
                    unparsed.Add(new Dictionary<string, object>
                    {
                        { "kind", "occurrence_properties" },
                        { "path", id },
                        { "detail", ex.GetType().Name + ": " + ex.Message },
                    });
                }
                nodes.Add(n);

                AssemblyComponentDefinition nested = null;
                try { nested = occ.Definition as AssemblyComponentDefinition; }
                catch (Exception ex)
                {
                    unparsed.Add(new Dictionary<string, object>
                    {
                        { "kind", "occurrence_definition" },
                        { "path", id },
                        { "detail", ex.GetType().Name + ": " + ex.Message },
                    });
                }
                if (nested != null)
                {
                    WalkAssembly(nested, id, nodes, unparsed, depth + 1);
                }
            }
        }

        private static int CountNodesOfKind(List<object> nodes, string kind)
        {
            int n = 0;
            foreach (var o in nodes)
            {
                var d = o as Dictionary<string, object>;
                if (d != null && d.ContainsKey("kind") && (string)d["kind"] == kind) n++;
            }
            return n;
        }

        private static int CountFlag(List<object> nodes, string key)
        {
            int n = 0;
            foreach (var o in nodes)
            {
                var d = o as Dictionary<string, object>;
                if (d != null && d.ContainsKey(key) && d[key] is bool && (bool)d[key]) n++;
            }
            return n;
        }
    }
}
