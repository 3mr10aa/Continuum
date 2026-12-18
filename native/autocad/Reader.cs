// AutoCAD entry point. The C#/.NET side of AutoCAD: the acdbmgd / acCoreMgd /
//
// AcMgd object model that only exists with AutoCAD installed. This is not the
// Civil 3D reader: a plain AutoCAD drawing has no AEC objects, and a Civil 3D
// drawing opened here is read as plain AutoCAD geometry, which the scene says.
//
// Fixed signature the registry calls:  Scene Read(string path)
//
// Status: NOT VERIFIED - compiled against the product's own assemblies and never
// run inside the product. Nothing in this repository may describe it as a reader
// that works; the proof that would lift this tag is a run inside the product,
// with the artefact kept.
//
// State: COMPILED against acdbmgd / acCoreMgd / AcMgd for AutoCAD 2026 (net8,
// AutoCAD.NET.Model/Core 25.0.0) and AutoCAD 2027 (net10, 26.0.0), third-party
// repackagings of the Autodesk assemblies; the assemblies are Autodesk's.
// NEVER RUN: no AutoCAD is installed here, and its reference assemblies are pure
// IL, so they load in this process while the native drawing core does not exist.
//
// When AutoCAD is not present, Read throws ProductNotInstalledException naming
// acdbmgd. It never returns an empty scene.

using System;
using System.Collections.Generic;
using System.IO;
using AdskScene;
using Autodesk.AutoCAD.ApplicationServices.Core;
using Autodesk.AutoCAD.DatabaseServices;

namespace AdskScene.AutoCAD
{
    public sealed class Reader : ISceneReader
    {
        public const string ProductName = "AutoCAD";

        public static readonly string[] Assemblies = { "acdbmgd", "acCoreMgd" };

