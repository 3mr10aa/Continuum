// Navisworks entry point. Real code against Navisworks' own API
// (Autodesk.Navisworks.Api.dll), fixed signature:
//
//     Scene Read(string path)
//
// Status: NOT VERIFIED - compiled against the product's own assemblies and never
// run inside the product. Nothing in this repository may describe it as a reader
// that works; the proof that would lift this tag is a run inside the product,
// with the artefact kept.
//
// State: COMPILED against Autodesk.Navisworks.Api.dll for Navisworks 2026
// (assembly from NuGet package Speckle.Navisworks.API 2026.0.1, a third-party
// repackaging of the Autodesk assemblies; the assemblies are Autodesk's).
// NEVER RUN: Navisworks is not installed here.
//
// A Navisworks plugin runs inside Navisworks, so this reads the document the
// host has open and says so when there is none. It never returns an empty scene.

using System;
using System.Collections.Generic;
using AdskScene;
using Autodesk.Navisworks.Api;
using NwApp = Autodesk.Navisworks.Api.Application;

namespace AdskScene.Navisworks
{
    public sealed class Reader : ISceneReader
    {
        public const string ProductName = "Navisworks";

        public static readonly string[] Assemblies = { "Autodesk.Navisworks.Api" };

        public static string Check()
        {
            string missing = Availability.FindMissing(Assemblies);
            if (missing != null) return missing;
            try
            {
                var version = NwApp.Version;
                var doc = NwApp.ActiveDocument;
                if (version == null && doc == null)
                    return "Navisworks host (Application.Version and ActiveDocument are both null)";
            }
            catch (Exception ex)
            {
                return "Navisworks host (" + ex.GetType().Name + ": " + ex.Message + ")";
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

            Document doc = NwApp.ActiveDocument;
            if (doc == null || doc.IsClear)
                throw new ProductNotInstalledException(
                    ProductName + " (no open document)", "host document",
                    "no Navisworks document is open in this process; a plugin reads the document the host opened");

            var nodes = new List<object>();
            var counts = new Dictionary<string, object>();
            var unparsed = new List<object>();
            var warnings = new List<object>();

            if (!string.IsNullOrEmpty(doc.FileName) &&
                !string.Equals(doc.FileName, path, StringComparison.OrdinalIgnoreCase))
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "path_mismatch" },
                    { "asked_for", path },
                    { "document_open", doc.FileName },
                    { "detail", "the reader read the document the host has open, which is not the path it was given" },
                });

            int modelCount = 0;
            foreach (Model model in doc.Models)
            {
                modelCount++;
                ModelItem root = model.RootItem;
                if (root == null)
                {
                    unparsed.Add(new Dictionary<string, object>
                    {
                        { "kind", "model" },
                        { "detail", "model with no root item" },
                        { "file", model.FileName },
                    });
                    continue;
                }
                Walk(root, "", nodes, unparsed, 0);
            }

            // The year comes from the document's own file version, never from this build.
            string programVersion = null;
            string versionWhy = null;
            try
            {
                string name = doc.FileVersion.ToString();
                const string prefix = "Navisworks";
                if (name.StartsWith(prefix, StringComparison.Ordinal))
                    programVersion = name.Substring(prefix.Length);
                else
                    versionWhy = "the document reports file version " + name +
                                 ", which names no year (it was saved in the current version)";
            }
            catch (Exception ex)
            {
                versionWhy = ex.GetType().Name + ": " + ex.Message;
            }
            if (string.IsNullOrEmpty(programVersion))
            {
                programVersion = "unknown: " + (versionWhy ?? "the document does not state its Navisworks year");
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "program_version_unknown" },
                    { "detail", programVersion },
                });
            }

            counts["models"] = modelCount;
            counts["nodes"] = nodes.Count;
            counts["unparsed"] = unparsed.Count;

            var file = new Dictionary<string, object>();
            file["path"] = path;
            file["name"] = System.IO.Path.GetFileName(path);
            file["open_document"] = doc.FileName;
            file["navisworks_version"] = NwApp.Version != null ? NwApp.Version.ToString() : null;

            var scene = new Scene
            {
                Program = "navisworks",
                ProgramVersion = programVersion,
                Language = "C# / .NET Framework 4.8 against the Navisworks .NET API (Autodesk.Navisworks.Api.dll)",
                SceneFormat = "Navisworks document (.nwd/.nwc/.nwf) open in Navisworks",
                File = file,
                Data = new Dictionary<string, object> { { "nodes", nodes } },
                Counts = counts,
                Unparsed = unparsed,
                Warnings = warnings,
            };
            return scene.Check();
        }

        private static void Walk(ModelItem item, string prefix, List<object> nodes,
                                 List<object> unparsed, int depth)
        {
            if (depth > 128)
            {
                unparsed.Add(new Dictionary<string, object>
                {
                    { "kind", "nesting_depth" },
                    { "path", prefix },
                    { "detail", "tree deeper than 128 levels was not walked" },
                });
                return;
            }

            string id = prefix.Length == 0 ? item.DisplayName : prefix + "/" + item.DisplayName;
            var n = new Dictionary<string, object>();
            n["id"] = id;
            n["kind"] = "model_item";
            n["name"] = item.DisplayName;
            n["class"] = item.ClassDisplayName;
            n["children"] = CountChildren(item);
            n["hidden"] = item.IsHidden;
            nodes.Add(n);

            if (item.Children == null) return;
            foreach (ModelItem child in item.Children)
                Walk(child, id, nodes, unparsed, depth + 1);
        }

        private static int CountChildren(ModelItem item)
        {
            if (item.Children == null) return 0;
            int n = 0;
            foreach (ModelItem child in item.Children) n++;
            return n;
        }
    }
}
