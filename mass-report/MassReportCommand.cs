// MassReportCommand.cs - DESIGNED, not built and not measured.
//
// The mass report the console route could not produce, written the way the other
// account's brief says it must be written: a .NET command inside an AppBundle
// that reads the properties itself. No MASSPROP, no prompts, no stdout.
//
// Build target: .NET Framework 4.8 class library, references acdbmgd.dll and
// acmgd.dll from the AutoCAD install (Copy Local = false). Loaded into the
// AutoCAD engine by accoreconsole through the Activity's /al path.
//
// Evidence for the API used here:
//   Solid3d.MassProperties property, ObjectARX Managed Reference Guide (2026):
//   https://help.autodesk.com/cloudhelp/2026/ENU/OARX-ManagedRefGuide/files/OARX-ManagedRefGuide-Autodesk_AutoCAD_DatabaseServices_Solid3d_MassProperties.html
//
// What this file has NOT been: compiled, loaded, or run. There is no .NET
// toolchain and no AutoCAD reference assembly on the machine that wrote it.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Runtime;

namespace AdskMcp
{
    public class MassReport
    {
        private static void Marker(string line)
        {
            // Same marker file the LISP driver writes, so one reader judges both.
            using (var f = new StreamWriter("aa_markers.log", true))
            {
                f.WriteLine(line);
            }
            var ed = Application.DocumentManager.MdiActiveDocument.Editor;
            ed.WriteMessage("\n" + line);
        }

        private static string Num(double d)
        {
            return d.ToString("R", CultureInfo.InvariantCulture);
        }

        [CommandMethod("ADSKMASSREPORT")]
        public void Run()
        {
            var doc = Application.DocumentManager.MdiActiveDocument;
            var db = doc.Database;
            var ed = doc.Editor;
            var solids = new List<string>();

            try
            {
                Marker("START:massreport");

                using (var tr = db.TransactionManager.StartTransaction())
                {
                    var bt = (BlockTable)tr.GetObject(db.BlockTableId, OpenMode.ForRead);
                    var ms = (BlockTableRecord)tr.GetObject(bt[BlockTableRecord.ModelSpace], OpenMode.ForRead);

                    foreach (ObjectId id in ms)
                    {
                        var ent = tr.GetObject(id, OpenMode.ForRead) as Entity;
                        var solid = ent as Solid3d;
                        if (solid == null) continue;

                        // The property that replaces MASSPROP: it returns the values
                        // instead of prompting for a selection and a file name.
                        var mp = solid.MassProperties;
                        var sb = new StringBuilder();
                        sb.Append("{");
                        sb.Append("\"handle\":\"").Append(solid.Handle).Append("\",");
                        sb.Append("\"volume\":").Append(Num(mp.Volume)).Append(",");
                        sb.Append("\"centroid\":[")
                          .Append(Num(mp.Centroid.X)).Append(",")
                          .Append(Num(mp.Centroid.Y)).Append(",")
                          .Append(Num(mp.Centroid.Z)).Append("]");
                        sb.Append("}");
                        solids.Add(sb.ToString());
                    }
                    tr.Commit();
                }

                var json = new StringBuilder();
                json.Append("{\"schema\":\"adsk-mass-report/1\",");
                json.Append("\"drawing\":\"").Append(Path.GetFileName(db.Filename)).Append("\",");
                json.Append("\"density_note\":\"MassProperties returns geometry, not mass: density is not applied here\",");
                json.Append("\"solids\":[").Append(string.Join(",", solids.ToArray())).Append("],");
                json.Append("\"solid_count\":").Append(solids.Count).Append("}");

                File.WriteAllText("mass-report.json", json.ToString(), Encoding.UTF8);

                Marker("SOLIDS:" + solids.Count.ToString(CultureInfo.InvariantCulture));
                Marker("OK:massreport");
                Marker("END:1");
            }
            catch (System.Exception ex)
            {
                Marker("FAIL:massreport:" + ex.GetType().Name);
                Marker("END:0");
            }
        }
    }
}
