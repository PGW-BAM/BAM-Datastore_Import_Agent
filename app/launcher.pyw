import sys, pathlib, traceback
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    import bam_launcher
    bam_launcher.main()
except Exception:
    # Last resort (pythonw has no console): the traceback goes to a file, one sentence to a message box.
    log = pathlib.Path.home() / ".bam_app" / "launcher.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(traceback.format_exc(), encoding="utf-8")
    except OSError:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, "Die App ließ sich nicht starten. Näheres steht in der Datei " + str(log),
                                         "BAM Data Store", 0x10)
    except Exception:
        pass
