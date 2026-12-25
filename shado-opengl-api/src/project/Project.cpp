#include "Project.h"

#include <cstdlib>
#include <fstream>

#include "Application.h"
#include "ProjectSerializer.h"
#include "asset/AssetManager.h"
#include "script/ScriptEngine.h"
#include "util/FileSystem.h"
#include "scene/Scene.h"

namespace Shado {
    std::filesystem::path Project::GetRelativePath(const std::filesystem::path& path) {
        return std::filesystem::relative(path, m_ProjectDirectory);
    }

    std::shared_ptr<AssetManagerBase> Project::GetAssetManager() const {
        return m_AssetManager;
    }

    std::shared_ptr<RuntimeAssetManager> Project::GetRuntimeAssetManager() const {
        return std::static_pointer_cast<RuntimeAssetManager>(m_AssetManager);
    }

    std::shared_ptr<EditorAssetManager> Project::GetEditorAssetManager() const {
        return std::static_pointer_cast<EditorAssetManager>(m_AssetManager);
    }

    void Project::ReloadScriptEngine() {
        auto& scriptEngine = ScriptEngine::GetMutable();
        scriptEngine.Shutdown();
        scriptEngine.Initialize(this);
        scriptEngine.LoadProjectAssembly();
    }

    void Project::SetActive(const Ref<Project>& project) {
        if (s_ActiveProject)
            ScriptEngine::GetMutable().Shutdown();

        s_ActiveProject = project;
        if (s_ActiveProject)
            ScriptEngine::GetMutable().Initialize(s_ActiveProject);
    }

    Ref<Project> Project::New() {
        SetActive(CreateRef<Project>());
        Application::dispatchEvent(ProjectChangedEvent(s_ActiveProject));
        return s_ActiveProject;
    }

    Ref<Project> Project::Load(const std::filesystem::path& path) {
        Ref<Project> project = CreateRef<Project>();

        ProjectSerializer serializer(project);
        if (serializer.Deserialize(path)) {
            project->m_ProjectDirectory = path.parent_path();
            SetActive(project);

            std::shared_ptr<EditorAssetManager> editorAssetManager = std::make_shared<EditorAssetManager>();
            s_ActiveProject->m_AssetManager = editorAssetManager;
            editorAssetManager->DeserializeAssetRegistry();

            Application::dispatchEvent(ProjectChangedEvent(s_ActiveProject));
            return s_ActiveProject;
        }

        return nullptr;
    }

    bool Project::SaveActive(const std::filesystem::path& path) {
        ProjectSerializer serializer(s_ActiveProject);
        if (serializer.Serialize(path)) {
            s_ActiveProject->m_ProjectDirectory = path.parent_path();

            Application::dispatchEvent(ProjectChangedEvent(s_ActiveProject));
            return true;
        }

        return false;
    }

    ProjectChangedEvent::ProjectChangedEvent(const Ref<Project>& project)
        : m_Project(project) {
    }

    /************************************************************
     * 
     *
     */

