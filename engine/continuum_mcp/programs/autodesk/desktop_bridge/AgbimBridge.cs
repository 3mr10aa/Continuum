// AgbimBridge — local desktop bridge for plain AutoCAD AND Civil 3D (2025/2026/2027, .NET 8).
// NETLOAD (or autoload bundle) -> listens on http://127.0.0.1:41780/ (localhost only).
// Every request is executed on AutoCAD's main thread (Application.Idle) under a document lock,
// because the AutoCAD API is not thread-safe.
// Auth is MANDATORY: token from env AGBIM_BRIDGE_TOKEN, otherwise a random token is generated at
// startup and written to %LOCALAPPDATA%\Agbim\bridge.token (readable by the same Windows user only).
// Clients send header X-Agbim-Token. Writes are confined to the output root
// (AGBIM_BRIDGE_ROOT, default %USERPROFILE%\Documents\AgbimOutput) and every write — success
// or failure — is appended to <root>\bridge_audit.jsonl.
// STATUS: UNVERIFIED. Never compiled, never run inside AutoCAD. Treat every claim below as a
// design intent until one real build + run on Windows has been recorded in RUNBOOK.md.
using System;
using System.Collections.Concurrent;
using System.IO;
using System.Net;
using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

[assembly: ExtensionApplication(typeof(AgbimBridge.Plugin))]
[assembly: CommandClass(typeof(AgbimBridge.Plugin))]

namespace AgbimBridge
{
    public class Plugin : IExtensionApplication
    {
        public const string Version = "0.2.0";
        static HttpListener? _http;
        static readonly ConcurrentQueue<(string route, JsonNode? body, TaskCompletionSource<JsonNode> tcs)> Queue = new();

        public static string Token = "";

        public void Initialize()
        {
            var port = Environment.GetEnvironmentVariable("AGBIM_BRIDGE_PORT") ?? "41780";
            Token = Environment.GetEnvironmentVariable("AGBIM_BRIDGE_TOKEN") ?? "";
            if (string.IsNullOrEmpty(Token))
            {
                Token = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(24));
                var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Agbim");
                Directory.CreateDirectory(dir);
                File.WriteAllText(Path.Combine(dir, "bridge.token"), Token);
            }
            Directory.CreateDirectory(Guard.Root);
            _http = new HttpListener();
            _http.Prefixes.Add($"http://127.0.0.1:{port}/");
            _http.Start();
            new Thread(Listen) { IsBackground = true, Name = "AgbimBridge" }.Start();
            AcApp.Idle += OnIdle;
            AcApp.DocumentManager.MdiActiveDocument?.Editor.WriteMessage($"\nAgbimBridge {Version} on :{port}\n");
        }

        public void Terminate() { try { _http?.Stop(); } catch { } }

        [CommandMethod("AGBIMSTATUS")]
        public void StatusCmd() =>
            AcApp.DocumentManager.MdiActiveDocument.Editor.WriteMessage("\n" + Ops.Status().ToJsonString() + "\n");

        static void Listen()
        {
            var expected = Encoding.UTF8.GetBytes(Token);
            while (_http!.IsListening)
            {
                HttpListenerContext ctx;
                try { ctx = _http.GetContext(); } catch { return; }
                _ = Task.Run(async () =>
                {
                    JsonNode res; int code = 200;
                    try
                    {
                        var got = Encoding.UTF8.GetBytes(ctx.Request.Headers["X-Agbim-Token"] ?? "");
                        if (!System.Security.Cryptography.CryptographicOperations.FixedTimeEquals(got, expected))
                            throw new UnauthorizedAccessException("bad or missing token");
                        string txt = new StreamReader(ctx.Request.InputStream, Encoding.UTF8).ReadToEnd();
                        var tcs = new TaskCompletionSource<JsonNode>(TaskCreationOptions.RunContinuationsAsynchronously);
                        Queue.Enqueue((ctx.Request.Url!.AbsolutePath.TrimEnd('/'), string.IsNullOrWhiteSpace(txt) ? null : JsonNode.Parse(txt), tcs));
                        var done = await Task.WhenAny(tcs.Task, Task.Delay(TimeSpan.FromMinutes(10)));
                        res = done == tcs.Task ? await tcs.Task : throw new TimeoutException("AutoCAD busy (modal dialog/command running?)");
                    }
                    catch (UnauthorizedAccessException e) { code = 401; res = new JsonObject { ["error"] = e.Message }; }
                    catch (System.Exception e) { code = 500; res = new JsonObject { ["error"] = e.GetBaseException().Message, ["type"] = e.GetType().Name }; }
                    var bytes = Encoding.UTF8.GetBytes(res.ToJsonString());
                    ctx.Response.StatusCode = code;
                    ctx.Response.ContentType = "application/json; charset=utf-8";
                    ctx.Response.OutputStream.Write(bytes);
                    ctx.Response.Close();
                });
            }
        }

