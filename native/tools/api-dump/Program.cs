// Reads a .NET assembly's metadata without loading it and prints the members of
// the types asked for. Used to write the product readers against the real API
// surface instead of a remembered one.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;

class Program
{
    static int Main(string[] args)
    {
        // args: <assembly> <typeName> <memberFilter> [<dependencyDir>]
        string path = args[0];
        string typeName = args[1];
        string filter = args.Length > 2 ? args[2] : "";
        string depDir = args.Length > 3 ? args[3] : Path.GetDirectoryName(path);

        var paths = new List<string>(Directory.GetFiles(depDir, "*.dll"));
        string tpa = (string)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES");
        if (!string.IsNullOrEmpty(tpa))
            foreach (var p in tpa.Split(Path.PathSeparator)) if (File.Exists(p)) paths.Add(p);
        var resolver = new PathAssemblyResolver(paths);
        using (var mlc = new MetadataLoadContext(resolver))
        {
            Assembly asm = mlc.LoadFromAssemblyPath(Path.GetFullPath(path));
            if (typeName == "*")
            {
                foreach (var cand in asm.GetTypes().OrderBy(x => x.FullName))
                {
                    Console.WriteLine("TYPE " + cand.FullName + "  base=" + (cand.BaseType != null ? cand.BaseType.FullName : "-"));
                    foreach (var m in cand.GetMembers(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly).OrderBy(m => m.Name))
                        Console.WriteLine("    " + m.MemberType + " " + m);
                }
                return 0;
            }
            Type t = asm.GetType(typeName);
            if (t == null)
            {
                foreach (var cand in asm.GetTypes().Where(x => x.Name == typeName))
                {
                    Console.WriteLine("MATCH " + cand.FullName);
                }
                Console.WriteLine("TYPE NOT FOUND: " + typeName);
                return 2;
            }
            Console.WriteLine("TYPE " + t.FullName + "  base=" + (t.BaseType != null ? t.BaseType.FullName : "-"));
            foreach (var m in t.GetMembers(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly)
                                .Where(m => m.Name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0)
                                .OrderBy(m => m.Name))
            {
                Console.WriteLine("  " + m.MemberType + " " + m);
            }
        }
        return 0;
    }
}
