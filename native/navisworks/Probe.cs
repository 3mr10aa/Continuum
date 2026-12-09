// The probe answers "is Navisworks here?" without loading a type from
// Autodesk.Navisworks.Api. The Reader in this assembly holds members typed by that product
// (Navisworks's own classes), so asking the Reader type itself makes the runtime
// resolve Autodesk.Navisworks.Api before Check() can answer: on a host without the product that
// surfaced as a raw FileNotFoundException wrapped in HostUnavailable, not as a
// named refusal. This type touches only the contract assembly, so the answer
// always names the product and the assemblies that were looked for.

using AdskScene;

namespace AdskScene.Navisworks
{
    public static class Probe
    {
        public static readonly string[] Assemblies = new[] { "Autodesk.Navisworks.Api" };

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
