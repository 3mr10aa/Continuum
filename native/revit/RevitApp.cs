// The AppBundle side: how the Revit reader is reached, through the same Design
// Automation line the repository already uses (client/adsk_da_client.py submits
// an AppBundle to an engine). No second Revit route is invented here.
//
// Two entries, because Revit hands out two different things depending on which
// kind of add-in it loads:
//
//   RevitCommand : IExternalCommand  - Revit calls Execute with an
//       ExternalCommandData, whose .Application is a UIApplication, and
//       UIApplication.Application is the only Revit type with
//       OpenDocumentFile(string). This is the path that can open a file.
//   RevitApp : IExternalDBApplication - startup only. ControlledApplication has
//       no OpenDocumentFile (checked against RevitAPI.dll 2026, see
//       tools/api-dump), so this entry can only report that it was started
//       without a document handle.
//
// State: COMPILED against RevitAPI.dll / RevitAPIUI.dll for Revit 2026.
// NEVER RUN: no Revit engine run has been made from this tree, so which of the
// two entries the Design Automation engine invokes is not established here.

using System;
using System.Collections.Generic;
using System.IO;
using Autodesk.Revit.ApplicationServices;
using Autodesk.Revit.Attributes;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace AdskScene.Revit
{
    internal static class Entry
    {
        public static void Run(UIApplication uiApp)
        {
            Reader.Host = uiApp.Application;

            string input = Environment.GetEnvironmentVariable("ADSK_SCENE_INPUT");
            string output = Environment.GetEnvironmentVariable("ADSK_SCENE_OUTPUT");
            if (string.IsNullOrEmpty(output)) output = "scene.json";

            if (string.IsNullOrEmpty(input))
            {
                File.WriteAllText(output, Json.Write(new Dictionary<string, object>
                {
                    { "schema", "instinct.scene/1" },
                    { "program", "revit" },
                    { "refused", "no_input" },
                    { "detail", "ADSK_SCENE_INPUT is not set; no file was read" },
                }));
                return;
            }

            try
            {
                Scene scene = new Reader().Read(input);
                File.WriteAllText(output, scene.ToJson());
            }
            catch (Exception ex)
            {
                File.WriteAllText(output, Json.Write(new Dictionary<string, object>
                {
                    { "schema", "instinct.scene/1" },
                    { "program", "revit" },
                    { "refused", ex.GetType().Name },
                    { "detail", ex.Message },
                }));
            }
        }
    }

    [Transaction(TransactionMode.ReadOnly)]
    [Regeneration(RegenerationOption.Manual)]
    public sealed class RevitCommand : IExternalCommand
    {
        public Result Execute(ExternalCommandData commandData, ref string message, ElementSet elements)
        {
            Entry.Run(commandData.Application);
            return Result.Succeeded;
        }
    }

    public sealed class RevitApp : IExternalDBApplication
    {
        public ExternalDBApplicationResult OnStartup(ControlledApplication application)
        {
            string output = Environment.GetEnvironmentVariable("ADSK_SCENE_OUTPUT");
            if (string.IsNullOrEmpty(output)) output = "scene.json";
            File.WriteAllText(output, Json.Write(new Dictionary<string, object>
            {
                { "schema", "instinct.scene/1" },
                { "program", "revit" },
                { "refused", "ProductNotInstalledException" },
                { "detail", "started as a DB application: Revit gives this entry a ControlledApplication, " +
                            "which has no OpenDocumentFile, so no file could be opened. The command entry does the reading." },
            }));
            return ExternalDBApplicationResult.Succeeded;
        }

        public ExternalDBApplicationResult OnShutdown(ControlledApplication application)
        {
            return ExternalDBApplicationResult.Succeeded;
        }
    }
}
