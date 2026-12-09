// The probe answers "is Revit here?" without loading a type from
// RevitAPI. The Reader in this assembly holds members typed by that product
// (Revit's own classes), so asking the Reader type itself makes the runtime
// resolve RevitAPI before Check() can answer: on a host without the product that
// surfaced as a raw FileNotFoundException wrapped in HostUnavailable, not as a
// named refusal. This type touches only the contract assembly, so the answer
// always names the product and the assemblies that were looked for.

using AdskScene;

namespace AdskScene.Revit
{
    public static class Probe
    {
        public static readonly string[] Assemblies = new[] { "RevitAPI" };

        public static string Check()
        {
            return Availability.FindMissing(typeof(Probe), Assemblies);
        }

        public static string Probed()
        {
            return Availability.Describe(typeof(Probe), Assemblies);
        }
    }
}
