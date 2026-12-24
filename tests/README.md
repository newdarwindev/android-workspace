# Local workspace tests

Run from the repository root on a machine with Python 3.11+, Python Xlib, PyGObject, GTK 3, VTE 2.91, tmux and Xvfb.

```sh
xvfb-run -a env AW_TEST_XVFB=1 GDK_BACKEND=x11 PYTHONPATH=src/android_workspace \
  /usr/bin/python3 -B -m unittest discover -s tests -v
```

The tests check gapless tiling, rotation, pausing, keyboard and pointer settings, toolbar selection, zoom and pane resizing. The tmux tests exercise every Shift-click pair and verify that resizing or restoring the split preserves the running jobs. They use temporary sockets and `cat` processes. The GTK check uses the virtual display. No physical phones, existing tmux sessions or XFCE preferences are used.

For a headless run without GTK, omit `xvfb-run -a env AW_TEST_XVFB=1 GDK_BACKEND=x11`. The toolbar check will be skipped.