    const ProjectConfig& ProjectUtils::GenerateNewProject(const std::filesystem::path& fullpathToSProjFile) {
        const auto& path = fullpathToSProjFile;

        Ref<Project> project = CreateRef<Project>();
        std::string projectName = std::filesystem::path(path).filename().replace_extension().string();
        std::filesystem::path projectPath = std::filesystem::path(path).parent_path() / projectName;

        // Create project root directory
        FileSystem::NewDirectory(projectPath);

        project->GetConfig().Name = projectName;
        project->GetConfig().StartScene = "main.shadoscene";

        project->GetConfig().AssetDirectory = projectPath / "Assets";
        project->GetConfig().ScriptModulePath = projectPath / "bin" / "Release-windows-x86_64" / projectName / (
            projectName + ".dll");

        // Create folders
        FileSystem::NewDirectory(project->GetConfig().AssetDirectory);
        //FileSystem::NewDirectory(project->GetConfig().ScriptModulePath.parent_path());
        FileSystem::NewDirectory(projectPath / "src");

        try {
            Project::SetActive(project);
        }
        catch (const std::runtime_error& e) {
            SHADO_CORE_ERROR("Failed to set active project: {0}", e.what());
        }
        Project::SaveActive(projectPath / (projectName + ".sproj"));

        // Fills the project's name into a generated file.
        auto withProjectName = [&projectName](std::string text) {
            const std::string placeholder = "@PROJECT_NAME@";
            for (size_t at = text.find(placeholder); at != std::string::npos; at = text.find(placeholder, at + projectName.size()))
                text.replace(at, placeholder.size(), projectName);
            return text;
        };

        // The project's premake script. It finds the engine through the SHADO_DIR environment
        // variable (the engine's scripts/setup.py sets it), so a project can live anywhere on
        // disk and nothing from the engine, such as a premake executable, is copied into it.
        {
            std::string script = R"(-- C# scripts of a Shado game project.
-- Generate the solution, and on macOS/Linux build the scripts, with the engine's setup script:
--     python <engine folder>/scripts/setup.py --project <this folder>

-- The engine folder. The engine's scripts/setup.py sets SHADO_DIR.
local ShadoDir = os.getenv("SHADO_DIR")
if not ShadoDir then
	error("SHADO_DIR is not set. Run scripts/setup.py in the Shado engine folder, then open a new terminal.")
end
local RootDir = path.getabsolute(ShadoDir) .. "/"
include(RootDir .. "premake/solution_items.lua")
include(path.join(RootDir, "shado-opengl-api", "vendor", "Coral", "Premake", "CSExtensions.lua"))

workspace "@PROJECT_NAME@"
	architecture "x64"

	configurations
	{
		"Debug",
		"Release",
		"Dist"
	}

outputdir = "%{cfg.buildcfg}-%{cfg.system}-%{cfg.architecture}"

group "Shado"
	include(RootDir .. "shado-opengl-api/vendor/Coral/Coral.Managed")
	include(RootDir .. "Shado-script-core")
group ""

project "@PROJECT_NAME@"
	kind "SharedLib"
	language "C#"
	dotnetframework "net9.0"

	targetdir ("bin/" .. outputdir .. "/%{prj.name}")
	objdir ("bin-int/" .. outputdir .. "/%{prj.name}")

	propertytags {
		{ "AppendTargetFrameworkToOutputPath", "false" },
		{ "Nullable", "enable" },
	}

	configurations
	{
		"Release"
	}

	links
	{
		"Coral.Managed",
		"Shado-script-core"
	}

	files
	{
		"src/**.cs",
	}
)";
            std::ofstream luaFile(projectPath / "premake5.lua");
            luaFile << withProjectName(script);
            luaFile.close();
        }

        // How to set the project up, for whoever opens the folder later.
        {
            std::string readme = R"(# @PROJECT_NAME@

A Shado game project. C# scripts go in `src/`, assets in `Assets/`.

## Setting up the C# solution

Run the Shado engine's setup script on this folder. It generates `@PROJECT_NAME@.slnx`, and on macOS/Linux it also builds the scripts so the editor can load them. Run it again after adding or removing script files.

From this folder:

    Windows (PowerShell):  python "$env:SHADO_DIR\scripts\setup.py" --project .
    Windows (cmd):         python "%SHADO_DIR%\scripts\setup.py" --project .
    macOS / Linux:         python3 "$SHADO_DIR/scripts/setup.py" --project .

`SHADO_DIR` is the Shado engine folder. Running `scripts/setup.py` in the engine folder once sets it; open a new terminal afterwards. If it is not set, give the full path instead:

    python <engine folder>/scripts/setup.py --project <this folder>

On Windows, then open `@PROJECT_NAME@.slnx` in Visual Studio and build it in Release. On macOS/Linux, open it in JetBrains Rider to edit the scripts.
)";
            std::ofstream readmeFile(projectPath / "README.md");
            readmeFile << withProjectName(readme);
            readmeFile.close();
        }

        // Generate a sample C# class
        {
            std::ofstream sampleClass(projectPath / "src" / "SampleClass.cs");
            sampleClass << R"(
using System;
using System.Collections.Generic;
using Shado;
using Shado.Editor;

namespace )" + projectName + R"( {
	public class SampleClass : Entity {
		protected override void OnCreate() {
		}

		protected override void OnUpdate(float ts) {
		}
	}

#if false
	[EditorTargetType(typeof(SampleClass))]
	public class SampleClassEditor : Editor {
		protected override void OnEditorDraw() {
		}
	}
#endif
}
)";
            sampleClass.close();
        }

        // The solution is generated, and the scripts built, by the engine's setup script.
        const char* engineDir = std::getenv("SHADO_DIR");
        if (engineDir && *engineDir) {
            SHADO_CORE_INFO("Project created. To build its C# scripts run: python \"{0}\" --project \"{1}\"",
                            (std::filesystem::path(engineDir) / "scripts" / "setup.py").string(), projectPath.string());
        }
        else {
            SHADO_CORE_WARN("Project created, but SHADO_DIR is not set, so its premake5.lua cannot find the engine. "
                            "Run scripts/setup.py in the engine folder once, then: "
                            "python scripts/setup.py --project \"{0}\"", projectPath.string());
        }

        return project->GetConfig();
    }
}
