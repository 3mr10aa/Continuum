// refprobe: load one assembly, resolve one real type from it by reflection, and
// say which assembly and version that type came from.
//
// Why this exists: a compile is evidence that source binds to a reference
// assembly, not evidence that the reference assembly loads and exposes the type.
// On a machine with no Autodesk product, walking the reference path as far as it
// goes is the most a reader can be proved against.
//
// Two modes, and the difference is the finding:
//   runtime  the assembly loads into this process and the type resolves through
//            the normal reflection path.
//   metadata the assembly cannot load here (mixed-mode or wrong framework), so the
//            type is resolved from its metadata with MetadataLoadContext. The type
//            name and version still answer; the assembly cannot execute.
//
//   refprobe <assembly-path> <type-full-name> [dependency-directory]

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text;

namespace RefProbe
{
    public static class Program
    {
        public static int Main(string[] args)
        {
            if (args.Length < 2)
            {
                Console.Error.WriteLine("usage: refprobe <assembly-path> <type-full-name> [dependency-directory]");
                return 1;
            }

            bool signatures = args.Contains("--signatures");
            string assemblyPath = Path.GetFullPath(args[0]);
            string typeName = args[1];
            string dependencyDirectory = args.Length > 2 ? Path.GetFullPath(args[2]) : Path.GetDirectoryName(assemblyPath);

            if (!File.Exists(assemblyPath))
            {
                Console.Error.WriteLine("no such assembly: " + assemblyPath);
                return 3;
            }

            Console.WriteLine("assembly file  : " + assemblyPath);
            Console.WriteLine("assembly bytes : " + new FileInfo(assemblyPath).Length);
            Console.WriteLine("assembly sha256: " + Sha256(assemblyPath));
            Console.WriteLine("file version   : " + (System.Diagnostics.FileVersionInfo.GetVersionInfo(assemblyPath).FileVersion ?? "(none)"));
            Console.WriteLine("product version: " + (System.Diagnostics.FileVersionInfo.GetVersionInfo(assemblyPath).ProductVersion ?? "(none)"));
            Console.WriteLine("runtime        : " + System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription);

            var searched = new List<string>();
            AssemblyLoadContext.Default.Resolving += (context, name) =>
            {
                foreach (string directory in new[] { dependencyDirectory, Path.GetDirectoryName(assemblyPath) })
                {
                    if (string.IsNullOrEmpty(directory)) continue;
                    string candidate = Path.Combine(directory, name.Name + ".dll");
                    if (File.Exists(candidate))
                    {
                        searched.Add(candidate);
                        return context.LoadFromAssemblyPath(candidate);
                    }
                }
                return null;
            };

            if (!signatures)
            {
                try
                {
                    Assembly assembly = AssemblyLoadContext.Default.LoadFromAssemblyPath(assemblyPath);
                    Console.WriteLine("load           : runtime");
                    Console.WriteLine("loaded         : " + assembly.FullName);
                    return Report(assembly.GetType(typeName, throwOnError: false), typeName, "runtime", searched, false);
                }
                catch (Exception ex)
                {
                    Console.WriteLine("load           : FAILED in this process: " + ex.GetType().Name + ": " + ex.Message);
                    Console.WriteLine("load note      : resolving the type from metadata instead; an assembly that cannot load here cannot be exercised here");
                }
            }

            var paths = new List<string> { assemblyPath };
            foreach (string directory in new[] { dependencyDirectory, Path.GetDirectoryName(assemblyPath) }.Where(d => !string.IsNullOrEmpty(d)).Distinct())
            {
                paths.AddRange(Directory.GetFiles(directory, "*.dll"));
                paths.AddRange(Directory.GetFiles(directory, "*.exe"));
            }

            // MetadataLoadContext needs a core assembly to resolve System.Object and
            // friends. Use this process's own: a mixed-mode assembly can be read for
            // metadata even though it cannot be loaded or run here.
            string coreAssembly = typeof(object).Assembly.Location;
            paths.Add(coreAssembly);
            string runtimeDirectory = Path.GetDirectoryName(coreAssembly);
            if (!string.IsNullOrEmpty(runtimeDirectory))
            {
                paths.AddRange(Directory.GetFiles(runtimeDirectory, "*.dll"));
            }

            try
            {
                var resolver = new PathAssemblyResolver(paths.Distinct(StringComparer.OrdinalIgnoreCase));
                using (var context = new MetadataLoadContext(resolver, Path.GetFileNameWithoutExtension(coreAssembly)))
                {
                    Assembly metadata = context.LoadFromAssemblyPath(assemblyPath);
                    Console.WriteLine("load           : metadata only (MetadataLoadContext)");
                    Console.WriteLine("loaded         : " + metadata.FullName);
                    return Report(metadata.GetType(typeName, throwOnError: false), typeName, "metadata", searched, signatures);
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("load           : FAILED in metadata too: " + ex.GetType().Name + ": " + ex.Message);
                return 3;
            }
        }

        private static int Report(Type type, string typeName, string mode, List<string> searched, bool signatures)
        {
            if (type == null)
            {
                Console.WriteLine("type           : NOT FOUND: " + typeName);
                Console.WriteLine("dependency files used: " + (searched.Count == 0 ? "none" : string.Join(", ", searched)));
                return 2;
            }

            var references = new List<string>();
            foreach (AssemblyName reference in type.Assembly.GetReferencedAssemblies())
            {
                references.Add(reference.Name + " " + reference.Version);
            }
            Console.WriteLine("references     : " + (references.Count == 0 ? "none" : string.Join(", ", references)));
            Console.WriteLine("type           : " + type.FullName);
            Console.WriteLine("type assembly  : " + type.Assembly.FullName);
            Console.WriteLine("base type      : " + (type.BaseType == null ? "(none)" : type.BaseType.FullName));
            Console.WriteLine("kind           : " + (type.IsInterface ? "interface" : type.IsEnum ? "enum" : type.IsValueType ? "struct" : "class"));

            var members = new List<string>();
            foreach (MemberInfo member in type.GetMembers(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly))
            {
                members.Add(signatures ? member.MemberType + " " + SafeSignature(member) : member.MemberType + " " + member.Name);
                if (members.Count == 5) break;
            }
            Console.WriteLine("public members : " + (members.Count == 0 ? "none declared" : string.Join(" | ", members)));
            Console.WriteLine("resolved via   : " + mode);
            Console.WriteLine("dependency files used: " + (searched.Count == 0 ? "none" : string.Join(", ", searched)));
            return 0;
        }

        /// <summary>
        /// A member signature, or the failure to read one. A signature names the types
        /// the member binds to, which is the point of asking; when a dependency cannot
        /// be resolved the failure is the answer and is reported, not hidden.
        /// </summary>
        private static string SafeSignature(MemberInfo member)
        {
            try { return member.ToString(); }
            catch (Exception ex) { return "(signature unavailable: " + ex.GetType().Name + ")"; }
        }

        private static string Sha256(string path)
        {
            using (var stream = File.OpenRead(path))
            using (var sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(stream);
                var text = new StringBuilder(hash.Length * 2);
                foreach (byte b in hash) text.Append(b.ToString("x2"));
                return text.ToString();
            }
        }
    }
}
