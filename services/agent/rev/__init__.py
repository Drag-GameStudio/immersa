"""The architecture of a compiled program: what a folder of .exe / .dll / .jar / .asar files is made of, without its source code.

scan.py    what is in the folder: every binary, its format, language and maker; what is the program's own and what is a library
tools.py   free open-source tools (Rizin, Ghidra, ILSpy, jadx) with pinned versions and checksums
unpack.py  Python (PyInstaller) and Electron programs: their files out of the .exe / .asar
native.py  machine code: functions, who calls whom, which part does what; pseudo-code of the important functions
build.py   all of it together: recovered source, the board, the logic and a report

The program is only read. It is never started, changed or sent anywhere, and nothing is written into its folder."""
