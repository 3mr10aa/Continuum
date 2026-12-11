// Revit Automation appbundle: canonical-bim/1 JSON (model.json) -> result.rvt
// Also writes readback.json (canonical model re-read from the created Revit elements)
// so the MCP server can VERIFY the round trip instead of trusting the write.
// Target: Revit 2025/2026 (.NET 8). DB-only, no UI (Automation restriction).
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using Autodesk.Revit.ApplicationServices;
using Autodesk.Revit.DB;
using Autodesk.Revit.DB.Structure;
using DesignAutomationFramework;

namespace CanonicalToRevit
{
    public class App : IExternalDBApplication
    {
        const double MM = 1.0 / 304.8; // mm -> feet

        public ExternalDBApplicationResult OnStartup(ControlledApplication app)
        {
            DesignAutomationBridge.DesignAutomationReadyEvent += OnReady;
            return ExternalDBApplicationResult.Succeeded;
        }
        public ExternalDBApplicationResult OnShutdown(ControlledApplication app) => ExternalDBApplicationResult.Succeeded;

        void OnReady(object sender, DesignAutomationReadyEventArgs e)
        {
            e.Succeeded = true;
            var log = new List<string>();
            try { Run(e.DesignAutomationData.RevitApp, log); }
            catch (Exception ex) { log.Add("FATAL " + ex); e.Succeeded = false; }
            File.WriteAllText("log.txt", string.Join("\n", log));
        }

        static void Run(Application app, List<string> log)
        {
            var model = JsonNode.Parse(File.ReadAllText("model.json"))!;
            Document doc = File.Exists("template.rvt")
                ? app.OpenDocumentFile("template.rvt")
                : app.NewProjectDocument(UnitSystem.Metric);

            var levels = new Dictionary<string, Level>();
            var walls = new Dictionary<string, Wall>();
            var report = new JsonObject();
            var failures = new JsonArray();

            using (var t = new Transaction(doc, "Canonical import"))
            {
                t.Start();
                var opts = t.GetFailureHandlingOptions();
                opts.SetFailuresPreprocessor(new Swallow(log));
                t.SetFailureHandlingOptions(opts);

                foreach (var l in model["levels"]!.AsArray())
                {
                    var lv = Level.Create(doc, (double)l!["elevation"]! * MM);
                    try { lv.Name = (string)l["name"]!; } catch { /* name exists */ }
                    levels[(string)l["id"]!] = lv;
                }

                var baseType = new FilteredElementCollector(doc).OfClass(typeof(WallType))
                    .Cast<WallType>().First(w => w.Kind == WallKind.Basic);
                var typeByT = new Dictionary<int, WallType>();
                WallType TypeFor(double tmm)
                {
                    int k = (int)Math.Round(tmm);
                    if (typeByT.TryGetValue(k, out var wt)) return wt;
                    var name = $"Canonical {k}mm";
                    wt = new FilteredElementCollector(doc).OfClass(typeof(WallType)).Cast<WallType>()
                             .FirstOrDefault(x => x.Name == name)
                         ?? (WallType)baseType.Duplicate(name);
                    var cs = CompoundStructure.CreateSingleLayerCompoundStructure(
                        MaterialFunctionAssignment.Structure, k * MM, ElementId.InvalidElementId);
                    wt.SetCompoundStructure(cs);
                    return typeByT[k] = wt;
                }

                foreach (var w in model["walls"]!.AsArray())
                {
                    string id = (string)w!["id"]!;
                    try
                    {
                        var s = w["start"]!.AsArray(); var en = w["end"]!.AsArray();
                        var line = Line.CreateBound(new XYZ((double)s[0]! * MM, (double)s[1]! * MM, 0),
                                                    new XYZ((double)en[0]! * MM, (double)en[1]! * MM, 0));
                        var lv = levels[(string)w["level"]!];
                        var wall = Wall.Create(doc, line, TypeFor((double)w["thickness"]!).Id, lv.Id,
                                               (double)w["height"]! * MM, 0, false, false);
                        wall.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)?.Set("canonical:" + id);
                        walls[id] = wall;
                    }
                    catch (Exception ex) { failures.Add(new JsonObject { ["id"] = id, ["error"] = ex.Message }); }
                }
                doc.Regenerate();

                var doorSym = FirstSymbol(doc, BuiltInCategory.OST_Doors);
                var winSym = FirstSymbol(doc, BuiltInCategory.OST_Windows);
                foreach (var o in model["openings"]!.AsArray())
                {
                    string id = (string)o!["id"]!;
                    try
                    {
                        var wall = walls[(string)o["host"]!];
                        var lc = (LocationCurve)wall.Location; var crv = lc.Curve;
                        var dir = (crv.GetEndPoint(1) - crv.GetEndPoint(0)).Normalize();
                        double off = (double)o["offset"]! * MM, wid = (double)o["width"]! * MM;
                        double sill = (double)o["sill"]! * MM, hgt = (double)o["height"]! * MM;
                        var mid = crv.GetEndPoint(0) + dir * off;
                        var sym = (string)o["kind"]! == "door" ? doorSym : winSym;
                        if (sym != null)
                        {
                            if (!sym.IsActive) { sym.Activate(); doc.Regenerate(); }
                            var lv = (Level)doc.GetElement(wall.LevelId);
                            var fi = doc.Create.NewFamilyInstance(mid + new XYZ(0, 0, sill), sym, wall, lv,
                                                                  StructuralType.NonStructural);
                            fi.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)?.Set("canonical:" + id);
                        }
                        else
                        {   // no family loaded: plain rectangular wall opening (always available)
                            doc.Create.NewOpening(wall, mid - dir * wid / 2 + new XYZ(0, 0, sill),
                                                  mid + dir * wid / 2 + new XYZ(0, 0, sill + hgt));
                            log.Add($"{id}: no {(string)o["kind"]!} family, used wall opening");
                        }
                    }
                    catch (Exception ex) { failures.Add(new JsonObject { ["id"] = id, ["error"] = ex.Message }); }
                }

