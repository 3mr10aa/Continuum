// The canonical document, in C#. Same schema name and same field names as
// readers/canonical.py (instinct.scene/1), so the model layer above sees one
// shape whether the reader was written in Python or against a product's own API.
//
// Nothing here caps anything: a reader returns every node, property and
// reference the file holds, and records what it could not read in `unparsed`
// instead of dropping it.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;

namespace AdskScene
{
    /// <summary>One input point per program. Takes a file path, returns the canonical document.</summary>
    public interface ISceneReader
    {
        Scene Read(string path);
    }

    /// <summary>
    /// Thrown when the product a reader needs is not installed. Names the product,
    /// the assembly that was looked for, and where it was looked for. A reader that
    /// cannot reach its product must throw this, never return an empty scene: an
    /// empty scene is indistinguishable from a file with nothing in it.
    /// </summary>
    public sealed class ProductNotInstalledException : Exception
    {
        public string Product { get; private set; }
        public string AssemblyName { get; private set; }
        public string ProbedFor { get; private set; }

        public ProductNotInstalledException(string product, string assemblyName, string probedFor)
            : base(string.Format(CultureInfo.InvariantCulture,
                "{0} is not installed on this machine: assembly {1} was not found. Probed: {2}. " +
                "Nothing was read; this is a refusal, not an empty scene.",
                product, assemblyName, probedFor))
        {
            Product = product;
            AssemblyName = assemblyName;
            ProbedFor = probedFor;
        }
    }

    /// <summary>Thrown when a program has no entry point at all. Names what does exist.</summary>
    public sealed class NoEntryPointException : Exception
    {
        public string Program { get; private set; }
        public NoEntryPointException(string program, IEnumerable<string> known)
            : base(string.Format(CultureInfo.InvariantCulture,
                "no entry point for program {0}; programs with an entry point: {1}",
                program, string.Join(", ", new List<string>(known).ToArray())))
        {
            Program = program;
        }
    }

    public sealed class Scene
    {
        public string Schema = "instinct.scene/1";
        public string Program;
        public string ProgramVersion;
        public string Language;
        public string SceneFormat;
        public Dictionary<string, object> File = new Dictionary<string, object>();
        public object Data;
        public Dictionary<string, object> Counts = new Dictionary<string, object>();
        public List<object> Unparsed = new List<object>();
        public List<object> Warnings = new List<object>();

        /// <summary>Refuse a document that breaks the contract. A silent gap is worse.</summary>
        public Scene Check()
        {
            if (Schema != "instinct.scene/1")
                throw new InvalidOperationException("scene document schema " + Schema + ", expected instinct.scene/1");
            if (string.IsNullOrEmpty(Program)) throw new InvalidOperationException("scene document has no program");
            if (string.IsNullOrEmpty(Language)) throw new InvalidOperationException("scene document has no language");
            if (Data == null) throw new InvalidOperationException("scene document has no data");
            if (Unparsed.Count > 0 && !Counts.ContainsKey("unparsed"))
                throw new InvalidOperationException("unparsed entries present but not counted");
            return this;
        }

        public string ToJson()
        {
            var d = new Dictionary<string, object>
            {
                { "schema", Schema },
                { "program", Program },
                { "program_version", ProgramVersion },
                { "language", Language },
                { "scene_format", SceneFormat },
                { "file", File },
                { "data", Data },
                { "counts", Counts },
                { "unparsed", Unparsed },
                { "warnings", Warnings },
            };
            return Json.Write(d);
        }
    }

    /// <summary>Dependency-free JSON writer for the document above (netstandard2.0, no packages).</summary>
    public static class Json
    {
        public static string Write(object value)
        {
            var sb = new StringBuilder();
            WriteValue(sb, value);
            return sb.ToString();
        }

        private static void WriteValue(StringBuilder sb, object v)
        {
            if (v == null) { sb.Append("null"); return; }
            if (v is string) { WriteString(sb, (string)v); return; }
            if (v is bool) { sb.Append(((bool)v) ? "true" : "false"); return; }
            if (v is double) { sb.Append(((double)v).ToString("R", CultureInfo.InvariantCulture)); return; }
            if (v is float) { sb.Append(((float)v).ToString("R", CultureInfo.InvariantCulture)); return; }
            if (v is int || v is long || v is short || v is byte) { sb.Append(Convert.ToString(v, CultureInfo.InvariantCulture)); return; }
            if (v is decimal) { sb.Append(((decimal)v).ToString(CultureInfo.InvariantCulture)); return; }

            var dict = v as IDictionary<string, object>;
            if (dict != null)
            {
                sb.Append('{');
                bool first = true;
                foreach (var kv in dict)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    WriteString(sb, kv.Key);
                    sb.Append(':');
                    WriteValue(sb, kv.Value);
                }
                sb.Append('}');
                return;
            }

