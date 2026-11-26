from pathlib import Path

backend = Path(SPECPATH)

analysis = Analysis(
    [str(backend / "windows_launcher.py")],
    datas=[
        (str(backend.parent / "static"), "static"),
        (str(backend / "migrations" / "env.py"), "migrations"),
        (str(backend / "migrations" / "versions" / "*.py"), "migrations/versions"),
    ],
    excludes=["pytest"],
)
exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    name="PrinterWatcher",
    console=True,
    upx=False,
)