                var colSym = FirstSymbol(doc, BuiltInCategory.OST_StructuralColumns);
                foreach (var c in model["columns"]!.AsArray())
                {
                    string id = (string)c!["id"]!;
                    if (colSym == null) { failures.Add(new JsonObject { ["id"] = id, ["error"] = "no structural column family loaded; pass template.rvt" }); continue; }
                    try
                    {
                        if (!colSym.IsActive) { colSym.Activate(); doc.Regenerate(); }
                        var ctr = c["center"]!.AsArray();
                        var lv = levels[(string)c["level"]!];
                        var fi = doc.Create.NewFamilyInstance(new XYZ((double)ctr[0]! * MM, (double)ctr[1]! * MM, 0),
                                                              colSym, lv, StructuralType.Column);
                        fi.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)?.Set("canonical:" + id);
                    }
                    catch (Exception ex) { failures.Add(new JsonObject { ["id"] = id, ["error"] = ex.Message }); }
                }
                t.Commit();
            }

            File.WriteAllText("readback.json", ReadBack(doc).ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
            report["failures"] = failures;
            report["log"] = new JsonArray(log.Select(x => (JsonNode)JsonValue.Create(x)!).ToArray());
            File.WriteAllText("report.json", report.ToJsonString());
            doc.SaveAs(Path.Combine(Directory.GetCurrentDirectory(), "result.rvt"), new SaveAsOptions { OverwriteExistingFile = true });
        }

        static FamilySymbol? FirstSymbol(Document doc, BuiltInCategory cat) =>
            new FilteredElementCollector(doc).OfClass(typeof(FamilySymbol)).OfCategory(cat)
                .Cast<FamilySymbol>().FirstOrDefault();

        // Re-read what actually exists in Revit -> canonical JSON (the VERIFY input)
        static JsonObject ReadBack(Document doc)
        {
            var levels = new JsonArray(); var walls = new JsonArray(); var openings = new JsonArray(); var cols = new JsonArray();
            var lvIds = new Dictionary<ElementId, string>();
            foreach (Level l in new FilteredElementCollector(doc).OfClass(typeof(Level)))
            {
                var id = "L" + l.Id.Value; lvIds[l.Id] = id;
                levels.Add(new JsonObject { ["id"] = id, ["name"] = l.Name, ["elevation"] = l.Elevation * 304.8 });
            }
            foreach (Wall w in new FilteredElementCollector(doc).OfClass(typeof(Wall)))
            {
                if (w.Location is not LocationCurve lc) continue;
                var a = lc.Curve.GetEndPoint(0); var b = lc.Curve.GetEndPoint(1);
                walls.Add(new JsonObject {
                    ["id"] = Tag(w) ?? "R" + w.Id.Value, ["level"] = lvIds.GetValueOrDefault(w.LevelId, "?"),
                    ["start"] = new JsonArray(a.X * 304.8, a.Y * 304.8), ["end"] = new JsonArray(b.X * 304.8, b.Y * 304.8),
                    ["thickness"] = w.Width * 304.8,
                    ["height"] = (w.get_Parameter(BuiltInParameter.WALL_USER_HEIGHT_PARAM)?.AsDouble() ?? 0) * 304.8 });
            }
            foreach (FamilyInstance fi in new FilteredElementCollector(doc).OfClass(typeof(FamilyInstance)))
            {
                var cat = fi.Category?.BuiltInCategory;
                if (cat == BuiltInCategory.OST_Doors || cat == BuiltInCategory.OST_Windows)
                    openings.Add(new JsonObject { ["id"] = Tag(fi) ?? "R" + fi.Id.Value,
                        ["kind"] = cat == BuiltInCategory.OST_Doors ? "door" : "window" });
                else if (cat == BuiltInCategory.OST_StructuralColumns)
                    cols.Add(new JsonObject { ["id"] = Tag(fi) ?? "R" + fi.Id.Value });
            }
            foreach (Opening op in new FilteredElementCollector(doc).OfClass(typeof(Opening)))
                openings.Add(new JsonObject { ["id"] = "R" + op.Id.Value, ["kind"] = "opening" });
            return new JsonObject { ["schema"] = "canonical-bim/1", ["units"] = "mm", ["levels"] = levels,
                                    ["walls"] = walls, ["openings"] = openings, ["columns"] = cols };
        }

        static string? Tag(Element e)
        {
            var c = e.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)?.AsString();
            return c != null && c.StartsWith("canonical:") ? c.Substring(10) : null;
        }

        class Swallow : IFailuresPreprocessor
        {
            readonly List<string> _log; public Swallow(List<string> log) => _log = log;
            public FailureProcessingResult PreprocessFailures(FailuresAccessor fa)
            {
                foreach (var f in fa.GetFailureMessages())
                {
                    _log.Add($"{f.GetSeverity()}: {f.GetDescriptionText()}");
                    if (f.GetSeverity() == FailureSeverity.Warning) fa.DeleteWarning(f);
                }
                return FailureProcessingResult.Continue;
            }
        }
    }
}