            var pairs = v as IEnumerable<KeyValuePair<string, object>>;
            if (pairs != null)
            {
                sb.Append('{');
                bool first = true;
                foreach (var kv in pairs)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    WriteString(sb, kv.Key);
                    sb.Append(':');
                    WriteValue(sb, kv.Value);
                }
                sb.Append('}');
                return;
            }

            var list = v as IEnumerable;
            if (list != null)
            {
                sb.Append('[');
                bool first = true;
                foreach (var item in list)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    WriteValue(sb, item);
                }
                sb.Append(']');
                return;
            }

            WriteString(sb, Convert.ToString(v, CultureInfo.InvariantCulture));
        }

        private static void WriteString(StringBuilder sb, string s)
        {
            sb.Append('"');
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
        }
    }

    /// <summary>
    /// Is the product this reader needs actually here? Pure reflection over assembly
    /// names, no product types touched, so it can run anywhere and answer honestly.
    /// Returns the first assembly name that could not be loaded, or null.
    /// </summary>
    public static class Availability
    {
        public static string FindMissing(params string[] assemblyNames)
        {
            foreach (var name in assemblyNames)
            {
                try { Assembly.Load(name); }
                catch (Exception) { return name; }
            }
            return null;
        }

        /// <summary>
        /// FindMissing, but willing to load a copy that sits beside
        /// <paramref name="anchor"/>'s assembly. A Probe runs before any product type
        /// has been resolved, so a plain Assembly.Load can fail on an assembly the
        /// reader itself would load a moment later; reporting that as missing would
        /// be wrong about the machine.
        /// </summary>
        public static string FindMissing(Type anchor, params string[] assemblyNames)
        {
            foreach (var name in assemblyNames)
            {
                string where = Locate(anchor, name);
                if (!where.StartsWith("loaded", StringComparison.Ordinal)) return name;
            }
            return null;
        }

        public static string Describe(params string[] assemblyNames)
        {
            return Describe(typeof(Availability), assemblyNames);
        }

        /// <summary>
        /// Describe, looking for copies beside <paramref name="anchor"/>'s assembly.
        /// The anchor matters: the first copy of this contract assembly to load wins
        /// for the whole process, so asking where this type lives answers for
        /// whichever reader happened to be called first. Each Probe passes itself.
        /// </summary>
        public static string Describe(Type anchor, params string[] assemblyNames)
        {
            var parts = new List<string>();
            foreach (var name in assemblyNames)
            {
                parts.Add(name + "=" + Locate(anchor, name));
            }
            return string.Join("; ", parts.ToArray());
        }

        /// <summary>
        /// What was actually found for one assembly: loaded, on disk beside this
        /// assembly but not loadable, or nowhere. "missing" alone was misleading:
        /// the 3ds Max reference assembly sits in the reader's own output folder
        /// and still cannot be loaded into a non-Windows process, and a report that
        /// calls that "missing" is wrong about the machine.
        /// </summary>
        public static string Locate(string assemblyName)
        {
            return Locate(typeof(Availability), assemblyName);
        }

        public static string Locate(Type anchor, string assemblyName)
        {
            try { Assembly.Load(assemblyName); return "loaded"; }
            catch (Exception) { }
            try
            {
                string here = anchor == null ? null : Path.GetDirectoryName(anchor.Assembly.Location);
                if (!string.IsNullOrEmpty(here))
                {
                    foreach (var extension in new[] { ".dll", ".exe" })
                    {
                        string candidate = Path.Combine(here, assemblyName + extension);
                        if (!File.Exists(candidate)) continue;
                        try
                        {
                            Assembly.LoadFrom(candidate);
                            return "loaded from beside the reader (" + assemblyName + extension + ")";
                        }
                        catch (Exception loadFailure)
                        {
                            return "file present beside the reader (" + assemblyName + extension +
                                   "), load failed: " + loadFailure.GetType().Name;
                        }
                    }
                }
            }
            catch (Exception) { }
            return "absent: no file beside the reader and not loadable in this process";
        }
    }
}
