"""Application-wide constants: OpenAPI tags and process start time for uptime tracking."""

import time

TAG_SYSTEM = "System"
TAG_LIBRARY = "Library"
TAG_ACCOUNTS = "Accounts"

API_START_TIME: float = time.time()