        public static string Check()
        {
            try
            {
                string missing = Availability.FindMissing(Assemblies);
                if (missing != null) return missing;

                // The assemblies being present is not the product being here: the
                // managed wrappers are redistributable, the native drawing core and the
                // host are not. Ask the host for its document manager and let the
                // failure name the reason.
                var manager = Application.DocumentManager;
                if (manager == null) return "AutoCAD host (DocumentManager is null)";
            }
            catch (Exception ex)
            {
                return "AutoCAD host (" + ex.GetType().Name + ": " + ex.Message + ")";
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

            if (!File.Exists(path))
                throw new FileNotFoundException("no such drawing: " + path, path);

            var warnings = new List<object>();
            var nodes = new List<object>();
            var unparsed = new List<object>();
            var counts = new Dictionary<string, object>();
            var entityTypes = new Dictionary<string, object>();

            string header = ReadDwgHeader(path);
            if (header == null)
                throw new InvalidDataException(
                    "not a DWG: the first six bytes of " + Path.GetFileName(path) +
                    " are not an AC10xx version stamp, so this is not a drawing AutoCAD wrote");

            var file = new Dictionary<string, object>();
            file["path"] = path;
            file["name"] = Path.GetFileName(path);
            file["dwg_header"] = header;

            // The drawing records the DWG format it was saved in. AutoCAD 2018 through
            // 2024 all write AC1032, so the format does not name the release, and this
            // reader will not guess a year the file does not carry.
            string programVersion = "unknown: the drawing records the DWG format (" + header +
                                    "), not the AutoCAD release that wrote it";
            warnings.Add(new Dictionary<string, object>
            {
                { "kind", "program_version_unknown" },
                { "detail", programVersion },
            });

            int blockCount = 0;
            int layerCount = 0;
            int entityCount = 0;

            // ReadDwgFile opens the file into a private Database, so a plugin can read a
            // drawing that is not the one the host has open. No document is created and
            // nothing is written back.
            using (var database = new Database(false, true))
            {
                database.ReadDwgFile(path, FileOpenMode.OpenForReadAndAllShare, false, null);

                file["dwg_format_reported_by_api"] = database.OriginalFileVersion.ToString();
                counts["host_version"] = Application.Version == null ? null : (object)Application.Version.ToString();

                using (Transaction transaction = database.TransactionManager.StartTransaction())
                {
                    var blockTable = (BlockTable)transaction.GetObject(database.BlockTableId, OpenMode.ForRead);
                    foreach (ObjectId recordId in blockTable)
                    {
                        blockCount++;
                        var record = (BlockTableRecord)transaction.GetObject(recordId, OpenMode.ForRead);
                        foreach (ObjectId entityId in record)
                        {
                            entityCount++;
                            try
                            {
                                var entity = (Entity)transaction.GetObject(entityId, OpenMode.ForRead);
                                string type = entity.GetType().Name;
                                entityTypes[type] = (entityTypes.TryGetValue(type, out object seen) ? (int)seen : 0) + 1;
                                if (nodes.Count < int.MaxValue)
                                {
                                    nodes.Add(new Dictionary<string, object>
                                    {
                                        { "type", type },
                                        { "handle", entity.Handle.Value.ToString() },
                                        { "layer", LayerOf(transaction, entity) },
                                        { "block", record.Name },
                                    });
                                }
                            }
                            catch (Exception ex)
                            {
                                unparsed.Add(new Dictionary<string, object>
                                {
                                    { "kind", "entity" },
                                    { "id", entityId.Handle.Value.ToString() },
                                    { "block", record.Name },
                                    { "detail", ex.GetType().Name + ": " + ex.Message },
                                });
                            }
                        }
                    }

                    var layerTable = (LayerTable)transaction.GetObject(database.LayerTableId, OpenMode.ForRead);
                    foreach (ObjectId layerId in layerTable)
                    {
                        layerCount++;
                        var layer = (LayerTableRecord)transaction.GetObject(layerId, OpenMode.ForRead);
                        nodes.Add(new Dictionary<string, object>
                        {
                            { "type", "Layer" },
                            { "handle", layerId.Handle.Value.ToString() },
                            { "name", layer.Name },
                            { "off", layer.IsOff },
                            { "frozen", layer.IsFrozen },
                        });
                    }

                    transaction.Commit();
                }
            }

            counts["blocks"] = blockCount;
            counts["layers"] = layerCount;
            counts["entities"] = entityCount;
            counts["entity_types"] = entityTypes;
            counts["nodes"] = nodes.Count;
            counts["unparsed"] = unparsed.Count;

            var scene = new Scene
            {
                Program = "autocad",
                ProgramVersion = programVersion,
                Language = "C# / .NET against the AutoCAD .NET API (acdbmgd, acCoreMgd, AcMgd)",
                SceneFormat = "AutoCAD drawing (.dwg) opened by the AutoCAD drawing core",
                File = file,
                Data = new Dictionary<string, object> { { "nodes", nodes } },
                Counts = counts,
                Unparsed = unparsed,
                Warnings = warnings,
            };
            return scene.Check();
        }

        private static string LayerOf(Transaction transaction, Entity entity)
        {
            try
            {
                var layer = (LayerTableRecord)transaction.GetObject(entity.LayerId, OpenMode.ForRead);
                return layer.Name;
            }
            catch (Exception)
            {
                return null;
            }
        }

        /// <summary>The six byte DWG version stamp, or null when the file does not carry one.</summary>
        private static string ReadDwgHeader(string path)
        {
            var buffer = new byte[6];
            using (var stream = File.OpenRead(path))
            {
                if (stream.Read(buffer, 0, buffer.Length) != buffer.Length) return null;
            }
            string text = System.Text.Encoding.ASCII.GetString(buffer);
            if (text.Length != 6 || !text.StartsWith("AC", StringComparison.Ordinal)) return null;
            for (int i = 2; i < 6; i++)
            {
                if (!char.IsDigit(text[i])) return null;
            }
            return text;
        }
    }
}
