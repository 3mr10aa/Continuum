// 3ds Max entry point. Real code against 3ds Max's own managed API
// (Autodesk.Max.dll, the managed wrapper over the 3ds Max SDK), fixed signature:
//
//     Scene Read(string path)
//
// Status: NOT VERIFIED - compiled against the product's own assemblies and never
// run inside the product. Nothing in this repository may describe it as a reader
// that works; the proof that would lift this tag is a run inside the product,
// with the artefact kept.
//
// State: COMPILED against Autodesk.Max.dll for 3ds Max 2022 (NuGet package
// 3dsMax_API_x64 2022.0.2, a third-party repackaging of the Autodesk assemblies;
// the assemblies are Autodesk's). NEVER RUN: 3ds Max is not installed here.
//
// A Max plugin runs inside 3ds Max, which owns the loaded scene; the managed API
// has no "open this .max file" call, so the reader walks the scene the host has
// open and records which file the caller asked for. It never returns an empty
// scene.
//
// The product year comes from the file itself: MAXScript's getMaxFileVersionData
// (3ds Max 2013 and later) returns the .MAX file version and the 3ds Max version
// that saved it, and the reader calls it through IGlobal.ExecuteMAXScriptScript.
// Source: "MAX File Version Access", Autodesk 3ds Max MAXScript Help,
// https://help.autodesk.com/cloudhelp/2024/ENU/MAXScript-Help/files/MAXScript-Tools-and-Interaction/File-Access/3ds-Max-Scene-Files-Access/GUID-F693FDB5-1B1B-4A4D-9C48-ECF91272FD88.html

using System;
using System.Collections.Generic;
using System.Globalization;
using AdskScene;
using Autodesk.Max;

namespace AdskScene.Max
{
    public sealed class Reader : ISceneReader
    {
        public const string ProductName = "3ds Max";

        public static readonly string[] Assemblies = { "Autodesk.Max" };

        public static string Check()
        {
            string missing = Availability.FindMissing(Assemblies);
            if (missing != null) return missing;
            try
            {
                if (GlobalInterface.Instance == null)
                    return "3ds Max host (GlobalInterface.Instance is null)";
            }
            catch (Exception ex)
            {
                return "3ds Max host (" + ex.GetType().Name + ": " + ex.Message + ")";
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

            IGlobal global = GlobalInterface.Instance;
            if (global == null)
                throw new ProductNotInstalledException(
                    ProductName + " (no running instance)", "Autodesk.Max",
                    "GlobalInterface.Instance returned null: Autodesk.Max.dll loaded, but this process is not inside 3ds Max");

            IInterface core = global.COREInterface;
            IINode root = core.RootNode;
            if (root == null)
                throw new ProductNotInstalledException(
                    ProductName + " (no scene root)", "Autodesk.Max",
                    "COREInterface.RootNode returned null: no scene is loaded in this process");

            var nodes = new List<object>();
            var unparsed = new List<object>();
            Walk(root, "", nodes, unparsed, 0);

            var counts = new Dictionary<string, object>();
            counts["nodes"] = nodes.Count;
            counts["root_children"] = root.NumberOfChildren;
            counts["unparsed"] = unparsed.Count;

            var warnings = new List<object>
            {
                new Dictionary<string, object>
                {
                    { "kind", "scene_identity" },
                    { "detail", "the managed API has no open-file call: the scene walked is the one the host has loaded; " +
                                "the path given is recorded, not verified" },
                },
            };

            var file = new Dictionary<string, object>();
            file["path"] = path;
            file["name"] = System.IO.Path.GetFileName(path);

            // The year comes from the file, through the product's own scripting
            // surface. No default year is carried here.
            string programVersion = FileYearOf(global, path, file, warnings);
            if (string.IsNullOrEmpty(programVersion))
            {
                programVersion = "unknown: MAXScript getMaxFileVersionData returned no version for this path";
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "program_version_unknown" },
                    { "detail", programVersion },
                });
            }

