-- C# scripts of a Shado game project.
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

workspace "Test123"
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

project "Test123"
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
