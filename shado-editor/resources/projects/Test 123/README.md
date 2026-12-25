# Test123

A Shado game project. C# scripts go in `src/`, assets in `Assets/`.

## Setting up the C# solution

Run the Shado engine's setup script on this folder. It generates `Test123.slnx`, and on macOS/Linux it also builds the scripts so the editor can load them. Run it again after adding or removing script files.

From this folder:

    Windows (PowerShell):  python "$env:SHADO_DIR\scripts\setup.py" --project .
    Windows (cmd):         python "%SHADO_DIR%\scripts\setup.py" --project .
    macOS / Linux:         python3 "$SHADO_DIR/scripts/setup.py" --project .

`SHADO_DIR` is the Shado engine folder. Running `scripts/setup.py` in the engine folder once sets it; open a new terminal afterwards. If it is not set, give the full path instead:

    python <engine folder>/scripts/setup.py --project <this folder>

On Windows, then open `Test123.slnx` in Visual Studio and build it in Release. On macOS/Linux, open it in JetBrains Rider to edit the scripts.