            var scene = new Scene
            {
                Program = "3dsmax",
                ProgramVersion = programVersion,
                Language = "C# / .NET Framework 4.8 against the 3ds Max managed API (Autodesk.Max.dll)",
                SceneFormat = "3ds Max scene (.max) loaded in 3ds Max",
                File = file,
                Data = new Dictionary<string, object> { { "nodes", nodes } },
                Counts = counts,
                Unparsed = unparsed,
                Warnings = warnings,
            };
            return scene.Check();
        }

        /// <summary>
        /// The file's own version, asked of MAXScript: getMaxFileVersionData returns
        /// #(fileVersion, maxVersionThatSavedIt) since 3ds Max 2013. The year follows
        /// Autodesk's own example - #(13000, 16000) is a 3ds Max 2014 file saved as
        /// 2011 - so year = savedBy/1000 + 1998. Returns null when the file says
        /// nothing, and the caller then reports the year as unknown.
        /// </summary>
        private static string FileYearOf(IGlobal global, string path, Dictionary<string, object> file,
                                         List<object> warnings)
        {
            string temp = System.IO.Path.Combine(System.IO.Path.GetTempPath(),
                                                 "adsk_scene_maxver_" + Guid.NewGuid().ToString("N") + ".txt");
            try
            {
                string script =
                    "local d = getMaxFileVersionData @\"" + path + "\"\r\n" +
                    "if d != undefined do (\r\n" +
                    "  local f = createFile @\"" + temp + "\"\r\n" +
                    "  if f != undefined do ( format \"% %\" d[1] d[2] to:f; close f )\r\n" +
                    ")\r\n";
                global.ExecuteMAXScriptScript(script, Autodesk.Max.MAXScript.ScriptSource.NotSpecified, true, null, false);

                if (!System.IO.File.Exists(temp)) return null;
                string text = System.IO.File.ReadAllText(temp).Trim();
                string[] parts = text.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                if (parts.Length != 2) return null;

                int fileVersion = int.Parse(parts[0], CultureInfo.InvariantCulture);
                int savedBy = int.Parse(parts[1], CultureInfo.InvariantCulture);
                if (savedBy < 1000) return null;

                file["max_file_version"] = fileVersion;
                file["max_version_that_saved"] = savedBy;

                int year = savedBy / 1000 + 1998;
                return year.ToString(CultureInfo.InvariantCulture) +
                       " (saved by 3ds Max " + savedBy.ToString(CultureInfo.InvariantCulture) +
                       ", file version " + fileVersion.ToString(CultureInfo.InvariantCulture) + ")";
            }
            catch (Exception ex)
            {
                warnings.Add(new Dictionary<string, object>
                {
                    { "kind", "program_version" },
                    { "detail", ex.GetType().Name + ": " + ex.Message },
                });
                return null;
            }
            finally
            {
                try { if (System.IO.File.Exists(temp)) System.IO.File.Delete(temp); } catch (Exception) { }
            }
        }

        private static void Walk(IINode node, string prefix, List<object> nodes,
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

            string id = prefix.Length == 0 ? node.Name : prefix + "/" + node.Name;
            var n = new Dictionary<string, object>();
            n["id"] = id;
            n["kind"] = "node";
            n["name"] = node.Name;
            n["handle"] = node.Handle;
            n["children"] = node.NumberOfChildren;
            nodes.Add(n);

            for (int i = 0; i < node.NumberOfChildren; i++)
            {
                IINode child = null;
                try { child = node.GetChildNode(i); }
                catch (Exception ex)
                {
                    unparsed.Add(new Dictionary<string, object>
                    {
                        { "kind", "child" },
                        { "path", id },
                        { "index", i },
                        { "detail", ex.GetType().Name + ": " + ex.Message },
                    });
                }
                if (child != null) Walk(child, id, nodes, unparsed, depth + 1);
            }
        }
    }
}
