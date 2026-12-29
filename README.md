# Shado Game engine (scroll for images)

This is simplified version of unity game engine written from scratch in C++.
This engine supports:

- Adding, moving and deleting entities (with a nice editor)
- Attaching components to entities (with entt)
- Adding physics components to entities (with box2D)
- Adding different cameras
- Scripting using C# with an API similar to unity

This engine was built from scratch and uses the following the following libraries and technologies:

- GLFW and GLEW
- OpenGL with GLSL 4.1 shaders
- box2d for physics
- entt for entity component system
- ImGui and ImGuizmo for UI
- spdlog for debug and logging
- glm for math
- mono as a bridge between C# and C++
- yaml Cpp for serialization

## Screenshots

Here's a demo of the physics system
![Physics system demo](https://github.com/shadijiha/shado-opengl-api/blob/main/shado-editor/assets/screenshots/runtime.gif?raw=true)

Here's a code snippet from the engine code (on the left in C++) and scripting code (on the right in C#)
![Code demo](https://github.com/shadijiha/shado-opengl-api/blob/main/shado-editor/assets/screenshots/code.jpg?raw=true)

## How to build and run?

Clone the main branch recursively <code>git clone --recursive https://github.com/shadijiha/shado-opengl-api.git</code>

<code>scripts/setup.py</code> sets the engine up on every platform. It gets what is missing by itself: the git submodules, premake, and on macOS/Linux a private copy of the .NET 9 SDK if no installed one will do. It also saves the engine folder in the <code>SHADO_DIR</code> environment variable, which game projects use to find the engine. Terminals opened afterwards have it. On macOS/Linux the script then starts a new shell in the terminal you ran it in, so that one has it too (<code>exit</code> goes back to the old shell); on Windows it prints the line to type there. Only the C++ compiler has to be installed already.

### Windows

- Run <code>python scripts/setup.py</code>
- Open <code>shado-opengl-api.slnx</code> in Visual Studio 2026, switch to release mode
- Build and run and enjoy!

### macOS (Apple Silicon)

- Run <code>python3 scripts/setup.py --run</code>. It builds everything and opens the editor.
- To edit code, open <code>shado-opengl-api.slnx</code> in JetBrains Rider. It lists every project. The C++ projects are there to be looked at: MSBuild cannot build Visual C++ projects outside Windows, so they are marked as not built, and Build Solution builds the C# projects. The C++ code is built by the script, with make.
- The script tells Rider which MSBuild to use (in <code>shado-opengl-api.sln.DotSettings.user</code>). Left to choose, Rider takes Mono's MSBuild for this solution where Mono is installed, and fails with <code>MSB4068</code>: a <code>.slnx</code> needs the MSBuild of the .NET SDK 9.0.200 or newer.
- The compiler is Apple's command line developer tools. If they are missing, run <code>xcode-select --install</code>.

### Linux (x86_64)

The same script runs on Linux, but the engine itself does not compile on Linux yet.

### Game projects

A game project has its own C# solution, whether you create it with File > New Project or use the sample in <code>shado-editor/resources/projects/Test 123</code>. Set it up with <code>python3 scripts/setup.py --project "shado-editor/resources/projects/Test 123"</code>. On Windows this generates the solution to build in Visual Studio. On macOS/Linux it also builds the scripts, so the editor can load them when you open the project.

A project finds the engine through <code>SHADO_DIR</code>, so it can live anywhere on disk. Each project has a <code>README.md</code> with the command to run from its own folder.
