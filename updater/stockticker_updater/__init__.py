"""Root-side updater for StockTicker: installs the main branch from GitHub into /data/app/releases/<v>,
switches the atomic `current` symlink, waits for the new app to report healthy and rolls back
otherwise, also across power cuts (see main.verify_pending).

Imports nothing from the `stockticker` app package, on purpose.
"""
