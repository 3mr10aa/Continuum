// The probe answers "is Civil 3D here?" without loading a type from
// accoremgd, acdbmgd, AecBaseMgd, AeccDbMgd. The Reader in this assembly holds members typed by that product
// (Civil 3D's own classes), so asking the Reader type itself makes the runtime
// resolve accoremgd, acdbmgd, AecBaseMgd, AeccDbMgd before Check() can answer: on a host without the product that
// surfaced as a raw FileNotFoundException wrapped in HostUnavailable, not as a
// named refusal. This type touches only the contract assembly, so the answer
// always names the product and the assemblies that were looked for.

using AdskScene;

namespace AdskScene.Civil3D
{
    public static class Probe
    {
        public static readonly string[] Assemblies = new[] { "accoremgd", "acdbmgd", "AecBaseMgd", "AeccDbMgd" };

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
