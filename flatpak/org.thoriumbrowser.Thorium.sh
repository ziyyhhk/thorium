#!/bin/sh
# Launcher for the Thorium Browser Flatpak (org.thoriumbrowser.Thorium).
# The DEB payload installs its own wrapper at /app/lib/thorium/thorium,
# which locates its libraries relative to itself, so a plain exec is enough.
exec /app/lib/thorium/thorium --no-default-browser-check "$@"
