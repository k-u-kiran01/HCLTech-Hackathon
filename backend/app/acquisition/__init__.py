"""
Repository acquisition package (Agent 1 — Partition 1).

Safely acquires public repositories from GitHub HTTPS URLs or uploaded ZIP
archives, enforces path/size/symlink/zip-bomb security limits, filters secret
files, classifies supported artifacts, and writes `manifest.json`.
"""