        static void OnIdle(object? s, EventArgs e)
        {
            while (Queue.TryDequeue(out var job))
            {
                try { job.tcs.SetResult(Ops.Dispatch(job.route, job.body)); }
                catch (System.Exception ex) { job.tcs.SetException(ex); }
            }
        }
    }

    // Write confinement + audit trail.
    static class Guard
    {
        public static readonly string Root = Path.GetFullPath(
            Environment.GetEnvironmentVariable("AGBIM_BRIDGE_ROOT")
            ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "AgbimOutput"));
        static readonly object Lock = new();

        // Accepts a bare file name only; resolves inside Root; .dwg only; no overwrite unless asked.
        public static string OutputPath(string name, bool overwrite)
        {
            if (string.IsNullOrWhiteSpace(name) || name != Path.GetFileName(name))
                throw new ArgumentException("name must be a bare file name (no folders)");
            if (!name.EndsWith(".dwg", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("only .dwg output");
            var full = Path.GetFullPath(Path.Combine(Root, name));
            if (!full.StartsWith(Root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                throw new UnauthorizedAccessException("path escapes output root");
            if (File.Exists(full) && !overwrite)
                throw new IOException($"{name} exists in output root; pass overwrite=true");
            return full;
        }

        public static JsonNode Audited(string route, JsonNode? args, Func<JsonNode> f)
        {
            var t0 = DateTime.UtcNow;
            try
            {
                var res = f();
                bool? ok = res is JsonObject o && o["ok"] is JsonNode n ? (bool)n : null;
                Write(route, args, ok == false ? "unverified" : ok == true ? "ok" : "queued", res, null, t0);
                return res;
            }
            catch (System.Exception e)
            {
                Write(route, args, "error", null, e.GetBaseException().Message, t0);
                throw;
            }
        }

        static void Write(string route, JsonNode? args, string outcome, JsonNode? res, string? err, DateTime t0)
        {
            var a = args?.DeepClone() as JsonObject;
            if (a != null && a.ContainsKey("model")) a["model"] = "(omitted)";
            var line = new JsonObject { ["ts"] = t0.ToString("o"), ["ms"] = (DateTime.UtcNow - t0).TotalMilliseconds,
                ["route"] = route, ["args"] = a, ["outcome"] = outcome,
                ["result"] = res?.DeepClone(), ["error"] = err, ["user"] = Environment.UserName };
            lock (Lock) File.AppendAllText(Path.Combine(Root, "bridge_audit.jsonl"), line.ToJsonString() + "\n");
        }
    }

    static class Ops
    {
        public static JsonNode Dispatch(string route, JsonNode? b) => route switch
        {
            "/status" => Status(),
            "/extract" => Extract(),
            "/draw" => Guard.Audited(route, b, () => Draw(b!["model"]!)),
            "/command" => Guard.Audited(route, b, () => Command((string)b!["command"]!)),
            "/open" => Guard.Audited(route, b, () => Open((string)b!["path"]!)),
            "/saveas" => Guard.Audited(route, b, () => SaveAs((string)b!["name"]!, (bool?)b["overwrite"] ?? false)),
            "/civil/alignments" => CivilSafe(() => Civil.Alignments(Doc())),
            "/civil/surfaces" => CivilSafe(() => Civil.Surfaces(Doc())),
            _ => throw new ArgumentException("unknown route " + route),
        };

        static Document Doc() => AcApp.DocumentManager.MdiActiveDocument
                                 ?? throw new InvalidOperationException("no open drawing");

        public static JsonObject Status()
        {
            var d = AcApp.DocumentManager.MdiActiveDocument;
            return new JsonObject
            {
                ["bridge"] = Plugin.Version, ["acad"] = AcApp.Version.ToString(),
                ["product"] = Civil.IsAvailable() ? "Civil3D" : "AutoCAD",
                ["document"] = d?.Name, ["insunits"] = d == null ? null : (int)d.Database.Insunits,
            };
        }

        // Same schema as the cloud AutoLISP extractor -> one PLAN code path for both channels.
        static JsonNode Extract()
        {
            var doc = Doc(); var db = doc.Database; var ents = new JsonArray();
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
                foreach (ObjectId id in ms)
                {
                    var ent = tr.GetObject(id, OpenMode.ForRead) as Entity;
                    JsonObject? o = ent switch
                    {
                        Line l => E("LINE", l.Layer, l.StartPoint, l.EndPoint),
                        Polyline p => PolyNode(p),
                        BlockReference br => Ins(br, tr),
                        Circle c => With(E("CIRCLE", c.Layer, c.Center), "radius", c.Radius),
                        DBText t => With(E("TEXT", t.Layer, t.Position), "text", t.TextString),
                        MText m => With(E("TEXT", m.Layer, m.Location), "text", m.Text),
                        _ => null,
                    };
                    if (o != null) { o["handle"] = ent!.Handle.ToString(); ents.Add(o); }
                }
                tr.Commit();
            }
            return new JsonObject { ["insunits"] = (int)db.Insunits, ["entities"] = ents };
        }

        static JsonObject E(string type, string layer, params Point3d[] pts)
        {
            var a = new JsonArray();
            foreach (var p in pts) a.Add(new JsonArray(p.X, p.Y));
            return new JsonObject { ["type"] = type, ["layer"] = layer, ["pts"] = a };
        }
        static JsonObject With(JsonObject o, string k, JsonNode? v) { o[k] = v; return o; }
        static JsonObject PolyNode(Polyline p)
        {
            var pts = new Point3d[p.NumberOfVertices];
            for (int i = 0; i < pts.Length; i++) pts[i] = p.GetPoint3dAt(i);
            return With(E("LWPOLYLINE", p.Layer, pts), "closed", p.Closed);
        }
        static JsonObject Ins(BlockReference br, Transaction tr)
        {
            var btr = (BlockTableRecord)tr.GetObject(br.IsDynamicBlock ? br.DynamicBlockTableRecord : br.BlockTableRecord, OpenMode.ForRead);
            var o = E("INSERT", br.Layer, br.Position);
            o["name"] = btr.Name; o["scale"] = br.ScaleFactors.X; o["rotation"] = br.Rotation;
            try { var ex = br.GeometricExtents; o["width"] = Math.Max(ex.MaxPoint.X - ex.MinPoint.X, ex.MaxPoint.Y - ex.MinPoint.Y); } catch { }
            return o;
        }

        // canonical-bim/1 -> AutoCAD linework (mm drawing assumed). Returns created handles.
        static JsonNode Draw(JsonNode model)
        {
            var doc = Doc(); var db = doc.Database; var handles = new JsonArray();
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForWrite);
                void Add(Entity e, string layer) { EnsureLayer(db, tr, layer); e.Layer = layer; ms.AppendEntity(e); tr.AddNewlyCreatedDBObject(e, true); handles.Add(e.Handle.ToString()); }
                foreach (var w in model["walls"]!.AsArray())
                {
                    var a = P(w!["start"]!); var b = P(w["end"]!); double t = (double)w["thickness"]!;
                    var n = (b - a).GetNormal().GetPerpendicularVector() * (t / 2);
                    Add(new Line(a + n, b + n), "A-WALL"); Add(new Line(a - n, b - n), "A-WALL");
                }
                foreach (var c in model["columns"]!.AsArray())
                {
                    var ctr = P(c!["center"]!); double hw = (double)c["width"]! / 2, hd = (double)c["depth"]! / 2;
                    var pl = new Polyline(); int i = 0;
                    foreach (var (dx, dy) in new[] { (-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd) })
                        pl.AddVertexAt(i++, new Point2d(ctr.X + dx, ctr.Y + dy), 0, 0, 0);
                    pl.Closed = true; Add(pl, "S-COLS");
                }
                tr.Commit();
            }
            // Report what is confirmed in the database after commit, not what we attempted.
            int confirmed = 0;
            using (doc.LockDocument())
            using (var tr = db.TransactionManager.StartOpenCloseTransaction())
            {
                foreach (var h in handles)
                {
                    var hd = new Handle(Convert.ToInt64((string)h!, 16));
                    if (db.TryGetObjectId(hd, out var id) && !id.IsErased && tr.GetObject(id, OpenMode.ForRead) is Entity) confirmed++;
                }
            }
            return new JsonObject { ["attempted"] = handles.Count, ["verified_in_db"] = confirmed,
                                    ["ok"] = confirmed == handles.Count, ["handles"] = handles };
        }
        static Point3d P(JsonNode a) => new((double)a[0]!, (double)a[1]!, 0);
        static void EnsureLayer(Database db, Transaction tr, string name)
        {
            var lt = (LayerTable)tr.GetObject(db.LayerTableId, OpenMode.ForRead);
            if (lt.Has(name)) return;
            lt.UpgradeOpen(); var r = new LayerTableRecord { Name = name };
            lt.Add(r); tr.AddNewlyCreatedDBObject(r, true);
        }

        static JsonNode Command(string cmd)
        {
            Doc().SendStringToExecute(cmd.EndsWith("\n") ? cmd : cmd + "\n", true, false, false);
            // Honest result: SendStringToExecute is fire-and-forget; nothing is confirmed here.
            return new JsonObject { ["queued"] = cmd, ["executed"] = false,
                                    ["verified"] = false, ["next"] = "call /extract to confirm the effect" };
        }

        // Read-only open; only existing .dwg/.dxf files.
        static JsonNode Open(string path)
        {
            var full = Path.GetFullPath(path);
            var ext = Path.GetExtension(full).ToLowerInvariant();
            if (ext != ".dwg" && ext != ".dxf") throw new ArgumentException("only .dwg/.dxf");
            if (!File.Exists(full)) throw new FileNotFoundException(full);
            var d = AcApp.DocumentManager.Open(full, true /* forReadOnly */);
            var st = Status(); st["read_only"] = d.IsReadOnly; st["ok"] = d.IsReadOnly;
            return st;
        }

        // Saves a COPY (Wblock clone) inside the output root. The open drawing keeps its original
        // file association, so the user's next Ctrl+S still goes to the original file.
        static JsonNode SaveAs(string name, bool overwrite)
        {
            var target = Guard.OutputPath(name, overwrite);
            var doc = Doc(); var src = doc.Database;
            int srcCount;
            using (doc.LockDocument())
            {
                srcCount = CountModelSpace(src);
                using var copy = src.Wblock();           // full copy, detached from the document
                copy.SaveAs(target, DwgVersion.Current);
            }
            // Verify after write: file exists, re-readable, same entity count; original untouched.
            var fi = new FileInfo(target);
            int readBack;
            using (var check = new Database(false, true))
            {
                check.ReadDwgFile(target, FileOpenMode.OpenForReadAndAllShare, true, "");
                readBack = CountModelSpace(check);
            }
            bool assocKept = !string.Equals(Path.GetFullPath(src.Filename ?? ""), target, StringComparison.OrdinalIgnoreCase);
            bool ok = fi.Exists && fi.Length > 0 && readBack == srcCount && assocKept;
            return new JsonObject { ["path"] = target, ["bytes"] = fi.Exists ? fi.Length : 0,
                ["entities_source"] = srcCount, ["entities_readback"] = readBack,
                ["original_association_kept"] = assocKept, ["document_file"] = src.Filename, ["ok"] = ok };
        }

        static int CountModelSpace(Database db)
        {
            int n = 0;
            using var tr = db.TransactionManager.StartOpenCloseTransaction();
            var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
            foreach (ObjectId _ in ms) n++;
            return n;
        }

        static JsonNode CivilSafe(Func<JsonNode> f)
        {
            if (!Civil.IsAvailable()) throw new NotSupportedException("Civil 3D API not loaded: this is plain AutoCAD");
            return f();
        }
    }
}
