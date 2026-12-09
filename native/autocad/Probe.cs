// The probe answers "is AutoCAD here?" without loading a type from acdbmgd,
// acCoreMgd or AcMgd. The Reader in this assembly holds members typed by that
// product (Database, Entity, Transaction), so asking the Reader type itself makes
// the runtime resolve the product assemblies before Check() can answer. This type
// touches only the contract assembly, so the answer always names the product and
// the assemblies that were looked for.

using AdskScene;

namespace AdskScene.AutoCAD
{
    public static class Probe
    {
        public static readonly string[] Assemblies = { "acdbmgd", "acCoreMgd" };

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
