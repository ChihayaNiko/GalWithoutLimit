"""Optional local ingestion worker, separate from the Galgame server."""
import threading

from .game_library import catalog
from .knowledge import legacy
from .live_reader import watcher
from .reading import RUN, library
from .story_index import index


def main():
    RUN.mkdir(exist_ok=True)
    try:
        catalog.start()
        if (RUN / "senren.json").exists():
            index.start(library)
            watcher.start()
            legacy.sync(library())
            legacy.start()
        print("本地资料处理已启动。按 Ctrl+C 停止。", flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        legacy.stop()
        watcher.stop()
        catalog.stop()


if __name__ == "__main__":
    main()
