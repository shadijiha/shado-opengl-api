workspace "shado-opengl-api"
	startproject "shado-editor"

	configurations
	{
		"Debug",
		"Release",
		"Dist"
	}

	-- Architecture is platform dependent. Apple Silicon is arm64, while
	-- Windows/Linux desktop builds target x86_64.
	filter "system:windows"
		architecture "x64"
		-- Use a valid modern Windows SDK for EVERY project in the workspace.
		-- Some vendored projects (e.g. Coral.Native) don't set this themselves;
		-- without it, projects that include <Windows.h> fail to compile with
		-- "undeclared identifier" errors in WinBase.h (stale/8.1 SDK fallback).
		systemversion "latest"
		-- Target Windows 10 (0x0A00). Defining these as compiler macros (rather
		-- than relying on sdkddkver.h defaults) guarantees the modern Win32 API
		-- surface is available regardless of header include order — otherwise
		-- winnt.h/WinBase.h emit "undeclared identifier" for symbols gated behind
		-- _WIN32_WINNT (SRWLOCK, CONDITION_VARIABLE, ...).
		defines { "_WIN32_WINNT=0x0A00", "WINVER=0x0A00" }
	filter "system:linux"
		architecture "x64"
	filter "system:macosx"
		architecture "ARM64"
	filter {}

-- When generating Makefiles (gmake2) we build the native C/C++ code only.
-- The C# managed assemblies (Coral.Managed, Shado-script-core) are portable
-- .NET assemblies that are compiled separately with `dotnet build` and loaded
-- at runtime by the scripting host, so we exclude them from the native
-- workspace to avoid the (flaky) gmake2 C# toolchain. This mirrors Coral's own
-- cross-platform build scripts.
BUILD_CSHARP = not (_ACTION == "gmake2" or _ACTION == "gmake")

outputdir = "%{cfg.buildcfg}-%{cfg.system}-%{cfg.architecture}"

-- Include deirectories relative to root folder
IncludeDir = {}
IncludeDir["GLFW"] = "%{wks.location}/shado-opengl-api/vendor/GLFW/include"
IncludeDir["GLEW"] = "%{wks.location}/shado-opengl-api/vendor/GLEW/include"
IncludeDir["imgui"] = "%{wks.location}/shado-opengl-api/vendor/imgui"
IncludeDir["glm"] = "%{wks.location}/shado-opengl-api/vendor/glm"
IncludeDir["spdlog"] = "%{wks.location}/shado-opengl-api/vendor/spdlog/include"
IncludeDir["yaml_cpp"] = "%{wks.location}/shado-opengl-api/vendor/yaml-cpp/include"
IncludeDir["box2d"] = "%{wks.location}/shado-opengl-api/vendor/box2d/include"
IncludeDir["entt"] = "%{wks.location}/shado-opengl-api/vendor/entt/include"
IncludeDir["ImGuizmo"] = "%{wks.location}/shado-opengl-api/vendor/ImGuizmo"
IncludeDir["filewatch"] = "%{wks.location}/shado-opengl-api/vendor/filewatch"
IncludeDir["Coral"] = "%{wks.location}/shado-opengl-api/vendor/Coral/Coral.Native/include"
IncludeDir["CoralSrc"] = "%{wks.location}/shado-opengl-api/vendor/Coral/Coral.Native/Source"
IncludeDir["msdfgen"] = "%{wks.location}/shado-opengl-api/vendor/msdf-atlas-gen/msdfgen"
IncludeDir["msdf_atlas_gen"] = "%{wks.location}/shado-opengl-api/vendor/msdf-atlas-gen/msdf-atlas-gen"
IncludeDir["shado_bin_serialization"] = "%{wks.location}/shado-opengl-api/vendor/shado-bin-serialization/shado-bin-serialization/src"

group "Dependancies"
	if BUILD_CSHARP then
		include "shado-opengl-api/vendor/Coral/Coral.Managed"
	end
	include "shado-opengl-api/vendor/Coral/Coral.Native"
	include "shado-opengl-api/vendor/GLFW"
	include "shado-opengl-api/vendor/GLEW"
	include "shado-opengl-api/vendor/imgui"
	include "shado-opengl-api/vendor/yaml-cpp"
	include "shado-opengl-api/vendor/box2d"
	include "shado-opengl-api/vendor/msdf-atlas-gen"
	include "shado-opengl-api/vendor/shado-bin-serialization/shado-bin-serialization"
group ""

-- macOS/Linux settings for vendored projects whose own premake files only
-- cover Windows. They are set here, not inside the submodules, so that a fresh
-- clone builds without local edits to third-party code.
project "freetype"
	-- The zlib copy bundled with this freetype does not compile on macOS/Linux
	-- (its old zconf.h leaves `Byte` undefined there). Use the system zlib.
	filter "system:macosx or linux"
		defines { "FT_CONFIG_OPTION_SYSTEM_ZLIB" }
	filter "system:linux"
		pic "On"
	filter {}

project "shado-bin-serialization"
	-- Its headers use std::optional and friends, and the project only sets a
	-- C++ standard for Windows; clang and gcc would fall back to their default.
	filter "system:macosx or linux"
		cppdialect "C++20"
	filter {}

include "shado-opengl-api"
include "sandbox"
include "shado-editor"

if BUILD_CSHARP then
	include "Shado-script-core"
end

-- On macOS/Linux the Visual C++ projects are in the solution to be looked at, not to be built:
-- MSBuild has no Visual C++ targets there, and make builds the native code.
if _ACTION and _ACTION:find("^vs") and os.host() ~= "windows" then
	-- Marked as not built, they leave a whole-solution build to the C# projects, which do build.
	workspace "shado-opengl-api"
		filter "not language:C#"
			if excludefrombuild then
				excludefrombuild "On"
			else
				flags { "ExcludeFromBuild" } -- premake before 5.0.0
			end
		filter {}

	-- The .NET SDK's MSBuild refuses to even open a .vcxproj whose Visual C++ imports are missing
	-- (MSB4278), and an IDE then shows the project as failed. Imported only where they exist, the
	-- project opens and its files are listed.
	require("vstudio")
	local vc2010 = premake.vstudio.vc2010
	for writer, file in pairs({
		importDefaultProps = "Microsoft.Cpp.Default.props",
		importLanguageSettings = "Microsoft.Cpp.props",
		importLanguageTargets = "Microsoft.Cpp.targets",
	}) do
		if vc2010[writer] then
			premake.override(vc2010, writer, function(base, prj)
				local import = "$(VCTargetsPath)\\" .. file
				premake.w('<Import Project="%s" Condition="Exists(\'%s\')" />', import, import)
			end)
		end
	end
end
