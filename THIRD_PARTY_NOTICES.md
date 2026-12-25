# Copyright and third-party components

Copyright © 2026 Android Workspace contributors. All rights reserved.

Each package contains `THIRD_PARTY_NOTICES.txt` and license files for its runtime and bundled components. The [release assets](https://github.com/newdarwindev/android-workspace/releases) include `components.json` with the component inventory, source locations, input digests and notices for both platforms. See also the [pinned Python distributions](packaging/runtime/wheels.lock.json) and [Android helper dependencies](src/usbssh/go.mod).

The dashboard uses Python, Qt through PySide6 and shiboken6, pyte, wcwidth and Paramiko. The bundled scrcpy server is copyright Genymobile and contributors. The SSH helper uses Go and the modules identified in its license folder. The separately replaceable FFmpeg decoder ships with its own notices and [build instructions](packaging/decoder/README.md). The corresponding source archive is available beside the binaries as `decoder-source.tar.gz`.

Third-party copyrights and license terms remain in effect. Nothing in the project notice limits rights granted by those licenses, including modification and debugging of the covered libraries.
