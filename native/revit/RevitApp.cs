// The AppBundle side: how the Revit reader is reached from the cloud.
//
// The engine runs Revit in core-console mode with this bundle loaded. Revit hands
// a DB application only a ControlledApplication (which has no OpenDocumentFile -
// checked against RevitAPI.dll 2026, see native/tools/api-dump), so the document
// arrives through Autodesk's own Design Automation bridge
// (DesignAutomationBridge.DesignAutomationReadyEvent, package
// Autodesk.Forge.DesignAutomation.Revit 2027.0.0): its event args carry a full
// Application, the open Document and the input file path.
//
// Two entries, because Revit hands out two different things:
//   RevitApp     : IExternalDBApplication - the Design Automation entry. Subscribes
//                  to the ready event and reads the document the engine opened.
//   RevitCommand : IExternalCommand       - for a Revit session that calls the
//                  command directly; opens ADSK_SCENE_INPUT (or the active
//                  document) and reads it.
//
// Output: the canonical document, written to ADSK_SCENE_OUTPUT when that is set,
// otherwise to scene.json in the current directory (the Design Automation work
// item's working directory, where the activity's `put` argument picks it up).
//
// State: COMPILED against RevitAPI.dll 2026.4.0 + DesignAutomationBridge 2027.0.0.
// NEVER RUN: no Design Automation WorkItem has been submitted from this tree.

using System;
using System.Collections.Generic;
using System.IO;
using AdskScene;
using Autodesk.Revit.ApplicationServices;
using Autodesk.Revit.Attributes;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using DesignAutomationFramework;

namespace AdskScene.Revit
{
    internal static class Entry
    {
        public static string OutputPath()
        {
            string output = Environment.GetEnvironmentVariable("ADSK_SCENE_OUTPUT");
            return string.IsNullOrEmpty(output) ? "scene.json" : output;
        }

        public static void Write(Scene scene, string output)
        {
            File.WriteAllText(output, scene.ToJson());
        }

        public static void WriteRefusal(string refusal, string detail, string output)
        {
            File.WriteAllText(output, Json.Write(new Dictionary<string, object>
            {
                { "schema", "instinct.scene/1" },
                { "program", "revit" },
                { "refused", refusal },
                { "detail", detail },
            }));
        }

        /// <summary>The Design Automation path: the engine opened the input file.</summary>
        public static void FromDesignAutomation(object sender, DesignAutomationReadyEventArgs e)
        {
            string output = OutputPath();
            try
            {
                DesignAutomationData data = e.DesignAutomationData;
                if (data == null || data.RevitDoc == null)
                {
                    WriteRefusal("no_document", "the ready event carried no open Revit document", output);
                    return;
                }
                Reader.Host = data.RevitApp;
                Scene scene = new Reader().ReadDocument(data.RevitDoc, data.FilePath, false);
                Write(scene, output);
                e.Succeeded = true;
            }
            catch (Exception ex)
            {
                e.Succeeded = false;
                WriteRefusal(ex.GetType().Name, ex.Message, output);
            }
        }

        /// <summary>The in-product path: a command invoked inside a Revit session.</summary>
        public static void FromCommand(UIApplication uiApp)
        {
            string output = OutputPath();
            try
            {
                Reader.Host = uiApp.Application;

                string input = Environment.GetEnvironmentVariable("ADSK_SCENE_INPUT");
                Scene scene;
                if (!string.IsNullOrEmpty(input))
                {
                    scene = new Reader().Read(input);
                }
                else
                {
                    Document open = uiApp.ActiveUIDocument != null ? uiApp.ActiveUIDocument.Document : null;
                    if (open == null)
                    {
                        WriteRefusal("no_document", "no input path was given and no document is active", output);
                        return;
                    }
                    scene = new Reader().ReadDocument(open, open.PathName, false);
                }
                Write(scene, output);
            }
            catch (Exception ex)
            {
                WriteRefusal(ex.GetType().Name, ex.Message, output);
            }
        }
    }

    [Transaction(TransactionMode.ReadOnly)]
    [Regeneration(RegenerationOption.Manual)]
    public sealed class RevitCommand : IExternalCommand
    {
        public Result Execute(ExternalCommandData commandData, ref string message, ElementSet elements)
        {
            Entry.FromCommand(commandData.Application);
            return Result.Succeeded;
        }
    }

    public sealed class RevitApp : IExternalDBApplication
    {
        public ExternalDBApplicationResult OnStartup(ControlledApplication application)
        {
            DesignAutomationBridge.DesignAutomationReadyEvent += Entry.FromDesignAutomation;
            return ExternalDBApplicationResult.Succeeded;
        }

        public ExternalDBApplicationResult OnShutdown(ControlledApplication application)
        {
            DesignAutomationBridge.DesignAutomationReadyEvent -= Entry.FromDesignAutomation;
            return ExternalDBApplicationResult.Succeeded;
        }
    }
}
