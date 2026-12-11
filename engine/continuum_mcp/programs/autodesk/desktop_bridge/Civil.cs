// Civil 3D operations. Compiled only when the Civil 3D assemblies are found (CIVIL symbol).
// Isolated in its own class with NoInlining so plain AutoCAD never JIT-loads AeccDbMgd.
using System;
using System.Runtime.CompilerServices;
using System.Text.Json.Nodes;
using Autodesk.AutoCAD.ApplicationServices;
#if CIVIL
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.Civil.ApplicationServices;
using Autodesk.Civil.DatabaseServices;
#endif

namespace AgbimBridge
{
    static class Civil
    {
        public static bool IsAvailable()
        {
#if CIVIL
            try { return Probe(); } catch { return false; }
#else
            return false;
#endif
        }

#if CIVIL
        [MethodImpl(MethodImplOptions.NoInlining)]
        static bool Probe() => CivilApplication.ActiveDocument != null;

        [MethodImpl(MethodImplOptions.NoInlining)]
        public static JsonNode Alignments(Document doc)
        {
            var arr = new JsonArray();
            using (doc.LockDocument())
            using (var tr = doc.Database.TransactionManager.StartTransaction())
            {
                foreach (ObjectId id in CivilApplication.ActiveDocument.GetAlignmentIds())
                {
                    var al = (Alignment)tr.GetObject(id, OpenMode.ForRead);
                    var pts = new JsonArray();
                    double step = Math.Max(1.0, al.Length / 200.0);
                    for (double s = al.StartingStation; s <= al.EndingStation + 1e-6; s += step)
                    {
                        double x = 0, y = 0; al.PointLocation(Math.Min(s, al.EndingStation), 0, ref x, ref y);
                        pts.Add(new JsonArray(s, x, y));
                    }
                    arr.Add(new JsonObject { ["name"] = al.Name, ["handle"] = al.Handle.ToString(),
                        ["length"] = al.Length, ["start_station"] = al.StartingStation,
                        ["end_station"] = al.EndingStation, ["samples"] = pts });
                }
                tr.Commit();
            }
            return new JsonObject { ["alignments"] = arr };
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        public static JsonNode Surfaces(Document doc)
        {
            var arr = new JsonArray();
            using (doc.LockDocument())
            using (var tr = doc.Database.TransactionManager.StartTransaction())
            {
                foreach (ObjectId id in CivilApplication.ActiveDocument.GetSurfaceIds())
                {
                    var s = (Autodesk.Civil.DatabaseServices.Surface)tr.GetObject(id, OpenMode.ForRead);
                    var p = s.GetGeneralProperties();
                    arr.Add(new JsonObject { ["name"] = s.Name, ["type"] = s.GetType().Name,
                        ["min_z"] = p.MinimumElevation, ["max_z"] = p.MaximumElevation, ["points"] = p.NumberOfPoints });
                }
                tr.Commit();
            }
            return new JsonObject { ["surfaces"] = arr };
        }
#else
        public static JsonNode Alignments(Document doc) => throw new NotSupportedException("built without Civil 3D");
        public static JsonNode Surfaces(Document doc) => throw new NotSupportedException("built without Civil 3D");
#endif
    }
}
